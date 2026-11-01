-- ============================================================
-- EV Charging Network Analytics — Indexes
-- File 05: B-tree, BRIN, GiST, Composite, Partial
-- Run AFTER data is loaded so index builds are batch-efficient.
-- ============================================================

-- ── Foreign-key lookups (B-tree) ──────────────────────────
CREATE INDEX idx_fact_station   ON fact_charging_session (station_key);
CREATE INDEX idx_fact_connector ON fact_charging_session (connector_key);
CREATE INDEX idx_fact_vehicle   ON fact_charging_session (vehicle_key);
CREATE INDEX idx_fact_user      ON fact_charging_session (user_key);
CREATE INDEX idx_fact_time_key  ON fact_charging_session (time_key);

-- ── Time-range scans on naturally-ordered timestamp (BRIN) ─
-- BRIN is tiny (~100 pages) because data is loaded in time order.
-- pages_per_range=128 gives ~400 range entries for 55k rows.
CREATE INDEX idx_fact_start_ts_brin ON fact_charging_session
    USING BRIN (start_ts) WITH (pages_per_range = 128);

-- ── Spatial nearest-neighbour and radius queries (GiST) ───
CREATE INDEX idx_station_geom ON dim_station USING GIST (geom);

-- ── Per-station time-range queries (composite B-tree) ──────
CREATE INDEX idx_fact_station_ts ON fact_charging_session (station_key, start_ts);

-- ── Fault / failure analysis (partial — non-COMPLETED only)
-- Small index that covers only the ~2.5% of rows that matter.
CREATE INDEX idx_fact_non_completed ON fact_charging_session (station_key, connector_key, start_ts)
    WHERE status <> 'COMPLETED';

-- ── Fault log lookups ─────────────────────────────────────
CREATE INDEX idx_fault_station   ON charger_fault_log (station_key);
CREATE INDEX idx_fault_unresolved ON charger_fault_log (station_key, connector_key)
    WHERE resolved = FALSE;

-- ── Station status history current-row lookup ─────────────
CREATE INDEX idx_ssh_current ON station_status_history (station_key)
    WHERE valid_to IS NULL;

-- ── Demonstrate bitmap index scan ─────────────────────────
-- Two separate B-tree indexes on low-ish cardinality columns.
-- Run the query below and look for "Bitmap Heap Scan" +
-- "BitmapAnd" in EXPLAIN output (shows PostgreSQL's internal
-- bitmap index scan, equivalent to Oracle bitmap indexes).
-- Query:
--   EXPLAIN (ANALYZE, BUFFERS)
--   SELECT COUNT(*), SUM(energy_kwh)
--   FROM   fact_charging_session
--   WHERE  connector_key IN (1,2)
--     AND  status = 'COMPLETED';

CREATE INDEX idx_fact_status ON fact_charging_session (status);
