"""The legal holidays of the United States: the days people have off from work.

The eleven federal holidays. One with a fixed date that falls on a Saturday
is had off on the Friday before, and one on a Sunday on the Monday after.
A house with ``legal_holidays`` on in its settings runs its Sunday on them.

Nothing here talks to Home Assistant, and nothing is fetched: it is only
arithmetic on the date.
"""

from __future__ import annotations

from datetime import date, timedelta

MON, THU, SAT, SUN = 0, 3, 5, 6

# The holidays with a date of their own, as (month, day).
_FIXED = (
    (1, 1),  # New Year's Day
    (6, 19),  # Juneteenth
    (7, 4),  # Independence Day
    (11, 11),  # Veterans Day
    (12, 25),  # Christmas
)
# Those on a day of the week, as (month, weekday, which one in the month).
_FLOATING = (
    (1, MON, 3),  # Martin Luther King Day
    (2, MON, 3),  # Presidents' Day
    (5, MON, -1),  # Memorial Day: the last Monday
    (9, MON, 1),  # Labor Day
    (10, MON, 2),  # Columbus Day
    (11, THU, 4),  # Thanksgiving
)


def _day_off(holiday: date) -> date:
    """The day people have off for a holiday with a fixed date."""
    if holiday.weekday() == SAT:
        return holiday - timedelta(days=1)
    if holiday.weekday() == SUN:
        return holiday + timedelta(days=1)
    return holiday


def is_legal_holiday(day: date) -> bool:
    """Whether ``day`` is a legal holiday, or the day off that stands for one."""
    # New Year's Day of the coming year can be had off on 31 December.
    for year in (day.year, day.year + 1):
        for month, number in _FIXED:
            holiday = date(year, month, number)
            if day in (holiday, _day_off(holiday)):
                return True
    for month, weekday, which in _FLOATING:
        if day.month != month or day.weekday() != weekday:
            continue
        if which == -1:
            if (day + timedelta(days=7)).month != month:
                return True
        elif (day.day - 1) // 7 + 1 == which:
            return True
    return False
