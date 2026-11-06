# Deploy: MongoDB Atlas (free tier) + Streamlit Community Cloud

This guide prepares a deployment. Nothing here has been deployed. Only the Python export/import path
(`scripts/export_db.py`) was run and verified locally (16 of 16 collections imported identically).
The Atlas, Streamlit Cloud, `mongodump` and `mongorestore` steps below were **not executed**: the MongoDB
Database Tools are a separate download and are not installed on the development machine.

Size to expect: the local database is about 88 MB of data (24.5 MB stored, 18.5 MB of indexes) with
about 220,000 documents. Check the current limits of the Atlas free tier in the Atlas documentation.

## 1. Create the Atlas cluster
1. Sign in at https://cloud.mongodb.com and create a project, then **Create** a cluster on the **Free** tier.
2. **Database Access** -> add a database user with a strong password and the built-in role `readWrite`
   on `ev_charging_dw` only. (The dashboard buttons "Run Fault Detection Scan" and "Refresh analytics" write
   to the database; a read-only user makes them fail but is safer.)
3. **Network Access** -> Streamlit Community Cloud has no fixed IP addresses, so it needs an allowlist entry of
   `0.0.0.0/0`. That opens the cluster to the internet; the strong password and the least-privilege user are
   your protection. Do not use an admin user for the app.
4. **Connect -> Drivers** -> copy the `mongodb+srv://...` connection string and put your user and password in it.
   Keep it out of Git.

## 2. Load the data into Atlas
Set the target connection string in an environment variable (Windows PowerShell, current window only):
```powershell
$env:ATLAS_URI = "mongodb+srv://<db_user>:<db_password>@<cluster>.mongodb.net/"
```

### Option A: mongodump / mongorestore (install the MongoDB Database Tools first)
```powershell
mongodump --uri="mongodb://localhost:27017" --db=ev_charging_dw --out=dump_bson `
  --excludeCollection=charging_sessions_ts --excludeCollection=v_monthly_revenue
mongorestore --uri="$env:ATLAS_URI" --nsInclude="ev_charging_dw.*" dump_bson
```
If your local server is a replica set, use your local `MONGO_URI` (with `?replicaSet=rs0`) in `--uri`.

### Option B: Python fallback (verified)
```powershell
python scripts/export_db.py --out dump                                 # local -> dump/*.jsonl (about 100 MB)
python scripts/export_db.py --import --in dump --uri-env ATLAS_URI     # dump -> Atlas (add --drop to replace)
```
It keeps validators and indexes (including the unique partial open-fault index) and refuses to overwrite an
existing collection without `--drop`. `dump/` and `dump_bson/` are in `.gitignore`.

### After either option: rebuild the time-series collection and the on-demand view
These are skipped by the export on purpose. Point the project at Atlas for one command:
```powershell
$env:MONGO_URI = $env:ATLAS_URI
python -m pipelines.views
Remove-Item Env:MONGO_URI
```

## 3. Deploy the dashboard on Streamlit Community Cloud
1. Push the repository to GitHub (the real `secrets.toml` and `.env` are ignored).
2. https://share.streamlit.io -> **Create app** -> choose the repository and the branch.
3. **Main file path**: the repository root contains parent folders, so use the full path, for example
   `ADBMS MINI PROJECT/ev-charging-dwh/app/dashboard.py`.
4. Dependencies come from `app/requirements.txt` (next to the entry file; it includes `pymongo[srv]`,
   needed for `mongodb+srv://` URIs).
5. **Advanced settings -> Secrets**: paste the two keys from `.streamlit/secrets.toml.example` with your real
   values:
   ```toml
   MONGO_URI = "mongodb+srv://<db_user>:<db_password>@<cluster>.mongodb.net/?retryWrites=true&w=majority"
   DB_NAME = "ev_charging_dw"
   ```
6. Deploy. The app reads `MONGO_URI` from `st.secrets` first and falls back to the environment / `.env`.
   A connection failure shows only the error type, never the connection string.

Local test of the secrets path: copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml`, fill it in
and run `streamlit run app/dashboard.py`.

## 4. Change Streams on Atlas
Atlas clusters are replica sets, so Change Streams are available (confirm the limits of your tier in the Atlas
documentation). Streamlit Cloud only runs while a page is open, so it cannot host a trigger. Run the monitor
as a separate always-on process on any machine, pointed at Atlas:
```powershell
$env:MONGO_URI = $env:ATLAS_URI
python -m pipelines.fault_detection        # blocks; Ctrl+C to stop
```
It applies the same fault rule as `services/session_service.insert_session`. The same command on a local
standalone server exits with a message and points to the fallback scan.
Run `python scripts/simulate_live.py` against Atlas the same way to feed the dashboard's Live Monitor page.

## 5. Security checklist
- Never commit `.env`, `.streamlit/secrets.toml` or a connection string. If one leaks, rotate the Atlas user's
  password immediately.
- Use a dedicated database user limited to `ev_charging_dw`.
- `0.0.0.0/0` in the Atlas allowlist is required for Streamlit Cloud; review it and remove it when you stop
  using the deployment.
