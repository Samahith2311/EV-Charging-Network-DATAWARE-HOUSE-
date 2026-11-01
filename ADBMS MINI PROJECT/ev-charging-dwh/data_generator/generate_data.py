"""
EV Charging Network Analytics — Synthetic Data Generator
Produces all dimension rows + 50,000+ fact rows with realistic bias.

Usage:
    pip install faker pandas numpy psycopg2-binary sqlalchemy
    python generate_data.py --host localhost --db ev_charging --user postgres --password secret

Loads directly into PostgreSQL (no CSV intermediate).
"""

import argparse
import random
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
from faker import Faker
from sqlalchemy import create_engine, text

fake = Faker("en_IN")
rng = np.random.default_rng(42)

# ── city geography (realistic Indian lat/lon) ──────────────────────────────
CITIES = {
    "Pune":      (18.5204, 73.8567, "Maharashtra"),
    "Mumbai":    (19.0760, 72.8777, "Maharashtra"),
    "Delhi":     (28.6139, 77.2090, "Delhi"),
    "Bengaluru": (12.9716, 77.5946, "Karnataka"),
    "Hyderabad": (17.3850, 78.4867, "Telangana"),
    "Chennai":   (13.0827, 80.2707, "Tamil Nadu"),
    "Ahmedabad": (23.0225, 72.5714, "Gujarat"),
    "Nagpur":    (21.1458, 79.0882, "Maharashtra"),
}

OPERATORS = ["Tata Power EV", "Ather Grid", "ChargeZone", "BPCL EV", "Statiq", "Zeon Charging"]

# (make, model, vehicle_type, battery_kwh, max_charge_kw)
VEHICLES = [
    ("Tata",    "Nexon EV",        "4W",  30.2,  50.0),
    ("Tata",    "Tiago EV",        "4W",  19.2,  22.0),
    ("Tata",    "Tigor EV",        "4W",  26.0,  25.0),
    ("MG",      "ZS EV",           "4W",  50.3,  76.0),
    ("MG",      "Comet EV",        "4W",  17.3,  22.0),
    ("Hyundai", "Kona Electric",   "4W",  39.2, 100.0),
    ("Kia",     "EV6",             "4W",  77.4, 233.0),
    ("BYD",     "Atto 3",          "4W",  60.5,  88.0),
    ("Ola",     "S1 Pro",          "2W",   3.97,  6.0),
    ("Ola",     "S1 Air",          "2W",   2.5,   4.5),
    ("Ather",   "450X",            "2W",   2.9,   7.5),
    ("Ather",   "450S",            "2W",   2.9,   6.4),
    ("TVS",     "iQube",           "2W",   3.04,  4.5),
    ("Bajaj",   "Chetak",          "2W",   2.9,   4.5),
    ("Hero",    "Optima",          "2W",   1.67,  1.5),
    ("Mahindra","e2o Plus",        "4W",  16.0,  10.0),
    ("Mahindra","eVerito",         "4W",  21.2,  10.0),
    ("Tata",    "Ace EV",          "3W",  14.0,  15.0),
    ("Mahindra","Treo",            "3W",   7.37,  6.0),
    ("Olectra", "C19 Bus",         "Bus",200.0,  60.0),
    ("JBM",     "Ecolife Bus",     "Bus",185.0,  60.0),
    ("BYD",     "K9 Bus",          "Bus",324.0,  80.0),
    ("Tata",    "Starbus EV",      "Bus",250.0,  60.0),
    ("Tata",    "Nexon EV Max",    "4W",  40.5,  50.0),
    ("Volvo",   "XC40 Recharge",   "4W",  78.0, 150.0),
]

# (connector_type, current_type, power_kw, speed_category)
CONNECTORS = [
    ("CCS2",          "DC",  50.0, "Fast"),
    ("CCS2",          "DC", 120.0, "Ultra"),
    ("CHAdeMO",       "DC",  50.0, "Fast"),
    ("Type 2",        "AC",  22.0, "Fast"),
    ("Type 2",        "AC",   7.4, "Slow"),
    ("Bharat AC-001", "AC",   3.3, "Slow"),
    ("GB/T",          "DC",  60.0, "Fast"),
]

TARIFF_MAP = {
    "Slow":  {"peak": 12.0, "offpeak":  9.0},
    "Fast":  {"peak": 16.0, "offpeak": 12.0},
    "Ultra": {"peak": 22.0, "offpeak": 17.0},
}

# 0-based indices of "problem" stations — clustered failures for fault detection
FAULT_STATION_INDICES = {3, 11, 27, 42}


def build_time_dim(start: date, end: date) -> pd.DataFrame:
    rows = []
    cur = datetime(start.year, start.month, start.day, 0)
    end_dt = datetime(end.year, end.month, end.day, 23)
    while cur <= end_dt:
        mo = cur.month
        season = (
            "Summer"  if mo in (3, 4, 5)     else
            "Monsoon" if mo in (6, 7, 8, 9)  else
            "Winter"  if mo in (11, 12, 1)   else
            "Spring"
        )
        rows.append({
            "time_key":     int(cur.strftime("%Y%m%d%H")),
            "full_date":    cur.date(),
            "hour":         cur.hour,
            "day":          cur.day,
            "day_name":     cur.strftime("%A")[:10],
            "week":         cur.isocalendar()[1],
            "month":        cur.month,
            "month_name":   cur.strftime("%B")[:10],
            "quarter":      (cur.month - 1) // 3 + 1,
            "year":         cur.year,
            "is_weekend":   cur.weekday() >= 5,
            "is_peak_hour": cur.hour in (8, 9, 18, 19, 20, 21),
            "season":       season,
        })
        cur += timedelta(hours=1)
    return pd.DataFrame(rows)


def build_stations(n: int = 80) -> pd.DataFrame:
    rows = []
    city_names = list(CITIES.keys())
    weights = [15, 20, 15, 15, 8, 7, 10, 10]
    city_pool = rng.choice(city_names, size=n, p=[w / sum(weights) for w in weights])
    for i, city in enumerate(city_pool):
        lat, lon, state = CITIES[city]
        rows.append({
            "station_name": f"{city} EV Station {i+1:03d}",
            "city":         city,
            "state":        state,
            "operator":     random.choice(OPERATORS),
            "total_ports":  random.choice([2, 4, 6, 8]),
            "install_date": fake.date_between(
                start_date=date(2021, 1, 1), end_date=date(2023, 12, 31)
            ),
            "lat": lat + rng.uniform(-0.3, 0.3),
            "lon": lon + rng.uniform(-0.3, 0.3),
        })
    return pd.DataFrame(rows)


def build_users(n: int = 3000) -> pd.DataFrame:
    city_names = list(CITIES.keys())
    return pd.DataFrame([{
        "name":            fake.name()[:100],
        "city":            random.choice(city_names),
        "membership_type": random.choices(["Guest", "Basic", "Premium"], weights=[30, 50, 20])[0],
        "signup_date":     fake.date_between(
            start_date=date(2022, 1, 1), end_date=date(2024, 6, 30)
        ),
    } for _ in range(n)])


def _session_weight(dt: datetime) -> float:
    """Relative probability for a session starting at dt."""
    w = 1.0
    if dt.hour in (8, 9):           w *= 2.5
    if dt.hour in (18, 19, 20, 21): w *= 3.0
    if dt.weekday() >= 5:           w *= 1.4
    # linear growth: 0.6 at month 0 → 1.4 at month 23
    months = (dt.year - 2024) * 12 + (dt.month - 1)
    w *= 0.6 + 0.8 * months / 23
    return w


def generate_sessions(n_stations: int, n_users: int, n_target: int = 55000) -> pd.DataFrame:
    # weighted hourly timestamps
    hours, weights = [], []
    cur = datetime(2024, 1, 1)
    end = datetime(2025, 12, 31, 23)
    while cur <= end:
        hours.append(cur)
        weights.append(_session_weight(cur))
        cur += timedelta(hours=1)
    weights = np.array(weights, dtype=float)
    weights /= weights.sum()
    chosen = rng.choice(len(hours), size=n_target, p=weights)

    rows = []
    for idx in chosen:
        start_ts   = hours[idx] + timedelta(minutes=int(rng.integers(0, 60)))
        station_0  = int(rng.integers(0, n_stations))   # 0-based
        sk         = station_0 + 1
        vk         = int(rng.integers(1, len(VEHICLES) + 1))
        ck         = int(rng.integers(1, len(CONNECTORS) + 1))
        uk         = int(rng.integers(1, n_users + 1))

        v_bat, v_max = VEHICLES[vk - 1][3], VEHICLES[vk - 1][4]
        c_kw, speed  = CONNECTORS[ck - 1][2], CONNECTORS[ck - 1][3]

        if station_0 in FAULT_STATION_INDICES:
            status = random.choices(
                ["COMPLETED", "INTERRUPTED", "FAILED"], weights=[70, 20, 10]
            )[0]
        else:
            status = random.choices(
                ["COMPLETED", "INTERRUPTED", "FAILED"], weights=[97, 2, 1]
            )[0]

        start_soc = int(rng.integers(10, 60))
        if status == "COMPLETED":
            end_soc = int(rng.integers(min(start_soc + 20, 80), 100))
        elif status == "INTERRUPTED":
            end_soc = int(rng.integers(start_soc + 5, min(start_soc + 40, 95)))
        else:
            end_soc = start_soc + int(rng.integers(0, 5))

        soc_delta  = max(end_soc - start_soc, 0)
        energy_kwh = round(v_bat * soc_delta / 100, 2)
        eff_kw     = max(min(v_max, c_kw), 0.1)
        duration_min = round((energy_kwh / eff_kw) * 60 * float(rng.uniform(0.95, 1.15)), 2)
        idle_min   = round(float(rng.uniform(0, 15)), 2)
        end_ts     = start_ts + timedelta(minutes=float(duration_min))

        is_peak  = start_ts.hour in (8, 9, 18, 19, 20, 21)
        rate     = TARIFF_MAP[speed]["peak" if is_peak else "offpeak"]
        cost_inr = round(energy_kwh * rate, 2)
        time_key = int(start_ts.strftime("%Y%m%d%H"))

        rows.append({
            "start_ts":     start_ts,
            "end_ts":       end_ts,
            "time_key":     time_key,
            "station_key":  sk,
            "vehicle_key":  vk,
            "connector_key": ck,
            "user_key":     uk,
            "energy_kwh":   energy_kwh,
            "duration_min": duration_min,
            "cost_inr":     cost_inr,
            "start_soc":    start_soc,
            "end_soc":      end_soc,
            "idle_min":     idle_min,
            "status":       status,
        })
    return pd.DataFrame(rows)


def _load(df: pd.DataFrame, table: str, engine):
    df.to_sql(table, engine, if_exists="append", index=False, method="multi", chunksize=1000)
    print(f"  {table}: {len(df):,} rows")


def main(host, port, db, user, password):
    url = f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{db}"
    engine = create_engine(url, pool_pre_ping=True)

    print("dim_time …")
    df_time = build_time_dim(date(2024, 1, 1), date(2025, 12, 31))
    _load(df_time, "dim_time", engine)

    print("dim_station …")
    df_st = build_stations(80)
    _load(df_st.drop(columns=["lat", "lon"]), "dim_station", engine)
    with engine.connect() as con:
        for i, row in df_st.iterrows():
            con.execute(text(
                "UPDATE dim_station SET geom = ST_MakePoint(:lon,:lat)::geography "
                "WHERE station_key = :sk"
            ), {"lon": float(row["lon"]), "lat": float(row["lat"]), "sk": int(i) + 1})
        con.commit()

    print("dim_vehicle …")
    df_v = pd.DataFrame(VEHICLES, columns=["make","model","vehicle_type","battery_kwh","max_charge_kw"])
    _load(df_v, "dim_vehicle", engine)

    print("dim_connector …")
    df_c = pd.DataFrame(CONNECTORS, columns=["connector_type","current_type","power_kw","speed_category"])
    _load(df_c, "dim_connector", engine)

    print("dim_user …")
    df_u = build_users(3000)
    _load(df_u, "dim_user", engine)

    print("tariff …")
    tariff_rows = []
    for ck, c in enumerate(CONNECTORS, start=1):
        speed = c[3]
        tariff_rows += [
            {"connector_key": ck, "is_peak": True,  "rate_per_kwh": TARIFF_MAP[speed]["peak"]},
            {"connector_key": ck, "is_peak": False, "rate_per_kwh": TARIFF_MAP[speed]["offpeak"]},
        ]
    _load(pd.DataFrame(tariff_rows), "tariff", engine)

    print("station_status_history …")
    ssh = [{"station_key": sk, "status": "ACTIVE",
            "valid_from": datetime(2024, 1, 1), "valid_to": None}
           for sk in range(1, 81)]
    _load(pd.DataFrame(ssh), "station_status_history", engine)

    print("fact_charging_session (55 000+ rows) …")
    df_f = generate_sessions(n_stations=80, n_users=3000, n_target=55000)
    _load(df_f, "fact_charging_session", engine)

    print("\nFinal counts:")
    with engine.connect() as con:
        for t in ["dim_time","dim_station","dim_vehicle","dim_connector","dim_user",
                  "tariff","station_status_history","fact_charging_session"]:
            n = con.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar()
            print(f"  {t}: {n:,}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host",     default="localhost")
    ap.add_argument("--port",     default=5432, type=int)
    ap.add_argument("--db",       default="ev_charging")
    ap.add_argument("--user",     default="postgres")
    ap.add_argument("--password", default="postgres")
    args = ap.parse_args()
    main(args.host, args.port, args.db, args.user, args.password)
