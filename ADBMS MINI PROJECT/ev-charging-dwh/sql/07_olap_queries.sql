-- ============================================================
-- EV Charging Network Analytics — OLAP Queries
-- File 07: ROLLUP, DRILL-DOWN, SLICE, DICE, CUBE, PIVOT,
--          WINDOW functions, business-question answers
-- ============================================================

-- ── 1. ROLL-UP: hour → day → month → year ────────────────
SELECT
    t.year,
    t.month,
    t.full_date,
    SUM(f.energy_kwh) AS total_kwh,
    SUM(f.cost_inr)   AS revenue_inr
FROM   fact_charging_session f
JOIN   dim_time t ON f.time_key = t.time_key
GROUP  BY ROLLUP (t.year, t.month, t.full_date)
ORDER  BY t.year, t.month, t.full_date;


-- ── 2. DRILL-DOWN: year → month → day → hour (March 2025) ─
SELECT
    t.full_date,
    t.hour,
    COUNT(*)          AS sessions,
    SUM(f.energy_kwh) AS kwh
FROM   fact_charging_session f
JOIN   dim_time t USING (time_key)
WHERE  t.year = 2025 AND t.month = 3
GROUP  BY t.full_date, t.hour
ORDER  BY t.full_date, t.hour;


-- ── 3. SLICE: one dimension fixed (city = 'Pune') ─────────
SELECT
    t.year,
    t.month,
    SUM(f.energy_kwh) AS kwh,
    SUM(f.cost_inr)   AS revenue_inr
FROM   fact_charging_session f
JOIN   dim_time    t USING (time_key)
JOIN   dim_station s USING (station_key)
WHERE  s.city = 'Pune'
GROUP  BY t.year, t.month
ORDER  BY t.year, t.month;


-- ── 4. DICE: multiple dimensions restricted ───────────────
SELECT
    s.city,
    c.connector_type,
    COUNT(*)        AS sessions,
    SUM(f.cost_inr) AS revenue_inr
FROM   fact_charging_session f
JOIN   dim_time      t USING (time_key)
JOIN   dim_station   s USING (station_key)
JOIN   dim_connector c USING (connector_key)
WHERE  s.city          IN ('Pune', 'Mumbai')
  AND  c.connector_type IN ('CCS2', 'Type 2')
  AND  t.is_weekend    = TRUE
GROUP  BY s.city, c.connector_type
ORDER  BY s.city, c.connector_type;


-- ── 5. CUBE: all combinations of city/connector/vehicle ───
SELECT
    s.city,
    c.connector_type,
    v.vehicle_type,
    COUNT(*)          AS sessions,
    SUM(f.energy_kwh) AS kwh
FROM   fact_charging_session f
JOIN   dim_station   s USING (station_key)
JOIN   dim_connector c USING (connector_key)
JOIN   dim_vehicle   v USING (vehicle_key)
GROUP  BY CUBE (s.city, c.connector_type, v.vehicle_type)
ORDER  BY s.city, c.connector_type, v.vehicle_type;


-- ── 6. PIVOT: sessions by hour per city (FILTER style) ────
SELECT
    t.hour,
    COUNT(*) FILTER (WHERE s.city = 'Pune')      AS pune,
    COUNT(*) FILTER (WHERE s.city = 'Mumbai')    AS mumbai,
    COUNT(*) FILTER (WHERE s.city = 'Delhi')     AS delhi,
    COUNT(*) FILTER (WHERE s.city = 'Bengaluru') AS bengaluru,
    COUNT(*) FILTER (WHERE s.city = 'Hyderabad') AS hyderabad,
    COUNT(*) FILTER (WHERE s.city = 'Chennai')   AS chennai
FROM   fact_charging_session f
JOIN   dim_time    t USING (time_key)
JOIN   dim_station s USING (station_key)
GROUP  BY t.hour
ORDER  BY t.hour;


-- ── 7. WINDOW: month-over-month revenue growth ────────────
SELECT
    year,
    month,
    city,
    revenue_inr,
    LAG(revenue_inr) OVER (PARTITION BY city ORDER BY year, month) AS prev_month,
    ROUND(
        100.0 * (revenue_inr - LAG(revenue_inr) OVER (PARTITION BY city ORDER BY year, month))
        / NULLIF(LAG(revenue_inr) OVER (PARTITION BY city ORDER BY year, month), 0),
        2
    ) AS growth_pct
FROM   mv_monthly_revenue
ORDER  BY city, year, month;


-- ── 8. WINDOW: running total energy sold ─────────────────
SELECT
    year,
    month,
    SUM(total_kwh) OVER (ORDER BY year, month) AS running_kwh
FROM  (
    SELECT year, month, SUM(total_kwh) AS total_kwh
    FROM   mv_monthly_revenue
    GROUP  BY year, month
) sub
ORDER  BY year, month;


-- ── Business Q1: peak grid load by hour and city ─────────
SELECT city, hour, total_kwh
FROM   mv_hourly_load_profile
ORDER  BY total_kwh DESC
LIMIT  20;


-- ── Business Q2: under/over-utilised stations ─────────────
SELECT
    station_key,
    station_name,
    city,
    ROUND(SUM(busy_minutes) / NULLIF(SUM(sessions), 0), 1) AS avg_session_min,
    SUM(sessions) AS total_sessions,
    CASE WHEN SUM(sessions) < 300  THEN 'Under-used'
         WHEN SUM(sessions) > 2000 THEN 'Over-used'
         ELSE 'Normal' END AS utilisation_band
FROM   mv_daily_station_utilization
GROUP  BY station_key, station_name, city
ORDER  BY total_sessions DESC;


-- ── Business Q3: revenue per kWh by connector type ────────
SELECT
    connector_type,
    speed_category,
    SUM(revenue_inr)                          AS total_revenue,
    SUM(total_kwh)                            AS total_kwh,
    ROUND(SUM(revenue_inr)/NULLIF(SUM(total_kwh),0), 2) AS inr_per_kwh
FROM   mv_monthly_revenue
GROUP  BY connector_type, speed_category
ORDER  BY inr_per_kwh DESC;


-- ── Business Q4: weekend vs weekday usage ─────────────────
SELECT
    is_weekend,
    SUM(sessions)  AS total_sessions,
    SUM(total_kwh) AS total_kwh,
    ROUND(AVG(avg_kwh), 3) AS avg_kwh_per_session
FROM   mv_hourly_load_profile
GROUP  BY is_weekend;


-- ── Business Q5: chargers with highest failure rate ────────
SELECT
    fl.station_key,
    s.station_name,
    s.city,
    fl.connector_key,
    c.connector_type,
    COUNT(*) AS fault_count
FROM   charger_fault_log fl
JOIN   dim_station   s ON s.station_key   = fl.station_key
JOIN   dim_connector c ON c.connector_key = fl.connector_key
GROUP  BY fl.station_key, s.station_name, s.city,
          fl.connector_key, c.connector_type
ORDER  BY fault_count DESC;


-- ── Business Q6: month-over-month energy growth (all cities)
SELECT
    year, month,
    SUM(total_kwh) AS kwh,
    ROUND(
        100.0 * (SUM(total_kwh) - LAG(SUM(total_kwh)) OVER (ORDER BY year, month))
        / NULLIF(LAG(SUM(total_kwh)) OVER (ORDER BY year, month), 0),
        2
    ) AS growth_pct
FROM   mv_monthly_revenue
GROUP  BY year, month
ORDER  BY year, month;
