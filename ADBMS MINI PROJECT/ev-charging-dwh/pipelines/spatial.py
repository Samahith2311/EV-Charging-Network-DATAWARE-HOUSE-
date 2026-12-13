"""
Geospatial queries: nearest available charger, stations within radius.
Requires 2dsphere index on stations.location and charging_sessions.location.
"""


def nearest_available_stations(db, lon, lat, radius_km=10, limit=10):
    """Dashboard entry point: nearest ACTIVE stations with any available connector."""
    return nearest_charger(db, lat, lon, None, radius_km, limit)


def nearest_charger(db, lat, lon, connector_type=None, radius_km=25, limit=5):
    """
    Procedure equivalent of nearest_charger(lat, lon, connector_type).
    $geoNear (2dsphere) restricted to ACTIVE stations, nearest first; only stations that have
    an AVAILABLE connector of the requested type (any type when None) are returned.
    """
    cond = [{"$eq": ["$$this.status", "available"]}]
    if connector_type:
        cond.append({"$eq": ["$$this.type", connector_type]})
    return list(db["stations"].aggregate([
        {"$geoNear": {
            "near":          {"type": "Point", "coordinates": [lon, lat]},
            "distanceField": "distance_m",
            "maxDistance":   radius_km * 1000,
            "spherical":     True,
            "query":         {"status": "active"},
        }},
        {"$lookup": {
            "from":         "connectors",
            "localField":   "_id",
            "foreignField": "station_id",
            "as":           "connectors",
        }},
        {"$addFields": {
            "available_connectors": {
                "$size": {
                    "$filter": {
                        "input": "$connectors",
                        "cond":  {"$and": cond},
                    }
                }
            },
            "distance_km": {"$divide": ["$distance_m", 1000]},
        }},
        {"$match": {"available_connectors": {"$gt": 0}}},
        {"$limit": limit},
        {"$project": {
            "name": 1, "city": 1, "state": 1, "operator": 1,
            "location": 1, "distance_km": 1, "available_connectors": 1,
            "max_power_kw": 1, "standards": 1,
        }},
    ]))


def stations_within_radius(db, lon, lat, radius_km=50):
    """All stations (active or not) within radius — for map display."""
    return list(db["stations"].aggregate([
        {"$geoNear": {
            "near":          {"type": "Point", "coordinates": [lon, lat]},
            "distanceField": "distance_m",
            "maxDistance":   radius_km * 1000,
            "spherical":     True,
        }},
        {"$addFields": {"distance_km": {"$divide": ["$distance_m", 1000]}}},
        {"$project": {
            "name": 1, "city": 1, "state": 1, "operator": 1, "ownership": 1,
            "location": 1, "distance_km": 1, "status": 1,
            "total_connectors": 1, "max_power_kw": 1, "standards": 1,
        }},
    ]))


def all_stations_geo(db, state=None):
    """All stations with GeoJSON location for map rendering."""
    query = {"location": {"$ne": None}}
    if state:
        query["state"] = state
    return list(db["stations"].find(
        query,
        {"name": 1, "city": 1, "state": 1, "operator": 1, "ownership": 1,
         "location": 1, "status": 1, "max_power_kw": 1, "standards": 1,
         "total_connectors": 1},
    ))


def station_map_points(db, state=None):
    """Map layer for the dashboard: only name, status, lat and lon of each station, as four parallel lists
    (small to cache and to send to the browser; ~29,700 stations for all of India). Status defaults to
    'active' when missing, as on the map before."""
    query = {"location": {"$ne": None}}
    if state:
        query["state"] = state
    rows = db["stations"].aggregate([
        {"$match": query},
        {"$project": {"_id": 0, "name": {"$ifNull": ["$name", ""]}, "status": {"$ifNull": ["$status", "active"]},
                      "lon": {"$arrayElemAt": ["$location.coordinates", 0]},
                      "lat": {"$arrayElemAt": ["$location.coordinates", 1]}}},
        {"$match": {"lat": {"$ne": None}, "lon": {"$ne": None}}}])
    out = {"name": [], "status": [], "lat": [], "lon": []}
    for r in rows:
        for k in out:
            out[k].append(r[k])
    return out
