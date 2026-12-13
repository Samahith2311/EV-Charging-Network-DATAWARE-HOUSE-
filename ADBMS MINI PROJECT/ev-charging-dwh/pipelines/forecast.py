"""
Demand forecast and rule-based pricing suggestion. The data is synthetic: results illustrate the
method, they are not a prediction of real demand.

Forecast method (seasonal-naive with a weekday index, no extra dependency):
    level          = mean of the last 28 days
    weekday index  = (mean of that weekday over the last 8 weeks) / (mean of all days over the last 8 weeks)
    forecast(day)  = level x weekday index of that day
Backtest: hide the last 30 days, forecast them from the earlier data, report MAPE
(mean absolute percentage error) against the actual values, next to a flat baseline
(forecast = mean of the last 28 days for every day).
"""
import pandas as pd

LEVEL_DAYS = 28
INDEX_WEEKS = 8

# (minimum load ratio, price change %): first matching rule from the top wins
PEAK_RULES = [(1.25, +10.0), (1.10, +5.0)]
QUIET_DISCOUNT_PCT = -10.0     # hours in the quietest quartile of load (and at most 0.7x average) get this
QUIET_MAX_RATIO = 0.70
DEFAULT_ELASTICITY = -0.5                       # assumption: +10% price -> -5% demand


# ── data access ──────────────────────────────────────────────────────────────

def daily_energy_by_city(db):
    """DataFrame date x city of completed-session energy (kWh); days without sessions are 0."""
    rows = list(db["charging_sessions"].aggregate([
        {"$match": {"status": "completed"}},
        {"$group": {"_id": {"d": {"$dateTrunc": {"date": "$start_time", "unit": "day"}}, "c": "$station_city"},
                    "energy_kwh": {"$sum": "$energy_kwh"}}}]))
    return wide_daily_energy(rows)


def wide_daily_energy(rows):
    """Rows {_id: {d: day, c: city}, energy_kwh} -> DataFrame date x city; days without sessions are 0."""
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame({"date": [r["_id"]["d"] for r in rows], "city": [r["_id"]["c"] for r in rows],
                       "energy_kwh": [r["energy_kwh"] for r in rows]})
    wide = df.pivot_table(index="date", columns="city", values="energy_kwh", aggfunc="sum")
    wide = wide.reindex(pd.date_range(wide.index.min(), wide.index.max(), freq="D")).fillna(0.0)
    wide.index.name = "date"
    return wide


def hourly_profile(db, city=None):
    """Completed sessions by hour of day: hour, sessions, energy_kwh, revenue_inr, plus the number of days covered."""
    match = {"status": "completed", **({"station_city": city} if city else {})}
    rows = list(db["charging_sessions"].aggregate([
        {"$match": match},
        {"$group": {"_id": {"$hour": "$start_time"}, "sessions": {"$sum": 1}, "energy_kwh": {"$sum": "$energy_kwh"},
                    "revenue_inr": {"$sum": "$cost_inr"}, "first": {"$min": "$start_time"}, "last": {"$max": "$start_time"}}},
        {"$sort": {"_id": 1}}]))
    if not rows:
        return pd.DataFrame(), 0
    days = max((max(r["last"] for r in rows) - min(r["first"] for r in rows)).days + 1, 1)
    return pd.DataFrame([{"hour": r["_id"], "sessions": r["sessions"], "energy_kwh": r["energy_kwh"],
                          "revenue_inr": r["revenue_inr"]} for r in rows]), days


# ── forecast ─────────────────────────────────────────────────────────────────

def seasonal_naive_forecast(series, horizon=30):
    """Forecast `horizon` days after the end of a daily series (see module docstring)."""
    s = series.asfreq("D").fillna(0.0)
    level = s.tail(LEVEL_DAYS).mean()
    recent = s.tail(INDEX_WEEKS * 7)
    overall = recent.mean()
    idx = (recent.groupby(recent.index.day_of_week).mean() / overall) if overall else pd.Series(1.0, index=range(7))
    future = pd.date_range(s.index[-1] + pd.Timedelta(days=1), periods=horizon, freq="D")
    return pd.Series([level * idx.get(d.day_of_week, 1.0) for d in future], index=future, name="forecast")


def flat_forecast(series, horizon=30):
    """Baseline: every future day = mean of the last 28 days."""
    s = series.asfreq("D").fillna(0.0)
    future = pd.date_range(s.index[-1] + pd.Timedelta(days=1), periods=horizon, freq="D")
    return pd.Series(s.tail(LEVEL_DAYS).mean(), index=future, name="baseline")


def mape(actual, forecast):
    """Mean absolute percentage error in %, ignoring days where actual is 0."""
    a, f = actual.align(forecast, join="inner")
    keep = a != 0
    return float((abs(a[keep] - f[keep]) / a[keep]).mean() * 100) if keep.any() else float("nan")


def backtest(series, days=30):
    """Hide the last `days`, forecast them, return dict(actual, forecast, baseline, mape, baseline_mape)."""
    s = series.asfreq("D").fillna(0.0)
    train, actual = s.iloc[:-days], s.iloc[-days:]
    fc, base = seasonal_naive_forecast(train, days), flat_forecast(train, days)
    return {"actual": actual, "forecast": fc, "baseline": base,
            "mape": mape(actual, fc), "baseline_mape": mape(actual, base)}


# ── pricing suggestion ───────────────────────────────────────────────────────

def suggested_change_pct(load_ratio, quiet_cut):
    """Rule: load >= 1.25x average -> +10%; >= 1.10x -> +5%; quietest quartile of hours (and <= 0.7x) -> -10%."""
    for thr, pct in PEAK_RULES:
        if load_ratio >= thr:
            return pct
    return QUIET_DISCOUNT_PCT if load_ratio <= min(QUIET_MAX_RATIO, quiet_cut) else 0.0


def pricing_table(hourly, days, elasticity=DEFAULT_ELASTICITY):
    """
    Per hour of day: load ratio (hour energy / average hour energy), current average rate (INR/kWh),
    suggested price change, and an ESTIMATE of the revenue effect per day:
        new revenue = revenue x (1 + p) x (1 + elasticity x p),  p = suggested change as a fraction.
    The elasticity is an assumption, not measured from the data.
    """
    t = hourly.copy()
    t["load_ratio"] = t["energy_kwh"] / t["energy_kwh"].mean()
    t["current_rate"] = t["revenue_inr"] / t["energy_kwh"]
    quiet_cut = t["load_ratio"].quantile(0.25)
    t["suggested_change_pct"] = t["load_ratio"].map(lambda r: suggested_change_pct(r, quiet_cut))
    p = t["suggested_change_pct"] / 100.0
    t["suggested_rate"] = t["current_rate"] * (1 + p)
    new_rev = t["revenue_inr"] * (1 + p) * (1 + elasticity * p)
    t["est_revenue_change_per_day"] = (new_rev - t["revenue_inr"]) / days
    return t[["hour", "energy_kwh", "load_ratio", "current_rate", "suggested_change_pct", "suggested_rate",
              "est_revenue_change_per_day"]].round(2)
