# EV Charging Network Analytics: ADBMS Data Warehouse (MongoDB)

A data warehouse for EV charging in India, built on **MongoDB + PyMongo + Streamlit + Plotly**. It models
charging sessions as a star/galaxy schema and covers OLAP (roll-up, drill-down, slice, dice, pivot, cube),
time-series analysis, triggers, temporal (SCD Type 2) and spatial data, materialized views and measured
query optimisation, with an interactive dashboard on top.

**Live demo:** https://ev-charging-dataware-1.streamlit.app/ (read-only; it can take 10-20 s to wake up on
the first visit)

**What is real and what is simulated**
- Real: the charging station list (BEE India, 29,000+ stations in 29 states and union territories), Hyderabad
  monthly EV-charging consumption (TSSPDCL, via OpenCity) and Bengaluru annual EV-charging figures (BESCOM;
  the 3 published annual values are copied by hand from the OpenCity table into `ingestion/ingest_real.py`).
- Simulated: the 75,000 charging sessions (2022-2024) and the 200 stations they use, because no public
  session-level data exists. Every chart built from sessions (usage, peak load, utilization, faults, forecast)
  shows simulated data.

## Screenshots

**Overview**: network totals and the imported real-data counts.
![Overview](ADBMS%20MINI%20PROJECT/ev-charging-dwh/docs/img/overview.png?v=2)

**Geospatial map**: real BEE station locations (default view: Karnataka).
![Geospatial map](ADBMS%20MINI%20PROJECT/ev-charging-dwh/docs/img/map.png?v=2)

## Documentation

Full documentation: [ADBMS%20MINI%20PROJECT/ev-charging-dwh/README.md](ADBMS%20MINI%20PROJECT/ev-charging-dwh/README.md)
(architecture, setup, how to run, results, deployment).
