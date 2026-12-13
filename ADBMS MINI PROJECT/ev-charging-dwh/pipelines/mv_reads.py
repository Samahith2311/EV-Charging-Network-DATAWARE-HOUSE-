"""
Dashboard reads served from the materialized views (pipelines/views.py) instead of charging_sessions.

Each function returns the same rows as its raw counterpart in pipelines/olap.py or pipelines/forecast.py
(same keys, same values, same order), but groups a few hundred or a few thousand pre-aggregated documents
instead of scanning ~75,000 sessions.

A view is only used when it is fresh: it exists and the sum of its `sessions` equals the number of
completed sessions in charging_sessions right now. Otherwise (views never built, or new sessions since the
last refresh, e.g. from the live simulator) the function falls back to the raw pipeline, so the result is
never stale. Equality is checked by tests/test_dwh.py against the raw pipelines.
"""
from pipelines import olap, forecast

DAILY = "mv_daily_station_utilization"     # station x day
STATION = "mv_station_utilization"         # station (all time)
MONTHLY = "mv_monthly_revenue"             # year x month x city x connector_type
HOURLY = "mv_hourly_load_profile"          # year x month x city x hour


def fresh(db, view):
    """True when `view` exists and covers exactly the completed sessions in charging_sessions."""
    if not db.list_collection_names(filter={"name": view}):
        return False
    got = list(db[view].aggregate([{"$group": {"_id": None, "n": {"$sum": "$sessions"}}}]))
    total = got[0]["n"] if got else 0
    return total > 0 and total == db["charging_sessions"].count_documents({"status": "completed"})


def _agg(db, view, pipeline):
    return list(db[view].aggregate(pipeline))


_SUMS = {"sessions": {"$sum": "$sessions"}, "energy_kwh": {"$sum": "$energy_kwh"},
         "revenue_inr": {"$sum": "$revenue_inr"}}


def city_rollup(db):
    """= olap.city_rollup."""
    if not fresh(db, MONTHLY):
        return olap.city_rollup(db)
    return _agg(db, MONTHLY, [{"$group": {"_id": "$_id.city", **_SUMS}}, {"$sort": {"sessions": -1}}])


def connector_type_breakdown(db):
    """= olap.connector_type_breakdown (avg_kwh = energy / sessions, the same as $avg over the sessions)."""
    if not fresh(db, MONTHLY):
        return olap.connector_type_breakdown(db)
    return _agg(db, MONTHLY, [
        {"$group": {"_id": "$_id.connector_type", **_SUMS}},
        {"$addFields": {"avg_kwh": {"$divide": ["$energy_kwh", "$sessions"]}}},
        {"$sort": {"sessions": -1}}])


def sessions_by_hour(db):
    """= olap.sessions_by_hour."""
    if not fresh(db, HOURLY):
        return olap.sessions_by_hour(db)
    return _agg(db, HOURLY, [{"$group": {"_id": {"hour": "$_id.hour"}, **_SUMS}}, {"$sort": {"_id.hour": 1}}])


def sessions_by_day(db):
    """= olap.sessions_by_day."""
    if not fresh(db, DAILY):
        return olap.sessions_by_day(db)
    return _agg(db, DAILY, [{"$group": {"_id": "$_id.day", **_SUMS}}, {"$sort": {"_id": 1}}])


def sessions_by_month(db):
    """= olap.sessions_by_month (avg_duration_min = total busy minutes / sessions)."""
    if not fresh(db, DAILY):
        return olap.sessions_by_month(db)
    return _agg(db, DAILY, [
        {"$group": {"_id": {"year": {"$year": "$_id.day"}, "month": {"$month": "$_id.day"}}, **_SUMS,
                    "busy_min": {"$sum": "$busy_min"}}},
        {"$addFields": {"avg_duration_min": {"$divide": ["$busy_min", "$sessions"]}}},
        {"$project": {"busy_min": 0}},
        {"$sort": {"_id.year": 1, "_id.month": 1}}])


def window_7day_avg(db):
    """= olap.window_7day_avg."""
    if not fresh(db, DAILY):
        return olap.window_7day_avg(db)
    return _agg(db, DAILY, [
        {"$group": {"_id": "$_id.day", "daily_revenue": {"$sum": "$revenue_inr"}, "sessions": {"$sum": "$sessions"}}},
        {"$sort": {"_id": 1}},
        {"$setWindowFields": {"sortBy": {"_id": 1}, "output": {
            "rolling_7d_revenue": {"$avg": "$daily_revenue", "window": {"documents": [-6, 0]}},
            "rolling_7d_sessions": {"$avg": "$sessions", "window": {"documents": [-6, 0]}}}}}])


def station_utilization(db, limit=20, cities=None, connector_types=None, weekend=None):
    """= olap.station_utilization. Only the unfiltered ranking can come from the station view (it has no
    connector type or weekday); with a filter this is the raw pipeline."""
    if cities or connector_types or weekend is not None or not fresh(db, STATION):
        return olap.station_utilization(db, limit, cities, connector_types, weekend)
    return _agg(db, STATION, [
        {"$addFields": {"avg_duration_min": {"$divide": ["$busy_min", "$sessions"]}}},
        {"$sort": {"sessions": -1}},
        {"$limit": limit},
        {"$lookup": {"from": "stations", "localField": "_id", "foreignField": "_id", "as": "station"}},
        {"$unwind": {"path": "$station", "preserveNullAndEmptyArrays": True}},
        {"$project": {"city": 1, "sessions": 1, "energy_kwh": 1, "revenue_inr": 1, "avg_duration_min": 1,
                      "station_name": "$station.name", "operator": "$station.operator"}}])


def station_utilization_pct(db, under=15, over=80):
    """= olap.station_utilization_pct: the per-station $group is read from the station view, the rest of the
    pipeline is the same."""
    if not fresh(db, STATION):
        return olap.station_utilization_pct(db, under, over)
    first = db["charging_sessions"].find_one({}, {"start_time": 1}, sort=[("start_time", 1)])
    last = db["charging_sessions"].find_one({}, {"start_time": 1}, sort=[("start_time", -1)])
    span_min = max((last["start_time"] - first["start_time"]).total_seconds() / 60, 1)
    return _agg(db, STATION, [
        {"$project": {"city": 1, "sessions": 1, "busy_min": 1}},
        {"$setWindowFields": {"partitionBy": "$city", "output": {"max_sessions": {"$max": "$sessions"}}}},
        {"$lookup": {"from": "connectors", "localField": "_id", "foreignField": "station_id",
                     "as": "c", "pipeline": [{"$count": "n"}]}},
        {"$addFields": {
            "utilization_pct": {"$round": [{"$multiply": [{"$divide": ["$sessions", "$max_sessions"]}, 100]}, 1]},
            "connector_time_util_pct": {"$round": [{"$multiply": [100, {"$divide": [
                "$busy_min", {"$multiply": [{"$max": [{"$first": "$c.n"}, 1]}, span_min]}]}]}, 2]}}},
        {"$addFields": {"class": {"$switch": {"branches": [
            {"case": {"$lt": ["$utilization_pct", under]}, "then": "under_used"},
            {"case": {"$gte": ["$utilization_pct", over]}, "then": "over_used"}], "default": "normal"}}}},
        {"$project": {"c": 0, "max_sessions": 0}},
        {"$sort": {"utilization_pct": -1}}])


def daily_energy_by_city(db):
    """= forecast.daily_energy_by_city (DataFrame date x city, missing days 0)."""
    if not fresh(db, DAILY):
        return forecast.daily_energy_by_city(db)
    return forecast.wide_daily_energy(_agg(db, DAILY, [
        {"$group": {"_id": {"d": "$_id.day", "c": "$city"}, "energy_kwh": {"$sum": "$energy_kwh"}}}]))
