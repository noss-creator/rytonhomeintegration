"""Keeps the house's climate devices at what the climate rule in force says.

Climate is not scheduling: it answers the outdoor temperature, so it is no
part of a day's list. Every decision is made by the engine; this file reads
the temperature, watches the devices and sends what the engine says.

Nothing here uses the network. With no reading of the outdoor temperature,
the backup rules run.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Mapping
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import (
    async_track_point_in_time,
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import TemperatureConverter

from .const import DOMAIN
from .engine.actions import _entity_calls
from .engine.away import OFF, ROOMS, away_changes, is_holy, mode_at, schedule_presets
from .engine.calendar_snapshot import CalendarDataError
from .engine.climate import (
    At,
    Climate,
    Kept,
    Rule,
    changed_by_hand,
    device_states,
    is_holy_at,
    look,
    mode_key,
    read_climate,
    resume,
    settings_changed,
    suspend,
    switched_off_now,
    time_edges,
)
from .engine.day_resolver import UnresolvedDayError
from .engine.time_resolver import ScheduleError, ZmanUnavailableError

if TYPE_CHECKING:
    from .scheduler import Scheduler

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
# A device reporting within this long of being set is reporting what the
# house set, however it words it.
OWN_CHANGE = timedelta(minutes=2)
# The room the house's own sending goes by. It is no room of the house.
_ROOM = "climate"

_ERRORS = (CalendarDataError, ScheduleError, UnresolvedDayError, ZmanUnavailableError)


class ClimateRunner:
    """The house's running climate rules."""

    def __init__(self, hass: HomeAssistant, scheduler: Scheduler) -> None:
        self.hass = hass
        self.scheduler = scheduler
        self.kept = Kept()
        # The rule in force at the last look, for whatever shows it.
        self.rule: Rule | None = None
        self.reading: float | None = None
        # The devices away mode switched off at the last look.
        self.off: set[str] = set()
        # Whether the schedule has a climate rule, so that climate runs at all.
        self.active = False
        # Says each room of the house with every entity in it.
        self.house_entities: Callable[[], Mapping[str, Collection[str]]] | None = None
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.climate")
        self._calendar: Any = None
        self._stops: list[CALLBACK_TYPE] = []
        self._looking = False
        self._again = False
        self._sending: set[str] = set()
        # For each device the house set: when, and what it should then report.
        self._sent: dict[str, tuple[datetime, list[Any]]] = {}
        self._problem: str | None = None

    async def async_load(self) -> None:
        self.kept = Kept.from_stored(await self._store.async_load())

    async def _async_save(self) -> None:
        await self._store.async_save(self.kept.as_stored())

    # --- reading the schedule ---------------------------------------------

    def _climate(self, preset: str | None = None) -> Climate | None:
        """The schedule's climate setup, or None when it has none or it is not understood."""
        try:
            climate = read_climate(self.scheduler.schedule, preset)
        except ScheduleError as err:
            message = f"The climate rules are not understood, so none of them runs: {err}"
            if message != self._problem:
                self._problem = message
                self.scheduler.report(message)
            return None
        self._problem = None
        return climate

    def _house(self) -> Mapping[str, Collection[str]]:
        if self.house_entities is None:
            return {}
        try:
            return self.house_entities()
        except Exception:  # noqa: BLE001 - climate must still run
            _LOGGER.exception("The house's rooms could not be read")
            return {}

    def _rule_lists(self) -> list[tuple[Rule, ...]]:
        """Every list of rules the schedule has: its own and each preset's."""
        lists: list[tuple[Rule, ...]] = []
        try:
            presets = list(schedule_presets(self.scheduler.schedule))
        except ScheduleError:
            presets = []
        for preset in (None, *presets):
            climate = self._climate(preset)
            if climate is not None:
                lists += [climate.rules, climate.backup]
        return lists

    # --- watching -----------------------------------------------------------

    @callback
    def async_stop(self) -> None:
        for stop in self._stops:
            stop()
        self._stops = []

    async def async_fix(self, calendar: Any) -> None:
        """Take the calendar read with the day's lists, and watch from now.

        Called each time the lists are fixed. The moments a rule's time of
        day starts or ends are fixed here, with the day's list.
        """
        self.async_stop()
        self._calendar = calendar
        self.active = False
        climate = self._climate()
        if climate is None or calendar is None:
            return
        lists = self._rule_lists()
        if not any(lists):
            # No climate rule was made in the form: nothing is watched or set.
            return
        self.active = True

        tz = ZoneInfo(self.hass.config.time_zone)
        now = dt_util.now()
        today = now.astimezone(tz).date()
        edges: set[datetime] = set()
        for rules in lists:
            for day in (today - timedelta(days=1), today):
                try:
                    edges.update(time_edges(rules, day, calendar, tz))
                except _ERRORS:
                    continue
        for edge in sorted(edge for edge in edges if edge > now):
            self._stops.append(async_track_point_in_time(self.hass, self._tick, edge))
        # Each minute, for the waits: a new band, no reading, a pause ending,
        # Shabbos coming in and going out, and a new date.
        self._stops.append(async_track_time_change(self.hass, self._tick, second=0))

        watched = set(self._devices(climate, lists))
        if watched:
            self._stops.append(
                async_track_state_change_event(self.hass, sorted(watched), self._device_changed)
            )
        if climate.outdoor:
            self._stops.append(
                async_track_state_change_event(self.hass, [climate.outdoor], self._tick)
            )
        # Not waited for: setting a device and checking it takes a while.
        self._tick()

    def _devices(self, climate: Climate, lists: Collection[Collection[Rule]]) -> list[str]:
        """Every climate device: those in the house's rooms, room by room, then any other a rule names."""
        found: dict[str, None] = {}
        for entities in self._house().values():
            for entity_id in entities:
                if climate.is_device(entity_id):
                    found[entity_id] = None
        for rules in lists:
            for rule in rules:
                for entity_id in rule.entities:
                    if climate.is_device(entity_id):
                        found[entity_id] = None
        return list(found)

    @callback
    def _tick(self, _event: Any = None) -> None:
        self.hass.async_create_task(self.async_look())

    # --- the outdoor temperature --------------------------------------------

    def _read_outdoor(self, climate: Climate) -> float | None:
        """The outdoor temperature in the house's own unit, or None when there is none."""
        if not climate.outdoor:
            return None
        state = self.hass.states.get(climate.outdoor)
        if state is None:
            return None
        if climate.outdoor.startswith("weather."):
            value = state.attributes.get("temperature")
            unit = state.attributes.get("temperature_unit")
        else:
            value = state.state
            unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        if number != number or number in (float("inf"), float("-inf")):
            return None
        own = self.hass.config.units.temperature_unit
        if unit and unit != own:
            try:
                number = TemperatureConverter.convert(number, unit, own)
            except Exception:  # noqa: BLE001 - a unit that is not a temperature
                return None
        return number

    # --- one look -----------------------------------------------------------

    def _holy(self, now: datetime, tz: ZoneInfo) -> bool:
        """Whether it is Shabbos or Yom Tov now, from when it comes in to havdalah."""
        schedule, calendar = self.scheduler.schedule, self._calendar
        lists = [*self.scheduler.day_lists]
        if self.scheduler.next_day is not None:
            lists.append(self.scheduler.next_day)
        starts = {day_list.date: day_list.shabbos_start for day_list in lists}

        def comes_in(day: date) -> datetime | None:
            return starts.get(day) or calendar.zman(day, "candle_lighting")

        try:
            return is_holy_at(
                now, tz,
                lambda day: is_holy(schedule, day, calendar),
                comes_in,
                lambda day: calendar.zman(day, "havdalah"),
            )
        except (*_ERRORS, KeyError, TypeError):
            return False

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
        schedule, calendar = self.scheduler.schedule, self._calendar
        if schedule is None or calendar is None:
            return
        tz = ZoneInfo(self.hass.config.time_zone)
        now = dt_util.now()
        try:
            away = mode_at(schedule, away_changes(schedule, self.scheduler.changes), now, tz)
        except (*_ERRORS, KeyError, TypeError, ValueError):
            away = None
        run = away.run if away is not None else None
        rooms = away.rooms if away is not None else frozenset()
        climate = self._climate(run if run not in (None, OFF, ROOMS) else None)
        if climate is None:
            return

        lists = self._rule_lists()
        if not any(lists):
            # With no climate rule made in the form, the house sets no climate
            # device, and away mode switches none off on climate's account.
            return
        off = switched_off_now(climate, run, rooms, self._house(), lists)
        self.off = set(off)
        at = At(now, tz, calendar, self._holy(now, tz))
        self.reading = self._read_outdoor(climate)
        try:
            kept, actions, rule = look(
                self.kept, climate, at, self.reading, mode=mode_key(run, rooms), off=off
            )
        except _ERRORS as err:
            _LOGGER.warning("Climate could not be worked out: %s", err)
            return

        def shown(of: Kept, its_rule: Rule | None) -> tuple[Any, ...]:
            return (
                of.marks, of.paused, of.suspended, of.mode, of.outdoor.backup,
                its_rule.id if its_rule else None,
            )

        differs = shown(kept, rule) != shown(self.kept, self.rule)
        if kept != self.kept:
            # A reading in the same band changes only the temperature kept.
            self._store.async_delay_save(lambda: self.kept.as_stored(), 30)
        self.kept, self.rule = kept, rule
        if actions:
            await self._async_set(actions, rule, off)
            # The result went into the house's history.
            await self.scheduler._async_save()  # noqa: SLF001
        if differs or actions:
            await self._async_save()
            self.scheduler._lists_changed()  # noqa: SLF001 - whatever shows climate

    async def _async_set(
        self, actions: Mapping[str, Any], rule: Rule | None, off: Collection[str]
    ) -> None:
        if all(entity_id in off for entity_id in actions):
            name = "Climate: away, switched off"
        else:
            name = f"Climate: {rule.name}" if rule is not None else "Climate"
        expected: dict[str, list[Any]] = {}
        for entity_id, action in actions.items():
            try:
                calls = _entity_calls(_ROOM, entity_id, action, 0)
            except ScheduleError:
                calls = []
            expected[entity_id] = [call.expected for call in calls if call.expected is not None]
        self._sending |= set(actions)
        try:
            await self.scheduler._async_carry_out(  # noqa: SLF001
                {_ROOM: {"entities": dict(actions)}}, name
            )
        finally:
            done = dt_util.now()
            for entity_id in actions:
                self._sent[entity_id] = (done, expected[entity_id])
            self._sending -= set(actions)

    # --- a change by hand ---------------------------------------------------

    def _is_own(self, entity_id: str, new: Any) -> bool:
        """Whether a device's report is of what the house itself set."""
        if entity_id in self._sending:
            return True
        sent = self._sent.get(entity_id)
        if sent is None:
            return False
        when, expected = sent
        if dt_util.now() - when < OWN_CHANGE:
            return True
        return bool(expected) and all(
            check.is_met(new.state, new.attributes) for check in expected
        )

    @callback
    def _device_changed(self, event: Any) -> None:
        entity_id = event.data["entity_id"]
        new, old = event.data.get("new_state"), event.data.get("old_state")
        if new is None or old is None:
            return
        if not settings_changed(old.state, old.attributes, new.state, new.attributes):
            return
        if self._is_own(entity_id, new):
            return
        climate = self._climate()
        if climate is None or not climate.is_device(entity_id):
            return
        self.kept = changed_by_hand(self.kept, climate, entity_id, dt_util.now())
        _LOGGER.info(
            "%s was changed by hand; the climate rules leave it until %s",
            entity_id, self.kept.paused[entity_id].isoformat(timespec="minutes"),
        )
        self.hass.async_create_task(self._async_changed())

    async def _async_changed(self) -> None:
        await self._async_save()
        self.scheduler._lists_changed()  # noqa: SLF001

    # --- the client ---------------------------------------------------------

    def shown(self) -> dict[str, Any] | None:
        """What the client is shown of climate, or None when no climate rule runs."""
        if not self.active:
            return None
        climate = self._climate()
        if climate is None:
            return None
        outdoor = self.kept.outdoor
        return {
            "rule": self.rule.name if self.rule is not None else None,
            # No reading for so long that the backup rules run.
            "backup": outdoor.backup,
            "has_source": bool(climate.outdoor),
            "outdoor": self.reading,
            "unit": self.hass.config.units.temperature_unit,
            "devices": device_states(
                climate, self.kept, self.rule, self._devices(climate, self._rule_lists()), self.off
            ),
        }

    def _check_device(self, entity_id: str) -> None:
        climate = self._climate() if self.active else None
        if climate is None:
            raise ScheduleError("this house runs no climate rules")
        if not climate.is_device(entity_id):
            raise ScheduleError(f"{entity_id} is not a climate device of this house")

    async def async_suspend(self, entity_id: str, until: datetime | None) -> None:
        """The client suspends a device, until a time or until it is resumed."""
        self._check_device(entity_id)
        self.kept = suspend(self.kept, entity_id, until)
        await self._async_changed()

    async def async_resume(self, entity_id: str) -> None:
        """The client resumes a device: it is set to the rule in force now."""
        self._check_device(entity_id)
        self.kept = resume(self.kept, entity_id)
        await self._async_save()
        await self.async_look()
        self.scheduler._lists_changed()  # noqa: SLF001
