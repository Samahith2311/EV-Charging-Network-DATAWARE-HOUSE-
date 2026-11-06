# Viva Q&A (MongoDB version)

Numbers come from `reports/perf_results.csv` and `reports/business_answers.md` (one run; timings vary
by a few ms between runs).

### 1. Why MongoDB instead of PostgreSQL?
The original spec was PostgreSQL + PostGIS. MongoDB fits this data: a session is one event document with the
OLAP attributes (`station_city`, `connector_type`) denormalised in, so most queries need no join; the real BEE
station data is semi-structured; and the special-database features are built in (`2dsphere` + `$geoNear`,
time-series collections, `$merge`, `$setWindowFields`, Change Streams). The cost: no enforced foreign keys
and no SQL; consistency of references is kept by the loader and tests. Every PostgreSQL requirement has a
mapped equivalent (README table).

### 2. What is the grain?
The grain of the main fact `charging_sessions` is **one charging session**: one vehicle, on one connector, at
one station, starting in one hour (`time_key`). Measures: `energy_kwh`, `cost_inr`, `duration_min`. The second
fact `fact_station_downtime` has a different grain: **one downtime period of a station or connector**.

### 3. Star vs galaxy schema: which is yours?
Both. One fact with its dimensions (stations, connectors, vehicles, users, tariffs, `dim_time`) is a star.
Adding a second fact, `fact_station_downtime`, that shares the dimensions `stations`, `connectors` and
`dim_time` makes it a galaxy (fact constellation).

### 4. Roll-up vs drill-down?
Both move along a hierarchy (hour, day, month, year). **Roll-up** goes up to a coarser level (hours into
days into months): `olap.roll_up(db, "month")`. **Drill-down** goes down to finer detail:
`olap.drill_down(db, 2024, 7)` returns the days of July 2024, and adding a day returns its hours. The dashboard
"Drill-down" tab does year, month, day, hour.

### 5. Slice vs dice vs cube?
**Slice** fixes one dimension (`city = Pune`): `olap.slice_`. **Dice** restricts several at once (cities,
connector types, weekend): `olap.dice`. **Pivot** turns a dimension into columns (hour x city):
`olap.pivot_hour_by_city`. **Cube** returns every combination of city x connector type x vehicle type including
subtotals and the grand total (8 grouping sets, a `null` meaning ALL), the equivalent of SQL
`CUBE` / `GROUPING SETS`: `olap.cube`.

### 6. Materialized view vs view?
A view stores only the query and re-runs it every time. A materialized view stores the **result**, so reads are
fast but can be stale until refreshed. MongoDB's `$merge` writes an aggregation result into a collection:
`mv_monthly_revenue`, `mv_hourly_load_profile`, `mv_daily_station_utilization`, `mv_station_utilization`,
refreshed by `refresh_all_views`. Measured: monthly revenue per city 113 ms on the raw data vs 3.4 ms from the
view (33x); top-10 stations 40 ms vs 0.6 ms (66x).

### 7. What makes it an active database?
It reacts to data changes by itself. When a failed or interrupted session is inserted, the fault rule runs:
3 or more failures on the same connector within 24 hours inserts a row into `charger_faults`, closes the
station's current status row, opens a `maintenance` row, and marks the station `maintenance` so it is
excluded from `nearest_charger`. With a replica set a Change Stream triggers this for any insert, like a
trigger. Without one, `insert_session` / `scan_and_detect` apply the same rule at application level (the
documented fallback). Demo: `scripts/demo_triggers.py`.

### 8. What makes it temporal?
Station state has a time dimension: `station_status_history` rows carry `valid_from` and `valid_to`
(valid time), so we can ask "what was the status of station X on 5 May 2023?". `charging_sessions` is also
time-stamped, and `dim_time` is the time dimension. Rows are never overwritten: a change closes one row and
opens another.

### 9. What makes it spatial?
Stations and sessions store GeoJSON `Point`s (`[lon, lat]`) with `2dsphere` indexes.
`nearest_charger(lat, lon, connector_type)` uses `$geoNear` (distance-ordered, spherical, index-backed),
restricted to ACTIVE stations with an available connector of that type. The dashboard map plots stations
on OpenStreetMap, coloured by utilization.

### 10. What is SCD Type 2?
A slowly changing dimension keeps history by **adding a new row** per change instead of overwriting.
Each row has `valid_from`, `valid_to` (null = current). When the fault rule fires, the current `active` row
gets `valid_to = now` and a new `maintenance` row opens with `valid_from = now`; on repair the reverse
happens. Exactly one row per station has `valid_to = null` (tested in `tests/test_dwh.py`). Type 1 would
overwrite and lose history; Type 3 keeps only one previous value.

### 11. Indexing, bitmap, partitioning and the optimisation result?
Indexes (`db/schema.py`): compound `(station_id, start_time)`, single-field FK indexes, a partial index on
non-completed sessions, `2dsphere`, and low-cardinality compound indexes. MongoDB (like PostgreSQL) has no
persistent bitmap index; a compound index plays that role (`docs/bitmap_note.md`: 872 documents fetched with
two single-field indexes vs 168 with a compound index). Partitioning equivalent: the time-series collection
`charging_sessions_ts`. Experiment (`pipelines/experiment.py`, 3 queries x 4 configurations, 5 runs):
indexes (B) helped most for the one-month range query (42.9 ms to 3.8 ms); the time-series collection (C)
helped time-range queries but not full-history scans; materialized views (D) gave 33x, 11.7x and 66.5x over
the baseline (A).
