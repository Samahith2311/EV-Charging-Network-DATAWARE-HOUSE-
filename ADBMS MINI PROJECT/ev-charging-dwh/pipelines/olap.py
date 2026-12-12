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


def station_utilization(db, limit=20, cities=None, connector_types=None, weekend=None):
    """Slice/dice: top station utilization, optionally restricted by cities, connector types
    and weekend (True / False / None = both)."""
    match = {"status": "completed"}
    if cities:
        match["station_city"] = {"$in": list(cities)}
    if connector_types:
        match["connector_type"] = {"$in": list(connector_types)}
    if weekend is not None:
        wk = {"$in": [{"$dayOfWeek": "$start_time"}, [1, 7]]}
        match["$expr"] = wk if weekend else {"$not": [wk]}
    return list(db["charging_sessions"].aggregate([
        {"$match": match},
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


def kpi_overview(db, start=None, end=None):
    """Single-doc KPI summary for the overview page. Optional [start, end) date range.
    One pass with conditional sums (no $facet, which buffers every document per branch):
    completed-session totals and averages, failed + interrupted count, distinct stations."""
    rng = {k: v for k, v in (("$gte", start), ("$lt", end)) if v is not None}
    done = {"$eq": ["$status", "completed"]}
    r = list(db["charging_sessions"].aggregate(([{"$match": {"start_time": rng}}] if rng else []) + [
        {"$group": {
            "_id": None,
            "total_sessions": {"$sum": {"$cond": [done, 1, 0]}},
            "total_energy_kwh": {"$sum": {"$cond": [done, "$energy_kwh", 0]}},
            "total_revenue_inr": {"$sum": {"$cond": [done, "$cost_inr", 0]}},
            "avg_duration_min": {"$avg": {"$cond": [done, "$duration_min", None]}},   # $avg skips nulls
            "avg_energy_kwh": {"$avg": {"$cond": [done, "$energy_kwh", None]}},
            "total_faults": {"$sum": {"$cond": [{"$in": ["$status", ["failed", "interrupted"]]}, 1, 0]}},
            "stations": {"$addToSet": "$station_id"},
        }},
        {"$addFields": {"active_stations": {"$size": "$stations"}}},
        {"$project": {"_id": 0, "stations": 0}},
    ]))
    # no completed sessions -> averages are null: leave them out, as before, so callers fall back to 0
    return {k: v for k, v in r[0].items() if v is not None} if r else {}


# ═══ Named OLAP operations ════════════════════════════════════════════════════
from datetime import timedelta
from itertools import combinations

LEVELS = ("hour", "day", "month", "year")
_MEASURES = {"sessions": {"$sum": 1}, "energy_kwh": {"$sum": "$energy_kwh"},
             "revenue_inr": {"$sum": "$cost_inr"}}


def _agg(db, pipeline):
    return list(db["charging_sessions"].aggregate(pipeline))


def roll_up(db, level="month", match=None):
    """OLAP ROLL-UP: aggregate completed sessions up the time hierarchy
    hour -> day -> month -> year (coarser `level` = higher roll-up). `match` adds a filter."""
    if level not in LEVELS:
        raise ValueError(f"level must be one of {LEVELS}")
    return _agg(db, [
        {"$match": {"status": "completed", **(match or {})}},
        {"$group": {"_id": {"$dateTrunc": {"date": "$start_time", "unit": level}}, **_MEASURES}},
        {"$sort": {"_id": 1}}])


def drill_down(db, year, month=None, day=None):
    """OLAP DRILL-DOWN: go one level finer than the one given.
    year -> its months; (year, month) -> its days; (year, month, day) -> its hours."""
    if month is None:
        unit, lo, hi = "month", datetime(year, 1, 1), datetime(year + 1, 1, 1)
    elif day is None:
        lo = datetime(year, month, 1)
        hi = datetime(year + (month == 12), month % 12 + 1, 1)
        unit = "day"
    else:
        lo = datetime(year, month, day)
        hi, unit = lo + timedelta(days=1), "hour"
    return roll_up(db, unit, {"start_time": {"$gte": lo, "$lt": hi}})


def slice(db, city="Pune"):
    """OLAP SLICE: fix ONE dimension (city = Pune) and keep the rest (monthly totals)."""
    return roll_up(db, "month", {"station_city": city})


def dice(db, cities, connector_types, weekend=None):
    """OLAP DICE: restrict SEVERAL dimensions at once (cities x connector types x weekend flag;
    weekend=True/False/None). Returns totals per (city, connector_type)."""
    match = {"status": "completed", "station_city": {"$in": list(cities)},
             "connector_type": {"$in": list(connector_types)}}
    if weekend is not None:
        wk = {"$in": [{"$dayOfWeek": "$start_time"}, [1, 7]]}
        match["$expr"] = wk if weekend else {"$not": [wk]}
    return _agg(db, [{"$match": match},
        {"$group": {"_id": {"city": "$station_city", "connector_type": "$connector_type"}, **_MEASURES}},
        {"$sort": {"_id.city": 1, "_id.connector_type": 1}}])


def pivot_hour_by_city(db):
    """OLAP PIVOT: rotate the city dimension into columns -> one row per hour-of-day,
    one column per city holding the session count."""
    return _agg(db, [
        {"$match": {"status": "completed"}},
        {"$group": {"_id": {"hour": {"$hour": "$start_time"}, "city": "$station_city"}, "n": {"$sum": 1}}},
        {"$group": {"_id": "$_id.hour", "cells": {"$push": {"k": "$_id.city", "v": "$n"}}}},
        {"$replaceRoot": {"newRoot": {"$mergeObjects": [{"hour": "$_id"}, {"$arrayToObject": "$cells"}]}}},
        {"$sort": {"hour": 1}}])


def cube_like(db, dims=("city", "connector_type", "vehicle_model")):
    """CUBE / ROLLUP / GROUPING SETS equivalent: every combination of the dimensions
    (2^n grouping sets, incl. the grand total). A rolled-up dimension is null = 'ALL'.
    vehicle_model = make + model of the vehicle. One $facet branch per grouping set."""
    field = {"city": "$station_city", "connector_type": "$connector_type", "vehicle_model": "$vmodel"}
    pre = [{"$match": {"status": "completed"}},
           {"$lookup": {"from": "vehicles", "localField": "vehicle_id", "foreignField": "_id",
                        "as": "v", "pipeline": [{"$project": {"make": 1, "model": 1}}]}},
           {"$addFields": {"vmodel": {"$concat": [{"$first": "$v.make"}, " ", {"$first": "$v.model"}]}}}]
    facets, names = {}, []
    for r in range(len(dims) + 1):
        for sub in combinations(dims, r):
            name = f"g{len(names)}"
            names.append(name)
            gid = {d: field[d] for d in sub} or None
            facets[name] = [
                {"$group": {"_id": gid, **_MEASURES}},
                {"$project": {"_id": 0, **{d: (f"$_id.{d}" if d in sub else {"$literal": None}) for d in dims},
                              "grouping": {"$literal": "+".join(sub) or "grand_total"},
                              "sessions": 1, "energy_kwh": 1, "revenue_inr": 1}}]
    rows = _agg(db, pre + [{"$facet": facets},
        {"$project": {"rows": {"$concatArrays": [f"${n}" for n in names]}}},
        {"$unwind": "$rows"}, {"$replaceRoot": {"newRoot": "$rows"}}])
    return sorted(rows, key=lambda x: (len(x["grouping"].split("+")) if x["grouping"] != "grand_total" else 0,
                                       x["grouping"], -x["sessions"]))


def month_over_month_growth(db, by_city=False):
    """Month-over-month energy growth (time-series analysis) using $setWindowFields + $shift:
    mom_pct = (energy - previous month's energy) / previous * 100."""
    gid = {"y": {"$year": "$start_time"}, "m": {"$month": "$start_time"}}
    if by_city:
        gid["city"] = "$station_city"
    return _agg(db, [
        {"$match": {"status": "completed"}},
        {"$group": {"_id": gid, "energy_kwh": {"$sum": "$energy_kwh"}, "sessions": {"$sum": 1}}},
        {"$setWindowFields": {
            "partitionBy": "$_id.city" if by_city else None,
            "sortBy": {"_id.y": 1, "_id.m": 1},
            "output": {"prev_kwh": {"$shift": {"output": "$energy_kwh", "by": -1}}}}},
        {"$addFields": {"mom_pct": {"$cond": [{"$in": ["$prev_kwh", [None, 0]]}, None,
            {"$round": [{"$multiply": [{"$divide": [{"$subtract": ["$energy_kwh", "$prev_kwh"]},
                                                      "$prev_kwh"]}, 100]}, 2]}]}}},
        {"$sort": {"_id.city": 1, "_id.y": 1, "_id.m": 1}} if by_city else {"$sort": {"_id.y": 1, "_id.m": 1}}])


# ═══ Business-question helpers ═══════════════════════════════════════════════

def peak_hours_by_city(db, top=3):
    """Q1: per city, the `top` hours of day with the highest energy drawn (peak grid load)."""
    return _agg(db, [
        {"$match": {"status": "completed"}},
        {"$group": {"_id": {"city": "$station_city", "hour": {"$hour": "$start_time"}},
                    "energy_kwh": {"$sum": "$energy_kwh"}, "sessions": {"$sum": 1}}},
        {"$sort": {"energy_kwh": -1}},
        {"$group": {"_id": "$_id.city", "hours": {"$push": {"hour": "$_id.hour", "energy_kwh": {"$round": ["$energy_kwh", 1]}, "sessions": "$sessions"}}}},
        {"$project": {"city": "$_id", "_id": 0, "peak": {"$slice": ["$hours", top]}}},
        {"$sort": {"city": 1}}])


def station_utilization_pct(db, under=15, over=80):
    """Q2: utilization per synthetic station = sessions / sessions of the busiest station in the
    same city x 100 (relative index). Also returns absolute connector-time utilization.
    under_used < `under`, over_used >= `over`, else normal."""
    first = db["charging_sessions"].find_one({}, {"start_time": 1}, sort=[("start_time", 1)])
    last = db["charging_sessions"].find_one({}, {"start_time": 1}, sort=[("start_time", -1)])
    if first is None:                       # no sessions (empty or missing collection)
        return []
    span_min = max((last["start_time"] - first["start_time"]).total_seconds() / 60, 1)
    return _agg(db, [
        {"$match": {"status": "completed"}},
        {"$group": {"_id": "$station_id", "city": {"$first": "$station_city"},
                    "sessions": {"$sum": 1}, "busy_min": {"$sum": "$duration_min"}}},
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


def connector_revenue_per_kwh(db):
    """Q3: revenue per kWh by connector type."""
    return _agg(db, [
        {"$match": {"status": "completed"}},
        {"$group": {"_id": "$connector_type", **_MEASURES}},
        {"$addFields": {"revenue_per_kwh": {"$round": [{"$divide": ["$revenue_inr", "$energy_kwh"]}, 2]}}},
        {"$sort": {"revenue_per_kwh": -1}}])


def weekend_vs_weekday(db):
    """Q4: sessions/energy/revenue per DAY for weekends vs weekdays (normalised by day count)."""
    return _agg(db, [
        {"$match": {"status": "completed"}},
        {"$group": {"_id": {"$cond": [{"$in": [{"$dayOfWeek": "$start_time"}, [1, 7]]}, "weekend", "weekday"]},
                    **_MEASURES, "days": {"$addToSet": {"$dateTrunc": {"date": "$start_time", "unit": "day"}}}}},
        {"$addFields": {"days": {"$size": "$days"}}},
        {"$addFields": {"sessions_per_day": {"$round": [{"$divide": ["$sessions", "$days"]}, 1]},
                        "energy_per_day": {"$round": [{"$divide": ["$energy_kwh", "$days"]}, 1]},
                        "revenue_per_day": {"$round": [{"$divide": ["$revenue_inr", "$days"]}, 1]}}}])


def failure_rate_by_connector(db, min_sessions=30, limit=10):
    """Q5: connectors with the highest share of failed/interrupted sessions."""
    return _agg(db, [
        {"$group": {"_id": "$connector_id", "city": {"$first": "$station_city"},
                    "connector_type": {"$first": "$connector_type"}, "station_id": {"$first": "$station_id"},
                    "sessions": {"$sum": 1},
                    "failures": {"$sum": {"$cond": [{"$in": ["$status", ["failed", "interrupted"]]}, 1, 0]}}}},
        {"$match": {"sessions": {"$gte": min_sessions}}},
        {"$addFields": {"failure_rate_pct": {"$round": [{"$multiply": [{"$divide": ["$failures", "$sessions"]}, 100]}, 1]}}},
        {"$sort": {"failure_rate_pct": -1}}, {"$limit": limit}])


def downtime_vs_sessions(db):
    """GALAXY query: joins both fact tables (charging_sessions and fact_station_downtime) on their
    shared dimensions (city, year, month of dim_time). $unionWith stacks the two facts at the same
    grain, then one $group merges them. availability_pct = share of hours in the month not lost to downtime
    (city-level, so it is indicative: downtime hours / (stations x hours in month))."""
    key = {"city": None, "y": {"$year": "$start_time"}, "m": {"$month": "$start_time"}}
    sess_key = {**key, "city": "$station_city"}
    down_key = {**key, "city": "$city"}
    return _agg(db, [
        {"$group": {"_id": sess_key, "sessions": {"$sum": 1}, "failures": {"$sum": {"$cond": [
            {"$in": ["$status", ["failed", "interrupted"]]}, 1, 0]}}}},
        {"$unionWith": {"coll": "fact_station_downtime", "pipeline": [
            {"$group": {"_id": down_key, "faults": {"$sum": 1}, "downtime_hours": {"$sum": "$duration_hours"}}}]}},
        {"$group": {"_id": "$_id", "sessions": {"$sum": "$sessions"}, "failures": {"$sum": "$failures"},
                    "faults": {"$sum": "$faults"}, "downtime_hours": {"$sum": "$downtime_hours"}}},
        {"$sort": {"_id.city": 1, "_id.y": 1, "_id.m": 1}}])


# ═══ Capacity planning ═══════════════════════════════════════════════════════

RELIABILITY_FORMULA = "reliability = max(0, 100 - failure_rate_pct - 2 x repeated_faults)"


def reliability_score(failure_rate_pct, faults):
    """100 minus the failure rate (percentage points) minus 2 points per repeated fault, floored at 0."""
    return round(max(0.0, 100.0 - failure_rate_pct - 2.0 * faults), 1)


def recommendation(util_class, reliability):
    """Rule used on the Capacity Planning page."""
    if reliability < 50:
        return "Repair / replace chargers first"
    if util_class == "over_used":
        return "Add chargers" if reliability >= 80 else "Fix reliability, then add chargers"
    if util_class == "under_used":
        return "Under-used: promote or relocate"
    return "OK"


def capacity_planning(db, under=15, over=80):
    """
    One row per station that has completed sessions: utilization (reuses station_utilization_pct),
    failure rate over ALL its sessions, repeated faults, reliability score and a recommendation.
    Utilization = sessions / sessions of the busiest station in the same city x 100 (relative index).
    """
    util = {u["_id"]: u for u in station_utilization_pct(db, under, over)}
    fail = {r["_id"]: r for r in _agg(db, [{"$group": {"_id": "$station_id", "all_sessions": {"$sum": 1},
            "failures": {"$sum": {"$cond": [{"$in": ["$status", ["failed", "interrupted"]]}, 1, 0]}}}}])}
    faults = {r["_id"]: r["n"] for r in db["charger_faults"].aggregate(
        [{"$group": {"_id": "$station_id", "n": {"$sum": 1}}}])}
    names = {s["_id"]: s for s in db["stations"].find({"_id": {"$in": list(util)}}, {"name": 1, "station_type": 1})}
    rows = []
    for sid, u in util.items():
        f = fail.get(sid, {"all_sessions": u["sessions"], "failures": 0})
        rate = round(100.0 * f["failures"] / f["all_sessions"], 2) if f["all_sessions"] else 0.0
        n_faults = faults.get(sid, 0)
        rel = reliability_score(rate, n_faults)
        rows.append({"station_id": sid, "station": names.get(sid, {}).get("name"), "city": u["city"],
                     "station_type": names.get(sid, {}).get("station_type"), "sessions": u["sessions"],
                     "utilization_pct": u["utilization_pct"], "class": u["class"], "failure_rate_pct": rate,
                     "repeated_faults": n_faults, "reliability_score": rel,
                     "recommendation": recommendation(u["class"], rel)})
    return sorted(rows, key=lambda r: -r["utilization_pct"])
