"""The house's own zmanim, worked out to the second.

Since 20 December 2026 (Nosson: "as perfect as possible and go with
kosherjava") a house whose settings ask for it works its zmanim out itself,
with the Python port of KosherJava's astronomical calculation that is packed
in ``engine/vendor`` (see its ``THIRD_PARTY.md``). Nothing is fetched (rule 2).

Which date is which kind of day, and on which dates there is a candle
lighting or a havdalah, is still the Jewish Calendar's word. Only the times
are worked out here, each by the same opinion the Jewish Calendar gave it:

- alos: the sun 16.1 degrees under the horizon
- netz, shkia: sunrise and sunset, at sea level unless the house counts its
  elevation
- sof zman shema and tefilla (Gra), mincha gedola, mincha ketana, plag: in
  hours of a day from sunrise to sunset
- sof zman shema and tefilla (Magen Avraham): in hours of a day from alos to
  the sun 16.1 degrees under the horizon at night
- chatzos: half way from sunrise to sunset
- tzeis: 18 such minutes after sunset, unless the house's settings choose
  another opinion (``tzeis``): the sun so many degrees under the horizon, so
  many minutes after sunset, or so many such minutes after sunset
- candle lighting and havdalah: as many minutes from sunset as the Jewish
  Calendar had them

This module does not import Home Assistant.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .vendor.zmanim.astronomical_calendar import AstronomicalCalendar
from .vendor.zmanim.util.geo_location import GeoLocation

# 90 degrees is the horizon; alos is 16.1 degrees under it.
_ALOS_ZENITH = 106.1

# Those worked out from the sun alone. Candle lighting and havdalah follow shkia.
SUN_KEYS = (
    "alos", "netz", "sof_zman_shema_gra", "sof_zman_shema_mga",
    "sof_zman_tefilla_gra", "sof_zman_tefilla_mga", "chatzos", "mincha_gedola",
    "mincha_ketana", "plag", "shkia", "tzeis",
)
FOLLOW_SHKIA = ("candle_lighting", "havdalah")


@dataclass(frozen=True)
class Place:
    """Where the house is. ``elevation`` in metres; None is sea level."""

    latitude: float
    longitude: float
    time_zone: str
    elevation: float | None = None
    # The opinion for tzeis: ("zmaniyos", 18), ("minutes", 72) or ("degrees", 8.5).
    tzeis: tuple[str, float] = ("zmaniyos", 18.0)
    # The elevation is counted for shkia alone: sunrise, the hours and tzeis are
    # for a level horizon, as MyZmanim has Jerusalem (Nosson, 22 December 2026).
    shkia_only: bool = False


def zmanim_of(day: date, place: Place) -> dict[str, datetime]:
    """The zmanim of ``day`` that come from the sun alone, to the second.

    One that the sun does not give that day, as in the far north, is left out.
    """
    counted = place.elevation is not None and place.elevation > 0
    where = GeoLocation(
        "house", place.latitude, place.longitude, place.time_zone,
        elevation=float(place.elevation) if counted else 0.0,
    )
    calendar = AstronomicalCalendar(geo_location=where, date=day)
    whole = counted and not place.shkia_only
    sunrise = calendar.sunrise() if whole else calendar.sea_level_sunrise()
    sunset = calendar.sunset() if whole else calendar.sea_level_sunset()
    dawn = calendar.sunrise_offset_by_degrees(_ALOS_ZENITH)
    dusk = calendar.sunset_offset_by_degrees(_ALOS_ZENITH)

    found: dict[str, datetime | None] = {"alos": dawn, "netz": sunrise, "shkia": sunset}
    if sunrise is not None and sunset is not None:
        hour = (sunset - sunrise) / 12
        found.update(
            sof_zman_shema_gra=sunrise + 3 * hour,
            sof_zman_tefilla_gra=sunrise + 4 * hour,
            chatzos=sunrise + 6 * hour,
            mincha_gedola=sunrise + 6.5 * hour,
            mincha_ketana=sunrise + 9.5 * hour,
            plag=sunset - 1.25 * hour,
        )
        kind, amount = place.tzeis
        if kind == "minutes":
            found["tzeis"] = sunset + timedelta(minutes=amount)
        elif kind == "zmaniyos":
            found["tzeis"] = sunset + hour * amount / 60
    if place.tzeis[0] == "degrees":
        # By degrees it is the same wherever the horizon is taken to be.
        found["tzeis"] = calendar.sunset_offset_by_degrees(90 + place.tzeis[1])
    if counted and place.shkia_only:
        # Only shkia itself is as seen from the house's height; candle lighting
        # and havdalah follow it, and nothing else does.
        seen = calendar.sunset()
        if seen is not None:
            found["shkia"] = seen
    if dawn is not None and dusk is not None:
        hour = (dusk - dawn) / 12
        found.update(sof_zman_shema_mga=dawn + 3 * hour, sof_zman_tefilla_mga=dawn + 4 * hour)

    tz = ZoneInfo(place.time_zone)
    return {
        key: moment.astimezone(tz).replace(microsecond=0)
        for key, moment in found.items()
        if moment is not None
    }


def exact(
    read: Mapping[tuple[date, str], datetime], place: Place
) -> dict[tuple[date, str], datetime]:
    """The zmanim the Jewish Calendar gave, each at its exact time.

    ``read`` is what was read, by date and key. A zman is kept only where the
    calendar had it, so a date still has a candle lighting or a havdalah only
    where the calendar says so. One that cannot be worked out is left as read.
    """
    out: dict[tuple[date, str], datetime] = {}
    days: dict[date, dict[str, datetime]] = {}
    for (day, key), was in read.items():
        if day not in days:
            try:
                days[day] = zmanim_of(day, place)
            except Exception:  # noqa: BLE001 - a date it cannot do is left as read
                days[day] = {}
        ours = days[day]
        if key in SUN_KEYS and key in ours:
            out[(day, key)] = ours[key]
        elif key in FOLLOW_SHKIA and "shkia" in ours and (day, "shkia") in read:
            # As many minutes before or after sunset as the calendar had it.
            out[(day, key)] = ours["shkia"] + (was - read[(day, "shkia")])
        else:
            out[(day, key)] = was
    return out


def _tzeis(asked: object) -> tuple[str, float]:
    """The opinion chosen for tzeis; one that makes no sense is the usual one."""
    usual = ("zmaniyos", 18.0)
    if not isinstance(asked, Mapping):
        return usual
    kind = asked.get("kind")
    try:
        amount = float(asked.get("degrees" if kind == "degrees" else "minutes"))
    except (TypeError, ValueError):
        return usual
    if kind == "degrees" and 0 < amount <= 30:
        return ("degrees", amount)
    if kind in ("minutes", "zmaniyos") and 0 < amount <= 180:
        return (str(kind), amount)
    return usual


def place_from(settings: Mapping[str, object] | None, where: Mapping[str, object]) -> Place | None:
    """The house's place where its settings ask for exact zmanim, else None.

    ``settings`` is the schedule's settings; ``where`` has ``latitude``,
    ``longitude``, ``time_zone`` and ``elevation`` as Home Assistant has them.
    """
    asked = (settings or {}).get("zmanim")
    if not isinstance(asked, Mapping) or asked.get("exact") is not True:
        return None
    try:
        how = asked.get("elevation")
        elevation = float(where.get("elevation") or 0) if how is True or how == "shkia" else None
        return Place(
            float(where["latitude"]), float(where["longitude"]), str(where["time_zone"]), elevation,
            _tzeis(asked.get("tzeis")), how == "shkia",
        )
    except (KeyError, TypeError, ValueError):
        return None


