"""Reads Home Assistant's Jewish Calendar integration for a span of dates.

This is the only place the house asks Home Assistant for the calendar. It
makes one local service call and hands the events to the engine's parser.
No network is involved.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.core import HomeAssistant

from .engine.calendar_snapshot import CalendarDataError, CalendarSnapshot, parse_events
from .engine.zmanim_calc import exact, place_from

# The schedule's settings as they stand, set once the house has its scheduler: a house whose
# settings ask for it has its zmanim worked out exactly (Nosson, 20 December 2026).
settings_of: Callable[[], Mapping[str, Any] | None] = lambda: None  # noqa: E731


def _where(hass: HomeAssistant) -> dict[str, Any]:
    """Where the house is: as the Jewish Calendar has it, else as Home Assistant does."""
    where: dict[str, Any] = {
        "latitude": hass.config.latitude,
        "longitude": hass.config.longitude,
        "elevation": hass.config.elevation,
        "time_zone": hass.config.time_zone,
    }
    for entry in hass.config_entries.async_entries("jewish_calendar"):
        for key in where:
            found = {**entry.data, **entry.options}.get(key)
            if found not in (None, ""):
                where[key] = found
        break
    return where

DAILY_EVENTS = "calendar.jewish_calendar_daily_events"
YEARLY_EVENTS = "calendar.jewish_calendar_yearly_events"


async def async_read_calendar(
    hass: HomeAssistant,
    first: date,
    last: date,
    daily_entity: str = DAILY_EVENTS,
    yearly_entity: str = YEARLY_EVENTS,
) -> CalendarSnapshot:
    """Return the Jewish Calendar for ``first`` to ``last``."""
    tz = ZoneInfo(hass.config.time_zone)
    # An all-day event is left out when the span asked for ends on the
    # midnight after it, so ask for one day more than needed.
    start = datetime.combine(first, time.min, tz)
    end = datetime.combine(last + timedelta(days=2), time.min, tz)

    response = await hass.services.async_call(
        "calendar",
        "get_events",
        {
            "entity_id": [daily_entity, yearly_entity],
            "start_date_time": start.isoformat(),
            "end_date_time": end.isoformat(),
        },
        blocking=True,
        return_response=True,
    )

    events = {}
    for entity_id in (daily_entity, yearly_entity):
        found = (response or {}).get(entity_id)
        if found is None:
            raise CalendarDataError(f"Home Assistant has no calendar {entity_id}")
        events[entity_id] = found.get("events", [])

    read = parse_events(events[daily_entity], events[yearly_entity], tz, first, last)
    place = place_from(settings_of(), _where(hass))
    if place is None:
        return read
    # Which dates have which zmanim is still the calendar's word; only the times are the house's own.
    return read.with_zmanim(await hass.async_add_executor_job(exact, read.zmanim_read(), place))
