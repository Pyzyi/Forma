"""Calendar days in the server's local time zone (``TZ``).

Daily metrics from Garmin are keyed by the user's local calendar day, so
activities must be assigned to days the same way – a workout at 00:30 local
time belongs to that day, not to the previous UTC day.
"""

from __future__ import annotations

from datetime import date, datetime


def local_day(ts: int) -> date:
    """Local calendar day of a Unix timestamp."""
    return datetime.fromtimestamp(ts).date()


def day_start(d: date) -> int:
    """Unix timestamp of local midnight at the start of ``d``."""
    return int(datetime(d.year, d.month, d.day).timestamp())
