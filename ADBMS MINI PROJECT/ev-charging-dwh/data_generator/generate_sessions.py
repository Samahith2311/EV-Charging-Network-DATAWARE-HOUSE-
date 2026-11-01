"""
Generate synthetic Indian EV charging data and load into MongoDB.
Generates dimensions first, then 50k–100k charging_sessions, then runs
application-level fault detection.

Usage:
    python -m data_generator.generate_sessions [--sessions 75000] [--clear]
"""
import os, sys, argparse, random
from datetime import datetime, timedelta, timezone
import numpy as np
from faker import Faker
from pymongo import MongoClient
from bson import ObjectId
from dotenv import load_dotenv

load_dotenv()
fake = Faker("en_IN")
rng  = np.random.default_rng(42)

# ── Indian EV context ────────────────────────────────────────────────────────

CITIES = [
    ("Bangalore",  "Karnataka",  (12.9716, 77.5946)),
    ("Hyderabad",  "Telangana",  (17.3850, 78.4867)),
    ("Mumbai",     "Maharashtra",(19.0760, 72.8777)),
    ("Delhi",      "Delhi",      (28.6139, 77.2090)),
    ("Chennai",    "Tamil Nadu", (13.0827, 80.2707)),
    ("Pune",       "Maharashtra",(18.5204, 73.8567)),
    ("Kolkata",    "West Bengal",(22.5726, 88.3639)),
    ("Ahmedabad",  "Gujarat",    (23.0225, 72.5714)),
]

CONNECTOR_SPECS = [
    ("Bharat_AC001",  7.2),
    ("Bharat_DC001", 15.0),
    ("AC_Type2",     22.0),
    ("DC_CCS2",      50.0),
    ("DC_CHAdeMO",   50.0),
]

EV_MODELS = [
    ("Tata",    "Nexon EV",       30.2, "DC_CCS2"),
    ("Tata",    "Tigor EV",       26.0, "Bharat_DC001"),
    ("Tata",    "Punch EV",       35.0, "DC_CCS2"),
    ("MG",      "ZS EV",          50.3, "DC_CCS2"),
    ("Hyundai", "Kona Electric",  39.2, "DC_CCS2"),
    ("Ola",     "S1 Pro",          3.97,"Bharat_AC001"),
    ("Ather",   "450X",            3.7, "Bharat_AC001"),
    ("Mahindra","XUV400",         39.4, "DC_CCS2"),
    ("BYD",     "Atto 3",         60.5, "DC_CCS2"),
    ("BMW",     "iX",            111.5, "DC_CCS2"),
]

TARIFF_DATA = [
    ("Residential AC",  6.0,  7.5,  4.5),
    ("Commercial DC",   9.5, 12.0,  7.0),
    ("Highway Fast",   11.0, 14.0,  9.0),
    ("Municipal AC",    5.5,  7.0,  4.0),
]

START_DATE = datetime(2022, 1, 1, tzinfo=timezone.utc)
END_DATE   = datetime(2024, 12, 31, tzinfo=timezone.utc)
TOTAL_DAYS = (END_DATE - START_DATE).days

# ── Helpers ──────────────────────────────────────────────────────────────────

def rand_point(lat, lon, radius_deg=0.3):
    return {
        "type": "Point",
        "coordinates": [
            round(lon + rng.uniform(-radius_deg, radius_deg), 6),
            round(lat + rng.uniform(-radius_deg, radius_deg), 6),
        ]
    }

def peak_rate(tariff, start_dt):
    h = start_dt.hour
    if 7 <= h <= 10 or 18 <= h <= 22:
        return tariff["peak_rate"]
    return tariff["offpeak_rate"]

def rand_datetime():
    day_offset   = int(rng.integers(0, TOTAL_DAYS))
    hour_weights = np.ones(24)
    hour_weights[7:11]  *= 2.5
    hour_weights[18:23] *= 3.0
    hour_weights /= hour_weights.sum()
    hour   = int(rng.choice(24, p=hour_weights))
    minute = int(rng.integers(0, 60))
    return START_DATE + timedelta(days=day_offset, hours=hour, minutes=minute)

# ── Dimension generators ──────────────────────────────────────────────────────

def gen_stations(n_per_city=25):
    docs = []
    for city, state, (lat, lon) in CITIES:
        for _ in range(n_per_city):
            docs.append({
                "_id":        ObjectId(),
                "name":       f"{fake.company()} EV Station",
                "city":       city,
                "state":      state,
                "location":   rand_point(lat, lon),
                "status":     "active",
                "valid_from": START_DATE,
                "valid_to":   None,
                "source":     "synthetic",
                "address":    fake.address().replace("\n", ", "),
            })
    return docs

def gen_connectors(stations):
    docs = []
    for s in stations:
        n = int(rng.integers(2, 6))
        for _ in range(n):
            ctype, pkw = random.choice(CONNECTOR_SPECS)
            docs.append({
                "_id":        ObjectId(),
                "station_id": s["_id"],
                "type":       ctype,
                "power_kw":   pkw,
                "status":     "available",
            })
    return docs

def gen_vehicles(n=500):
    docs = []
    for _ in range(n):
        make, model, kwh, ctype = random.choice(EV_MODELS)
        docs.append({
            "_id":            ObjectId(),
            "make":           make,
            "model":          model,
            "battery_kwh":    kwh,
            "connector_type": ctype,
            "reg_number":     fake.license_plate(),
        })
    return docs

def gen_users(n=1000):
    docs = []
    for _ in range(n):
        city, *_ = random.choice(CITIES)
        docs.append({
            "_id":       ObjectId(),
            "name":      fake.name(),
            "city":      city,
            "user_type": random.choice(["individual","individual","individual","fleet","commercial"]),
            "email":     fake.email(),
        })
    return docs

def gen_tariffs():
    docs = []
    for name, base, peak, offpeak in TARIFF_DATA:
        docs.append({
            "_id":          ObjectId(),
            "name":         name,
            "rate_per_kwh": base,
            "peak_rate":    peak,
            "offpeak_rate": offpeak,
            "valid_from":   START_DATE,
            "valid_to":     None,
        })
    return docs

# ── Session generator ─────────────────────────────────────────────────────────

def gen_sessions(n, stations, connectors, vehicles, users, tariffs):
    conn_by_station = {}
    for c in connectors:
        conn_by_station.setdefault(c["station_id"], []).append(c)

    station_list = [s for s in stations if s["_id"] in conn_by_station]
    STATUSES     = ["completed", "failed", "interrupted", "in_progress"]
    STATUS_W     = [0.85, 0.07, 0.06, 0.02]

    docs = []
    for _ in range(n):
        station  = random.choice(station_list)
        conn     = random.choice(conn_by_station[station["_id"]])
        vehicle  = random.choice(vehicles)
        user     = random.choice(users)
        tariff   = random.choice(tariffs)
        start_dt = rand_datetime()
        status   = rng.choice(STATUSES, p=STATUS_W)
        rate     = peak_rate(tariff, start_dt)

        if status == "completed":
            duration_min = float(rng.integers(15, 120))
            energy_kwh   = round(min(conn["power_kw"] * duration_min / 60,
                                     vehicle["battery_kwh"] * 0.9), 2)
            cost_inr     = round(energy_kwh * rate, 2)
            end_dt       = start_dt + timedelta(minutes=duration_min)
        elif status in ("failed", "interrupted"):
            duration_min = float(rng.integers(1, 15))
            energy_kwh   = round(float(rng.uniform(0, 2)), 2)
            cost_inr     = round(energy_kwh * rate, 2)
            end_dt       = start_dt + timedelta(minutes=duration_min)
        else:
            duration_min = energy_kwh = cost_inr = end_dt = None

        docs.append({
            "_id":            ObjectId(),
            "station_id":     station["_id"],
            "connector_id":   conn["_id"],
            "vehicle_id":     vehicle["_id"],
            "user_id":        user["_id"],
            "tariff_id":      tariff["_id"],
            "start_time":     start_dt,
            "end_time":       end_dt,
            "energy_kwh":     energy_kwh,
            "cost_inr":       cost_inr,
            "duration_min":   duration_min,
            "status":         status,
            "location":       station["location"],
            "station_city":   station["city"],
            "connector_type": conn["type"],
            "tariff_rate":    rate,
        })
    return docs

# ── Fault detection (app-level) ───────────────────────────────────────────────

def detect_faults(db):
    pipeline = [
        {"$match": {"status": {"$in": ["failed", "interrupted"]}}},
        {"$group": {
            "_id": {
                "connector_id": "$connector_id",
                "station_id":   "$station_id",
                "day": {"$dateTrunc": {"date": "$start_time", "unit": "day"}}
            },
            "count": {"$sum": 1}
        }},
        {"$match": {"count": {"$gte": 3}}},
    ]
    faults_coll = db["charger_faults"]
    inserted = 0
    for hit in db["charging_sessions"].aggregate(pipeline):
        key = hit["_id"]
        if not faults_coll.find_one({"connector_id": key["connector_id"], "resolved": False}):
            faults_coll.insert_one({
                "connector_id": key["connector_id"],
                "station_id":   key["station_id"],
                "detected_at":  key["day"],
                "fault_type":   "repeated_failure",
                "resolved_at":  None,
                "resolved":     False,
            })
            inserted += 1
    return inserted

# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions", type=int, default=75_000)
    ap.add_argument("--clear", action="store_true",
                    help="Drop collections and recreate schema before inserting")
    args = ap.parse_args()

    client = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"))
    db     = client[os.getenv("DB_NAME", "ev_charging_dw")]

    if args.clear:
        for c in ["stations","connectors","vehicles","users","tariffs",
                  "charging_sessions","charger_faults"]:
            db[c].drop()
        print("Collections cleared.")
        from db.schema import create_schema
        create_schema(db)

    # dimensions
    print("Inserting dimensions...")
    for name, docs in [
        ("stations",   gen_stations(25)),
        ("connectors", None),          # generated after stations load
        ("vehicles",   gen_vehicles(500)),
        ("users",      gen_users(1000)),
        ("tariffs",    gen_tariffs()),
    ]:
        if name == "connectors":
            stations_in_db = list(db["stations"].find())
            docs = gen_connectors(stations_in_db)
        coll = db[name]
        if coll.count_documents({}) > 0:
            print(f"  {name}: exists, skipping")
            continue
        coll.insert_many(docs, ordered=False)
        print(f"  {name}: {len(docs)} docs")

    # reload dims from DB
    stations   = list(db["stations"].find())
    connectors = list(db["connectors"].find())
    vehicles   = list(db["vehicles"].find())
    users      = list(db["users"].find())
    tariffs    = list(db["tariffs"].find())

    # sessions
    existing = db["charging_sessions"].count_documents({})
    if existing >= args.sessions:
        print(f"charging_sessions: {existing:,} already exist, skipping")
    else:
        needed = args.sessions - existing
        print(f"Generating {needed:,} sessions (batch 5000)...")
        BATCH = 5_000
        total = existing
        while total < args.sessions:
            sz    = min(BATCH, args.sessions - total)
            batch = gen_sessions(sz, stations, connectors, vehicles, users, tariffs)
            db["charging_sessions"].insert_many(batch, ordered=False)
            total += sz
            print(f"  {total:,}/{args.sessions:,}", end="\r", flush=True)
        print(f"\ncharging_sessions: {total:,} total")

    print("Running fault detection...")
    n = detect_faults(db)
    print(f"  faults inserted: {n}")
    print("Done.")
    client.close()


if __name__ == "__main__":
    main()
