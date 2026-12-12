"""
Deployment helpers used by the dashboard (kept free of Streamlit so they can be unit-tested):
  - as_bool / DEMO_MODE parsing (st.secrets and environment values arrive as bools or strings)
  - friendly messages when a write is refused because the database user is read-only
  - collection checks for the page guards (missing or empty collections)
"""
from pymongo.errors import OperationFailure

_TRUE = {"1", "true", "yes", "on"}

# 13 = Unauthorized (self-managed MongoDB). Atlas shared tiers answer code 8000 (AtlasError) with
# "user is not allowed to do action [insert] on [...]", so the message is checked as well.
_UNAUTHORIZED_CODES = {13}
_UNAUTHORIZED_TEXT = ("not authorized", "unauthorized", "not allowed to do action")


def as_bool(value, default=False):
    """True for True, 1, "1", "true", "yes", "on" (any case); default for None."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value).strip().lower() in _TRUE


def is_permission_error(exc):
    """True when the server refused an operation because the user lacks the privilege."""
    if not isinstance(exc, OperationFailure):
        return False
    if exc.code in _UNAUTHORIZED_CODES:
        return True
    msg = str(exc).lower()
    return any(t in msg for t in _UNAUTHORIZED_TEXT)


def write_error_message(action, exc):
    """One-line message for a failed write. Never includes the connection string or a stack trace."""
    if is_permission_error(exc):
        return (f"{action} needs write access, but this database user is read-only. "
                "Nothing was changed.")
    if isinstance(exc, OperationFailure):
        name = (exc.details or {}).get("codeName") or f"code {exc.code}"
        return f"{action} failed: the server refused the operation ({name})."
    return f"{action} failed ({type(exc).__name__})."


def collection_state(db, name):
    """'missing', 'empty' or 'ok' for one collection (needs only the read role)."""
    if not db.list_collection_names(filter={"name": name}):
        return "missing"
    return "ok" if db[name].find_one({}, {"_id": 1}) is not None else "empty"
