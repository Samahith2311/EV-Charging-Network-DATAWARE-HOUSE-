-- ============================================================
-- EV Charging Network Analytics — Performance Experiments
-- File 08: EXPLAIN ANALYZE before/after index + MV
-- Copy output into report Table 11.4 (planning/exec time,
-- scan type, rows scanned).
-- ============================================================

-- ══════════════════════════════════════════════════════════
-- CONFIG A — Baseline (no custom indexes, no MV)
-- Run BEFORE 05_indexes.sql and 06_materialized_views.sql
-- ══════════════════════════════════════════════════════════

-- Q1: Monthly revenue per city
EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
SELECT t.year, t.month, s.city, SUM(f.cost_inr) AS revenue
FROM   fact_charging_session f
JOIN   dim_time    t USING (time_key)
JOIN   dim_station s USING (station_key)
GROUP  BY t.year, t.month, s.city
ORDER  BY t.year, t.month, s.city;

-- Q2: Hourly load for one month
EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
SELECT t.hour, COUNT(*) AS sessions, SUM(f.energy_kwh) AS kwh
FROM   fact_charging_session f
JOIN   dim_time t USING (time_key)
WHERE  t.year = 2025 AND t.month = 6
GROUP  BY t.hour
ORDER  BY t.hour;

-- Q3: Top 10 stations by utilisation
EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
SELECT s.station_name, s.city,
       COUNT(*)          AS sessions,
       SUM(f.energy_kwh) AS kwh
FROM   fact_charging_session f
JOIN   dim_station s USING (station_key)
GROUP  BY s.station_name, s.city
ORDER  BY sessions DESC
LIMIT  10;


-- ══════════════════════════════════════════════════════════
-- CONFIG B — After 05_indexes.sql (indexes only, no MV)
-- ══════════════════════════════════════════════════════════
-- Re-run the same three queries above; compare scan types.
-- Expect: Seq Scan → Index Scan / Bitmap Heap Scan on fact.


-- ══════════════════════════════════════════════════════════
-- CONFIG C — Partition pruning demonstration
-- Verify planner skips irrelevant month partitions.
-- ══════════════════════════════════════════════════════════
EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
SELECT COUNT(*), SUM(energy_kwh)
FROM   fact_charging_session
WHERE  start_ts BETWEEN '2025-06-01' AND '2025-06-30 23:59:59';
-- Expected output: only fact_session_2025_06 is scanned.


-- ══════════════════════════════════════════════════════════
-- CONFIG D — After 06_materialized_views.sql (use MV)
-- ══════════════════════════════════════════════════════════

-- Q1 via MV (should be a fast index scan on mv_monthly_revenue)
EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
SELECT year, month, city, SUM(revenue_inr) AS revenue
FROM   mv_monthly_revenue
GROUP  BY year, month, city
ORDER  BY year, month, city;

-- Q2 via MV
EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
SELECT hour, SUM(sessions) AS sessions, SUM(total_kwh) AS kwh
FROM   mv_hourly_load_profile
WHERE  is_weekend = FALSE
GROUP  BY hour
ORDER  BY hour;

-- Q3 via MV
EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
SELECT station_name, city,
       SUM(sessions)  AS sessions,
       SUM(total_kwh) AS kwh
FROM   mv_daily_station_utilization
GROUP  BY station_name, city
ORDER  BY sessions DESC
LIMIT  10;


-- ══════════════════════════════════════════════════════════
-- Bitmap index scan demonstration (two indexed predicates)
-- Look for "Bitmap Heap Scan" + "BitmapAnd" in output.
-- ══════════════════════════════════════════════════════════
EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
SELECT COUNT(*), SUM(energy_kwh)
FROM   fact_charging_session
WHERE  connector_key IN (1, 2)
  AND  status = 'COMPLETED';


-- ══════════════════════════════════════════════════════════
-- Spatial query plan (GiST index on dim_station.geom)
-- ══════════════════════════════════════════════════════════
EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
SELECT *
FROM   sp_nearest_charger(18.5204, 73.8567, 'CCS2');


-- ══════════════════════════════════════════════════════════
-- Result collection template (paste into report)
-- ══════════════════════════════════════════════════════════
/*
| Query | Config | Planning (ms) | Execution (ms) | Scan type         | Rows |
|-------|--------|---------------|----------------|-------------------|------|
| Q1    | A      |               |                | Seq Scan          |      |
| Q1    | B      |               |                | Bitmap Heap Scan  |      |
| Q1    | C      |               |                | Bitmap Heap Scan  |      |
| Q1    | D      |               |                | Index Scan on MV  |      |
| Q2    | A      |               |                | Seq Scan          |      |
| Q2    | D      |               |                | Index Scan on MV  |      |
| Q3    | A      |               |                | Seq Scan          |      |
| Q3    | D      |               |                | Seq Scan on MV    |      |
*/
