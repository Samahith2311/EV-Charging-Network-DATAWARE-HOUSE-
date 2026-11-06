# 7. Conclusion and Future Scope

## 7.1 Conclusion
The project delivers a MongoDB data warehouse with a galaxy schema (two facts, six dimensions), the full set
of OLAP operations, an active layer (fault rule with SCD Type 2 history, Change Stream with a fallback),
spatial search, materialized views, a time-series partitioning equivalent, and a measured optimisation
experiment in which materialized views were 11.7x to 66.5x faster than the unindexed baseline. A Streamlit
dashboard exposes the results, and automated tests cover the cost, fault, spatial and OLAP logic.

## 7.2 Future scope
- Replace synthetic sessions with real operator session data when available.
- Run the Change Stream monitor as a managed service (replica set or Atlas) and add alerting.
- Incremental refresh of materialized views driven by Change Streams instead of full `$merge` rebuilds.
- Demand forecasting on the time-series data, and station-placement analysis using the spatial data.
- Sharding by `time_key` and `station_id` for larger volumes.
- Model downtime inside the generator so sessions stop during a repair.
