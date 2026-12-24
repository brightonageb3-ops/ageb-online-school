"""One-time 2026 Christmas / 2027 New Year homepage greeting."""
from datetime import datetime, timedelta, timezone
import os

EAT = timezone(timedelta(hours=3), name="EAT")
HOLIDAY_START = datetime(2026, 12, 24, 0, 0, tzinfo=EAT)
HOLIDAY_END = datetime(2027, 1, 7, 0, 0, tzinfo=EAT)

def holiday_greeting(now=None, environ=None):
    """Return the greeting details only for the fixed Ugandan holiday window.

    The environment flag is optional; the date window is always enforced.
    No database or scheduled job is required.
    """
    env = os.environ if environ is None else environ
    if env.get("AGEB_HOLIDAY_GREETING", "on").strip().lower() in {"0", "false", "off", "no"}:
        return None
    now = datetime.now(EAT) if now is None else now
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Holiday clock must include a timezone")
    now = now.astimezone(EAT)
    if not HOLIDAY_START <= now < HOLIDAY_END:
        return None
    return {"end": HOLIDAY_END.isoformat()}
