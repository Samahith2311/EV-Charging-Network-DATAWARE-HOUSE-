"""
OLAP aggregation pipelines for EV charging data.
All functions accept a PyMongo db handle and return a list of result dicts.
"""
from datetime import datetime, timezone


def sessions_by_hour(db):
    """Roll-up: total sessions and energy per hour-of-day."""
    return list(db["charging_sessions"].aggregate([
        {"$match": {"status": "completed"}},
        {"$group": {
            "_id": {"hour": {"$hour": "$start_time"}},
            "sessions": {"$sum": 1},
            "energy_kwh": {"$sum": "$energy_kwh"},
            "revenue_inr": {"$sum": "$cost_inr"},
        }},
        {"$sort": {"_id.hour": 1}},
    ]))


def sessions_by_day(db):
    """Roll-up: daily session count and energy."""
    return list(db["charging_sessions"].aggregate([
        {"$match": {"status": "completed"}},
        {"$group": {
            "_id": {"$dateTrunc": {"date": "$start_time", "unit": "day"}},
            "sessions": {"$sum": 1},
            "energy_kwh": {"$sum": "$energy_kwh"},
            "revenue_inr": {"$sum": "$cost_inr"},
        }},
        {"$sort": {"_id": 1}},
    ]))


def sessions_by_month(db):
    """Roll-up: monthly totals."""
    return list(db["charging_sessions"].aggregate([
        {"$match": {"status": "completed"}},
        {"$group": {
            "_id": {
                "year":  {"$year":  "$start_time"},
                "month": {"$month": "$start_time"},
            },
            "sessions":   {"$sum": 1},
            "energy_kwh": {"$sum": "$energy_kwh"},
            "revenue_inr":{"$sum": "$cost_inr"},
            "avg_duration_min": {"$avg": "$duration_min"},
        }},
        {"$sort": {"_id.year": 1, "_id.month": 1}},
    ]))


def peak_heatmap(db):
    """Slice: sessions by weekday × hour (for heatmap)."""
    return list(db["charging_sessions"].aggregate([
        {"$match": {"status": "completed"}},
        {"$group": {
            "_id": {
                "weekday": {"$dayOfWeek": "$start_time"},   # 1=Sun … 7=Sat
                "hour":    {"$hour":      "$start_time"},
            },
            "sessions": {"$sum": 1},
            "energy_kwh": {"$sum": "$energy_kwh"},
        }},
        {"$sort": {"_id.weekday": 1, "_id.hour": 1}},
    ]))


def station_utilization(db, limit=20):
    """Dice: top / bottom station utilization."""
    return list(db["charging_sessions"].aggregate([
        {"$match": {"status": "completed"}},
        {"$group": {
            "_id": "$station_id",
            "city":       {"$first": "$station_city"},
            "sessions":   {"$sum": 1},
            "energy_kwh": {"$sum": "$energy_kwh"},
            "revenue_inr":{"$sum": "$cost_inr"},
            "avg_duration_min": {"$avg": "$duration_min"},
        }},
        {"$sort": {"sessions": -1}},
        {"$limit": limit},
        {"$lookup": {
            "from": "stations", "localField": "_id",
            "foreignField": "_id", "as": "station"
        }},
        {"$unwind": {"path": "$station", "preserveNullAndEmptyArrays": True}},
        {"$project": {
            "city": 1, "sessions": 1, "energy_kwh": 1, "revenue_inr": 1,
            "avg_duration_min": 1,
            "station_name": "$station.name",
            "operator":     "$station.operator",
        }},
    ]))


def connector_type_breakdown(db):
    """Pivot: sessions and energy by connector type."""
    return list(db["charging_sessions"].aggregate([
        {"$match": {"status": "completed"}},
        {"$group": {
            "_id": "$connector_type",
            "sessions":   {"$sum": 1},
            "energy_kwh": {"$sum": "$energy_kwh"},
            "revenue_inr":{"$sum": "$cost_inr"},
            "avg_kwh":    {"$avg": "$energy_kwh"},
        }},
        {"$sort": {"sessions": -1}},
    ]))


def city_rollup(db):
    """Roll-up: sessions per city."""
    return list(db["charging_sessions"].aggregate([
        {"$match": {"status": "completed"}},
        {"$group": {
            "_id": "$station_city",
            "sessions":   {"$sum": 1},
            "energy_kwh": {"$sum": "$energy_kwh"},
            "revenue_inr":{"$sum": "$cost_inr"},
        }},
        {"$sort": {"sessions": -1}},
    ]))


def window_7day_avg(db):
    """$setWindowFields: 7-day rolling average daily revenue."""
    return list(db["charging_sessions"].aggregate([
        {"$match": {"status": "completed"}},
        {"$group": {
            "_id": {"$dateTrunc": {"date": "$start_time", "unit": "day"}},
            "daily_revenue": {"$sum": "$cost_inr"},
            "sessions":      {"$sum": 1},
        }},
        {"$sort": {"_id": 1}},
        {"$setWindowFields": {
            "sortBy": {"_id": 1},
            "output": {
                "rolling_7d_revenue": {
                    "$avg": "$daily_revenue",
                    "window": {"documents": [-6, 0]},
                },
                "rolling_7d_sessions": {
                    "$avg": "$sessions",
                    "window": {"documents": [-6, 0]},
                },
            }
        }},
    ]))


def kpi_overview(db):
    """Single-doc KPI summary for the overview page."""
    r = list(db["charging_sessions"].aggregate([
        {"$facet": {
            "completed": [
                {"$match": {"status": "completed"}},
                {"$group": {
                    "_id": None,
                    "total_sessions": {"$sum": 1},
                    "total_energy_kwh": {"$sum": "$energy_kwh"},
                    "total_revenue_inr": {"$sum": "$cost_inr"},
                    "avg_duration_min": {"$avg": "$duration_min"},
                    "avg_energy_kwh": {"$avg": "$energy_kwh"},
                }},
            ],
            "faults": [
                {"$match": {"status": {"$in": ["failed","interrupted"]}}},
                {"$group": {"_id": None, "total_faults": {"$sum": 1}}},
            ],
            "stations": [
                {"$group": {"_id": "$station_id"}},
                {"$count": "active_stations"},
            ],
        }}
    ]))
    if not r:
        return {}
    out = {}
    for bucket in ("completed", "faults", "stations"):
        if r[0].get(bucket):
            out.update(r[0][bucket][0])
    return out
