# Schema and data dictionary

Database `ev_charging_dw` on MongoDB 8.x. Relational warehouse terms are mapped to MongoDB below.

## Grain and star/galaxy mapping

**Grain of the main fact:** one document in `charging_sessions` = one charging session
(one vehicle, on one connector, at one station, starting at one time).

| Warehouse concept | MongoDB collection | Notes |
|---|---|---|
| Fact 1 (star centre) | `charging_sessions` | measures: `energy_kwh`, `cost_inr`, `duration_min`; degenerate: `status` |
| Fact 2 (galaxy extension) | `fact_station_downtime` | grain: one downtime period of a station/connector |
| Dimension | `stations` | location (GeoJSON), city, operator, `station_type` |
| Dimension | `connectors` | type, `power_kw` |
| Dimension | `vehicles` | make, model, `battery_kwh` |
| Dimension | `users` | `user_type`, city |
| Dimension | `dim_time` | hourly; `_id = time_key` (YYYYMMDDHH) |
| Dimension | `tariffs` | base / peak / off-peak rate per kWh |
| Aggregates | `analytics_summary`, `mv_*` | pre-aggregated via `$merge` |

`charging_sessions` and `fact_station_downtime` share the dimensions `stations`, `connectors`
and `dim_time`, which makes this a galaxy (fact constellation) schema.
Joins are by ObjectId (`station_id`, ...) or by `time_key`. `station_city` and `connector_type`
are denormalised into the fact on purpose, so common OLAP queries need no `$lookup`.

## Star / galaxy diagram

```mermaid
flowchart LR
    dim_time[(dim_time)]
    stations[(stations)]
    connectors[(connectors)]
    vehicles[(vehicles)]
    users[(users)]
    tariffs[(tariffs)]
    F1{{charging_sessions<br/>FACT 1}}
    F2{{fact_station_downtime<br/>FACT 2}}
    F1 --- dim_time
    F1 --- stations
    F1 --- connectors
    F1 --- vehicles
    F1 --- users
    F1 --- tariffs
    F2 --- dim_time
    F2 --- stations
    F2 --- connectors
```

## ER diagram

```mermaid
erDiagram
    stations ||--o{ connectors : has
    stations ||--o{ charging_sessions : hosts
    connectors ||--o{ charging_sessions : used_in
    vehicles ||--o{ charging_sessions : charges
    users ||--o{ charging_sessions : starts
    tariffs ||--o{ charging_sessions : prices
    dim_time ||--o{ charging_sessions : time_key
    connectors ||--o{ charger_faults : triggers
    stations ||--o{ station_status_history : versions
    stations ||--o{ fact_station_downtime : suffers
    dim_time ||--o{ fact_station_downtime : time_key
    charging_sessions ||--o| sessions_archive : archived_to
```

## Data dictionary

Types are BSON types. "FK" marks a reference to another collection.

### stations (dimension)
| Field | Type | Meaning |
|---|---|---|
| `_id` | ObjectId | station key |
| `name`, `city`, `state` | string | descriptive attributes |
| `location` | GeoJSON Point | `[lon, lat]`, 2dsphere indexed |
| `status` | enum | `active`, `inactive`, `maintenance` (current state) |
| `valid_from`, `valid_to` | date | validity of the row |
| `source` | string | `synthetic` or `BEE_2024` (real, imported) |
| `station_type` | string | synthetic only: `mall`, `highway`, `office`, `residential` |
| `bee_id`, `operator`, `ownership`, `total_connectors`, ... | mixed | extra fields on real BEE stations |

### connectors (dimension)
| Field | Type | Meaning |
|---|---|---|
| `_id` | ObjectId | connector key |
| `station_id` | ObjectId, FK stations | owning station |
| `type` | enum | `AC_Type2`, `DC_CCS2`, `DC_CHAdeMO`, `Bharat_AC001`, `Bharat_DC001` |
| `power_kw` | number >= 1 | rated power |
| `status` | enum | `available`, `occupied`, `faulted`, `offline` |

### vehicles (dimension)
`_id`; `make`, `model` (string); `battery_kwh` (number >= 1); `connector_type` (string); `reg_number` (string).

### users (dimension)
`_id`; `name`, `city` (string); `user_type` (`individual`, `fleet`, `commercial`); `email` (string).

### tariffs (dimension)
`_id`; `name`; `rate_per_kwh` (base, INR); `peak_rate`, `offpeak_rate` (INR/kWh, nullable);
`valid_from`, `valid_to` (date). Peak hours are 07-10h and 18-22h (see `calc_cost`).

### dim_time (dimension, hourly)
| Field | Type | Meaning |
|---|---|---|
| `_id` = `time_key` | int | `YYYYMMDDHH`, e.g. `2023070918` |
| `ts` | date | start of the hour (UTC) |
| `hour`, `day`, `week`, `month`, `quarter`, `year` | int | calendar levels (hierarchy for roll-up/drill-down) |
| `day_name` | string | `Monday` ... |
| `is_weekend`, `is_peak_hour` | bool | peak = 8-10h and 18-22h |
| `season` | string | `winter`, `summer`, `monsoon`, `post_monsoon` |

### charging_sessions (FACT 1)
| Field | Type | Meaning |
|---|---|---|
| `_id` | ObjectId | session key |
| `station_id`, `connector_id`, `vehicle_id`, `user_id`, `tariff_id` | ObjectId, FKs | dimension keys |
| `time_key` | int, FK dim_time | hour in which the session started |
| `start_time`, `end_time` | date | `end_time` null while `in_progress` |
| `energy_kwh`, `cost_inr`, `duration_min` | number | measures (null while in progress) |
| `status` | enum | `completed`, `failed`, `interrupted`, `in_progress` |
| `location` | GeoJSON Point | copied from the station |
| `station_city`, `connector_type`, `tariff_rate` | string / number | denormalised for OLAP |

### fact_station_downtime (FACT 2)
| Field | Type | Meaning |
|---|---|---|
| `station_id`, `connector_id` | ObjectId, FKs | `connector_id` null for station-wide planned maintenance |
| `start_time`, `end_time` | date | `end_time` null while the downtime is open |
| `cause` | string | `repeated_failure`, `planned_maintenance`, ... |
| `city` | string | denormalised |
| `is_open` | bool | no `end_time` yet |
| `duration_hours` | number | null while open |
| `time_key` | int, FK dim_time | hour in which downtime began |

Built by `pipelines.warehouse.build_fact_station_downtime` from `charger_faults` plus planned
maintenance rows of `station_status_history`.

### charger_faults (active-database log)
`connector_id`, `station_id` (ObjectId); `detected_at` (date); `fault_type` (`repeated_failure`,
`interrupted`, `offline`); `resolved` (bool); `resolved_at` (date, nullable).
Written by the fault trigger (3+ FAILED/INTERRUPTED sessions on one connector within 24 h).

### station_status_history (temporal, SCD Type 2)
`station_id`; `status` (`active`, `inactive`, `maintenance`); `valid_from`; `valid_to`
(null = current row); `reason` (string, `fault:<id>` when opened by the fault trigger).
Exactly one row per station has `valid_to = null`.

### sessions_archive
Same shape as `charging_sessions`, plus `archived_at`. Filled by `archive_old_sessions`.

### analytics_summary (aggregate store)
Mixed grains discriminated by `data_grain` and `source`:
`monthly_city`, `monthly_station`, `connector_type_rollup` (source `synthetic_sessions`);
`monthly_location` (source `TSSPDCL_OpenCity`, real Hyderabad data);
`annual_utility` (source `BESCOM_OpenCity`, real Bengaluru data).

### Materialized views (`$merge` targets)
`mv_daily_station_utilization` (station x day), `mv_station_utilization` (station, all time),
`mv_monthly_revenue` (year, month, city, connector_type), `mv_hourly_load_profile`
(year, month, city, hour). Refresh with `pipelines.views.refresh_all_views`.
`mv_station_utilization` exists because the daily view is nearly as large as the raw data (51,685
vs 73,064 rows), so all-time rankings need a smaller roll-up.

### charging_sessions_ts (partitioning equivalent)
A MongoDB time-series collection (`timeField: start_time`, `metaField: meta`
= `{station_id, city, connector_type}`, granularity hours). Chosen over monthly collections
because the server already stores it as time-bucketed, compressed blocks and prunes buckets by
time, so queries need no routing across monthly collections and there is one name to query.
Measured effect: good for time-range queries, no help for full-history scans
(`report/results/perf_results.csv`, config C).

## Why dimensions are partly denormalized into sessions
`charging_sessions` carries copies of `station_city`, `connector_type`, `tariff_rate`, `location` and `time_key`
although they also live in the dimensions. Reasons: (1) almost every OLAP query groups by city or connector
type, and copying them avoids a `$lookup` per session (75,000 lookups per query); (2) it lets compound
indexes cover the filter and the group key (see the covering indexes in `scripts/run_experiment.py`);
(3) MongoDB documents are read whole, so extra short fields are cheap. Costs: the copies can go stale if a
dimension changes (stations rarely move; a city or connector-type change would need a backfill), more
storage, and no foreign-key enforcement. Attributes that change and need history (station status) are kept
in a separate SCD2 collection and joined only when needed. Fully denormalized would be a "one big
collection"; fully normalized would need `$lookup` everywhere; this is the middle path.

## Querying across both facts (galaxy)
`olap.downtime_vs_sessions(db)` stacks both facts at the shared grain (city x year x month) with
`$unionWith` and merges them with one `$group`, returning sessions, failures, faults and downtime hours per
city-month (288 rows: 8 cities x 36 months).

## On-demand view
`v_monthly_revenue` (`db.createView`) holds the same pipeline as `mv_monthly_revenue` but no data; see
`scripts/run_experiment.py` config V for the measured difference.
