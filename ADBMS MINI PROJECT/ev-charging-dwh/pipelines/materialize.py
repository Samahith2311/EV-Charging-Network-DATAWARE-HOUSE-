"""
Pre-aggregated analytics via $merge.
Call refresh_all(db) to rebuild analytics_summary from charging_sessions.
Synthetic session summaries are merged alongside real BESCOM/TSSPDCL records.
"""
from datetime import timezone


def _merge_monthly_city(db):
    """Monthly × city rollup from charging_sessions → analytics_summary."""
    db["charging_sessions"].aggregate([
        {"$match": {"status": "completed"}},
        {"$group": {
            "_id": {
                "year":  {"$year":  "$start_time"},
                "month": {"$month": "$start_time"},
                "city":  "$station_city",
            },
            "sessions":        {"$sum": 1},
            "energy_kwh":      {"$sum": "$energy_kwh"},
            "revenue_inr":     {"$sum": "$cost_inr"},
            "avg_duration_min":{"$avg": "$duration_min"},
            "avg_kwh":         {"$avg": "$energy_kwh"},
        }},
        {"$addFields": {
            "period":      {"$dateToString": {"format": "%Y-%m", "date": {
                "$dateFromParts": {"year": "$_id.year", "month": "$_id.month", "day": 1}
            }}},
            "period_date": {"$dateFromParts": {"year": "$_id.year", "month": "$_id.month", "day": 1}},
            "city":        "$_id.city",
            "source":      "synthetic_sessions",
            "data_grain":  "monthly_city",
        }},
        {"$merge": {
            "into": "analytics_summary",  # on defaults to _id (unique, = group key)
            "whenMatched":    "replace",
            "whenNotMatched": "insert",
        }},
    ])


def _merge_connector_type(db):
    """All-time connector type breakdown → analytics_summary."""
    db["charging_sessions"].aggregate([
        {"$match": {"status": "completed"}},
        {"$group": {
            "_id": "$connector_type",
            "sessions":   {"$sum": 1},
            "energy_kwh": {"$sum": "$energy_kwh"},
            "revenue_inr":{"$sum": "$cost_inr"},
        }},
        {"$addFields": {
            "period":      "all_time",
            "city":        "all",
            "connector_type": "$_id",
            "source":      "synthetic_sessions",
            "data_grain":  "connector_type_rollup",
        }},
        {"$merge": {
            "into": "analytics_summary",  # on defaults to _id (unique, = group key)
            "whenMatched":    "replace",
            "whenNotMatched": "insert",
        }},
    ])


def _merge_station_monthly(db):
    """Monthly × station rollup → analytics_summary."""
    db["charging_sessions"].aggregate([
        {"$match": {"status": "completed"}},
        {"$group": {
            "_id": {
                "station_id": "$station_id",
                "year":       {"$year":  "$start_time"},
                "month":      {"$month": "$start_time"},
            },
            "sessions":   {"$sum": 1},
            "energy_kwh": {"$sum": "$energy_kwh"},
            "revenue_inr":{"$sum": "$cost_inr"},
        }},
        {"$addFields": {
            "period": {"$dateToString": {"format": "%Y-%m", "date": {
                "$dateFromParts": {"year": "$_id.year", "month": "$_id.month", "day": 1}
            }}},
            "period_date": {"$dateFromParts": {"year": "$_id.year", "month": "$_id.month", "day": 1}},
            "station_id":  "$_id.station_id",
            "source":      "synthetic_sessions",
            "data_grain":  "monthly_station",
        }},
        {"$merge": {
            "into": "analytics_summary",  # on defaults to _id (unique, = group key)
            "whenMatched":    "replace",
            "whenNotMatched": "insert",
        }},
    ])


def refresh_all(db):
    """Rebuild all synthetic aggregates in analytics_summary."""
    print("Merging monthly × city…")
    _merge_monthly_city(db)
    print("Merging connector type breakdown…")
    _merge_connector_type(db)
    print("Merging monthly × station…")
    _merge_station_monthly(db)
    total = db["analytics_summary"].count_documents({})
    print(f"analytics_summary total: {total} documents")
    return total


if __name__ == "__main__":
    import os
    from pymongo import MongoClient
    from dotenv import load_dotenv
    load_dotenv()
    client = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"))
    refresh_all(client[os.getenv("DB_NAME", "ev_charging_dw")])
