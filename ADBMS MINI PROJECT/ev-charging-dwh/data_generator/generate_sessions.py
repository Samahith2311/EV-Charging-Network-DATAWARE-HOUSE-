"""
Generate synthetic Indian EV charging data and load into MongoDB.
Generates dimensions first, then 50k–100k charging_sessions, then runs
application-level fault detection.

Usage:
    python -m data_generator.generate_sessions [--sessions 75000] [--clear]
"""
import os, sys, argparse, random
from datetime import datetime, timedelta, timezone
import numpy as np
from faker import Faker
from pymongo import MongoClient
from pymongo.errors import BulkWriteError
from bson import ObjectId
from dotenv import load_dotenv

load_dotenv()
fake = Faker("en_IN")
rng  = np.random.default_rng(42)

# ── Indian EV context ────────────────────────────────────────────────────────

CITIES = [
    ("Bangalore",  "Karnataka",  (12.9716, 77.5946)),
    ("Hyderabad",  "Telangana",  (17.3850, 78.4867)),
    ("Mumbai",     "Maharashtra",(19.0760, 72.8777)),
    ("Delhi",      "Delhi",      (28.6139, 77.2090)),
    ("Chennai",    "Tamil Nadu", (13.0827, 80.2707)),
    ("Pune",       "Maharashtra",(18.5204, 73.8567)),
    ("Kolkata",    "West Bengal",(22.5726, 88.3639)),
    ("Ahmedabad",  "Gujarat",    (23.0225, 72.5714)),
]

CONNECTOR_SPECS = [
    ("Bharat_AC001",  7.2),
    ("Bharat_DC001", 15.0),
    ("AC_Type2",     22.0),
    ("DC_CCS2",      50.0),
    ("DC_CHAdeMO",   50.0),
]

EV_MODELS = [
    ("Tata",    "Nexon EV",       30.2, "DC_CCS2"),
    ("Tata",    "Tigor EV",       26.0, "Bharat_DC001"),
    ("Tata",    "Punch EV",       35.0, "DC_CCS2"),
    ("MG",      "ZS EV",          50.3, "DC_CCS2"),
    ("Hyundai", "Kona Electric",  39.2, "DC_CCS2"),
    ("Ola",     "S1 Pro",          3.97,"Bharat_AC001"),
    ("Ather",   "450X",            3.7, "Bharat_AC001"),
    ("Mahindra","XUV400",         39.4, "DC_CCS2"),
    ("BYD",     "Atto 3",         60.5, "DC_CCS2"),
    ("BMW",     "iX",            111.5, "DC_CCS2"),
]

TARIFF_DATA = [
    ("Residential AC",  6.0,  7.5,  4.5),
    ("Commercial DC",   9.5, 12.0,  7.0),
    ("Highway Fast",   11.0, 14.0,  9.0),
    ("Municipal AC",    5.5,  7.0,  4.0),
]

START_DATE = datetime(2022, 1, 1, tzinfo=timezone.utc)
END_DATE   = datetime(2024, 12, 31, tzinfo=timezone.utc)
TOTAL_DAYS = (END_DATE - START_DATE).days

# ── Helpers ──────────────────────────────────────────────────────────────────

def rand_point(lat, lon, radius_deg=0.3):
    return {
        "type": "Point",
        "coordinates": [
            round(lon + rng.uniform(-radius_deg, radius_deg), 6),
            round(lat + rng.uniform(-radius_deg, radius_deg), 6),
        ]
    }

def peak_rate(tariff, start_dt):
    h = start_dt.hour
    if 7 <= h <= 10 or 18 <= h <= 22:
        return tariff["peak_rate"]
    return tariff["offpeak_rate"]

N_PROBLEM_CONNECTORS = 7      # clustered failures -> real fault-detection targets
P_FAIL_PROBLEM       = 0.70   # failure prob. on a problem connector
P_FAIL_BASE          = 0.004  # background failure prob. elsewhere
BAD_DAYS_PER_CONN    = 25     # days when a problem connector fails in bursts
MONTHLY_GROWTH       = 0.02   # ~2% month-over-month volume growth
STATION_TYPES        = ["mall", "highway", "office", "residential"]
WEEKEND_BOOST_TYPES  = {"mall", "highway"}

HOUR_W = np.ones(24)
HOUR_W[8:11]  *= 2.5   # 8-10h
HOUR_W[18:23] *= 3.0   # 18-22h
HOUR_W /= HOUR_W.sum()
DAY_W = np.array([(1 + MONTHLY_GROWTH) ** (d / 30) for d in range(TOTAL_DAYS)])
DAY_W /= DAY_W.sum()

def rand_datetime(day_offset=None):
    if day_offset is None:
        day_offset = int(rng.choice(TOTAL_DAYS, p=DAY_W))
    hour   = int(rng.choice(24, p=HOUR_W))
    minute = int(rng.integers(0, 60))
    return START_DATE + timedelta(days=day_offset, hours=hour, minutes=minute)

# ── Dimension generators ──────────────────────────────────────────────────────

def gen_stations(n_per_city=25):
    docs = []
    for city, state, (lat, lon) in CITIES:
        for _ in range(n_per_city):
            docs.append({
                "_id":        ObjectId(),
                "name":       f"{fake.company()} EV Station",
                "city":       city,
                "state":      state,
                "location":   rand_point(lat, lon),
                "status":     "active",
                "valid_from": START_DATE,
                "valid_to":   None,
                "source":     "synthetic",
                "station_type": random.choice(STATION_TYPES),
                "address":    fake.address().replace("\n", ", "),
            })
    return docs

def gen_connectors(stations):
    docs = []
    for s in stations:
        n = int(rng.integers(2, 6))
        for _ in range(n):
            ctype, pkw = random.choice(CONNECTOR_SPECS)
            docs.append({
                "_id":        ObjectId(),
                "station_id": s["_id"],
                "type":       ctype,
                "power_kw":   pkw,
                "status":     "available",
            })
    return docs

def gen_vehicles(n=500):
    docs = []
    for _ in range(n):
        make, model, kwh, ctype = random.choice(EV_MODELS)
        docs.append({
            "_id":            ObjectId(),
            "make":           make,
            "model":          model,
            "battery_kwh":    kwh,
            "connector_type": ctype,
            "reg_number":     fake.license_plate(),
        })
    return docs

def gen_users(n=1000):
    docs = []
    for _ in range(n):
        city, *_ = random.choice(CITIES)
        docs.append({
            "_id":       ObjectId(),
            "name":      fake.name(),
            "city":      city,
            "user_type": random.choice(["individual","individual","individual","fleet","commercial"]),
            "email":     fake.email(),
        })
    return docs

def gen_tariffs():
    docs = []
    for name, base, peak, offpeak in TARIFF_DATA:
        docs.append({
            "_id":          ObjectId(),
            "name":         name,
            "rate_per_kwh": base,
            "peak_rate":    peak,
            "offpeak_rate": offpeak,
            "valid_from":   START_DATE,
            "valid_to":     None,
        })
    return docs

# ── Session generator ─────────────────────────────────────────────────────────

_CTX = {}

def gen_sessions(n, stations, connectors, vehicles, users, tariffs):
    conn_by_station = {}
    for c in connectors:
        conn_by_station.setdefault(c["station_id"], []).append(c)

    # synthetic stations only: 25k real BEE stations would dilute sessions to ~3 each
    station_list = [s for s in stations
                    if s["_id"] in conn_by_station and s.get("source") == "synthetic"]
    st_by_id = {s["_id"]: s for s in station_list}
    conn_list = [c for s in station_list for c in conn_by_station[s["_id"]]]

    if "problem" not in _CTX:   # pick once so all batches share the same problem connectors
        problem = random.sample(conn_list, N_PROBLEM_CONNECTORS)
        _CTX["problem"] = {c["_id"] for c in problem}
        _CTX["bad_days"] = {c["_id"]: set(rng.choice(TOTAL_DAYS, BAD_DAYS_PER_CONN, replace=False).tolist())
                            for c in problem}
    problem_ids, bad_days = _CTX["problem"], _CTX["bad_days"]
    weights = np.array([3.0 if c["_id"] in problem_ids else 1.0 for c in conn_list])
    weights /= weights.sum()
    picks = rng.choice(len(conn_list), size=n, p=weights)

    docs = []
    for i in picks:
        conn     = conn_list[i]
        station  = st_by_id[conn["station_id"]]
        vehicle  = random.choice(vehicles)
        user     = random.choice(users)
        tariff   = random.choice(tariffs)

        is_problem = conn["_id"] in problem_ids
        failing = rng.random() < (P_FAIL_PROBLEM if is_problem else P_FAIL_BASE)
        if is_problem and failing:
            start_dt = rand_datetime(random.choice(tuple(bad_days[conn["_id"]])))
        else:
            start_dt = rand_datetime()
            if (station.get("station_type") in WEEKEND_BOOST_TYPES
                    and start_dt.weekday() < 5 and rng.random() < 0.35):
                while start_dt.weekday() < 5:   # move to a weekend day
                    start_dt = rand_datetime()
        if failing:
            status = "failed" if rng.random() < 0.5 else "interrupted"
        else:
            status = "in_progress" if rng.random() < 0.003 else "completed"
        rate     = peak_rate(tariff, start_dt)

        if status == "completed":
            duration_min = float(rng.integers(15, 120))
            energy_kwh   = round(min(conn["power_kw"] * duration_min / 60,
                                     vehicle["battery_kwh"] * 0.9), 2)
            cost_inr     = round(energy_kwh * rate, 2)
            end_dt       = start_dt + timedelta(minutes=duration_min)
        elif status in ("failed", "interrupted"):
            duration_min = float(rng.integers(1, 15))
            energy_kwh   = round(float(rng.uniform(0, 2)), 2)
            cost_inr     = round(energy_kwh * rate, 2)
            end_dt       = start_dt + timedelta(minutes=duration_min)
        else:
            duration_min = energy_kwh = cost_inr = end_dt = None

        docs.append({
            "_id":            ObjectId(),
            "station_id":     station["_id"],
            "connector_id":   conn["_id"],
            "vehicle_id":     vehicle["_id"],
            "user_id":        user["_id"],
            "tariff_id":      tariff["_id"],
            "start_time":     start_dt,
            "time_key":       int(start_dt.strftime("%Y%m%d%H")),   # FK -> dim_time
            "end_time":       end_dt,
            "energy_kwh":     energy_kwh,
            "cost_inr":       cost_inr,
            "duration_min":   duration_min,
            "status":         status,
            "location":       station["location"],
            "station_city":   station["city"],
            "connector_type": conn["type"],
            "tariff_rate":    rate,
        })
    return docs

# ── Fault detection (app-level) ───────────────────────────────────────────────

def detect_faults(db):
    pipeline = [
        {"$match": {"status": {"$in": ["failed", "interrupted"]}}},
        {"$group": {
            "_id": {
                "connector_id": "$connector_id",
                "station_id":   "$station_id",
                "day": {"$dateTrunc": {"date": "$start_time", "unit": "day"}}
            },
            "count": {"$sum": 1}
        }},
        {"$match": {"count": {"$gte": 3}}},
    ]
    faults_coll = db["charger_faults"]
    inserted = 0
    for hit in db["charging_sessions"].aggregate(pipeline):
        key = hit["_id"]
        if not faults_coll.find_one({"connector_id": key["connector_id"], "resolved": False}):
            faults_coll.insert_one({
                "connector_id": key["connector_id"],
                "station_id":   key["station_id"],
                "detected_at":  key["day"],
                "fault_type":   "repeated_failure",
                "resolved_at":  None,
                "resolved":     False,
            })
            inserted += 1
    return inserted

REJECT_LOG = "reports/load_rejects.log"

def insert_logged(coll, docs, label):
    """insert_many that never aborts: rejected docs are logged, count of inserted returned."""
    try:
        return len(coll.insert_many(docs, ordered=False).inserted_ids)
    except BulkWriteError as e:
        errs = e.details["writeErrors"]
        os.makedirs(os.path.dirname(REJECT_LOG), exist_ok=True)
        with open(REJECT_LOG, "a", encoding="utf-8") as f:
            for w in errs:
                f.write(f"{datetime.now(timezone.utc).isoformat()} {label} "
                        f"code={w['code']} {w['errmsg'][:200]}\n")
        print(f"  {label}: {len(errs)} rejected, logged to {REJECT_LOG}")
        return len(docs) - len(errs)

# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions", type=int, default=75_000)
    ap.add_argument("--clear", action="store_true",
                    help="Drop collections and recreate schema before inserting")
    ap.add_argument("--regen-sessions", action="store_true",
                    help="Delete only charging_sessions + charger_faults, keep dimensions (incl. real BEE stations)")
    args = ap.parse_args()
    random.seed(42)

    client = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"))
    db     = client[os.getenv("DB_NAME", "ev_charging_dw")]

    if args.regen_sessions:
        db["charging_sessions"].delete_many({})
        db["charger_faults"].delete_many({})
        print("charging_sessions + charger_faults cleared.")
        for s in db["stations"].find({"source": "synthetic", "station_type": {"$exists": False}}, {"_id": 1}):
            db["stations"].update_one({"_id": s["_id"]}, {"$set": {"station_type": random.choice(STATION_TYPES)}})
        if not db["stations"].count_documents({"source": "synthetic"}):
            syn = gen_stations(25)
            insert_logged(db["stations"], syn, "stations")
            insert_logged(db["connectors"], gen_connectors(syn), "connectors")
            print(f"synthetic stations added: {len(syn)}")
        short = 500 - db["vehicles"].count_documents({})
        if short > 0:
            insert_logged(db["vehicles"], gen_vehicles(short), "vehicles")

    if args.clear:
        for c in ["stations","connectors","vehicles","users","tariffs",
                  "charging_sessions","charger_faults"]:
            db[c].drop()
        print("Collections cleared.")
        from db.schema import create_schema
        create_schema(db)

    # dimensions
    print("Inserting dimensions...")
    for name, docs in [
        ("stations",   gen_stations(25)),
        ("connectors", None),          # generated after stations load
        ("vehicles",   gen_vehicles(500)),
        ("users",      gen_users(1000)),
        ("tariffs",    gen_tariffs()),
    ]:
        if name == "connectors":
            stations_in_db = list(db["stations"].find())
            docs = gen_connectors(stations_in_db)
        coll = db[name]
        if coll.count_documents({}) > 0:
            print(f"  {name}: exists, skipping")
            continue
        n_ok = insert_logged(coll, docs, name)
        print(f"  {name}: {n_ok}/{len(docs)} docs")

    # reload dims from DB
    stations   = list(db["stations"].find())
    connectors = list(db["connectors"].find())
    vehicles   = list(db["vehicles"].find())
    users      = list(db["users"].find())
    tariffs    = list(db["tariffs"].find())

    # sessions
    existing = db["charging_sessions"].count_documents({})
    if existing >= args.sessions:
        print(f"charging_sessions: {existing:,} already exist, skipping")
    else:
        needed = args.sessions - existing
        print(f"Generating {needed:,} sessions (batch 5000)...")
        BATCH = 5_000
        total = existing
        while total < args.sessions:
            sz    = min(BATCH, args.sessions - total)
            batch = gen_sessions(sz, stations, connectors, vehicles, users, tariffs)
            insert_logged(db["charging_sessions"], batch, "charging_sessions")
            total += sz
            print(f"  {total:,}/{args.sessions:,}", end="\r", flush=True)
        stored = db["charging_sessions"].count_documents({})
        print(f"\ncharging_sessions: target {args.sessions:,}, stored {stored:,}, "
              f"rejected {args.sessions - stored:,} (see {REJECT_LOG})")
        print("  status mix:", {d["_id"]: d["n"] for d in db["charging_sessions"].aggregate(
            [{"$group": {"_id": "$status", "n": {"$sum": 1}}}])})

    print("Running fault detection...")
    n = detect_faults(db)
    print(f"  faults inserted: {n}")
    print("Done.")
    client.close()


if __name__ == "__main__":
    main()
