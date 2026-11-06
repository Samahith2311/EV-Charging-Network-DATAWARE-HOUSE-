"""
Export the local database to JSON Lines and import it into another MongoDB (for example Atlas).
Python fallback for mongodump / mongorestore (see docs/deploy.md).

    python scripts/export_db.py --out dump                       # local DB -> dump/*.jsonl
    python scripts/export_db.py --import --in dump --uri-env ATLAS_URI [--drop]

Export writes one <collection>.jsonl (MongoDB Extended JSON, so ObjectId and dates survive) plus
_meta.json with validators and index definitions. Views and the time-series collection are skipped:
rebuild them after import with `python -m pipelines.views` (credentials come from the environment).

The import target is read from the environment variable named by --uri-env (default ATLAS_URI);
nothing is hard-coded. --drop is required to replace a collection that already exists.
"""
import os, sys, json, argparse
from bson import json_util
from pymongo import MongoClient
from dotenv import load_dotenv

load_dotenv()
BATCH = 5000
INDEX_OPTIONS = ("unique", "partialFilterExpression", "sparse", "expireAfterSeconds")


def export_db(db, out):
    os.makedirs(out, exist_ok=True)
    meta = {}
    for info in db.list_collections(filter={"type": "collection"}):
        name = info["name"]
        if name.startswith("system."):
            continue
        n = 0
        with open(os.path.join(out, f"{name}.jsonl"), "w", encoding="utf-8") as f:
            for doc in db[name].find():
                f.write(json_util.dumps(doc) + "\n")
                n += 1
        indexes = []
        for ix in db[name].list_indexes():
            if ix["name"] == "_id_":
                continue
            indexes.append({"name": ix["name"], "key": list(ix["key"].items()),
                            **{k: ix[k] for k in INDEX_OPTIONS if k in ix}})
        meta[name] = {"count": n, "validator": info.get("options", {}).get("validator"), "indexes": indexes}
        print(f"  exported {name}: {n} documents, {len(indexes)} indexes")
    with open(os.path.join(out, "_meta.json"), "w", encoding="utf-8") as f:
        json.dump(json.loads(json_util.dumps(meta)), f, indent=1)
    return meta


def import_db(db, src, drop=False):
    with open(os.path.join(src, "_meta.json"), encoding="utf-8") as f:
        meta = json_util.loads(f.read())
    existing = set(db.list_collection_names())
    clash = [n for n in meta if n in existing]
    if clash and not drop:
        sys.exit(f"target already has {clash}; re-run with --drop to replace them")
    for name, m in meta.items():
        if name in existing:
            db.drop_collection(name)
        db.create_collection(name, **({"validator": m["validator"]} if m.get("validator") else {}))
        batch, total = [], 0
        with open(os.path.join(src, f"{name}.jsonl"), encoding="utf-8") as f:
            for line in f:
                batch.append(json_util.loads(line))
                if len(batch) == BATCH:
                    db[name].insert_many(batch); total += len(batch); batch = []
        if batch:
            db[name].insert_many(batch); total += len(batch)
        for ix in m["indexes"]:
            opts = {k: ix[k] for k in ("name",) + INDEX_OPTIONS if k in ix}
            db[name].create_index([tuple(k) for k in ix["key"]], **opts)
        print(f"  imported {name}: {total}/{m['count']} documents, {len(m['indexes'])} indexes")
    return {n: db[n].count_documents({}) for n in meta}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="dump", help="export directory")
    ap.add_argument("--import", dest="do_import", action="store_true")
    ap.add_argument("--in", dest="src", default="dump", help="import directory")
    ap.add_argument("--uri-env", default="ATLAS_URI", help="env var holding the import target URI")
    ap.add_argument("--db", default=os.getenv("DB_NAME", "ev_charging_dw"))
    ap.add_argument("--drop", action="store_true")
    a = ap.parse_args()
    if a.do_import:
        uri = os.getenv(a.uri_env)
        if not uri:
            sys.exit(f"set the environment variable {a.uri_env} to the target connection string")
        import_db(MongoClient(uri)[a.db], a.src, a.drop)
    else:
        client = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"))
        export_db(client[a.db], a.out)


if __name__ == "__main__":
    main()
