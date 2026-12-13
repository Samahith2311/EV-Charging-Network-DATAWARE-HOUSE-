"""
EV Charging Network Analytics — Streamlit Dashboard
Run: streamlit run app/dashboard.py  (from ev-charging-dwh/)
"""
import hashlib, os, sys, time
from contextlib import contextmanager
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import streamlit as st
import plotly.express as px
import plotly.graph_objects as go
import plotly.io as pio
import pandas as pd
from calendar import monthrange
from datetime import date, datetime, time as dtime, timedelta
from bson import ObjectId
from pymongo import MongoClient
from dotenv import load_dotenv

from pipelines import olap, spatial, fault_detection, performance as perf
from services import live_sim, runtime
from pipelines import forecast as fc
from pipelines import mv_reads as mv
from pipelines.views import timeseries_available, NOT_AVAILABLE

load_dotenv()

# ── Page config ───────────────────────────────────────────────────────────────

st.set_page_config(
    page_title="EV Charging Network Analytics",
    page_icon="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'><path d='M18 3l-9 15h7l-1 11 10-16h-7z' fill='%231A7B6B'/></svg>",
    layout="wide",
    initial_sidebar_state="auto",          # open on desktop, collapsed on phones (it covered the page)
)

# Design tokens live in app/theme.py (two quiet colours, oat and emerald; one loud one, coral).
from app.theme import (OAT, CARD, CARD_HOVER, EMERALD, EMERALD_DK, EMERALD_LT, EMERALD_XL, CORAL, TEXT, TEXT2,
                       MUTED_TEXT, GREYGREEN, HAIR, MAP_SEQ, MAP_STYLE, register_plotly_template)
register_plotly_template("ev")
px.defaults.template = "ev"

# ── Global CSS ────────────────────────────────────────────────────────────────

st.markdown(f"""
<style>
:root {{
    --bg: {OAT}; --card: {CARD}; --card-hover: {CARD_HOVER}; --hair: {HAIR};
    --text: {TEXT}; --text2: {TEXT2}; --muted: {MUTED_TEXT};
    --accent: {EMERALD}; --accent-dark: {EMERALD_DK}; --alert: {CORAL}; --ease: cubic-bezier(0.22, 1, 0.36, 1);
}}
</style>
""" + """
<meta name="description" content="EV charging network analytics: usage, faults and capacity, on MongoDB.">
<meta name="viewport" content="width=device-width, initial-scale=1">

<style>
@import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500&display=swap');

/* type: one family, weights 400 and 500 */
.stApp { font-family: 'IBM Plex Sans', system-ui, sans-serif; }
.stApp :where(p, label, h1, h2, h3, h4, a, li, input, textarea, button, th, td,
              [data-testid="stMetricValue"], [data-testid="stMetricLabel"]) { font-family: inherit !important; }
h1 { font-size: 2rem !important; font-weight: 500 !important; letter-spacing: -0.02em; line-height: 1.15 !important; padding: 0 0 4px !important; }
h2 { font-size: 1.25rem !important; font-weight: 500 !important; }
h3 { font-size: 1.0625rem !important; font-weight: 500 !important; letter-spacing: 0; padding-top: 8px !important; }
[data-testid="stCaptionContainer"] { color: var(--text2); font-size: 0.875rem; }
/* Streamlit draws captions at opacity 0.6, which drops text2 below WCAG AA on oat: keep the real colour */
[data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] * { opacity: 1 !important; }
/* success banners in the palette (Streamlit's default green text was 4.47:1, just under AA) */
[data-testid="stAlertContentSuccess"] { color: var(--accent-dark) !important; }

/* layout */
html, body, [data-testid="stAppViewContainer"] { overflow-x: hidden !important; max-width: 100vw; }
.block-container { padding: 72px 32px 48px; max-width: 1440px; }   /* clear the 60px fixed header */
[data-testid="stSidebar"] { min-width: 240px !important; max-width: 260px !important; background: var(--card); }
hr { border-color: var(--hair) !important; margin: 32px 0 !important; }

/* stat cards: label, figure. No accent border, no tint. */
[data-testid="stMetric"] {
    background: var(--card); border: 1px solid var(--hair); border-radius: 12px;
    padding: 16px 20px; min-width: 0; word-break: break-word;
}
[data-testid="stMetricLabel"] p { font-size: 13px; color: var(--text2); }
[data-testid="stMetricValue"] { font-size: 28px; font-weight: 500; line-height: 1.1; font-variant-numeric: tabular-nums; }

/* buttons: raised surface + hairline */
.stButton > button, .stDownloadButton > button {
    border-radius: 8px; font-weight: 500; min-height: 36px; padding: 0 16px;
    background: var(--card); border: 1px solid var(--hair); color: var(--text);
    transition: background-color 150ms var(--ease), border-color 150ms var(--ease);
}
.stButton > button:hover, .stDownloadButton > button:hover { background: var(--card-hover); border-color: var(--accent); }
.stButton > button:active { transform: scale(0.98); }

/* tables and inputs */
[data-testid="stDataFrame"] { width: 100% !important; overflow-x: auto; border: 1px solid var(--hair); border-radius: 12px; }

/* sidebar: wordmark, navigation rows, lamp */
.wordmark { font-size: 17px; font-weight: 500; line-height: 1; color: var(--text); margin: 8px 0 4px; }
.wordmark-sub { font-size: 12px; color: var(--muted); margin-bottom: 24px; }
[data-testid="stSidebar"] [role="radiogroup"] { gap: 2px; }
[data-testid="stSidebar"] [role="radiogroup"] label { padding: 6px 8px; border-radius: 8px; transition: background-color 150ms var(--ease); }
[data-testid="stSidebar"] [role="radiogroup"] label:hover { background: var(--card-hover); }
/* open-fault chip: drawn only when a fault is open. Coral marks it (dot and border); the text stays dark,
   because coral on the sidebar is below the WCAG AA contrast for text (see app/theme.py). */
.lamp-row { display: inline-flex; align-items: center; gap: 8px; font-size: 13px; font-weight: 500; color: var(--text);
            padding: 4px 10px; border: 1px solid var(--alert); border-radius: 999px; }
.lamp { width: 8px; height: 8px; border-radius: 50%; background: var(--alert); flex: none; }

/* footer */
.app-footer { margin-top: 64px; padding: 16px 0 0; border-top: 1px solid var(--hair); color: var(--muted); font-size: 12px; }
.app-footer a { color: var(--text2); text-decoration: none; }
.app-footer a:hover { color: var(--text); }

/* stat cards in a row share one height, even when a label wraps */
[data-testid="stMetric"] { min-height: 92px; height: 100%; }

/* first-load splash: covers the app until the first page is drawn, then removed by the script.
   Fails safe: it fades out by itself after 12 s (e.g. if the page raised an error under it). */
.ev-splash {
    position: fixed; inset: 0; z-index: 1000001; background: var(--bg);
    display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 16px;
    animation: ev-splash-out 400ms var(--ease) 12s forwards;
}
.ev-splash svg { width: 44px; height: 44px; }
.ev-splash .t { font-size: 22px; font-weight: 500; color: var(--text); letter-spacing: -0.01em; text-align: center; }
.ev-splash .s { font-size: 14px; color: var(--text2); text-align: center; padding: 0 24px; }
.ev-splash .bar { width: 160px; height: 3px; border-radius: 3px; background: var(--card); overflow: hidden; margin-top: 8px; }
.ev-splash .bar i { display: block; width: 40%; height: 100%; border-radius: 3px;
                    background: linear-gradient(90deg, var(--accent), var(--alert));
                    animation: ev-slide 1.1s var(--ease) infinite; }
@keyframes ev-slide { from { transform: translateX(-100%); } to { transform: translateX(250%); } }
@keyframes ev-splash-out { to { opacity: 0; visibility: hidden; } }

/* loading skeletons: the same size as the card / chart they stand in for, so nothing moves when it arrives */
.ev-skel { display: grid; gap: 16px; }
.ev-skel.kpi { grid-template-columns: repeat(var(--cols, 4), minmax(0, 1fr)); }
.ev-skel.two { grid-template-columns: 1fr 1fr; }
.ev-skel > div { border-radius: 12px; border: 1px solid var(--hair); position: relative; overflow: hidden;
                 background: var(--card); }
.ev-skel > div::after { content: ""; position: absolute; inset: 0; transform: translateX(-100%);
                        background: linear-gradient(90deg, transparent, rgba(255,255,255,0.45), transparent);
                        animation: ev-shimmer 1.4s ease-in-out infinite; }
.ev-skel-label { font-size: 13px; color: var(--text2); margin-bottom: 8px; }
@keyframes ev-shimmer { to { transform: translateX(100%); } }
/* a skeleton hides the moment its content is drawn after it, so the two are never on screen together */
[data-testid="stElementContainer"]:has(.ev-skel-wrap):not(:last-child) { display: none; }
@media (prefers-reduced-motion: reduce) {
    .ev-splash .bar i, .ev-skel > div::after { animation: none; }
}

/* small screens */
@media (max-width: 768px) {
    .ev-skel.kpi, .ev-skel.two { grid-template-columns: 1fr; }
    h1 { font-size: 1.5rem !important; }
    [data-testid="stMetricValue"] { font-size: 22px; }
    .block-container { padding: 68px 16px 32px; }
    [data-testid="column"] { min-width: 100% !important; flex: 1 1 100% !important; }
    input, select { min-height: 44px; }
}
</style>
""", unsafe_allow_html=True)

# ── First-load splash ─────────────────────────────────────────────────────────
# Shown once per browser session while the first page initialises (database connection, first queries),
# then removed by _clear_splash() when that page has been drawn. The placeholder is created on every run
# so the element positions below it never change between the first run and later ones.
_splash = st.empty()
if not st.session_state.get("_splash_shown"):
    st.session_state["_splash_shown"] = True
    _splash.markdown(f"""
<div class="ev-splash" role="status" aria-live="polite">
  <svg viewBox="0 0 32 32" aria-hidden="true"><path d="M18 3l-9 15h7l-1 11 10-16h-7z" fill="{EMERALD}"/></svg>
  <div class="t">EV Charging Network Analytics</div>
  <div class="s">Connecting to the data warehouse and preparing the dashboard</div>
  <div class="bar"><i></i></div>
</div>""", unsafe_allow_html=True)


def _clear_splash():
    _splash.empty()


def stop():
    """st.stop() that first removes the splash (otherwise it would stay over a page that stopped early)."""
    _clear_splash()
    st.stop()


# ── DB connection ─────────────────────────────────────────────────────────────

def _setting(name, default=None):
    """st.secrets (Streamlit Cloud / .streamlit/secrets.toml) first, then the environment / .env."""
    try:
        if name in st.secrets:
            return st.secrets[name]
    except Exception:       # no secrets file configured
        pass
    return os.getenv(name, default)


@st.cache_resource(show_spinner=False)
def get_db(uri, name):
    # One MongoClient per (uri, name) for the whole server process: every session and rerun shares it
    # (it is thread-safe and pools connections). The ping runs once, when the client is created; a failed
    # ping raises, nothing is cached and the next run tries again.
    database = MongoClient(uri, serverSelectionTimeoutMS=8000)[name]
    database.command("ping")
    return database

# DEMO_MODE (public deployment): the dashboard never writes. Off by default for local use.
DEMO_MODE = runtime.as_bool(_setting("DEMO_MODE"), default=False)
if DEMO_MODE:
    st.set_option("client.showErrorDetails", "type")    # public visitors never see a stack trace

_uri, _db_name = _setting("MONGO_URI", "mongodb://localhost:27017"), _setting("DB_NAME", "ev_charging_dw")
DB_KEY = hashlib.sha256(f"{_uri}|{_db_name}".encode()).hexdigest()[:16]   # cache namespace; never shown
try:
    db = get_db(_uri, _db_name)
except Exception as e:
    # type only: the message can contain host names; never print the connection string
    st.error(f"Database connection failed ({type(e).__name__}). Check MONGO_URI in st.secrets or .env.")
    stop()


def run_write(action, fn):
    """Run a write action. Returns its result, or None after showing a one-line error
    (a read-only user gets a clear message, never a stack trace). Clears cached reads on success."""
    try:
        out = fn()
    except Exception as e:      # OperationFailure (read-only user, unsupported on this tier) or a network error
        st.error(runtime.write_error_message(action, e))
        return None
    st.cache_data.clear()
    _warm_keys().clear()
    return out


# ── Cached reads ──────────────────────────────────────────────────────────────
# Heavy read-only aggregations run once per CACHE_TTL and are shared by every visitor. The cache key is
# the function + the database + every filter argument (all small: names, dates, short lists; never a
# DataFrame), so each filter combination has its own entry. Writes are never cached; run_write() clears the
# cache after a successful write. In DEMO_MODE nothing writes, so the data only changes when the owner
# reloads the database: 1 hour. Locally the live simulator adds sessions: 10 minutes.
CACHE_TTL = 3600 if DEMO_MODE else 600
LIVE_TTL = 60          # fault counts and collection checks: they change with the live simulator


@st.cache_data(ttl=CACHE_TTL, show_spinner=False, max_entries=1000)
def _read(fn_key, db_key, args, kwargs, _fn, _db):
    return _fn(_db, *args, **kwargs)


@st.cache_data(ttl=LIVE_TTL, show_spinner=False, max_entries=1000)
def _read_live(fn_key, db_key, args, kwargs, _fn, _db):
    return _fn(_db, *args, **kwargs)


@st.cache_resource(show_spinner=False)
def _warm_keys():
    """Reads known to be in the cache right now -> expiry (time.monotonic()). Shared by every session, like
    st.cache_data. Only decides whether a loading skeleton is drawn; a stale entry costs a skeleton, no more."""
    return {}


def _cached(reader, ttl, fn, args, kwargs):
    fn_key = f"{fn.__module__}.{fn.__qualname__}"
    key = (ttl, fn_key, DB_KEY, repr(args), repr(sorted(kwargs.items())))
    warm = _warm_keys()
    if warm.get(key, 0) < time.monotonic():         # will hit the database: show the block's skeleton
        _show_skeleton()
    out = reader(fn_key, DB_KEY, args, kwargs, fn, db)
    warm[key] = time.monotonic() + ttl
    return out


def q(fn, *args, **kwargs):
    """Cached read (CACHE_TTL): fn(db, *args, **kwargs)."""
    return _cached(_read, CACHE_TTL, fn, args, kwargs)


def q_live(fn, *args, **kwargs):
    """Cached read (LIVE_TTL) for data that moves with the live simulator."""
    return _cached(_read_live, LIVE_TTL, fn, args, kwargs)


# ── Loading states ────────────────────────────────────────────────────────────
# with loading("chart"): reserves the spot for one block. If a read inside it misses the cache, a skeleton of
# the block's size is drawn there until the block's own elements arrive (CSS hides the skeleton as soon as
# anything is drawn after it). Cached reads draw nothing extra, so reruns do not flash.
_SKELETON_PX = {"kpi": 92, "chart": 450, "two": 450, "map": 480, "table": 320}
_slots = []          # the open loading() blocks of this script run, innermost last


def _skeleton_html(kind, n, label):
    h = _SKELETON_PX[kind]
    cls = "kpi" if kind == "kpi" else "two" if kind == "two" else ""
    cells = 2 if kind == "two" else n
    cols = min(n, 4) if kind == "kpi" else 1
    boxes = "".join(f'<div style="height:{h}px"></div>' for _ in range(cells))
    return (f'<div class="ev-skel-wrap" role="status" aria-label="{label}">'
            f'<div class="ev-skel-label">{label}</div>'
            f'<div class="ev-skel {cls}" style="--cols:{cols}">{boxes}</div></div>')


def _show_skeleton():
    if _slots and not _slots[-1]["shown"]:
        slot = _slots[-1]
        slot["shown"] = True
        slot["ph"].markdown(_skeleton_html(slot["kind"], slot["n"], slot["label"]), unsafe_allow_html=True)


@contextmanager
def loading(kind="chart", label="Loading data", n=1, now=False):
    """kind: kpi (n cards, 4 per row), chart, two (two charts side by side), map, table.
    now=True draws the skeleton straight away (for uncached reads such as the live monitor's first draw)."""
    slot = {"ph": st.empty(), "kind": kind, "n": n, "label": label + "…", "shown": False}
    _slots.append(slot)
    if now:
        _show_skeleton()
    try:
        yield
    finally:
        _slots.pop()
        if slot["shown"]:
            slot["ph"].empty()


def page_header(title, caption):
    """Same title + caption block on every page."""
    st.title(title)
    st.caption(caption)


def count(d, coll, flt):
    return d[coll].count_documents(flt)


def distinct(d, coll, field):
    return sorted(v for v in d[coll].distinct(field) if v is not None)


def aggregate(d, coll, pipeline):
    return list(d[coll].aggregate(pipeline))


def find(d, coll, flt, proj, sort=None):
    cur = d[coll].find(flt, proj)
    return list(cur.sort(*sort) if sort else cur)


def station_points(d, ids):
    """Name and location of the given stations. ids are strings: ObjectIds are not hashable cache keys."""
    return {str(s["_id"]): s for s in d["stations"].find(
        {"_id": {"$in": [ObjectId(i) for i in ids]}, "location.coordinates": {"$size": 2}},
        {"name": 1, "location": 1})}


def flash(msg=None):
    """Keep a success message across st.rerun(): flash(msg) stores it, flash() shows and clears it."""
    if msg is not None:
        st.session_state["_flash"] = msg
    elif st.session_state.get("_flash"):
        st.success(st.session_state.pop("_flash"))

# ── Sidebar ───────────────────────────────────────────────────────────────────

PAGES = [
    "Overview",
    "Time analytics",
    "Peak load",
    "Station utilization",
    "Geospatial map",
    "Fault monitoring",
    "Performance",
    "Real consumption",
    "Live monitor",
    "Capacity planning",
    "Forecast",
]

with st.sidebar:
    st.markdown('<div class="wordmark">EV Charging</div><div class="wordmark-sub">Network analytics</div>',
                unsafe_allow_html=True)
    page = st.radio("Navigate", PAGES, label_visibility="collapsed")
    _open = q_live(count, "charger_faults", {"resolved": False})
    if _open:                           # only when something needs attention; zero open faults shows nothing
        st.divider()
        st.markdown(f'<div class="lamp-row" role="status"><span class="lamp"></span>'
                    f'{_open} open fault{"s" if _open != 1 else ""}</div>', unsafe_allow_html=True)


def df(data):
    return pd.DataFrame(data) if data else pd.DataFrame()


def _chart_layout():
    # colours, fonts and grid come from the "ev" template; t=84 leaves room for the title and the legend row
    return dict(margin=dict(l=8, r=8, t=84, b=8))


# Maps: transparent paper like every other chart, legend/colour bar inside the map so they take no width
# on a phone, and no scroll-wheel zoom (it trapped page scrolling over the map).
MAP_LAYOUT = dict(margin={"r": 0, "t": 40, "l": 0, "b": 0}, height=480, paper_bgcolor="rgba(0,0,0,0)",
                  modebar=dict(bgcolor="rgba(247,244,240,0.85)", color=TEXT2, activecolor=EMERALD),   # light toolbar
                  # legend / colour bar sit on the light map tiles: light chip, dark text
                  legend=dict(x=0.01, y=0.99, xanchor="left", yanchor="top", bgcolor="rgba(255,255,255,0.85)",
                              font=dict(color=TEXT)),
                  coloraxis_colorbar=dict(thickness=10, len=0.45, x=0.99, xanchor="right", y=0.98, yanchor="top",
                                          bgcolor="rgba(255,255,255,0.85)", tickfont=dict(color=TEXT),
                                          title=dict(text="%", font=dict(color=TEXT))))
MAP_CONFIG = {"scrollZoom": False, "displayModeBar": True}
MAP_VIEW = dict(zoom=3.6, center={"lat": 22.0, "lon": 80.0})     # all of India, also at phone width


def _plot(fig, **kw):
    """Every chart: full width and theme=None so the Plotly template, not Streamlit's theme, styles it."""
    # no toolbar on ordinary charts: on touch screens it is always shown and covered the title.
    # Maps pass their own config (they need the +/- zoom buttons).
    kw.setdefault("config", {"displayModeBar": False})
    # Streamlit's frontend fills an unset background with secondaryBackgroundColor: pin oat explicitly
    fig.update_layout(plot_bgcolor=fig.layout.plot_bgcolor or OAT, paper_bgcolor=fig.layout.paper_bgcolor or OAT)
    st.plotly_chart(fig, width="stretch", theme=None, **kw)


def _footer():
    st.markdown("""
    <div class="app-footer">
      EV Charging Network Analytics · ADBMS mini project &nbsp;·&nbsp;
      <a href="https://github.com/Samahith2311/EV-Charging-Network-DATAWARE-HOUSE-" target="_blank" rel="noopener">GitHub</a>
      &nbsp;·&nbsp; Data: BEE India, TSSPDCL, BESCOM
    </div>
    """, unsafe_allow_html=True)
    _clear_splash()            # the page is drawn: the first-load splash can go

def guard(*collections):
    """Page guard: when a collection the page needs is missing or empty, show one helpful line and stop
    the page (no crash, no stack trace). Needs only the read role."""
    for name in collections:
        state = q_live(runtime.collection_state, name)
        if state != "ok":
            st.info(f"No data for this page yet: the `{name}` collection is {state} in this database. "
                    "Load the data first (README, 'Run'; for Atlas see docs/deploy.md).")
            _footer()
            st.stop()


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 1 — Overview
# ═════════════════════════════════════════════════════════════════════════════

if page == PAGES[0]:
    page_header("Overview", "Network totals from the data warehouse")
    guard("charging_sessions")

    rng = st.date_input("Date range", value=(date(2022, 1, 1), date(2024, 12, 31)),
                        min_value=date(2022, 1, 1), max_value=date(2024, 12, 31))
    if len(rng) != 2:
        st.info("Pick an end date to apply the range.")
        stop()
    with loading("kpi", "Loading network totals", n=8):
        kpi = q(olap.kpi_overview, datetime.combine(rng[0], dtime.min),
                                datetime.combine(rng[1] + timedelta(days=1), dtime.min))
        open_faults = q_live(count, 'charger_faults', {'resolved': False})
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Sessions",   f"{kpi.get('total_sessions', 0):,}")
        c2.metric("Energy (kWh)", f"{kpi.get('total_energy_kwh', 0):,.0f}")
        c3.metric("Revenue (INR)", f"{kpi.get('total_revenue_inr', 0):,.0f}")
        c4.metric("Stations with sessions", f"{kpi.get('active_stations', 0):,}")

        c5, c6, c7, c8 = st.columns(4)
        c8.metric("Open faults", f"{open_faults:,}")
        c5.metric("Failed or interrupted sessions", f"{kpi.get('total_faults', 0):,}")
        c6.metric("Avg duration (min)",  f"{kpi.get('avg_duration_min', 0):.1f}")
        c7.metric("Avg energy per session (kWh)", f"{kpi.get('avg_energy_kwh', 0):.2f}")

    st.divider()
    st.subheader("Imported data")
    with loading("kpi", "Loading import counts", n=4):
        imported = [q(count, 'stations', {'source': 'BEE_2024'}),
                    q(count, 'analytics_summary', {'source': 'TSSPDCL_OpenCity'}),
                    q(count, 'analytics_summary', {'source': {'$regex': '^BESCOM'}}),
                    q(count, 'stations', {'source': 'synthetic'})]
        for col, label, n in zip(st.columns(4), ["BEE stations (real)", "Hyderabad monthly records",
                                                 "BESCOM annual records", "Synthetic stations"], imported):
            col.metric(label, f"{n:,}")

    st.divider()
    st.subheader("Sessions by city")
    with loading("chart", "Loading sessions by city"):
        city_df = df(q(mv.city_rollup))
        if not city_df.empty:
            city_df = city_df.rename(columns={"_id": "city"})
            fig = px.bar(city_df, x="city", y="sessions",
                         labels={"sessions": "Sessions", "energy_kwh": "Energy (kWh)"},
                         title="Completed sessions per city")
            fig.update_layout(**_chart_layout())
            _plot(fig)
        else:
            st.warning("No session data found. Run the data generator first.")

    _footer()


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 2 — Time Analytics
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[1]:
    page_header("Time analytics", "Charging session patterns over time")
    guard("charging_sessions")
    # lazy tabs: only the open tab runs its query and draws its chart (switching tabs reruns the page)
    tab1, tab2, tab3, tab4, tab5 = st.tabs(["Hourly", "Daily", "Monthly", "7-day rolling", "Drill-down"],
                                           key="time_tab", on_change="rerun")

    with tab5:
        if tab5.open:
            with loading("chart", "Loading drill-down"):
                st.caption("OLAP drill-down: year, then month, then day, then hour")
                d1, d2, d3 = st.columns(3)
                year = d1.selectbox("Year", [2022, 2023, 2024], index=2)
                month = d2.selectbox("Month", ["All"] + list(range(1, 13)))
                day = None
                if month != "All":
                    day = d3.selectbox("Day", ["All"] + list(range(1, monthrange(year, month)[1] + 1)))
                m = None if month == "All" else month
                dd = None if day in (None, "All") else day
                level = "month" if m is None else "day" if dd is None else "hour"
                rows = df(q(olap.drill_down, year, m, dd))
                if not rows.empty:
                    rows["period"] = pd.to_datetime(rows["_id"])
                    fig = px.bar(rows, x="period", y="sessions",
                                 title=f"Sessions per {level}" + (f" in {year}" if m is None else f" in {year}-{m:02d}"
                                                                  + ("" if dd is None else f"-{dd:02d}")))
                    fig.update_layout(**_chart_layout())
                    _plot(fig)
                    st.dataframe(rows.drop(columns=["_id"]), width="stretch")
                else:
                    st.info("No sessions in this period.")

    with tab1:
        if tab1.open:
            with loading("chart", "Loading hourly sessions"):
                data = df(q(mv.sessions_by_hour))
                if not data.empty:
                    data["hour"] = data["_id"].apply(lambda x: x["hour"])
                    fig = px.bar(data, x="hour", y="sessions",
                                 labels={"hour": "Hour of day", "sessions": "Sessions"},
                                 title="Sessions by hour of day (peak hours highlighted)")
                    peak = {8, 9, 10, 18, 19, 20, 21, 22}     # same rule as dim_time.is_peak_hour
                    fig.update_traces(marker_color=[CORAL if h in peak else EMERALD for h in data["hour"]])
                    fig.update_layout(**_chart_layout())
                    _plot(fig)
                else:
                    st.info("No hourly data available.")

    with tab2:
        if tab2.open:
            with loading("chart", "Loading daily sessions", n=2):
                data = df(q(mv.sessions_by_day))
                if not data.empty:
                    data["date"] = pd.to_datetime(data["_id"])
                    data = data.sort_values("date")
                    fig = px.line(data, x="date", y="sessions",
                                  labels={"date": "Date", "sessions": "Sessions"},
                                  title="Daily session count")
                    fig.update_traces(line_color=EMERALD)
                    fig.update_layout(**_chart_layout())
                    _plot(fig)
                    fig2 = px.area(data, x="date", y="energy_kwh",
                                   labels={"date": "Date", "energy_kwh": "Energy (kWh)"},
                                   title="Daily energy dispensed (kWh)")
                    fig2.update_traces(fillcolor="rgba(26,123,107,0.14)", line_color=EMERALD)
                    fig2.update_layout(**_chart_layout())
                    _plot(fig2)
                else:
                    st.info("No daily data available.")

    with tab3:
        if tab3.open:
            with loading("chart", "Loading monthly totals"):
                data = df(q(mv.sessions_by_month))
                if not data.empty:
                    data["month"] = data["_id"].apply(lambda x: f"{x['year']}-{x['month']:02d}")
                    fig = px.bar(data.sort_values("month"), x="month",
                                 y=["sessions", "revenue_inr"], barmode="group",
                                 labels={"month": "Month", "value": "Value"},
                                 title="Monthly sessions and revenue")
                    fig.update_layout(**_chart_layout())
                    _plot(fig)
                else:
                    st.info("No monthly data available.")

    with tab4:
        if tab4.open:
            with loading("chart", "Loading rolling average"):
                data = df(q(mv.window_7day_avg))
                if not data.empty:
                    data["date"] = pd.to_datetime(data["_id"])
                    fig = go.Figure()
                    fig.add_trace(go.Bar(x=data["date"], y=data["daily_revenue"],
                                         name="Daily revenue",
                                         marker_color=EMERALD_XL))
                    fig.add_trace(go.Scatter(x=data["date"], y=data["rolling_7d_revenue"],
                                             name="7-day rolling average",
                                             line=dict(color=EMERALD_DK, width=2)))
                    fig.update_layout(title="Revenue: daily vs 7-day rolling average",
                                      xaxis_title="Date", yaxis_title="Revenue (INR)",
                                      **_chart_layout())
                    _plot(fig)
                else:
                    st.info("No rolling average data available.")

    _footer()


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 3 — Peak Load Heatmap
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[2]:
    page_header("Peak load", "Sessions and energy by weekday and hour")
    guard("charging_sessions")
    with loading("chart", "Loading weekday x hour load"):
        data = df(q(olap.peak_heatmap))
        if not data.empty:
            data["weekday"] = data["_id"].apply(lambda x: x["weekday"])
            data["hour"]    = data["_id"].apply(lambda x: x["hour"])
            DAY   = {1: "Sun", 2: "Mon", 3: "Tue", 4: "Wed", 5: "Thu", 6: "Fri", 7: "Sat"}
            ORDER = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
            data["day"] = data["weekday"].map(DAY)

            pivot = data.pivot_table(index="day", columns="hour",
                                      values="sessions", aggfunc="sum").fillna(0)
            pivot = pivot.reindex([d for d in ORDER if d in pivot.index])
            fig = px.imshow(pivot,
                            labels=dict(x="Hour", y="Day", color="Sessions"),
                            title="Sessions: Weekday vs Hour", aspect="auto")
            fig.update_layout(**_chart_layout())
            _plot(fig)

            pivot_e = data.pivot_table(index="day", columns="hour",
                                        values="energy_kwh", aggfunc="sum").fillna(0)
            pivot_e = pivot_e.reindex([d for d in ORDER if d in pivot_e.index])
            fig2 = px.imshow(pivot_e,
                             labels=dict(x="Hour", y="Day", color="kWh"),
                             title="Energy (kWh): Weekday vs Hour", aspect="auto")
            fig2.update_layout(**_chart_layout())
            _plot(fig2)
        else:
            st.warning("No peak load data available.")

    _footer()


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 4 — Station Utilization
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[3]:
    page_header("Station utilization", "Top performing stations by sessions and revenue")
    guard("charging_sessions")
    limit = st.slider("Number of stations to show", 5, 50, 20)
    f1, f2, f3 = st.columns(3)
    sel_cities = f1.multiselect("City (slice/dice)", q(distinct, "charging_sessions", "station_city"))
    sel_types = f2.multiselect("Connector type", q(distinct, "charging_sessions", "connector_type"))
    wk = f3.radio("Days", ["All", "Weekend", "Weekday"], horizontal=True)
    with loading("two", "Loading top stations"):
        data = df(q(mv.station_utilization, limit=limit, cities=sel_cities, connector_types=sel_types,
                                           weekend={"All": None, "Weekend": True, "Weekday": False}[wk]))

        if not data.empty:
            st.download_button("Download CSV", data.drop(columns=["_id"]).to_csv(index=False),
                               file_name="station_utilization.csv", mime="text/csv")
            data["label"] = data.apply(
                lambda r: r.get("station_name") or str(r["_id"]), axis=1)
            col1, col2 = st.columns(2)
            with col1:
                fig = px.bar(data, x="sessions", y="label", orientation="h",
                             labels={"sessions": "Sessions", "label": "Station"},
                             title=f"Top {limit} Stations by Sessions")
                fig.update_layout(yaxis=dict(autorange="reversed"), **_chart_layout())
                _plot(fig)
            with col2:
                fig2 = px.bar(data, x="revenue_inr", y="label", orientation="h",
                              labels={"revenue_inr": "Revenue (INR)", "label": "Station"},
                              title=f"Top {limit} Stations by Revenue")
                fig2.update_layout(yaxis=dict(autorange="reversed"), **_chart_layout())
                _plot(fig2)
        else:
            st.warning("No station utilization data available.")

    st.divider()
    st.subheader("Connector type breakdown")
    with loading("chart", "Loading connector types"):
        cdata = df(q(mv.connector_type_breakdown))
        if not cdata.empty:
            cdata = cdata.rename(columns={"_id": "type"})
            cdata = cdata.sort_values("sessions")
            fig3 = px.bar(cdata, x="sessions", y="type", orientation="h",
                          labels={"sessions": "Sessions", "type": ""}, title="Sessions by connector type")
            fig3.update_layout(**_chart_layout())
            _plot(fig3)
        else:
            st.info("No connector type data available.")

    _footer()


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 5 — Geospatial Map
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[4]:
    page_header("Geospatial map", "Real BEE India charging station locations. Use the +/- buttons to zoom and drag to pan.")
    guard("stations")

    # One state by default: all of India is ~29,700 points, which is slow to send and draw on a phone.
    # The all-India view stays one click away, labelled with its size.
    ALL_INDIA = f"All India ({q(count, 'stations', {'location': {'$ne': None}}):,} stations, slower)"
    STATES = ["Karnataka", "Telangana", "Maharashtra", "Delhi", "Tamil Nadu", "Gujarat", "West Bengal",
              "Rajasthan", "Andhra Pradesh", "Kerala", "Uttar Pradesh"]
    state_filter = st.selectbox("Filter by state", STATES + [ALL_INDIA], index=0)
    all_india = state_filter == ALL_INDIA
    colour_by = st.radio("Colour stations by", ["Status", "Utilization (synthetic stations)"], horizontal=True)
    util_mode = colour_by.startswith("Util")
    with loading("map", "Loading station map"):
        # only the four columns the map needs (name, status, lat, lon), as compact lists
        pts = {} if util_mode else q(spatial.station_map_points, state=None if all_india else state_filter)

        if util_mode:
            util = df(q(mv.station_utilization_pct)).rename(columns={"_id": "station_id"})
            if not util.empty:
                util["station_id"] = util["station_id"].astype(str)
            locs = {} if util.empty else q(station_points, tuple(sorted(util["station_id"])))
            if locs:                             # keep only stations that still exist and have coordinates
                util = util[util["station_id"].isin(locs)].copy()
        if util_mode and not locs:
            st.info("No charging sessions with station locations yet, so there is no utilization to map.")
        elif util_mode:
            util["lat"] = util["station_id"].map(lambda i: locs[i]["location"]["coordinates"][1])
            util["lon"] = util["station_id"].map(lambda i: locs[i]["location"]["coordinates"][0])
            util["name"] = util["station_id"].map(lambda i: locs[i].get("name", ""))
            fig = px.scatter_map(util, lat="lat", lon="lon", color="utilization_pct", range_color=(0, 100),
                                    hover_name="name", hover_data={"city": True, "sessions": True, "class": True,
                                                                   "lat": False, "lon": False},
                                    map_style=MAP_STYLE, color_continuous_scale=MAP_SEQ, **MAP_VIEW,
                                    title="Station utilization (% of busiest station in the same city)")
            fig.update_layout(**MAP_LAYOUT)
            _plot(fig, config=MAP_CONFIG)
        elif pts.get("lat"):
            sdf = pd.DataFrame(pts)
            fig = go.Figure()
            colours = {"active": EMERALD, "inactive": GREYGREEN, "maintenance": CORAL}
            for status, part in sdf.groupby("status", sort=True):
                # scattermap is drawn with WebGL (MapLibre): one light trace per status, hover = name only
                fig.add_trace(go.Scattermap(
                    lat=part["lat"].to_numpy(), lon=part["lon"].to_numpy(), mode="markers", name=status,
                    text=part["name"].to_numpy(), marker=dict(size=7, color=colours.get(status, GREYGREEN)),
                    hovertemplate="%{text}<extra>" + status + "</extra>"))
            view = MAP_VIEW if all_india else dict(zoom=5.2, center={"lat": float(sdf["lat"].median()),
                                                                     "lon": float(sdf["lon"].median())})
            fig.update_layout(map=dict(style=MAP_STYLE, **view), legend_title_text="status",
                              title=f"EV Charging Stations — {'All India' if all_india else state_filter}",
                              **MAP_LAYOUT)
            _plot(fig, config=MAP_CONFIG)
            st.caption(f"{len(sdf):,} stations shown." + ("" if all_india else
                       " Choose the last option above for all of India."))
        elif pts:
            st.warning("No valid station coordinates found for this filter.")
        else:
            st.error("No station data in the database. Run: python -m ingestion.ingest_real --bee-only")

    st.divider()
    st.subheader("Find nearest available charger")
    st.caption("Enter coordinates and radius to find the closest available station")
    c1, c2, c3 = st.columns(3)
    lat_in = c1.number_input("Latitude",  value=12.9716, format="%.6f",
                              help="Decimal degrees (e.g. 12.9716 for Bengaluru)")
    lon_in = c2.number_input("Longitude", value=77.5946, format="%.6f",
                              help="Decimal degrees (e.g. 77.5946 for Bengaluru)")
    radius = c3.slider("Radius (km)", 1, 50, 10)

    if st.button("Search nearest charger"):
        if not (-90 <= lat_in <= 90 and -180 <= lon_in <= 180):
            st.error("Invalid coordinates. Latitude must be -90 to 90, longitude -180 to 180.")
        else:
            try:
                with st.spinner("Searching..."):
                    results = spatial.nearest_available_stations(
                        db, lon_in, lat_in, radius_km=radius)
            except Exception as e:          # e.g. the 2dsphere index is missing on this cluster
                results = None
                st.error(f"Search unavailable on this database ({type(e).__name__}). "
                         "It needs the 2dsphere index on stations.location (python -m db.schema).")
            if results is None:
                pass
            elif results:
                rdf = pd.DataFrame([{
                    "Station name": r.get("name", ""),
                    "City":         r.get("city", ""),
                    "Distance (km)":round(r.get("distance_km", 0), 2),
                    "Available connectors": r.get("available_connectors", 0),
                    "Max power (kW)": r.get("max_power_kw"),
                } for r in results])
                st.success(f"Found {len(rdf)} station(s) within {radius} km.")
                st.dataframe(rdf, width="stretch")
            else:
                st.warning(f"No available chargers within {radius} km of the selected location.")

    _footer()


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 6 — Fault Monitoring
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[5]:
    page_header("Fault monitoring", "Active charger faults detected by the database scan pipeline")

    with loading("table", "Loading faults"):
        col1, col2 = st.columns([2, 1])

        with col1:
            open_f = df(q_live(fault_detection.open_faults, limit=200))
            if not open_f.empty:
                open_f["detected_at"] = pd.to_datetime(open_f["detected_at"])
                st.subheader(f"Open faults: {len(open_f)}")
                display_cols = [c for c in ["detected_at", "station_name", "city",
                                             "connector_type", "power_kw", "fault_type"]
                                if c in open_f.columns]
                st.dataframe(open_f[display_cols], width="stretch", hide_index=True)
            else:
                st.success("All systems operational — no open faults.")

        with col2:
            summary = df(q_live(fault_detection.fault_summary))
            if not summary.empty:
                summary["city"]     = summary["_id"].apply(lambda x: x.get("city", "Unknown"))
                summary["type"]     = summary["_id"].apply(lambda x: x.get("fault_type", "Unknown"))
                summary["resolved"] = summary["_id"].apply(lambda x: x.get("resolved", False))
                open_summary = summary[~summary["resolved"]]
                # nothing open: chart the fault history instead of a second "no open faults" message
                shown = open_summary if not open_summary.empty else summary
                fig = px.bar(shown.groupby(["city", "type"], as_index=False)["count"].sum(), x="city", y="count",
                             color="type", title="Open faults by city" if not open_summary.empty
                             else "Recorded faults by city (all resolved)",
                             labels={"count": "Faults", "city": "", "type": "Fault type"},
                             color_discrete_sequence=[CORAL, EMERALD, GREYGREEN] if not open_summary.empty
                             else [EMERALD, EMERALD_LT, GREYGREEN])   # coral only for faults that are open now
                fig.update_layout(**_chart_layout())
                _plot(fig)

    st.divider()
    flash()
    if st.button("Run fault detection scan", disabled=DEMO_MODE) and not DEMO_MODE:
        with st.spinner("Scanning charging sessions for fault patterns..."):
            n = run_write("Fault detection scan", lambda: fault_detection.scan_and_detect(db))
        if n is not None:
            flash(f"Scan complete. {n} new fault(s) detected and recorded." if n > 0
                  else "Scan complete. No new faults detected.")
            st.rerun()
    if DEMO_MODE:
        st.caption("The scan writes faults to the database, so it is disabled on this deployment.")

    _footer()


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 7 — Performance
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[6]:
    page_header("Query performance", "explain(executionStats) benchmarks: collection scan vs index")

    st.subheader("Optimisation experiment (A baseline, B indexes, C time-series, D materialized view)")
    perf_csv = os.path.join(os.path.dirname(__file__), "..", "report", "results", "perf_results.csv")
    with loading("table", "Loading experiment results"):
        ts_ok = q(timeseries_available)
        if os.path.exists(perf_csv):
            pr = pd.read_csv(perf_csv)
            st.caption("Measured by scripts/run_experiment.py on the development machine (local MongoDB).")
            if not ts_ok:                       # e.g. Atlas free tier: no time-series collection here
                pr = pr[pr["config"] != "C"]
                st.info(f"Config C (time-series collection): {NOT_AVAILABLE}.")
            st.dataframe(pr, width="stretch")
            figp = px.bar(pr, x="query", y="exec_ms", color="config", barmode="group", log_y=True,
                          color_discrete_map={"A": GREYGREEN, "B": EMERALD_LT, "C": EMERALD, "D": EMERALD_DK, "V": TEXT2},
                          labels={"exec_ms": "execution time (ms, log scale)"}, title="Query time by configuration")
            figp.update_yaxes(dtick=1)           # log axis: label powers of ten only, no minor-tick digits
            figp.update_layout(**_chart_layout())
            _plot(figp)
        else:
            st.info("No results yet. Run: python scripts/run_experiment.py")
    st.divider()

    if st.button("Run performance benchmarks"):
        with st.spinner("Running explain() benchmarks — this may take a few seconds..."):
            try:
                results = perf.run_all(db)
                for r in results:
                    st.subheader(r["query"])
                    if "unavailable" in r:          # refused or missing on this cluster (e.g. config C)
                        st.info(r["unavailable"].capitalize())
                        st.divider()
                        continue
                    keys = [k for k in r if k != "query"]
                    cols = st.columns(len(keys))
                    for col, key in zip(cols, keys):
                        s = r[key]
                        col.markdown(f"**{key.replace('_', ' ').title()}**")
                        col.metric("Time (ms)",     s.get("time_ms", "N/A"))
                        col.metric("Docs examined", s.get("docs_examined", "N/A"))
                        col.metric("Keys examined", s.get("keys_examined", "N/A"))
                        col.metric("Docs returned", s.get("docs_returned", "N/A"))
                        if s.get("winning_plan"):
                            col.code(s["winning_plan"])
                    st.divider()
                st.success("Benchmarks complete.")
            except Exception as e:
                st.error(f"Benchmark failed ({type(e).__name__}).")
    else:
        st.info("Click **Run performance benchmarks** to execute real MongoDB explain() queries.")

    st.divider()
    st.subheader("Rebuild materialized analytics")
    st.caption("Re-runs all $merge pipelines to refresh the analytics_summary collection")
    if st.button("Refresh analytics_summary", disabled=DEMO_MODE) and not DEMO_MODE:
        from pipelines.materialize import refresh_all
        from pipelines.views import refresh_all_views
        with st.spinner("Running $merge pipelines..."):
            res = run_write("Refresh", lambda: (refresh_all(db), refresh_all_views(db)))
        if res is not None:
            st.success(f"Refresh complete. analytics_summary has {res[0]:,} documents; views: {res[1]}")
    if DEMO_MODE:
        st.caption("The refresh rewrites collections, so it is disabled on this deployment.")

    _footer()


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 8 — Real Consumption (Hyderabad TSSPDCL, BESCOM)
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[7]:
    page_header("Real consumption", "Open data: TSSPDCL (Hyderabad EV-charging electricity category) and BESCOM (Bengaluru annual)")
    guard("analytics_summary")
    with loading("kpi", "Loading Hyderabad consumption", n=3):
        hyd = df(q(aggregate, "analytics_summary", [
            {"$match": {"source": "TSSPDCL_OpenCity"}},
            {"$group": {"_id": "$period", "units_kwh": {"$sum": "$units_kwh"},
                        "services": {"$sum": "$billed_services"}, "locations": {"$sum": 1}}},
            {"$sort": {"_id": 1}}]))
        st.subheader("Hyderabad (TSSPDCL): monthly consumption of EV charging connections")
        if hyd.empty:
            st.warning("No TSSPDCL data. Run: python -m ingestion.ingest_real --consumption-only")
        else:
            m1, m2, m3 = st.columns(3)
            m1.metric("Total units (kWh)", f"{hyd['units_kwh'].sum():,.0f}")
            m2.metric("Months covered", f"{len(hyd)}")
            m3.metric("Records", f"{int(hyd['locations'].sum()):,}")
            fig = px.line(hyd, x="_id", y="units_kwh", markers=True,
                          labels={"_id": "Month", "units_kwh": "Units (kWh)"}, title="Monthly units consumed")
            fig.update_traces(line_color=EMERALD)
            fig.update_layout(**_chart_layout())
            _plot(fig)
            circ = df(q(aggregate, "analytics_summary", [
                {"$match": {"source": "TSSPDCL_OpenCity"}},
                {"$group": {"_id": "$circle", "units_kwh": {"$sum": "$units_kwh"}}},
                {"$sort": {"units_kwh": -1}}, {"$limit": 15}]))
            fig2 = px.bar(circ, x="units_kwh", y="_id", orientation="h",
                          labels={"_id": "Circle", "units_kwh": "Units (kWh)"}, title="Top circles by units")
            fig2.update_layout(yaxis=dict(autorange="reversed"), **_chart_layout())
            _plot(fig2)

    st.divider()
    st.subheader("Bengaluru (BESCOM): annual EV-charging consumption")
    with loading("chart", "Loading Bengaluru consumption"):
        bes = df(q(find, "analytics_summary", {"source": {"$regex": "^BESCOM"}}, {"_id": 0}, ("fiscal_year", 1)))
        if bes.empty or not {"fiscal_year", "ht_units_kwh", "lt_units_kwh"} <= set(bes.columns):
            st.warning("No BESCOM data. Run: python -m ingestion.ingest_real --consumption-only")
        else:
            long = bes.melt(id_vars="fiscal_year", value_vars=["ht_units_kwh", "lt_units_kwh"],
                            var_name="tariff", value_name="units_kwh")
            fig3 = px.bar(long, x="fiscal_year", y="units_kwh", color="tariff", barmode="group",
                          labels={"fiscal_year": "Fiscal year", "units_kwh": "Units (kWh)"},
                          title="HT vs LT units by fiscal year")
            fig3.update_layout(**_chart_layout())
            _plot(fig3)
            st.dataframe(bes.drop(columns=[c for c in ("period_date", "source", "data_grain") if c in bes.columns]),
                         width="stretch")
    _footer()


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 9 — Live Monitor
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[8]:
    page_header("Live monitor", "New sessions and faults. Turn on auto-refresh to update every 5 s; generate "
               "traffic with `python scripts/simulate_live.py --rate 0.5 --duration 120`.")
    auto = st.toggle("Auto-refresh every 5 s", value=False)       # off by default: no background reruns
    # only this fragment reruns on the timer, not the whole page

    @st.fragment(run_every=5 if auto else None)
    def live_panel():
        with loading("kpi", "Loading live data", n=4, now=not st.session_state.get("_live_drawn")):
            s = live_sim.live_stats(db)
            k1, k2, k3, k4 = st.columns(4)
            k1.metric("Sessions in last hour", f"{s['sessions_last_hour']:,}")
            k2.metric("Open faults", f"{s['open_faults']:,}")
            k3.metric("Stations in maintenance", f"{s['stations_in_maintenance']:,}")
            k4.metric("Simulated sessions", f"{s['simulated_sessions']:,}")
            faults = df(fault_detection.open_faults(db, limit=20))
            if faults.empty:
                st.success("No open faults.")
            else:
                st.error(f"{len(faults)} open fault(s): 3+ failed/interrupted sessions on a connector within 24 h.")
                cols = [c for c in ["detected_at", "station_name", "city", "connector_type", "fault_type"] if c in faults]
                st.dataframe(faults[cols], width="stretch")
            st.subheader("Newest sessions")
            newest = df(live_sim.newest_sessions(db, 15))
            if newest.empty:
                st.info("No sessions yet.")
            else:
                st.dataframe(newest, width="stretch")
            if s["sessions_last_hour"] == 0:
                st.info("Nothing in the last hour. Start the simulator to see live updates.")
            st.caption(f"Refreshed {live_sim.utcnow():%H:%M:%S} UTC")
        st.session_state["_live_drawn"] = True      # later refreshes redraw in place, without a skeleton

    live_panel()
    _footer()


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 10 — Capacity Planning
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[9]:
    page_header("Capacity planning", "Where to add chargers: over-used, reliable stations are candidates. Synthetic data.")
    guard("charging_sessions", "stations")
    with st.expander("Formulas used"):
        st.markdown(
            "- **Utilization %** = station completed sessions / completed sessions of the busiest station in the "
            "same city x 100 (relative index). Under-used < 15, over-used >= 80.\n"
            f"- **Reliability** = `{olap.RELIABILITY_FORMULA}`; failure rate counts failed + interrupted over all "
            "the station's sessions; a repeated fault = 3+ failures on a connector within 24 h.\n"
            "- **Recommendation**: reliability < 50 -> repair first; over-used and reliability >= 80 -> add "
            "chargers; over-used and reliability < 80 -> fix reliability, then add; under-used -> promote or relocate.")
    with loading("table", "Loading capacity planning"):
        cap = df(q(olap.capacity_planning))
        if cap.empty:
            st.warning("No station data. Run the data generator first.")
        else:
            cap["station_id"] = cap["station_id"].astype(str)
            st.subheader("Per city")
            city = (cap.groupby("city").agg(stations=("station_id", "count"), sessions=("sessions", "sum"),
                    avg_utilization_pct=("utilization_pct", "mean"), over_used=("class", lambda s: int((s == "over_used").sum())),
                    under_used=("class", lambda s: int((s == "under_used").sum())),
                    avg_reliability=("reliability_score", "mean"), repeated_faults=("repeated_faults", "sum"))
                    .round(1).reset_index())
            st.dataframe(city, width="stretch", hide_index=True)
            figc = px.bar(city.rename(columns={"over_used": "Over-used", "under_used": "Under-used"}), x="city",
                          y=["Over-used", "Under-used"], barmode="group",
                          color_discrete_map={"Over-used": CORAL, "Under-used": EMERALD},   # over-used = the signal
                          labels={"city": "", "value": "Stations", "variable": ""},
                          title="Over-used vs under-used stations per city")
            figc.update_layout(**_chart_layout())
            _plot(figc)

            sel = st.multiselect("Filter by city", sorted(cap["city"].unique()))
            view = cap[cap["city"].isin(sel)] if sel else cap
            show = ["station", "city", "station_type", "sessions", "utilization_pct", "failure_rate_pct",
                    "repeated_faults", "reliability_score", "recommendation"]
            a, b = st.columns(2)
            with a:
                st.subheader("Candidates for more chargers")
                st.dataframe(view[view["recommendation"].isin(["Add chargers", "Fix reliability, then add chargers"])]
                             .head(15)[show], width="stretch", hide_index=True)
            with b:
                st.subheader("Most under-used")
                st.dataframe(view[view["class"] == "under_used"].sort_values("utilization_pct").head(15)[show],
                             width="stretch", hide_index=True)
            st.subheader("All stations")
            st.dataframe(view[show], width="stretch", hide_index=True)
            st.download_button("Download CSV", view.drop(columns=["station_id"]).to_csv(index=False),
                               file_name="capacity_planning.csv", mime="text/csv")
    _footer()


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 11 — Forecast and pricing
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[10]:
    page_header("Forecast and pricing", "Based on simulated charging sessions.")
    guard("charging_sessions")
    with loading("chart", "Loading daily energy"):
        wide = q(mv.daily_energy_by_city)
        if wide.empty:
            st.info("No session data.")
            stop()
        choice = st.selectbox("City", ["All cities"] + list(wide.columns))
        series = wide.sum(axis=1) if choice == "All cities" else wide[choice]

        st.subheader("30-day forecast of daily energy (kWh)")
        st.caption("Method: seasonal-naive. forecast = (mean of last 28 days) x (weekday index from the last 8 weeks). "
                   "Backtest: hide the last 30 days, forecast them, compare.")
        bt = fc.backtest(series, 30)
        m1, m2, m3 = st.columns(3)
        m1.metric("Backtest MAPE (method)", f"{bt['mape']:.1f}%")
        m2.metric("Backtest MAPE (flat baseline)", f"{bt['baseline_mape']:.1f}%")
        m3.metric("Forecast horizon", "30 days")
        future = fc.seasonal_naive_forecast(series, 30)
        hist = series.tail(120)
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=hist.index, y=hist.values, name="Actual", line=dict(color=EMERALD)))
        fig.add_trace(go.Scatter(x=bt["forecast"].index, y=bt["forecast"].values, name="Backtest forecast",
                                 line=dict(color=GREYGREEN, dash="dot")))
        fig.add_trace(go.Scatter(x=future.index, y=future.values, name="Forecast", line=dict(color=CORAL, dash="dash")))
        fig.update_layout(title=f"Daily energy: {choice}", xaxis_title="Date", yaxis_title="kWh", **_chart_layout())
        _plot(fig)
        if bt["mape"] > 25:
            st.info("High error: a single city has only a few sessions per day, so daily energy is very noisy. "
                    "'All cities' is much more predictable.")
        st.download_button("Download forecast CSV", future.rename("forecast_kwh").to_csv(),
                           file_name="forecast.csv", mime="text/csv")

    st.divider()
    st.subheader("Dynamic pricing suggestion (rule-based)")
    st.caption("Rules: load >= 1.25x the hourly average -> +10% price; >= 1.10x -> +5%; the quietest quarter of "
               "hours (and <= 0.7x) -> -10%; otherwise no change.")
    elast = st.slider("Assumed price elasticity of demand", -1.5, 0.0, fc.DEFAULT_ELASTICITY, 0.1,
                      help="Assumption, not measured. -0.5 means a +10% price lowers demand by 5%.")
    with loading("table", "Loading hourly profile"):
        hourly, days = q(fc.hourly_profile, None if choice == "All cities" else choice)
        pt = fc.pricing_table(hourly, days, elast)
        st.dataframe(pt.rename(columns={"est_revenue_change_per_day": "ESTIMATED revenue change / day (INR)"}),
                     width="stretch")
        st.metric("Estimated net revenue change per day (INR)", f"{pt['est_revenue_change_per_day'].sum():,.0f}")
        st.caption("This is an estimate that depends entirely on the elasticity assumption above")
    _footer()
