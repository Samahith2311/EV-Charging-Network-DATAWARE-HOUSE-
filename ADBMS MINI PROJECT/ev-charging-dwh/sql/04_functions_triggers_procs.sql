-- ============================================================
-- EV Charging Network Analytics — Active Database Layer
-- File 04: Functions, Triggers, Stored Procedures
-- ============================================================

-- ──────────────────────────────────────────────────────────
-- 1. fn_calc_cost: compute session cost from tariff table
-- ──────────────────────────────────────────────────────────
CREATE OR REPLACE FUNCTION fn_calc_cost(
    p_connector INT,
    p_kwh       NUMERIC,
    p_start     TIMESTAMP
) RETURNS NUMERIC AS $$
DECLARE
    v_rate NUMERIC;
    v_peak BOOLEAN;
BEGIN
    v_peak := EXTRACT(HOUR FROM p_start) IN (8, 9, 18, 19, 20, 21);
    SELECT rate_per_kwh INTO v_rate
    FROM   tariff
    WHERE  connector_key = p_connector AND is_peak = v_peak;
    RETURN ROUND(COALESCE(p_kwh, 0) * COALESCE(v_rate, 0), 2);
END;
$$ LANGUAGE plpgsql STABLE;


-- ──────────────────────────────────────────────────────────
-- 2. trg_autofill_session: BEFORE INSERT — derive time_key,
--    duration_min, cost_inr so callers need not compute them
-- ──────────────────────────────────────────────────────────
CREATE OR REPLACE FUNCTION trg_autofill_session() RETURNS TRIGGER AS $$
BEGIN
    NEW.time_key := TO_NUMBER(TO_CHAR(NEW.start_ts, 'YYYYMMDDHH24'), '9999999999');

    IF NEW.duration_min IS NULL OR NEW.duration_min = 0 THEN
        NEW.duration_min := ROUND(
            EXTRACT(EPOCH FROM (NEW.end_ts - NEW.start_ts)) / 60.0, 2
        );
    END IF;

    IF NEW.cost_inr IS NULL OR NEW.cost_inr = 0 THEN
        NEW.cost_inr := fn_calc_cost(NEW.connector_key, NEW.energy_kwh, NEW.start_ts);
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_before_session_insert
BEFORE INSERT ON fact_charging_session
FOR EACH ROW EXECUTE FUNCTION trg_autofill_session();


-- ──────────────────────────────────────────────────────────
-- 3. trg_detect_fault: AFTER INSERT — log fault when a
--    station+connector accumulates 3+ failures in 24 h
-- ──────────────────────────────────────────────────────────
CREATE OR REPLACE FUNCTION trg_detect_fault() RETURNS TRIGGER AS $$
DECLARE
    v_count INT;
BEGIN
    IF NEW.status IN ('FAILED', 'INTERRUPTED') THEN
        SELECT COUNT(*) INTO v_count
        FROM   fact_charging_session
        WHERE  station_key   = NEW.station_key
          AND  connector_key = NEW.connector_key
          AND  status        IN ('FAILED', 'INTERRUPTED')
          AND  start_ts      > NEW.start_ts - INTERVAL '24 hours';

        IF v_count >= 3 THEN
            INSERT INTO charger_fault_log (station_key, connector_key, reason)
            SELECT NEW.station_key, NEW.connector_key,
                   '3+ failed/interrupted sessions in 24h (count=' || v_count || ')'
            WHERE  NOT EXISTS (
                SELECT 1 FROM charger_fault_log
                WHERE  station_key   = NEW.station_key
                  AND  connector_key = NEW.connector_key
                  AND  resolved      = FALSE
                  AND  detected_at   > now() - INTERVAL '1 hour'
            );

            UPDATE station_status_history
            SET    valid_to = now()
            WHERE  station_key = NEW.station_key AND valid_to IS NULL;

            INSERT INTO station_status_history (station_key, status, valid_from)
            VALUES (NEW.station_key, 'MAINTENANCE', now())
            ON CONFLICT DO NOTHING;
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_fault_after_insert
AFTER INSERT ON fact_charging_session
FOR EACH ROW EXECUTE FUNCTION trg_detect_fault();


-- ──────────────────────────────────────────────────────────
-- 4. sp_update_station_status: close current history row,
--    open new one — call this whenever status changes
-- ──────────────────────────────────────────────────────────
CREATE OR REPLACE FUNCTION sp_update_station_status(
    p_station INT,
    p_status  VARCHAR
) RETURNS VOID AS $$
BEGIN
    UPDATE station_status_history
    SET    valid_to = now()
    WHERE  station_key = p_station AND valid_to IS NULL;

    INSERT INTO station_status_history (station_key, status, valid_from)
    VALUES (p_station, p_status, now());
END;
$$ LANGUAGE plpgsql;


-- ──────────────────────────────────────────────────────────
-- 5. sp_nearest_charger: spatial — 5 nearest ACTIVE stations
-- ──────────────────────────────────────────────────────────
CREATE OR REPLACE FUNCTION sp_nearest_charger(
    p_lat       FLOAT,
    p_lon       FLOAT,
    p_connector VARCHAR DEFAULT NULL
)
RETURNS TABLE (
    station_key    INT,
    station_name   TEXT,
    city           TEXT,
    connector_type TEXT,
    distance_km    NUMERIC
) AS $$
    SELECT
        s.station_key,
        s.station_name::TEXT,
        s.city::TEXT,
        c.connector_type::TEXT,
        ROUND((ST_Distance(
            s.geom,
            ST_MakePoint(p_lon, p_lat)::geography
        ) / 1000.0)::NUMERIC, 2)
    FROM   dim_station s
    JOIN   station_status_history h
           ON h.station_key = s.station_key AND h.valid_to IS NULL
    CROSS  JOIN dim_connector c
    WHERE  h.status = 'ACTIVE'
      AND  (p_connector IS NULL OR c.connector_type = p_connector)
    ORDER  BY s.geom <-> ST_MakePoint(p_lon, p_lat)::geography
    LIMIT  5;
$$ LANGUAGE sql STABLE;


-- ──────────────────────────────────────────────────────────
-- 6. sp_refresh_all_views: CALL this from a scheduler
-- ──────────────────────────────────────────────────────────
CREATE OR REPLACE PROCEDURE sp_refresh_all_views() AS $$
BEGIN
    REFRESH MATERIALIZED VIEW CONCURRENTLY mv_daily_station_utilization;
    REFRESH MATERIALIZED VIEW CONCURRENTLY mv_monthly_revenue;
    REFRESH MATERIALIZED VIEW CONCURRENTLY mv_hourly_load_profile;
    RAISE NOTICE 'All materialized views refreshed at %', now();
END;
$$ LANGUAGE plpgsql;


-- ──────────────────────────────────────────────────────────
-- 7. sp_resolve_fault: mark fault resolved, restore ACTIVE
-- ──────────────────────────────────────────────────────────
CREATE OR REPLACE PROCEDURE sp_resolve_fault(p_fault_id INT) AS $$
DECLARE v_station INT;
BEGIN
    UPDATE charger_fault_log
    SET    resolved = TRUE
    WHERE  fault_id = p_fault_id
    RETURNING station_key INTO v_station;

    IF v_station IS NOT NULL THEN
        PERFORM sp_update_station_status(v_station, 'ACTIVE');
    END IF;
END;
$$ LANGUAGE plpgsql;


-- ──────────────────────────────────────────────────────────
-- 8. fn_station_utilization_pct: % of available port-minutes
--    used by COMPLETED sessions in a date range
-- ──────────────────────────────────────────────────────────
CREATE OR REPLACE FUNCTION fn_station_utilization_pct(
    p_station    INT,
    p_start_date DATE,
    p_end_date   DATE
) RETURNS NUMERIC AS $$
DECLARE
    v_ports       SMALLINT;
    v_busy_min    NUMERIC;
    v_avail_min   NUMERIC;
BEGIN
    SELECT total_ports INTO v_ports
    FROM   dim_station WHERE station_key = p_station;

    SELECT COALESCE(SUM(duration_min), 0) INTO v_busy_min
    FROM   fact_charging_session
    WHERE  station_key = p_station
      AND  start_ts::DATE BETWEEN p_start_date AND p_end_date
      AND  status = 'COMPLETED';

    v_avail_min := v_ports
                   * (p_end_date - p_start_date + 1)
                   * 24 * 60;

    RETURN ROUND(100.0 * v_busy_min / NULLIF(v_avail_min, 0), 2);
END;
$$ LANGUAGE plpgsql STABLE;
