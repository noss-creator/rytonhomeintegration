"""Whether it is Shabbos or Yom Tov now, and today's zmanim, for a tablet's Shabbos screen.

A tablet on a wall can show only the clock, the zmanim and the weather from
candle lighting until havdalah, or go dark (Nosson, 17 December 2026). When
that is, is worked out here and nowhere else (rule 3), from the zmanim the
Jewish Calendar gives (rule 5).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from .calendar_source import CalendarSource
from .notify import held_until, is_holy

# The zmanim shown, in the order of the day, each with its name.
ZMANIM = (
    ("alos", "Alos"),
    ("netz", "Netz"),
    ("sof_zman_shema_mga", "Sof zman Shema (Magen Avraham)"),
    ("sof_zman_shema_gra", "Sof zman Shema (Gra)"),
    ("sof_zman_tefilla_gra", "Sof zman Tefilla (Gra)"),
    ("chatzos", "Chatzos"),
    ("mincha_gedola", "Mincha gedola"),
    ("plag", "Plag"),
    ("candle_lighting", "Candle lighting"),
    ("shkia", "Shkia"),
    ("tzeis", "Tzeis"),
    ("havdalah", "Havdalah"),
)


def rest_now(now: datetime, schedule: Mapping[str, Any], source: CalendarSource) -> dict[str, Any]:
    """What a Shabbos screen needs to know at ``now``.

    ``resting``: it is Shabbos or Yom Tov, from candle lighting until havdalah
    on the last day of the run. ``until``: that havdalah. ``starts``: today's
    candle lighting, where it is still to come and tomorrow is Shabbos or Yom
    Tov. ``zmanim``: today's, those the calendar has, in the order of the day.
    """
    today = now.date()
    until = held_until(now, schedule, source)
    starts = None
    if until is None and is_holy(schedule, today + timedelta(days=1), source):
        candle = source.zman(today, "candle_lighting")
        if candle is not None and now < candle:
            starts = candle
    zmanim = []
    for key, name in ZMANIM:
        moment = source.zman(today, key)
        if moment is not None:
            zmanim.append({"key": key, "name": name, "at": moment})
    zmanim.sort(key=lambda zman: zman["at"])
    return {"resting": until is not None, "until": until, "starts": starts, "zmanim": zmanim}
