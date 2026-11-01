# EV Charging Network Analytics — ADBMS Data Warehouse

PostgreSQL 15 + PostGIS star-schema data warehouse for EV charging sessions.

## Quick start

```bash
# 1. Install Python deps
pip install -r requirements.txt

# 2. Create database
createdb ev_charging

# 3. DDL — extensions, dimensions, fact (partitioned), supporting tables
psql -U postgres -d ev_charging -f sql/01_extensions_and_schema.sql

# 4. Load 55 000+ synthetic rows
python data_generator/generate_data.py --password your_pg_password

# 5. Active database layer (functions, triggers, stored procedures)
psql -U postgres -d ev_charging -f sql/04_functions_triggers_procs.sql

# 6. Indexes (run AFTER data load for efficiency)
psql -U postgres -d ev_charging -f sql/05_indexes.sql

# 7. Materialized views
psql -U postgres -d ev_charging -f sql/06_materialized_views.sql

# 8. Validate everything
python data_generator/validate.py --password your_pg_password

# 9. Dashboard
streamlit run app/dashboard.py
```

## Folder layout

```
sql/                  SQL scripts (run in numeric order)
data_generator/       Python synthetic-data generator
app/                  Streamlit dashboard
report/               PDF report, diagrams, screenshots
```

## Schema

Star schema — one fact, five dimensions, galaxy extension.

| Table | Rows |
|---|---|
| dim_time | ~17,520 (hourly, 2 years) |
| dim_station | 80 |
| dim_vehicle | 30 |
| dim_connector | 7 |
| dim_user | 3,000 |
| fact_charging_session | 50,000+ |

Fact table is range-partitioned by month (Jan 2024 – Dec 2025, default partition for overflow).
