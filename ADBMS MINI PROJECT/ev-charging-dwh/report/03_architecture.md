# 3. Architecture

## 3.1 Overview
```mermaid
flowchart LR
    BEE[BEE API] --> DIM
    OC[OpenCity CSVs] --> AS
    GEN[Generator] --> DIM
    GEN --> F1
    subgraph MongoDB
        DIM[(dimensions)]
        F1[(charging_sessions)]
        F2[(fact_station_downtime)]
        ACT[(charger_faults / station_status_history)]
        MV[(mv_* / charging_sessions_ts)]
        AS[(analytics_summary)]
    end
    F1 -- "fault rule" --> ACT --> F2
    F1 -- "$merge" --> MV
    MV --> UI[Streamlit + Plotly]
    F1 --> UI
    ACT --> UI
    AS --> UI
```

## 3.2 Layers
| Layer | Technology | Code |
|---|---|---|
| Ingestion | Python, requests, pandas | `ingestion/ingest_real.py`, `data_generator/` |
| Storage | MongoDB 8.x (standalone; replica set optional) | `db/schema.py` |
| Warehouse build | PyMongo aggregation | `pipelines/warehouse.py`, `views.py`, `materialize.py` |
| Active layer | Change Streams, app-level fallback | `pipelines/active.py`, `fault_detection.py` |
| Analytics | Aggregation framework (`$facet`, `$setWindowFields`, `$geoNear`) | `pipelines/olap.py`, `spatial.py` |
| Presentation | Streamlit, Plotly | `app/dashboard.py` |

## 3.3 Why MongoDB
See README, section "Why MongoDB instead of the original PostgreSQL spec", and `docs/viva_qa.md` question 1.

## 3.4 Deployment
Single machine: MongoDB on `localhost:27017`, Streamlit on port 8501. Connection settings come from `.env`
(`MONGO_URI`, `DB_NAME`); no credentials are stored in the code.
