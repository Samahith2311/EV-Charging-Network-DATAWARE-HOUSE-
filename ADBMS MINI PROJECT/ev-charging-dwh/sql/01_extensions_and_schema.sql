-- ============================================================
-- EV Charging Network Analytics — ADBMS Data Warehouse
-- File 01: Extensions, Dimensions, Fact, Supporting Tables
-- ============================================================

CREATE EXTENSION IF NOT EXISTS postgis;

-- ==================== DIMENSIONS ====================

CREATE TABLE dim_time (
    time_key     INT PRIMARY KEY,        -- format: YYYYMMDDHH
    full_date    DATE NOT NULL,
    hour         SMALLINT NOT NULL CHECK (hour BETWEEN 0 AND 23),
    day          SMALLINT,
    day_name     VARCHAR(10),
    week         SMALLINT,
    month        SMALLINT,
    month_name   VARCHAR(10),
    quarter      SMALLINT,
    year         SMALLINT,
    is_weekend   BOOLEAN,
    is_peak_hour BOOLEAN,               -- TRUE for 08-10 and 18-22
    season       VARCHAR(10)            -- Summer/Monsoon/Winter/Spring
);

CREATE TABLE dim_station (
    station_key  SERIAL PRIMARY KEY,
    station_name VARCHAR(100) NOT NULL,
    city         VARCHAR(50)  NOT NULL,
    state        VARCHAR(50),
    operator     VARCHAR(50),
    total_ports  SMALLINT,
    install_date DATE,
    geom         GEOGRAPHY(Point, 4326) -- lon/lat, WGS84
);

CREATE TABLE dim_vehicle (
    vehicle_key   SERIAL PRIMARY KEY,
    make          VARCHAR(50),
    model         VARCHAR(50),
    vehicle_type  VARCHAR(10),          -- 2W / 3W / 4W / Bus
    battery_kwh   NUMERIC(6,2),
    max_charge_kw NUMERIC(6,2)
);

CREATE TABLE dim_connector (
    connector_key  SERIAL PRIMARY KEY,
    connector_type VARCHAR(20),         -- CCS2 / CHAdeMO / Type 2 / Bharat AC-001 / GB/T
    current_type   VARCHAR(2) CHECK (current_type IN ('AC','DC')),
    power_kw       NUMERIC(6,2),
    speed_category VARCHAR(10)          -- Slow / Fast / Ultra
);

CREATE TABLE dim_user (
    user_key        SERIAL PRIMARY KEY,
    name            VARCHAR(100),
    city            VARCHAR(50),
    membership_type VARCHAR(10),        -- Guest / Basic / Premium
    signup_date     DATE
);

-- ==================== FACT (partitioned by month) ====================

CREATE TABLE fact_charging_session (
    session_id    BIGINT GENERATED ALWAYS AS IDENTITY,
    start_ts      TIMESTAMP NOT NULL,
    end_ts        TIMESTAMP NOT NULL,
    time_key      INT  REFERENCES dim_time(time_key),
    station_key   INT  REFERENCES dim_station(station_key),
    vehicle_key   INT  REFERENCES dim_vehicle(vehicle_key),
    connector_key INT  REFERENCES dim_connector(connector_key),
    user_key      INT  REFERENCES dim_user(user_key),
    energy_kwh    NUMERIC(8,2),
    duration_min  NUMERIC(8,2),
    cost_inr      NUMERIC(10,2),
    start_soc     SMALLINT,
    end_soc       SMALLINT,
    idle_min      NUMERIC(6,2) DEFAULT 0,
    status        VARCHAR(12) DEFAULT 'COMPLETED', -- COMPLETED / INTERRUPTED / FAILED
    PRIMARY KEY (session_id, start_ts)             -- partition key must be in PK
) PARTITION BY RANGE (start_ts);

-- Monthly partitions: Jan 2024 – Dec 2025
CREATE TABLE fact_session_2024_01 PARTITION OF fact_charging_session FOR VALUES FROM ('2024-01-01') TO ('2024-02-01');
CREATE TABLE fact_session_2024_02 PARTITION OF fact_charging_session FOR VALUES FROM ('2024-02-01') TO ('2024-03-01');
CREATE TABLE fact_session_2024_03 PARTITION OF fact_charging_session FOR VALUES FROM ('2024-03-01') TO ('2024-04-01');
CREATE TABLE fact_session_2024_04 PARTITION OF fact_charging_session FOR VALUES FROM ('2024-04-01') TO ('2024-05-01');
CREATE TABLE fact_session_2024_05 PARTITION OF fact_charging_session FOR VALUES FROM ('2024-05-01') TO ('2024-06-01');
CREATE TABLE fact_session_2024_06 PARTITION OF fact_charging_session FOR VALUES FROM ('2024-06-01') TO ('2024-07-01');
CREATE TABLE fact_session_2024_07 PARTITION OF fact_charging_session FOR VALUES FROM ('2024-07-01') TO ('2024-08-01');
CREATE TABLE fact_session_2024_08 PARTITION OF fact_charging_session FOR VALUES FROM ('2024-08-01') TO ('2024-09-01');
CREATE TABLE fact_session_2024_09 PARTITION OF fact_charging_session FOR VALUES FROM ('2024-09-01') TO ('2024-10-01');
CREATE TABLE fact_session_2024_10 PARTITION OF fact_charging_session FOR VALUES FROM ('2024-10-01') TO ('2024-11-01');
CREATE TABLE fact_session_2024_11 PARTITION OF fact_charging_session FOR VALUES FROM ('2024-11-01') TO ('2024-12-01');
CREATE TABLE fact_session_2024_12 PARTITION OF fact_charging_session FOR VALUES FROM ('2024-12-01') TO ('2025-01-01');
CREATE TABLE fact_session_2025_01 PARTITION OF fact_charging_session FOR VALUES FROM ('2025-01-01') TO ('2025-02-01');
CREATE TABLE fact_session_2025_02 PARTITION OF fact_charging_session FOR VALUES FROM ('2025-02-01') TO ('2025-03-01');
CREATE TABLE fact_session_2025_03 PARTITION OF fact_charging_session FOR VALUES FROM ('2025-03-01') TO ('2025-04-01');
CREATE TABLE fact_session_2025_04 PARTITION OF fact_charging_session FOR VALUES FROM ('2025-04-01') TO ('2025-05-01');
CREATE TABLE fact_session_2025_05 PARTITION OF fact_charging_session FOR VALUES FROM ('2025-05-01') TO ('2025-06-01');
CREATE TABLE fact_session_2025_06 PARTITION OF fact_charging_session FOR VALUES FROM ('2025-06-01') TO ('2025-07-01');
CREATE TABLE fact_session_2025_07 PARTITION OF fact_charging_session FOR VALUES FROM ('2025-07-01') TO ('2025-08-01');
CREATE TABLE fact_session_2025_08 PARTITION OF fact_charging_session FOR VALUES FROM ('2025-08-01') TO ('2025-09-01');
CREATE TABLE fact_session_2025_09 PARTITION OF fact_charging_session FOR VALUES FROM ('2025-09-01') TO ('2025-10-01');
CREATE TABLE fact_session_2025_10 PARTITION OF fact_charging_session FOR VALUES FROM ('2025-10-01') TO ('2025-11-01');
CREATE TABLE fact_session_2025_11 PARTITION OF fact_charging_session FOR VALUES FROM ('2025-11-01') TO ('2025-12-01');
CREATE TABLE fact_session_2025_12 PARTITION OF fact_charging_session FOR VALUES FROM ('2025-12-01') TO ('2026-01-01');

-- Catch-all for any out-of-range inserts
CREATE TABLE fact_session_default  PARTITION OF fact_charging_session DEFAULT;

-- ==================== SUPPORTING / ACTIVE / TEMPORAL ====================

CREATE TABLE tariff (
    connector_key INT  REFERENCES dim_connector(connector_key),
    is_peak       BOOLEAN,
    rate_per_kwh  NUMERIC(6,2),
    PRIMARY KEY (connector_key, is_peak)
);

CREATE TABLE charger_fault_log (
    fault_id      SERIAL PRIMARY KEY,
    station_key   INT,
    connector_key INT,
    detected_at   TIMESTAMP DEFAULT now(),
    reason        TEXT,
    resolved      BOOLEAN DEFAULT FALSE
);

-- Temporal table: full history of station status changes
CREATE TABLE station_status_history (
    station_key INT  REFERENCES dim_station(station_key),
    status      VARCHAR(15),            -- ACTIVE / MAINTENANCE / OFFLINE
    valid_from  TIMESTAMP NOT NULL,
    valid_to    TIMESTAMP,              -- NULL = currently active
    PRIMARY KEY (station_key, valid_from)
);

-- Galaxy extension: second fact table (shares all 5 dimensions)
CREATE TABLE fact_station_downtime (
    downtime_id   SERIAL PRIMARY KEY,
    time_key      INT  REFERENCES dim_time(time_key),
    station_key   INT  REFERENCES dim_station(station_key),
    connector_key INT  REFERENCES dim_connector(connector_key),
    downtime_min  NUMERIC(8,2),
    cause         VARCHAR(40)
);
