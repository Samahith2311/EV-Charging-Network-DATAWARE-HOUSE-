"""
Fault detection — two modes:
  1. change_stream_monitor(db): blocking; requires MongoDB replica set.
     Watches charging_sessions for failed/interrupted inserts, auto-inserts faults.
  2. scan_and_detect(db): one-shot scan; works on standalone MongoDB.
     Same logic as generate_sessions.detect_faults but callable from the dashboard.
"""
import threading
from datetime import datetime, timezone
from pymongo import MongoClient
from bson import ObjectId


FAULT_THRESHOLD = 3   # failures per connector per day before fault is raised


def _upsert_fault(faults_coll, connector_id, station_id, day):
    if not faults_coll.find_one({"connector_id": connector_id, "resolved": False}):
        faults_coll.insert_one({
            "connector_id": connector_id,
            "station_id":   station_id,
            "detected_at":  day,
            "fault_type":   "repeated_failure",
            "resolved_at":  None,
            "resolved":     False,
        })


def scan_and_detect(db):
    """App-level fault scan. Returns count of new faults inserted."""
    pipeline = [
        {"$match": {"status": {"$in": ["failed", "interrupted"]}}},
        {"$group": {
            "_id": {
                "connector_id": "$connector_id",
                "station_id":   "$station_id",
                "day": {"$dateTrunc": {"date": "$start_time", "unit": "day"}},
            },
            "count": {"$sum": 1},
        }},
        {"$match": {"count": {"$gte": FAULT_THRESHOLD}}},
    ]
    faults_coll = db["charger_faults"]
    inserted = 0
    for hit in db["charging_sessions"].aggregate(pipeline):
        k = hit["_id"]
        _upsert_fault(faults_coll, k["connector_id"], k["station_id"], k["day"])
        inserted += 1
    return inserted


def change_stream_monitor(db, stop_event=None):
    """
    Blocking Change Stream watcher. Run in a background thread.
    stop_event: threading.Event — set it to stop the loop.
    Falls back silently if the deployment is not a replica set.
    """
    pipeline = [{"$match": {
        "operationType": "insert",
        "fullDocument.status": {"$in": ["failed", "interrupted"]},
    }}]
    faults_coll = db["charger_faults"]
    connector_fail_counts = {}   # (connector_id, day) → count in-memory window

    try:
        with db["charging_sessions"].watch(pipeline, full_document="updateLookup") as stream:
            print("Change Stream: watching charging_sessions…")
            for change in stream:
                if stop_event and stop_event.is_set():
                    break
                doc = change.get("fullDocument", {})
                cid = doc.get("connector_id")
                sid = doc.get("station_id")
                st  = doc.get("start_time")
                if not (cid and sid and st):
                    continue
                day = st.replace(hour=0, minute=0, second=0, microsecond=0,
                                 tzinfo=timezone.utc)
                key = (cid, day)
                connector_fail_counts[key] = connector_fail_counts.get(key, 0) + 1
                if connector_fail_counts[key] >= FAULT_THRESHOLD:
                    _upsert_fault(faults_coll, cid, sid, day)
    except Exception as e:
        # Standalone deployments don't support Change Streams
        print(f"Change Stream unavailable ({e}). Use scan_and_detect() instead.")


def start_background_monitor(db):
    """Launch change_stream_monitor in a daemon thread. Returns the stop_event."""
    stop_event = threading.Event()
    t = threading.Thread(
        target=change_stream_monitor,
        args=(db, stop_event),
        daemon=True,
        name="fault-monitor",
    )
    t.start()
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
