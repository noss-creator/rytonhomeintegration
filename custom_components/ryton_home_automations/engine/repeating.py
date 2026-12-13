"""Repeating automations: the dates a repeating automation falls on.

A repeating automation is a running-alongside automation that Nosson makes
in the form, with a rule of its own for when it repeats (``repeat``), as
SCHEDULE_FORMAT.md describes: every week on chosen days, every so many
weeks, every month on a date, or every month on the first, second, third,
fourth or last of a day of the week. It runs on top of whatever day the date
resolves to, at its own time.

It never runs on Shabbos or Yom Tov (Nosson, 13 December 2026: that time is
skipped), nor at or after candle lighting on the day before one. Which dates
are Shabbos and Yom Tov is worked out by ``away.is_holy``, from the house's
own day table and the calendar source (rule 3).

A rule that is not understood never runs: it does not stop the rest of the
day's list.
"""

from __future__ import annotations

from calendar import monthrange
from collections.abc import Mapping
from datetime import date, timedelta
from typing import Any


REPEAT_PREFIX = "repeat_"

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")

WEEK = "week"
MONTH = "month"
LAST = "last"

MAX_WEEKS = 52


def is_repeating(automation: Any) -> bool:
    """Whether a running-alongside entry is a repeating automation."""
    return isinstance(automation, Mapping) and isinstance(automation.get("repeat"), Mapping)


def _date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _week_start(day: date) -> date:
    """The Sunday that begins ``day``'s week."""
    return day - timedelta(days=(day.weekday() + 1) % 7)


def _weekday_number(name: Any) -> int | None:
    return WEEKDAYS.index(name) if name in WEEKDAYS else None


def repeats_on(repeat: Any, day: date) -> bool:
    """Whether the rule ``repeat`` falls on ``day``, Shabbos and Yom Tov aside.

    - ``{"every": "week", "weekdays": [...], "weeks": n, "from": "YYYY-MM-DD"}``:
      on those days of the week, every ``n`` weeks (1 when left out), counted
      from the week of ``from``, which is needed when ``n`` is more than 1.
      Weeks begin on Sunday.
    - ``{"every": "month", "day": d}``: on day ``d`` of every month; in a
      month too short for it, on the month's last day.
    - ``{"every": "month", "week": 1-4 or "last", "weekday": "..."}``: on
      the first to fourth, or the last, of that day of the week in the month.

    Any rule may have ``from``: it does not fall before that date. A rule
    that is not understood falls on no date.
    """
    if not isinstance(repeat, Mapping):
        return False
    start = _date(repeat.get("from"))
    if repeat.get("from") is not None and start is None:
        return False
    if start is not None and day < start:
        return False

    every = repeat.get("every")
    if every == WEEK:
        weekdays = repeat.get("weekdays")
        if not isinstance(weekdays, list) or not weekdays:
            return False
        numbers = {_weekday_number(name) for name in weekdays}
        if None in numbers:
            return False
        weeks = repeat.get("weeks", 1)
        if isinstance(weeks, bool) or not isinstance(weeks, int) or not 1 <= weeks <= MAX_WEEKS:
            return False
        if day.weekday() not in numbers:
            return False
        if weeks == 1:
            return True
        if start is None:
            return False
        apart = (_week_start(day) - _week_start(start)).days // 7
        return apart % weeks == 0

    if every == MONTH:
        last_day = monthrange(day.year, day.month)[1]
        if "day" in repeat:
            wanted = repeat.get("day")
            if isinstance(wanted, bool) or not isinstance(wanted, int) or not 1 <= wanted <= 31:
                return False
            return day.day == min(wanted, last_day)
        weekday = _weekday_number(repeat.get("weekday"))
        week = repeat.get("week")
        if weekday is None or day.weekday() != weekday:
            return False
        if week == LAST:
            return day.day + 7 > last_day
        if isinstance(week, bool) or not isinstance(week, int) or not 1 <= week <= 4:
            return False
        return (day.day - 1) // 7 + 1 == week

    return False
