"""
Active / temporal database layer (MongoDB equivalents of SQL functions, procedures, triggers).

  calc_cost(...)             SQL function   - tariff peak/off-peak cost
  insert_session(...)        INSERT path    - BEFORE INSERT trigger (fill keys + cost), AFTER INSERT fault rule
  apply_fault_rule(...)      trigger body   - 3 failures / connector / 24 h -> fault + SCD2 status change
  resolve_fault(...)         procedure      - close fault, reopen ACTIVE row
  archive_old_sessions(...)  procedure      - move old sessions to sessions_archive
  backfill_historic_faults() batch replay of the fault rule over generated history
"""
from datetime import datetime, timedelta, timezone
from pymongo.errors import DuplicateKeyError

FAIL_STATUSES = ["failed", "interrupted"]
FAULT_THRESHOLD = 3
FAULT_WINDOW_HOURS = 24
# single source of truth for "peak": 8-10h and 18-22h (same as dim_time.is_peak_hour)
PEAK_HOURS = frozenset({8, 9, 10, 18, 19, 20, 21, 22})

TARIFF_BY_CONNECTOR = {
    "Bharat_AC001": "Residential AC",
    "AC_Type2":     "Residential AC",
    "DC_CCS2":      "Commercial DC",
    "DC_CHAdeMO":   "Commercial DC",
    "Bharat_DC001": "Highway Fast",
}
# fallback when no DB tariffs are given; kept equal to generate_sessions.TARIFF_DATA (tested)
DEFAULT_TARIFFS = {
    "Residential AC": {"peak_rate": 7.5,  "offpeak_rate": 4.5},
    "Commercial DC":  {"peak_rate": 12.0, "offpeak_rate": 7.0},
    "Highway Fast":   {"peak_rate": 14.0, "offpeak_rate": 9.0},
    "Municipal AC":   {"peak_rate": 7.0,  "offpeak_rate": 4.0},
}


def _utc(dt):
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def tariff_name_for(connector_type):
    try:
        return TARIFF_BY_CONNECTOR[connector_type]
    except KeyError:
        raise ValueError(f"unknown connector type: {connector_type!r}")


def rate_for(connector_type, start_time, tariffs=None):
    """INR/kWh for this connector type at this start time (peak or off-peak)."""
    t = (tariffs or DEFAULT_TARIFFS)[tariff_name_for(connector_type)]
    return t["peak_rate"] if start_time.hour in PEAK_HOURS else t["offpeak_rate"]


def calc_cost(connector_type, kwh, start_time, tariffs=None):
    """Function equivalent of SQL fn_calc_cost: kwh * (peak | off-peak rate), rounded to paise."""
    if kwh is None or kwh < 0:
        raise ValueError("kwh must be a non-negative number")
    return round(kwh * rate_for(connector_type, start_time, tariffs), 2)


# ── trigger-equivalent logic ─────────────────────────────────────────────────

def apply_fault_rule(db, connector_id, at=None, threshold=FAULT_THRESHOLD, window_hours=FAULT_WINDOW_HOURS):
    """
    Trigger body. If `connector_id` has >= threshold FAILED/INTERRUPTED sessions in the
    `window_hours` ending at `at` and no open fault, then atomically-enough:
      1. insert charger_faults row
      2. close the station's current station_status_history row (valid_to = at)   [SCD2]
      3. open a 'maintenance' row (valid_from = at)
      4. mark station 'maintenance' and connector 'faulted' (so nearest_charger skips it)
    Returns the new fault _id, or None. Idempotent: the unique partial index on
    open faults makes concurrent callers (change stream + app scan) safe.
    """
    at = _utc(at or datetime.now(timezone.utc))
    n = db["charging_sessions"].count_documents({
        "connector_id": connector_id, "status": {"$in": FAIL_STATUSES},
        "start_time": {"$gt": at - timedelta(hours=window_hours), "$lte": at}})
    if n < threshold:
        return None
    conn = db["connectors"].find_one({"_id": connector_id}, {"station_id": 1})
    if not conn:
        return None
    sid = conn["station_id"]
    try:
        fault_id = db["charger_faults"].insert_one({
            "connector_id": connector_id, "station_id": sid, "detected_at": at,
            "fault_type": "repeated_failure", "failure_count": n,
            "resolved": False, "resolved_at": None}).inserted_id
    except DuplicateKeyError:          # an open fault already exists for this connector
        return None

    hist = db["station_status_history"]
    closed = hist.find_one_and_update({"station_id": sid, "valid_to": None}, {"$set": {"valid_to": at}})
    if closed is None:                 # station never had a history row: create the implicit ACTIVE one
        st = db["stations"].find_one({"_id": sid}, {"valid_from": 1})
        start = min(_utc(st.get("valid_from") or at), at) - timedelta(seconds=1)
        hist.insert_one({"station_id": sid, "status": "active", "valid_from": start,
                         "valid_to": at, "reason": "baseline"})
    hist.insert_one({"station_id": sid, "status": "maintenance", "valid_from": at,
                     "valid_to": None, "reason": f"fault:{fault_id}"})
    db["stations"].update_one({"_id": sid}, {"$set": {"status": "maintenance"}})
    db["connectors"].update_one({"_id": connector_id}, {"$set": {"status": "faulted"}})
    return fault_id


def resolve_fault(db, fault_id, at=None):
    """Procedure: close the fault and the maintenance row, reopen an ACTIVE row (SCD2)."""
    at = _utc(at or datetime.now(timezone.utc))
    f = db["charger_faults"].find_one_and_update(
        {"_id": fault_id, "resolved": False}, {"$set": {"resolved": True, "resolved_at": at}})
    if not f:
        return False
    sid = f["station_id"]
    hist = db["station_status_history"]
    hist.update_one({"station_id": sid, "valid_to": None}, {"$set": {"valid_to": at}})
    hist.insert_one({"station_id": sid, "status": "active", "valid_from": at,
                     "valid_to": None, "reason": f"resolved:{fault_id}"})
    db["stations"].update_one({"_id": sid}, {"$set": {"status": "active"}})
    db["connectors"].update_one({"_id": f["connector_id"]}, {"$set": {"status": "available"}})
    return True


def insert_session(db, doc, fire_rule=True):
    """
    The insert path for sessions (BEFORE INSERT trigger + AFTER INSERT trigger):
    derives time_key, duration_min, tariff_id/tariff_rate and cost_inr via calc_cost, inserts,
    then runs the fault rule for failed/interrupted sessions.
    Returns (session_id, fault_id_or_None).
    """
    doc = dict(doc)
    doc.setdefault("time_key", int(doc["start_time"].strftime("%Y%m%d%H")))
    if doc.get("duration_min") is None and doc.get("end_time"):   # BEFORE-insert: derive duration
        doc["duration_min"] = round((doc["end_time"] - doc["start_time"]).total_seconds() / 60, 1)
    if "connector_type" not in doc:
        c = db["connectors"].find_one({"_id": doc["connector_id"]}, {"type": 1})
        doc["connector_type"] = c["type"]
    tariffs = {t["name"]: t for t in db["tariffs"].find()}
    t = tariffs[tariff_name_for(doc["connector_type"])]
    doc.setdefault("tariff_id", t["_id"])
    doc.setdefault("tariff_rate", rate_for(doc["connector_type"], doc["start_time"], tariffs))
    if doc.get("energy_kwh") is not None and doc.get("cost_inr") is None:
        doc["cost_inr"] = calc_cost(doc["connector_type"], doc["energy_kwh"], doc["start_time"], tariffs)
    sid = db["charging_sessions"].insert_one(doc).inserted_id
    fault = None
    if fire_rule and doc["status"] in FAIL_STATUSES:   # fire_rule=False: leave it to the Change Stream
        fault = apply_fault_rule(db, doc["connector_id"], at=doc["start_time"])
    return sid, fault


# ── archive procedure ────────────────────────────────────────────────────────

def archive_old_sessions(db, months=18, as_of=None, dry_run=False):
    """
    Move sessions older than `months` (relative to `as_of`, default now) into
    sessions_archive. Copy first ($merge), verify, then delete. Returns number moved
    (or number that would move when dry_run).
    """
    as_of = _utc(as_of or datetime.now(timezone.utc))
    y, m = divmod(as_of.year * 12 + as_of.month - 1 - months, 12)
    cutoff = as_of.replace(year=y, month=m + 1, day=min(as_of.day, 28))
    flt = {"start_time": {"$lt": cutoff}}
    n = db["charging_sessions"].count_documents(flt)
    if dry_run or n == 0:
        return n
    db["charging_sessions"].aggregate([
        {"$match": flt},
        {"$addFields": {"archived_at": datetime.now(timezone.utc)}},
        {"$merge": {"into": "sessions_archive", "whenMatched": "replace", "whenNotMatched": "insert"}}])
    if db["sessions_archive"].count_documents(flt) < n:
        raise RuntimeError("archive copy incomplete; nothing deleted")
    db["charging_sessions"].delete_many(flt)
    return n


# ── batch replay of the fault rule over history ──────────────────────────────

def backfill_historic_faults(db, repair_hours=12):
    """
    Replay the fault rule over all stored sessions with one $setWindowFields pass
    (rolling 24 h count per connector). Each detected fault is 'repaired' after
    `repair_hours`, so history has closed downtime periods. Rebuilds charger_faults and
    the synthetic stations' station_status_history. Returns number of faults.
    """
    hits = list(db["charging_sessions"].aggregate([
        {"$match": {"status": {"$in": FAIL_STATUSES}}},
        {"$setWindowFields": {"partitionBy": "$connector_id", "sortBy": {"start_time": 1},
            "output": {"n24": {"$count": {}, "window": {"range": [-FAULT_WINDOW_HOURS, 0], "unit": "hour"}}}}},
        {"$match": {"n24": {"$gte": FAULT_THRESHOLD}}},
        {"$project": {"connector_id": 1, "station_id": 1, "start_time": 1, "n24": 1}},
        {"$sort": {"connector_id": 1, "start_time": 1}}]))

    faults, open_until = [], {}
    for h in hits:
        cid = h["connector_id"]
        if cid in open_until and h["start_time"] < open_until[cid]:
            continue
        end = h["start_time"] + timedelta(hours=repair_hours)
        open_until[cid] = end
        faults.append({"connector_id": cid, "station_id": h["station_id"], "detected_at": h["start_time"],
                       "fault_type": "repeated_failure", "failure_count": h["n24"],
                       "resolved": True, "resolved_at": end})
    db["charger_faults"].delete_many({})
    if faults:
        db["charger_faults"].insert_many(faults)

    syn = list(db["stations"].find({"source": "synthetic"}, {"valid_from": 1}))
    db["station_status_history"].delete_many({"station_id": {"$in": [s["_id"] for s in syn]}})
    by_station = {}
    for f in faults:
        by_station.setdefault(f["station_id"], []).append(f)
    rows = []
    for s in syn:
        cur, cur_from = None, s["valid_from"]          # SCD2: ACTIVE ... MAINTENANCE ... ACTIVE
        for f in sorted(by_station.get(s["_id"], []), key=lambda x: x["detected_at"]):
            if cur_from is not None and f["detected_at"] < cur_from:   # overlaps previous repair
                continue
            rows.append({"station_id": s["_id"], "status": "active", "valid_from": cur_from,
                         "valid_to": f["detected_at"], "reason": "normal"})
            rows.append({"station_id": s["_id"], "status": "maintenance", "valid_from": f["detected_at"],
                         "valid_to": f["resolved_at"], "reason": f"fault:{f['_id']}"})
            cur_from = f["resolved_at"]
        rows.append({"station_id": s["_id"], "status": "active", "valid_from": cur_from,
                     "valid_to": None, "reason": "current"})
    if rows:
        db["station_status_history"].insert_many(rows)
    return len(faults)
