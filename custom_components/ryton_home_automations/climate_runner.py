"""Keeps the house's climate devices at what the climate calculator says.

Climate is not scheduling: it answers the weather and each room's
temperature, so it is no part of a day's list. Every decision is made by
the engine; this file reads the sensors, the weather and the devices, and
sends what the engine says.

The house's own outdoor sensor needs no network. The weather service is
whichever one Home Assistant has; with none to be had, the calculator
carries on without wind and forecast.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Collection, Mapping
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    EVENT_HOMEASSISTANT_STARTED,
    UnitOfSpeed,
    UnitOfTemperature,
)
from homeassistant.core import CALLBACK_TYPE, Context, HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_track_point_in_time,
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import SpeedConverter, TemperatureConverter

from .const import DOMAIN
from .engine.away import ROOMS, away_changes, mode_at
from .engine.calendar_snapshot import CalendarDataError
from .engine.climate_calc import (
    BUTTON_MOST,
    COOL,
    DRY,
    FLOOR,
    HEAT,
    HIGH,
    IDLE,
    MEDIUM,
    PRESET_NAMES,
    Weather,
    floor_weather,
    head_start,
    season_over,
)
from .engine.climate_look import (
    AWAY,
    IN_USE,
    Kept,
    Order,
    Seen,
    as_stored,
    away_units,
    changed_by_hand,
    client_sets,
    combined_mode,
    from_stored,
    logged,
    look,
    next_moment,
    resume,
    settings_changed,
    suspend,
    thermostat_sets,
    unit_moments,
)
from .engine.climate_setup import FAN, THERMOSTATS, Setup, Unit, read_setup
from .engine.day_resolver import UnresolvedDayError
from .engine.time_resolver import ScheduleError, ZmanUnavailableError

if TYPE_CHECKING:
    from .scheduler import Scheduler

_LOGGER = logging.getLogger(__name__)

# Version 2 is the calculator's. What version 1 kept, of the climate rules, is dropped.
STORAGE_VERSION = 2
# Whose change a device's report is, is told first by Home Assistant's own
# mark on it (its context): the house's own command, or a person's. A report
# with no mark is the device speaking for itself, which is a change at the
# wall or its answer to the house's command. One that stands as the house
# sent it is the house's; within this long of the house's command a device
# may be halfway through answering (the mode before the temperature), so a
# report then is the house's too (Nosson, 23 December 2026; it was 2 minutes
# for every report, so a thermostat set from the app right after Resume was
# not paused).
OWN_CHANGE = timedelta(seconds=30)
# How long the marks of the house's own commands are remembered.
OWN_MARKS_KEPT = timedelta(minutes=10)
# How long today's forecast, and a radiant floor's, are gone by before being read again.
FORECAST_EVERY = timedelta(hours=1)
FLOOR_EVERY = timedelta(hours=6)
FORECAST_WAIT = 20  # seconds
# How many past days a new house reads of its own recorded outdoor readings.
SEED_DAYS = 7

_ERRORS = (CalendarDataError, ScheduleError, UnresolvedDayError, ZmanUnavailableError)
_NOT_REPORTING = ("unavailable", "unknown")
_FAN_PERCENT = {HIGH: 100, MEDIUM: 66}
_MODE_WORDS = {HEAT: "Heating", COOL: "Cooling", DRY: "Drying", IDLE: "Off"}


class _Store(Store[dict[str, Any]]):
    async def _async_migrate_func(self, old_major: int, old_minor: int, old: Any) -> dict[str, Any]:
        # What was kept of the climate rules has no place with the calculator.
        return {}


def _float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


class ClimateRunner:
    """The house's running climate calculator."""

    def __init__(self, hass: HomeAssistant, scheduler: Scheduler) -> None:
        self.hass = hass
        self.scheduler = scheduler
        self.kept = Kept()
        # Where each device stood at the last look, for whatever shows it.
        self.lines: Mapping[str, Mapping[str, Any]] = {}
        # Whether the schedule has a climate device, so that climate runs at all.
        self.active = False
        # While the day's lists are being fixed there are none to go by: a
        # look then would take every device to be in day.
        self.fixing = False
        self._store = _Store(hass, STORAGE_VERSION, f"{DOMAIN}.climate")
        self._stops: list[CALLBACK_TYPE] = []
        self._next: CALLBACK_TYPE | None = None
        self._looking = False
        self._again = False
        self._sending: set[str] = set()
        self._sent_at: dict[str, datetime] = {}
        # The marks (context ids) of the commands the house itself sent.
        self._own: dict[str, datetime] = {}
        self._problem: str | None = None
        self._high: tuple[datetime, date, float | None] | None = None
        self._floor: tuple[datetime, Weather] | None = None
        self._seeded = False
        # The devices not yet checked, since Home Assistant started, against
        # what was last sent. None until the first look.
        self._unchecked: set[str] | None = None
        # While Home Assistant starts, devices come back bit by bit. They are
        # checked once it has started.
        if not hass.is_running:
            hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, self._tick)

    async def async_load(self) -> None:
        self.kept = from_stored(await self._store.async_load())

    async def _async_save(self) -> None:
        await self._store.async_save(as_stored(self.kept))

    # --- reading the schedule ---------------------------------------------

    def _report(self, message: str | None) -> None:
        if message is not None and message != self._problem:
            self.scheduler.report(message)
        self._problem = message

    def _setup(self) -> Setup | None:
        """The schedule's climate setup, or None when it has none or it cannot run."""
        try:
            setup = read_setup(self.scheduler.schedule)
        except ScheduleError as err:
            self._report(f"Climate is not understood, so no climate device is set: {err}")
            return None
        if setup is None or not setup.units:
            self._problem = None
            return None
        own = self.hass.config.units.temperature_unit
        if setup.celsius != (own == UnitOfTemperature.CELSIUS):
            self._report(
                "Climate was set up in another unit of temperature than this house uses, "
                "so no climate device is set. Open the Climate tab in the form and publish again."
            )
            return None
        self._problem = None
        # A device deleted from Home Assistant, or hidden or disabled there,
        # is not a climate device of this house any more.
        units = {e: unit for e, unit in setup.units.items() if not self._gone(e)}
        if len(units) != len(setup.units):
            if not units:
                return None
            setup = replace(setup, units=units)
        return setup

    def _gone(self, entity_id: str) -> bool:
        entry = er.async_get(self.hass).async_get(entity_id)
        if entry is None:
            return self.hass.states.get(entity_id) is None
        return entry.disabled_by is not None or entry.hidden_by is not None

    # --- watching -----------------------------------------------------------

    @callback
    def async_stop(self) -> None:
        for stop in self._stops:
            stop()
        self._stops = []
        if self._next is not None:
            self._next()
            self._next = None

    async def async_fix(self, calendar: Any) -> None:
        """Watch from now. Called each time the day's lists are fixed.

        The moments each device goes to night and to day come from those
        lists, so they are fixed with them.
        """
        self.async_stop()
        self.fixing = False
        setup = self._setup()
        self.active = setup is not None
        if setup is None:
            self.lines = {}
            return
        # Every 15 minutes. Night, Morning and the head start have a timer of their own.
        self._stops.append(
            async_track_time_change(self.hass, self._tick, minute=(0, 15, 30, 45), second=0)
        )
        self._stops.append(
            async_track_state_change_event(self.hass, sorted(setup.units), self._device_changed)
        )
        # Not waited for: setting a device takes a while.
        self._tick()

    @callback
    def _tick(self, _event: Any = None) -> None:
        self.hass.async_create_task(self.async_look())

    # --- what the house reads -----------------------------------------------

    def _temperature(self, entity_id: str | None, attribute: str | None = None) -> float | None:
        """A temperature in °F, from a sensor's state or an entity's attribute."""
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None or state.state in _NOT_REPORTING:
            return None
        own = self.hass.config.units.temperature_unit
        if attribute is None:
            value, unit = state.state, state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) or own
        else:
            value = state.attributes.get(attribute)
            unit = state.attributes.get("temperature_unit") or own
            if state.domain == "climate":
                unit = own  # a thermostat reports in the house's unit
        number = _float(value)
        if number is None:
            return None
        try:
            return TemperatureConverter.convert(number, unit, UnitOfTemperature.FAHRENHEIT)
        except Exception:  # noqa: BLE001 - a unit that is not a temperature
            return None

    def _humidity(self, unit: Unit) -> float | None:
        if unit.humidity_sensor:
            state = self.hass.states.get(unit.humidity_sensor)
            return _float(state.state) if state is not None else None
        state = self.hass.states.get(unit.entity_id)
        return _float(state.attributes.get("current_humidity")) if state is not None else None

    def _seen(self, unit: Unit) -> Seen:
        state = self.hass.states.get(unit.entity_id)
        if state is None or state.state == "unavailable":
            return Seen(there=False)
        room = self._temperature(unit.temperature_sensor)
        if unit.kind not in THERMOSTATS:
            return Seen(room=room, humidity=self._humidity(unit))
        modes = state.attributes.get("hvac_modes") or ()
        step = _float(state.attributes.get("target_temp_step"))
        return Seen(
            own=self._temperature(unit.entity_id, "current_temperature"),
            room=room,
            humidity=self._humidity(unit),
            has_dry="dry" in modes,
            # One with only a combined mode heats and cools through it.
            can_heat="heat" in modes or combined_mode(modes) is not None,
            can_cool="cool" in modes or combined_mode(modes) is not None,
            step=step if step and step > 0 else 1.0,
            lowest=self._temperature(unit.entity_id, "min_temp"),
        )

    def _wind(self, setup: Setup) -> float | None:
        """The weather service's wind, in miles an hour."""
        state = self.hass.states.get(setup.weather) if setup.weather else None
        if state is None or state.state in _NOT_REPORTING:
            return None
        number = _float(state.attributes.get("wind_speed"))
        if number is None:
            return None
        unit = state.attributes.get("wind_speed_unit") or UnitOfSpeed.MILES_PER_HOUR
        try:
            return SpeedConverter.convert(number, unit, UnitOfSpeed.MILES_PER_HOUR)
        except Exception:  # noqa: BLE001 - a unit that is not a speed
            return None

    async def _async_forecast(self, setup: Setup, kind: str) -> list[Mapping[str, Any]]:
        """The weather service's forecast, or nothing when it cannot be had."""
        if not setup.weather or self.hass.states.get(setup.weather) is None:
            return []
        try:
            async with asyncio.timeout(FORECAST_WAIT):
                answer = await self.hass.services.async_call(
                    "weather", "get_forecasts", {"entity_id": setup.weather, "type": kind},
                    blocking=True, return_response=True,
                )
        except Exception:  # noqa: BLE001 - with no forecast the calculator carries on
            return []
        found = ((answer or {}).get(setup.weather) or {}).get("forecast")
        return [one for one in found if isinstance(one, Mapping)] if isinstance(found, list) else []

    def _forecast_temperature(self, setup: Setup, value: Any) -> float | None:
        number = _float(value)
        state = self.hass.states.get(setup.weather) if setup.weather else None
        if number is None or state is None:
            return None
        unit = state.attributes.get("temperature_unit") or self.hass.config.units.temperature_unit
        try:
            return TemperatureConverter.convert(number, unit, UnitOfTemperature.FAHRENHEIT)
        except Exception:  # noqa: BLE001
            return None

    async def _async_high(self, setup: Setup, now: datetime, today: date) -> float | None:
        """Today's forecast high, read at most once an hour."""
        if self._high is not None and self._high[1] == today and now - self._high[0] < FORECAST_EVERY:
            return self._high[2]
        high: float | None = None
        for one in await self._async_forecast(setup, "daily"):
            when = dt_util.parse_datetime(str(one.get("datetime")))
            if when is not None and dt_util.as_local(when).date() == today:
                high = self._forecast_temperature(setup, one.get("temperature"))
                break
        self._high = (now, today, high)
        return high

    async def _async_floor(self, setup: Setup, now: datetime) -> Weather | None:
        """The next 12 hours' forecast, for a radiant floor alone. Read every 6 hours."""
        if not any(unit.kind == FLOOR for unit in setup.units.values()):
            return None
        if self._floor is not None and now - self._floor[0] < FLOOR_EVERY:
            return self._floor[1]
        temperatures: list[float] = []
        winds: list[float] = []
        state = self.hass.states.get(setup.weather) if setup.weather else None
        wind_unit = (state.attributes.get("wind_speed_unit") if state else None) or UnitOfSpeed.MILES_PER_HOUR
        for one in (await self._async_forecast(setup, "hourly"))[:12]:
            temperature = self._forecast_temperature(setup, one.get("temperature"))
            if temperature is not None:
                temperatures.append(temperature)
            wind = _float(one.get("wind_speed"))
            if wind is not None:
                try:
                    winds.append(SpeedConverter.convert(wind, wind_unit, UnitOfSpeed.MILES_PER_HOUR))
                except Exception:  # noqa: BLE001
                    pass
        found = floor_weather(temperatures, winds)
        self._floor = (now, found)
        return found

    async def _async_seed(self, setup: Setup, now: datetime) -> None:
        """A new house starts its season from its own recorded outdoor readings."""
        if self._seeded or self.kept.average is not None or not setup.outdoor:
            return
        self._seeded = True
        try:
            from homeassistant.components.recorder import get_instance, history  # noqa: PLC0415

            start = dt_util.start_of_local_day(now) - timedelta(days=SEED_DAYS)
            end = dt_util.start_of_local_day(now)
            found = await get_instance(self.hass).async_add_executor_job(
                lambda: history.state_changes_during_period(
                    self.hass, start, end, setup.outdoor, no_attributes=False
                )
            )
        except Exception:  # noqa: BLE001 - a house with nothing recorded starts from today
            return
        own = self.hass.config.units.temperature_unit
        by_day: dict[date, list[float]] = {}
        for state in found.get(setup.outdoor, ()):
            number = _float(state.state)
            if number is None:
                continue
            unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) or own
            try:
                number = TemperatureConverter.convert(number, unit, UnitOfTemperature.FAHRENHEIT)
            except Exception:  # noqa: BLE001
                continue
            by_day.setdefault(dt_util.as_local(state.last_updated).date(), []).append(number)
        days = [sum(by_day[day]) / len(by_day[day]) for day in sorted(by_day)]
        average = season_over(None, days)
        if average is not None and self.kept.average is None:
            self.kept = replace(self.kept, average=average)

    # --- one look -----------------------------------------------------------

    def _lists(self) -> list[Any]:
        lists = [*self.scheduler.day_lists]
        if self.scheduler.next_day is not None:
            lists.append(self.scheduler.next_day)
        return lists

    def _away(self, setup: Setup, now: datetime, tz: ZoneInfo) -> set[str]:
        schedule = self.scheduler.schedule
        try:
            mode = mode_at(schedule, away_changes(schedule, self.scheduler.changes), now, tz)
        except (*_ERRORS, KeyError, TypeError, ValueError):
            mode = None
        lists = self.scheduler.day_lists
        rooms_off = lists[-1].rooms_off if lists else frozenset()
        if mode is None:
            return away_units(setup, None, (), rooms_off)
        # With some rooms, those ticked run climate. With a preset, those the
        # client ticked for climate; the yearly away dates tick none.
        kept_rooms = mode.rooms if mode.run == ROOMS else mode.climate_rooms
        return away_units(setup, mode.run, kept_rooms, rooms_off)

    async def async_look(self) -> None:
        """Look at climate now and set what the engine says. One look at a time."""
        if self._looking:
            self._again = True
            return
        self._looking = True
        try:
            while True:
                self._again = False
                await self._async_look()
                if not self._again:
                    break
        except Exception:  # noqa: BLE001 - climate must never stop the schedule
            _LOGGER.exception("Climate could not be looked at")
        finally:
            self._looking = False

    async def _async_look(self) -> None:
        if self.scheduler.schedule is None or not self.active or self.fixing:
            return
        setup = self._setup()
        if setup is None:
            return
        tz = ZoneInfo(self.hass.config.time_zone)
        now = dt_util.now()
        local = now.astimezone(tz)
        today = local.date()
        await self._async_seed(setup, now)

        lists = self._lists()
        nights: dict[str, tuple[datetime, ...]] = {}
        mornings: dict[str, tuple[datetime, ...]] = {}
        for entity_id, unit in setup.units.items():
            try:
                nights[entity_id], mornings[entity_id] = unit_moments(lists, unit, tz, setup)
            except (*_ERRORS, KeyError, TypeError, ValueError):
                nights[entity_id], mornings[entity_id] = (), ()

        weather = Weather(
            wind=self._wind(setup),
            forecast_high=await self._async_high(setup, now, today),
            morning=local.hour < 12,
        )
        self._check_after_start(setup)
        was = self.kept
        looked = look(
            setup, was, now, today,
            sensor=self._temperature(setup.outdoor),
            service=self._temperature(setup.weather, "temperature"),
            weather=weather,
            floor=await self._async_floor(setup, now),
            seen={entity_id: self._seen(unit) for entity_id, unit in setup.units.items()},
            nights=nights,
            mornings=mornings,
            away=self._away(setup, now, tz),
        )
        differs = looked.shown != self.lines
        self.kept, self.lines = looked.kept, looked.shown
        self._say_cold(looked.shown)
        failing = await self._async_send(setup, looked.orders) if looked.orders else {}
        self._note(setup, looked.notes, failing)
        if looked.orders or looked.notes or failing:
            await self.scheduler._async_save()  # noqa: SLF001 - the history
            await self._async_save()
        elif looked.kept != was:
            self._store.async_delay_save(lambda: as_stored(self.kept), 60)
        if differs or looked.orders:
            self.scheduler._lists_changed()  # noqa: SLF001 - whatever shows climate
        self._time_next(setup, now, nights, mornings)

    def _time_next(
        self, setup: Setup, now: datetime,
        nights: Mapping[str, Collection[datetime]], mornings: Mapping[str, Collection[datetime]],
    ) -> None:
        """Set a timer for the next moment a device goes to night or to day."""
        if self._next is not None:
            self._next()
            self._next = None
        outdoor = self.kept.outdoors.value
        coming: list[datetime] = []
        for entity_id, unit in setup.units.items():
            for heating in (True, False):
                lead = head_start(outdoor, heating=heating, least=unit.head_start)
                found = next_moment(
                    now, nights.get(entity_id, ()), mornings.get(entity_id, ()), lead,
                    wake_up=self.kept.client.wake_up,
                )
                if found is not None:
                    coming.append(found)
        if coming:
            self._next = async_track_point_in_time(self.hass, self._tick, min(coming))

    # --- sending ------------------------------------------------------------

    def _calls(self, order: Order) -> list[tuple[str, str, dict[str, Any]]]:
        entity = {"entity_id": order.entity_id}
        if order.kind in THERMOSTATS:
            mode, temperatures = self._thermostat(order.entity_id, order.mode, order.target)
            calls = [("climate", "set_hvac_mode", {**entity, "hvac_mode": mode})]
            if temperatures:
                calls.append(("climate", "set_temperature", {**entity, **temperatures}))
            return calls
        domain = order.entity_id.split(".", 1)[0]
        if order.kind == FAN and order.on and domain == "fan":
            state = self.hass.states.get(order.entity_id)
            features = (state.attributes.get("supported_features") or 0) if state else 0
            if features & 1:  # it can be given a speed
                percent = _FAN_PERCENT.get(order.speed or "", 33)
                return [("fan", "turn_on", {**entity, "percentage": percent})]
        return [(domain, "turn_on" if order.on else "turn_off", entity)]

    def _thermostat(
        self, entity_id: str, mode: str | None, target: float | None, state: Any = None
    ) -> tuple[str | None, dict[str, float]]:
        """The mode and temperatures a thermostat is sent, by the modes it has."""
        state = state or self.hass.states.get(entity_id)
        attributes = state.attributes if state is not None else {}
        return thermostat_sets(
            mode, target, attributes.get("hvac_modes") or (),
            ranged=bool((attributes.get("supported_features") or 0) & 2),
            lowest=_float(attributes.get("min_temp")),
            highest=_float(attributes.get("max_temp")),
        )

    async def _async_send(self, setup: Setup, orders: Collection[Order]) -> dict[str, str]:
        """Send each order, one device at a time. Return each device that did not take it."""
        failing: dict[str, str] = {}
        first = True
        for order in orders:
            if not first and setup.command_pause > 0:
                await asyncio.sleep(setup.command_pause)
            first = False
            self._sending.add(order.entity_id)
            mark = Context()
            self._remember_own(mark.id)
            try:
                for domain, service, data in self._calls(order):
                    await self.hass.services.async_call(
                        domain, service, data, blocking=True, context=mark
                    )
            except Exception as err:  # noqa: BLE001 - one device must not stop the others
                failing[order.entity_id] = str(err) or type(err).__name__
                # Not remembered as sent, so the next look tries again.
                self.kept = replace(
                    self.kept,
                    sent={e: mark for e, mark in self.kept.sent.items() if e != order.entity_id},
                )
            finally:
                self._sent_at[order.entity_id] = dt_util.now()
                self._sending.discard(order.entity_id)
        return failing

    def _say_cold(self, lines: Mapping[str, Mapping[str, Any]]) -> None:
        """A room that dropped below the away temperature while away: reported once, until it is back over it."""
        cold: dict[str, Mapping[str, Any]] = {}
        for entity_id, line in lines.items():
            if isinstance(line.get("cold"), Mapping):
                cold.setdefault(str(line.get("room") or entity_id), line["cold"])
        was = getattr(self, "_cold", set())
        for room, reading in cold.items():
            if room in was:
                continue
            area = ar.async_get(self.hass).async_get_area(room)
            name = area.name if area else self._name(room)
            self.scheduler.report(
                f"Climate: {name} is at {reading['room']}°, below the away temperature of {reading['below']}°."
            )
        self._cold = set(cold)

    def _name(self, entity_id: str) -> str:
        state = self.hass.states.get(entity_id)
        return state.name if state is not None else entity_id

    def _note(
        self, setup: Setup, notes: Collection[tuple[str, str]], failing: Mapping[str, str]
    ) -> None:
        """Write what matters into the house's history: one line for one look (Nosson, 20 December 2026)."""
        areas = ar.async_get(self.hass)

        def line(entity_id: str, text: str, why: str | None) -> dict[str, Any]:
            unit = setup.units.get(entity_id)
            room = getattr(unit, "room", None) or ""
            area = areas.async_get_area(room) if room else None
            return {
                "room": room,
                "room_name": area.name if area else (room or "Whole home"),
                "entity": entity_id,
                "name": self._name(entity_id),
                "text": text,
                "ok": why is None,
                **({"why": why} if why is not None else {}),
            }

        lines = [f"{entity_id}: {reason}" for entity_id, reason in failing.items()]
        noted = [pair for pair in notes if pair[0] not in failing]
        if noted or failing:
            only = noted[0] if len(noted) == 1 and not failing else None
            self.scheduler._note_history(  # noqa: SLF001
                f"Climate: {self._name(only[0])} {only[1]}" if only else "Climate",
                len(noted) + len(failing),
                lines,
                sets=[
                    *(line(entity_id, words, None) for entity_id, words in noted),
                    *(line(entity_id, "", reason) for entity_id, reason in failing.items()),
                ],
            )
        if failing:
            listed = "\n".join(f"- {line}" for line in lines)
            self.scheduler.report(f"Climate: {len(lines)} did not take what was sent.\n{listed}")

    # --- a change by hand ---------------------------------------------------

    def _remember_own(self, mark: str) -> None:
        now = dt_util.now()
        self._own = {m: at for m, at in self._own.items() if now - at < OWN_MARKS_KEPT}
        self._own[mark] = now

    def _is_own(self, entity_id: str, new: Any, context: Any = None) -> bool:
        """Whether a device's report is of what the house itself set."""
        mark = getattr(context, "id", None)
        if mark is not None and mark in self._own:
            return True
        if getattr(context, "user_id", None) is not None:
            # A person's command, as from Home Assistant's own pages: never the house's.
            return False
        if self._as_sent(entity_id, new):
            return True
        if entity_id in self._sending:
            return True
        sent_at = self._sent_at.get(entity_id)
        return sent_at is not None and dt_util.now() - sent_at < OWN_CHANGE

    def _as_sent(self, entity_id: str, new: Any) -> bool:
        """Whether a device stands as it was last sent."""
        mark = self.kept.sent.get(entity_id)
        if mark is None:
            return False
        mode, target, on, _speed = mark
        if on is not None:
            return (new.state != "off") == on
        sent_mode, temperatures = self._thermostat(entity_id, mode, target, new)
        if new.state != sent_mode:
            return False
        for key, value in temperatures.items():
            reported = _float(new.attributes.get(key))
            if reported is None or abs(reported - value) >= 0.26:
                return False
        return True

    def _check_after_start(self, setup: Setup) -> None:
        """Once after Home Assistant starts, see that each device still stands
        as it was last sent. One that came back otherwise is sent again.

        A device may not report yet when the house starts, so each is checked
        at the first look at which it reports. One held after a change by
        hand, or suspended, is left. Nothing is checked while Home Assistant
        is still starting: a device is then still coming back.
        """
        if not self.hass.is_running:
            return
        if self._unchecked is None:
            self._unchecked = set(setup.units)
        for entity_id in sorted(self._unchecked):
            if entity_id not in setup.units:
                self._unchecked.discard(entity_id)
                continue
            state = self.hass.states.get(entity_id)
            if state is None or state.state in _NOT_REPORTING:
                continue
            self._unchecked.discard(entity_id)
            if entity_id in self.kept.paused or entity_id in self.kept.suspended:
                continue
            if entity_id in self.kept.sent and not self._as_sent(entity_id, state):
                self.kept = replace(
                    self.kept,
                    sent={e: mark for e, mark in self.kept.sent.items() if e != entity_id},
                )
                self.scheduler._note_history(  # noqa: SLF001
                    f"Climate: {self._name(entity_id)} was not as it was set after a restart, "
                    "and is set again", 1, [],
                )

    @callback
    def _device_changed(self, event: Any) -> None:
        entity_id = event.data["entity_id"]
        new, old = event.data.get("new_state"), event.data.get("old_state")
        if new is None or old is None:
            return
        # A device coming back after a start is not a change by hand.
        if self._unchecked is None or entity_id in self._unchecked:
            return
        if not settings_changed(old.state, old.attributes, new.state, new.attributes):
            return
        if self._is_own(entity_id, new, getattr(event, "context", None)):
            return
        self.set_by_person(entity_id)

    @callback
    def set_by_person(self, entity_id: str) -> None:
        """A climate device was set by someone, not by the calculator: it is left for its hours.

        Called for a device's own report of such a change, and by the house
        for a device set from the app, which is a person's choice by that
        fact alone, whenever it comes. It is written in History once, when
        the pause starts; a further change while paused only moves its end.
        """
        setup = self._setup() if self.active else None
        if setup is None or entity_id not in setup.units:
            return
        if entity_id in self.kept.suspended:
            return
        was_paused = entity_id in self.kept.paused
        self.kept = changed_by_hand(self.kept, setup, entity_id, dt_util.now())
        until = self.kept.paused.get(entity_id)
        if until is not None and not was_paused:
            self.scheduler._note_history(  # noqa: SLF001
                f"Climate: {self._name(entity_id)} was changed by hand, and is left until "
                f"{dt_util.as_local(until).strftime('%H:%M')}", 1, [],
            )
        self.hass.async_create_task(self._async_changed())

    async def _async_changed(self) -> None:
        """Save, and look again at once so that what is shown is where each device stands now."""
        await self._async_save()
        await self.scheduler._async_save()  # noqa: SLF001
        await self.async_look()
        self.scheduler._lists_changed()  # noqa: SLF001

    # --- the client ---------------------------------------------------------

    def _text(self, line: Mapping[str, Any]) -> str | None:
        """What a device is doing, in words."""
        if line.get("state") not in (IN_USE, AWAY):
            return None
        mode = line.get("mode")
        if mode is not None:
            return _MODE_WORDS.get(mode, mode)
        if line.get("on") is not None:
            return "On" if line["on"] else "Off"
        return None

    def _last_ran(self) -> str | None:
        """``heat`` or ``cool``: whichever a device of the house ran last, or None."""
        latest: tuple[datetime, str] | None = None
        for one in self.kept.running.values():
            for side, at in ((HEAT, one.heated), (COOL, one.cooled)):
                if at is not None and (latest is None or at > latest[0]):
                    latest = (at, side)
        return latest[1] if latest else None

    def shown(self) -> dict[str, Any] | None:
        """What the client is shown of climate, or None when no climate runs."""
        if not self.active:
            return None
        setup = self._setup()
        if setup is None:
            return None
        outdoor = self.kept.outdoors.value
        if outdoor is not None and setup.celsius:
            outdoor = (outdoor - 32) * 5 / 9
        devices: dict[str, dict[str, Any]] = {}
        for entity_id in setup.units:
            line = dict(self.lines.get(entity_id) or {"state": IN_USE})
            line["text"] = self._text(line)
            # How long the device is left alone after a change by hand, for the app's words.
            line["pause_hours"] = round(setup.units[entity_id].pause.total_seconds() / 3600, 2)
            # Whether the house's presets move it: not one with a preset of its
            # own, the form's or the client's for its room.
            unit = setup.units[entity_id]
            own = self.kept.client.of(unit.room or entity_id)
            line["with_house"] = unit.device.with_house and own.room_heat is None and own.room_cool is None
            devices[entity_id] = line
        client = self.kept.client

        def named(preset: Any) -> str:
            return preset if isinstance(preset, str) else "custom"

        # The preset each room, and each device tied to no room, has without a
        # choice of the client's for it: the form's, or the house's as it
        # stands. None where a room's devices differ.
        house_set = {"heat": named(setup.house.heat_preset), "cool": named(setup.house.cool_preset)}
        set_up: dict[str, dict[str, str | None]] = {}
        for entity_id, unit in setup.units.items():
            own = {
                "heat": named(unit.device.heat_preset or client.house_heat or setup.house.heat_preset),
                "cool": named(unit.device.cool_preset or client.house_cool or setup.house.cool_preset),
            }
            held = set_up.setdefault(unit.room or entity_id, dict(own))
            for which in ("heat", "cool"):
                if held[which] != own[which]:
                    held[which] = None
        return {
            "set_up": {"house": house_set, "rooms": set_up},
            "has_source": bool(setup.outdoor or setup.weather),
            "outdoor": outdoor,
            # Which of heating and cooling a device of the house last ran, for "warmer" by voice.
            "last_ran": self._last_ran(),
            # Whether heating and cooling may run at all in this weather.
            "allowed": {"heat": self.kept.allowed.heat, "cool": self.kept.allowed.cool},
            # How far one step of a preset moves a target, in the house's unit.
            "preset_step": round(5 / 9, 2) if setup.celsius else 1.0,
            "unit": self.hass.config.units.temperature_unit,
            "devices": devices,
            # What the client can choose among, and how far a button goes.
            "presets": [{"id": preset, "name": name} for preset, name in PRESET_NAMES.items()],
            "button_most": BUTTON_MOST,
            "client": {
                "wake_up": client.wake_up,
                "house_button": client.house_button,
                "house_heat": client.house_heat,
                "house_cool": client.house_cool,
                "rooms": {room: dict(own) for room, own in client.rooms.items()},
            },
        }

    def _check_device(self, entity_id: str) -> Setup:
        setup = self._setup() if self.active else None
        if setup is None:
            raise ScheduleError("this house runs no climate")
        if entity_id not in setup.units:
            raise ScheduleError(f"{entity_id} is not a climate device of this house")
        return setup

    async def async_suspend(self, entity_id: str, until: datetime | None) -> None:
        """The client suspends a device, until a time or until it is resumed."""
        self._check_device(entity_id)
        self.kept = suspend(self.kept, entity_id, until)
        self.scheduler._note_history(  # noqa: SLF001
            f"Climate: {self._name(entity_id)} was suspended", 1, []
        )
        await self._async_changed()

    async def async_resume(self, entity_id: str) -> None:
        """The client resumes a device: it is set by the calculator now."""
        self._check_device(entity_id)
        self.kept = resume(self.kept, entity_id)
        self.scheduler._note_history(  # noqa: SLF001
            f"Climate: {self._name(entity_id)} was resumed", 1, []
        )
        await self._async_save()
        await self.async_look()
        self.scheduler._lists_changed()  # noqa: SLF001

    def _room_name(self, room: str) -> str:
        area = ar.async_get(self.hass).async_get_area(room)
        return area.name if area is not None else room

    async def async_client_sets(
        self, room: str | None, *, device: str | None = None,
        button: Any = None, heat: Any = ..., cool: Any = ..., wake_up: bool | None = None,
    ) -> None:
        """The client moves a warmer/cooler button or chooses a preset.

        For the house, for one room, or for ``device``: a climate device
        tied to no room, as a central zone, which is kept by its entity.
        Raises ValueError for one that is not understood, and ScheduleError
        in a house that runs no climate, for a room with no climate device
        or for a device that is not one tied to no room.
        """
        setup = self._setup() if self.active else None
        if setup is None:
            raise ScheduleError("this house runs no climate")
        if room is not None and not any(unit.room == room for unit in setup.units.values()):
            raise ScheduleError(f"{room} has no climate device")
        if device is not None:
            unit = setup.units.get(device)
            if room is not None or unit is None:
                raise ScheduleError(f"{device} is not a climate device of this house")
            if unit.room is not None:
                raise ScheduleError(f"{device} is tied to a room, and goes by that room's")
            room = device
        if wake_up is not None and room is not None:
            raise ScheduleError("the warmer morning is for the whole house")
        was = self.kept.client
        now = client_sets(was, room, button=button, heat=heat, cool=cool)
        if wake_up is not None:
            now = replace(now, wake_up=bool(wake_up))
        if now == was:
            return
        self.kept = replace(self.kept, client=now)
        if now.wake_up != was.wake_up:
            self.scheduler._note_history(  # noqa: SLF001
                f"Climate: the warmer morning was turned {'on' if now.wake_up else 'off'}", 1, []
            )
        # Each change goes into the log the website is sent.
        moment = dt_util.now()
        for what, given in (("button", button), ("heat", heat), ("cool", cool)):
            if given is ... or (what == "button" and given is None):
                continue
            self.kept = logged(
                self.kept, moment, room, what,
                int(given) if what == "button" else given or None, celsius=setup.celsius,
            )
        who = (
            "the house" if room is None
            else self._name(device) if device is not None
            else self._room_name(room)
        )
        if button is not None:
            amount = int(button)
            words = (
                "has its warmer/cooler button back at 0" if amount == 0
                else f"was set {abs(amount)}° {'warmer' if amount > 0 else 'cooler'}"
            )
            self.scheduler._note_history(f"Climate: {who} {words}", 1, [])  # noqa: SLF001
        for given, which in ((heat, "heating"), (cool, "cooling")):
            if given is ...:
                continue
            words = (
                f"was set to {PRESET_NAMES[given]}" if given
                else "is back to as it was set up"
            )
            self.scheduler._note_history(  # noqa: SLF001
                f"Climate: {who}, the {which} preset {words}", 1, []
            )
        # The choice is kept at once, so the client's view has its answer.
        # Setting the devices, one at a time, goes on after it.
        await self._async_save()
        await self.scheduler._async_save()  # noqa: SLF001
        self.scheduler._lists_changed()  # noqa: SLF001
        self.hass.async_create_task(self._async_look_after())

    async def _async_look_after(self) -> None:
        """Look at climate now, after a choice of the client's was kept."""
        await self.async_look()
        self.scheduler._lists_changed()  # noqa: SLF001
