# Deploy: MongoDB Atlas (free tier) + Streamlit Community Cloud

**Live demo:** https://ev-charging-dataware-1.streamlit.app/

This guide prepares a deployment. The Atlas and Streamlit Cloud steps below have **not** been run (they need
your accounts). What was run and verified locally:
- the Python export/import path (`scripts/export_db.py`), into a separate MongoDB with authentication
  turned on, using a `readWrite` import user;
- the dashboard started the way Streamlit Cloud starts it: from the **repository root**, in a fresh virtual
  environment with **only** the deploy `requirements.txt` installed, against a **standalone** MongoDB (no replica set,
  so no Change Streams), with a **read-only** user, **no** time-series collection and `DEMO_MODE` on and off.
  All 11 pages load; the write buttons are disabled (demo mode) or show the read-only message (demo mode off).

`mongodump` / `mongorestore` were not run: the MongoDB Database Tools are not installed on the development machine.

Size to expect: the local database is about 88 MB of data (24.5 MB stored, 18.5 MB of indexes) with
about 220,000 documents. Check the current limits of the Atlas free tier in the Atlas documentation.

## 1. Create the Atlas cluster
1. Sign in at https://cloud.mongodb.com and create a project, then **Create** a cluster on the **Free** tier.
2. **Database Access** -> add **two** database users, each with a strong password:
   - `ev_import`: built-in role `readWrite` on `ev_charging_dw` only. Use it **only** from your own machine:
     loading the data (step 2), rebuilding views, the Change Stream monitor and the live simulator (step 4).
     Never put it in Streamlit secrets.
   - `ev_app`: built-in role `read` on `ev_charging_dw` only. This is the user in the dashboard's
     `MONGO_URI`. Even if someone found a way around the dashboard, this user cannot change data.
   (Atlas UI: Database Access -> Add New Database User -> Built-in Role / Specific Privileges ->
   `read` or `readWrite`, database `ev_charging_dw`.)
3. **Network Access** -> Streamlit Community Cloud has no fixed IP addresses, so it needs an allowlist entry of
   `0.0.0.0/0`. That opens the cluster to the internet; the strong passwords and the least-privilege users are
   your protection. Do not use an admin user for the app.
4. **Connect -> Drivers** -> copy the `mongodb+srv://...` connection string and put the user and password in it.
   Keep it out of Git.

## 2. Load the data into Atlas
Set the target connection string in an environment variable (Windows PowerShell, current window only).
Use the `ev_import` (readWrite) user here, never the app user:
```powershell
$env:ATLAS_URI = "mongodb+srv://ev_import:<db_password>@<cluster>.mongodb.net/"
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

### After either option: rebuild the views (and, if the cluster allows it, the time-series collection)
These are skipped by the export on purpose. Point the project at Atlas for one command:
```powershell
$env:MONGO_URI = $env:ATLAS_URI
python -m pipelines.views
Remove-Item Env:MONGO_URI
```

### Time-series collection fallback (Atlas free tier)
`charging_sessions_ts` (config C of the optimisation experiment) is built with `$out` to a time-series
collection. That needs MongoDB 7.0.3+, and a free-tier cluster may refuse it. When the server refuses or does not
support it (an `OperationFailure`, or on the free tier often just a closed connection, `AutoReconnect`),
`python -m pipelines.views` drops any half-created `charging_sessions_ts`, logs **one** line and carries on
with the on-demand view:
```
time-series collection not available on this cluster, skipped (AutoReconnect)
charging_sessions_ts docs: skipped (not available on this cluster)
```
Nothing else depends on it. The Performance page then hides the config C rows of the stored experiment
results and shows "Config C (time-series collection): not available on this cluster."; the live benchmark
shows the same line for its config C comparison; `scripts/run_experiment.py` measures only A, B, D (and V).

## 3. Deploy the dashboard on Streamlit Community Cloud

**Why two copies of `requirements.txt` and `.streamlit/config.toml`:** Streamlit Cloud starts in the repository
root and reads them from there; the copies in `ev-charging-dwh/` are for local runs from the project folder.
Keep both (a test checks that the two `config.toml` files match).

1. Push the repository to GitHub (the real `secrets.toml` and `.env` are ignored).
2. https://share.streamlit.io -> **Create app** -> choose the repository and the branch.
3. **Main file path** (exactly, the repository root contains the project folder):
   ```
   ADBMS MINI PROJECT/ev-charging-dwh/app/dashboard.py
   ```
4. **Advanced settings -> Python version**: 3.13 (the version the fresh-environment check used).
5. Dependencies come from `requirements.txt` **at the repository root**, not from the project folder.
   Why: Streamlit Cloud passes the path of a requirements file next to the entry file to pip unquoted, and the
   spaces in "ADBMS MINI PROJECT" broke the build ("ERROR: Invalid requirement:
   'PROJECT/ev-charging-dwh/app/requirements.txt'"). With no file next to the entry file it uses the root one.
   Do not add a requirements file to `ev-charging-dwh/app/` again. The file pins version ranges whose lower bounds were run; `pymongo` already includes `dnspython`, which
   `mongodb+srv://` URIs need.
6. The theme comes from `.streamlit/config.toml` **at the repository root**: Streamlit reads it from the
   directory it starts in, and Streamlit Cloud starts in the repository root. Keep it identical to
   `ev-charging-dwh/.streamlit/config.toml` (a test checks this).
7. **Advanced settings -> Secrets**: paste the keys from `.streamlit/secrets.toml.example` with your real
   values (the `ev_app` read-only user in the URI):
   ```toml
   MONGO_URI = "mongodb+srv://ev_app:<db_password>@<cluster>.mongodb.net/?retryWrites=true&w=majority"
   DB_NAME = "ev_charging_dw"
   DEMO_MODE = true
   ```
8. Deploy. The app reads `MONGO_URI`, `DB_NAME` and `DEMO_MODE` from `st.secrets` first and falls back to
   the environment / `.env`. A connection failure shows only the error type, never the connection string.
9. Put the app URL in the "Live demo" line at the top of this file and of the README.

### DEMO_MODE (read-only public dashboard)
`DEMO_MODE = true` makes the dashboard read-only:
- "Run fault detection scan" (Fault monitoring) and "Refresh analytics_summary" (Performance) are disabled,
  and their code paths are skipped even if a click gets through. No other page writes (Live monitor only
  reads; "Run performance benchmarks" only runs `explain()`).
- No "demo mode" label is shown. Each disabled button has a one-line caption saying why it is disabled on this
  deployment.
- Uncaught errors show only the exception type, never a stack trace.

Default: off (local use). Accepted values: `true/false`, `1/0`, `yes/no`, `on/off`.
DEMO_MODE is one layer; the read-only `ev_app` user is the second. With both, a write is impossible. If
DEMO_MODE is off but the user is read-only, every write button shows "... needs write access, but this
database user is read-only. Nothing was changed." instead of a stack trace.

### What the dashboard needs from the cluster
Only the `read` role. Startup runs `ping` and reads; it needs no replica set, no Change Streams and no write
access. If a collection a page needs is missing or empty, that page shows one line
("No data for this page yet: the `<name>` collection is missing/empty in this database ...") instead of an error.
Heavy aggregations are cached for 1 hour with `DEMO_MODE` (10 minutes without it; fault counts and collection
checks for 1 minute) and shared by all visitors, so a free instance and a free cluster see one query per page
and filter combination per cache period.

### Speed on the free tier
- One `MongoClient` per server process (`st.cache_resource`), pinged once when it is created, not on every rerun.
- Overview, Time analytics, Station utilization (unfiltered ranking), the Geospatial utilization layer and the
  Forecast series read the materialized views (`mv_*`, built by `python -m pipelines.views`) instead of the
  75,000 sessions. A view is used only while it is up to date (its session total equals the completed sessions
  in `charging_sessions`); otherwise the page runs the raw pipeline, so results never change. After loading new
  data, rebuild the views or those pages fall back to the slower raw queries.
- Geospatial map: one state by default (Karnataka); "All India (… stations, slower)" is the last option. Only name,
  status, latitude and longitude are loaded.
- Live monitor: auto-refresh is off by default; when on, only the live panel reruns every 5 s.
- Time analytics: only the open tab runs its query.
- First visit: a splash screen while the app starts; skeletons the size of each card or chart while data loads.

Local test of the secrets path: copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml`, fill it in
and run `streamlit run app/dashboard.py`.

## 4. Change Streams on Atlas
Atlas clusters are replica sets, so Change Streams are available (confirm the limits of your tier in the Atlas
documentation). Streamlit Cloud only runs while a page is open, so it cannot host a trigger. Run the monitor
as a separate always-on process on any machine, pointed at Atlas with the **`ev_import`** user (the monitor
writes faults; the read-only app user cannot):
```powershell
$env:MONGO_URI = $env:ATLAS_URI
python -m pipelines.fault_detection        # blocks; Ctrl+C to stop
```
It applies the same fault rule as `services/session_service.insert_session`. The same command on a local
standalone server exits with a message and points to the fallback scan.
Run `python scripts/simulate_live.py` against Atlas the same way to feed the dashboard's Live Monitor page.

## 5. Security checklist
- Never commit `.env`, `.streamlit/secrets.toml` or a connection string (the repository-root `.gitignore` and
  the project `.gitignore` both ignore them). If one leaks, rotate that Atlas user's password immediately.
- The app user has only `read` on `ev_charging_dw`; the `readWrite` user stays on your machine.
- `DEMO_MODE = true` in the Streamlit secrets.
- `0.0.0.0/0` in the Atlas allowlist is required for Streamlit Cloud; review it and remove it when you stop
  using the deployment.
