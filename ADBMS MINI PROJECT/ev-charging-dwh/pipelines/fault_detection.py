"""
Fault detection - two modes, ONE rule (pipelines.active.apply_fault_rule):
  1. change_stream_monitor(db): blocking; needs a replica set (see docs/replica_set.md).
     Reacts to every failed/interrupted insert, whoever inserts it (true trigger behaviour).
  2. scan_and_detect(db): fallback for standalone MongoDB. Scans connectors that had a
     failure in the last 24 h and applies the same rule. Call it from a scheduler/dashboard.
"""
import threading
from datetime import datetime, timedelta, timezone
from pipelines.active import apply_fault_rule, FAIL_STATUSES, FAULT_WINDOW_HOURS


def is_replica_set(db):
    """Change Streams need a replica set (or sharded cluster)."""
    return bool(db.client.admin.command("hello").get("setName"))


def scan_and_detect(db, as_of=None):
    """App-level fallback. Returns the number of new faults raised."""
    as_of = as_of or datetime.now(timezone.utc)
    recent = db["charging_sessions"].distinct("connector_id", {
        "status": {"$in": FAIL_STATUSES},
        "start_time": {"$gt": as_of - timedelta(hours=FAULT_WINDOW_HOURS), "$lte": as_of}})
    return sum(1 for cid in recent if apply_fault_rule(db, cid, at=as_of))


def change_stream_monitor(db, stop_event=None):
    """
    Blocking Change Stream watcher (run in a thread). Stops when stop_event is set.
    On a standalone server it prints why and returns, so callers fall back to scan_and_detect().
    """
    pipeline = [{"$match": {"operationType": "insert",
                            "fullDocument.status": {"$in": FAIL_STATUSES}}}]
    try:
        with db["charging_sessions"].watch(pipeline, max_await_time_ms=500) as stream:
            print("Change Stream: watching charging_sessions ...")
            while stream.alive and not (stop_event and stop_event.is_set()):
                change = stream.try_next()
                if change is None:
                    continue
                doc = change["fullDocument"]
                fid = apply_fault_rule(db, doc["connector_id"], at=doc["start_time"])
                if fid:
                    print(f"Change Stream: fault {fid} raised for connector {doc['connector_id']}")
    except Exception as e:   # standalone: OperationFailure "only supported on replica sets"
        print(f"Change Stream unavailable ({e}). Use scan_and_detect() instead.")


def _main():
    """Run the Change Stream monitor as a worker: python -m pipelines.fault_detection (Ctrl+C to stop)."""
    import os
    from pymongo import MongoClient
    from dotenv import load_dotenv
    load_dotenv()
    db = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"))[os.getenv("DB_NAME", "ev_charging_dw")]
    if not is_replica_set(db):
        raise SystemExit("not a replica set: Change Streams unavailable. Use scan_and_detect() "
                         "(dashboard button) or see docs/replica_set.md")
    stop = threading.Event()
    try:
        change_stream_monitor(db, stop)
    except KeyboardInterrupt:
        stop.set()
        print("\nmonitor stopped")


def start_background_monitor(db):
    """Launch change_stream_monitor in a daemon thread. Returns the stop_event."""
    stop_event = threading.Event()
    threading.Thread(target=change_stream_monitor, args=(db, stop_event),
                     daemon=True, name="fault-monitor").start()
    return stop_event


def open_faults(db, limit=100):
    """Return unresolved faults with station name via $lookup."""
    return list(db["charger_faults"].aggregate([
        {"$match": {"resolved": False}},
        {"$sort": {"detected_at": -1}},
        {"$limit": limit},
        {"$lookup": {
            "from": "stations", "localField": "station_id",
            "foreignField": "_id", "as": "station",
        }},
        {"$lookup": {
            "from": "connectors", "localField": "connector_id",
            "foreignField": "_id", "as": "connector",
        }},
        {"$unwind": {"path": "$station",   "preserveNullAndEmptyArrays": True}},
        {"$unwind": {"path": "$connector", "preserveNullAndEmptyArrays": True}},
        {"$project": {
            "detected_at": 1, "fault_type": 1, "resolved": 1,
            "station_name": "$station.name",
            "city":         "$station.city",
            "connector_type":"$connector.type",
            "power_kw":     "$connector.power_kw",
        }},
    ]))


def fault_summary(db):
    """Count faults by city and fault_type."""
    return list(db["charger_faults"].aggregate([
        {"$lookup": {
            "from": "stations", "localField": "station_id",
            "foreignField": "_id", "as": "station",
        }},
        {"$unwind": {"path": "$station", "preserveNullAndEmptyArrays": True}},
        {"$group": {
            "_id": {
                "city":       "$station.city",
                "fault_type": "$fault_type",
                "resolved":   "$resolved",
            },
            "count": {"$sum": 1},
        }},
        {"$sort": {"count": -1}},
    ]))


if __name__ == "__main__":
    _main()
