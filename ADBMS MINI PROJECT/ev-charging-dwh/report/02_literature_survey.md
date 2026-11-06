# 2. Literature Survey

> Placeholders only. Replace each `[CITATION NEEDED]` with a real source you have read. No citations have
> been invented here.

Suggested structure: for each source give authors, title, venue/year, what it contributes, and how this
project relates to it.

| # | Topic to cover | Source (fill in) | Relevance to this project |
|---|---|---|---|
| 1 | Data warehousing and dimensional modelling (star / snowflake / galaxy schemas) | [CITATION NEEDED] | Basis of the fact/dimension design |
| 2 | OLAP operations (roll-up, drill-down, slice, dice, pivot, cube) | [CITATION NEEDED] | `pipelines/olap.py` |
| 3 | Slowly changing dimensions (Type 1/2/3) and temporal databases | [CITATION NEEDED] | `station_status_history` (SCD2) |
| 4 | Active databases: triggers and event-condition-action rules | [CITATION NEEDED] | Fault trigger, Change Streams |
| 5 | Spatial databases and geospatial indexing | [CITATION NEEDED] | `2dsphere`, `$geoNear` |
| 6 | NoSQL / document databases for analytics, MongoDB aggregation | [CITATION NEEDED] | Choice of MongoDB |
| 7 | Materialized views and query optimisation | [CITATION NEEDED] | `$merge` views, experiment |
| 8 | EV charging demand analysis and infrastructure in India (BEE, utilities) | [CITATION NEEDED] | Problem domain and data sources |

## 2.1 Gap addressed
Fill in after reading the sources: what existing work does not cover that this project does (for example a
single MongoDB warehouse combining OLAP, active, temporal and spatial features with measured optimisation).

## 2.2 Data source acknowledgements (factual, from the ingestion code)
- BEE India charging station registry (via ev-charging-stations-api).
- TSSPDCL (Hyderabad) EV-charging electricity category data, OpenCity.
- BESCOM (Bengaluru) annual EV-charging consumption, OpenCity.
