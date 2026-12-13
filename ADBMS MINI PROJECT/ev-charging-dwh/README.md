# EV Charging Network Analytics: ADBMS Data Warehouse (MongoDB)

**Live demo:** https://ev-charging-dataware-1.streamlit.app/
Read-only dashboard of an EV charging data warehouse for India: usage, peak load, station map, faults,
query performance and a demand forecast. It can take 10-20 s to wake up on the first visit.

A data warehouse for EV charging sessions in India, built on **MongoDB 8 + PyMongo + Streamlit + Plotly**.

It covers star/galaxy modelling, OLAP (roll-up, drill-down, slice, dice, pivot, cube), time-series
analysis, an active database layer (triggers, functions, procedures), temporal (SCD Type 2) and spatial
data, indexing, materialized views, partitioning and measured query optimisation.

**What is real and what is simulated**
- Real: the charging station list (BEE India, 29,000+ stations in 29 states and union territories), Hyderabad
  monthly EV-charging consumption (TSSPDCL, via OpenCity) and Bengaluru annual EV-charging figures (BESCOM;
  the 3 published annual values are copied by hand from the OpenCity table into `ingestion/ingest_real.py`).
- Simulated: the 75,000 charging sessions (2022-2024) and the 200 stations they use, because no public
  session-level data exists. Every chart built from sessions (usage, peak load, utilization, faults, forecast)
  shows simulated data.

## Screenshots
Taken from the live demo (1440 x 900).

**Overview**: network totals for a date range and the imported real-data counts.
![Overview](docs/img/overview.png?v=2)

**Time analytics, Hourly tab**: sessions by hour of day, peak hours in coral.
![Time analytics, hourly](docs/img/time-analytics.png?v=2)

**Time analytics, Drill-down tab**: OLAP drill-down from year to month to day to hour.
![Time analytics, drill-down](docs/img/drilldown.png?v=2)

**Peak load**: sessions and energy by weekday and hour.
![Peak load](docs/img/peak-load.png?v=2)

**Station utilization**: top stations by sessions and revenue, with city, connector and weekday filters.
![Station utilization](docs/img/station-utilization.png?v=2)

**Geospatial map**: real BEE station locations, default view Karnataka (all of India is one option away).
![Geospatial map](docs/img/map.png?v=2)

**Fault monitoring**: open faults and recorded faults by city; the scan button is disabled on the read-only deployment.
![Fault monitoring](docs/img/fault-monitoring.png?v=2)

**Query performance**: the optimisation experiment (A baseline, B indexes, D materialized views); config C is
not available on the Atlas free tier.
![Query performance](docs/img/performance.png?v=2)

**Forecast and pricing**: 30-day seasonal-naive forecast with a backtest against a flat baseline.
![Forecast and pricing](docs/img/forecast.png?v=2)

**Trigger demo (terminal)**
TODO: add `docs/img/demo_trigger.png`, a real screenshot of the terminal output of `python scripts/demo_trigger.py`.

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
| EXPLAIN before/after | `scripts/run_experiment.py` |

Honest MongoDB-vs-SQL differences: [docs/mongodb_vs_sql.md](docs/mongodb_vs_sql.md).
Answers to likely viva questions: [docs/viva_qa.md](docs/viva_qa.md). All documents: [docs/README.md](docs/README.md).

## Results summary
From the final run (`report/results/`; timings are noisy single-machine numbers):
- 75,000 sessions stored, 0 rejected; failed + interrupted = 2.3%; 206 faults detected by the 3-in-24h rule.
- Materialized views were 12x to 84x faster than the unindexed baseline in the last run (27x, 12.7x, 84.1x).
  Indexes helped the one-month range query most (11.7x); the time-series collection helped only time-range
  queries (a 1-day range examines 3.2% of buckets) and was slower on full-history scans.
- 76 automated tests pass (`python -m pytest tests -q`, last run 2026-12-13). The Change Stream trigger was
  run live on a local single-node replica set.
- Config C (the time-series collection) is measured locally only: it is not available on the Atlas free tier,
  so the live demo shows the A, B and D results.
- Extras: Live Monitor (simulator), Capacity Planning, Forecast + pricing suggestion, resumable BEE ingestion,
  Atlas export/import: see `docs/deploy.md`.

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
python scripts/run_experiment.py                            # report/results/perf_results.csv + .png
python scripts/business_questions.py                        # report/results/business_answers.md + CSVs
streamlit run app/dashboard.py                            # dashboard
```

Rebuild only the sessions (keeps the real stations): `python -m data_generator.generate_sessions --regen-sessions`.
Rejected rows are logged to `report/results/load_rejects.log`.

Live traffic for the Live Monitor page: `python scripts/simulate_live.py --rate 0.5 --duration 120` (then `--cleanup`).

## Deployment
The live demo runs on **Streamlit Community Cloud** with **MongoDB Atlas (free tier)**. The app connects with a
database user that has only the `read` role, and `DEMO_MODE` is on, so the public dashboard cannot write.
Full guide: [docs/deploy.md](docs/deploy.md). In short:
- **Main file path** on Streamlit Cloud: `ADBMS MINI PROJECT/ev-charging-dwh/app/dashboard.py`
  (dependencies: `requirements.txt` and theme: `.streamlit/config.toml`, both at the repository root, because
  Streamlit Cloud passes a requirements path with spaces to pip unquoted).
- **DEMO_MODE**: set `DEMO_MODE = true` in the Streamlit secrets (read from `st.secrets`, then the
  environment; off by default locally). The dashboard then never writes: "Run fault detection scan" and
  "Refresh analytics_summary" are disabled, each with a one-line caption (no "demo mode" label is shown).
- **Read-only database user**: the app's `MONGO_URI` uses an Atlas user with only the `read` role on
  `ev_charging_dw`; a separate `readWrite` user is used only from your machine for the import. With a read-only
  user and DEMO_MODE off, write buttons show a clear "read-only" message instead of an error.
- **Time-series fallback**: if the cluster refuses the time-series collection (Atlas free tier),
  `python -m pipelines.views` skips it with one log line, and the Performance page shows config C as
  "not available on this cluster". Nothing else depends on it.
- Startup needs no replica set, Change Streams or write access; a page whose collection is missing or empty
  shows a message instead of an error. Heavy queries are cached (1 hour with DEMO_MODE, 10 minutes otherwise) and read the materialized views when they are up to date.

Viva demo of the trigger: `python scripts/demo_trigger.py` (then `--cleanup`).
For the real Change Stream, convert MongoDB to a single-node replica set:
[docs/replica_set.md](docs/replica_set.md). Without it the same rule runs as an app-level fallback.

Tests (use a throwaway database, safe to run anytime): `python -m pytest tests -q`

## Folder structure

```
app/dashboard.py        Streamlit dashboard (11 pages)
data_generator/         synthetic dimensions + sessions (realism rules, reject logging)
db/schema.py            validators and indexes
ingestion/              BEE stations, TSSPDCL and BESCOM consumption
pipelines/
  olap.py               roll_up, drill_down, slice, dice, pivot, cube_like, month_over_month_growth, downtime_vs_sessions
  active.py             calc_cost, insert_session, fault rule (SCD2), resolve_fault, archive (used via services/)
  fault_detection.py    Change Stream monitor + scan fallback
  spatial.py            nearest_charger ($geoNear, ACTIVE stations only)
  warehouse.py          dim_time, time_key, fact_station_downtime
  views.py              materialized views, time-series collection
  forecast.py           seasonal-naive forecast, backtest, pricing suggestion
  materialize.py        analytics_summary ($merge)
services/session_service.py   insert_session, resolve_fault, update_station_status, archive, refresh views
services/live_sim.py          live simulation helpers and live statistics
scripts/                demo_trigger.py, business_questions.py, run_experiment.py, simulate_live.py, export_db.py
tests/                  pytest suite
docs/                   schema, MongoDB vs SQL, bitmap note, replica set, deployment, viva Q&A (index: docs/README.md)
report/                 report chapters
report/results/        generated outputs (CSV, PNG, markdown)
```
