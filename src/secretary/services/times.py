"""Clock times are stored in UTC and shown in UAE time."""

from __future__ import annotations

import datetime as dt

UAE = dt.timezone(dt.timedelta(hours=4))  # no daylight saving


def uae_time(value: dt.datetime) -> dt.datetime:
    """`value` as UAE wall-clock time, for display only. A value without a
    time zone is UTC, as stored in the database."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.UTC)
    return value.astimezone(UAE).replace(tzinfo=None)
