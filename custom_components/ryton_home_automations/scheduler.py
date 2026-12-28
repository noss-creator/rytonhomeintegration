"""Runs the house's schedule inside Home Assistant.

It keeps the schedule in the integration's own storage, fixes each day's
list, sets a timer for every automation, carries each one out, and catches
up after a restart. Every decision is made by the engine; this file only
connects the engine to Home Assistant.

Nothing here uses the network. The house runs from its stored schedule.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections import deque
from collections.abc import Awaitable, Callable, Collection, Mapping
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.components import persistent_notification
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers.event import (
    async_call_later,
    async_track_point_in_time,
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .calendar_reader import async_read_calendar
from .climate_runner import ClimateRunner
from .const import DOMAIN
from .engine.actions import (
    Call,
    Step,
    blink_entities,
    blink_pattern,
    latest_state,
    plan_steps,
)
from .engine.calendar_settings import wanted_settings
from .engine.calendar_snapshot import CalendarDataError
from .engine.auto_close import auto_close
from .engine.away import HOME, NO_END, OFF, ROOMS, motzei_end, rollover_at, schedule_date, schedule_presets
from .engine import app_hidden
from .engine.changes import AWAY, HOLD
from .engine.controls import TAKES_CODE
from .engine.hold import action_from_state
from .engine.changes import FORMAT_VERSION as CHANGES_FORMAT_VERSION
from .engine.changes import ChangeError, check_change, still_wanted
from .engine.day_list import (
    check_room_night,
    DayList,
    ScheduledAutomation,
    build_day_list,
    check_schedule,
)
from .engine.day_resolver import UnresolvedDayError
from .engine.describe import describe_by_entity, room_title
from .engine.due import split_due
from .engine.preview import LOOK_AHEAD_DAYS, LOOK_BACK_DAYS
from .engine.run_through import RunThroughItem
from .engine.pulse_door import CLOSED as DOOR_CLOSED
from .engine.pulse_door import MARGIN as DOOR_MARGIN
from .engine.pulse_door import OPEN as DOOR_OPEN
from .engine.pulse_door import STOP as DOOR_STOP
from .engine.pulse_door import pulse_doors, run_door
from .engine.runner import CHECK_WAIT_SECONDS, Failure, carry_out
from .engine.scenes import expand_scenes, schedule_scenes
from .engine.time_resolver import (
    PastRolloverError,
    ScheduleError,
    ZmanUnavailableError,
)

# The mark on the settings for a while that "All off" made, so that they are ended together.
ALL_OFF = "all_off"

_LOGGER = logging.getLogger(__name__)


async def _sleep(seconds: float) -> None:
    """Wait. Kept as one function so tests can make the waits instant."""
    await asyncio.sleep(seconds)

JEWISH_CALENDAR = "jewish_calendar"
TITLE = "Ryton Home Automations"
STORAGE_VERSION = 1

# How long the house waits before checking a device set from the app, each of three
# times: a second, and two for a shade or door (Nosson, 13 December 2026).
APP_CHECK_SECONDS = 1.0
APP_CHECK_SECONDS_COVER = 2.0

ENGINE_ERRORS = (
    CalendarDataError,
    PastRolloverError,
    ScheduleError,
    UnresolvedDayError,
    ZmanUnavailableError,
)


def _as_it_was(state: Any) -> dict[str, Any]:
    """What to send a light with "turn on" so it looks as it did before a blink."""
    if state.domain != "light":
        return {}
    data: dict[str, Any] = {}
    attributes = state.attributes
    if isinstance(attributes.get("brightness"), (int, float)):
        data["brightness"] = attributes["brightness"]
    if attributes.get("color_mode") == "color_temp" and attributes.get("color_temp_kelvin"):
        data["color_temp_kelvin"] = attributes["color_temp_kelvin"]
    elif attributes.get("color_mode") in ("hs", "xy", "rgb", "rgbw", "rgbww") and attributes.get(
        "hs_color"
    ):
        data["hs_color"] = list(attributes["hs_color"])
    return data


# How many results of automations the house keeps for the History tab.
HISTORY_KEPT = 300
# How many of the latest of them keep every device they set, for the line opened in History.
HISTORY_DETAILS_KEPT = 80


def _ends_holds(item: ScheduledAutomation, ids: Collection[str]) -> bool:
    """Whether a list's entry is the going back of any of these settings for a while.

    Settings that end at one moment go back in one entry, "hold#a+b+c".
    """
    return item.part_of == "hold" and bool(set(item.id.removeprefix("hold#").split("+")) & set(ids))


class Scheduler:
    """The house's running schedule."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.schedule: dict[str, Any] | None = None
        self.last_run: datetime | None = None
        self.day_lists: list[DayList] = []
        self.upcoming: list[ScheduledAutomation] = []
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.state"
        )
        self._timers: list[CALLBACK_TYPE] = []
        self._rollover: CALLBACK_TYPE | None = None
        self._running = asyncio.Lock()
        # One device set from the app does not wait behind a whole automation or a catch-up,
        # which can take minutes (Nosson's taps at Diskin, 20 December 2026): such commands
        # wait only for each other.
        self._running_app = asyncio.Lock()
        # Says which entities each room has that are switched on and off.
        # It is what "everything off" switches off when away mode starts.
        self.house_rooms: Callable[[], Mapping[str, Collection[str]]] | None = None
        self.all_off_rooms: Callable[[], Mapping[str, Collection[str]]] | None = None
        # The All off runs still setting their lights or shades, each with its entities.
        self._all_off_runs: list[tuple[asyncio.Task, set[str]]] = []
        # The scheduled automation that is setting the house now, and one an All off stopped.
        self._automation_running: asyncio.Task | None = None
        self._automation_stopped: asyncio.Task | None = None
        # The catch-up still setting the house: its task, its moments and when it was made.
        self._catch_up: tuple[asyncio.Task, list[str], datetime] | None = None
        self._run_through: asyncio.Task[None] | None = None
        self.problems: deque[dict[str, str]] = deque(maxlen=50)
        self._listeners: list[Callable[[], Awaitable[None]]] = []
        # The client's temporary changes and room switches. They are kept
        # apart from the schedule and never leave the house.
        self.changes: list[dict[str, Any]] = []
        self.rooms_off: list[str] = []
        # Each room with its own Night: a child's, earlier, or an adult's, later.
        self.room_night: dict[str, dict[str, Any]] = {}
        self._changes_store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.changes"
        )
        # The automations of yesterday's and today's lists that have run,
        # each as "date|identifier", so a change to a time never makes one
        # run twice.
        self._ran: set[str] = set()
        # What each automation that ran came to, newest last: its final check.
        self.history: list[dict[str, Any]] = []
        # For each automation of the fixed lists: its key, and the rooms
        # skipped on its date.
        self._of: dict[int, tuple[str, frozenset[str]]] = {}
        # Tomorrow's list, for showing what comes next once today is done.
        # Nothing runs from it.
        self.next_day: DayList | None = None
        self._list_listeners: list[Callable[[], None]] = []
        # Covers that close by themselves so long after they are opened.
        self._auto_close: dict[str, float] = {}
        # The client's one switch for all of them. It is kept in the house.
        self.auto_close_on = True
        # The gates and doors the client keeps open: each until a moment, or with None until it
        # is closed by someone (Nosson, 16 December 2026). While kept open it is not closed by itself.
        self.keep_open: dict[str, str | None] = {}
        # What the family hid in the app, or brought back, and for whom (engine/app_hidden.py).
        self.hidden_in_app: dict[str, Any] = app_hidden.clean(None)
        # The entities an owner keeps out of voice control (Siri, and Google and Alexa later).
        self.hidden_from_voice: list[str] = []
        # Siri's own choices, for Apple's limit of 149 devices: the categories
        # ticked (None: never chosen, so all of them), and the devices put in
        # or taken out one by one, which come before everything else.
        self.siri_categories: list[str] | None = None
        self.siri_added: list[str] = []
        self.siri_left_out: list[str] = []
        # The rooms whose lights Siri gets as one light.
        self.siri_one_light: list[str] = []
        self._cover_watch: CALLBACK_TYPE | None = None
        self._cover_timers: dict[str, CALLBACK_TYPE] = {}
        # A one-button door: one command at a time, and the look at whether it arrived.
        self._door_locks: dict[str, asyncio.Lock] = {}
        self._door_checks: dict[str, CALLBACK_TYPE] = {}
        # Climate, which is no part of a day's list.
        self.climate = ClimateRunner(hass, self)
        # The app's notifications (notifier.py), once it is set up, and the calendar last read for them.
        self.notifier: Any = None
        self.last_calendar: Any = None

    def async_listen(self, listener: Callable[[], Awaitable[None]]) -> CALLBACK_TYPE:
        """Call ``listener`` each time the house takes a schedule."""
        self._listeners.append(listener)

        def stop() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return stop

    @callback
    def async_listen_lists(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call ``listener`` each time the lists are fixed or an automation runs."""
        self._list_listeners.append(listener)

        def stop() -> None:
            if listener in self._list_listeners:
                self._list_listeners.remove(listener)

        return stop

    @callback
    def _lists_changed(self) -> None:
        for listener in list(self._list_listeners):
            listener()

    def next_automation(self) -> tuple[DayList, ScheduledAutomation] | None:
        """The next automation to run, with the list it belongs to."""
        now = dt_util.now()
        lists = [*self.day_lists, *([self.next_day] if self.next_day else [])]
        found = [
            (day_list, automation)
            for day_list in lists
            for automation in day_list.automations
            if automation.time > now
            and f"{day_list.date.isoformat()}|{automation.key}" not in self._ran
        ]
        return min(found, key=lambda pair: pair[1].time) if found else None

    async def async_day_lists(
        self, first: date, last: date, changes: Collection[Any] | None = None
    ) -> list[DayList]:
        """Work out the lists of a span of dates, with the client's changes on top.

        For showing only. A date whose list cannot be fixed is left out.
        ``changes`` stands in for the client's changes, to see a list as it would be.
        """
        if self.schedule is None or last < first:
            return []
        tz = ZoneInfo(self.hass.config.time_zone)
        try:
            calendar = await async_read_calendar(
                self.hass,
                first - timedelta(days=LOOK_BACK_DAYS),
                last + timedelta(days=LOOK_AHEAD_DAYS),
            )
        except (CalendarDataError, HomeAssistantError):
            return []
        schedule, rooms_off = self.schedule, list(self.rooms_off)
        changes = list(self.changes if changes is None else changes)
        house_rooms = self._house_rooms()
        room_night = dict(self.room_night)

        def build() -> list[DayList]:
            lists = []
            for n in range((last - first).days + 1):
                day = first + timedelta(days=n)
                try:
                    lists.append(
                        build_day_list(
                            schedule, day, calendar, tz, changes=changes,
                            rooms_off=rooms_off, house_rooms=house_rooms,
                            room_night=room_night,
                        )
                    )
                except ENGINE_ERRORS:
                    continue
            return lists

        return await self.hass.async_add_executor_job(build)

    # --- storage ----------------------------------------------------------

    async def async_load(self) -> None:
        """Read the stored schedule, if there is one."""
        stored = await self._store.async_load() or {}
        self.schedule = stored.get("schedule")
        last_run = stored.get("last_run")
        self.last_run = dt_util.parse_datetime(last_run) if last_run else None
        self._ran = {key for key in stored.get("ran") or () if isinstance(key, str)}
        history = stored.get("history")
        self.history = [h for h in history if isinstance(h, dict)] if isinstance(history, list) else []

        kept = await self._changes_store.async_load() or {}
        changes = kept.get("changes")
        rooms_off = kept.get("rooms_off")
        self.changes = [c for c in changes if isinstance(c, dict)] if isinstance(changes, list) else []
        self.rooms_off = (
            [room for room in rooms_off if isinstance(room, str)]
            if isinstance(rooms_off, list)
            else []
        )
        room_night = kept.get("room_night")
        self.room_night = (
            {
                room: dict(how)
                for room, how in room_night.items()
                if isinstance(room, str) and isinstance(how, dict)
            }
            if isinstance(room_night, dict)
            else {}
        )
        self.auto_close_on = kept.get("auto_close_on") is not False
        keeps = kept.get("keep_open")
        self.keep_open = (
            {
                entity: until
                for entity, until in keeps.items()
                if isinstance(entity, str) and (until is None or isinstance(until, str))
            }
            if isinstance(keeps, dict)
            else {}
        )
        self.hidden_in_app = app_hidden.clean(kept.get("hidden_in_app"))
        voice = kept.get("hidden_from_voice")
        self.hidden_from_voice = sorted({e for e in voice if isinstance(e, str)}) if isinstance(voice, list) else []
        ticked, added, out = kept.get("siri_categories"), kept.get("siri_added"), kept.get("siri_left_out")
        self.siri_categories = sorted({c for c in ticked if isinstance(c, str)}) if isinstance(ticked, list) else None
        self.siri_added = sorted({e for e in added if isinstance(e, str)}) if isinstance(added, list) else []
        self.siri_left_out = sorted({e for e in out if isinstance(e, str)}) if isinstance(out, list) else []
        one = kept.get("siri_one_light")
        self.siri_one_light = sorted({r for r in one if isinstance(r, str)}) if isinstance(one, list) else []
        self._watch_covers()
        await self.climate.async_load()

    async def _async_save(self) -> None:
        await self._store.async_save(
            {
                "schedule": self.schedule,
                "last_run": self.last_run.isoformat() if self.last_run else None,
                "ran": sorted(self._ran),
                "history": self.history[-HISTORY_KEPT:],
            }
        )

    async def _async_save_changes(self) -> None:
        await self._changes_store.async_save(
            {
                "format_version": CHANGES_FORMAT_VERSION,
                "rooms_off": self.rooms_off,
                "room_night": self.room_night,
                "auto_close_on": self.auto_close_on,
                "keep_open": self.keep_open,
                "hidden_in_app": self.hidden_in_app,
                "hidden_from_voice": self.hidden_from_voice,
                "siri_categories": self.siri_categories,
                "siri_added": self.siri_added,
                "siri_left_out": self.siri_left_out,
                "siri_one_light": self.siri_one_light,
                "changes": self.changes,
            }
        )

    # --- the client's temporary changes -----------------------------------

    async def async_add_change(self, change: Mapping[str, Any]) -> dict[str, Any]:
        """Store a temporary change and apply it from now. Return it as stored.

        Raises ``ChangeError`` where the change is not understood.
        """
        made = {
            **change,
            "id": uuid.uuid4().hex[:8],
            "made_at": dt_util.now().isoformat(timespec="seconds"),
        }
        check_change(made)
        if made["kind"] == "room" and "at" in made:
            for day in (made["from"], made["until"]):
                if f"{day}|{made['automation']}" in self._ran:
                    raise ChangeError(
                        "That automation has already run on that date, so it cannot be moved"
                    )
        self.changes.append(made)
        await self._async_save_changes()
        await self._async_changes_made()
        return made

    def _house_rooms(self) -> Mapping[str, Collection[str]]:
        if self.house_rooms is None:
            return {}
        try:
            return self.house_rooms()
        except Exception:  # noqa: BLE001 - the lists must still be fixed
            _LOGGER.exception("The house's rooms could not be read")
            return {}

    # --- away mode ----------------------------------------------------------

    async def async_start_away(
        self,
        run: str,
        rooms: Collection[str],
        end: Mapping[str, Any],
        start: date | None = None,
        climate_rooms: Collection[str] | None = None,
        start_time: time | None = None,
        end_time: time | None = None,
    ) -> dict[str, Any]:
        """Turn away mode on, until the end asked for. Return the change stored.

        ``run`` is ``off``, ``rooms`` or a preset of the schedule. ``end``
        is ``{"kind": "motzei"}``, for an hour after havdalah at the end of
        the coming Shabbos or Yom Tov, or ``{"kind": "date", "date": ...}``,
        for the end of that date, or ``{"kind": "none"}``, for no end: it
        runs until the client ends it. ``start`` is a later date to start on,
        at that date's rollover; with none, or today, it starts now.
        ``climate_rooms`` is no longer read: with a preset, the rooms that
        run climate are the preset's own (integration 0.41.0 or later).
        ``start_time`` starts it at that clock time on ``start`` (or today)
        in place of the rollover, and at once where that is already past;
        ``end_time`` ends a date's away at that clock time on its last date
        in place of the rollover after it (Nosson, 13 December 2026).
        """
        if self.schedule is None:
            raise HomeAssistantError("There is no schedule yet")
        if run not in (OFF, ROOMS, HOME) and run not in schedule_presets(self.schedule):
            raise ChangeError(f"The schedule has no preset {run!r}")
        tz = ZoneInfo(self.hass.config.time_zone)
        now = dt_util.now().astimezone(tz)
        today = schedule_date(now, self.schedule, tz)
        if run == HOME:
            return await self._async_home_for_dates(start, end, now, today, tz)
        if start is not None and not isinstance(start, date):
            raise ChangeError("Away mode's first date is not a date")
        # A later first date starts at its rollover, as the house's day begins.
        first = start if start is not None and start > today else today
        begins = rollover_at(first, self.schedule, tz) if first > today else now
        if start_time is not None:
            # A clock time on the date chosen; one already past starts now.
            begins = max(now, datetime.combine(start or now.date(), start_time, tzinfo=tz))
            first = schedule_date(begins, self.schedule, tz)
        if end_time is not None and end.get("kind") != "date":
            raise ChangeError("Only away mode until a date can end at a time")
        if end.get("kind") == "motzei":
            calendar = await async_read_calendar(
                self.hass,
                today - timedelta(days=LOOK_BACK_DAYS),
                first + timedelta(days=LOOK_AHEAD_DAYS + 10),
            )
            last, ends_at = await self.hass.async_add_executor_job(
                motzei_end, self.schedule, first, calendar
            )
            until = max(last, schedule_date(ends_at, self.schedule, tz))
        elif end.get("kind") == "date":
            until = end.get("date")
            if not isinstance(until, date):
                raise ChangeError("Away mode until a date needs the date")
            if end_time is not None:
                ends_at = datetime.combine(until, end_time, tzinfo=tz)
                # The house's own date of that moment: before the rollover it is the day before.
                until = max(first, schedule_date(ends_at, self.schedule, tz))
            elif until < first:
                raise ChangeError("Away mode's last date is before its first")
            else:
                ends_at = rollover_at(until + timedelta(days=1), self.schedule, tz)
        elif end.get("kind") == "none":
            # No end: the change is marked, and its end is put too far off to
            # ever come, so every moment is still fixed in advance.
            until = NO_END
            ends_at = rollover_at(until + timedelta(days=1), self.schedule, tz)
        else:
            raise ChangeError(
                "Away mode ends at motzei Shabbos or Yom Tov, on a date, or when it is ended"
            )
        if ends_at <= max(now, begins):
            raise ChangeError("Away mode would end before it starts")

        # One away choice of the client's at a time: this one takes over from
        # the moment it starts. One running now runs until then.
        self._end_client_away(begins)
        change: dict[str, Any] = {
            "from": first.isoformat(),
            "until": until.isoformat(),
            "days": "all",
            "kind": AWAY,
            "run": run,
            # To the microsecond, so it is always later than the last automation run
            # and the switch to away mode is never taken as already done.
            "starts_at": begins.isoformat(),
            "ends_at": ends_at.astimezone(tz).isoformat(timespec="seconds"),
        }
        if end.get("kind") == "none":
            change["no_end"] = True
        if run == ROOMS:
            change["rooms"] = sorted(set(rooms))
        return await self.async_add_change(change)

    async def _async_home_for_dates(
        self, start: date | None, end: Mapping[str, Any], now: datetime, today: date, tz: Any
    ) -> dict[str, Any]:
        """Home for some dates while away mode has no end. Return the change stored.

        The regular schedule runs from the first date to the last, and then
        the away choice is back. The away choice itself is left as it is.
        """
        last = end.get("date") if end.get("kind") == "date" else None
        if not isinstance(last, date):
            raise ChangeError("Home for some dates needs its last date")
        if start is not None and not isinstance(start, date):
            raise ChangeError("The first date home is not a date")
        first = start if start is not None and start > today else today
        if last < first:
            raise ChangeError("The last date home is before the first")
        if not any(
            change.get("kind") == AWAY and change.get("no_end") and change.get("run") != HOME
            for change in self.changes
        ):
            raise ChangeError("Home for some dates is for an away mode with no end date")
        begins = rollover_at(first, self.schedule, tz) if first > today else now
        ends_at = rollover_at(last + timedelta(days=1), self.schedule, tz)
        if ends_at <= max(now, begins):
            raise ChangeError("Those dates are already over")
        return await self.async_add_change(
            {
                "from": first.isoformat(),
                "until": last.isoformat(),
                "days": "all",
                "kind": AWAY,
                "run": HOME,
                "starts_at": begins.isoformat(),
                "ends_at": ends_at.astimezone(tz).isoformat(timespec="seconds"),
            }
        )

    def _end_client_away(self, now: datetime) -> int:
        """End, as of ``now``, every away choice of the client's still to end. Return how many."""
        if self.schedule is None:
            return 0
        tz = ZoneInfo(self.hass.config.time_zone)
        kept, ended = [], 0
        for change in self.changes:
            try:
                running = (
                    change.get("kind") == AWAY
                    and datetime.fromisoformat(change["ends_at"]) > now
                )
                started = running and datetime.fromisoformat(change["starts_at"]) <= now
            except (KeyError, TypeError, ValueError):
                kept.append(change)
                continue
            if not running:
                kept.append(change)
                continue
            ended += 1
            if started:
                # Kept, with its end moved to now, so the house still knows
                # to go back to where its schedule has it.
                kept.append(
                    {
                        **{key: value for key, value in change.items() if key != "no_end"},
                        "ends_at": now.astimezone(tz).isoformat(),
                        "until": max(
                            schedule_date(now, self.schedule, tz).isoformat(), change["from"]
                        ),
                    }
                )
        self.changes = kept
        return ended

    async def async_end_away(self) -> int:
        """End the client's away mode now. Return how many choices were ended."""
        ended = self._end_client_away(dt_util.now())
        if ended:
            await self._async_save_changes()
            await self._async_changes_made()
        return ended

    async def async_remove_change(self, change_id: str) -> bool:
        """Remove a temporary change. Return whether there was one.

        Removing an away choice that has started ends it now instead, so the
        house goes back to where its schedule has it.
        """
        found = next((c for c in self.changes if c.get("id") == change_id), None)
        if found is not None and found.get("kind") == AWAY:
            now = dt_util.now()
            try:
                started = datetime.fromisoformat(found["starts_at"]) <= now
                running = datetime.fromisoformat(found["ends_at"]) > now
            except (KeyError, TypeError, ValueError):
                started = running = False
            if started and running:
                others = [c for c in self.changes if c.get("id") != change_id]
                self.changes = [found]
                self._end_client_away(now)
                self.changes = [*others, *self.changes]
                await self._async_save_changes()
                await self._async_changes_made()
                return True
        kept = [change for change in self.changes if change.get("id") != change_id]
        if len(kept) == len(self.changes):
            return False
        self.changes = kept
        await self._async_save_changes()
        await self._async_changes_made()
        return True

    async def async_set_entity(
        self,
        room: str,
        entity_id: str,
        action: Mapping[str, Any],
        ends_at: datetime | None = None,
        code: str | None = None,
        label: str = "Set from the app",
    ) -> dict[str, Any]:
        """Set one entity now, from the app. Return whether it took (``ok``), and the change stored, if any.

        ``label`` is how History names it: a command by voice says so.

        With ``ends_at`` it is held so until then: no automation sets it, and
        then it goes back to what it would have been (a change of kind
        ``hold``). With none it stays until the schedule next sets it. Either
        way a setting for a while that it had before is ended.

        ``code`` is the code of a lock or an alarm, typed in the app for this
        one command: it goes to the device with the command and is kept
        nowhere, so such a setting cannot be for a while.
        """
        if entity_id.startswith("scene."):
            raise ChangeError("A scene cannot be set from here")
        if dict(action) == {"state": DOOR_STOP}:
            # A one-button door on its way: one pulse, which to the door is stop.
            if entity_id not in self.pulse_doors():
                raise ChangeError("Only a one-button gate or garage door is stopped")
            door = self.hass.states.get(entity_id)
            reason = await self._async_door(entity_id, DOOR_STOP)
            lines = [f"{entity_id}: {reason}"] if reason else []
            self._note_history(f"{label}: {door.name if door else entity_id}", 1, lines)
            return {"ok": False, "failing": lines} if lines else {"ok": True}
        now = dt_util.now()
        if ends_at is not None and ends_at <= now:
            raise ChangeError("That time has already passed")
        state = self.hass.states.get(entity_id)
        before = action_from_state(entity_id, state.state if state else None, state.attributes if state else {})
        sent: dict[str, Any] = dict(action)
        if code is not None:
            if entity_id.split(".", 1)[0] not in TAKES_CODE:
                raise ChangeError("Only a lock or an alarm takes a code")
            if ends_at is not None:
                raise ChangeError("A setting with a code cannot be for a while")
            commands = action.get("set")
            if not isinstance(commands, list) or not commands or set(action) != {"set"}:
                raise ChangeError("A code goes with a lock's or an alarm's own command")
            sent["set"] = [
                {**command, "data": {**(command.get("data") or {}), "code": code}}
                if isinstance(command, Mapping)
                else command
                for command in commands
            ]
        rooms = {room: {"entities": {entity_id: sent}}}
        try:
            # A setting the house cannot understand is refused at once.
            plan_steps(rooms)
        except ScheduleError as err:
            raise ChangeError(str(err)) from err
        # The house sets the device and checks it a second later, and again,
        # three times in all, and tells the app whether it worked: the app
        # moves its control at once and goes back only if it did not
        # (Nosson, 13 December 2026). A shade or door on its way has answered.
        failing = await self._async_carry_out(
            rooms,
            f"{label}: {state.name if state else entity_id}",
            check_wait=APP_CHECK_SECONDS_COVER if entity_id.startswith("cover.") else APP_CHECK_SECONDS,
            get_state=self._moving_counts(entity_id, action),
            ahead=True,
        )
        # A climate device set from the app is a person's choice: climate
        # leaves it for its hours, every time (Nosson, 23 December 2026).
        self.climate.set_by_person(entity_id)
        if failing:
            return {"ok": False, "failing": failing}
        held = [c for c in self.changes if c.get("kind") == HOLD and c.get("entity") == entity_id]
        if held:
            self.changes = [c for c in self.changes if c not in held]
            await self._async_save_changes()
        if ends_at is None:
            if held:
                await self._async_changes_made()
            return {"ok": True}
        tz = ZoneInfo(self.hass.config.time_zone)
        change: dict[str, Any] = {
            "from": schedule_date(now, self.schedule, tz).isoformat(),
            "until": schedule_date(ends_at, self.schedule, tz).isoformat(),
            "days": "all",
            "kind": HOLD,
            "room": room,
            "entity": entity_id,
            "action": dict(action),
            "starts_at": now.astimezone(tz).isoformat(),
            "ends_at": ends_at.astimezone(tz).isoformat(timespec="seconds"),
        }
        if before is not None:
            change["before"] = before
        return {"ok": True, "change": await self.async_add_change(change)}

    async def async_set_entities(
        self,
        entities: Collection[Mapping[str, Any]],
        action: Mapping[str, Any],
        ends_at: datetime | None = None,
        by: str | None = None,
    ) -> dict[str, Any]:
        """Set many entities the same way in one go, from the app: as "All lights off".

        Each is ``{"room": ..., "entity_id": ...}``. They are set as an
        automation sets its entities, in the house's groups with its pause
        between them, and checked together; the settings for a while are kept
        together, and the day's list is fixed again once. Asked for one at a
        time, 51 lights took over three minutes, most of it fixing the list 51
        times (seen in the test house, 16 December 2026). Returns whether all
        took (``ok``), how many did (``set``), and a line for each that did not.
        No code goes with it: a lock or an alarm is set one at a time. An
        entity can carry an ``action`` of its own, as a shade closed among
        lights switched off; ``by`` marks the settings for a while, so that
        they can be ended together (``all_off``).
        """
        now = dt_util.now()
        if ends_at is not None and ends_at <= now:
            raise ChangeError("That time has already passed")
        rooms: dict[str, dict[str, Any]] = {}
        room_of: dict[str, str] = {}
        action_of: dict[str, dict[str, Any]] = {}
        before: dict[str, Any] = {}
        for one in entities:
            room, entity_id = str(one.get("room")), str(one.get("entity_id"))
            if entity_id.startswith("scene."):
                raise ChangeError("A scene cannot be set from here")
            if entity_id in room_of:
                continue
            room_of[entity_id] = room
            own = one.get("action") if isinstance(one.get("action"), Mapping) else action
            action_of[entity_id] = dict(own)
            rooms.setdefault(room, {"entities": {}})["entities"][entity_id] = dict(own)
            state = self.hass.states.get(entity_id)
            before[entity_id] = action_from_state(
                entity_id, state.state if state else None, state.attributes if state else {}
            )
        if not room_of:
            return {"ok": True, "set": 0, "failing": []}
        try:
            # A setting the house cannot understand is refused at once.
            plan_steps(rooms)
        except ScheduleError as err:
            raise ChangeError(str(err)) from err
        failing = await self._async_carry_out(
            rooms, f"Set from the app: {len(room_of)} devices", check_wait=APP_CHECK_SECONDS
        )
        # Each line starts with the entity it is about.
        failed = {line.split(":", 1)[0].strip() for line in failing}
        took = [entity_id for entity_id in room_of if entity_id not in failed]
        for entity_id in room_of:
            self.climate.set_by_person(entity_id)
        held = [c for c in self.changes if c.get("kind") == HOLD and c.get("entity") in took]
        self.changes = [c for c in self.changes if c not in held]
        if ends_at is not None:
            tz = ZoneInfo(self.hass.config.time_zone)
            for entity_id in took:
                change: dict[str, Any] = {
                    "from": schedule_date(now, self.schedule, tz).isoformat(),
                    "until": schedule_date(ends_at, self.schedule, tz).isoformat(),
                    "days": "all",
                    "kind": HOLD,
                    "room": room_of[entity_id],
                    "entity": entity_id,
                    "action": action_of[entity_id],
                    "starts_at": now.astimezone(tz).isoformat(),
                    "ends_at": ends_at.astimezone(tz).isoformat(timespec="seconds"),
                    "id": uuid.uuid4().hex[:8],
                    "made_at": now.isoformat(timespec="seconds"),
                    **({"by": by} if by else {}),
                }
                if before.get(entity_id) is not None:
                    change["before"] = before[entity_id]
                check_change(change)
                self.changes.append(change)
        if held or (ends_at is not None and took):
            # Kept together, and the day's list fixed again once.
            await self._async_save_changes()
            await self._async_changes_made()
        return {"ok": not failing, "set": len(took), "failing": failing}

    async def async_all_off(
        self, rooms: Collection[str] | None, ends_at: datetime, only: str | None = None
    ) -> dict[str, Any]:
        """Every light off and every shade closed, for a while: the app's "All off".

        In the rooms given, or with none in every room of the house. A shade
        is any cover that is not a garage door, a gate or a door: those are
        never closed by this (Nosson, 16 December 2026). Each is held so until
        the time, marked so that the whole of it can be cancelled at once.

        The house runs it by itself, as it runs an automation (Nosson, 16
        December 2026): the settings for a while are kept first, so that it
        can be cancelled from that moment, the caller is answered at once, and
        the lights and shades are then set in order with the house's pause. The
        app closing changes nothing. Cancelled before it is done, it stops
        there, and what it reached goes back with the rest.

        ``only`` is ``lights`` or ``shades``, for the app's Lights and Shades
        pages, whose button sets only what is on its page (Nosson, 17 December
        2026); left out, both.
        """
        now = dt_util.now()
        if ends_at <= now:
            raise ChangeError("That time has already passed")
        found: list[dict[str, Any]] = []
        # Its own list, with the shades: the house's rooms hold only what "everything off"
        # switches, so no shade was found there and none closed (seen by Nosson, 16 December 2026).
        house: dict[str, list[str]] = {room: list(ids) for room, ids in self._house_rooms().items()}
        try:
            for room, ids in (self.all_off_rooms() if self.all_off_rooms else {}).items():
                known = house.setdefault(room, [])
                known.extend(entity_id for entity_id in ids if entity_id not in known)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("The house's shades could not be read")
        for room, entities in house.items():
            if rooms is not None and room not in rooms:
                continue
            for entity_id in entities:
                domain = entity_id.split(".", 1)[0]
                if domain == "light" and only != "shades":
                    found.append({"room": room, "entity_id": entity_id, "action": {"state": "off"}})
                elif domain == "cover" and only != "lights":
                    state = self.hass.states.get(entity_id)
                    kind = state.attributes.get("device_class") if state else None
                    if kind not in ("garage", "gate", "door"):
                        found.append({"room": room, "entity_id": entity_id, "action": {"state": "closed"}})
        if not found:
            return {"ok": True, "set": 0, "failing": []}
        ids = {one["entity_id"] for one in found}
        # A run still setting other devices carries on: the lights do not stop the shades,
        # nor the shades the lights (Nosson, 23 December 2026). One that shares devices with
        # this gives way, and what else it had is taken into the new run.
        left = await self._async_stop_all_off(ids)
        tz = ZoneInfo(self.hass.config.time_zone)
        self.changes = [c for c in self.changes if not (c.get("kind") == HOLD and c.get("entity") in ids)]
        for one in found:
            entity_id, room = one["entity_id"], one["room"]
            state = self.hass.states.get(entity_id)
            before = action_from_state(entity_id, state.state if state else None, state.attributes if state else {})
            change: dict[str, Any] = {
                "from": schedule_date(now, self.schedule, tz).isoformat(),
                "until": schedule_date(ends_at, self.schedule, tz).isoformat(),
                "days": "all",
                "kind": HOLD,
                "room": room,
                "entity": entity_id,
                "action": dict(one["action"]),
                "starts_at": now.astimezone(tz).isoformat(),
                "ends_at": ends_at.astimezone(tz).isoformat(timespec="seconds"),
                "id": uuid.uuid4().hex[:8],
                "made_at": now.isoformat(timespec="seconds"),
                "by": ALL_OFF,
            }
            if before is not None:
                change["before"] = before
            check_change(change)
            self.changes.append(change)
        await self._async_save_changes()
        await self._async_changes_made()
        # An All off stops a catch-up that is still running (Nosson, 20 December 2026).
        # What the catch-up had not reached counts as run: it is not caught up again.
        await self._async_stop_catch_up(ran=True)
        # And an automation in the middle of running (Nosson, 20 December 2026).
        running = self._automation_running
        if running is not None and not running.done():
            self._automation_stopped = running
            running.cancel()
        self._start_all_off_run(ids | left)
        return {"ok": True, "set": len(found), "started": True, "failing": []}

    def _all_off_running(self) -> list[tuple[asyncio.Task, set[str]]]:
        """The All off runs that are not done."""
        self._all_off_runs = [(task, ids) for task, ids in getattr(self, "_all_off_runs", []) if not task.done()]
        return self._all_off_runs

    def _start_all_off_run(self, entities: Collection[str]) -> None:
        """Set, in a run of their own, those of these that All off still holds."""
        now = dt_util.now()
        todo: dict[str, dict[str, Any]] = {}
        ids: set[str] = set()
        for change in self.changes:
            entity_id = change.get("entity")
            if change.get("kind") != HOLD or change.get("by") != ALL_OFF or entity_id not in entities:
                continue
            try:
                if datetime.fromisoformat(str(change.get("ends_at"))) <= now:
                    continue
            except (TypeError, ValueError):
                continue
            todo.setdefault(str(change.get("room")), {"entities": {}})["entities"][entity_id] = dict(
                change.get("action") or {}
            )
            ids.add(entity_id)
        if not ids:
            return
        task = self.hass.async_create_task(
            self._async_carry_out(todo, f"All off: {len(ids)} lights and shades", check_wait=APP_CHECK_SECONDS)
        )
        self._all_off_running().append((task, ids))

    async def _async_stop_catch_up(self, *, ran: bool = False) -> None:
        """Stop a catch-up that is still setting the house, where one is.

        With ``ran`` its moments count as run. Without, they are still missed,
        for the catch-up that takes its place.
        """
        task, keys, at = self._catch_up or (None, [], None)
        self._catch_up = None
        if task is None or task.done():
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:  # noqa: BLE001 - it was stopped; what it met does not matter
            _LOGGER.exception("The catch-up that was stopped had failed")
        if ran:
            self._ran.update(keys)
            self.last_run = at
            await self._async_save()

    async def _async_stop_all_off(self, entities: Collection[str] | None = None) -> set[str]:
        """Stop each "All off" run still setting any of these entities; with none given, every run.

        A run that has none of them carries on. What the stopped runs had besides
        these is returned, for the caller to start again.
        """
        wanted = None if entities is None else set(entities)
        stopping = [
            (task, ids) for task, ids in self._all_off_running() if wanted is None or ids & wanted
        ]
        self._all_off_runs = [run for run in self._all_off_runs if run not in stopping]
        left: set[str] = set()
        for task, ids in stopping:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:  # noqa: BLE001 - whatever it met, it is stopped
                _LOGGER.exception("All off stopped with an error")
            if wanted is not None:
                left |= ids - wanted
        return left

    async def async_cancel_all_off(
        self,
        rooms: Collection[str] | None = None,
        only: str | None = None,
        entities: Collection[str] | None = None,
    ) -> int:
        """End "All off" now, in the rooms given or everywhere: each goes back as at its end. How many.

        ``entities`` ends it for those entities alone.
        """
        held = [
            c
            for c in self.changes
            if c.get("kind") == HOLD
            and c.get("by") == ALL_OFF
            and (rooms is None or c.get("room") in rooms)
            and (only is None or str(c.get("entity")).startswith("light." if only == "lights" else "cover."))
            and (entities is None or c.get("entity") in entities)
        ]
        if not held:
            return 0
        # A run still setting any of these stops where it is. What else it had, which is
        # not cancelled, is set in a run of its own afterwards; a run with none of these
        # carries on (Nosson, 23 December 2026).
        left = await self._async_stop_all_off({str(c.get("entity")) for c in held})
        ids = {str(c["id"]) for c in held}
        back: dict[str, dict[str, Any]] = {}
        try:
            tz = ZoneInfo(self.hass.config.time_zone)
            now = dt_util.now()
            ending = [{**c, "ends_at": now.astimezone(tz).isoformat()} for c in held]
            today = schedule_date(now, self.schedule, tz)
            # Where each would go back to, worked out once for all of them.
            lists = await self.async_day_lists(
                today, today, [*(c for c in self.changes if c not in held), *ending]
            )
            for day_list in lists:
                for item in day_list.switches:
                    if not _ends_holds(item, ids):
                        continue
                    for room, body in item.rooms.items():
                        back.setdefault(room, {"entities": {}})["entities"].update(body.get("entities") or {})
        except ENGINE_ERRORS:
            back = {}
        self.changes = [c for c in self.changes if c not in held]
        await self._async_save_changes()
        await self._async_changes_made()
        if back:
            self.hass.async_create_task(self._async_carry_out(back, "Back to the schedule", merged=True))
        self._start_all_off_run(left)
        return len(held)

    async def async_end_hold(self, entity_id: str) -> bool:
        """End a setting for a while now: the entity goes back as it would at its end."""
        held = [c for c in self.changes if c.get("kind") == HOLD and c.get("entity") == entity_id]
        if not held:
            return False
        ids = {str(c["id"]) for c in held}
        back = None
        try:
            tz = ZoneInfo(self.hass.config.time_zone)
            now = dt_util.now()
            # Where it would go back to: as fixed for its end, worked out as if it ended now.
            for change in held:
                ending = {**change, "ends_at": now.astimezone(tz).isoformat()}
                today = schedule_date(now, self.schedule, tz)
                lists = await self.async_day_lists(
                    today, today, [*(c for c in self.changes if c not in held), ending]
                )
                for day_list in lists:
                    for item in day_list.switches:
                        if _ends_holds(item, ids):
                            back = item
        except ENGINE_ERRORS:
            back = None
        self.changes = [c for c in self.changes if c not in held]
        await self._async_save_changes()
        await self._async_changes_made()
        if back is not None:
            self.hass.async_create_task(
                self._async_carry_out(back.rooms, "Back to the schedule", merged=True)
            )
        return True

    async def async_set_room_night(self, room: str, how: Mapping[str, Any] | None) -> None:
        """Give a room its own Night, or with ``None`` take it away. It has no end date."""
        rooms = {other: kept for other, kept in self.room_night.items() if other != room}
        if how is not None:
            check_room_night(how)
            rooms[room] = dict(how)
        self.room_night = rooms
        await self._async_save_changes()
        await self._async_changes_made()

    async def async_set_room_scheduling(self, room: str, on: bool) -> None:
        """Set a room's own scheduling switch, which has no end date."""
        rooms = [other for other in self.rooms_off if other != room]
        if not on:
            rooms.append(room)
        self.rooms_off = rooms
        await self._async_save_changes()
        await self._async_changes_made()

    async def _async_changes_made(self) -> None:
        """Fix the lists again, so the automations still to run follow the changes.

        An automation that has already run does not run again, whatever its
        time becomes. One that has not run, and whose time is now past, runs
        at once.
        """
        if self.last_run is not None:
            for day_list in self.day_lists:
                for automation in day_list.moments:
                    if automation.time <= self.last_run:
                        self._ran.add(f"{day_list.date.isoformat()}|{automation.key}")
        await self.async_rebuild(recover=True)

    # --- taking a schedule ------------------------------------------------

    async def async_set_schedule(self, schedule: dict[str, Any]) -> list[str]:
        """Store a schedule and run from it. Return what changed in the Jewish Calendar."""
        check_schedule(schedule)
        changes = await self._async_apply_calendar_settings(schedule["settings"])
        self.schedule = schedule
        # A new schedule starts from now: nothing timed earlier is replayed,
        # and anything timed later that does not run counts as missed.
        self.last_run = dt_util.now()
        self._ran = set()
        await self._async_save()
        self._watch_covers()
        for listener in list(self._listeners):
            await listener()
        await self.async_rebuild(recover=False)
        if self.notifier is not None:
            self.notifier.said(
                "schedule_published",
                "A new schedule was published",
                "Your installer published a new schedule for this home. It is running now.",
            )
        return changes

    async def _async_apply_calendar_settings(self, settings: dict[str, Any]) -> list[str]:
        """Keep the Jewish Calendar integration in step with the schedule."""
        entries = self.hass.config_entries.async_entries(JEWISH_CALENDAR)
        if not entries:
            raise HomeAssistantError(
                "The Jewish Calendar integration is not set up in this Home Assistant"
            )
        entry = entries[0]
        data, options, changes = wanted_settings(settings, entry.data, entry.options)
        if data != dict(entry.data) or options != dict(entry.options):
            self.hass.config_entries.async_update_entry(entry, data=data, options=options)
            await self.hass.config_entries.async_reload(entry.entry_id)
            _LOGGER.info("Jewish Calendar settings changed: %s", "; ".join(changes))
        return changes

    # --- fixing the day's list --------------------------------------------

    async def async_rebuild(self, *, recover: bool) -> None:
        """Fix the lists and tell whatever shows them."""
        calendar = None
        # Climate does not look until the lists are there again.
        self.climate.fixing = True
        try:
            calendar = await self._async_rebuild(recover=recover)
        finally:
            try:
                await self.climate.async_fix(calendar)
            except Exception:  # noqa: BLE001 - climate must never stop the schedule
                _LOGGER.exception("Climate could not be started")
            # Each phone's reminders are fixed with the day's list (rule 8).
            if calendar is not None:
                self.last_calendar = calendar
            if self.notifier is not None:
                try:
                    await self.notifier.async_fix(calendar)
                except Exception:  # noqa: BLE001 - a reminder must never stop the schedule
                    _LOGGER.exception("The app's reminders could not be fixed")
            self._lists_changed()

    async def _async_rebuild(self, *, recover: bool) -> Any:
        """Fix the lists for yesterday and today and set their timers.

        Returns the calendar that was read, or None when there was none.

        Yesterday's list is included because a Night may run after midnight.
        With ``recover``, automations that came due since the engine last ran
        and did not run are caught up. That is used at startup and at the
        rollover. It is not used when a new schedule is loaded.
        """
        self._cancel_timers()
        self.day_lists, self.upcoming = [], []
        self._of = {}
        self.next_day = None
        if self.schedule is None:
            return None

        now = dt_util.now()
        tz = ZoneInfo(self.hass.config.time_zone)
        today = now.astimezone(tz).date()
        yesterday = today - timedelta(days=1)

        try:
            calendar = await async_read_calendar(
                self.hass,
                yesterday - timedelta(days=LOOK_BACK_DAYS),
                today + timedelta(days=LOOK_AHEAD_DAYS),
            )
        except (CalendarDataError, HomeAssistantError) as err:
            self.report(f"The Jewish Calendar could not be read, so nothing is scheduled: {err}")
            return None

        # A change is dropped the day after its last date. Yesterday's list
        # is still being fixed, so a change that ended yesterday is kept
        # one more day.
        wanted = still_wanted(self.changes, yesterday)
        if len(wanted) != len(self.changes):
            self.changes = wanted
            await self._async_save_changes()

        house_rooms = self._house_rooms()
        for day in (yesterday, today):
            try:
                day_list = build_day_list(
                    self.schedule,
                    day,
                    calendar,
                    tz,
                    changes=self.changes,
                    rooms_off=self.rooms_off,
                    house_rooms=house_rooms,
                    room_night=self.room_night,
                )
            except ENGINE_ERRORS as err:
                self.report(f"The list for {day} could not be fixed: {err}")
                continue
            self.day_lists.append(day_list)
            for automation in day_list.moments:
                self._of[id(automation)] = (
                    f"{day.isoformat()}|{automation.key}",
                    day_list.rooms_off,
                )
            for change_id, reason in day_list.skipped_changes:
                _LOGGER.info(
                    "Temporary change %s is not applied on %s: %s", change_id, day, reason
                )

        try:
            self.next_day = build_day_list(
                self.schedule,
                today + timedelta(days=1),
                calendar,
                tz,
                changes=self.changes,
                rooms_off=self.rooms_off,
                house_rooms=house_rooms,
                room_night=self.room_night,
            )
        except ENGINE_ERRORS:
            # Reported when its own day comes.
            self.next_day = None

        days = {yesterday.isoformat(), today.isoformat()}
        self._ran = {key for key in self._ran if key.split("|", 1)[0] in days}

        # Reading the calendar took a moment, and the timers were off
        # meanwhile. Anything that came due in that moment, or just before
        # the rebuild began, is in ``missed`` and must not be lost.
        now = dt_util.now()
        missed, self.upcoming = split_due(self.day_lists, self.last_run, now)
        missed = [a for a in missed if self._of[id(a)][0] not in self._ran]
        self.upcoming = [a for a in self.upcoming if self._of[id(a)][0] not in self._ran]
        for automation in self.upcoming:
            self._timers.append(
                async_track_point_in_time(
                    self.hass, self._timer_for(automation), automation.time
                )
            )

        rollover = dt_util.parse_time(
            self.schedule["settings"].get("day_rollover", "04:00")
        )
        if rollover is not None:
            self._rollover = async_track_time_change(
                self.hass,
                self._at_rollover,
                hour=rollover.hour,
                minute=rollover.minute,
                second=0,
            )

        if recover:
            # Only the latest catch-up runs (Nosson, 20 December 2026): one still setting
            # the house is stopped where it is. What it had not finished is still missed,
            # so the new one, made from the lists as they are now, takes it in. Before
            # this each change made meanwhile queued another whole catch-up behind it
            # (five whole-house catch-ups in eight minutes).
            await self._async_stop_catch_up()
        # Only the runs still going are cancelled: lights or shades that an earlier run
        # finished stay held (Nosson, 23 December 2026).
        running_all_off: set[str] = set()
        for _task, ids in self._all_off_running():
            running_all_off |= ids
        if recover and missed and running_all_off:
            # A catch-up that comes while an All off is still running cancels the All off,
            # as its Cancel button does, and does nothing of its own: the going back that
            # the cancelling starts is the catch-up (Nosson, 20 December 2026).
            self._ran.update(self._of[id(a)][0] for a in missed if id(a) in self._of)
            self.last_run = now
            await self._async_save()
            self.hass.async_create_task(self.async_cancel_all_off(entities=running_all_off))
        elif recover and missed:
            self._catch_up = (
                self.hass.async_create_task(self._async_catch_up(missed, now)),
                [self._of[id(a)][0] for a in missed if id(a) in self._of],
                now,
            )
        return calendar

    @callback
    def _at_rollover(self, now: datetime) -> None:
        # With catch-up, so an automation due at the moment of the rollover
        # still runs.
        self.hass.async_create_task(self.async_rebuild(recover=True))

    def _timer_for(self, automation: ScheduledAutomation):
        key, rooms_off = self._of.get(id(automation), ("", frozenset()))
        if automation.part_of == "hold":
            # Going back after a setting for a while is the client's own, and
            # in a room whose scheduling is off it is what switches it off.
            rooms_off = frozenset()

        async def fire(now: datetime) -> None:
            # A room's own time is named by the room, as "Night, Den".
            areas = ar.async_get(self.hass)

            def room_name(room: str) -> str:
                area = areas.async_get_area(room)
                return area.name if area else room

            name = room_title(automation.id, automation.name, room_name)
            await self._async_blink(automation.rooms, name, rooms_off)
            # In a task of its own, so that an All off can stop it in the middle
            # (Nosson, 20 December 2026). Stopped, it still counts as run.
            run = self.hass.async_create_task(
                self._async_carry_out(
                    automation.rooms,
                    name,
                    fade_seconds=automation.fade_seconds,
                    rooms_off=rooms_off,
                    merged=automation.merged,
                    stoppable=True,
                )
            )
            try:
                await run
            except asyncio.CancelledError:
                if run is not self._automation_stopped:
                    run.cancel()
                    raise
                self._automation_stopped = None
            if key:
                self._ran.add(key)
            if self.last_run is None or automation.time > self.last_run:
                self.last_run = automation.time
            await self._async_save()
            self._lists_changed()

        return fire

    async def _async_catch_up(
        self, missed: list[ScheduledAutomation], now: datetime
    ) -> None:
        """Bring the house to where it should be now, after a restart."""
        names = ", ".join(automation.name for automation in missed)
        _LOGGER.info("Catching up after a restart; missed: %s", names)
        try:
            rooms = latest_state([automation.rooms for automation in missed])
        except ScheduleError as err:
            self.report(f"Could not catch up after a restart: {err}")
            return
        # The rooms skipped are today's.
        rooms_off = self.day_lists[-1].rooms_off if self.day_lists else frozenset()
        await self._async_carry_out(
            rooms, "Catching up", merged=True, rooms_off=rooms_off
        )
        self._ran.update(
            self._of[id(automation)][0] for automation in missed if id(automation) in self._of
        )
        self.last_run = now
        await self._async_save()

    # --- carrying an automation out ---------------------------------------

    async def _async_carry_out(
        self,
        rooms: Mapping[str, Any],
        name: str,
        *,
        fade_seconds: float = 0,
        merged: bool = False,
        rooms_off: Collection[str] = (),
        check_wait: float = CHECK_WAIT_SECONDS,
        report: bool = True,
        get_state: Callable[[str], Any] | None = None,
        ahead: bool = False,
        stoppable: bool = False,
    ) -> list[str]:
        """Carry out one automation. Return a line for each entity still failing.

        ``get_state`` stands in for reading an entity, as for a change from
        the app, where a shade on its way counts as having answered.
        """
        pacing = (self.schedule or {}).get("settings", {}).get("pacing", {})
        group_size = pacing.get("group_size", 5)
        pause_seconds = pacing.get("pause_seconds", 1)
        asked = rooms
        try:
            # A room that uses one of the schedule's own scenes gets that
            # scene's entities, so each is paced, checked and retried.
            rooms = expand_scenes(
                rooms, schedule_scenes(self.schedule), fade=not merged
            )
            # Where the client changed a room that uses a scene made in Home
            # Assistant, the room holds the scene and entities together.
            together = any(
                isinstance(body, Mapping) and "scene" in body and "entities" in body
                for body in rooms.values()
            )
            steps = plan_steps(
                rooms,
                fade_seconds=fade_seconds,
                group_size=group_size,
                pause_seconds=pause_seconds,
                rooms_off=rooms_off,
                merged=merged or together,
            )
        except ScheduleError as err:
            if report:
                self.report(f"{name} could not run: {err}")
                self._note_history(name, 0, [], f"could not run: {err}")
            return [f"could not run: {err}"]

        # A gate or garage door already where it is sent is sent nothing, and a
        # one-button door is brought there by itself, apart from the house's
        # line of commands, since it is waited for as long as it takes to move.
        steps, doors = self._doors_apart(steps)
        going = [
            self.hass.async_create_task(
                self._async_door(call.entity_id, DOOR_OPEN if call.service == "open_cover" else DOOR_CLOSED)
            )
            for call in doors
        ]

        async with self._running_app if ahead else self._running:
            _LOGGER.info("Running %s", name)
            if stoppable:
                # Only while it is running: one still waiting its turn is not stopped.
                self._automation_running = asyncio.current_task()
            try:
                failures = await self._async_carried(steps, get_state, group_size, pause_seconds, check_wait)
            finally:
                if stoppable:
                    self._automation_running = None
        for call, task in zip(doors, going):
            reason = await task
            if reason:
                failures = [*failures, Failure(call, reason)]

        lines = [f"{failure.call.entity_id}: {failure.reason}" for failure in failures]
        if lines and report:
            listed = "\n".join(f"- {line}" for line in lines)
            self.report(f"{name}: {len(lines)} still failing after three tries.\n{listed}")
        if report:
            self._note_history(
                name,
                sum(len(step.calls) for step in steps) + len(doors),
                lines,
                sets=self._history_sets(asked, rooms_off, failures),
            )
        return lines

    def pulse_doors(self) -> dict[str, tuple[float, float]]:
        """Each one-button door of the schedule, with its seconds to open and to close."""
        return pulse_doors((self.schedule or {}).get("settings"))

    def _doors_apart(self, steps: list[Step]) -> tuple[list[Step], list[Call]]:
        """Take the doors out of an automation's steps: the steps left, and the one-button doors' calls.

        A gate or garage door that already reports where it is sent is sent
        nothing (Nosson, 28 December 2026): to a door with one button the
        command would be a pulse, which moves it away.
        """
        pulse = self.pulse_doors()
        kept: list[Step] = []
        doors: list[Call] = []
        for step in steps:
            calls: list[Call] = []
            for call in step.calls:
                if call.domain == "cover" and call.service in ("open_cover", "close_cover"):
                    if call.entity_id in pulse:
                        doors.append(call)
                        continue
                    state = self.hass.states.get(call.entity_id)
                    if (
                        state is not None
                        and state.attributes.get("device_class") in ("garage", "gate")
                        and call.expected is not None
                        and call.expected.is_met(state.state, state.attributes)
                    ):
                        continue
                calls.append(call)
            if calls:
                kept.append(Step(tuple(calls), step.pause_seconds))
        return kept, doors

    async def _async_door(self, entity_id: str, want: str) -> str | None:
        """Bring a one-button door to open or closed, or stop it. Return why it failed, or None.

        It is done once the door reports that it is moving. Whether it then
        arrives is looked at once, when it should have, and only said.
        """
        times = self.pulse_doors().get(entity_id)
        if times is None:
            return "it is not a one-button door"

        def read() -> str | None:
            state = self.hass.states.get(entity_id)
            return state.state if state is not None else None

        async def send(what: str) -> None:
            service = {DOOR_OPEN: "open_cover", DOOR_CLOSED: "close_cover", DOOR_STOP: "stop_cover"}[what]
            await self.hass.services.async_call("cover", service, {"entity_id": entity_id}, blocking=True)

        async with self._door_locks.setdefault(entity_id, asyncio.Lock()):
            outcome = await run_door(want, read, send, _sleep, *times)
        if outcome.moving and want != DOOR_STOP:
            self._check_door_later(entity_id, want, (times[0] if want == DOOR_OPEN else times[1]) + DOOR_MARGIN)
        return outcome.reason

    @callback
    def _check_door_later(self, entity_id: str, want: str, seconds: float) -> None:
        """Once a one-button door should have arrived, say where it has not. Nothing is sent again."""
        waiting = self._door_checks.pop(entity_id, None)
        if waiting is not None:
            waiting()

        async def check(now: datetime) -> None:
            self._door_checks.pop(entity_id, None)
            state = self.hass.states.get(entity_id)
            if state is None or state.state == want:
                return
            did = "open" if want == DOOR_OPEN else "close"
            self.report(f"{state.name} did not {did} all the way: it is {state.state}.")

        self._door_checks[entity_id] = async_call_later(self.hass, seconds, check)

    def _history_sets(
        self, rooms: Mapping[str, Any], rooms_off: Collection[str], failures: Collection[Any]
    ) -> list[dict[str, Any]]:
        """Every device one run set, by room, with what it was set to and whether it took.

        For the line opened in History (Nosson, 20 December 2026). The names
        are kept as they are now, so a device taken away later is still named.
        """
        try:
            failed = {failure.call.entity_id: failure for failure in failures}
            areas = ar.async_get(self.hass)

            def named(entity_id: str) -> str:
                state = self.hass.states.get(entity_id)
                return state.name if state is not None else entity_id

            def line(room: str, entity_id: str, text: str) -> dict[str, Any]:
                area = areas.async_get_area(room)
                failure = failed.pop(entity_id, None)
                return {
                    "room": room,
                    "room_name": area.name if area else room,
                    "entity": entity_id,
                    "name": named(entity_id),
                    "text": text,
                    "ok": failure is None,
                    **({"why": failure.reason} if failure is not None else {}),
                }

            found: list[dict[str, Any]] = []
            for room, body in rooms.items():
                if room in rooms_off or not isinstance(body, Mapping):
                    continue
                scene = body.get("scene")
                if isinstance(scene, str) and scene not in schedule_scenes(self.schedule):
                    found.append(line(room, scene, "turned on"))
            found += [
                line(one["room"], one["entity"], one["text"])
                for one in describe_by_entity(rooms, schedule_scenes(self.schedule), {}, rooms_off)
            ]
            # One that failed and is on no line, as an entity only a scene of Home Assistant's sets.
            found += [line(failure.call.room, entity_id, "") for entity_id, failure in list(failed.items())]
            return found
        except Exception:  # noqa: BLE001 - the details are only for showing; a run never fails on them
            _LOGGER.debug("The details of a run could not be listed", exc_info=True)
            return []

    async def _async_carried(self, steps, get_state, group_size, pause_seconds, check_wait):
        """Send the steps, with the house's pause, and check them."""
        return await carry_out(
            steps,
            self._async_send,
            get_state or self._get_state,
            _sleep,
            group_size=group_size,
            pause_seconds=pause_seconds,
            check_wait=check_wait,
        )

    def _note_history(
        self,
        name: str,
        total: int,
        failing: list[str],
        error: str | None = None,
        sets: list[dict[str, Any]] | None = None,
    ) -> None:
        """Note what one automation came to after its final check. It is saved with the house."""
        entry: dict[str, Any] = {
            "at": dt_util.now().isoformat(timespec="seconds"),
            "name": name,
            "total": total,
            "failing": failing,
        }
        if error:
            entry["error"] = error
        if sets:
            entry["id"] = uuid.uuid4().hex[:12]
            entry["sets"] = sets
        kept = [*self.history, entry][-HISTORY_KEPT:]
        # Only the latest keep their details: the rest keep their one line.
        self.history = [
            {key: value for key, value in one.items() if key != "sets"}
            if index < len(kept) - HISTORY_DETAILS_KEPT and "sets" in one
            else one
            for index, one in enumerate(kept)
        ]

    async def _async_blink(
        self, rooms: Mapping[str, Any], name: str, rooms_off: Collection[str]
    ) -> None:
        """Blink the entities an automation sets to blink, then put each back.

        Only an automation running at its own time blinks. One caught up
        after a restart does not.
        """
        try:
            entity_ids = blink_entities(rooms, rooms_off)
        except ScheduleError as err:
            self.report(f"{name} could not blink: {err}")
            return
        if not entity_ids:
            return
        slow = bool((self.schedule or {}).get("settings", {}).get("blink_slow"))
        before = {entity_id: self.hass.states.get(entity_id) for entity_id in entity_ids}

        async def send(entity_id: str, service: str, data: Mapping[str, Any]) -> None:
            try:
                await self.hass.services.async_call(
                    entity_id.split(".", 1)[0],
                    service,
                    {"entity_id": entity_id, **data},
                    blocking=True,
                )
            except Exception as err:  # noqa: BLE001 - one entity must not stop the rest
                _LOGGER.warning("%s: %s could not blink: %s", name, entity_id, err)

        async with self._running:
            _LOGGER.info("Blinking for %s", name)
            for state, wait in blink_pattern(slow):
                await asyncio.gather(
                    *(send(entity_id, f"turn_{state}", {}) for entity_id in entity_ids)
                )
                if wait:
                    await _sleep(wait)
            # The blink ends with everything off. Whatever was on goes back on.
            await asyncio.gather(
                *(
                    send(entity_id, "turn_on", _as_it_was(was))
                    for entity_id, was in before.items()
                    if was is not None and was.state == "on"
                )
            )

    async def async_run_scene(
        self, scene_id: str, fade_seconds: float | None = None
    ) -> None:
        """Set one of the schedule's own scenes, as when it is turned on by hand.

        It fades as saved with the scene, unless a fade is given.
        """
        try:
            scene = schedule_scenes(self.schedule).get(scene_id)
        except ScheduleError:
            scene = None
        if scene is None:
            self.report(f"The scene {scene_id} is not in the schedule")
            return
        await self._async_carry_out(
            {
                scene["room"]: {
                    "entities": scene["entities"],
                    "fade_seconds": scene["fade_seconds"]
                    if fade_seconds is None
                    else fade_seconds,
                }
            },
            f"The scene {scene['name']}",
        )

    # --- running through automations back to back ---------------------------

    @property
    def run_through_running(self) -> bool:
        return self._run_through is not None and not self._run_through.done()

    @callback
    def async_start_run_through(
        self,
        items: list[RunThroughItem],
        check_wait: float,
        write_report: Callable[[str], Awaitable[None]],
    ) -> None:
        """Carry out ``items`` one after another in the background."""
        if self.run_through_running:
            raise HomeAssistantError("A run-through is already running")
        self._run_through = self.hass.async_create_background_task(
            self._async_run_through(items, check_wait, write_report),
            name=f"{DOMAIN} run-through",
        )

    @callback
    def async_stop_run_through(self) -> bool:
        """Stop a run-through. Return whether one was running."""
        if not self.run_through_running:
            return False
        self._run_through.cancel()
        return True

    async def _async_run_through(
        self,
        items: list[RunThroughItem],
        check_wait: float,
        write_report: Callable[[str], Awaitable[None]],
    ) -> None:
        lines: list[str] = []
        failed = done = 0
        stopped = False
        try:
            for item in items:
                failures = await self._async_carry_out(
                    item.rooms,
                    f"{item.label}: {item.name}",
                    fade_seconds=item.fade_seconds,
                    check_wait=check_wait,
                    report=False,
                )
                done += 1
                failed += len(failures)
                result = "ok" if not failures else f"{len(failures)} FAILED"
                lines.append(f"{item.label:<40} {item.automation_id:<28} {result}")
                lines += [f"    {failure}" for failure in failures]
        except asyncio.CancelledError:
            stopped = True
        summary = (
            f"Run-through {'stopped' if stopped else 'finished'}: {done} of "
            f"{len(items)} automations run, {failed} entities failed."
        )
        await write_report("\n".join([summary, "", *lines]) + "\n")
        self.report(summary)

    async def _async_send(self, call: Call) -> None:
        await self.hass.services.async_call(
            call.domain,
            call.service,
            {"entity_id": call.entity_id, **call.data},
            blocking=True,
        )

    def _moving_counts(self, entity_id: str, action: Mapping[str, Any]) -> Callable[[str], Any]:
        """Reading entities as for a change from the app: a shade or door that is
        opening or closing reads as where it is going."""

        def read(asked: str) -> Any:
            found = self._get_state(asked)
            if found is None or asked != entity_id or not asked.startswith("cover."):
                return found
            state, attributes = found
            if state not in ("opening", "closing"):
                return found
            going = "open" if state == "opening" else "closed"
            target = action.get("position")
            if isinstance(target, (int, float)) and not isinstance(target, bool):
                attributes = {**attributes, "current_position": target}
            return going, attributes

        return read

    def _get_state(self, entity_id: str):
        state = self.hass.states.get(entity_id)
        if state is None:
            return None
        return state.state, state.attributes

    # --- reporting and stopping -------------------------------------------

    def report(self, message: str) -> None:
        """Report a problem in the log and as a notification in Home Assistant.

        The latest problems are also kept, to be sent to the website.
        """
        _LOGGER.warning(message)
        if self.notifier is not None:
            self.notifier.problem(message)
        self.problems.append({"at": dt_util.now().isoformat(timespec="seconds"), "message": message})
        persistent_notification.async_create(
            self.hass,
            message,
            title=TITLE,
            notification_id=f"{DOMAIN}_{dt_util.utcnow().timestamp():.0f}",
        )

    def _cancel_timers(self) -> None:
        for cancel in self._timers:
            cancel()
        self._timers = []
        if self._rollover is not None:
            self._rollover()
            self._rollover = None

    # --- covers that close by themselves ----------------------------------

    @callback
    def _stop_watching_covers(self) -> None:
        if self._cover_watch is not None:
            self._cover_watch()
            self._cover_watch = None
        for cancel in self._cover_timers.values():
            cancel()
        self._cover_timers = {}

    @callback
    def _watch_covers(self) -> None:
        """Watch each cover the house settings say closes by itself.

        This is no part of a day's list: it answers the cover being opened,
        at any time and by anyone. One already open is closed after its wait.
        """
        self._stop_watching_covers()
        self._auto_close = auto_close((self.schedule or {}).get("settings"))
        if not self._auto_close or not self.auto_close_on:
            return
        self._cover_watch = async_track_state_change_event(
            self.hass, list(self._auto_close), self._cover_changed
        )
        for entity_id in self._auto_close:
            state = self.hass.states.get(entity_id)
            if state is not None and state.state == "open":
                self._close_later(entity_id)
            self._watch_kept_open(entity_id)

    def auto_close_covers(self) -> dict[str, float]:
        """Each cover the schedule says closes by itself, with its wait."""
        return dict(self._auto_close)

    async def async_set_hidden_in_app(
        self, entity_id: str, hidden: bool, person: str | None = None
    ) -> None:
        """Hide an entity from the app's lists, or bring it back (Nosson, 14 December 2026).

        For everyone, as an owner does; or with ``person`` for that person
        alone, as anyone else does. Anything hidden can be brought back, what
        the setup form hid included. It is only how the app looks: an
        automation that sets the entity still sets it, and the schedule is
        not changed (rule 10). It has no end date.
        """
        self.hidden_in_app = app_hidden.put(self.hidden_in_app, entity_id, hidden, person)
        await self._async_save_changes()
        self._lists_changed()

    async def async_set_hidden_from_voice(self, entity_id: str, hidden: bool) -> None:
        """Keep an entity out of voice control, or offer it again (Nosson, 22 December 2026).

        Every device is offered to voice unless an owner hides it here. It is
        for the whole home and every assistant, and has no end date. Nothing
        else changes: the app still lists the device and the schedule still
        sets it (rule 10).
        """
        kept = set(self.hidden_from_voice)
        (kept.add if hidden else kept.discard)(entity_id)
        self.hidden_from_voice = sorted(kept)
        await self._async_save_changes()
        self._lists_changed()

    async def async_set_siri_choices(
        self, categories: list[str] | None, added: list[str], left_out: list[str]
    ) -> None:
        """An owner's choice of what Siri gets (Nosson, 23 December 2026).

        Siri's own, because Apple's Home takes only 149 devices from one
        bridge: the categories ticked (None: all of them, as every house
        starts), and the devices put in or taken out one by one, which come
        before the home's setting that hides a device from voice control.
        It has no end date.
        """
        self.siri_categories = sorted(set(categories)) if categories is not None else None
        self.siri_added = sorted(set(added))
        self.siri_left_out = sorted(set(left_out))
        await self._async_save_changes()

    async def async_set_siri_one_light(self, room: str, one: bool) -> None:
        """Give Siri a room's lights as one light, or each by itself again (Nosson, 23 December 2026)."""
        rooms = set(self.siri_one_light)
        (rooms.add if one else rooms.discard)(room)
        self.siri_one_light = sorted(rooms)
        await self._async_save_changes()

    async def async_set_auto_close(self, on: bool) -> None:
        """The client's switch for the whole house. It has no end date.

        It is only for the covers the schedule says close by themselves.
        """
        self.auto_close_on = bool(on)
        await self._async_save_changes()
        self._watch_covers()
        self._lists_changed()

    def _kept_open(self, entity_id: str) -> bool:
        """Whether the client is keeping this cover open now. One whose time has passed is dropped."""
        if entity_id not in self.keep_open:
            return False
        until = self.keep_open[entity_id]
        if until is None:
            return True
        moment = dt_util.parse_datetime(until)
        if moment is not None and moment > dt_util.now():
            return True
        self.keep_open.pop(entity_id, None)
        return False

    async def async_keep_open(self, entity_id: str, until: datetime | None) -> None:
        """Keep a gate or door open: it is not closed by itself until then, or with None until it is closed.

        Only for a cover the schedule says closes by itself. When the time
        comes, one still open is closed after its usual wait.
        """
        if entity_id not in self._auto_close:
            raise ChangeError("That is not a gate or door that closes by itself")
        if until is not None and until <= dt_util.now():
            raise ChangeError("That time has already passed")
        self.keep_open[entity_id] = until.isoformat(timespec="seconds") if until is not None else None
        await self._async_save_changes()
        for key in (entity_id, f"{entity_id}|keep"):
            cancel = self._cover_timers.pop(key, None)
            if cancel is not None:
                cancel()
        self._watch_kept_open(entity_id)
        self._lists_changed()

    async def async_end_keep_open(self, entity_id: str) -> bool:
        """Stop keeping it open: one that is open is closed after its usual wait."""
        if entity_id not in self.keep_open:
            return False
        self.keep_open.pop(entity_id, None)
        await self._async_save_changes()
        cancel = self._cover_timers.pop(f"{entity_id}|keep", None)
        if cancel is not None:
            cancel()
        state = self.hass.states.get(entity_id)
        if state is not None and state.state == "open" and self.auto_close_on:
            self._close_later(entity_id)
        self._lists_changed()
        return True

    @callback
    def _watch_kept_open(self, entity_id: str) -> None:
        """A timer for the moment a cover stops being kept open, where that is a time."""
        until = self.keep_open.get(entity_id)
        moment = dt_util.parse_datetime(until) if until else None
        if moment is None:
            return

        async def over(now: datetime) -> None:
            self._cover_timers.pop(f"{entity_id}|keep", None)
            await self.async_end_keep_open(entity_id)

        self._cover_timers[f"{entity_id}|keep"] = async_track_point_in_time(self.hass, over, moment)

    @callback
    def _cover_changed(self, event: Any) -> None:
        entity_id = event.data["entity_id"]
        new, old = event.data.get("new_state"), event.data.get("old_state")
        if new is None or new.state != "open":
            # Closed by hand, or on its way: nothing is left to do.
            if new is None or new.state in ("closed", "closing"):
                cancel = self._cover_timers.pop(entity_id, None)
                if cancel is not None:
                    cancel()
                # Kept open "until I close it": closed now, so it closes by itself again.
                if new is not None and new.state == "closed" and self.keep_open.get(entity_id, "") is None:
                    self.keep_open.pop(entity_id, None)
                    self.hass.async_create_task(self._async_save_changes())
                    self._lists_changed()
            return
        if old is not None and old.state == "open":
            return
        self._close_later(entity_id)

    @callback
    def _close_later(self, entity_id: str) -> None:
        seconds = self._auto_close.get(entity_id)
        if seconds is None:
            return
        # The client is keeping it open: it is left, until the time or until it is closed.
        if self._kept_open(entity_id):
            return
        cancel = self._cover_timers.pop(entity_id, None)
        if cancel is not None:
            cancel()

        async def close(now: datetime) -> None:
            self._cover_timers.pop(entity_id, None)
            state = self.hass.states.get(entity_id)
            if state is None or state.state != "open":
                return
            if entity_id in self.pulse_doors():
                # A one-button door: one pulse, looked at by its own times.
                reason = await self._async_door(entity_id, DOOR_CLOSED)
                if reason:
                    self.report(f"{state.name} did not close after it was opened: {reason}.")
                return
            try:
                await self.hass.services.async_call(
                    "cover", "close_cover", {"entity_id": entity_id}, blocking=True
                )
            except Exception as err:  # noqa: BLE001 - never let it stop anything else
                self.report(f"Could not close {entity_id} after it was opened: {err}")
                return

            # Told to close: a minute later it is looked at once more, and said where it is still open.
            async def check(now: datetime) -> None:
                self._cover_timers.pop(checking, None)
                after = self.hass.states.get(entity_id)
                if after is not None and after.state == "open":
                    self.report(f"{after.name} did not close after it was opened.")

            # Kept with the covers' other timers, so it is stopped with them.
            checking = f"{entity_id}|check"
            waiting = self._cover_timers.pop(checking, None)
            if waiting is not None:
                waiting()
            self._cover_timers[checking] = async_call_later(self.hass, 60, check)

        self._cover_timers[entity_id] = async_call_later(self.hass, seconds, close)

    @callback
    def async_stop(self) -> None:
        self._stop_watching_covers()
        for cancel in self._door_checks.values():
            cancel()
        self._door_checks = {}
        self.climate.async_stop()
        self._cancel_timers()
        self.async_stop_run_through()
