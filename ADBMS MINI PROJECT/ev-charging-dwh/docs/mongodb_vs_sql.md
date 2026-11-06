# MongoDB vs SQL databases: honest mapping

| Requirement | SQL database (PostgreSQL / Oracle) | This project (MongoDB) | Difference to be aware of |
|---|---|---|---|
| Star / galaxy schema | tables, PK/FK constraints | collections, ObjectId / `time_key` references | no enforced foreign keys; consistency by loader + tests |
| Roll-up / cube | `GROUP BY ROLLUP / CUBE / GROUPING SETS` | `$group`, `$facet` per grouping set (`cube_like`) | cube is emulated, 2^n pipelines |
| Drill-down, slice, dice, pivot | SQL filters, `PIVOT` / `FILTER` | `$match`, `$group`, `$arrayToObject` | same results, different syntax |
| Window functions | `LAG() OVER` | `$setWindowFields` + `$shift` | equivalent |
| Trigger | `CREATE TRIGGER` fires for every writer | Change Stream (replica set) or app-level `insert_session` | not transactional with the write; app level is bypassable |
| Function / procedure | `CREATE FUNCTION / PROCEDURE` | Python functions in `services/` and `pipelines/` | logic lives in the app, not in the database |
| Temporal / SCD2 | rows with validity columns | `station_status_history` | same pattern, no temporal-table syntax |
| Spatial | PostGIS | GeoJSON + `2dsphere` + `$geoNear` | fewer geometry operations than PostGIS |
| Index | B-tree, BRIN, GiST, hash, bitmap scan | B-tree style, compound, partial, `2dsphere` | **no bitmap index; no `Bitmap Heap Scan`** |
| Partitioning | `PARTITION BY RANGE` | time-series collection (bucketing by time) | not declarative; no benefit for full-history scans |
| Materialized view | `CREATE MATERIALIZED VIEW`, `REFRESH` | aggregation ending in `$merge`, `refresh_all_views` | refresh is a manual job; no automatic staleness tracking |
| View | `CREATE VIEW` | `createView` (`v_monthly_revenue`) | re-runs the pipeline on every read |
| Query plan | `EXPLAIN ANALYZE` | `explain("executionStats")` | aggregate explain reports no planning time on this version |
| Transactions | full ACID | multi-document transactions only on replica sets | the standalone server used here has none |
