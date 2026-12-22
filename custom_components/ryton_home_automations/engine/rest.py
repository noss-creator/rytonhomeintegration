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
from .away import _is_yom_tov
from .notify import held_until, is_holy

# The zmanim shown, in the order of the day, each with its name.
ZMANIM = (
    ("alos", "Alos"),
    ("netz", "Netz"),
    ("sof_zman_shema_mga", "Sof zman Shema (Magen Avraham)"),
    ("sof_zman_shema_gra", "Sof zman Shema (Gra)"),
    ("sof_zman_tefilla_mga", "Sof zman Tefilla (Magen Avraham)"),
    ("sof_zman_tefilla_gra", "Sof zman Tefilla (Gra)"),
    ("chatzos", "Chatzos"),
    ("mincha_gedola", "Mincha gedola"),
    ("mincha_ketana", "Mincha ketana"),
    ("plag", "Plag"),
    ("candle_lighting", "Candle lighting"),
    ("shkia", "Shkia"),
    ("tzeis", "Tzeis"),
    ("havdalah", "Havdalah"),
)

# A zman is shown to the minute, rounded the stricter way (Nosson, 21 December
# 2026): one that ends a time for doing something, or brings Shabbos in, to
# the minute before; every other, as the end of Shabbos, to the minute after.
# Netz is shown to the second. Only what is shown: an automation timed by a
# zman still runs at the zman's own second.
SHOWN_EARLIER = frozenset({
    "candle_lighting", "shkia", "chatzos", "chatzos_night",
    "sof_zman_shema_gra", "sof_zman_shema_mga",
    "sof_zman_tefilla_gra", "sof_zman_tefilla_mga",
})


def shown(key: str, moment: datetime) -> str:
    """A zman as it is shown: "16:38", or for netz "06:34:12". ``moment`` in the house's own time."""
    if key == "netz":
        return moment.strftime("%H:%M:%S" if moment.second else "%H:%M")
    whole = moment.replace(second=0, microsecond=0)
    if key not in SHOWN_EARLIER and whole != moment:
        whole += timedelta(minutes=1)
    return whole.strftime("%H:%M")


def rest_now(now: datetime, schedule: Mapping[str, Any], source: CalendarSource) -> dict[str, Any]:
    """What a Shabbos screen needs to know at ``now``.

    ``resting``: it is Shabbos or Yom Tov, from candle lighting until havdalah
    on the last day of the run. ``until``: that havdalah. ``starts``: today's
    candle lighting, where it is still to come and tomorrow is Shabbos or Yom
    Tov. ``zmanim``: those the calendar has, in order, each with its date.
    They are today's; on the day before Shabbos or Yom Tov, and on a day of
    Yom Tov that another follows, they are today's (from candle lighting on, on
    the day before; all of them on a day of Yom Tov) and
    then all of tomorrow's, so that the night shows the day to come (Nosson,
    17 December 2026). ``kind``: while it is resting, "yom_tov" where the day
    it is now is Yom Tov, also one that is Shabbos, and "shabbos" otherwise,
    for the screen's greeting (Nosson, 22 December 2026); the day changes at
    candle lighting.
    """
    today = now.date()
    until = held_until(now, schedule, source)
    starts = None
    if until is None and is_holy(schedule, today + timedelta(days=1), source):
        candle = source.zman(today, "candle_lighting")
        if candle is not None and now < candle:
            starts = candle
    tomorrow = today + timedelta(days=1)
    candle = source.zman(today, "candle_lighting")
    zmanim = []
    spans = [(today, None)]
    if candle is not None and is_holy(schedule, tomorrow, source):
        # On the day before, the screen first shows at candle lighting, so today's
        # start there. On a day of Yom Tov that another follows, all of today's
        # are shown, the coming night's with them (Nosson, 22 December 2026).
        spans = [(today, None if is_holy(schedule, today, source) else candle), (tomorrow, None)]
    for day, first in spans:
        for key, name in ZMANIM:
            moment = source.zman(day, key)
            if moment is not None and (first is None or moment >= first):
                zmanim.append({"key": key, "name": name, "at": moment, "date": day})
    # The night's chatzos: twelve hours after the day's (Nosson, 22 December
    # 2026). It is worked out from the day's chatzos, not read from anywhere
    # else. It comes after midnight, so it carries the date it falls on; the
    # one of the night that started yesterday is listed while it is still to come.
    for day in (today - timedelta(days=1), *(d for d, _ in spans)):
        noon = source.zman(day, "chatzos")
        if noon is None:
            continue
        night = noon + timedelta(hours=12)
        if day < today and night <= now:
            continue
        zmanim.append(
            {"key": "chatzos_night", "name": "Chatzos (night)", "at": night, "date": night.date()}
        )
    zmanim.sort(key=lambda zman: zman["at"])
    kind = None
    if until is not None:
        # The night belongs to the day to come.
        day = tomorrow if candle is not None and now >= candle and is_holy(schedule, tomorrow, source) else today
        kind = "yom_tov" if _is_yom_tov(schedule, day, source) else "shabbos"
    return {"resting": until is not None, "until": until, "starts": starts, "zmanim": zmanim, "kind": kind}
