# Viva Q&A (this project, MongoDB)

Numbers come from `report/results/` (final rebuild). Timings are single-machine and noisy: the same
experiment gave a D-vs-A speed-up of 27x to 98x for query 1 across three runs, so quote ranges.

### 1. What is the grain?
`charging_sessions`: **one charging session** (one vehicle, one connector, one station, one start hour via
`time_key`). Measures: `energy_kwh`, `cost_inr`, `duration_min`. The second fact `fact_station_downtime` has a
different grain: one downtime period of a station or connector.

### 2. Why do star/warehouse modelling in MongoDB at all?
Because the workload is analytical (aggregate millions of events by time, place, connector), the useful
structure is facts + dimensions regardless of the engine. MongoDB stores it as collections: the fact is one
document per session, dimensions are small collections joined by `$lookup` or by `time_key`, and the
attributes used in almost every query (`station_city`, `connector_type`) are copied into the fact so most
OLAP queries need no join. The cost is duplication and no enforced foreign keys (docs/schema.md).

### 3. Roll-up vs drill-down?
Both move along a hierarchy (hour, day, month, year). **Roll-up** goes to a coarser level, `olap.roll_up(db,
"month")`. **Drill-down** goes to finer detail, `olap.drill_down(db, 2024, 7)` returns the days of July 2024
and `(2024, 7, 9)` its hours. The dashboard Time Analytics "Drill-down" tab does year, month, day, hour.

### 4. Slice vs dice?
**Slice** fixes one dimension: `olap.slice(db, "Pune")`. **Dice** restricts several at once:
`olap.dice(db, ["Pune","Delhi"], ["DC_CCS2"], weekend=True)`. (Pivot rotates a dimension into columns;
`cube_like` returns every combination of city x connector type x vehicle model with subtotals, 8 grouping sets.)

### 5. Materialized view vs view?
A **view** (`createView`, here `v_monthly_revenue`) stores only the pipeline and re-runs it on every read:
always fresh, no speed-up. Measured 811 ms vs 395 ms on the raw collection (the view adds work, 0.5x).
A **materialized view** (`$merge` into `mv_monthly_revenue`) stores the result: 14.5 ms (27x), but is stale until
`refresh_all_views` runs.

### 6. What is the partitioning equivalent, and how do you prove pruning?
MongoDB has no declarative partitions. I use a **time-series collection** `charging_sessions_ts`
(`timeField start_time`, `metaField {station_id, city, connector_type}`, granularity hours); the server stores
it as time-bucketed blocks and prunes by time. Evidence (`report/results/pruning_evidence.csv`, from
`explain("executionStats")`, stage `CLUSTERED_IXSCAN`): of 16,985 buckets, a 1-day range examines 541 (3.2%),
1 month 1,015 (6.0%), 1 year 6,699 (39.4%), full range 16,985 (100%). Caveat: it does not help full-history
aggregations (config C was 0.4x to 0.6x on those). I chose it over monthly collections because the routing
and the `$unionWith` view would be hand-written.

### 7. Why does MongoDB have no bitmap index?
A bitmap index keeps one bit-vector per distinct value, so `status = failed AND is_weekend` is a bitwise AND;
it suits low-cardinality columns. MongoDB (and PostgreSQL) have no persistent bitmap index; PostgreSQL builds
bitmaps at query time, MongoDB does not. The closest equivalents are compound and partial indexes.
Evidence (`docs/bitmap_note.md`): two single-field indexes made the planner use one index (872 documents
fetched); a compound index fetched 168, exactly the result size. No "Bitmap Heap Scan" exists in MongoDB.

### 8. How does the fault trigger work, and what are its drawbacks?
Rule: 3 or more failed/interrupted sessions on one connector within a rolling 24 h window raises a fault:
insert `charger_faults`, close the station's current `station_status_history` row, open a `maintenance` row, set the
station to `maintenance`. It runs in `insert_session` (app level) or in a Change Stream monitor (replica set).
Drawbacks: (a) not a real trigger: writers that bypass `services.session_service` skip it unless the Change
Stream runs; (b) the Change Stream needs a replica set (verified on a local single-node replica set; the standalone fallback also works);
(c) the monitor keeps no resume token, so events during downtime are missed (the scan fallback recovers
them); (d) the four writes are not one transaction; (e) one bad connector puts the whole station in
maintenance; (f) the unique partial index makes it idempotent but out-of-order inserts can be missed.

### 9. What makes it active, temporal, spatial?
**Active:** the database state reacts to events by itself (fault rule above). **Temporal:**
`station_status_history` has `valid_from`/`valid_to`, so "what was station X's status on 5 May 2023?" is
answerable. **Spatial:** GeoJSON points with `2dsphere` indexes; `nearest_charger(lat, lon, connector_type)` uses
`$geoNear`, restricted to active stations with an available connector of that type.

### 10. What is a galaxy schema, and where is yours?
Several fact tables sharing dimensions. `charging_sessions` and `fact_station_downtime` share `stations`,
`connectors` and `dim_time`. `olap.downtime_vs_sessions` joins the two facts at city x month with
`$unionWith` (sessions, failures, faults, downtime hours).

### 11. What is SCD Type 2?
Keep history by adding a row per change instead of overwriting. Each row has `valid_from`, `valid_to`
(null = current). `update_station_status` closes the current row and opens the new one; exactly one row per
station has `valid_to = null` (tested). Type 1 overwrites; Type 3 keeps one previous value.

### 12. Why MongoDB instead of PostgreSQL?
The project began as PostgreSQL + PostGIS and moved because sessions are naturally event documents, the real
BEE station data is semi-structured, and geospatial, time-series collections, `$merge`, `$setWindowFields`
and Change Streams cover the special-database requirements natively. What MongoDB lacks versus PostgreSQL:
SQL, enforced foreign keys, declarative partitioning, native triggers and procedures, bitmap scans
(docs/mongodb_vs_sql.md).
