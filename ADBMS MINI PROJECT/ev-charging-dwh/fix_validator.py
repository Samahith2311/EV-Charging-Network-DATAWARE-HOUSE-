import os
from pymongo import MongoClient
from dotenv import load_dotenv
load_dotenv()
client = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"))
db = client[os.getenv("DB_NAME", "ev_charging_dw")]
db.command("collMod", "vehicles", validator={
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
})
print("vehicles validator patched: minimum battery_kwh=1")
client.close()
