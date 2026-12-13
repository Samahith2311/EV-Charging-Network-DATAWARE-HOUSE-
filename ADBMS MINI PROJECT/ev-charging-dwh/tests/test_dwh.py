"""
Tests: cost calculation, fault trigger logic (SCD2), nearest_charger, OLAP operations.
They run against a throwaway database (ev_test_<random>) on the local MongoDB and drop it afterwards.
    python -m pytest tests -q
"""
import os, sys, uuid
from datetime import datetime, timedelta
import pytest
from bson import ObjectId
from pymongo import MongoClient
from pymongo.errors import PyMongoError

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from db.schema import create_schema
from pipelines import olap
from services.session_service import update_station_status
from pipelines.active import (calc_cost, DEFAULT_TARIFFS, insert_session, apply_fault_rule, resolve_fault,
                              archive_old_sessions)
from pipelines.spatial import nearest_charger

PUNE = (18.5204, 73.8567)          # (lat, lon)


# ── pure function tests (no database) ────────────────────────────────────────

def test_calc_cost_peak_vs_offpeak():
    assert calc_cost("DC_CCS2", 10, datetime(2024, 5, 1, 19)) == 120.0   # 12.0 peak
    assert calc_cost("DC_CCS2", 10, datetime(2024, 5, 1, 14)) == 70.0    # 7.0 off-peak


def test_calc_cost_peak_boundaries():
    # peak = 8-10h and 18-22h
    assert calc_cost("Bharat_AC001", 10, datetime(2024, 5, 1, 7)) == 45.0    # off-peak
    assert calc_cost("Bharat_AC001", 10, datetime(2024, 5, 1, 8)) == 75.0    # peak
    assert calc_cost("Bharat_AC001", 10, datetime(2024, 5, 1, 22)) == 75.0   # peak
    assert calc_cost("Bharat_AC001", 10, datetime(2024, 5, 1, 23)) == 45.0   # off-peak


def test_calc_cost_rejects_bad_input():
    with pytest.raises(ValueError):
        calc_cost("Tesla_Supercharger", 5, datetime(2024, 1, 1, 12))
    with pytest.raises(ValueError):
        calc_cost("DC_CCS2", -1, datetime(2024, 1, 1, 12))


def test_default_tariffs_match_generator():
    from data_generator.generate_sessions import TARIFF_DATA
    assert {n: {"peak_rate": p, "offpeak_rate": o} for n, _, p, o in TARIFF_DATA} == DEFAULT_TARIFFS


# ── database fixtures ────────────────────────────────────────────────────────

@pytest.fixture()
def db():
    client = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"), serverSelectionTimeoutMS=2000)
    try:
        client.admin.command("ping")
    except PyMongoError:
        pytest.skip("MongoDB not reachable")
    d = client[f"ev_test_{uuid.uuid4().hex[:8]}"]
    with open(os.devnull, "w") as null:                       # create_schema prints; keep test output clean
        old, sys.stdout = sys.stdout, null
        try:
            create_schema(d)
        finally:
            sys.stdout = old
    now = datetime(2024, 1, 1)
    d.tariffs.insert_many([{"name": n, "rate_per_kwh": 5.0, "valid_from": now, **t}
                           for n, t in DEFAULT_TARIFFS.items()])
    d.vehicles.insert_many([{"_id": ObjectId(), "make": "T", "model": "Car", "connector_type": "DC_CCS2", "battery_kwh": 40},
                            {"_id": ObjectId(), "make": "O", "model": "Scooter", "connector_type": "Bharat_AC001", "battery_kwh": 3.9}])
    d.users.insert_one({"name": "u", "city": "Pune", "user_type": "individual"})
    yield d
    client.drop_database(d.name)
    client.close()


def add_station(db, name, lon, lat, city="Pune", status="active", ctype="DC_CCS2"):
    sid = db.stations.insert_one({"name": name, "city": city, "state": "MH", "status": status,
                                  "valid_from": datetime(2022, 1, 1),
                                  "location": {"type": "Point", "coordinates": [lon, lat]}}).inserted_id
    cid = db.connectors.insert_one({"station_id": sid, "type": ctype, "power_kw": 50, "status": "available"}).inserted_id
    return sid, cid


def session(db, sid, cid, start, status="completed", kwh=10.0, city="Pune", ctype="DC_CCS2", fire_rule=True):
    veh, usr = db.vehicles.find_one()["_id"], db.users.find_one()["_id"]
    return insert_session(db, {
        "station_id": sid, "connector_id": cid, "vehicle_id": veh, "user_id": usr, "start_time": start,
        "end_time": start + timedelta(minutes=30), "energy_kwh": kwh, "duration_min": 30.0, "status": status,
        "location": {"type": "Point", "coordinates": [73.85, 18.52]}, "station_city": city,
        "connector_type": ctype}, fire_rule=fire_rule)


# ── insert path + fault trigger ──────────────────────────────────────────────

def test_insert_path_fills_cost_and_time_key(db):
    sid, cid = add_station(db, "A", 73.85, 18.52)
    sess_id, _ = session(db, sid, cid, datetime(2024, 5, 1, 19, 15), kwh=10.0)
    doc = db.charging_sessions.find_one({"_id": sess_id})
    assert doc["cost_inr"] == 120.0 and doc["time_key"] == 2024050119 and doc["tariff_rate"] == 12.0


def test_fault_rule_needs_three_failures_in_24h(db):
    sid, cid = add_station(db, "A", 73.85, 18.52)
    t0 = datetime(2024, 5, 1, 10, 0)
    assert session(db, sid, cid, t0, "failed")[1] is None
    assert session(db, sid, cid, t0 + timedelta(hours=1), "interrupted")[1] is None
    assert db.charger_faults.count_documents({}) == 0
    _, fault = session(db, sid, cid, t0 + timedelta(hours=2), "failed")
    assert fault is not None and db.charger_faults.count_documents({"resolved": False}) == 1


def test_failures_older_than_24h_do_not_count(db):
    sid, cid = add_station(db, "A", 73.85, 18.52)
    t0 = datetime(2024, 5, 1, 10, 0)
    session(db, sid, cid, t0, "failed")
    session(db, sid, cid, t0 + timedelta(hours=1), "failed")
    assert session(db, sid, cid, t0 + timedelta(hours=26), "failed")[1] is None


def test_fault_closes_and_opens_scd2_rows(db):
    sid, cid = add_station(db, "A", 73.85, 18.52)
    db.station_status_history.insert_one({"station_id": sid, "status": "active",
                                          "valid_from": datetime(2022, 1, 1), "valid_to": None})
    t0 = datetime(2024, 5, 1, 10, 0)
    for i in range(3):
        session(db, sid, cid, t0 + timedelta(minutes=i * 10), "failed")
    rows = list(db.station_status_history.find({"station_id": sid}).sort("valid_from", 1))
    assert [r["status"] for r in rows] == ["active", "maintenance"]
    assert rows[0]["valid_to"] == t0 + timedelta(minutes=20) == rows[1]["valid_from"]   # closed exactly when opened
    assert rows[1]["valid_to"] is None                                                   # one current row
    assert db.stations.find_one({"_id": sid})["status"] == "maintenance"


def test_fault_rule_is_idempotent(db):
    sid, cid = add_station(db, "A", 73.85, 18.52)
    t0 = datetime(2024, 5, 1, 10, 0)
    for i in range(3):
        session(db, sid, cid, t0 + timedelta(minutes=i), "failed")
    assert apply_fault_rule(db, cid, at=t0 + timedelta(minutes=5)) is None      # open fault already exists
    assert session(db, sid, cid, t0 + timedelta(minutes=9), "failed")[1] is None
    assert db.charger_faults.count_documents({}) == 1
    assert db.station_status_history.count_documents({"station_id": sid, "valid_to": None}) == 1


def test_resolve_fault_reopens_active_row(db):
    sid, cid = add_station(db, "A", 73.85, 18.52)
    t0 = datetime(2024, 5, 1, 10, 0)
    for i in range(3):
        _, fault = session(db, sid, cid, t0 + timedelta(minutes=i), "failed")
    assert resolve_fault(db, fault, at=t0 + timedelta(hours=3)) is True
    cur = db.station_status_history.find_one({"station_id": sid, "valid_to": None})
    assert cur["status"] == "active" and db.stations.find_one({"_id": sid})["status"] == "active"
    assert resolve_fault(db, fault) is False                                     # already resolved


# ── nearest_charger ──────────────────────────────────────────────────────────

def test_nearest_charger_active_only_and_connector_filter(db):
    near, _ = add_station(db, "near", 73.8570, 18.5210)
    add_station(db, "closest-but-down", 73.8567, 18.5205, status="maintenance")
    add_station(db, "ac-only", 73.8580, 18.5220, ctype="AC_Type2")
    add_station(db, "far", 74.50, 19.00)
    res = nearest_charger(db, PUNE[0], PUNE[1], "DC_CCS2", radius_km=10, limit=5)
    assert [r["name"] for r in res] == ["near"]                       # maintenance, wrong type, too far are excluded
    anyt = nearest_charger(db, PUNE[0], PUNE[1], None, radius_km=10, limit=5)
    assert [r["name"] for r in anyt] == ["near", "ac-only"]           # sorted by distance
    assert anyt[0]["distance_km"] < anyt[1]["distance_km"]


def test_nearest_charger_skips_station_after_fault(db):
    sid, cid = add_station(db, "A", 73.8570, 18.5210)
    t0 = datetime(2024, 5, 1, 10, 0)
    for i in range(3):
        session(db, sid, cid, t0 + timedelta(minutes=i), "failed")
    assert nearest_charger(db, PUNE[0], PUNE[1], "DC_CCS2") == []


# ── OLAP ─────────────────────────────────────────────────────────────────────

@pytest.fixture()
def cube_db(db):
    sid, cid = add_station(db, "A", 73.85, 18.52, city="Pune")
    sid2, cid2 = add_station(db, "B", 77.59, 12.97, city="Bangalore", ctype="Bharat_AC001")
    data = [  # (station, connector, start, kwh, city, ctype)
        (sid, cid, datetime(2023, 12, 30, 9), 10, "Pune", "DC_CCS2"),      # Sat
        (sid, cid, datetime(2024, 1, 3, 19), 100, "Pune", "DC_CCS2"),      # Wed
        (sid, cid, datetime(2024, 1, 3, 20), 100, "Pune", "DC_CCS2"),
        (sid2, cid2, datetime(2024, 2, 10, 8), 150, "Bangalore", "Bharat_AC001"),  # Sat
    ]
    for s, c, t, k, city, ct in data:
        session(db, s, c, t, kwh=k, city=city, ctype=ct, fire_rule=False)
    return db


def test_roll_up_levels(cube_db):
    assert {r["_id"].year: r["sessions"] for r in olap.roll_up(cube_db, "year")} == {2023: 1, 2024: 3}
    assert len(olap.roll_up(cube_db, "month")) == 3
    assert sum(r["sessions"] for r in olap.roll_up(cube_db, "hour")) == 4
    with pytest.raises(ValueError):
        olap.roll_up(cube_db, "decade")


def test_drill_down_goes_one_level_finer(cube_db):
    assert len(olap.drill_down(cube_db, 2024)) == 2                         # months in 2024
    days = olap.drill_down(cube_db, 2024, 1)
    assert [r["_id"].day for r in days] == [3] and days[0]["sessions"] == 2   # days in Jan
    assert sorted(r["_id"].hour for r in olap.drill_down(cube_db, 2024, 1, 3)) == [19, 20]


def test_slice_and_dice(cube_db):
    assert sum(r["sessions"] for r in olap.slice(cube_db, "Pune")) == 3
    assert olap.slice(cube_db, "Mumbai") == []
    both = olap.dice(cube_db, ["Pune", "Bangalore"], ["DC_CCS2", "Bharat_AC001"])
    assert sum(r["sessions"] for r in both) == 4
    wk = olap.dice(cube_db, ["Pune", "Bangalore"], ["DC_CCS2", "Bharat_AC001"], weekend=True)
    assert sum(r["sessions"] for r in wk) == 2
    wd = olap.dice(cube_db, ["Pune"], ["DC_CCS2"], weekend=False)
    assert sum(r["sessions"] for r in wd) == 2 and wd[0]["_id"] == {"city": "Pune", "connector_type": "DC_CCS2"}


def test_pivot_has_city_columns(cube_db):
    row = next(r for r in olap.pivot_hour_by_city(cube_db) if r["hour"] == 19)
    assert row["Pune"] == 1 and "Bangalore" not in row


def test_cube_has_all_grouping_sets_and_consistent_totals(cube_db):
    rows = olap.cube_like(cube_db)
    assert len({r["grouping"] for r in rows}) == 8                          # 2^3 grouping sets
    grand = [r for r in rows if r["grouping"] == "grand_total"]
    assert len(grand) == 1 and grand[0]["sessions"] == 4
    for g in {r["grouping"] for r in rows}:                                 # every level sums to the grand total
        assert sum(r["sessions"] for r in rows if r["grouping"] == g) == 4
    by_city = {r["city"]: r["sessions"] for r in rows if r["grouping"] == "city"}
    assert by_city == {"Pune": 3, "Bangalore": 1} and all(r["connector_type"] is None for r in rows if r["grouping"] == "city")


def test_mom_growth_uses_previous_month(cube_db):
    g = {(r["_id"]["y"], r["_id"]["m"]): r for r in olap.month_over_month_growth(cube_db)}
    assert g[(2023, 12)]["mom_pct"] is None                                 # first month has no previous
    assert g[(2024, 1)]["energy_kwh"] == 200 and g[(2024, 1)]["mom_pct"] == 1900.0   # 10 -> 200 kWh
    assert g[(2024, 2)]["mom_pct"] == -25.0                                 # 200 -> 150 kWh


# ── archive ──────────────────────────────────────────────────────────────────

def test_archive_moves_only_old_sessions(cube_db):
    as_of = datetime(2024, 2, 15)
    # cutoff = 2024-01-15: the Dec 30 and the two Jan 3 sessions are older, the Feb 10 one is not
    assert archive_old_sessions(cube_db, months=1, as_of=as_of, dry_run=True) == 3
    assert cube_db.charging_sessions.count_documents({}) == 4                           # dry run changes nothing
    assert archive_old_sessions(cube_db, months=1, as_of=as_of) == 3
    assert cube_db.charging_sessions.count_documents({}) == 1
    assert cube_db.sessions_archive.count_documents({}) == 3


# ── galaxy join, service procedure, load counts ─────────────────────────────

def test_downtime_vs_sessions_joins_both_facts(cube_db):
    sid = cube_db.stations.find_one({"name": "A"})["_id"]
    cube_db.fact_station_downtime.insert_one({"station_id": sid, "connector_id": None, "city": "Pune",
        "start_time": datetime(2024, 1, 3, 20), "end_time": datetime(2024, 1, 4, 8),
        "duration_hours": 12.0, "cause": "repeated_failure", "is_open": False})
    row = next(r for r in olap.downtime_vs_sessions(cube_db) if r["_id"] == {"city": "Pune", "y": 2024, "m": 1})
    assert row["sessions"] == 2 and row["downtime_hours"] == 12.0 and row["faults"] == 1


def test_update_station_status_is_scd2(db):
    sid, _ = add_station(db, "A", 73.85, 18.52)
    assert update_station_status(db, sid, "maintenance", at=datetime(2024, 1, 1)) is True
    assert update_station_status(db, sid, "maintenance") is False                    # unchanged -> no new row
    assert update_station_status(db, sid, "active", at=datetime(2024, 2, 1)) is True
    rows = list(db.station_status_history.find({"station_id": sid}).sort("valid_from", 1))
    assert [r["status"] for r in rows] == ["maintenance", "active"]
    assert rows[0]["valid_to"] == rows[1]["valid_from"] and rows[1]["valid_to"] is None
    with pytest.raises(ValueError):
        update_station_status(db, sid, "exploded")


def test_insert_session_derives_duration(db):
    sid, cid = add_station(db, "A", 73.85, 18.52)
    veh, usr = db.vehicles.find_one()["_id"], db.users.find_one()["_id"]
    t0 = datetime(2024, 5, 1, 10, 0)
    sess_id, _ = insert_session(db, {"station_id": sid, "connector_id": cid, "vehicle_id": veh, "user_id": usr,
        "start_time": t0, "end_time": t0 + timedelta(minutes=45), "energy_kwh": 5.0, "status": "completed",
        "location": {"type": "Point", "coordinates": [73.85, 18.52]}, "station_city": "Pune", "connector_type": "DC_CCS2"})
    assert db.charging_sessions.find_one({"_id": sess_id})["duration_min"] == 45.0


def test_loader_counts_real_inserts_and_logs_rejects(db, tmp_path, monkeypatch):
    """insert_logged must return the REAL number stored (validator rejections are logged, not counted)."""
    import data_generator.generate_sessions as g
    monkeypatch.setattr(g, "REJECT_LOG", str(tmp_path / "rejects.log"))
    sid, cid = add_station(db, "A", 73.85, 18.52)
    docs = g.gen_vehicles(20)
    docs[3]["battery_kwh"] = 0          # violates validator minimum 1
    docs[7]["battery_kwh"] = -5
    stored = g.insert_logged(db["vehicles"], docs, "vehicles")
    assert stored == 18 and db.vehicles.count_documents({"battery_kwh": {"$in": [0, -5]}}) == 0
    log = open(tmp_path / "rejects.log").read()
    assert log.count("vehicles") == 2 and "code=121" in log        # 121 = document failed validation


def test_generator_produces_requested_count_and_fault_targets():
    import random
    import numpy as np
    import data_generator.generate_sessions as g
    g._CTX.clear()
    random.seed(7); g.rng = np.random.default_rng(7)                    # deterministic: not order-dependent
    syn = g.gen_stations(25)                                             # 200 stations, as in the real run
    conns = g.gen_connectors(syn)
    veh = g.gen_vehicles(5); usr = g.gen_users(5)
    tariffs = [{"_id": ObjectId(), "name": n, "peak_rate": v["peak_rate"], "offpeak_rate": v["offpeak_rate"]}
               for n, v in DEFAULT_TARIFFS.items()]
    docs = g.gen_sessions(20000, syn, conns, veh, usr, tariffs)
    assert len(docs) == 20000                                            # generated count == requested count
    assert all(d["time_key"] == int(d["start_time"].strftime("%Y%m%d%H")) for d in docs)
    bad = [d for d in docs if d["status"] in ("failed", "interrupted")]
    assert 0.01 * len(docs) < len(bad) < 0.06 * len(docs)                # spec: 2-3% failed/interrupted (loose bound)
    from collections import Counter
    worst = sum(n for _, n in Counter(d["connector_id"] for d in bad).most_common(g.N_PROBLEM_CONNECTORS))
    assert worst >= 0.7 * len(bad)                                       # failures cluster on the problem connectors


# ── demo script label ───────────────────────────────────────────────────────

def _load_script(name):
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", f"{name}.py")
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_only_open_history_row_is_labelled_current():
    label = _load_script("demo_trigger").row_label
    assert label({"valid_to": None, "reason": "normal"}) == "current"
    assert label({"valid_to": datetime(2024, 1, 1), "reason": "current"}) == "normal"      # legacy closed row
    assert label({"valid_to": datetime(2024, 1, 1), "reason": "fault:abc"}) == "fault:abc"


# ── live simulation ──────────────────────────────────────────────────────────

def _sim_ctx(db, n=2):
    import random
    from services import live_sim
    stations, conns = {}, []
    for i in range(n):
        sid, cid = add_station(db, f"S{i}", 73.85 + i / 100, 18.52)
        db.stations.update_one({"_id": sid}, {"$set": {"source": "synthetic"}})
        stations[sid] = db.stations.find_one({"_id": sid})
        conns.append(db.connectors.find_one({"_id": cid}))
    return live_sim, random.Random(1), {"stations": stations, "conns": conns, "problem": conns[:1],
                                         "vehicles": list(db.vehicles.find()), "users": list(db.users.find())}


def test_live_tick_goes_through_insert_path(db):
    live_sim, rng, ctx = _sim_ctx(db)
    r = live_sim.tick(db, ctx, rng, burst_prob=0.0)
    doc = db.charging_sessions.find_one({"simulated": True})
    assert r["sessions"] == 1 and doc["status"] == "completed"
    assert doc["cost_inr"] > 0 and doc["time_key"] > 2020000000 and doc["tariff_rate"] in (4.5, 7.0, 7.5, 9.0, 12.0, 14.0)


def test_live_burst_raises_fault_and_stats_see_it(db):
    live_sim, rng, ctx = _sim_ctx(db)
    r = live_sim.tick(db, ctx, rng, burst_prob=1.0)
    assert r["sessions"] == 3 and len(r["faults"]) == 1
    stats = live_sim.live_stats(db)
    assert stats["open_faults"] == 1 and stats["stations_in_maintenance"] == 1 and stats["sessions_last_hour"] == 3
    # the station in maintenance receives no further normal sessions
    for _ in range(10):
        live_sim.tick(db, ctx, rng, burst_prob=0.0)
    down = ctx["problem"][0]["station_id"]
    assert db.charging_sessions.count_documents({"station_id": down}) == 3


def test_live_repair_and_cleanup_restore_state(db):
    from datetime import timezone
    live_sim, rng, ctx = _sim_ctx(db)
    live_sim.tick(db, ctx, rng, burst_prob=1.0)
    assert live_sim.repair_old_faults(db, older_than_s=0) == 1
    assert live_sim.live_stats(db)["open_faults"] == 0 and db.stations.count_documents({"status": "maintenance"}) == 0
    live_sim.tick(db, ctx, rng, burst_prob=1.0)                      # second burst after the repair
    assert live_sim.cleanup(db) > 0
    assert db.charging_sessions.count_documents({}) == 0 and db.charger_faults.count_documents({}) == 0
    assert db.stations.count_documents({"status": "maintenance"}) == 0


# ── capacity planning ───────────────────────────────────────────────────────

def test_reliability_score_formula_and_floor():
    assert olap.reliability_score(0, 0) == 100.0
    assert olap.reliability_score(10, 3) == 84.0            # 100 - 10 - 2*3
    assert olap.reliability_score(70, 30) == 0.0            # floored at 0


def test_recommendation_rules():
    assert olap.recommendation("over_used", 95) == "Add chargers"
    assert olap.recommendation("over_used", 60) == "Fix reliability, then add chargers"
    assert olap.recommendation("normal", 30) == "Repair / replace chargers first"
    assert olap.recommendation("under_used", 90).startswith("Under-used")


def test_capacity_planning_ranks_and_classifies(db):
    busy, c1 = add_station(db, "busy", 73.85, 18.52)
    quiet, c2 = add_station(db, "quiet", 73.86, 18.53)
    for i in range(10):
        session(db, busy, c1, datetime(2024, 3, 1, 9, i), fire_rule=False)
    session(db, quiet, c2, datetime(2024, 3, 1, 9, 0), fire_rule=False)
    for i in range(3):                                                  # quiet station also fails (3 in 24h -> 1 fault)
        session(db, quiet, c2, datetime(2024, 3, 5, 9, i), "failed")
    rows = olap.capacity_planning(db)
    assert [r["station"] for r in rows] == ["busy", "quiet"]            # ranked by utilization
    by = {r["station"]: r for r in rows}
    assert by["busy"]["class"] == "over_used" and by["busy"]["recommendation"] == "Add chargers"
    assert by["quiet"]["class"] == "under_used" and by["quiet"]["repeated_faults"] == 1
    assert by["quiet"]["failure_rate_pct"] == 75.0                      # 3 failures of 4 sessions
    assert by["quiet"]["reliability_score"] == 23.0                     # 100 - 75 - 2
    assert by["quiet"]["recommendation"] == "Repair / replace chargers first"


# ── forecast and pricing ─────────────────────────────────────────────────────

def _weekly(n_days=120, pattern=(10, 12, 11, 13, 20, 30, 25)):
    import pandas as pd
    idx = pd.date_range("2024-01-01", periods=n_days, freq="D")
    return pd.Series([pattern[d.day_of_week] for d in idx], index=idx, dtype=float)


def test_seasonal_forecast_reproduces_weekly_pattern():
    from pipelines import forecast as fc
    s = _weekly()
    f = fc.seasonal_naive_forecast(s, 14)
    assert len(f) == 14 and f.index[0] == s.index[-1] + __import__("pandas").Timedelta(days=1)
    expected = [(10, 12, 11, 13, 20, 30, 25)[d.day_of_week] for d in f.index]
    assert [round(v, 6) for v in f] == pytest.approx(expected, rel=1e-9)


def test_backtest_perfect_on_periodic_series_and_beats_flat_baseline():
    from pipelines import forecast as fc
    b = fc.backtest(_weekly(), 30)
    assert b["mape"] < 1e-6 and b["baseline_mape"] > 10 and len(b["actual"]) == 30


def test_mape_ignores_zero_actuals():
    import pandas as pd
    from pipelines import forecast as fc
    a = pd.Series([100.0, 0.0, 50.0]); f = pd.Series([90.0, 5.0, 60.0])
    assert fc.mape(a, f) == pytest.approx((10 + 20) / 2)


def test_pricing_rules_and_revenue_estimate():
    import pandas as pd
    from pipelines import forecast as fc
    assert fc.suggested_change_pct(1.6, 0.6) == 10.0 and fc.suggested_change_pct(1.15, 0.6) == 5.0
    assert fc.suggested_change_pct(0.55, 0.6) == -10.0 and fc.suggested_change_pct(0.9, 0.6) == 0.0
    h = pd.DataFrame({"hour": range(4), "energy_kwh": [100.0, 100.0, 100.0, 400.0],
                      "revenue_inr": [1000.0, 1000.0, 1000.0, 4000.0]})
    t = fc.pricing_table(h, days=1, elasticity=-0.5).set_index("hour")
    assert t.loc[3, "suggested_change_pct"] == 10.0                                   # 400 / mean 175 = 2.3x
    assert t.loc[3, "est_revenue_change_per_day"] == pytest.approx(4000 * 1.1 * 0.95 - 4000)   # +180
    assert t.loc[0, "suggested_change_pct"] == -10.0 and t.loc[0, "est_revenue_change_per_day"] < 0   # inelastic: discount loses


def test_daily_energy_by_city_fills_missing_days(cube_db):
    from pipelines import forecast as fc
    w = fc.daily_energy_by_city(cube_db)
    assert set(w.columns) == {"Pune", "Bangalore"}
    assert len(w) == (datetime(2024, 2, 10) - datetime(2023, 12, 30)).days + 1        # every day present
    assert w.loc["2024-01-03", "Pune"] == 200 and w.loc["2024-01-10", "Pune"] == 0


# ── resumable ingestion ──────────────────────────────────────────────────────

class _Resp:
    def __init__(self, data, status=200):
        self._d, self.status_code, self.ok, self.headers = data, status, status < 400, {}

    def json(self):
        return self._d


def _fake_api(pages_by_state, fail_after=None, log=None):
    """Fake BEE API: pages_by_state = {state: n_pages}; 2 stations per page; optional drop after N calls."""
    import requests
    calls = {"n": 0}

    def get(url, params=None, timeout=None):
        calls["n"] += 1
        if fail_after is not None and calls["n"] > fail_after:
            raise requests.ConnectionError("drop")
        st, pg = params["state"], params["page"]
        if log is not None:
            log.append((st, pg))
        total = pages_by_state.get(st, 1)
        items = [] if pg > total else [{"id": f"{st}-{pg}-{i}", "latitude": 18.5, "longitude": 73.8, "state": st,
                  "city": "C", "address": f"addr {st} {pg} {i}",
                  "chargers": [{"charger_kw": 22, "guns": [{"standard": "CCS2", "kw": 22}]}]} for i in range(2)]
        return _Resp({"data": items, "meta": {"total_pages": total}})
    return get


@pytest.fixture()
def ir(monkeypatch):
    from ingestion import ingest_real
    monkeypatch.setattr(ingest_real.time, "sleep", lambda s: None)      # no rate delay in tests
    return ingest_real


def test_ingest_bee_full_run_then_skip(db, ir):
    log = []
    assert ir.ingest_bee(db, states=["Alpha"], get=_fake_api({"Alpha": 3}, log=log)) == 6
    assert db.ingest_state.find_one({"_id": "bee:Alpha"})["done"] is True
    assert db.stations.count_documents({"source": "BEE_2024"}) == 6 and len(log) == 3
    log.clear()
    ir.ingest_bee(db, states=["Alpha"], get=_fake_api({"Alpha": 3}, log=log))
    assert log == []                                                      # finished state is skipped, no API calls


def test_ingest_bee_resumes_after_interruption(db, ir):
    ir.ingest_bee(db, states=["Alpha"], get=_fake_api({"Alpha": 4}, fail_after=2))
    st = db.ingest_state.find_one({"_id": "bee:Alpha"})
    assert st["page"] == 2 and st["done"] is False and db.stations.count_documents({}) == 4
    log = []
    ir.ingest_bee(db, states=["Alpha"], get=_fake_api({"Alpha": 4}, log=log))
    assert [p for _, p in log] == [3, 4]                                  # continues at page 3, not page 1
    assert db.stations.count_documents({}) == 8 and db.ingest_state.find_one({"_id": "bee:Alpha"})["done"]


def test_ingest_bee_existing_state_is_skipped_and_restart_overrides(db, ir):
    db.stations.insert_one({"name": "x", "city": "c", "state": "Beta", "status": "active", "source": "BEE_2024",
                            "valid_from": datetime(2024, 1, 1), "location": {"type": "Point", "coordinates": [1, 1]}})
    log = []
    ir.ingest_bee(db, states=["Beta"], get=_fake_api({"Beta": 1}, log=log))
    assert log == []                                                      # already in database -> done
    ir.ingest_bee(db, states=["Beta"], restart=True, get=_fake_api({"Beta": 1}, log=log))
    assert log == [("Beta", 1)]


def test_ingest_bescom_marks_hardcoded_source_and_migrates_old_label(db, ir):
    db.analytics_summary.insert_one({"source": "BESCOM_OpenCity", "fiscal_year": "2022-23", "period": "2022-23"})
    ir.ingest_bescom(db)
    ir.ingest_bescom(db)                                                  # idempotent
    docs = list(db.analytics_summary.find({"data_grain": "annual_utility"}))
    assert len(docs) == 3 and {d["source"] for d in docs} == {ir.BESCOM_SOURCE}
    assert "hard-coded" in ir.BESCOM_SOURCE and all("hard-coded" in d["values_note"] for d in docs)


# ── export / import (Atlas migration fallback) ──────────────────────────────

def test_export_import_roundtrip_keeps_docs_indexes_and_validator(db, tmp_path):
    exp = _load_script("export_db")
    add_station(db, "A", 73.85, 18.52)
    add_station(db, "B", 73.90, 18.55)
    db.charger_faults.insert_one({"connector_id": ObjectId(), "station_id": ObjectId(), "detected_at": datetime(2024, 1, 1),
                                  "fault_type": "repeated_failure", "resolved": False})
    meta = exp.export_db(db, str(tmp_path))
    assert meta["stations"]["count"] == 2 and (tmp_path / "stations.jsonl").exists()
    target = db.client[db.name + "_copy"]
    try:
        counts = exp.import_db(target, str(tmp_path))
        assert counts["stations"] == 2 and counts["connectors"] == 2 and counts["charger_faults"] == 1
        a = db.stations.find_one({"name": "A"}); b = target.stations.find_one({"name": "A"})
        assert a == b                                                         # ObjectId, dates, GeoJSON survive
        names = lambda d, c: {i["name"] for i in d[c].list_indexes()}
        assert names(db, "charging_sessions") == names(target, "charging_sessions")
        ix = {i["name"]: i for i in target.charger_faults.list_indexes()}
        assert any(i.get("unique") and "partialFilterExpression" in i for i in ix.values())    # open-fault index kept
        opts = target.command("listCollections", filter={"name": "stations"})["cursor"]["firstBatch"][0]["options"]
        assert "validator" in opts                                            # validator kept
        with pytest.raises(SystemExit):
            exp.import_db(target, str(tmp_path))                              # refuses to overwrite without --drop
        exp.import_db(target, str(tmp_path), drop=True)
        assert target.stations.count_documents({}) == 2
    finally:
        db.client.drop_database(target.name)


# ── deployment: DEMO_MODE, read-only user, page guards ──────────────────────

def test_as_bool_accepts_secrets_and_env_spellings():
    from services.runtime import as_bool
    assert as_bool(True) and as_bool("true") and as_bool("TRUE") and as_bool("1") and as_bool(" yes ") and as_bool(1)
    assert not as_bool(False) and not as_bool("false") and not as_bool("0") and not as_bool("") and not as_bool(0)
    assert as_bool(None) is False and as_bool(None, default=True) is True


def test_write_error_messages_are_clear_and_leak_nothing():
    from pymongo.errors import OperationFailure
    from services.runtime import is_permission_error, write_error_message
    local = OperationFailure('not authorized on ev_charging_dw to execute command { insert: "charger_faults" }', code=13)
    atlas = OperationFailure("user is not allowed to do action [insert] on [ev_charging_dw.charger_faults]", code=8000,
                             details={"codeName": "AtlasError"})
    other = OperationFailure("bad pipeline", code=2, details={"codeName": "BadValue"})
    assert is_permission_error(local) and is_permission_error(atlas) and not is_permission_error(other)
    assert not is_permission_error(ValueError("not authorized"))            # only server refusals count
    assert "read-only" in write_error_message("Scan", local) and "read-only" in write_error_message("Scan", atlas)
    assert write_error_message("Scan", other) == "Scan failed: the server refused the operation (BadValue)."
    msg = write_error_message("Scan", ConnectionError("mongodb+srv://user:secret@host"))
    assert msg == "Scan failed (ConnectionError)." and "secret" not in msg


def test_collection_state_missing_empty_ok(db):
    from services.runtime import collection_state
    assert collection_state(db, "no_such_collection") == "missing"
    assert collection_state(db, "stations") == "empty"                       # created by create_schema
    add_station(db, "A", 73.85, 18.52)
    assert collection_state(db, "stations") == "ok"


DASHBOARD = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "dashboard.py")


def _app(db, monkeypatch, demo=None, env_demo=None):
    """AppTest of the dashboard against the throwaway database; demo = st.secrets value, env_demo = env value."""
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv("DB_NAME", db.name)
    monkeypatch.delenv("DEMO_MODE", raising=False)
    if env_demo is not None:
        monkeypatch.setenv("DEMO_MODE", env_demo)
    at = AppTest.from_file(DASHBOARD, default_timeout=60)
    if demo is not None:
        at.secrets["DEMO_MODE"] = demo
    return at.run()


def _goto(at, page):
    at.sidebar.radio[0].set_value(page).run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def _button(at, label):
    return next(b for b in at.button if b.label == label)


def test_demo_mode_disables_every_write_button(db, monkeypatch):
    from pipelines import fault_detection
    calls = []
    monkeypatch.setattr(fault_detection, "scan_and_detect", lambda *a, **k: calls.append(1) or 0)
    at = _app(db, monkeypatch, demo=True)
    assert not at.exception
    assert not _demo_wording(at)                                            # setting enforced, label not shown
    _goto(at, "Fault monitoring")
    assert _button(at, "Run fault detection scan").disabled
    _button(at, "Run fault detection scan").click().run()                  # even a forced click writes nothing
    assert calls == [] and db.charger_faults.count_documents({}) == 0
    _goto(at, "Performance")
    assert _button(at, "Refresh analytics_summary").disabled
    _button(at, "Refresh analytics_summary").click().run()
    assert "analytics_summary" not in db.list_collection_names() or db.analytics_summary.count_documents({}) == 0


def _demo_wording(at):
    """Every visible text element that mentions demo mode (there should be none)."""
    texts = [e.value for e in list(at.caption) + list(at.markdown) + list(at.info) + list(at.warning)]
    return [t for t in texts if "demo mode" in str(t).lower()]


def test_demo_mode_read_from_environment(db, monkeypatch):
    at = _goto(_app(db, monkeypatch, env_demo="true"), "Fault monitoring")
    assert _button(at, "Run fault detection scan").disabled and not _demo_wording(at)
    at = _goto(_app(db, monkeypatch), "Fault monitoring")                    # default: off
    assert not _button(at, "Run fault detection scan").disabled


def test_normal_mode_scan_still_writes(db, monkeypatch):
    sid, cid = add_station(db, "A", 73.85, 18.52)
    from datetime import timezone
    now = datetime.now(timezone.utc).replace(tzinfo=None)                  # stored dates are naive UTC
    for i in range(3):                                                      # 3 failures in 24 h, rule not fired yet
        session(db, sid, cid, now - timedelta(hours=3 - i), "failed", fire_rule=False)
    at = _goto(_app(db, monkeypatch, demo=False), "Fault monitoring")
    assert not _button(at, "Run fault detection scan").disabled
    _button(at, "Run fault detection scan").click().run()
    assert not at.exception
    assert db.charger_faults.count_documents({"resolved": False}) == 1
    assert any("1 new fault" in s.value for s in at.success)


def test_read_only_user_gets_message_not_traceback(db, monkeypatch):
    from pymongo.errors import OperationFailure
    from pipelines import fault_detection

    def refuse(*a, **k):
        raise OperationFailure('not authorized on ev to execute command { insert: "charger_faults" }', code=13)
    monkeypatch.setattr(fault_detection, "scan_and_detect", refuse)
    at = _goto(_app(db, monkeypatch), "Fault monitoring")
    _button(at, "Run fault detection scan").click().run()
    assert not at.exception
    assert any("read-only" in e.value for e in at.error)


PAGES = ["Overview", "Time analytics", "Peak load", "Station utilization", "Geospatial map", "Fault monitoring",
         "Performance", "Real consumption", "Live monitor", "Capacity planning", "Forecast"]


def test_every_page_loads_on_empty_database_in_demo_mode(db, monkeypatch):
    """Reachable database, collections empty: every page shows a message instead of crashing."""
    at = _app(db, monkeypatch, demo=True)
    assert not at.exception
    for page in PAGES:
        _goto(at, page)


def test_page_guard_explains_missing_collection(db, monkeypatch):
    db.drop_collection("charging_sessions")
    at = _goto(_app(db, monkeypatch, demo=True), "Time analytics")
    assert any("`charging_sessions` collection is missing" in i.value for i in at.info)
    _goto(at, "Capacity planning")
    assert any("`charging_sessions` collection is missing" in i.value for i in at.info)


def test_geospatial_utilization_mode_without_sessions(db, monkeypatch):
    add_station(db, "A", 73.85, 18.52)
    at = _goto(_app(db, monkeypatch, demo=True), "Geospatial map")
    next(r for r in at.radio if r.label == "Colour stations by").set_value("Utilization (synthetic stations)").run()
    assert not at.exception
    assert any("no utilization to map" in i.value for i in at.info)


# ── Atlas free tier: time-series collection refused ─────────────────────────

class _RefusingDB:
    """Stands in for a cluster that refuses $out to a time-series collection (or drops the connection).
    Everything except the $out aggregation goes to the real database `real`, if given."""
    def __init__(self, exc, real=None):
        self.exc, self.real, self.name = exc, real, getattr(real, "name", "refusing")

    def __getitem__(self, coll):
        return self

    def aggregate(self, *a, **k):
        raise self.exc

    def drop_collection(self, name):
        if self.real is not None:
            self.real.drop_collection(name)


def test_timeseries_refusal_is_skipped_with_one_message(caplog):
    from pymongo.errors import OperationFailure
    from pipelines import views
    refused = OperationFailure("$out with 'timeseries' is not allowed on this tier", code=8000,
                               details={"codeName": "AtlasError"})
    with caplog.at_level("WARNING", logger="pipelines.views"):
        assert views.build_timeseries_collection(_RefusingDB(refused)) is None
    assert [r.getMessage() for r in caplog.records] == [
        "time-series collection not available on this cluster, skipped (OperationFailure)"]


def test_timeseries_connection_drop_cleans_up_and_view_still_builds(cube_db, caplog):
    """Atlas free tier closes the connection (AutoReconnect): skip, drop the half-built collection, go on."""
    from pymongo.errors import AutoReconnect
    from pipelines import views
    cube_db.create_collection(views.TS_COLL, timeseries={"timeField": "start_time"})   # half-created
    with caplog.at_level("WARNING", logger="pipelines.views"):
        assert views.build_timeseries_collection(_RefusingDB(AutoReconnect("connection closed"), cube_db)) is None
    assert [r.getMessage() for r in caplog.records] == [
        "time-series collection not available on this cluster, skipped (AutoReconnect)"]
    assert views.TS_COLL not in cube_db.list_collection_names()
    assert views.build_on_demand_view(cube_db) == "v_monthly_revenue"                  # the rest continues
    assert len(list(cube_db.v_monthly_revenue.find())) > 0


def test_timeseries_build_and_detection(cube_db):
    from pipelines import views
    assert views.timeseries_available(cube_db) is False
    assert views.build_timeseries_collection(cube_db) == 4
    assert views.timeseries_available(cube_db) is True


def test_performance_reports_config_c_unavailable_without_error(cube_db):
    from pipelines import performance as perf
    res = {r["query"]: r for r in perf.run_all(cube_db)}
    c = next(r for q, r in res.items() if "config C" in q)
    assert c == {"query": c["query"], "unavailable": "Config C (time-series collection): not available on this cluster."}
    rng = next(r for q, r in res.items() if q.startswith("start_time range"))
    assert rng["without_index"]["winning_plan"] == "COLLSCAN"          # explain works (real numbers, no N/A)


def test_performance_config_c_measured_when_available(cube_db):
    from pipelines import performance as perf, views
    views.build_timeseries_collection(cube_db)
    c = perf.compare_timeseries_range(cube_db)
    assert "unavailable" not in c and c["timeseries_C"]["time_ms"] is not None


def test_performance_page_hides_config_c_when_missing(db, monkeypatch):
    at = _goto(_app(db, monkeypatch, demo=True), "Performance")
    assert any("Config C (time-series collection): not available on this cluster" in i.value for i in at.info)
    assert "C" not in set(at.dataframe[0].value["config"])
    _button(at, "Run performance benchmarks").click().run()              # read-only: allowed in demo mode
    assert not at.exception


# ── Overview KPIs (single pass) ─────────────────────────────────────────────

def test_kpi_overview_totals_and_range(cube_db):
    sid, cid = add_station(cube_db, "C", 73.9, 18.6)
    session(cube_db, sid, cid, datetime(2024, 1, 5, 12), "failed", fire_rule=False)
    k = olap.kpi_overview(cube_db)
    assert k["total_sessions"] == 4 and k["total_energy_kwh"] == 360 and k["total_faults"] == 1
    assert k["active_stations"] == 3 and k["avg_energy_kwh"] == 90 and k["avg_duration_min"] == 30
    assert k["total_revenue_inr"] == sum(d["cost_inr"] for d in cube_db.charging_sessions.find({"status": "completed"}))
    jan = olap.kpi_overview(cube_db, datetime(2024, 1, 1), datetime(2024, 2, 1))
    assert jan["total_sessions"] == 2 and jan["total_faults"] == 1 and jan["active_stations"] == 2
    none = olap.kpi_overview(cube_db, datetime(2030, 1, 1), datetime(2031, 1, 1))
    assert none == {}
    only_failed = olap.kpi_overview(cube_db, datetime(2024, 1, 5), datetime(2024, 1, 6))
    assert only_failed["total_sessions"] == 0 and "avg_duration_min" not in only_failed


def test_cached_overview_follows_the_date_filter(cube_db, monkeypatch):
    from datetime import date
    at = _app(cube_db, monkeypatch, demo=True)
    sessions = lambda: next(m.value for m in at.metric if m.label == "Sessions")
    assert sessions() == "4"
    at.date_input[0].set_value((date(2024, 1, 1), date(2024, 1, 31))).run()
    assert sessions() == "2"                                                # new filter -> new cache entry
    at.date_input[0].set_value((date(2022, 1, 1), date(2024, 12, 31))).run()
    assert sessions() == "4"


def test_geospatial_utilization_mode_with_sessions(cube_db, monkeypatch):
    """Regression: the cached station lookup must not take ObjectIds (UnhashableParamError)."""
    at = _goto(_app(cube_db, monkeypatch, demo=False), "Geospatial map")
    next(r for r in at.radio if r.label == "Colour stations by").set_value("Utilization (synthetic stations)").run()
    assert not at.exception, [e.value for e in at.exception]
    assert not any("no utilization to map" in i.value for i in at.info)


def test_repo_root_streamlit_config_matches_project_config():
    """Streamlit Cloud starts in the repository root and reads .streamlit/config.toml from there."""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    root = os.path.join(here, "..", "..", ".streamlit", "config.toml")
    if not os.path.exists(root):
        pytest.skip("not in the full repository layout")
    settings = lambda p: [l.strip() for l in open(p, encoding="utf-8") if l.strip() and not l.lstrip().startswith("#")]
    assert settings(root) == settings(os.path.join(here, ".streamlit", "config.toml"))


# ── palette (app/theme.py) ──────────────────────────────────────────────────

def test_palette_text_meets_wcag_aa():
    from app import theme as t
    for fg in (t.TEXT, t.TEXT2, t.MUTED_TEXT):                   # body text, captions, footer/ticks
        for bg in (t.OAT, t.CARD):
            assert t.contrast(fg, bg) >= 4.5, (fg, bg)
    assert t.contrast(t.EMERALD, t.OAT) >= 4.5                   # primary colour is used for links/controls
    assert t.contrast(t.CORAL, t.OAT) >= 3.0                     # coral: graphics only (non-text AA)
    assert round(t.contrast("#FFFFFF", "#000000"), 1) == 21.0


def test_streamlit_config_uses_the_palette():
    from app import theme as t
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = open(os.path.join(here, ".streamlit", "config.toml"), encoding="utf-8").read()
    for key, val in (("base", "light"), ("primaryColor", t.EMERALD), ("backgroundColor", t.OAT),
                     ("secondaryBackgroundColor", t.CARD), ("textColor", t.TEXT)):
        assert f'{key} = "{val}"' in cfg, key


def test_forecast_page_has_quiet_simulated_caption(cube_db, monkeypatch):
    at = _goto(_app(cube_db, monkeypatch, demo=True), "Forecast")
    assert any(c.value == "Based on simulated charging sessions." for c in at.caption)
    assert not any("synthetic" in w.value.lower() for w in at.warning)


# ── loading experience (splash, skeletons) ──────────────────────────────────

def _html(at):
    return [str(m.value) for m in at.markdown]


def test_splash_shown_once_per_session_and_cleared(cube_db, monkeypatch):
    at = _app(cube_db, monkeypatch, demo=True)
    assert not at.exception
    assert at.session_state["_splash_shown"] is True
    assert not any('class="ev-splash"' in h for h in _html(at))            # removed once the page was drawn
    at.run()                                                                # a rerun never shows it again
    assert not any('class="ev-splash"' in h for h in _html(at))


def test_no_skeleton_left_after_any_page_loads(cube_db, monkeypatch):
    import streamlit as st
    st.cache_data.clear()                                                   # cold: every block draws a skeleton
    at = _app(cube_db, monkeypatch, demo=True)
    for page in PAGES:
        _goto(at, page)
        assert not any('class="ev-skel-wrap"' in h for h in _html(at)), page
        assert not any('class="ev-splash"' in h for h in _html(at)), page


def test_splash_cleared_when_a_page_stops_early(db, monkeypatch):
    db.drop_collection("charging_sessions")                                 # guard() stops the page
    at = _app(db, monkeypatch, demo=True)
    assert any("collection is missing" in i.value for i in at.info)
    assert not any('class="ev-splash"' in h for h in _html(at))


# ── performance: materialized-view reads give the same results as the raw pipelines ──

def _same(a, b):
    """Rows equal, floats compared to 1e-9 (sums run in a different order)."""
    if isinstance(a, dict):
        return isinstance(b, dict) and list(a) == list(b) and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return isinstance(b, list) and len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    if isinstance(a, float) or isinstance(b, float):
        return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))
    return a == b


# outputs sorted by a measure (sessions, utilization): rows with equal values may come in any order, in the raw
# pipelines too, so these are compared as sets and checked to be sorted
_RANKED = {"city_rollup": "sessions", "connector_type_breakdown": "sessions", "station_utilization": "sessions",
           "station_utilization_pct": "utilization_pct"}


def _same_result(name, a, b):
    if name in _RANKED:
        f = _RANKED[name]
        assert [r[f] for r in a] == sorted((r[f] for r in a), reverse=True), name
        a, b = sorted(a, key=lambda r: str(r["_id"])), sorted(b, key=lambda r: str(r["_id"]))
    return _same(a, b)


MV_PAIRS = [("city_rollup", olap.city_rollup), ("sessions_by_hour", olap.sessions_by_hour),
            ("sessions_by_day", olap.sessions_by_day), ("sessions_by_month", olap.sessions_by_month),
            ("window_7day_avg", olap.window_7day_avg), ("connector_type_breakdown", olap.connector_type_breakdown),
            ("station_utilization", olap.station_utilization),
            ("station_utilization_pct", olap.station_utilization_pct)]


@pytest.fixture()
def mv_db(cube_db):
    from pipelines.views import refresh_all_views
    sid, cid = add_station(cube_db, "C", 77.2, 28.6, city="Delhi", ctype="AC_Type2")
    for i, k in enumerate((12.5, 30.25, 7.75)):                      # uneven floats, a third city
        session(cube_db, sid, cid, datetime(2024, 3, 2 + i, 7 + i), kwh=k, city="Delhi", ctype="AC_Type2",
                fire_rule=False)
    session(cube_db, sid, cid, datetime(2024, 3, 9, 10), "failed", fire_rule=False)   # not in the views
    refresh_all_views(cube_db)
    return cube_db


def test_mv_reads_equal_raw_pipelines(mv_db):
    from pipelines import mv_reads as mv
    for name, raw in MV_PAIRS:
        assert mv.fresh(mv_db, {"sessions_by_hour": mv.HOURLY}.get(name, mv.DAILY)), name
        assert _same_result(name, getattr(mv, name)(mv_db), raw(mv_db)), name
    import pandas as pd
    from pipelines import forecast as fc
    pd.testing.assert_frame_equal(mv.daily_energy_by_city(mv_db), fc.daily_energy_by_city(mv_db))


def test_mv_reads_fall_back_to_raw_when_views_are_stale_or_missing(mv_db, monkeypatch):
    from pipelines import mv_reads as mv
    sid = mv_db.stations.find_one({"name": "A"})["_id"]
    cid = mv_db.connectors.find_one({"station_id": sid})["_id"]
    session(mv_db, sid, cid, datetime(2024, 4, 1, 9), kwh=55, fire_rule=False)   # after the refresh
    assert not mv.fresh(mv_db, mv.MONTHLY)
    for name, raw in MV_PAIRS:
        assert _same_result(name, getattr(mv, name)(mv_db), raw(mv_db)), name           # includes the new session
    mv_db.drop_collection(mv.HOURLY)
    assert not mv.fresh(mv_db, mv.HOURLY)
    assert _same(mv.sessions_by_hour(mv_db), olap.sessions_by_hour(mv_db))


def test_filtered_station_ranking_uses_the_raw_pipeline(mv_db):
    from pipelines import mv_reads as mv
    for kw in ({"cities": ["Pune"]}, {"connector_types": ["AC_Type2"]}, {"weekend": True}):
        assert _same_result("station_utilization", mv.station_utilization(mv_db, 5, **kw),
                            olap.station_utilization(mv_db, 5, **kw)), kw


def test_station_map_points_has_only_the_map_columns(db):
    from pipelines.spatial import station_map_points
    add_station(db, "A", 73.85, 18.52)
    sid, _ = add_station(db, "B", 77.6, 12.9, status="maintenance")
    db.stations.update_one({"_id": sid}, {"$set": {"state": "KA"}})
    pts = station_map_points(db)
    assert set(pts) == {"name", "status", "lat", "lon"}
    assert pts["lat"] == [18.52, 12.9] and pts["lon"] == [73.85, 77.6] and pts["status"] == ["active", "maintenance"]
    assert station_map_points(db, state="KA")["name"] == ["B"]


def test_geospatial_defaults_to_one_state_and_keeps_all_india(cube_db, monkeypatch):
    at = _goto(_app(cube_db, monkeypatch, demo=True), "Geospatial map")
    sel = next(s for s in at.selectbox if s.label == "Filter by state")
    assert sel.value == "Karnataka" and sel.options[-1].startswith("All India (")
    sel.set_value(sel.options[-1]).run()
    assert not at.exception
    assert any(c.value.startswith("2 stations shown") for c in at.caption)


def test_live_monitor_auto_refresh_is_off_by_default(cube_db, monkeypatch):
    at = _goto(_app(cube_db, monkeypatch, demo=True), "Live monitor")
    assert at.toggle[0].label == "Auto-refresh every 5 s" and at.toggle[0].value is False


def test_time_analytics_tabs_load_lazily(cube_db, monkeypatch):
    calls = []
    from pipelines import mv_reads as mv
    for name in ("sessions_by_hour", "sessions_by_day", "sessions_by_month", "window_7day_avg"):
        orig = getattr(mv, name)
        monkeypatch.setattr(mv, name, lambda d, _o=orig, _n=name: calls.append(_n) or _o(d))
    import streamlit as st
    st.cache_data.clear()
    _goto(_app(cube_db, monkeypatch, demo=True), "Time analytics")
    assert calls == ["sessions_by_hour"]                                    # only the open (first) tab ran


# ── sidebar open-fault indicator ────────────────────────────────────────────

def _sidebar_html(at):
    return [str(m.value) for m in at.sidebar.markdown]


def test_sidebar_shows_nothing_without_open_faults(cube_db, monkeypatch):
    at = _app(cube_db, monkeypatch, demo=True)
    assert not at.exception
    assert not any("lamp-row" in h or "open fault" in h for h in _sidebar_html(at))
    assert len(at.sidebar.divider) == 0


def test_sidebar_shows_open_fault_count(db, monkeypatch):
    sid, cid = add_station(db, "A", 73.85, 18.52)
    t0 = datetime(2024, 5, 1, 10, 0)
    for i, status in enumerate(("failed", "interrupted", "failed")):       # 3 failures in 24 h: one open fault
        session(db, sid, cid, t0 + timedelta(hours=i), status)
    at = _app(db, monkeypatch, demo=True)
    assert any('class="lamp-row"' in h and "1 open fault<" in h for h in _sidebar_html(at))
