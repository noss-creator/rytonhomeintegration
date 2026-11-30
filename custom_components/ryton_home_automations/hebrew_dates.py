"""Hebrew dates for many years ahead, from the hdate library.

Used for one thing only: working out which days can fall on the date before
each day, over many years, for the form's note beside an entity left as is
(Nosson's decision, 30 November 2026). Running the schedule never reads
this: every Hebrew date and zman the engine runs on still comes from Home
Assistant's Jewish Calendar integration, which is itself built on hdate.
hdate is installed with that integration, so nothing is added to the house.
"""

from __future__ import annotations

from datetime import date, datetime
from functools import lru_cache
from typing import Any

from .engine import calendar_source as cs


class HdateUnavailableError(Exception):
    """hdate is not installed, or not in a version this file understands."""


def _months() -> dict[Any, str]:
    try:
        from hdate.hebrew_date import Months  # noqa: PLC0415 - only when wanted
    except ImportError as err:
        raise HdateUnavailableError(str(err)) from err
    return {
        Months.TISHREI: cs.TISHREI,
        Months.MARCHESHVAN: cs.CHESHVAN,
        Months.KISLEV: cs.KISLEV,
        Months.TEVET: cs.TEVES,
        Months.SHVAT: cs.SHEVAT,
        Months.ADAR: cs.ADAR,
        Months.ADAR_I: cs.ADAR_1,
        Months.ADAR_II: cs.ADAR_2,
        Months.NISAN: cs.NISAN,
        Months.IYYAR: cs.IYAR,
        Months.SIVAN: cs.SIVAN,
        Months.TAMMUZ: cs.TAMMUZ,
        Months.AV: cs.AV,
        Months.ELUL: cs.ELUL,
    }


class HdateHebrewDates:
    """A calendar source with Hebrew dates only. It has no zmanim."""

    def __init__(self) -> None:
        try:
            import hdate  # noqa: PLC0415 - only when wanted

            self._from_gdate = hdate.HebrewDate.from_gdate
        except (ImportError, AttributeError) as err:
            raise HdateUnavailableError(str(err)) from err
        self._months = _months()
        self._convert = lru_cache(maxsize=None)(self._hebrew)

    def _hebrew(self, day: date) -> cs.HebrewDate:
        found = self._from_gdate(day)
        try:
            return cs.HebrewDate(int(found.year), self._months[found.month], int(found.day))
        except (KeyError, TypeError, ValueError) as err:
            raise HdateUnavailableError(f"hdate gave {found!r} for {day}") from err

    def hebrew_date(self, day: date) -> cs.HebrewDate:
        return self._convert(day)

    def zman(self, day: date, key: str) -> datetime | None:
        return None
