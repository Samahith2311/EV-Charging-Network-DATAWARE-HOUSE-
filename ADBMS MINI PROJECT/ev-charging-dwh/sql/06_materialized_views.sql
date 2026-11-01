-- ============================================================
-- EV Charging Network Analytics — Materialized Views
-- File 06: Daily utilization, monthly revenue, hourly load
-- Run AFTER indexes (05) so CONCURRENTLY refresh works.
-- ============================================================

-- ── 1. Daily station utilization ─────────────────────────
CREATE MATERIALIZED VIEW mv_daily_station_utilization AS
SELECT
    t.full_date,
    s.station_key,
    s.station_name,
    s.city,
    s.operator,
    COUNT(*)               AS sessions,
    SUM(f.energy_kwh)      AS total_kwh,
    SUM(f.duration_min)    AS busy_minutes,
    SUM(f.cost_inr)        AS revenue_inr,
    COUNT(*) FILTER (WHERE f.status <> 'COMPLETED') AS failed_sessions
FROM   fact_charging_session f
JOIN   dim_time    t USING (time_key)
JOIN   dim_station s USING (station_key)
GROUP  BY t.full_date, s.station_key, s.station_name, s.city, s.operator;

-- Unique index required for CONCURRENTLY refresh
CREATE UNIQUE INDEX ON mv_daily_station_utilization (full_date, station_key);


-- ── 2. Monthly revenue by city and connector type ────────
CREATE MATERIALIZED VIEW mv_monthly_revenue AS
SELECT
    t.year,
    t.month,
    s.city,
    c.connector_type,
    c.speed_category,
    COUNT(*)            AS sessions,
    SUM(f.energy_kwh)   AS total_kwh,
    SUM(f.cost_inr)     AS revenue_inr,
    ROUND(AVG(f.energy_kwh), 2) AS avg_kwh_per_session
FROM   fact_charging_session f
JOIN   dim_time      t USING (time_key)
JOIN   dim_station   s USING (station_key)
JOIN   dim_connector c USING (connector_key)
GROUP  BY t.year, t.month, s.city, c.connector_type, c.speed_category;

CREATE UNIQUE INDEX ON mv_monthly_revenue (year, month, city, connector_type);


-- ── 3. Hourly load profile (avg kWh per city per hour) ───
CREATE MATERIALIZED VIEW mv_hourly_load_profile AS
SELECT
    s.city,
    t.hour,
    t.is_weekend,
    COUNT(*)                     AS sessions,
    ROUND(AVG(f.energy_kwh), 3)  AS avg_kwh,
    ROUND(SUM(f.energy_kwh), 2)  AS total_kwh,
    COUNT(*) FILTER (WHERE t.is_peak_hour) AS peak_sessions
FROM   fact_charging_session f
JOIN   dim_time    t USING (time_key)
JOIN   dim_station s USING (station_key)
GROUP  BY s.city, t.hour, t.is_weekend;

CREATE UNIQUE INDEX ON mv_hourly_load_profile (city, hour, is_weekend);
