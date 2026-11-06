"""
Create all MongoDB collections with JSON Schema validators and indexes.
Run once: python -m db.schema  (idempotent — skips existing collections)
"""
import os
from pymongo import MongoClient, GEOSPHERE, ASCENDING, DESCENDING
from pymongo.errors import CollectionInvalid
from dotenv import load_dotenv

load_dotenv()

VALIDATORS = {
    "stations": {
        "$jsonSchema": {
            "bsonType": "object",
            "required": ["name", "city", "state", "location", "status", "valid_from"],
            "properties": {
                "name":       {"bsonType": "string"},
                "city":       {"bsonType": "string"},
                "state":      {"bsonType": "string"},
                "location":   {"bsonType": "object",
                               "required": ["type", "coordinates"],
                               "properties": {
                                   "type":        {"enum": ["Point"]},
                                   "coordinates": {"bsonType": "array", "minItems": 2, "maxItems": 2}
                               }},
                "status":     {"enum": ["active", "inactive", "maintenance"]},
                "valid_from": {"bsonType": "date"},
                "valid_to":   {"bsonType": ["date", "null"]},
                "source":     {"bsonType": ["string", "null"]},
            }
        }
    },
    "connectors": {
        "$jsonSchema": {
            "bsonType": "object",
            "required": ["station_id", "type", "power_kw", "status"],
            "properties": {
                "station_id": {"bsonType": "objectId"},
                "type":       {"enum": ["AC_Type2", "DC_CCS2", "DC_CHAdeMO", "Bharat_AC001", "Bharat_DC001"]},
                "power_kw":   {"bsonType": "number", "minimum": 1},
                "status":     {"enum": ["available", "occupied", "faulted", "offline"]},
            }
        }
    },
    "vehicles": {
        "$jsonSchema": {
            "bsonType": "object",
            "required": ["make", "model", "connector_type", "battery_kwh"],
            "properties": {
                "make":           {"bsonType": "string"},
                "model":          {"bsonType": "string"},
                "connector_type": {"bsonType": "string"},
                "battery_kwh":    {"bsonType": "number", "minimum": 1},
            }
        }
    },
    "users": {
        "$jsonSchema": {
            "bsonType": "object",
            "required": ["name", "city", "user_type"],
            "properties": {
                "name":      {"bsonType": "string"},
                "city":      {"bsonType": "string"},
                "user_type": {"enum": ["individual", "fleet", "commercial"]},
            }
        }
    },
    "tariffs": {
        "$jsonSchema": {
            "bsonType": "object",
            "required": ["name", "rate_per_kwh", "valid_from"],
            "properties": {
                "name":          {"bsonType": "string"},
                "rate_per_kwh":  {"bsonType": "number", "minimum": 0},
                "peak_rate":     {"bsonType": ["number", "null"]},
                "offpeak_rate":  {"bsonType": ["number", "null"]},
                "valid_from":    {"bsonType": "date"},
                "valid_to":      {"bsonType": ["date", "null"]},
            }
        }
    },
    "charging_sessions": {
        "$jsonSchema": {
            "bsonType": "object",
            "required": ["station_id", "connector_id", "vehicle_id", "user_id",
                         "start_time", "status", "location"],
            "properties": {
                "station_id":   {"bsonType": "objectId"},
                "connector_id": {"bsonType": "objectId"},
                "vehicle_id":   {"bsonType": "objectId"},
                "user_id":      {"bsonType": "objectId"},
                "tariff_id":    {"bsonType": ["objectId", "null"]},
                "start_time":   {"bsonType": "date"},
                "end_time":     {"bsonType": ["date", "null"]},
                "energy_kwh":   {"bsonType": ["number", "null"]},
                "cost_inr":     {"bsonType": ["number", "null"]},
                "duration_min": {"bsonType": ["number", "null"]},
                "status":       {"enum": ["completed", "failed", "interrupted", "in_progress"]},
                "location":     {"bsonType": "object"},
                # denormalized for OLAP without $lookup
                "station_city":   {"bsonType": ["string", "null"]},
                "connector_type": {"bsonType": ["string", "null"]},
                "tariff_rate":    {"bsonType": ["number", "null"]},
            }
        }
    },
    "charger_faults": {
        "$jsonSchema": {
            "bsonType": "object",
            "required": ["connector_id", "station_id", "detected_at", "fault_type"],
            "properties": {
                "connector_id": {"bsonType": "objectId"},
                "station_id":   {"bsonType": "objectId"},
                "detected_at":  {"bsonType": "date"},
                "fault_type":   {"enum": ["repeated_failure", "interrupted", "offline"]},
                "resolved_at":  {"bsonType": ["date", "null"]},
                "resolved":     {"bsonType": "bool"},
            }
        }
    },
    "station_status_history": {
        "$jsonSchema": {
            "bsonType": "object",
            "required": ["station_id", "status", "valid_from"],
            "properties": {
                "station_id": {"bsonType": "objectId"},
                "status":     {"enum": ["active", "inactive", "maintenance"]},
                "valid_from": {"bsonType": "date"},
                "valid_to":   {"bsonType": ["date", "null"]},
                "reason":     {"bsonType": ["string", "null"]},
            }
        }
    },
    "analytics_summary": {},  # $merge target — no strict validator
}

INDEXES = {
    "stations": [
        ([("location", GEOSPHERE)], {}),
        ([("city", ASCENDING), ("status", ASCENDING)], {}),
    ],
    "connectors": [
        ([("station_id", ASCENDING), ("status", ASCENDING)], {}),
    ],
    "charging_sessions": [
        ([("start_time", ASCENDING)], {}),
        ([("station_id", ASCENDING), ("start_time", ASCENDING)], {}),
        ([("connector_id", ASCENDING), ("status", ASCENDING)],
         {"partialFilterExpression": {"status": {"$in": ["failed", "interrupted"]}}}),
        ([("location", GEOSPHERE)], {}),
        ([("user_id", ASCENDING)], {}),
        # single-field indexes on the other foreign keys
        ([("connector_id", ASCENDING)], {}),
        ([("vehicle_id", ASCENDING)], {}),
        ([("tariff_id", ASCENDING)], {}),
        # partial index on the non-completed minority (fault / in-flight lookups)
        ([("start_time", ASCENDING)],
         {"name": "start_time_noncompleted",
          "partialFilterExpression": {"status": {"$in": ["failed", "interrupted", "in_progress"]}}}),
        # low-cardinality bitmap-style filters (see docs/bitmap_note.md)
        ([("status", ASCENDING), ("start_time", ASCENDING)], {}),
        ([("station_city", ASCENDING), ("connector_type", ASCENDING)], {}),
    ],
    "charger_faults": [
        ([("connector_id", ASCENDING), ("detected_at", DESCENDING)], {}),
        ([("resolved", ASCENDING)], {}),
        # at most one OPEN fault per connector: makes the fault trigger race-safe
        ([("connector_id", ASCENDING)],
         {"unique": True, "partialFilterExpression": {"resolved": False}}),
    ],
    "station_status_history": [
        ([("station_id", ASCENDING), ("valid_from", DESCENDING)], {}),
    ],
    "analytics_summary": [
        ([("period", ASCENDING), ("station_id", ASCENDING)], {}),
    ],
}


def create_schema(db):
    for name, validator in VALIDATORS.items():
        try:
            opts = {"validator": validator} if validator else {}
            db.create_collection(name, **opts)
            print(f"  created: {name}")
        except CollectionInvalid:
            print(f"  exists:  {name}")

    for coll_name, idx_list in INDEXES.items():
        coll = db[coll_name]
        for keys, kwargs in idx_list:
            coll.create_index(keys, **kwargs)
    print("  indexes: done")


if __name__ == "__main__":
    client = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"))
    db = client[os.getenv("DB_NAME", "ev_charging_dw")]
    print(f"Target DB: {db.name}")
    create_schema(db)
    print("Schema ready.")
    client.close()
