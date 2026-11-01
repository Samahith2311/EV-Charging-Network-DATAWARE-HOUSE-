"""
Phase 7 — Validation script.
Checks row counts, referential integrity, trigger behaviour, spatial data.

Usage:
    python data_generator/validate.py --password your_pg_password
"""

import argparse, sys
from sqlalchemy import create_engine, text

PASS = "\033[92m✓\033[0m"
FAIL = "\033[91m✗\033[0m"

checks_passed = 0
checks_failed = 0

def check(label: str, ok: bool, detail: str = ""):
    global checks_passed, checks_failed
    status = PASS if ok else FAIL
    print(f"  {status} {label}" + (f"  ({detail})" if detail else ""))
    if ok: checks_passed += 1
    else:  checks_failed += 1

def run(engine):
    con = engine.connect()
    def scalar(sql, params=None):
        return con.execute(text(sql), params or {}).scalar()

    print("\n-- Row counts --")
    check("dim_time >= 17520",  scalar("SELECT COUNT(*) FROM dim_time") >= 17520,
          str(scalar("SELECT COUNT(*) FROM dim_time")))
    check("dim_station = 80",   scalar("SELECT COUNT(*) FROM dim_station") == 80)
    check("dim_vehicle = 25",   scalar("SELECT COUNT(*) FROM dim_vehicle") == 25)
    check("dim_connector = 7",  scalar("SELECT COUNT(*) FROM dim_connector") == 7)
    check("dim_user >= 3000",   scalar("SELECT COUNT(*) FROM dim_user") >= 3000)
    check("tariff = 14",        scalar("SELECT COUNT(*) FROM tariff") == 14)
    fact_n = scalar("SELECT COUNT(*) FROM fact_charging_session")
    check("fact >= 50000",      fact_n >= 50000, str(fact_n))

    print("\n-- Status distribution --")
    failed   = scalar("SELECT COUNT(*) FROM fact_charging_session WHERE status IN ('FAILED','INTERRUPTED')")
    fail_pct = 100 * failed / fact_n if fact_n else 0
    check("FAILED/INTERRUPTED 1-10%", 1 <= fail_pct <= 10, f"{fail_pct:.1f}%")

    print("\n-- Referential integrity --")
    orphan_t = scalar(
        "SELECT COUNT(*) FROM fact_charging_session f "
        "LEFT JOIN dim_time t USING (time_key) WHERE t.time_key IS NULL"
    )
    check("No orphan time_keys",    orphan_t == 0)
    orphan_s = scalar(
        "SELECT COUNT(*) FROM fact_charging_session f "
        "LEFT JOIN dim_station s USING (station_key) WHERE s.station_key IS NULL"
    )
    check("No orphan station_keys", orphan_s == 0)

    print("\n-- Spatial data --")
    null_geom = scalar("SELECT COUNT(*) FROM dim_station WHERE geom IS NULL")
    check("All stations have geom",  null_geom == 0)
    srid_ok = scalar(
        "SELECT COUNT(*) FROM dim_station WHERE ST_SRID(geom::geometry) = 4326"
    )
    check("All geom SRID = 4326",    srid_ok == 80)

    print("\n-- Temporal table --")
    ssh = scalar("SELECT COUNT(*) FROM station_status_history WHERE valid_to IS NULL")
    check(">=1 current status row per station", ssh >= 80, str(ssh))

    print("\n-- Fault trigger --")
    faults = scalar("SELECT COUNT(*) FROM charger_fault_log")
    check("charger_fault_log populated", faults > 0, str(faults))

    print("\n-- Materialized views --")
    for mv in ["mv_daily_station_utilization", "mv_monthly_revenue", "mv_hourly_load_profile"]:
        n = scalar(f"SELECT COUNT(*) FROM {mv}")
        check(f"{mv} populated", n > 0, str(n))

    print("\n-- Spatial function --")
    near = scalar("SELECT COUNT(*) FROM sp_nearest_charger(18.52, 73.86, 'CCS2')")
    check("sp_nearest_charger returns 1-5 rows", 0 < near <= 5, str(near))

    print("\n-- Peak hour bias --")
    peak = scalar(
        "SELECT COUNT(*) FROM fact_charging_session f "
        "JOIN dim_time t USING (time_key) WHERE t.is_peak_hour = TRUE"
    )
    off = fact_n - peak
    ratio = peak / off if off else 0
    check("Peak sessions > off-peak", ratio > 1.0, f"ratio={ratio:.2f}")

    con.close()
    print(f"\n{'='*40}")
    print(f"  {checks_passed} passed, {checks_failed} failed")
    return checks_failed == 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host",     default="localhost")
    ap.add_argument("--port",     default=5432, type=int)
    ap.add_argument("--db",       default="ev_charging")
    ap.add_argument("--user",     default="postgres")
    ap.add_argument("--password", default="postgres")
    args = ap.parse_args()
    engine = create_engine(
        f"postgresql+psycopg2://{args.user}:{args.password}"
        f"@{args.host}:{args.port}/{args.db}"
    )
    sys.exit(0 if run(engine) else 1)
