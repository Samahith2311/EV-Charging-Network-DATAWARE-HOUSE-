# 5. Implementation

## 5.1 Data generation (`data_generator/generate_sessions.py`)
75,000 sessions over 2022-2024 on 200 synthetic stations (8 cities). Realism rules:
- 7 "problem" connectors carry clustered failures (25 bad days each), so fault detection has real targets;
  about 2.5% of all sessions end `failed` or `interrupted`;
- hour-of-day weights: 8-10h x2.5 and 18-22h x3;
- weekend boost at `mall` and `highway` stations;
- 2% month-over-month volume growth;
- lognormal station popularity (a few busy and a few quiet stations);
- tariff follows connector type and the cost is computed by the same `calc_cost` used on the insert path.
Rejected rows are logged to `report/results/load_rejects.log` (none in the final run). An earlier discrepancy
(75,000 generated vs 63,659 reported) was not data loss: 63,659 was the count of `completed` sessions only.

## 5.2 Real data (`ingestion/ingest_real.py`)
BEE stations, TSSPDCL Hyderabad monthly consumption and BESCOM annual consumption, stored in `stations` and
`analytics_summary`.

## 5.3 Warehouse build
`pipelines/warehouse.py` builds `dim_time` (26,304 hourly rows), backfills `time_key`, and builds
`fact_station_downtime`.

## 5.4 Active layer (`services/session_service.py`, `pipelines/active.py`)
MongoDB has no triggers or stored procedures, so the service module `services/session_service.py` plays that role
(mapping in `docs/mongodb_vs_sql.md`):
- `calc_cost(connector_type, kwh, start_time)`: peak (8-10h, 18-22h) or off-peak tariff.
- `insert_session` (BEFORE/AFTER INSERT): fills `time_key`, duration, tariff and cost, inserts, then applies the fault rule.
- `update_station_status`, `resolve_fault`, `refresh_all_views`: SCD2 and maintenance procedures.
- `apply_fault_rule`: 3 failures on a connector in 24 h creates a `charger_faults` row, closes the station's
  current status row, opens a `maintenance` row, and marks the station `maintenance`.
- Change Stream monitor (replica set) or `scan_and_detect` fallback (standalone).
- `nearest_charger(lat, lon, connector_type)`: `$geoNear` on ACTIVE stations.
- `archive_old_sessions(months=18)`: copies to `sessions_archive`, verifies, then deletes.
Demo: `scripts/demo_trigger.py`.

## 5.5 OLAP (`pipelines/olap.py`)
`roll_up`, `drill_down`, `slice`, `dice`, `pivot_hour_by_city`, `cube_like` (`$facet`, 8 grouping sets over
city x connector type x vehicle model), `month_over_month_growth` (`$setWindowFields` + `$shift`) and
`downtime_vs_sessions` (joins both facts with `$unionWith`).

## 5.6 Optimisation (`scripts/run_experiment.py`)
3 heavy queries x 4 configurations (plus an on-demand `createView` contrast); planning time, stage,
documents examined and mean execution time over 5 runs, plus time-range pruning evidence; see chapter 6.

## 5.7 Dashboard and tests
Streamlit dashboard with 11 pages (`app/dashboard.py`). `tests/test_dwh.py` has 41 tests (cost, fault trigger
and SCD2, nearest charger, OLAP operations, archive, load counts) that run on a throwaway database.
