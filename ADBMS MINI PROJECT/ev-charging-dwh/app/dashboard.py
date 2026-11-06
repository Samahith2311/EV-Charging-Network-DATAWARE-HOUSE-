"""
EV Charging Network Analytics — Streamlit Dashboard
Run: streamlit run app/dashboard.py  (from ev-charging-dwh/)
"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import streamlit as st
import plotly.express as px
import plotly.graph_objects as go
import pandas as pd
from calendar import monthrange
from datetime import date, datetime, time as dtime, timedelta
from pymongo import MongoClient
from dotenv import load_dotenv

from pipelines import olap, spatial, fault_detection, performance as perf
from services import live_sim
from pipelines import forecast as fc

load_dotenv()

# ── Page config ───────────────────────────────────────────────────────────────

st.set_page_config(
    page_title="EV Charging Network Analytics",
    page_icon="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'><rect width='32' height='32' rx='6' fill='%2300C853'/><path d='M18 4l-8 14h7l-1 10 9-14h-7l1-10z' fill='white'/></svg>",
    layout="wide",
    initial_sidebar_state="expanded",
)

ACCENT  = "#00C853"
DANGER  = "#FF3B30"
WARNING = "#FF9500"
NEUTRAL = "#636EFA"

# ── Global CSS ────────────────────────────────────────────────────────────────

st.markdown("""
<meta name="description" content="EV Charging Network Analytics — real-time data warehouse dashboard for India's EV charging infrastructure. Spatial, temporal and fault analytics powered by MongoDB.">
<meta name="viewport" content="width=device-width, initial-scale=1">

<style>
/* ── Reset overflow ── */
html, body, [data-testid="stAppViewContainer"] {
    overflow-x: hidden !important;
    max-width: 100vw;
}
[data-testid="stSidebar"] { min-width: 200px !important; max-width: 260px !important; }

/* ── Metric cards ── */
[data-testid="stMetric"] {
    background: #1E1E2E;
    border-radius: 10px;
    padding: 12px 16px;
    border-left: 3px solid #00C853;
    min-width: 0;
    word-break: break-word;
}
[data-testid="stMetricLabel"] { font-size: 0.75rem; color: #aaa; }
[data-testid="stMetricValue"] { font-size: 1.4rem; font-weight: 700; }

/* ── Block container ── */
.block-container { padding-top: 1.2rem; padding-left: 1rem; padding-right: 1rem; }

/* ── Buttons ── */
.stButton > button {
    border-radius: 6px;
    font-weight: 600;
    min-height: 44px;
    width: 100%;
    transition: opacity 0.15s;
}
.stButton > button:hover { opacity: 0.85; }

/* ── Tables ── */
[data-testid="stDataFrame"] { width: 100% !important; overflow-x: auto; }

/* ── Logo link in sidebar ── */
.sidebar-logo {
    display: block;
    text-decoration: none;
    background: #00C853;
    color: #000 !important;
    font-weight: 800;
    font-size: 1rem;
    padding: 10px 14px;
    border-radius: 8px;
    margin-bottom: 16px;
    text-align: center;
    letter-spacing: 0.02em;
}
.sidebar-logo:hover { background: #00a846; }

/* ── Footer ── */
.app-footer {
    margin-top: 48px;
    padding: 20px 0 8px;
    border-top: 1px solid #2a2a3e;
    color: #666;
    font-size: 0.78rem;
    text-align: center;
}
.app-footer a { color: #00C853; text-decoration: none; }
.app-footer a:hover { text-decoration: underline; }

/* ── Mobile ── */
@media (max-width: 768px) {
    [data-testid="stMetricValue"] { font-size: 1.1rem; }
    .block-container { padding-left: 0.5rem; padding-right: 0.5rem; }
    [data-testid="stSidebar"] { min-width: 0 !important; }
    /* Stack columns on mobile */
    [data-testid="column"] { min-width: 100% !important; flex: 1 1 100% !important; }
    /* Prevent chart overflow */
    .js-plotly-plot, .plotly { max-width: 100% !important; overflow: hidden; }
    /* Touch-size inputs */
    input, select, .stSelectbox { min-height: 44px; }
}

/* ── Tablet ── */
@media (min-width: 769px) and (max-width: 1024px) {
    [data-testid="stMetricValue"] { font-size: 1.2rem; }
    .block-container { padding-left: 0.75rem; padding-right: 0.75rem; }
}
</style>
""", unsafe_allow_html=True)

# ── DB connection ─────────────────────────────────────────────────────────────

def _setting(name, default=None):
    """st.secrets (Streamlit Cloud / .streamlit/secrets.toml) first, then the environment / .env."""
    try:
        if name in st.secrets:
            return st.secrets[name]
    except Exception:       # no secrets file configured
        pass
    return os.getenv(name, default)


@st.cache_resource
def get_db():
    client = MongoClient(_setting("MONGO_URI", "mongodb://localhost:27017"), serverSelectionTimeoutMS=8000)
    return client[_setting("DB_NAME", "ev_charging_dw")]

try:
    db = get_db()
    db.command("ping")
except Exception as e:
    # type only: the message can contain host names; never print the connection string
    st.error(f"Database connection failed ({type(e).__name__}). Check MONGO_URI in st.secrets or .env.")
    st.stop()

# ── Sidebar ───────────────────────────────────────────────────────────────────

PAGES = [
    "Overview",
    "Time Analytics",
    "Peak Load",
    "Station Utilization",
    "Geospatial Map",
    "Fault Monitoring",
    "Performance",
    "Real Consumption",
    "Live Monitor",
    "Capacity Planning",
    "Forecast",
]

with st.sidebar:
    st.markdown(
        '<a class="sidebar-logo" href="/" target="_self">EV Charging Analytics</a>',
        unsafe_allow_html=True,
    )
    page = st.radio("Navigate", PAGES, label_visibility="collapsed")
    st.divider()
    st.caption("EV Charging Network Analytics")
    st.caption("ADBMS Mini Project")


def df(data):
    return pd.DataFrame(data) if data else pd.DataFrame()


def _chart_layout():
    return dict(plot_bgcolor="#0E1117", paper_bgcolor="#0E1117", font_color="#fff",
                margin=dict(l=8, r=8, t=40, b=8))


def _footer():
    st.markdown("""
    <div class="app-footer">
      EV Charging Network Analytics &mdash; ADBMS Mini Project &nbsp;|&nbsp;
      <a href="https://github.com/Samahith2311/EV-Charging-Network-DATAWARE-HOUSE-" target="_blank" rel="noopener">GitHub</a>
      &nbsp;|&nbsp; Data: BEE India, TSSPDCL, BESCOM
    </div>
    """, unsafe_allow_html=True)


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 1 — Overview
# ═════════════════════════════════════════════════════════════════════════════

if page == PAGES[0]:
    st.title("EV Charging Network — Overview")
    st.caption("Live statistics from the MongoDB data warehouse.")

    rng = st.date_input("Date range", value=(date(2022, 1, 1), date(2024, 12, 31)),
                        min_value=date(2022, 1, 1), max_value=date(2024, 12, 31))
    if len(rng) != 2:
        st.info("Pick an end date to apply the range.")
        st.stop()
    kpi = olap.kpi_overview(db, datetime.combine(rng[0], dtime.min),
                            datetime.combine(rng[1] + timedelta(days=1), dtime.min))
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Total Sessions",     f"{kpi.get('total_sessions', 0):,}")
    c2.metric("Total Energy (kWh)", f"{kpi.get('total_energy_kwh', 0):,.0f}")
    c3.metric("Total Revenue (INR)",f"Rs {kpi.get('total_revenue_inr', 0):,.0f}")
    c4.metric("Active Stations",    f"{kpi.get('active_stations', 0):,}")

    c5, c6, c7, c8 = st.columns(4)
    c8.metric("Open Faults", f"{db['charger_faults'].count_documents({'resolved': False}):,}")
    c5.metric("Failed / Interrupted Sessions", f"{kpi.get('total_faults', 0):,}")
    c6.metric("Avg Duration (min)",  f"{kpi.get('avg_duration_min', 0):.1f}")
    c7.metric("Avg Energy / Session",f"{kpi.get('avg_energy_kwh', 0):.2f} kWh")

    st.divider()
    st.subheader("Real Data Imported")
    rc1, rc2, rc3, rc4 = st.columns(4)
    rc1.metric("BEE Stations (real)",        f"{db['stations'].count_documents({'source':'BEE_2024'}):,}")
    rc2.metric("Hyderabad Monthly Records",  f"{db['analytics_summary'].count_documents({'source':'TSSPDCL_OpenCity'}):,}")
    rc3.metric("BESCOM Annual Records",      f"{db['analytics_summary'].count_documents({'source': {'$regex': '^BESCOM'}}):,}")
    rc4.metric("Synthetic Stations",         f"{db['stations'].count_documents({'source':'synthetic'}):,}")

    st.divider()
    st.subheader("Sessions by City")
    city_df = df(olap.city_rollup(db))
    if not city_df.empty:
        city_df.rename(columns={"_id": "city"}, inplace=True)
        fig = px.bar(city_df, x="city", y="sessions", color="energy_kwh",
                     color_continuous_scale="Greens",
                     labels={"sessions": "Sessions", "energy_kwh": "Energy (kWh)"},
                     title="Completed Sessions per City")
        fig.update_layout(**_chart_layout())
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.warning("No session data found. Run the data generator first.")

    _footer()


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 2 — Time Analytics
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[1]:
    st.title("Time Analytics")
    st.caption("Charging session patterns over time.")
    tab1, tab2, tab3, tab4, tab5 = st.tabs(["Hourly", "Daily", "Monthly", "7-Day Rolling", "Drill-down"])

    with tab5:
        st.caption("OLAP drill-down: year, then month, then day, then hour.")
        d1, d2, d3 = st.columns(3)
        year = d1.selectbox("Year", [2022, 2023, 2024], index=2)
        month = d2.selectbox("Month", ["All"] + list(range(1, 13)))
        day = None
        if month != "All":
            day = d3.selectbox("Day", ["All"] + list(range(1, monthrange(year, month)[1] + 1)))
        m = None if month == "All" else month
        dd = None if day in (None, "All") else day
        level = "month" if m is None else "day" if dd is None else "hour"
        rows = df(olap.drill_down(db, year, m, dd))
        if not rows.empty:
            rows["period"] = pd.to_datetime(rows["_id"])
            fig = px.bar(rows, x="period", y="sessions", color="energy_kwh", color_continuous_scale="Teal",
                         title=f"Sessions per {level}" + (f" in {year}" if m is None else f" in {year}-{m:02d}"
                                                          + ("" if dd is None else f"-{dd:02d}")))
            fig.update_layout(**_chart_layout())
            st.plotly_chart(fig, use_container_width=True)
            st.dataframe(rows.drop(columns=["_id"]), use_container_width=True)
        else:
            st.info("No sessions in this period.")

    with tab1:
        data = df(olap.sessions_by_hour(db))
        if not data.empty:
            data["hour"] = data["_id"].apply(lambda x: x["hour"])
            fig = px.bar(data, x="hour", y="sessions", color="energy_kwh",
                         color_continuous_scale="Teal",
                         labels={"hour": "Hour of Day", "sessions": "Sessions"},
                         title="Sessions by Hour of Day")
            fig.update_layout(**_chart_layout())
            st.plotly_chart(fig, use_container_width=True)
        else:
            st.info("No hourly data available.")

    with tab2:
        data = df(olap.sessions_by_day(db))
        if not data.empty:
            data["date"] = pd.to_datetime(data["_id"])
            data = data.sort_values("date")
            fig = px.line(data, x="date", y="sessions",
                          labels={"date": "Date", "sessions": "Sessions"},
                          title="Daily Session Count")
            fig.update_traces(line_color=ACCENT)
            fig.update_layout(**_chart_layout())
            st.plotly_chart(fig, use_container_width=True)
            fig2 = px.area(data, x="date", y="energy_kwh",
                           labels={"date": "Date", "energy_kwh": "Energy (kWh)"},
                           title="Daily Energy Dispensed (kWh)")
            fig2.update_traces(fillcolor="rgba(0,200,83,0.2)", line_color=ACCENT)
            fig2.update_layout(**_chart_layout())
            st.plotly_chart(fig2, use_container_width=True)
        else:
            st.info("No daily data available.")

    with tab3:
        data = df(olap.sessions_by_month(db))
        if not data.empty:
            data["month"] = data["_id"].apply(lambda x: f"{x['year']}-{x['month']:02d}")
            fig = px.bar(data.sort_values("month"), x="month",
                         y=["sessions", "revenue_inr"], barmode="group",
                         labels={"month": "Month", "value": "Value"},
                         title="Monthly Sessions and Revenue")
            fig.update_layout(**_chart_layout())
            st.plotly_chart(fig, use_container_width=True)
        else:
            st.info("No monthly data available.")

    with tab4:
        data = df(olap.window_7day_avg(db))
        if not data.empty:
            data["date"] = pd.to_datetime(data["_id"])
            fig = go.Figure()
            fig.add_trace(go.Bar(x=data["date"], y=data["daily_revenue"],
                                 name="Daily Revenue",
                                 marker_color="rgba(0,200,83,0.4)"))
            fig.add_trace(go.Scatter(x=data["date"], y=data["rolling_7d_revenue"],
                                     name="7-Day Rolling Average",
                                     line=dict(color=ACCENT, width=2)))
            fig.update_layout(title="Revenue: Daily vs 7-Day Rolling Average",
                              xaxis_title="Date", yaxis_title="Revenue (INR)",
                              **_chart_layout())
            st.plotly_chart(fig, use_container_width=True)
        else:
            st.info("No rolling average data available.")

    _footer()


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 3 — Peak Load Heatmap
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[2]:
    st.title("Peak Load — Hour vs Weekday Heatmap")
    st.caption("Identify peak demand periods across the week.")
    data = df(olap.peak_heatmap(db))
    if not data.empty:
        data["weekday"] = data["_id"].apply(lambda x: x["weekday"])
        data["hour"]    = data["_id"].apply(lambda x: x["hour"])
        DAY   = {1: "Sun", 2: "Mon", 3: "Tue", 4: "Wed", 5: "Thu", 6: "Fri", 7: "Sat"}
        ORDER = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        data["day"] = data["weekday"].map(DAY)

        pivot = data.pivot_table(index="day", columns="hour",
                                  values="sessions", aggfunc="sum").fillna(0)
        pivot = pivot.reindex([d for d in ORDER if d in pivot.index])
        fig = px.imshow(pivot, color_continuous_scale="YlOrRd",
                        labels=dict(x="Hour", y="Day", color="Sessions"),
                        title="Sessions: Weekday vs Hour", aspect="auto")
        fig.update_layout(**_chart_layout())
        st.plotly_chart(fig, use_container_width=True)

        pivot_e = data.pivot_table(index="day", columns="hour",
                                    values="energy_kwh", aggfunc="sum").fillna(0)
        pivot_e = pivot_e.reindex([d for d in ORDER if d in pivot_e.index])
        fig2 = px.imshow(pivot_e, color_continuous_scale="Greens",
                         labels=dict(x="Hour", y="Day", color="kWh"),
                         title="Energy (kWh): Weekday vs Hour", aspect="auto")
        fig2.update_layout(**_chart_layout())
        st.plotly_chart(fig2, use_container_width=True)
    else:
        st.warning("No peak load data available.")

    _footer()


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 4 — Station Utilization
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[3]:
    st.title("Station Utilization")
    st.caption("Top performing stations by sessions and revenue.")
    limit = st.slider("Number of stations to show", 5, 50, 20)
    f1, f2, f3 = st.columns(3)
    sel_cities = f1.multiselect("City (slice/dice)", sorted(db["charging_sessions"].distinct("station_city")))
    sel_types = f2.multiselect("Connector type", sorted(db["charging_sessions"].distinct("connector_type")))
    wk = f3.radio("Days", ["All", "Weekend", "Weekday"], horizontal=True)
    data = df(olap.station_utilization(db, limit=limit, cities=sel_cities, connector_types=sel_types,
                                       weekend={"All": None, "Weekend": True, "Weekday": False}[wk]))

    if not data.empty:
        st.download_button("Download CSV", data.drop(columns=["_id"]).to_csv(index=False),
                           file_name="station_utilization.csv", mime="text/csv")
        data["label"] = data.apply(
            lambda r: r.get("station_name") or str(r["_id"]), axis=1)
        col1, col2 = st.columns(2)
        with col1:
            fig = px.bar(data, x="sessions", y="label", orientation="h",
                         color="energy_kwh", color_continuous_scale="Teal",
                         labels={"sessions": "Sessions", "label": "Station"},
                         title=f"Top {limit} Stations by Sessions")
            fig.update_layout(yaxis=dict(autorange="reversed"), **_chart_layout())
            st.plotly_chart(fig, use_container_width=True)
        with col2:
            fig2 = px.bar(data, x="revenue_inr", y="label", orientation="h",
                          color="avg_duration_min", color_continuous_scale="Purples",
                          labels={"revenue_inr": "Revenue (INR)", "label": "Station"},
                          title=f"Top {limit} Stations by Revenue")
            fig2.update_layout(yaxis=dict(autorange="reversed"), **_chart_layout())
            st.plotly_chart(fig2, use_container_width=True)
    else:
        st.warning("No station utilization data available.")

    st.divider()
    st.subheader("Connector Type Breakdown")
    cdata = df(olap.connector_type_breakdown(db))
    if not cdata.empty:
        cdata.rename(columns={"_id": "type"}, inplace=True)
        fig3 = px.pie(cdata, names="type", values="sessions",
                      color_discrete_sequence=px.colors.qualitative.Bold,
                      title="Sessions by Connector Type")
        fig3.update_layout(paper_bgcolor="#0E1117", font_color="#fff",
                           margin=dict(l=8, r=8, t=40, b=8))
        st.plotly_chart(fig3, use_container_width=True)
    else:
        st.info("No connector type data available.")

    _footer()


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 5 — Geospatial Map
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[4]:
    st.title("Geospatial Map")
    st.caption("Real BEE India charging station locations. Use scroll or +/- buttons to zoom.")

    state_filter = st.selectbox("Filter by state", ["All"] + [
        "Karnataka", "Telangana", "Maharashtra", "Delhi",
        "Tamil Nadu", "Gujarat", "West Bengal", "Rajasthan",
        "Andhra Pradesh", "Kerala", "Uttar Pradesh",
    ])
    colour_by = st.radio("Colour stations by", ["Status", "Utilization (synthetic stations)"], horizontal=True)
    util_mode = colour_by.startswith("Util")
    stations = [] if util_mode else spatial.all_stations_geo(
        db, state=None if state_filter == "All" else state_filter)

    if util_mode:
        util = df(olap.station_utilization_pct(db)).rename(columns={"_id": "station_id"})
        locs = {s["_id"]: s for s in db["stations"].find({"_id": {"$in": list(util["station_id"])}},
                                                          {"name": 1, "location": 1})}
        util["lat"] = util["station_id"].map(lambda i: locs[i]["location"]["coordinates"][1])
        util["lon"] = util["station_id"].map(lambda i: locs[i]["location"]["coordinates"][0])
        util["name"] = util["station_id"].map(lambda i: locs[i]["name"])
        fig = px.scatter_mapbox(util, lat="lat", lon="lon", color="utilization_pct",
                                color_continuous_scale="RdYlGn", range_color=(0, 100),
                                hover_name="name", hover_data={"city": True, "sessions": True, "class": True,
                                                               "lat": False, "lon": False},
                                mapbox_style="open-street-map", zoom=4, center={"lat": 20.5, "lon": 78.9},
                                title="Station utilization (% of busiest station in the same city)")
        fig.update_layout(margin={"r": 0, "t": 40, "l": 0, "b": 0}, height=580,
                          paper_bgcolor="#0E1117", font_color="#fff")
        st.plotly_chart(fig, use_container_width=True, config={"scrollZoom": True})
    elif stations:
        sdf = pd.DataFrame([{
            "name":       s.get("name", ""),
            "city":       s.get("city", ""),
            "state":      s.get("state", ""),
            "operator":   s.get("operator", ""),
            "status":     s.get("status", "active"),
            "max_kw":     s.get("max_power_kw"),
            "connectors": s.get("total_connectors"),
            "lat": s["location"]["coordinates"][1],
            "lon": s["location"]["coordinates"][0],
        } for s in stations if s.get("location")])

        sdf = sdf.dropna(subset=["lat", "lon"])
        if not sdf.empty:
            fig = px.scatter_mapbox(
                sdf,
                lat="lat", lon="lon", color="status",
                size_max=14,
                hover_name="name",
                hover_data={"city": True, "operator": True, "max_kw": True,
                            "connectors": True, "lat": False, "lon": False},
                color_discrete_map={"active": ACCENT, "inactive": WARNING,
                                    "maintenance": DANGER},
                mapbox_style="open-street-map",
                zoom=4.5, center={"lat": 20.5, "lon": 78.9},
                title=f"EV Charging Stations — {state_filter}",
            )
            fig.update_layout(margin={"r": 0, "t": 40, "l": 0, "b": 0},
                              height=580, paper_bgcolor="#0E1117",
                              dragmode="zoom", font_color="#fff")
            st.plotly_chart(fig, use_container_width=True,
                            config={"scrollZoom": True, "displayModeBar": True,
                                    "modeBarButtonsToAdd": ["zoomin2d", "zoomout2d"]})
            st.caption(f"{len(sdf):,} stations shown.")
        else:
            st.warning("No valid station coordinates found for this filter.")
    else:
        st.error("No station data in the database. Run: python -m ingestion.ingest_real --bee-only")

    st.divider()
    st.subheader("Find Nearest Available Charger")
    st.caption("Enter coordinates and radius to find the closest available station.")
    c1, c2, c3 = st.columns(3)
    lat_in = c1.number_input("Latitude",  value=12.9716, format="%.6f",
                              help="Decimal degrees (e.g. 12.9716 for Bengaluru)")
    lon_in = c2.number_input("Longitude", value=77.5946, format="%.6f",
                              help="Decimal degrees (e.g. 77.5946 for Bengaluru)")
    radius = c3.slider("Radius (km)", 1, 50, 10)

    if st.button("Search Nearest Charger"):
        if not (-90 <= lat_in <= 90 and -180 <= lon_in <= 180):
            st.error("Invalid coordinates. Latitude must be -90 to 90, longitude -180 to 180.")
        else:
            with st.spinner("Searching..."):
                results = spatial.nearest_available_stations(
                    db, lon_in, lat_in, radius_km=radius)
            if results:
                rdf = pd.DataFrame([{
                    "Station Name": r.get("name", ""),
                    "City":         r.get("city", ""),
                    "Distance (km)":round(r.get("distance_km", 0), 2),
                    "Available Connectors": r.get("available_connectors", 0),
                    "Max Power (kW)": r.get("max_power_kw"),
                } for r in results])
                st.success(f"Found {len(rdf)} station(s) within {radius} km.")
                st.dataframe(rdf, use_container_width=True)
            else:
                st.warning(f"No available chargers within {radius} km of the selected location.")

    _footer()


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 6 — Fault Monitoring
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[5]:
    st.title("Fault Monitoring")
    st.caption("Active charger faults detected by the database scan pipeline.")

    col1, col2 = st.columns([2, 1])

    with col1:
        open_f = df(fault_detection.open_faults(db, limit=200))
        if not open_f.empty:
            open_f["detected_at"] = pd.to_datetime(open_f["detected_at"])
            st.subheader(f"Open Faults: {len(open_f)}")
            display_cols = [c for c in ["detected_at", "station_name", "city",
                                         "connector_type", "power_kw", "fault_type"]
                            if c in open_f.columns]
            st.dataframe(open_f[display_cols], use_container_width=True)
        else:
            st.success("All systems operational — no open faults.")

    with col2:
        summary = df(fault_detection.fault_summary(db))
        if not summary.empty:
            summary["city"]     = summary["_id"].apply(lambda x: x.get("city", "Unknown"))
            summary["type"]     = summary["_id"].apply(lambda x: x.get("fault_type", "Unknown"))
            summary["resolved"] = summary["_id"].apply(lambda x: x.get("resolved", False))
            open_summary = summary[~summary["resolved"]]
            if not open_summary.empty:
                fig = px.bar(open_summary, x="city", y="count", color="type",
                             title="Open Faults by City",
                             labels={"count": "Fault Count", "city": "City"},
                             color_discrete_sequence=[DANGER, WARNING, NEUTRAL])
                fig.update_layout(**_chart_layout())
                st.plotly_chart(fig, use_container_width=True)
            else:
                st.info("No open faults to chart.")

    st.divider()
    if st.button("Run Fault Detection Scan"):
        with st.spinner("Scanning charging sessions for fault patterns..."):
            try:
                n = fault_detection.scan_and_detect(db)
                if n > 0:
                    st.success(f"Scan complete. {n} new fault(s) detected and recorded.")
                else:
                    st.success("Scan complete. No new faults detected.")
                st.rerun()
            except Exception as e:
                st.error(f"Fault scan failed: {e}")

    _footer()


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 7 — Performance
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[6]:
    st.title("Query Performance")
    st.caption("Real MongoDB executionStats — index vs collection scan benchmarks.")

    st.subheader("Optimisation experiment (A baseline, B indexes, C time-series, D materialized view)")
    perf_csv = os.path.join(os.path.dirname(__file__), "..", "report", "results", "perf_results.csv")
    if os.path.exists(perf_csv):
        pr = pd.read_csv(perf_csv)
        st.dataframe(pr, use_container_width=True)
        figp = px.bar(pr, x="query", y="exec_ms", color="config", barmode="group", log_y=True,
                      labels={"exec_ms": "execution time (ms, log scale)"}, title="Query time by configuration")
        figp.update_layout(**_chart_layout())
        st.plotly_chart(figp, use_container_width=True)
    else:
        st.info("No results yet. Run: python scripts/run_experiment.py")
    st.divider()

    if st.button("Run Performance Benchmarks"):
        with st.spinner("Running explain() benchmarks — this may take a few seconds..."):
            try:
                results = perf.run_all(db)
                for r in results:
                    st.subheader(r["query"])
                    keys = [k for k in r if k != "query"]
                    cols = st.columns(len(keys))
                    for col, key in zip(cols, keys):
                        s = r[key]
                        col.markdown(f"**{key.replace('_', ' ').title()}**")
                        col.metric("Time (ms)",     s.get("time_ms", "N/A"))
                        col.metric("Docs Examined", s.get("docs_examined", "N/A"))
                        col.metric("Keys Examined", s.get("keys_examined", "N/A"))
                        col.metric("Docs Returned", s.get("docs_returned", "N/A"))
                        if s.get("winning_plan"):
                            col.code(s["winning_plan"])
                    st.divider()
                st.success("Benchmarks complete.")
            except Exception as e:
                st.error(f"Benchmark failed: {e}")
    else:
        st.info("Click **Run Performance Benchmarks** to execute real MongoDB explain() queries.")

    st.divider()
    st.subheader("Rebuild Materialized Analytics")
    st.caption("Re-runs all $merge pipelines to refresh the analytics_summary collection.")
    if st.button("Refresh analytics_summary"):
        try:
            from pipelines.materialize import refresh_all
            with st.spinner("Running $merge pipelines..."):
                total = refresh_all(db)
            from pipelines.views import refresh_all_views
            counts = refresh_all_views(db)
            st.success(f"Refresh complete. analytics_summary has {total:,} documents; views: {counts}")
        except Exception as e:
            st.error(f"Refresh failed: {e}")

    _footer()


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 8 — Real Consumption (Hyderabad TSSPDCL, BESCOM)
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[7]:
    st.title("Real Consumption")
    st.caption("Open data: TSSPDCL (Hyderabad EV-charging electricity category) and BESCOM (Bengaluru annual).")
    src = db["analytics_summary"]

    hyd = df(list(src.aggregate([
        {"$match": {"source": "TSSPDCL_OpenCity"}},
        {"$group": {"_id": "$period", "units_kwh": {"$sum": "$units_kwh"},
                    "services": {"$sum": "$billed_services"}, "locations": {"$sum": 1}}},
        {"$sort": {"_id": 1}}])))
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
        fig.update_traces(line_color=ACCENT)
        fig.update_layout(**_chart_layout())
        st.plotly_chart(fig, use_container_width=True)
        circ = df(list(src.aggregate([
            {"$match": {"source": "TSSPDCL_OpenCity"}},
            {"$group": {"_id": "$circle", "units_kwh": {"$sum": "$units_kwh"}}},
            {"$sort": {"units_kwh": -1}}, {"$limit": 15}])))
        fig2 = px.bar(circ, x="units_kwh", y="_id", orientation="h",
                      labels={"_id": "Circle", "units_kwh": "Units (kWh)"}, title="Top circles by units")
        fig2.update_layout(yaxis=dict(autorange="reversed"), **_chart_layout())
        st.plotly_chart(fig2, use_container_width=True)

    st.divider()
    st.subheader("Bengaluru (BESCOM): annual EV-charging consumption")
    bes = df(list(src.find({"source": {"$regex": "^BESCOM"}}, {"_id": 0}).sort("fiscal_year", 1)))
    if bes.empty:
        st.warning("No BESCOM data. Run: python -m ingestion.ingest_real --consumption-only")
    else:
        long = bes.melt(id_vars="fiscal_year", value_vars=["ht_units_kwh", "lt_units_kwh"],
                        var_name="tariff", value_name="units_kwh")
        fig3 = px.bar(long, x="fiscal_year", y="units_kwh", color="tariff", barmode="group",
                      labels={"fiscal_year": "Fiscal year", "units_kwh": "Units (kWh)"},
                      title="HT vs LT units by fiscal year")
        fig3.update_layout(**_chart_layout())
        st.plotly_chart(fig3, use_container_width=True)
        st.dataframe(bes.drop(columns=[c for c in ("period_date", "source", "data_grain") if c in bes.columns]),
                     use_container_width=True)
    _footer()


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 9 — Live Monitor
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[8]:
    st.title("Live Monitor")
    st.caption("Auto-refreshing view of new sessions and faults. Generate traffic with "
               "`python scripts/simulate_live.py --rate 0.5 --duration 120`.")
    auto = st.toggle("Auto-refresh every 5 s", value=True)

    @st.fragment(run_every=5 if auto else None)
    def live_panel():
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
            st.dataframe(faults[cols], use_container_width=True)
        st.subheader("Newest sessions")
        newest = df(live_sim.newest_sessions(db, 15))
        if newest.empty:
            st.info("No sessions yet.")
        else:
            st.dataframe(newest, use_container_width=True)
        if s["sessions_last_hour"] == 0:
            st.info("Nothing in the last hour. Start the simulator to see live updates.")
        st.caption(f"Refreshed {live_sim.utcnow():%H:%M:%S} UTC")

    live_panel()
    _footer()


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 10 — Capacity Planning
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[9]:
    st.title("Capacity Planning")
    st.caption("Where to add chargers: over-used, reliable stations are candidates. Synthetic data.")
    with st.expander("Formulas used"):
        st.markdown(
            "- **Utilization %** = station completed sessions / completed sessions of the busiest station in the "
            "same city x 100 (relative index). Under-used < 15, over-used >= 80.\n"
            f"- **Reliability** = `{olap.RELIABILITY_FORMULA}`; failure rate counts failed + interrupted over all "
            "the station's sessions; a repeated fault = 3+ failures on a connector within 24 h.\n"
            "- **Recommendation**: reliability < 50 -> repair first; over-used and reliability >= 80 -> add "
            "chargers; over-used and reliability < 80 -> fix reliability, then add; under-used -> promote or relocate.")
    cap = df(olap.capacity_planning(db))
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
        st.dataframe(city, use_container_width=True)
        figc = px.bar(city, x="city", y=["over_used", "under_used"], barmode="group",
                      title="Over-used vs under-used stations per city")
        figc.update_layout(**_chart_layout())
        st.plotly_chart(figc, use_container_width=True)

        sel = st.multiselect("Filter by city", sorted(cap["city"].unique()))
        view = cap[cap["city"].isin(sel)] if sel else cap
        show = ["station", "city", "station_type", "sessions", "utilization_pct", "failure_rate_pct",
                "repeated_faults", "reliability_score", "recommendation"]
        a, b = st.columns(2)
        with a:
            st.subheader("Candidates for more chargers")
            st.dataframe(view[view["recommendation"].isin(["Add chargers", "Fix reliability, then add chargers"])]
                         .head(15)[show], use_container_width=True)
        with b:
            st.subheader("Most under-used")
            st.dataframe(view[view["class"] == "under_used"].sort_values("utilization_pct").head(15)[show],
                         use_container_width=True)
        st.subheader("All stations")
        st.dataframe(view[show], use_container_width=True)
        st.download_button("Download CSV", view.drop(columns=["station_id"]).to_csv(index=False),
                           file_name="capacity_planning.csv", mime="text/csv")
    _footer()


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 11 — Forecast and pricing
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[10]:
    st.title("Demand Forecast and Pricing")
    st.warning("The charging sessions are synthetic. This page demonstrates the method; it does not predict "
               "real demand.")
    wide = fc.daily_energy_by_city(db)
    if wide.empty:
        st.info("No session data.")
        st.stop()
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
    fig.add_trace(go.Scatter(x=hist.index, y=hist.values, name="Actual", line=dict(color=ACCENT)))
    fig.add_trace(go.Scatter(x=bt["forecast"].index, y=bt["forecast"].values, name="Backtest forecast",
                             line=dict(color=WARNING, dash="dot")))
    fig.add_trace(go.Scatter(x=future.index, y=future.values, name="Forecast", line=dict(color=NEUTRAL, dash="dash")))
    fig.update_layout(title=f"Daily energy: {choice}", xaxis_title="Date", yaxis_title="kWh", **_chart_layout())
    st.plotly_chart(fig, use_container_width=True)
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
    hourly, days = fc.hourly_profile(db, None if choice == "All cities" else choice)
    pt = fc.pricing_table(hourly, days, elast)
    st.dataframe(pt.rename(columns={"est_revenue_change_per_day": "ESTIMATED revenue change / day (INR)"}),
                 use_container_width=True)
    st.metric("Estimated net revenue change per day (INR)", f"{pt['est_revenue_change_per_day'].sum():,.0f}")
    st.caption("This is an estimate that depends entirely on the elasticity assumption above.")
    _footer()
