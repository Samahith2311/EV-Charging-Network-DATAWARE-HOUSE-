# EV Charging Network Analytics: ADBMS Data Warehouse (MongoDB)

A data warehouse for EV charging sessions in India, built on **MongoDB 8 + PyMongo + Streamlit + Plotly**.
It covers star/galaxy modelling, OLAP (roll-up, drill-down, slice, dice, pivot, cube), time-series
analysis, an active database layer (triggers, functions, procedures), temporal (SCD Type 2) and spatial
data, indexing, materialized views, partitioning and measured query optimisation.

Real data: 25,000+ charging stations (BEE India), Hyderabad EV-charging consumption (TSSPDCL) and
Bengaluru annual consumption (BESCOM). Charging sessions are synthetic (75,000 over 2022-2024) because
no public session-level data exists.

## Architecture

```mermaid
flowchart LR
    subgraph Sources
        BEE[BEE India API<br/>real stations]
        OC[OpenCity CSVs<br/>TSSPDCL, BESCOM]
        GEN[data_generator<br/>synthetic sessions]
    end
    subgraph MongoDB["MongoDB ev_charging_dw"]
        DIM[(dimensions<br/>stations connectors vehicles<br/>users tariffs dim_time)]
        F1[(charging_sessions<br/>FACT 1)]
        F2[(fact_station_downtime<br/>FACT 2)]
        ACT[(charger_faults<br/>station_status_history)]
        MV[(mv_* views<br/>charging_sessions_ts)]
    end
    BEE --> DIM
    OC --> MV
    GEN --> DIM
    GEN --> F1
    F1 -- "trigger: 3 fails / 24h" --> ACT
    ACT --> F2
    F1 -- "$merge" --> MV
    F1 --> OLAP[pipelines/olap.py]
    MV --> UI[Streamlit dashboard]
    OLAP --> UI
    ACT --> UI
```

Schema, grain and data dictionary: [docs/schema.md](docs/schema.md).

## Why MongoDB instead of the original PostgreSQL spec
The project started as PostgreSQL + PostGIS. It runs on MongoDB because:
- sessions are naturally one document per event, with the descriptive attributes needed for OLAP
  denormalised into it (`station_city`, `connector_type`), so common queries need no join;
- the real BEE station data is semi-structured (different fields per operator);
- geospatial (`2dsphere`, `$geoNear`), time-series collections, `$merge` materialized views,
  `$setWindowFields` and Change Streams cover the required special-database features natively.

Every PostgreSQL requirement has a MongoDB equivalent:

| Requirement | MongoDB implementation |
|---|---|
| Star / galaxy schema | `charging_sessions` + `fact_station_downtime` + dimensions |
| Slice, dice, roll-up, drill-down, pivot, cube | `pipelines/olap.py` |
| Time-series | `$setWindowFields` (MoM growth, rolling average), time-series collection |
| Triggers | Change Stream monitor (+ app-level fallback) |
| Functions / procedures | `calc_cost`, `nearest_charger`, `archive_old_sessions`, `resolve_fault` in `pipelines/` |
| Temporal (SCD2) | `station_status_history` with `valid_from` / `valid_to` |
| Spatial | GeoJSON + `2dsphere` + `$geoNear` |
| Materialized views | aggregation ending in `$merge` (`pipelines/views.py`) |
| Partitioning | time-series collection `charging_sessions_ts` |
| Bitmap indexes | compound and partial indexes: [docs/bitmap_note.md](docs/bitmap_note.md) |
| EXPLAIN before/after | `pipelines/experiment.py` |

Answers to likely viva questions: [docs/viva_qa.md](docs/viva_qa.md).

## Setup (Windows)

Requirements: Python 3.11+, MongoDB 8.x running on `localhost:27017`.

```powershell
cd ev-charging-dwh
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env        # edit MONGO_URI / DB_NAME if needed; never commit .env
```

## Run (in this order)

```powershell
python -m db.schema                                       # collections, validators, indexes
python -m ingestion.ingest_real --bee-only                # real stations (needs internet)
python -m data_generator.generate_sessions                # 200 synthetic stations + 75,000 sessions
python -m pipelines.warehouse                             # dim_time, time_key, fact_station_downtime
python -m ingestion.ingest_real --consumption-only        # Hyderabad TSSPDCL + BESCOM (needs internet)
python -m pipelines.materialize                           # analytics_summary
python -m pipelines.views                                 # mv_* views + charging_sessions_ts
python -m pipelines.experiment                            # reports/perf_results.csv + .png
python scripts/business_answers.py                        # reports/business_answers.md + CSVs
streamlit run app/dashboard.py                            # dashboard
```

Rebuild only the sessions (keeps the real stations): `python -m data_generator.generate_sessions --regen-sessions`.
Rejected rows are logged to `reports/load_rejects.log`.

Viva demo of the trigger: `python scripts/demo_triggers.py` (then `--cleanup`).
For the real Change Stream, convert MongoDB to a single-node replica set:
[docs/replica_set.md](docs/replica_set.md). Without it the same rule runs as an app-level fallback.

Tests (use a throwaway database, safe to run anytime): `python -m pytest tests -q`

## Folder structure

```
app/dashboard.py        Streamlit dashboard (8 pages)
data_generator/         synthetic dimensions + sessions (realism rules, reject logging)
db/schema.py            validators and indexes
ingestion/              BEE stations, TSSPDCL and BESCOM consumption
pipelines/
  olap.py               roll_up, drill_down, slice_, dice, pivot, cube, mom_growth, business helpers
  active.py             calc_cost, insert_session, fault trigger (SCD2), resolve_fault, archive
  fault_detection.py    Change Stream monitor + scan fallback
  spatial.py            nearest_charger ($geoNear, ACTIVE stations only)
  warehouse.py          dim_time, time_key, fact_station_downtime
  views.py              materialized views, time-series collection
  materialize.py        analytics_summary ($merge)
  experiment.py         3 queries x 4 configurations, explain + timings
scripts/                demo_triggers.py, business_answers.py
tests/                  pytest suite
docs/                   schema, replica set, bitmap note, viva Q&A
report/                 report chapters
reports/                generated outputs (CSV, PNG, markdown)
```

## Screenshots
Add screenshots here after running the dashboard:
- `docs/img/overview.png`: Overview page
- `docs/img/drilldown.png`: Time Analytics drill-down
- `docs/img/map.png`: map coloured by utilization
- `docs/img/performance.png`: Performance page
- `docs/img/demo_triggers.png`: terminal output of `scripts/demo_triggers.py`
