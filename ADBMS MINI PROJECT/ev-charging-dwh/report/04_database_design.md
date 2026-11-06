# 4. Database Design

Full data dictionary, ER diagram and star/galaxy diagram: [`docs/schema.md`](../docs/schema.md).

## 4.1 Grain
Fact 1 `charging_sessions`: one charging session. Fact 2 `fact_station_downtime`: one downtime period.

## 4.2 Schema
Dimensions: `stations`, `connectors`, `vehicles`, `users`, `tariffs`, `dim_time` (hourly, `time_key` =
YYYYMMDDHH). Galaxy: both facts share `stations`, `connectors` and `dim_time`.
(Insert the star/galaxy and ER diagrams from `docs/schema.md` here.)

## 4.3 Temporal design
`station_status_history` is an SCD Type 2 table: `valid_from`, `valid_to` (null = current row).

## 4.4 Spatial design
GeoJSON `Point` locations with `2dsphere` indexes on `stations` and `charging_sessions`.

## 4.5 Indexing
Compound `(station_id, start_time)`; single-field indexes on foreign keys; partial index on non-completed
sessions; unique partial index so a connector has at most one open fault; `2dsphere`; low-cardinality compound
indexes. Bitmap indexes are not available in MongoDB; the equivalent and its evidence are in
[`docs/bitmap_note.md`](../docs/bitmap_note.md).

## 4.6 Partitioning
`charging_sessions_ts`, a MongoDB time-series collection (time field `start_time`, meta field
`{station_id, city, connector_type}`). Chosen over monthly collections because the server already buckets and
prunes by time, with no query routing across collections.

## 4.7 Materialized views
`mv_daily_station_utilization`, `mv_station_utilization`, `mv_monthly_revenue`, `mv_hourly_load_profile`,
built with `$merge` and refreshed by `refresh_all_views`.
