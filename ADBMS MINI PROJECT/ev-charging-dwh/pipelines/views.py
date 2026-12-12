"""
Materialized views ($merge targets) and the partitioning-equivalent time-series collection.

    python -m pipelines.views

MongoDB has no CREATE MATERIALIZED VIEW. The equivalent is an aggregation that ends in $merge:
the result is stored as a real collection and is refreshed (incrementally, by _id) on demand.
"""
import logging
import os
from pymongo import MongoClient, ASCENDING
from pymongo.errors import PyMongoError
from dotenv import load_dotenv

load_dotenv()
log = logging.getLogger(__name__)

TS_COLL = "charging_sessions_ts"
NOT_AVAILABLE = "not available on this cluster"

_DAY = {"$dateTrunc": {"date": "$start_time", "unit": "day"}}
_MEASURES = {"sessions": {"$sum": 1}, "energy_kwh": {"$sum": "$energy_kwh"}, "revenue_inr": {"$sum": "$cost_inr"}}
_MERGE = lambda coll: {"$merge": {"into": coll, "whenMatched": "replace", "whenNotMatched": "insert"}}

VIEWS = {
    # grain: station x day
    "mv_daily_station_utilization": [
        {"$match": {"status": "completed"}},
        {"$group": {"_id": {"station_id": "$station_id", "day": _DAY}, "city": {"$first": "$station_city"},
                    **_MEASURES, "busy_min": {"$sum": "$duration_min"}}}],
    # grain: station (all time). The daily view is nearly as large as the raw data, so all-time
    # rankings (top-N stations) read this much smaller roll-up instead.
    "mv_station_utilization": [
        {"$match": {"status": "completed"}},
        {"$group": {"_id": "$station_id", "city": {"$first": "$station_city"}, **_MEASURES,
                    "busy_min": {"$sum": "$duration_min"}}}],
    # grain: year x month x city x connector_type
    "mv_monthly_revenue": [
        {"$match": {"status": "completed"}},
        {"$group": {"_id": {"year": {"$year": "$start_time"}, "month": {"$month": "$start_time"},
                            "city": "$station_city", "connector_type": "$connector_type"}, **_MEASURES}}],
    # grain: year x month x city x hour-of-day
    "mv_hourly_load_profile": [
        {"$match": {"status": "completed"}},
        {"$group": {"_id": {"year": {"$year": "$start_time"}, "month": {"$month": "$start_time"},
                            "city": "$station_city", "hour": {"$hour": "$start_time"}}, **_MEASURES}}],
}


def refresh_all_views(db):
    """Rebuild every materialized view from charging_sessions. Returns {view: document count}."""
    out = {}
    for name, stages in VIEWS.items():
        db["charging_sessions"].aggregate(stages + [_MERGE(name)])
        out[name] = db[name].count_documents({})
    return out


def build_on_demand_view(db):
    """
    Contrast with the materialized views above: db.createView stores only the PIPELINE.
    Every read re-runs the aggregation on charging_sessions, so it is always fresh but no faster
    than the raw query. (A materialized view stores the RESULT and must be refreshed.)
    """
    db.drop_collection("v_monthly_revenue")
    db.create_collection("v_monthly_revenue", viewOn="charging_sessions", pipeline=VIEWS["mv_monthly_revenue"])
    return "v_monthly_revenue"


def build_timeseries_collection(db):
    """
    Partitioning equivalent: charging_sessions_ts, a MongoDB time-series collection.
    Why not monthly collections: a time-series collection is already partitioned by time
    (the server stores documents in time-bucketed, compressed blocks and prunes buckets by
    start_time), needs no query routing across collections, and keeps one name to query.
    meta = the dimensions we filter/group by (station, city, connector type).

    Returns the document count, or None when the server refuses or does not support it
    ($out to a time-series collection needs MongoDB 7.0.3+; some Atlas free-tier clusters refuse it).
    Atlas free tier may also just close the connection (AutoReconnect), so any PyMongoError counts.
    Then a half-created collection is dropped, one line is logged and config C reports
    "not available on this cluster".
    """
    try:
        db["charging_sessions"].aggregate([
            {"$project": {"start_time": 1, "energy_kwh": 1, "cost_inr": 1, "duration_min": 1, "status": 1,
                          "connector_id": 1, "time_key": 1,
                          "meta": {"station_id": "$station_id", "city": "$station_city",
                                   "connector_type": "$connector_type"}}},
            {"$out": {"db": db.name, "coll": TS_COLL,
                      "timeseries": {"timeField": "start_time", "metaField": "meta", "granularity": "hours"}}}])
        ts = db[TS_COLL]
        ts.create_index([("meta.city", ASCENDING), ("start_time", ASCENDING)])
        return ts.count_documents({})
    except PyMongoError as e:
        try:
            db.drop_collection(TS_COLL)         # no half-built time-series collection left behind
        except PyMongoError:
            pass                                # cluster still unreachable: nothing more we can clean up
        log.warning("time-series collection %s, skipped (%s)", NOT_AVAILABLE, type(e).__name__)
        return None


def timeseries_available(db):
    """True when charging_sessions_ts exists and really is a time-series collection (read role is enough)."""
    info = list(db.list_collections(filter={"name": TS_COLL}))
    return bool(info) and info[0].get("type") == "timeseries"


if __name__ == "__main__":
    db = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"))[os.getenv("DB_NAME", "ev_charging_dw")]
    print("views:", refresh_all_views(db))
    n = build_timeseries_collection(db)
    print(f"{TS_COLL} docs:", n if n is not None else f"skipped ({NOT_AVAILABLE})")
    print("on-demand view:", build_on_demand_view(db))
