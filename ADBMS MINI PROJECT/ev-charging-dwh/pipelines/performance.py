"""
Query performance comparisons using explain("executionStats").
Returns dicts with executionTimeMillis, totalDocsExamined, totalKeysExamined.
Never fabricates numbers — all values come directly from MongoDB explain output.
"""


def _stats(explain_result):
    es = explain_result.get("executionStats", {})
    return {
        "time_ms":       es.get("executionTimeMillis"),
        "docs_examined": es.get("totalDocsExamined"),
        "keys_examined": es.get("totalKeysExamined"),
        "docs_returned": es.get("nReturned"),
        "winning_plan":  explain_result.get("queryPlanner", {})
                             .get("winningPlan", {}).get("stage"),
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

    with_index = db["charging_sessions"].find(query).explain("executionStats")
    # Hint COLLSCAN to simulate no-index baseline
    without_index = (
        db["charging_sessions"]
        .find(query)
        .hint("$natural")
        .explain("executionStats")
    )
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
    raw_explain = list(db["charging_sessions"].aggregate(
        [
            {"$match": {"station_city": city, "status": "completed"}},
            {"$group": {"_id": None, "total_energy": {"$sum": "$energy_kwh"}}},
        ],
        explain=True,
    ))
    raw_stats = raw_explain[0].get("executionStats", {}) if raw_explain else {}

    # From analytics_summary (indexed period+city lookup)
    summary_explain = list(db["analytics_summary"].aggregate(
        [
            {"$match": {"city": city, "data_grain": "monthly_city"}},
            {"$group": {"_id": None, "total_energy": {"$sum": "$energy_kwh"}}},
        ],
        explain=True,
    ))
    summary_stats = summary_explain[0].get("executionStats", {}) if summary_explain else {}

    def _pick(es):
        return {
            "time_ms":       es.get("executionTimeMillis"),
            "docs_examined": es.get("totalDocsExamined"),
            "docs_returned": es.get("nReturned"),
        }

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
    geo_explain = list(db["stations"].aggregate(
        [{"$geoNear": {
            "near":          {"type": "Point", "coordinates": [lon, lat]},
            "distanceField": "d",
            "maxDistance":   5000,
            "spherical":     True,
        }}],
        explain=True,
    ))
    geo_stats = geo_explain[0].get("executionStats", {}) if geo_explain else {}

    # Naive bounding box (no spatial index used)
    deg = 0.045  # ~5 km
    box_explain = (
        db["stations"]
        .find({"location.coordinates.0": {"$gte": lon - deg, "$lte": lon + deg},
               "location.coordinates.1": {"$gte": lat - deg, "$lte": lat + deg}})
        .hint("$natural")
        .explain("executionStats")
    )

    return {
        "query": "stations within 5 km of Bangalore center",
        "geoNear_2dsphere": _stats(geo_explain[0] if geo_explain else {}),
        "bbox_collscan":    _stats(box_explain),
    }


def run_all(db):
    """Run all three comparisons and return results list."""
    return [
        compare_session_range_query(db),
        compare_city_aggregation(db),
        compare_geospatial(db),
    ]
