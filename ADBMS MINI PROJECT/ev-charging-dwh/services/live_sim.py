"""
Live simulation helpers: generate realistic new sessions through the service layer
(so time_key, duration, cost and the fault rule all fire) and read live statistics.

Simulated sessions are marked `simulated: True` so `cleanup` can remove them.
Simulation compresses time: a session is recorded as completed 10-45 min after its start,
with start_time = now - duration, so it appears in "last hour" statistics immediately.
"""
import random
from datetime import datetime, timedelta, timezone
from services.session_service import insert_session, resolve_fault

FAIL = ["failed", "interrupted"]


def utcnow():
    return datetime.now(timezone.utc)


def make_session(station, conn, vehicle, user, now, rng, status="completed"):
    """Build one session document (not yet inserted). Completed: 10-45 min; failed: 1-10 min."""
    if status == "completed":
        dur = float(rng.randint(10, 45))
        kwh = round(min(conn["power_kw"] * dur / 60, vehicle["battery_kwh"] * 0.9), 2)
    else:
        dur = float(rng.randint(1, 10))
        kwh = round(rng.uniform(0, 1.5), 2)
    start = now - timedelta(minutes=dur)
    return {"station_id": station["_id"], "connector_id": conn["_id"], "vehicle_id": vehicle["_id"],
            "user_id": user["_id"], "start_time": start, "end_time": now, "duration_min": dur,
            "energy_kwh": kwh, "status": status, "location": station["location"],
            "station_city": station["city"], "connector_type": conn["type"], "simulated": True}


def load_context(db, n_problem=7):
    """Synthetic stations, their connectors, vehicles, users and the connectors with most past faults."""
    stations = {s["_id"]: s for s in db["stations"].find({"source": "synthetic"})}
    conns = [c for c in db["connectors"].find({"station_id": {"$in": list(stations)}})]
    problem = [r["_id"] for r in db["charger_faults"].aggregate(
        [{"$group": {"_id": "$connector_id", "n": {"$sum": 1}}}, {"$sort": {"n": -1}}, {"$limit": n_problem}])]
    by_id = {c["_id"]: c for c in conns}
    return {"stations": stations, "conns": conns, "problem": [by_id[i] for i in problem if i in by_id],
            "vehicles": list(db["vehicles"].find()), "users": list(db["users"].find())}


def tick(db, ctx, rng, burst_prob=0.03, now=None):
    """
    One simulation step. Normally inserts one completed session on an active station;
    with probability burst_prob inserts 3 failures within minutes on a problem connector
    (which triggers the fault rule). Returns {"sessions": n, "faults": [fault ids]}.
    """
    now = now or utcnow()
    down = {s["_id"] for s in db["stations"].find({"source": "synthetic", "status": {"$ne": "active"}}, {"_id": 1})}
    out = {"sessions": 0, "faults": []}
    if ctx["problem"] and rng.random() < burst_prob:
        conn = rng.choice(ctx["problem"])
        if conn["station_id"] not in down:
            for i in range(3):                                   # failures a few minutes apart
                doc = make_session(ctx["stations"][conn["station_id"]], conn, rng.choice(ctx["vehicles"]),
                                   rng.choice(ctx["users"]), now - timedelta(minutes=(2 - i) * 3), rng, rng.choice(FAIL))
                _, fault = insert_session(db, doc)
                out["sessions"] += 1
                if fault:
                    out["faults"].append(fault)
            return out
    ok = [c for c in ctx["conns"] if c["station_id"] not in down]
    conn = rng.choice(ok)
    insert_session(db, make_session(ctx["stations"][conn["station_id"]], conn, rng.choice(ctx["vehicles"]),
                                    rng.choice(ctx["users"]), now, rng))
    out["sessions"] = 1
    return out


def repair_old_faults(db, older_than_s, now=None):
    """Simulated repair crew: resolve open faults detected more than older_than_s seconds ago."""
    now = now or utcnow()
    n = 0
    for f in db["charger_faults"].find({"resolved": False, "detected_at": {"$lt": now - timedelta(seconds=older_than_s)}}):
        n += resolve_fault(db, f["_id"], at=now)
    return n


def live_stats(db, now=None):
    """KPIs for the Live Monitor page."""
    now = now or utcnow()
    return {"sessions_last_hour": db["charging_sessions"].count_documents(
                {"start_time": {"$gte": now - timedelta(hours=1), "$lte": now + timedelta(hours=1)}}),
            "open_faults": db["charger_faults"].count_documents({"resolved": False}),
            "stations_in_maintenance": db["stations"].count_documents({"status": "maintenance"}),
            "simulated_sessions": db["charging_sessions"].count_documents({"simulated": True})}


def newest_sessions(db, n=15):
    return list(db["charging_sessions"].find(
        {}, {"_id": 0, "start_time": 1, "station_city": 1, "connector_type": 1, "status": 1,
             "energy_kwh": 1, "cost_inr": 1, "simulated": 1}).sort("start_time", -1).limit(n))


def cleanup(db):
    """Remove everything the simulator created and restore the stations it affected."""
    sim = list(db["charging_sessions"].find({"simulated": True}, {"start_time": 1, "station_id": 1, "connector_id": 1}))
    if not sim:
        return 0
    t0 = min(s["start_time"] for s in sim)
    sids = {s["station_id"] for s in sim}
    db["charging_sessions"].delete_many({"simulated": True})
    db["charger_faults"].delete_many({"station_id": {"$in": list(sids)}, "detected_at": {"$gte": t0}})
    for sid in sids:
        db["station_status_history"].delete_many({"station_id": sid, "valid_from": {"$gte": t0}})
        db["station_status_history"].update_one({"station_id": sid, "valid_to": {"$gte": t0}}, {"$set": {"valid_to": None}})
    db["stations"].update_many({"_id": {"$in": list(sids)}}, {"$set": {"status": "active"}})
    db["connectors"].update_many({"station_id": {"$in": list(sids)}}, {"$set": {"status": "available"}})
    return len(sim)
