"""
Query performance comparisons using explain("executionStats").
Returns dicts with executionTimeMillis, totalDocsExamined, totalKeysExamined.
Never fabricates numbers — all values come directly from MongoDB explain output.
A comparison the cluster cannot run (no time-series collection, explain refused) returns
{"query": ..., "unavailable": "... not available on this cluster ..."} instead of raising.
"""
from pymongo.errors import OperationFailure

from pipelines.views import NOT_AVAILABLE, TS_COLL, timeseries_available


def _explain(db, cmd):
    """explain(executionStats) through the command (Cursor.explain() takes no verbosity in PyMongo 4)."""
    return db.command("explain", cmd, verbosity="executionStats")


def _explain_find(db, coll, flt, hint=None):
    return _explain(db, {"find": coll, "filter": flt, **({"hint": hint} if hint else {})})


def _explain_agg(db, coll, pipeline):
    return _explain(db, {"aggregate": coll, "pipeline": pipeline, "cursor": {}})


def _stats(explain_result):
    """Top-level executionStats, or the first stage's $cursor / $geoNearCursor (aggregations,
    $geoNear, time-series collections)."""
    src = explain_result
    if "executionStats" not in src:
        src = next((s[k] for s in explain_result.get("stages", []) for k in ("$cursor", "$geoNearCursor")
                    if k in s), {})
    es = src.get("executionStats", {})
    wp = src.get("queryPlanner", {}).get("winningPlan", {})
    return {
        "time_ms":       es.get("executionTimeMillis"),
        "docs_examined": es.get("totalDocsExamined"),
        "keys_examined": es.get("totalKeysExamined"),
        "docs_returned": es.get("nReturned"),
        "winning_plan":  wp.get("stage") or wp.get("queryPlan", {}).get("stage"),
    }


def compare_session_range_query(db):
    """
    Compare range query on start_time with vs without the index.
    Uses explain() only — no documents modified.
    """
    from datetime import datetime, timezone
    lo = datetime(2023, 1, 1, tzinfo=timezone.utc)
    hi = datetime(2023, 12, 31, tzinfo=timezone.utc)
    query = {"start_time": {"$gte": lo, "$lte": hi}, "status": "completed"}

    with_index = _explain_find(db, "charging_sessions", query)
    # Hint COLLSCAN to simulate no-index baseline
    without_index = _explain_find(db, "charging_sessions", query, hint={"$natural": 1})
    return {
        "query": "start_time range 2023, status=completed",
        "with_index":    _stats(with_index),
        "without_index": _stats(without_index),
    }


def compare_city_aggregation(db):
    """
    Compare city-level aggregation hitting charging_sessions directly
    vs reading from pre-merged analytics_summary.
    """
    city = "Bangalore"

    # From raw sessions (full scan of matching docs)
    raw_stats = _stats(_explain_agg(db, "charging_sessions", [
        {"$match": {"station_city": city, "status": "completed"}},
        {"$group": {"_id": None, "total_energy": {"$sum": "$energy_kwh"}}},
    ]))

    # From analytics_summary (indexed period+city lookup)
    summary_stats = _stats(_explain_agg(db, "analytics_summary", [
        {"$match": {"city": city, "data_grain": "monthly_city"}},
        {"$group": {"_id": None, "total_energy": {"$sum": "$energy_kwh"}}},
    ]))

    def _pick(s):
        return {k: s[k] for k in ("time_ms", "docs_examined", "docs_returned")}

    return {
        "query":              f"total energy for city={city}",
        "raw_sessions":       _pick(raw_stats),
        "analytics_summary":  _pick(summary_stats),
    }


def compare_geospatial(db):
    """
    Compare $geoNear with 2dsphere index vs a naive $match lat/lon bounding box.
    Center: Bangalore.
    """
    lon, lat = 77.5946, 12.9716

    # With 2dsphere index
    geo_explain = _explain_agg(db, "stations", [{"$geoNear": {
        "near":          {"type": "Point", "coordinates": [lon, lat]},
        "distanceField": "d",
        "maxDistance":   5000,
        "spherical":     True,
    }}])

    # Naive bounding box (no spatial index used)
    deg = 0.045  # ~5 km
    box_explain = _explain_find(db, "stations",
                                {"location.coordinates.0": {"$gte": lon - deg, "$lte": lon + deg},
                                 "location.coordinates.1": {"$gte": lat - deg, "$lte": lat + deg}},
                                hint={"$natural": 1})

    return {
        "query": "stations within 5 km of Bangalore center",
        "geoNear_2dsphere": _stats(geo_explain),
        "bbox_collscan":    _stats(box_explain),
    }


def compare_timeseries_range(db):
    """
    Config C live: the same one-month range on charging_sessions_ts (time-series collection, bucketed
    by time) and on charging_sessions. Where the cluster has no time-series collection (Atlas free tier),
    returns {"unavailable": ...} instead.
    """
    from datetime import datetime
    q = "one-month range: time-series collection (config C) vs charging_sessions"
    if not timeseries_available(db):
        return {"query": q, "unavailable": f"Config C (time-series collection): {NOT_AVAILABLE}."}
    rng = {"start_time": {"$gte": datetime(2024, 6, 1), "$lt": datetime(2024, 7, 1)}}
    return {
        "query": q,
        "timeseries_C":       _stats(_explain_find(db, TS_COLL, rng)),
        "charging_sessions":  _stats(_explain_find(db, "charging_sessions", rng)),
    }


COMPARISONS = (compare_session_range_query, compare_city_aggregation, compare_geospatial, compare_timeseries_range)


def run_all(db):
    """Run every comparison. One the cluster refuses becomes an 'unavailable' row instead of an error."""
    out = []
    for fn in COMPARISONS:
        try:
            out.append(fn(db))
        except OperationFailure as e:
            name = (e.details or {}).get("codeName") or f"code {e.code}"
            out.append({"query": fn.__name__.removeprefix("compare_").replace("_", " "),
                         "unavailable": f"{NOT_AVAILABLE} ({name})"})
    return out
