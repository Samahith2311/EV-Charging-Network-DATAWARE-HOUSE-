# Convert local MongoDB to a single-node replica set (Windows)

Change Streams (the real "trigger" for fault detection) only work on a replica set.
A single-node replica set is enough. Your data is kept. Run these steps yourself;
the project never changes system settings.

## 1. Find the config file
Open **PowerShell as Administrator**:

```powershell
Get-CimInstance Win32_Service -Filter "Name='MongoDB'" | Select-Object Name, State, PathName
```

`PathName` shows `--config "<path>\mongod.cfg"`. Typical path:
`C:\Program Files\MongoDB\Server\<version>\bin\mongod.cfg`.

## 2. Back up and edit the config
```powershell
Copy-Item "<path>\mongod.cfg" "<path>\mongod.cfg.bak"
notepad "<path>\mongod.cfg"
```
Add this block (YAML: no tabs, two-space indent, no existing `replication:` key):

```yaml
replication:
  replSetName: rs0
```

## 3. Restart the service
```powershell
Restart-Service MongoDB
```

## 4. Initiate the replica set (once)
```powershell
mongosh --eval 'rs.initiate({_id:"rs0", members:[{_id:0, host:"localhost:27017"}]})'
```
Wait about 10 seconds, then check:
```powershell
mongosh --eval 'rs.status().members[0].stateStr'     # expect PRIMARY
```

## 5. Point the project at it
In `.env` (never commit this file):
```
MONGO_URI=mongodb://localhost:27017/?replicaSet=rs0
```
Check from the project folder:
```powershell
python -c "from pymongo import MongoClient; print(MongoClient('mongodb://localhost:27017/?replicaSet=rs0').admin.command('hello').get('setName'))"
```
Expected output: `rs0`.

## 6. Use it
```powershell
python scripts/demo_triggers.py             # now prints "mode: Change Stream (replica set)"
python scripts/demo_triggers.py --cleanup
```

## Fallback without a replica set
Nothing breaks on a standalone server. `pipelines.fault_detection.scan_and_detect(db)` and
`pipelines.active.insert_session(db, doc)` apply the same rule (`apply_fault_rule`) at the
application level. The difference: the Change Stream also reacts to inserts made by any other
client, while the fallback only reacts to inserts that go through the app.

## Undo
Restore `mongod.cfg.bak` (or delete the `replication:` block), `Restart-Service MongoDB`,
and set `MONGO_URI` back to `mongodb://localhost:27017`.
