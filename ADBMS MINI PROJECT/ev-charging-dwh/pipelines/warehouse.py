"""
Warehouse modelling: dim_time, time_key on the fact, and the second fact
collection fact_station_downtime (galaxy / fact-constellation extension).

    python -m pipelines.warehouse
"""
import os
from datetime import datetime, timedelta, timezone
from pymongo import MongoClient, ASCENDING
from dotenv import load_dotenv

load_dotenv()

DIM_START = datetime(2022, 1, 1, tzinfo=timezone.utc)
DIM_END   = datetime(2024, 12, 31, 23, tzinfo=timezone.utc)
PEAK_HOURS = set(range(8, 11)) | set(range(18, 23))   # same rule as the generator


def _season(month):
    """Indian seasons: winter Dec-Feb, summer Mar-May, monsoon Jun-Sep, post-monsoon Oct-Nov."""
    if month in (12, 1, 2):  return "winter"
    if month in (3, 4, 5):   return "summer"
    if month in (6, 7, 8, 9): return "monsoon"
    return "post_monsoon"


def build_dim_time(db):
    """Dimension: one document per hour. _id == time_key (YYYYMMDDHH)."""
    docs, t = [], DIM_START
    while t <= DIM_END:
        docs.append({
            "_id": int(t.strftime("%Y%m%d%H")),
            "time_key": int(t.strftime("%Y%m%d%H")),
            "ts": t, "hour": t.hour, "day": t.day, "day_name": t.strftime("%A"),
            "week": int(t.strftime("%V")), "month": t.month,
            "quarter": (t.month - 1) // 3 + 1, "year": t.year,
            "is_weekend": t.weekday() >= 5,
            "is_peak_hour": t.hour in PEAK_HOURS,
            "season": _season(t.month),
        })
        t += timedelta(hours=1)
    db["dim_time"].drop()
    db["dim_time"].insert_many(docs)
    return len(docs)


def add_time_key(db):
    """Backfill fact.time_key (FK to dim_time) with a single pipeline update."""
    r = db["charging_sessions"].update_many(
        {"time_key": {"$exists": False}},
        [{"$set": {"time_key": {"$toInt": {"$dateToString": {"format": "%Y%m%d%H", "date": "$start_time"}}}}}])
    db["charging_sessions"].create_index([("time_key", ASCENDING)])
    return r.modified_count


def build_fact_station_downtime(db):
    """
    Second fact (grain: one document per downtime period of a station/connector).
    Sources: charger_faults (fault-driven) UNION station_status_history
    maintenance rows that were NOT opened by a fault (planned maintenance).
    """
    db["charger_faults"].aggregate([
        {"$project": {"station_id": 1, "connector_id": 1, "start_time": "$detected_at",
                      "end_time": "$resolved_at", "cause": "$fault_type"}},
        {"$unionWith": {"coll": "station_status_history", "pipeline": [
            {"$match": {"status": "maintenance", "reason": {"$not": {"$regex": "^fault"}}}},
            {"$project": {"station_id": 1, "connector_id": {"$literal": None},
                          "start_time": "$valid_from", "end_time": "$valid_to",
                          "cause": {"$literal": "planned_maintenance"}}}]}},
        {"$lookup": {"from": "stations", "localField": "station_id", "foreignField": "_id", "as": "st"}},
        {"$addFields": {
            "city": {"$arrayElemAt": ["$st.city", 0]},
            "is_open": {"$eq": ["$end_time", None]},
            "duration_hours": {"$cond": [{"$eq": ["$end_time", None]}, None,
                {"$round": [{"$divide": [{"$dateDiff": {"startDate": "$start_time",
                    "endDate": "$end_time", "unit": "minute"}}, 60]}, 2]}]},
            "time_key": {"$toInt": {"$dateToString": {"format": "%Y%m%d%H", "date": "$start_time"}}},
        }},
        {"$project": {"st": 0}},
        {"$out": "fact_station_downtime"},
    ])
    coll = db["fact_station_downtime"]
    coll.create_index([("station_id", ASCENDING), ("start_time", ASCENDING)])
    coll.create_index([("time_key", ASCENDING)])
    return coll.count_documents({})


if __name__ == "__main__":
    client = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"))
    db = client[os.getenv("DB_NAME", "ev_charging_dw")]
    print("dim_time rows:", build_dim_time(db))
    print("sessions given time_key:", add_time_key(db))
    print("fact_station_downtime rows:", build_fact_station_downtime(db))
