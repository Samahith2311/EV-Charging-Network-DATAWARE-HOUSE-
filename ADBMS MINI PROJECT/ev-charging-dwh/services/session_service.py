"""
Service layer: MongoDB's replacement for SQL stored procedures and triggers.

MongoDB has no CREATE TRIGGER / CREATE PROCEDURE / CREATE FUNCTION. The equivalents here are:

  SQL object                      this project
  ------------------------------  -------------------------------------------------------------
  BEFORE INSERT trigger           insert_session(): fills time_key, duration, tariff, cost
  AFTER INSERT trigger            insert_session(): runs the fault rule (app-level, same process)
  trigger on ANY writer           Change Stream monitor (pipelines/fault_detection.py, replica set only)
  stored function                 calc_cost()
  stored procedures               resolve_fault(), update_station_status(), archive_old_sessions(),
                                  refresh_all_views(), nearest_charger()

Difference to a real trigger: these run only when callers go through this module (or the Change
Stream is running); a client that writes to the collection directly bypasses the BEFORE/AFTER logic.
"""
from datetime import datetime, timezone
from pipelines.active import (calc_cost, insert_session, apply_fault_rule, resolve_fault,
                              archive_old_sessions)
from pipelines.views import refresh_all_views
from pipelines.spatial import nearest_charger

__all__ = ["calc_cost", "insert_session", "apply_fault_rule", "resolve_fault", "archive_old_sessions",
           "refresh_all_views", "nearest_charger", "update_station_status"]

STATION_STATUSES = ("active", "inactive", "maintenance")


def update_station_status(db, station_id, status, reason=None, at=None):
    """
    Procedure: change a station's status as a Slowly Changing Dimension Type 2.
    Closes the current station_status_history row (valid_to = at), opens a new one (valid_from = at)
    and updates stations.status. Returns False when the status is unchanged.
    """
    if status not in STATION_STATUSES:
        raise ValueError(f"status must be one of {STATION_STATUSES}")
    at = at or datetime.now(timezone.utc)
    cur = db["station_status_history"].find_one({"station_id": station_id, "valid_to": None})
    if cur and cur["status"] == status:
        return False
    if cur:
        db["station_status_history"].update_one({"_id": cur["_id"]}, {"$set": {"valid_to": at}})
    db["station_status_history"].insert_one({"station_id": station_id, "status": status, "valid_from": at,
                                             "valid_to": None, "reason": reason or "manual"})
    db["stations"].update_one({"_id": station_id}, {"$set": {"status": status}})
    return True
