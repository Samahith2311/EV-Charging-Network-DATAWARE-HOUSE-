"""
Query-optimisation experiment: 3 heavy queries x 4 configurations, before/after EXPLAIN.

    python scripts/run_experiment.py

  A  baseline            : copy of charging_sessions with NO secondary indexes
  B  + indexes           : same copy + compound/covering indexes
  C  + time partitioning : charging_sessions_ts (time-series collection, bucketed by time)
  D  + materialized view : mv_* collections (pre-aggregated by $merge)
  V  on-demand view      : db.createView (query 1 only; stores the pipeline, not the result)

Per (query, config): 1 warm-up, then 5 runs.
  exec_ms          = mean wall-clock of the full aggregate (includes network + client decode)
  planning_ms      = mean wall time of explain("queryPlanner") = plan selection without executing
                     (this server version reports no planningTimeMillis for aggregates; includes ~1 ms round trip)
  stage, docs_examined, keys_examined = from explain("executionStats")
  docs_returned    = rows the query returns
Output: report/results/perf_results.csv, report/results/perf_results.png
"""
import os
import sys
import time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pymongo import MongoClient, ASCENDING
from dotenv import load_dotenv
import pandas as pd
import plotly.express as px
from pipelines.views import (refresh_all_views, build_timeseries_collection, build_on_demand_view,
                            timeseries_available, NOT_AVAILABLE)

load_dotenv()
RUNS = 5
OUT = "report/results"
BASE = "exp_base"
MONTH = (2024, 6)   # month used by the hourly-load query

_lo = __import__("datetime").datetime(MONTH[0], MONTH[1], 1)
_hi = __import__("datetime").datetime(MONTH[0], MONTH[1] + 1, 1)
_RANGE = {"start_time": {"$gte": _lo, "$lt": _hi}}

# query -> config -> (collection, pipeline). A and B share the same pipeline/collection.
_q1 = [{"$match": {"status": "completed"}},
       {"$group": {"_id": {"y": {"$year": "$start_time"}, "m": {"$month": "$start_time"}, "city": "$station_city"},
                   "revenue": {"$sum": "$cost_inr"}}}, {"$sort": {"_id": 1}}]
_q2 = [{"$match": {"status": "completed", **_RANGE}},
       {"$group": {"_id": {"$hour": "$start_time"}, "energy_kwh": {"$sum": "$energy_kwh"}, "sessions": {"$sum": 1}}},
       {"$sort": {"_id": 1}}]
_q3 = [{"$match": {"status": "completed"}},
       {"$group": {"_id": "$station_id", "sessions": {"$sum": 1}}},
       {"$sort": {"sessions": -1}}, {"$limit": 10}]

QUERIES = {
    "monthly_revenue_per_city": {
        "A": (BASE, _q1), "B": (BASE, _q1),
        "C": ("charging_sessions_ts", [{"$match": {"status": "completed"}},
              {"$group": {"_id": {"y": {"$year": "$start_time"}, "m": {"$month": "$start_time"}, "city": "$meta.city"},
                          "revenue": {"$sum": "$cost_inr"}}}, {"$sort": {"_id": 1}}]),
        "D": ("mv_monthly_revenue", [{"$group": {"_id": {"y": "$_id.year", "m": "$_id.month", "city": "$_id.city"},
                                                  "revenue": {"$sum": "$revenue_inr"}}}, {"$sort": {"_id": 1}}]),
    },
    "hourly_load_one_month": {
        "A": (BASE, _q2), "B": (BASE, _q2), "C": ("charging_sessions_ts", _q2),
        "D": ("mv_hourly_load_profile", [{"$match": {"_id.year": MONTH[0], "_id.month": MONTH[1]}},
              {"$group": {"_id": "$_id.hour", "energy_kwh": {"$sum": "$energy_kwh"}, "sessions": {"$sum": "$sessions"}}},
              {"$sort": {"_id": 1}}]),
    },
    "top10_stations_by_utilization": {
        "A": (BASE, _q3), "B": (BASE, _q3),
        "C": ("charging_sessions_ts", [{"$match": {"status": "completed"}},
              {"$group": {"_id": "$meta.station_id", "sessions": {"$sum": 1}}},
              {"$sort": {"sessions": -1}}, {"$limit": 10}]),
        "D": ("mv_station_utilization", [{"$sort": {"sessions": -1}}, {"$limit": 10}]),
    },
}

_VIEW_Q1 = [{"$group": {"_id": {"y": "$_id.year", "m": "$_id.month", "city": "$_id.city"},
                         "revenue": {"$sum": "$revenue_inr"}}}, {"$sort": {"_id": 1}}]

# covering indexes tuned to the three queries (config B)
B_INDEXES = [
    [("status", ASCENDING), ("station_city", ASCENDING), ("start_time", ASCENDING), ("cost_inr", ASCENDING)],
    [("status", ASCENDING), ("start_time", ASCENDING), ("energy_kwh", ASCENDING)],
    [("status", ASCENDING), ("station_id", ASCENDING)],
]


def _walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from _walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from _walk(v)


def parse_explain(exp):
    """Pull stage, planning ms, docs/keys examined out of an explain('executionStats') document."""
    nodes = list(_walk(exp))
    stages = {n["stage"] for n in nodes if isinstance(n.get("stage"), str)}
    stage = "IXSCAN" if "IXSCAN" in stages else "COLLSCAN" if "COLLSCAN" in stages else (sorted(stages) or ["?"])[0]
    first = lambda k, default=0: next((n[k] for n in nodes if isinstance(n.get(k), (int, float))), default)
    return {"stage": stage, "planning_ms": first("planningTimeMillis"),
            "docs_examined": max((n.get("totalDocsExamined", 0) for n in nodes), default=0),
            "keys_examined": max((n.get("totalKeysExamined", 0) for n in nodes), default=0)}


def measure(db, coll, pipeline):
    list(db[coll].aggregate(pipeline))                       # warm-up
    times, plans = [], []
    for _ in range(RUNS):
        t = time.perf_counter()
        rows = list(db[coll].aggregate(pipeline))
        times.append((time.perf_counter() - t) * 1000)
    plan_ms = []
    for _ in range(RUNS):
        cmd = {"explain": {"aggregate": coll, "pipeline": pipeline, "cursor": {}}}
        t = time.perf_counter()
        db.command({**cmd, "verbosity": "queryPlanner"})
        plan_ms.append((time.perf_counter() - t) * 1000)
        plans.append(parse_explain(db.command({**cmd, "verbosity": "executionStats"})))
    avg = lambda k: sum(p[k] for p in plans) / RUNS
    return {"planning_ms": round(sum(plan_ms) / RUNS, 2), "exec_ms": round(sum(times) / RUNS, 2),
            "stage": plans[0]["stage"], "docs_examined": int(avg("docs_examined")),
            "keys_examined": int(avg("keys_examined")), "docs_returned": len(rows)}


def run(db):
    refresh_all_views(db)
    ts_ok = build_timeseries_collection(db) is not None     # None: refused here (e.g. Atlas free tier), skip C
    db[BASE].drop()
    db["charging_sessions"].aggregate([{"$match": {}}, {"$out": BASE}])      # index-free copy
    rows = []
    for config in ("ABCD" if ts_ok else "ABD"):
        if config == "B":
            for keys in B_INDEXES:
                db[BASE].create_index(keys)
        for qname, per_cfg in QUERIES.items():
            coll, pipeline = per_cfg[config]
            rows.append({"query": qname, "config": config, **measure(db, coll, pipeline)})
    build_on_demand_view(db)
    rows.append({"query": "monthly_revenue_per_city", "config": "V", **measure(db, "v_monthly_revenue", _VIEW_Q1)})
    db[BASE].drop()
    df = pd.DataFrame(rows)
    base = df[df.config == "A"].set_index("query")["exec_ms"]
    df["speedup_vs_A"] = df.apply(lambda r: round(base[r["query"]] / max(r["exec_ms"], 0.01), 1), axis=1)
    return df


def pruning_evidence(db):
    """Prove time-range pruning: units (time-series buckets / documents) examined for ranges of growing size."""
    from datetime import datetime
    ts = db["system.buckets.charging_sessions_ts"]
    total = ts.count_documents({})
    rows = []
    for label, lo, hi in [("1 day", datetime(2024, 6, 1), datetime(2024, 6, 2)),
                          ("1 month", datetime(2024, 6, 1), datetime(2024, 7, 1)),
                          ("1 year", datetime(2024, 1, 1), datetime(2025, 1, 1)),
                          ("all (3 years)", datetime(2022, 1, 1), datetime(2025, 1, 1))]:
        pipe = [{"$match": {"start_time": {"$gte": lo, "$lt": hi}}}, {"$count": "n"}]
        e = parse_explain(db.command({"explain": {"aggregate": "charging_sessions_ts", "pipeline": pipe, "cursor": {}},
                                      "verbosity": "executionStats"}))
        rows.append({"time_range": label, "stage": e["stage"], "buckets_examined": e["docs_examined"],
                     "buckets_total": total, "pct_of_collection": round(100 * e["docs_examined"] / total, 1)})
    return pd.DataFrame(rows)


def main():
    db = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"))[os.getenv("DB_NAME", "ev_charging_dw")]
    os.makedirs(OUT, exist_ok=True)
    df = run(db)
    df.to_csv(f"{OUT}/perf_results.csv", index=False)
    fig = px.bar(df, x="query", y="exec_ms", color="config", barmode="group", log_y=True,
                 labels={"exec_ms": "mean execution time (ms, log scale)"},
                 title="Query time by configuration (A baseline, B indexes, C time-series, D materialized view)")
    fig.write_image(f"{OUT}/perf_results.png", width=1100, height=550)
    print(df.to_string(index=False))
    if timeseries_available(db):
        pr = pruning_evidence(db)
        pr.to_csv(f"{OUT}/pruning_evidence.csv", index=False)
        print("\nTime-range pruning on charging_sessions_ts:\n" + pr.to_string(index=False))
    else:
        print(f"\nConfig C and the pruning evidence skipped: time-series collection {NOT_AVAILABLE}.")
    print("\nSpeed-up of D vs A:", df[df.config == "D"].set_index("query")["speedup_vs_A"].to_dict())


if __name__ == "__main__":
    main()
