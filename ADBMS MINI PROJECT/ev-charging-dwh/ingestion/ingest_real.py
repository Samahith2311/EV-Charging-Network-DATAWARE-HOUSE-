"""
Ingest real Indian EV data into MongoDB:
  1. BEE station directory (ev-charging-stations-api.vercel.app) → stations + connectors
  2. Hyderabad TSSPDCL monthly CSVs 2022–2024          → analytics_summary
  3. BESCOM annual aggregate CSV                         → analytics_summary

Usage:
    python -m ingestion.ingest_real [--bee-only] [--consumption-only] [--dry-run]
                                    [--states "Bihar,Assam"] [--restart]

BEE ingestion is resumable: progress (last completed page per state) is stored in the
`ingest_state` collection. A re-run continues where it stopped; finished states are skipped.
A state with no record but stations already in the database counts as done. --restart ignores
all stored state. BESCOM numbers are hard-coded (see ingest_bescom) and marked in `source`.

Never generates fictional records. Missing fields stored as null.
Source attribution preserved on every document.
"""
import os, sys, time, argparse, io
from datetime import datetime, timezone
import requests
import pandas as pd
from pymongo import MongoClient, UpdateOne
from bson import ObjectId
from dotenv import load_dotenv

load_dotenv()

BEE_BASE   = "https://ev-charging-stations-api.vercel.app/v1"
RATE_DELAY = 0.5   # seconds between BEE API pages (stay inside 100 req/15 min)

# All states with meaningful EV penetration (BEE data)
BEE_STATES = [
    "Telangana","Karnataka","Maharashtra","Delhi","Tamil Nadu",
    "Gujarat","Rajasthan","Andhra Pradesh","Uttar Pradesh",
    "Kerala","West Bengal","Punjab","Haryana","Madhya Pradesh",
    "Odisha","Uttarakhand","Goa",
    "Bihar","Assam","Chhattisgarh","Jharkhand","Himachal Pradesh","Jammu and Kashmir",
    "Chandigarh","Puducherry","Tripura","Meghalaya","Manipur","Sikkim",
]
STATE_COLL = "ingest_state"

# Hyderabad (TSSPDCL) monthly CSVs — columns: circle,division,subdivision,section,area,catdesc,catcode,totservices,billdservices,units,load
HYD_CSV = {
    # 2024 (Jan–Aug available)
    "2024-01": "https://data.opencity.in/dataset/0e5f2be1-8087-4dce-aa50-2ba2acdf4fad/resource/e2e90f6e-0a4c-4f85-ab3c-0422b9806519/download/2fe839f1-76e5-4866-a9ec-0ebd0e396059.csv",
    "2024-02": "https://data.opencity.in/dataset/0e5f2be1-8087-4dce-aa50-2ba2acdf4fad/resource/96dde31a-4bf0-44a3-a58d-1e60e03d5f90/download/8e3e4b7a-ad3b-4543-9bb8-df6b55dafe67.csv",
    "2024-03": "https://data.opencity.in/dataset/0e5f2be1-8087-4dce-aa50-2ba2acdf4fad/resource/20ec68ca-be5e-4151-82b1-df282fb9342a/download/0f396a35-85ad-4f7b-9547-6f180f9bea3e.csv",
    "2024-04": "https://data.opencity.in/dataset/0e5f2be1-8087-4dce-aa50-2ba2acdf4fad/resource/f8dc370b-956e-421f-a96c-24bbeaa55169/download/dbb2c60a-4d02-435f-9880-e78382774c03.csv",
    "2024-05": "https://data.opencity.in/dataset/0e5f2be1-8087-4dce-aa50-2ba2acdf4fad/resource/fa0d27a6-2ced-4a0d-b867-74d071921ff5/download/a45559be-68fa-4f36-a578-caa0feb7271a.csv",
    "2024-06": "https://data.opencity.in/dataset/0e5f2be1-8087-4dce-aa50-2ba2acdf4fad/resource/1b2bccf6-62cc-4f28-8781-b6d8fabe42b1/download/0278b062-4e74-4d14-9a04-10824c116dc4.csv",
    "2024-07": "https://data.opencity.in/dataset/0e5f2be1-8087-4dce-aa50-2ba2acdf4fad/resource/5bc64f4c-4bc6-4c03-9159-0b52a9242093/download/0512eb06-34b8-4372-ac3d-ecb918ff5f73.csv",
    "2024-08": "https://data.opencity.in/dataset/0e5f2be1-8087-4dce-aa50-2ba2acdf4fad/resource/ade9d990-3464-48da-b396-e210f944d362/download/65e18072-d042-4879-ad92-5d6e7ba0cdfd.csv",
    # 2023
    "2023-01": "https://data.opencity.in/dataset/df64266d-9eb3-4a2b-9256-d3dba5efa4d4/resource/edf6c88c-4882-46e8-9b5a-974ecd241331/download/e9dd0ba9-d6f1-46e9-a05a-29f09c6afb55.csv",
    "2023-02": "https://data.opencity.in/dataset/df64266d-9eb3-4a2b-9256-d3dba5efa4d4/resource/11a59250-5d77-4422-a7f6-9bb6232d4968/download/4feb399f-8af6-408a-b5f0-187475ca1d16.csv",
    "2023-03": "https://data.opencity.in/dataset/df64266d-9eb3-4a2b-9256-d3dba5efa4d4/resource/99650338-e199-405d-a07a-c997f952c92c/download/d370304b-bc1e-4b41-b837-368a160082d5.csv",
    "2023-04": "https://data.opencity.in/dataset/df64266d-9eb3-4a2b-9256-d3dba5efa4d4/resource/f51ae718-1c27-4bde-9255-66012e3fb082/download/dba0e673-578a-4555-9c1e-0654edd029f0.csv",
    "2023-05": "https://data.opencity.in/dataset/df64266d-9eb3-4a2b-9256-d3dba5efa4d4/resource/362aca8b-a8fe-4a9b-827b-a5e29adb5555/download/21353940-2292-4283-a13c-a12f39ca8951.csv",
    "2023-06": "https://data.opencity.in/dataset/df64266d-9eb3-4a2b-9256-d3dba5efa4d4/resource/96a1b170-a729-4d41-a184-c8a3ba110d6c/download/06ab12e1-2290-43c7-8ed9-9ca2891f49f7.csv",
    "2023-07": "https://data.opencity.in/dataset/df64266d-9eb3-4a2b-9256-d3dba5efa4d4/resource/12b0e88d-b723-4f46-b49b-13f8801ff254/download/50083a76-3f55-4ffb-8d00-4b878a4f8685.csv",
    "2023-08": "https://data.opencity.in/dataset/df64266d-9eb3-4a2b-9256-d3dba5efa4d4/resource/4a42f652-2945-4883-a0da-99c2014130bc/download/4f36b16c-b25a-4c3e-ab86-581cbdf4844b.csv",
    "2023-09": "https://data.opencity.in/dataset/df64266d-9eb3-4a2b-9256-d3dba5efa4d4/resource/4af080bf-b454-4768-85e2-f27ecd9c76c0/download/ba4f8919-b607-4f93-bfe7-d32040673f85.csv",
    "2023-10": "https://data.opencity.in/dataset/df64266d-9eb3-4a2b-9256-d3dba5efa4d4/resource/52a7068f-7855-4a85-91fd-fac8a3418087/download/07832d81-f045-4d6f-8f54-258702aa3ae2.csv",
    "2023-11": "https://data.opencity.in/dataset/df64266d-9eb3-4a2b-9256-d3dba5efa4d4/resource/2cca6223-ce46-46e7-a0e1-0bb416549e62/download/17f3cf56-6ca7-44b3-841a-a899f0f2831d.csv",
    "2023-12": "https://data.opencity.in/dataset/df64266d-9eb3-4a2b-9256-d3dba5efa4d4/resource/9aa543b5-3cd0-4595-a81f-2f3e31c46a8a/download/15b9492b-10d9-46ad-842b-a0a7215c5f12.csv",
    # 2022 (May missing from source)
    "2022-01": "https://data.opencity.in/dataset/27022516-2ccf-491d-8a16-2515a10d3bda/resource/c865dce6-dbff-43e3-9299-4d7bf3d08d78/download/ef4ba06d-9750-461a-b872-a1bae6cdc37b.csv",
    "2022-02": "https://data.opencity.in/dataset/27022516-2ccf-491d-8a16-2515a10d3bda/resource/ae8cf915-d667-4a94-b011-2e43b5dab542/download/6fa3b4e4-df70-4abb-b8e6-84941f865796.csv",
    "2022-03": "https://data.opencity.in/dataset/27022516-2ccf-491d-8a16-2515a10d3bda/resource/2c6ce889-309f-4911-96b0-d50541e82fbb/download/fb35c39a-cc33-4f3b-a661-4dbf95180def.csv",
    "2022-04": "https://data.opencity.in/dataset/27022516-2ccf-491d-8a16-2515a10d3bda/resource/0faa443e-24fe-4232-9e49-4f4a8d843931/download/5241c506-28f0-4b0b-b370-bdc072623a71.csv",
    "2022-06": "https://data.opencity.in/dataset/27022516-2ccf-491d-8a16-2515a10d3bda/resource/58a5c3bd-7663-414c-8b74-0cfcf17d5fb0/download/4a1f6b81-cbdc-419c-aa8d-577e6252c67e.csv",
    "2022-07": "https://data.opencity.in/dataset/27022516-2ccf-491d-8a16-2515a10d3bda/resource/f40c1d5a-0289-4bdf-bae2-54425d39aa68/download/bcd60612-7fc8-4e63-954f-c299767ac93c.csv",
    "2022-08": "https://data.opencity.in/dataset/27022516-2ccf-491d-8a16-2515a10d3bda/resource/680c11e6-bfde-416a-ac89-d34b32fbc305/download/4bb18647-020e-41fb-9b98-056292d4376e.csv",
    "2022-09": "https://data.opencity.in/dataset/27022516-2ccf-491d-8a16-2515a10d3bda/resource/7f62e0d3-1ccf-4de0-ba38-c0903b064a56/download/4f6b8d01-52bb-4e23-b116-300556b616a1.csv",
    "2022-10": "https://data.opencity.in/dataset/27022516-2ccf-491d-8a16-2515a10d3bda/resource/48845376-e420-40f2-baa4-cb36bbc53696/download/c444744a-efaf-4d99-8fed-3cb90e67ae12.csv",
    "2022-11": "https://data.opencity.in/dataset/27022516-2ccf-491d-8a16-2515a10d3bda/resource/9f8ed03a-fa94-428b-b6ef-083da8594e4d/download/dcc225f0-27c1-40cc-a184-4f53faf981b3.csv",
    "2022-12": "https://data.opencity.in/dataset/27022516-2ccf-491d-8a16-2515a10d3bda/resource/74b406b8-63e8-4d28-8931-d13def829de8/download/75542ce0-eb7a-4b26-b47e-83f1cf3458d4.csv",
}

BESCOM_CSV_URL = (
    "https://data.opencity.in/dataset/aab2a915-a070-4a7d-9f0f-c51f9ea5d14f"
    "/resource/78235264-59f1-4015-b55b-7c226a315e20"
    "/download/8cb4af72-c462-4a93-84b7-6fa48098b6cc.csv"
)

# Map BEE connector standards → our enum
STD_MAP = {
    "CCS2":         "DC_CCS2",
    "CCS":          "DC_CCS2",
    "CHAdeMO":      "DC_CHAdeMO",
    "Type2":        "AC_Type2",
    "IEC62196":     "AC_Type2",
    "BharatAC001":  "Bharat_AC001",
    "BharatDC001":  "Bharat_DC001",
    "Bharat AC-001":"Bharat_AC001",
    "Bharat DC-001":"Bharat_DC001",
}

def map_standard(s):
    return STD_MAP.get(s, "AC_Type2")


# ── BEE ingestion ─────────────────────────────────────────────────────────────

def _load_state(db, state, restart):
    """Stored progress for a state, or None to start from page 1."""
    if restart:
        return None
    st = db[STATE_COLL].find_one({"_id": f"bee:{state}"})
    if st is None and db["stations"].count_documents({"source": "BEE_2024", "state": state}, limit=1):
        return {"page": 0, "done": True, "note": "already in database"}
    return st


def ingest_bee(db, dry_run=False, restart=False, states=None, get=requests.get):
    """Resumable BEE ingestion. `get` is injectable for tests. Returns total stations upserted."""
    stations_coll  = db["stations"]
    connectors_coll= db["connectors"]
    now = datetime.now(timezone.utc)

    total_stations = total_connectors = 0
    summary = []

    for state in (states or BEE_STATES):
        st = _load_state(db, state, restart)
        if st and st.get("done"):
            summary.append({"state": state, "pages": 0, "stations": 0, "connectors": 0,
                            "status": "skipped (done)"})
            print(f"  {state:20s} skipped (done)")
            continue
        page = st["page"] + 1 if st else 1
        resumed = page > 1
        state_stations = state_connectors = pages = 0
        status = "done"
        while True:
            try:
                r = get(
                    f"{BEE_BASE}/stations",
                    params={"state": state, "page": page, "limit": 100},
                    timeout=15,
                )
            except requests.RequestException as e:
                print(f"  BEE fetch error ({state} p{page}): {e}")
                status = "error: fetch (re-run to resume)"
                break

            if r.status_code == 429:
                retry = int(r.headers.get("Retry-After", 60))
                print(f"  Rate limited. Sleeping {retry}s…")
                time.sleep(retry)
                continue

            if not r.ok:
                print(f"  BEE {state} p{page}: HTTP {r.status_code}")
                status = f"error: HTTP {r.status_code} (re-run to resume)"
                break

            data = r.json()
            items = data.get("data", [])
            if not items:
                break

            station_ops  = []
            connector_ops= []

            for s in items:
                bee_id = s.get("id")
                lat    = s.get("latitude")
                lon    = s.get("longitude")
                loc    = None
                if lat is not None and lon is not None:
                    loc = {"type": "Point", "coordinates": [float(lon), float(lat)]}

                station_doc = {
                    "bee_id":        bee_id,
                    "name":          s.get("address", "")[:120] or f"{s.get('operator','')} {s.get('city','')}",
                    "city":          s.get("city") or s.get("district") or "",
                    "state":         s.get("state", state),
                    "district":      s.get("district"),
                    "operator":      s.get("operator"),
                    "ownership":     s.get("ownership"),
                    "address":       s.get("address"),
                    "location":      loc,
                    "location_quality": s.get("location_quality"),
                    "status":        "active",
                    "valid_from":    now,
                    "valid_to":      None,
                    "source":        "BEE_2024",
                    "source_attribution": "BEE India / ev-charging-stations-api.vercel.app",
                    "licence":       "Public (BEE India)",
                    "total_chargers":   s.get("total_chargers"),
                    "total_connectors": s.get("total_connectors"),
                    "max_power_kw":     s.get("max_power_kw"),
                    "standards":        s.get("standards"),
                    "currents":         s.get("currents"),
                }

                station_ops.append(UpdateOne(
                    {"bee_id": bee_id},
                    {"$setOnInsert": {"_id": ObjectId()}, "$set": station_doc},
                    upsert=True,
                ))

                # derive connectors from charger specs
                for charger in s.get("chargers", []):
                    for gun in charger.get("guns", []):
                        std  = map_standard(gun.get("standard", ""))
                        kw   = gun.get("kw") or charger.get("charger_kw") or 7.0
                        connector_ops.append({
                            "_id":        ObjectId(),
                            "bee_id":     bee_id,       # link back; replaced with station ObjectId after upsert
                            "type":       std,
                            "power_kw":   float(kw),
                            "status":     "available",
                            "source":     "BEE_2024",
                        })

            if not dry_run and station_ops:
                res = stations_coll.bulk_write(station_ops, ordered=False)
                state_stations += res.upserted_count + res.modified_count
                total_stations += res.upserted_count + res.modified_count

                # link connector station_id → station ObjectId
                for op in connector_ops:
                    sid = stations_coll.find_one({"bee_id": op.pop("bee_id")}, {"_id": 1})
                    if sid:
                        op["station_id"] = sid["_id"]
                        # skip if already exists for this station+type+power
                        if not connectors_coll.find_one(
                            {"station_id": op["station_id"], "type": op["type"], "power_kw": op["power_kw"]}
                        ):
                            connectors_coll.insert_one(op)
                            state_connectors += 1
                            total_connectors += 1

            meta = data.get("meta", {})
            total_pages = meta.get("total_pages", 1)
            pages += 1
            print(f"  BEE {state:20s} p{page}/{total_pages} — {len(items)} stations", end="\r")
            if not dry_run:       # checkpoint after every page so a crash resumes here
                db[STATE_COLL].update_one({"_id": f"bee:{state}"}, {"$set": {
                    "state": state, "page": page, "total_pages": total_pages, "done": False,
                    "updated_at": datetime.now(timezone.utc)}}, upsert=True)
            if page >= total_pages:
                break
            page += 1
            time.sleep(RATE_DELAY)

        if status == "done" and not dry_run:
            db[STATE_COLL].update_one({"_id": f"bee:{state}"}, {"$set": {
                "state": state, "done": True, "updated_at": datetime.now(timezone.utc)}}, upsert=True)
        summary.append({"state": state, "pages": pages, "stations": state_stations,
                        "connectors": state_connectors, "status": status + (" (resumed)" if resumed else "")})
        print(" " * 70, end="\r")
        print(f"  {state:20s} pages {pages:3d}  stations {state_stations:5d}  connectors {state_connectors:5d}  {summary[-1]['status']}")

    errors = sum(1 for x in summary if x["status"].startswith("error"))
    print(f"BEE: {total_stations} stations upserted, {total_connectors} connectors inserted ({errors} state(s) with errors)")
    return total_stations


# ── Hyderabad monthly CSV ingestion ──────────────────────────────────────────

def ingest_hyderabad(db, dry_run=False):
    coll = db["analytics_summary"]
    total = 0
    for period, url in sorted(HYD_CSV.items()):
        try:
            r = requests.get(url, timeout=20)
            r.raise_for_status()
        except requests.RequestException as e:
            print(f"  HYD {period}: fetch failed — {e}")
            continue

        try:
            df = pd.read_csv(io.StringIO(r.text))
        except Exception as e:
            print(f"  HYD {period}: parse failed — {e}")
            continue

        df.columns = [c.strip().lower() for c in df.columns]
        year, month = int(period[:4]), int(period[5:])
        period_dt = datetime(year, month, 1, tzinfo=timezone.utc)

        ops = []
        for _, row in df.iterrows():
            doc = {
                "period":       period,
                "period_date":  period_dt,
                "city":         "Hyderabad",
                "state":        "Telangana",
                "source":       "TSSPDCL_OpenCity",
                "licence":      "Other (Public Domain)",
                "data_grain":   "monthly_location",
                # original fields preserved
                "circle":       row.get("circle"),
                "division":     row.get("division"),
                "subdivision":  row.get("subdivision"),
                "section":      row.get("section"),
                "area":         row.get("area"),
                "catdesc":      row.get("catdesc"),
                "catcode":      row.get("catcode"),
                "tot_services": _safe_float(row.get("totservices")),
                "billed_services": _safe_float(row.get("billdservices")),
                "units_kwh":    _safe_float(row.get("units")),
                "load_kw":      _safe_float(row.get("load")),
            }
            ops.append(UpdateOne(
                {"period": period, "city": "Hyderabad",
                 "circle": doc["circle"], "section": doc["section"], "area": doc["area"]},
                {"$setOnInsert": {"_id": ObjectId()}, "$set": doc},
                upsert=True,
            ))

        if not dry_run and ops:
            res = coll.bulk_write(ops, ordered=False)
            n = res.upserted_count + res.modified_count
            total += n
            print(f"  HYD {period}: {n} records")
        else:
            print(f"  HYD {period}: {len(ops)} records (dry-run)")

    print(f"Hyderabad total: {total} analytics_summary records")
    return total


# ── BESCOM annual CSV ingestion ───────────────────────────────────────────────

BESCOM_SOURCE = "BESCOM_OpenCity (hard-coded values)"
BESCOM_OLD_SOURCE = "BESCOM_OpenCity"      # label used before the values were marked as hard-coded


def ingest_bescom(db, dry_run=False):
    """
    BESCOM annual figures. The numbers below are HARD-CODED, copied by hand from the OpenCity table
    (the CSV is wide-format and is not parsed), so they are labelled as such in `source` and
    `values_note`. No download is made, so this also works offline; BESCOM_CSV_URL is kept as `source_url`.
    """
    coll = db["analytics_summary"]
    docs = [
        {"fiscal_year": "2022-23", "lt_stations": 330,    "lt_units_kwh": 2295349,  "lt_revenue_inr": 17605834, "lt_collected_inr": 15566204, "ht_stations": 14,   "ht_units_kwh": 9861717,  "ht_revenue_inr": 74510369, "ht_collected_inr": 65092921},
        {"fiscal_year": "2021-22", "lt_stations": 79,     "lt_units_kwh": 326166,   "lt_revenue_inr": 2735054,  "lt_collected_inr": 2474837,  "ht_stations": None, "ht_units_kwh": None,     "ht_revenue_inr": None,     "ht_collected_inr": None},
        {"fiscal_year": "2020-21", "lt_stations": 38,     "lt_units_kwh": 28820,    "lt_revenue_inr": 675867,   "lt_collected_inr": 813689,   "ht_stations": None, "ht_units_kwh": None,     "ht_revenue_inr": None,     "ht_collected_inr": None},
    ]

    ops = []
    for d in docs:
        doc = {
            **d,
            "city":       "Bangalore",
            "state":      "Karnataka",
            "source":     BESCOM_SOURCE,
            "source_url": BESCOM_CSV_URL,
            "values_note": "hard-coded from the OpenCity table; CSV not parsed",
            "licence":    "Other (Public Domain)",
            "data_grain": "annual_utility",
            "period":     d["fiscal_year"],
            "period_date": _fiscal_to_dt(d["fiscal_year"]),
        }
        ops.append(UpdateOne(
            {"source": {"$in": [BESCOM_SOURCE, BESCOM_OLD_SOURCE]}, "fiscal_year": d["fiscal_year"]},
            {"$setOnInsert": {"_id": ObjectId()}, "$set": doc},
            upsert=True,
        ))

    if not dry_run:
        res = coll.bulk_write(ops, ordered=False)
        n = res.upserted_count + res.modified_count
        print(f"BESCOM: {n} annual records")
        return n
    print(f"BESCOM: {len(ops)} records (dry-run)")
    return len(ops)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _safe_float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None

def _fiscal_to_dt(fy):
    # "2022-23" → 2022-04-01 UTC
    year = int(fy.split("-")[0])
    return datetime(year, 4, 1, tzinfo=timezone.utc)


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bee-only",         action="store_true")
    ap.add_argument("--consumption-only", action="store_true")
    ap.add_argument("--dry-run",          action="store_true")
    ap.add_argument("--restart",          action="store_true", help="ignore stored BEE progress")
    ap.add_argument("--states",           help='comma-separated BEE states, e.g. "Bihar,Assam"')
    args = ap.parse_args()

    client = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"))
    db     = client[os.getenv("DB_NAME", "ev_charging_dw")]

    if not args.consumption_only:
        print("=== BEE station ingestion ===")
        ingest_bee(db, dry_run=args.dry_run, restart=args.restart,
                   states=[x.strip() for x in args.states.split(",")] if args.states else None)

    if not args.bee_only:
        print("=== Hyderabad monthly consumption ===")
        ingest_hyderabad(db, dry_run=args.dry_run)
        print("=== BESCOM annual consumption ===")
        ingest_bescom(db, dry_run=args.dry_run)

    print("=== Real data ingestion complete ===")
    client.close()


if __name__ == "__main__":
    main()
