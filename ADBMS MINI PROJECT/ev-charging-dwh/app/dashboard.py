"""
EV Charging Network Analytics — Streamlit Dashboard
Run: streamlit run app/dashboard.py  (from ev-charging-dwh/)

Pages: Overview · Time Analytics · Peak Load · Station Utilization ·
       Geospatial Map · Fault Monitoring · Performance
"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import streamlit as st
import plotly.express as px
import plotly.graph_objects as go
import pandas as pd
from pymongo import MongoClient
from dotenv import load_dotenv

from pipelines import olap, spatial, fault_detection, performance as perf

load_dotenv()

# ── Config ────────────────────────────────────────────────────────────────────

st.set_page_config(
    page_title="EV Charging Analytics",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded",
)

ACCENT  = "#00C853"
DANGER  = "#FF3B30"
WARNING = "#FF9500"
NEUTRAL = "#636EFA"

st.markdown("""
<style>
[data-testid="stMetric"] {
    background: #1E1E2E;
    border-radius: 10px;
    padding: 12px 16px;
    border-left: 3px solid #00C853;
}
[data-testid="stMetricLabel"] { font-size: 0.78rem; color: #aaa; }
[data-testid="stMetricValue"] { font-size: 1.6rem; font-weight: 700; }
.block-container { padding-top: 1.5rem; }
</style>
""", unsafe_allow_html=True)

# ── DB connection (cached) ────────────────────────────────────────────────────

@st.cache_resource
def get_db():
    client = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"))
    return client[os.getenv("DB_NAME", "ev_charging_dw")]

db = get_db()

# ── Sidebar ───────────────────────────────────────────────────────────────────

PAGES = [
    "⚡ Overview",
    "📈 Time Analytics",
    "🔥 Peak Load",
    "🏭 Station Utilization",
    "🗺️ Geospatial Map",
    "🔧 Fault Monitoring",
    "⚙️ Performance",
]
page = st.sidebar.radio("Navigate", PAGES, label_visibility="collapsed")
st.sidebar.markdown("---")
st.sidebar.caption("EV Charging Network Analytics · ADBMS Mini Project")


def df(data):
    return pd.DataFrame(data) if data else pd.DataFrame()


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 1 — Overview
# ═════════════════════════════════════════════════════════════════════════════

if page == PAGES[0]:
    st.title("⚡ EV Charging Network — Overview")

    kpi = olap.kpi_overview(db)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Total Sessions",       f"{kpi.get('total_sessions',0):,}")
    c2.metric("Total Energy (kWh)",   f"{kpi.get('total_energy_kwh',0):,.0f}")
    c3.metric("Total Revenue (₹)",    f"₹{kpi.get('total_revenue_inr',0):,.0f}")
    c4.metric("Active Stations",      f"{kpi.get('active_stations',0):,}")

    c5, c6, c7, _ = st.columns(4)
    c5.metric("Fault Events",           f"{kpi.get('total_faults',0):,}")
    c6.metric("Avg Duration (min)",     f"{kpi.get('avg_duration_min',0):.1f}")
    c7.metric("Avg Energy / Session",   f"{kpi.get('avg_energy_kwh',0):.2f} kWh")

    st.divider()
    st.subheader("Real Data Imported")
    rc1, rc2, rc3, rc4 = st.columns(4)
    rc1.metric("BEE Stations (real)",       f"{db['stations'].count_documents({'source':'BEE_2024'}):,}")
    rc2.metric("Hyderabad Monthly Records", f"{db['analytics_summary'].count_documents({'source':'TSSPDCL_OpenCity'}):,}")
    rc3.metric("BESCOM Annual Records",     f"{db['analytics_summary'].count_documents({'source':'BESCOM_OpenCity'}):,}")
    rc4.metric("Synthetic Stations",        f"{db['stations'].count_documents({'source':'synthetic'}):,}")

    st.divider()
    st.subheader("Sessions by City")
    city_df = df(olap.city_rollup(db))
    if not city_df.empty:
        city_df.rename(columns={"_id": "city"}, inplace=True)
        fig = px.bar(city_df, x="city", y="sessions", color="energy_kwh",
                     color_continuous_scale="Greens",
                     labels={"sessions": "Sessions", "energy_kwh": "Energy (kWh)"},
                     title="Completed Sessions per City")
        fig.update_layout(plot_bgcolor="#0E1117", paper_bgcolor="#0E1117", font_color="#fff")
        st.plotly_chart(fig, use_container_width=True)


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 2 — Time Analytics
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[1]:
    st.title("📈 Time Analytics")
    tab1, tab2, tab3, tab4 = st.tabs(["Hourly", "Daily", "Monthly", "7-Day Rolling"])

    with tab1:
        data = df(olap.sessions_by_hour(db))
        if not data.empty:
            data["hour"] = data["_id"].apply(lambda x: x["hour"])
            fig = px.bar(data, x="hour", y="sessions", color="energy_kwh",
                         color_continuous_scale="Teal",
                         title="Sessions by Hour of Day")
            fig.update_layout(plot_bgcolor="#0E1117", paper_bgcolor="#0E1117", font_color="#fff")
            st.plotly_chart(fig, use_container_width=True)

    with tab2:
        data = df(olap.sessions_by_day(db))
        if not data.empty:
            data["date"] = pd.to_datetime(data["_id"])
            data = data.sort_values("date")
            fig = px.line(data, x="date", y="sessions", title="Daily Session Count")
            fig.update_traces(line_color=ACCENT)
            fig.update_layout(plot_bgcolor="#0E1117", paper_bgcolor="#0E1117", font_color="#fff")
            st.plotly_chart(fig, use_container_width=True)
            fig2 = px.area(data, x="date", y="energy_kwh", title="Daily Energy Dispensed (kWh)")
            fig2.update_traces(fillcolor="rgba(0,200,83,0.2)", line_color=ACCENT)
            fig2.update_layout(plot_bgcolor="#0E1117", paper_bgcolor="#0E1117", font_color="#fff")
            st.plotly_chart(fig2, use_container_width=True)

    with tab3:
        data = df(olap.sessions_by_month(db))
        if not data.empty:
            data["month"] = data["_id"].apply(lambda x: f"{x['year']}-{x['month']:02d}")
            fig = px.bar(data.sort_values("month"), x="month",
                         y=["sessions", "revenue_inr"], barmode="group",
                         title="Monthly Sessions & Revenue")
            fig.update_layout(plot_bgcolor="#0E1117", paper_bgcolor="#0E1117", font_color="#fff")
            st.plotly_chart(fig, use_container_width=True)

    with tab4:
        data = df(olap.window_7day_avg(db))
        if not data.empty:
            data["date"] = pd.to_datetime(data["_id"])
            fig = go.Figure()
            fig.add_trace(go.Bar(x=data["date"], y=data["daily_revenue"],
                                 name="Daily Revenue", marker_color="rgba(0,200,83,0.4)"))
            fig.add_trace(go.Scatter(x=data["date"], y=data["rolling_7d_revenue"],
                                     name="7-Day Rolling Avg",
                                     line=dict(color=ACCENT, width=2)))
            fig.update_layout(title="Revenue: Daily vs 7-Day Rolling Avg",
                              plot_bgcolor="#0E1117", paper_bgcolor="#0E1117",
                              font_color="#fff", xaxis_title="Date", yaxis_title="₹")
            st.plotly_chart(fig, use_container_width=True)


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 3 — Peak Load Heatmap
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[2]:
    st.title("🔥 Peak Load — Hour × Weekday Heatmap")
    data = df(olap.peak_heatmap(db))
    if not data.empty:
        data["weekday"] = data["_id"].apply(lambda x: x["weekday"])
        data["hour"]    = data["_id"].apply(lambda x: x["hour"])
        DAY = {1:"Sun",2:"Mon",3:"Tue",4:"Wed",5:"Thu",6:"Fri",7:"Sat"}
        data["day"] = data["weekday"].map(DAY)
        ORDER = ["Mon","Tue","Wed","Thu","Fri","Sat","Sun"]

        pivot = data.pivot_table(index="day", columns="hour",
                                  values="sessions", aggfunc="sum").fillna(0)
        pivot = pivot.reindex([d for d in ORDER if d in pivot.index])
        fig = px.imshow(pivot, color_continuous_scale="YlOrRd",
                        labels=dict(x="Hour", y="Weekday", color="Sessions"),
                        title="Sessions: Weekday × Hour", aspect="auto")
        fig.update_layout(plot_bgcolor="#0E1117", paper_bgcolor="#0E1117", font_color="#fff")
        st.plotly_chart(fig, use_container_width=True)

        pivot_e = data.pivot_table(index="day", columns="hour",
                                    values="energy_kwh", aggfunc="sum").fillna(0)
        pivot_e = pivot_e.reindex([d for d in ORDER if d in pivot_e.index])
        fig2 = px.imshow(pivot_e, color_continuous_scale="Greens",
                         labels=dict(x="Hour", y="Weekday", color="kWh"),
                         title="Energy: Weekday × Hour", aspect="auto")
        fig2.update_layout(plot_bgcolor="#0E1117", paper_bgcolor="#0E1117", font_color="#fff")
        st.plotly_chart(fig2, use_container_width=True)


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 4 — Station Utilization
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[3]:
    st.title("🏭 Station Utilization")
    limit = st.slider("Top N stations", 5, 50, 20)
    data  = df(olap.station_utilization(db, limit=limit))

    if not data.empty:
        data["label"] = data.apply(
            lambda r: r.get("station_name") or str(r["_id"]), axis=1)
        col1, col2 = st.columns(2)
        with col1:
            fig = px.bar(data, x="sessions", y="label", orientation="h",
                         color="energy_kwh", color_continuous_scale="Teal",
                         title=f"Top {limit} by Sessions")
            fig.update_layout(plot_bgcolor="#0E1117", paper_bgcolor="#0E1117",
                              font_color="#fff", yaxis=dict(autorange="reversed"))
            st.plotly_chart(fig, use_container_width=True)
        with col2:
            fig2 = px.bar(data, x="revenue_inr", y="label", orientation="h",
                          color="avg_duration_min", color_continuous_scale="Purples",
                          title=f"Top {limit} by Revenue")
            fig2.update_layout(plot_bgcolor="#0E1117", paper_bgcolor="#0E1117",
                               font_color="#fff", yaxis=dict(autorange="reversed"))
            st.plotly_chart(fig2, use_container_width=True)

    st.subheader("Connector Type Breakdown")
    cdata = df(olap.connector_type_breakdown(db))
    if not cdata.empty:
        cdata.rename(columns={"_id": "type"}, inplace=True)
        fig3 = px.pie(cdata, names="type", values="sessions",
                      color_discrete_sequence=px.colors.qualitative.Bold,
                      title="Sessions by Connector Type")
        fig3.update_layout(paper_bgcolor="#0E1117", font_color="#fff")
        st.plotly_chart(fig3, use_container_width=True)


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 5 — Geospatial Map
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[4]:
    st.title("🗺️ Geospatial Map")
    state_filter = st.selectbox("Filter by state", ["All"] + [
        "Karnataka","Telangana","Maharashtra","Delhi",
        "Tamil Nadu","Gujarat","West Bengal","Rajasthan",
        "Andhra Pradesh","Kerala","Uttar Pradesh",
    ])
    stations = spatial.all_stations_geo(db,
                state=None if state_filter == "All" else state_filter)

    if stations:
        sdf = pd.DataFrame([{
            "name":      s.get("name",""),
            "city":      s.get("city",""),
            "state":     s.get("state",""),
            "operator":  s.get("operator",""),
            "status":    s.get("status","active"),
            "max_kw":    s.get("max_power_kw"),
            "connectors":s.get("total_connectors"),
            "lat": s["location"]["coordinates"][1],
            "lon": s["location"]["coordinates"][0],
        } for s in stations if s.get("location")])

        fig = px.scatter_mapbox(
            sdf.dropna(subset=["lat","lon"]),
            lat="lat", lon="lon", color="status",
            size_max=14,
            hover_name="name",
            hover_data={"city":True,"operator":True,"max_kw":True,
                        "connectors":True,"lat":False,"lon":False},
            color_discrete_map={"active":ACCENT,"inactive":WARNING,"maintenance":DANGER},
            mapbox_style="open-street-map",
            zoom=4.5, center={"lat":20.5,"lon":78.9},
            title=f"EV Charging Stations — {state_filter}",
        )
        fig.update_layout(margin={"r":0,"t":40,"l":0,"b":0},
                          height=600, paper_bgcolor="#0E1117",
                          dragmode="zoom")
        st.plotly_chart(fig, use_container_width=True,
                        config={"scrollZoom": True, "displayModeBar": True,
                                "modeBarButtonsToAdd": ["zoomin2d", "zoomout2d"]})
        st.caption(f"{len(sdf)} stations. Real BEE data + synthetic.")
    else:
        st.info("No station data. Run ingestion first.")

    st.divider()
    st.subheader("Find Nearest Available Charger")
    c1, c2, c3 = st.columns(3)
    lat_in = c1.number_input("Latitude",  value=12.9716, format="%.6f")
    lon_in = c2.number_input("Longitude", value=77.5946, format="%.6f")
    radius = c3.slider("Radius (km)", 1, 50, 10)
    if st.button("Search"):
        results = spatial.nearest_available_stations(db, lon_in, lat_in, radius_km=radius)
        if results:
            rdf = pd.DataFrame([{
                "name":      r.get("name",""),
                "city":      r.get("city",""),
                "dist_km":   round(r.get("distance_km",0),2),
                "available": r.get("available_connectors",0),
                "max_kw":    r.get("max_power_kw"),
            } for r in results])
            st.dataframe(rdf, use_container_width=True)
        else:
            st.warning(f"No available chargers within {radius} km.")


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 6 — Fault Monitoring
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[5]:
    st.title("🔧 Fault Monitoring")
    col1, col2 = st.columns([2, 1])

    with col1:
        open_f = df(fault_detection.open_faults(db, limit=200))
        if not open_f.empty:
            open_f["detected_at"] = pd.to_datetime(open_f["detected_at"])
            st.subheader(f"Open Faults: {len(open_f)}")
            st.dataframe(
                open_f[["detected_at","station_name","city",
                         "connector_type","power_kw","fault_type"]],
                use_container_width=True,
            )
        else:
            st.success("No open faults.")

    with col2:
        summary = df(fault_detection.fault_summary(db))
        if not summary.empty:
            summary["city"]     = summary["_id"].apply(lambda x: x.get("city","?"))
            summary["type"]     = summary["_id"].apply(lambda x: x.get("fault_type","?"))
            summary["resolved"] = summary["_id"].apply(lambda x: x.get("resolved", False))
            fig = px.bar(summary[~summary["resolved"]],
                         x="city", y="count", color="type",
                         title="Open Faults by City & Type",
                         color_discrete_sequence=[DANGER, WARNING, NEUTRAL])
            fig.update_layout(plot_bgcolor="#0E1117", paper_bgcolor="#0E1117", font_color="#fff")
            st.plotly_chart(fig, use_container_width=True)

    if st.button("Re-run Fault Detection Scan"):
        with st.spinner("Scanning…"):
            n = fault_detection.scan_and_detect(db)
        st.success(f"Scan complete. {n} new faults inserted.")
        st.rerun()


# ═════════════════════════════════════════════════════════════════════════════
# PAGE 7 — Performance
# ═════════════════════════════════════════════════════════════════════════════

elif page == PAGES[6]:
    st.title("⚙️ Query Performance")
    st.caption("All timings are real MongoDB executionStats — not fabricated.")

    if st.button("Run Performance Tests"):
        with st.spinner("Running explain() benchmarks…"):
            results = perf.run_all(db)
        for r in results:
            st.subheader(r["query"])
            keys = [k for k in r if k != "query"]
            cols = st.columns(len(keys))
            for col, key in zip(cols, keys):
                s = r[key]
                col.markdown(f"**{key.replace('_',' ').title()}**")
                col.metric("Time (ms)",     s.get("time_ms","N/A"))
                col.metric("Docs Examined", s.get("docs_examined","N/A"))
                col.metric("Keys Examined", s.get("keys_examined","N/A"))
                col.metric("Docs Returned", s.get("docs_returned","N/A"))
                if s.get("winning_plan"):
                    col.code(s["winning_plan"])
            st.divider()
    else:
        st.info("Click **Run Performance Tests** to execute explain() benchmarks.")

    st.subheader("Rebuild Materialized Analytics")
    if st.button("Refresh analytics_summary ($merge)"):
        from pipelines.materialize import refresh_all
        with st.spinner("Running $merge pipelines…"):
            total = refresh_all(db)
        st.success(f"Done. analytics_summary: {total:,} documents.")
