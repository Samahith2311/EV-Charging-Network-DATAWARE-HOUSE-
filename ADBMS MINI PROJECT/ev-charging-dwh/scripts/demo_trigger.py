"""
Viva demo: the active-database trigger, live.

Inserts 3 failing sessions on one healthy connector and prints the fault log and the
station's status history (SCD Type 2) before and after.

    python scripts/demo_trigger.py             # run the demo
    python scripts/demo_trigger.py --cleanup   # undo everything the demo created

Replica set running  -> sessions are inserted raw and the Change Stream monitor reacts.
Standalone MongoDB   -> the app-level insert path (insert_session) applies the same rule.
"""
import os, sys, time, argparse
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from datetime import datetime, timedelta, timezone
from pymongo import MongoClient
from dotenv import load_dotenv
from services.session_service import insert_session, resolve_fault
from pipelines.fault_detection import start_background_monitor, is_replica_set

load_dotenv()


def row_label(r):
    """Only the open row (valid_to is None) is the current one; a closed row shows why it was created."""
    if r["valid_to"] is None:
        return "current"
    return "normal" if r.get("reason") == "current" else r.get("reason", "")


def show(db, sid, title):
    st = db["stations"].find_one({"_id": sid}, {"name": 1, "status": 1})
    print(f"\n=== {title} ===")
    print(f"station {st['name']!r}  status = {st['status']}")
    faults = list(db["charger_faults"].find({"station_id": sid}).sort("detected_at", -1).limit(3))
    print(f"charger_faults (latest {len(faults)}):")
    for f in faults:
        print(f"  {f['fault_type']}  detected {f['detected_at']:%Y-%m-%d %H:%M:%S}  "
              f"failures={f.get('failure_count')}  resolved={f['resolved']}")
    print("station_status_history (newest first):")
    for r in db["station_status_history"].find({"station_id": sid}).sort("valid_from", -1).limit(4):
        end = f"{r['valid_to']:%H:%M:%S}" if r["valid_to"] else "NOW (open)"
        print(f"  {r['status']:<12} {r['valid_from']:%Y-%m-%d %H:%M:%S} -> {end:<12} {row_label(r)}")


def pick_target(db):
    faulted = set(db["charger_faults"].distinct("connector_id"))
    for s in db["stations"].find({"source": "synthetic", "status": "active"}):
        for c in db["connectors"].find({"station_id": s["_id"]}):
            if c["_id"] not in faulted:
                return s, c
    sys.exit("no healthy synthetic connector found")


def cleanup(db):
    demo = list(db["charging_sessions"].find({"demo": True}))
    if not demo:
        return print("nothing to clean up")
    sid, cid = demo[0]["station_id"], demo[0]["connector_id"]
    t0 = min(d["start_time"] for d in demo)
    db["charging_sessions"].delete_many({"demo": True})
    db["charger_faults"].delete_many({"station_id": sid, "detected_at": {"$gte": t0}})
    db["station_status_history"].delete_many({"station_id": sid, "valid_from": {"$gte": t0}})
    db["station_status_history"].update_one({"station_id": sid, "valid_to": {"$gte": t0}}, {"$set": {"valid_to": None}})
    db["stations"].update_one({"_id": sid}, {"$set": {"status": "active"}})
    db["connectors"].update_one({"_id": cid}, {"$set": {"status": "available"}})
    print(f"cleaned up {len(demo)} demo sessions, fault and history rows")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cleanup", action="store_true")
    ap.add_argument("--resolve", action="store_true", help="after the demo, resolve the fault (reopens ACTIVE row)")
    args = ap.parse_args()
    db = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"))[os.getenv("DB_NAME", "ev_charging_dw")]
    if args.cleanup:
        return cleanup(db)

    station, conn = pick_target(db)
    stream = is_replica_set(db)
    print(f"mode: {'Change Stream (replica set)' if stream else 'app-level insert path (standalone fallback)'}")
    show(db, station["_id"], "BEFORE")

    stop = start_background_monitor(db) if stream else None
    vehicle = db["vehicles"].find_one(); user = db["users"].find_one()
    now = datetime.now(timezone.utc)
    for i, status in enumerate(["failed", "interrupted", "failed"], 1):
        doc = {"station_id": station["_id"], "connector_id": conn["_id"], "vehicle_id": vehicle["_id"],
               "user_id": user["_id"], "start_time": now - timedelta(minutes=(3 - i) * 2),
               "end_time": None, "energy_kwh": 0.3, "duration_min": 4.0, "status": status,
               "location": station["location"], "station_city": station["city"],
               "connector_type": conn["type"], "demo": True}
        sid, fault = insert_session(db, doc, fire_rule=not stream)
        print(f"\n[{i}/3] inserted {status} session {sid}"
              + (f"  -> FAULT RAISED {fault}" if fault else ""))
        if stream:
            time.sleep(1.5)       # let the Change Stream react
        n = db["charger_faults"].count_documents({"connector_id": conn["_id"], "resolved": False})
        print(f"      open faults on this connector: {n}")
    if stop:
        time.sleep(1.5); stop.set()

    show(db, station["_id"], "AFTER")
    if args.resolve:
        f = db["charger_faults"].find_one({"connector_id": conn["_id"], "resolved": False})
        if f and resolve_fault(db, f["_id"]):
            show(db, station["_id"], "AFTER RESOLVE")
    print("\nRun with --cleanup to remove the demo data.")


if __name__ == "__main__":
    main()
