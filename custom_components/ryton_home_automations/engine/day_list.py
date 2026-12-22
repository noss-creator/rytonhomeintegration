"""Builds a date's fixed list: each automation, its time, and its rooms.

This puts the pieces together for one date: the day it resolves to, Shabbos
start, each automation's clock time, simcha mode, and the running-alongside
automations. It can run for any date, which is how the year preview and the
upcoming schedule are produced.

The client's temporary changes and room switches are laid on top here, when
they are passed in. A change that cannot be applied is skipped and noted; it
never stops the schedule itself from running.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from .actions import cycle_moments, cycle_of, latest_state
from .away import (
    OFF,
    ROOMS,
    Mode,
    away_changes,
    check_away_dates,
    has_away,
    is_holy,
    mode_at,
    preset_schedule,
    preset_set_rooms,
    rollover_at,
    switch_moments,
)
from .alongside import alongside_for, is_selichos_morning, selichos_room_times
from .changes import (
    DAY_PARTY,
    HOLD,
    MEAL_OUT,
    ROOM,
    SHABBOS,
    SIMCHA,
    TIME,
    ChangeError,
    check_change,
    is_timed_switch,
    made_at,
    runs_as_hagadol,
    runs_as_sunday,
    active_changes,
    rooms_off_for,
)
from .calendar_snapshot import CalendarDataError
from .calendar_source import CalendarSource
from .day_resolver import ResolvedDay, UnresolvedDayError, matches, resolve_day
from .scenes import expand_scenes, schedule_scenes
from .day_tables import CHOL_HAMOED, FRI as FRI_WEEKDAY, FRIDAY, WEEKDAY, table_for
from .repeating import REPEAT_PREFIX, is_repeating, repeats_on
from .legal_holidays import is_legal_holiday
from .time_resolver import (
    PastRolloverError,
    ScheduleError,
    ZmanUnavailableError,
    _clock,
    check_rollover,
    resolve_shabbos_start,
    resolve_time,
    runs_on,
)

FORMAT_VERSION = 1
NIGHT = "night"
MORNING = "morning"


@dataclass(frozen=True)
class ScheduledAutomation:
    """One automation of a date, with its time already fixed."""

    id: str
    name: str
    time: datetime
    fade_seconds: float
    rooms: Mapping[str, Any]
    alongside: bool = False
    # For one moment of a cycle: the automation that started the cycle.
    part_of: str | None = None
    # Its rooms may hold a scene and entities together, and nothing fades:
    # it brings rooms straight to a state, as when away mode starts or ends.
    merged: bool = False
    # The away preset it belongs to, where it is not the regular schedule's.
    preset: str | None = None
    # Where a change of the client's moved its time: the time it had.
    usual: datetime | None = None
    # Where a change of the client's changed its rooms: the rooms it had.
    usual_rooms: Mapping[str, Any] | None = None

    @property
    def key(self) -> str:
        """What tells it from every other moment of its date.

        A preset's automation may share its identifier with one of the
        regular schedule's, and both can be in one date's list when away
        mode starts or ends during the day.
        """
        return f"{self.preset}:{self.id}" if self.preset else self.id


@dataclass(frozen=True)
class DayList:
    """A date's fixed list, in time order."""

    date: date
    day: ResolvedDay
    shabbos_start: datetime | None
    automations: tuple[ScheduledAutomation, ...]
    # The rooms that automations skip on this date: each room's own switch,
    # with the client's timed changes to it.
    rooms_off: frozenset[str] = frozenset()
    # The client's changes that could not be applied on this date, each as
    # its identifier and the reason.
    skipped_changes: tuple[tuple[str, str], ...] = ()
    # Every later moment of the cycles the automations start, each switching
    # one entity on or off. They run like automations but are not shown.
    cycle_steps: tuple[ScheduledAutomation, ...] = ()
    # The moments at which away mode starts, ends or changes, each bringing
    # the rooms to where they should then be. They run but are not shown.
    switches: tuple[ScheduledAutomation, ...] = ()
    # When Night would run with no simcha: what a room's own Night is counted from.
    night_usual: datetime | None = None
    # The rooms the schedule gives a Night time of their own, each with that
    # time: what the client's child or adult night mode is counted from.
    night_rooms: Mapping[str, datetime] = field(default_factory=dict)
    # When Morning runs on this date, and the rooms the schedule gives a
    # Morning time of their own, each with that time.
    morning_usual: datetime | None = None
    morning_rooms: Mapping[str, datetime] = field(default_factory=dict)

    @property
    def moments(self) -> tuple[ScheduledAutomation, ...]:
        """Everything that runs on this date, in time order."""
        if not self.cycle_steps and not self.switches:
            return self.automations
        # A switch comes first where it shares its moment with an automation.
        return tuple(
            sorted(
                (*self.switches, *self.automations, *self.cycle_steps),
                key=lambda a: a.time,
            )
        )


def _cycles_win(automations: list[ScheduledAutomation]) -> list[ScheduledAutomation]:
    """A cycle that is still running wins over a later automation.

    An automation whose time falls after a cycle starts and up to its end
    does not set that entity: the cycle goes on, and ends it off as it
    always does. The rest of what the automation does is untouched. An
    entity set by a scene made in Home Assistant cannot be taken out of it.
    """
    windows: list[tuple[str, datetime, datetime, ScheduledAutomation]] = []
    for automation in automations:
        for body in automation.rooms.values():
            entities = body.get("entities") if isinstance(body, Mapping) else None
            for entity_id, action in (entities or {}).items():
                try:
                    cycle = cycle_of(entity_id, action)
                except ScheduleError:
                    continue
                if cycle is not None:
                    end = cycle_moments(cycle, automation.time)[-1][0]
                    windows.append((entity_id, automation.time, end, automation))
    if not windows:
        return automations
    found = []
    for automation in automations:
        held = {
            entity_id
            for entity_id, start, end, owner in windows
            if owner is not automation and start < automation.time <= end
        }
        if not held:
            found.append(automation)
            continue
        rooms = {}
        for room, body in automation.rooms.items():
            entities = body.get("entities") if isinstance(body, Mapping) else None
            if isinstance(entities, Mapping) and held & set(entities):
                body = {**body, "entities": {e: a for e, a in entities.items() if e not in held}}
            rooms[room] = body
        found.append(replace(automation, rooms=rooms))
    return found


# The automations that come before a meal. The night meal has several, and
# where a date runs none of them its Sunset comes before the meal.
_BEFORE_NIGHT_MEAL = ("erev_shabbos", "erev_yom_tov", "erev_shabbos_yom_tov", "before_night_seuda")
_BEFORE_MEAL = {
    "day": ("before_day_seuda",),
    "shalosh_seudos": ("shalosh_seudos",),
    "first_seuda": ("first_seuda",),
    "seuda_hamafsekes": ("seuda_hamafsekes",),
    "seuda": ("seuda",),
}
SUNSET = "sunset"


def meal_carriers(day_id: str, meal: str, running: Collection[str]) -> tuple[str, ...]:
    """The automations of a date that set the Meal-Away rooms for ``meal``.

    ``running`` holds the automations that run on the date. The night
    meal's are Erev Shabbos, Erev Yom Tov, Erev Shabbos and Yom Tov and
    Before night seuda; a date that runs none of them, as a Yom Tov on
    Friday, has Sunset. Yom Kippur night has no meal, and 9 Av and its
    erev have none to be away for.
    """
    if "tisha_bav" in day_id:
        return ()
    if meal == "night":
        if day_id.startswith("erev_yom_kippur"):
            return ()
        found = tuple(a for a in _BEFORE_NIGHT_MEAL if a in running)
        return found or ((SUNSET,) if SUNSET in running else ())
    return tuple(a for a in _BEFORE_MEAL.get(meal, ()) if a in running)


def meal_away_rooms(settings: Any, entry: Any) -> dict[str, Any]:
    """The rooms set for Meal-Away on a day, each with its setting.

    The house settings hold each room's Meal-Away setting and the rooms
    ticked for the house (``meal_away``: ``rooms`` and ``ticked``). A day
    may tick rooms of its own (``meal_away_rooms``), which then stand in
    place of the house's. A ticked room with no setting is left out.
    """
    held = settings.get("meal_away") if isinstance(settings, Mapping) else None
    if not isinstance(held, Mapping) or not isinstance(held.get("rooms"), Mapping):
        return {}
    own = entry.get("meal_away_rooms") if isinstance(entry, Mapping) else None
    ticked = own if isinstance(own, list) else held.get("ticked")
    if not isinstance(ticked, list):
        return {}
    return {
        room: held["rooms"][room]
        for room in ticked
        if isinstance(room, str) and isinstance(held["rooms"].get(room), Mapping)
    }


def stay_on_minutes(settings: Any) -> float:
    """The house's "stay on" setting in minutes, or 0 where it is off."""
    minutes = settings.get("stay_on_minutes") if isinstance(settings, Mapping) else None
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or minutes <= 0:
        return 0
    return float(minutes)


def _lights_stay_on(
    automations: list[ScheduledAutomation],
    minutes: float,
    scenes: Mapping[str, Mapping[str, Any]],
) -> list[ScheduledAutomation]:
    """A light that would go off and then back on within ``minutes`` does not go off.

    The list is in time order. For a light an automation switches off, the
    next automation of the date that sets that light decides: where it
    switches the light on no more than ``minutes`` later, the light is not
    switched off. The rest of what the automation does is untouched. A
    blink in between sets nothing and is passed over, and so is a light
    changed only if it is on. A cycle starting
    does not count as switching the light on: the light goes off.

    A scene made in the form is read as its entities. What a scene made in
    Home Assistant sets is not known here, so a light switched off or on
    only by such a scene is left to it.
    """
    span = timedelta(minutes=minutes)

    def entities_of(automation: ScheduledAutomation) -> dict[str, dict[str, Any]]:
        found: dict[str, dict[str, Any]] = {}
        for room, body in expand_scenes(automation.rooms, scenes).items():
            entities = body.get("entities") if isinstance(body, Mapping) else None
            if isinstance(entities, Mapping):
                found[room] = dict(entities)
        return found

    def state(action: Any) -> str | None:
        """What an action leaves the light as: "on", "off", or None where it sets nothing."""
        if not isinstance(action, Mapping) or "blink" in action or "when_on" in action:
            return None
        if "cycle" in action:
            return "other"
        return action.get("state") if action.get("state") in ("on", "off") else "other"

    listed = [entities_of(automation) for automation in automations]
    found = []
    for index, automation in enumerate(automations):
        kept: set[str] = set()
        for entities in listed[index].values():
            for entity_id, action in entities.items():
                if not entity_id.startswith("light.") or state(action) != "off":
                    continue
                for later in range(index + 1, len(automations)):
                    if automations[later].time - automation.time > span:
                        break
                    after = next(
                        (
                            state(e[entity_id])
                            for e in listed[later].values()
                            if entity_id in e and state(e[entity_id]) is not None
                        ),
                        None,
                    )
                    if after is None:
                        continue
                    if after == "on":
                        kept.add(entity_id)
                    break
        if not kept:
            found.append(automation)
            continue
        expanded = expand_scenes(automation.rooms, scenes)
        rooms = {}
        for room, body in automation.rooms.items():
            entities = listed[index].get(room)
            if entities is not None and kept & set(entities):
                body = {
                    **expanded[room],
                    "entities": {e: a for e, a in entities.items() if e not in kept},
                }
            rooms[room] = body
        found.append(replace(automation, rooms=rooms))
    return found


def _cycle_steps(automation: ScheduledAutomation) -> list[ScheduledAutomation]:
    """The later moments of every cycle an automation starts."""
    steps: list[ScheduledAutomation] = []
    for room, body in automation.rooms.items():
        entities = body.get("entities") if isinstance(body, Mapping) else None
        if not isinstance(entities, Mapping):
            continue
        for entity_id, action in entities.items():
            cycle = cycle_of(entity_id, action)
            if cycle is None:
                continue
            for number, (when, state) in enumerate(cycle_moments(cycle, automation.time), 1):
                steps.append(
                    ScheduledAutomation(
                        f"{automation.id}#{entity_id}#{number}",
                        f"{automation.name} (cycle)",
                        when,
                        0,
                        {room: {"entities": {entity_id: {"state": state}}}},
                        automation.alongside,
                        automation.id,
                    )
                )
    return steps


# What can go wrong applying one of the client's changes. The change is then
# skipped and the schedule's own value kept.
_CHANGE_FAILS = (ScheduleError, PastRolloverError, ZmanUnavailableError)


def _with_room_change(
    rooms: Mapping[str, Any],
    change: Mapping[str, Any],
    scenes: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Return ``rooms`` with one room change of the client's laid on top.

    An entity given a setting is set to it, and added where the room did not
    list it. An entity given as None is left as is. Where the room uses a
    scene made in the form, the scene's entities are changed. Where it uses
    a scene made in Home Assistant the scene still runs, then the entities;
    such a scene's own entities cannot be left as is.
    """
    room = change["room"]
    changed = dict(rooms)
    if change.get("suspend"):
        # Left out of this automation: the room stays as the one before left it.
        changed.pop(room, None)
        return changed
    if not change.get("entities"):
        return changed  # only a time of its own: what the room does stays as it is
    body = expand_scenes({room: rooms[room]}, scenes)[room] if room in rooms else {}
    body = dict(body) if isinstance(body, Mapping) else {}
    entities = dict(body.get("entities") or {})
    for entity_id, action in (change.get("entities") or {}).items():
        entities.pop(entity_id, None)
        if action is not None:
            entities[entity_id] = action
    body["entities"] = entities
    changed[room] = body
    return changed


def check_schedule(schedule: Mapping[str, Any]) -> None:
    """Refuse a schedule the engine does not understand."""
    version = schedule.get("format_version")
    if version != FORMAT_VERSION:
        raise ScheduleError(f"Schedule format version {version!r} is not understood")
    for key in ("settings", "days"):
        if not isinstance(schedule.get(key), Mapping):
            raise ScheduleError(f"The schedule has no {key}")
    schedule_scenes(schedule)
    check_away_dates(schedule)


def _with_sunday_morning(entry: Mapping[str, Any], sunday: Any) -> Mapping[str, Any]:
    """A Friday's entry with Sunday's Morning in place of its own.

    Where Sunday has no Morning that runs, the Friday is left as it is. A
    Friday with no Morning gets Sunday's as its first automation.
    """
    theirs = next(
        (
            automation
            for automation in (sunday.get("automations") or () if isinstance(sunday, Mapping) else ())
            if isinstance(automation, Mapping)
            and automation.get("id") == MORNING
            and automation.get("enabled") is not False
        ),
        None,
    )
    if theirs is None:
        return entry
    automations = list(entry.get("automations") or ())
    for index, automation in enumerate(automations):
        if isinstance(automation, Mapping) and automation.get("id") == MORNING:
            automations[index] = theirs
            break
    else:
        automations.insert(0, theirs)
    return {**entry, "automations": automations}


# Erev Tisha B'Av and Tisha B'Av, and Erev Tisha B'Av on Shabbos.
TISHA_BAV_DAYS = frozenset({"erev_tisha_bav", "tisha_bav", "erev_tisha_bav__shabbos"})


def _sets_nothing(entry: Any, lenient: bool) -> bool:
    """A day that is switched off, or has no automation that is switched on.

    A schedule with no such day counts so only in a preset (``lenient``).
    """
    if not isinstance(entry, Mapping):
        return lenient
    if entry.get("enabled") is False:
        return True
    return not any(
        isinstance(a, Mapping) and a.get("enabled") is not False
        for a in entry.get("automations") or ()
    )


def _day_entry(
    schedule: Mapping[str, Any], day_id: str, lenient: bool = False
) -> Mapping[str, Any]:
    entry = schedule["days"].get(day_id)
    if not isinstance(entry, Mapping):
        if lenient:
            # A preset does not have this day: it runs nothing.
            return {}
        raise ScheduleError(f"The schedule has no day {day_id!r}")
    return entry


def resolve_schedule_day(
    schedule: Mapping[str, Any],
    day: date,
    source: CalendarSource,
    lenient: bool = False,
    as_sunday: bool = False,
    as_hagadol: bool = False,
) -> Any:
    """Return which of the schedule's days ``day`` is. No times are worked out.

    ``as_hagadol`` says that a change of the client's has the Shabbos before
    Shabbos Hagadol, and its Friday, run as Shabbos Hagadol and its Friday.
    It is so only where the schedule leaves that date a regular Shabbos or
    Friday, and has Shabbos Hagadol, or its Friday, switched on.

    ``as_sunday`` says that a change of the client's has this date run as
    Sunday. It is so only on a plain weekday; on a plain Friday, only the
    Morning is Sunday's.

    ``lenient`` is for a preset, which may lack days: a combination day it
    does not have counts as switched off.
    """
    settings = schedule["settings"]
    table = table_for(settings.get("yom_tov_days"), settings.get("purim"))
    resolved = resolve_day(
        day,
        source,
        table,
        lambda day_id: bool(_day_entry(schedule, day_id, lenient).get("enabled")),
        lambda day_id: isinstance(schedule["days"].get(day_id), Mapping),
        lambda day_id: isinstance(schedule["days"].get(day_id), Mapping)
        and schedule["days"][day_id].get("enabled") is False,
    )
    if resolved.day_id in TISHA_BAV_DAYS and _sets_nothing(
        schedule["days"].get(resolved.day_id), lenient
    ):
        # Erev Tisha B'Av and Tisha B'Av with nothing set run the date's own
        # day of the week (Nosson, 15 December 2026): Weekday, Sunday,
        # Friday, Shabbos or a day added for that date, as if the occasion
        # were not there. This is the one fallback from a day that is off.
        resolved = replace(
            resolved, day_id=resolved.regular_day, occasion=None, combination=None,
            combination_enabled=None,
        )
    like = _HAGADOL_FOR.get(resolved.regular_day)
    if resolved.occasion is None and resolved.day_id == resolved.regular_day and like:
        before, hagadol = like
        theirs = schedule["days"].get(hagadol)
        if (
            isinstance(theirs, Mapping)
            and theirs.get("enabled") is not False
            and any(
                variant.id == before and matches(variant, source.hebrew_date(day), day.weekday())
                for variant in (*table.shabbos_variants, *table.friday_variants)
            )
        ):
            resolved = replace(resolved, can_be_hagadol=True)
            if as_hagadol:
                resolved = replace(resolved, day_id=hagadol, as_hagadol=True)
    sunday = schedule["days"].get(SUNDAY)
    sunday_on = isinstance(sunday, Mapping) and sunday.get("enabled") is not False
    # A legal holiday runs Sunday where the house has that on, and the client
    # can have any plain weekday run Sunday. The client's choice comes first.
    why = (
        "client"
        if as_sunday
        else "holiday"
        if settings.get("legal_holidays") is True and is_legal_holiday(day)
        else None
    )
    if resolved.occasion is None and resolved.regular_day == FRIDAY and sunday_on:
        # A Friday stays Friday. Only its Morning is Sunday's.
        return replace(
            resolved, as_sunday=why, sunday_morning=why is not None, can_be_sunday=why != "holiday"
        )
    if resolved.day_id != WEEKDAY:
        return resolved
    plain = sunday_on and day.weekday() != 6
    if why == "client" and plain:
        return replace(resolved, day_id=SUNDAY, as_sunday=why, can_be_sunday=True)
    # A plain weekday can be a day the form added, or Sunday. One added by
    # its date comes before a legal holiday, which comes before one added by
    # its day of the week.
    for by_weekday in (False, True):
        if by_weekday and why == "holiday" and plain:
            return replace(resolved, day_id=SUNDAY, as_sunday=why)
        for day_id, entry in schedule["days"].items():
            if (
                isinstance(entry, Mapping)
                and entry.get("enabled") is not False
                and isinstance(entry.get("date"), Mapping)
                and (entry["date"].get("calendar") == "weekday") is by_weekday
                and date_matches(entry["date"], day, source)
            ):
                return replace(resolved, day_id=day_id, can_be_sunday=plain)
    if day.weekday() == 6 and sunday_on:
        return replace(resolved, day_id=SUNDAY)
    return replace(resolved, can_be_sunday=plain)


SUNDAY = "sunday"

# For a regular Shabbos and Friday: the day it is a week before Shabbos
# Hagadol, and the day it runs as where the client chooses so.
_HAGADOL_FOR = {
    "shabbos": ("shabbos_before_hagadol", "shabbos_hagadol"),
    FRIDAY: ("erev_shabbos_before_hagadol", "erev_shabbos_hagadol"),
}

# The days of the week a day can be added on, by ``date.weekday()``.
_WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3}


def date_matches(spec: Mapping[str, Any], day: date, source: CalendarSource) -> bool:
    """Whether ``day`` is the yearly date a day added in the form is on.

    ``spec`` is ``{"calendar": "hebrew", "month": ..., "day": n}``, with a
    month of the Hebrew calendar, or ``{"calendar": "gregorian", "month":
    m, "day": n}``. A Hebrew 30th in a year its month has 29 days falls on
    the 1st of the next month. Adar is Adar II in a leap year; Adar I is
    Adar in a year with one Adar. 29 February falls on 1 March in a year
    with no 29 February.

    ``{"calendar": "weekday", "weekday": "monday"}`` is every Monday; the
    days are ``monday`` to ``thursday``. Sunday is a day of its own.
    """
    if spec.get("calendar") == "weekday":
        wanted_weekday = spec.get("weekday")
        return isinstance(wanted_weekday, str) and _WEEKDAYS.get(wanted_weekday) == day.weekday()
    try:
        wanted = int(spec.get("day"))
    except (TypeError, ValueError):
        return False
    if spec.get("calendar") == "gregorian":
        try:
            month = int(spec.get("month"))
        except (TypeError, ValueError):
            return False
        if (day.month, day.day) == (month, wanted):
            return True
        # A date this year does not have: the next day.
        before = day - timedelta(days=1)
        return (
            day.day == 1
            and before.month == month
            and before.day < wanted
            and day.month == (month % 12) + 1
        )
    if spec.get("calendar") != "hebrew":
        return False
    months = {
        "adar": ("adar", "adar_2"),
        "adar_1": ("adar_1", "adar"),
    }.get(spec.get("month"), (spec.get("month"),))
    try:
        hebrew = source.hebrew_date(day)
    except Exception:  # noqa: BLE001 - a date the calendar cannot place is not this one
        return False
    if hebrew.month in months and hebrew.day == wanted:
        return True
    if wanted == 30 and hebrew.day == 1:
        # The month before had 29 days this year.
        try:
            before = source.hebrew_date(day - timedelta(days=1))
        except Exception:  # noqa: BLE001
            return False
        return before.month in months and before.day == 29
    return False


def build_day_list(
    schedule: Mapping[str, Any],
    day: date,
    source: CalendarSource,
    tz: tzinfo,
    *,
    changes: Iterable[Any] = (),
    **others: Any,
) -> DayList:
    """Return the fixed list for ``day``, with away mode and the client's
    settings of one entity for a while taken into account.

    The other arguments are those of ``_build_day_list``.
    """
    changes = list(changes)
    timed = [c for c in changes if is_timed_switch(c)]
    if timed:
        # Laid on last, over the list as it is without them.
        rest = [c for c in changes if not is_timed_switch(c)]
        listed = build_day_list(schedule, day, source, tz, changes=rest, **others)
        try:
            before = build_day_list(
                schedule, day - timedelta(days=1), source, tz, changes=rest, **others
            )
        except _LIST_FAILS:
            before = None
        return _with_timed_switches(listed, before, timed, schedule, day, tz)
    holds = [c for c in changes if isinstance(c, Mapping) and c.get("kind") == HOLD]
    if not holds:
        return _build_day_list(schedule, day, source, tz, changes=changes, **others)
    rest = [c for c in changes if not (isinstance(c, Mapping) and c.get("kind") == HOLD)]
    listed = _build_day_list(schedule, day, source, tz, changes=rest, **others)
    start = rollover_at(day, schedule, tz)
    end = rollover_at(day + timedelta(days=1), schedule, tz)
    mine = []
    for hold in holds:
        try:
            began = datetime.fromisoformat(hold["starts_at"])
            ends = datetime.fromisoformat(hold["ends_at"])
        except (KeyError, TypeError, ValueError):
            continue
        if began < end and ends > start:
            mine.append((hold, began, ends))
    if not mine:
        return listed
    try:
        before = _build_day_list(
            schedule, day - timedelta(days=1), source, tz, changes=rest, **others
        )
    except _LIST_FAILS:
        before = None
    try:
        scenes = schedule_scenes(schedule)
    except ScheduleError:
        scenes = {}
    return _with_holds(listed, before, mine, start, end, scenes)


# The kinds of entity "everything off" switches off.
# As "everything off": not plain switches (Nosson, 20 December 2026).
_SWITCHED_OFF = ("light", "input_boolean", "fan")


def _sets_entity(automation: ScheduledAutomation, entity_id: str) -> bool:
    return any(
        isinstance(body, Mapping)
        and isinstance(body.get("entities"), Mapping)
        and entity_id in body["entities"]
        for body in automation.rooms.values()
    )


def _with_timed_switches(
    listed: DayList,
    before: DayList | None,
    timed: list[Any],
    schedule: Mapping[str, Any],
    day: date,
    tz: tzinfo,
) -> DayList:
    """A room's scheduling off or on from a time until a time, laid on a date's list.

    ``from_time`` is on the change's first date and ``until_time`` on its
    last, each in place of the day rollover (Nosson, 21 December 2026). While
    a room's scheduling is off, nothing in the list sets the room. At the
    moment it comes back on by a time, the room goes straight to where the
    schedule has it then (Nosson: "Go to the schedule"); going off sets
    nothing. Every such moment is fixed with the list (rule 8). The later
    change wins.
    """
    start = rollover_at(day, schedule, tz)
    end = rollover_at(day + timedelta(days=1), schedule, tz)
    automations = list(listed.automations)
    cycle_steps = list(listed.cycle_steps)
    switches = list(listed.switches)
    rooms_off = set(listed.rooms_off)
    skipped = list(listed.skipped_changes)

    def without(items: list[ScheduledAutomation], room: str, inside: bool, first: datetime, last: datetime):
        return [
            replace(item, rooms={r: body for r, body in item.rooms.items() if r != room})
            if room in item.rooms and (first <= item.time < last) is inside
            else item
            for item in items
        ]

    def back(room: str, moment: datetime, change_id: str) -> None:
        ran = sorted(
            (
                item
                for of in (before, listed)
                if of is not None
                for item in of.moments
                if item.time <= moment and item.part_of != "room_switch"
            ),
            key=lambda a: a.time,
        )
        try:
            body = latest_state([item.rooms for item in ran]).get(room)
        except ScheduleError:
            body = None
        if body:
            switches.append(
                ScheduledAutomation(
                    f"room_switch#{change_id}", "Schedule back on", moment, 0, {room: body},
                    part_of="room_switch", merged=True,
                )
            )

    understood = []
    for change in timed:
        try:
            check_change(change)
            understood.append((made_at(change), change))
        except ChangeError as err:
            skipped.append((str(change.get("id", "")) if isinstance(change, Mapping) else "", str(err)))
    for _, change in sorted(understood, key=lambda pair: pair[0]):
        first_day, last_day = date.fromisoformat(change["from"]), date.fromisoformat(change["until"])
        by_from, by_until = "from_time" in change, "until_time" in change
        begins = (
            datetime.combine(first_day, _clock(change["from_time"]), tz)
            if by_from
            else rollover_at(first_day, schedule, tz)
        )
        ends = (
            datetime.combine(last_day, _clock(change["until_time"]), tz)
            if by_until
            else rollover_at(last_day + timedelta(days=1), schedule, tz)
        )
        first, last = max(begins, start), min(ends, end)
        if first >= last:
            continue
        room, whole = change["room"], first == start and last == end
        if change["scheduling"] == "off":
            if room in rooms_off:
                continue
            if whole:
                rooms_off.add(room)
            else:
                automations = without(automations, room, True, first, last)
                cycle_steps = without(cycle_steps, room, True, first, last)
                switches = without(switches, room, True, first, last)
            if by_until and start <= ends < end:
                back(room, ends, str(change["id"]))
        elif room in rooms_off:
            rooms_off.discard(room)
            if not whole:
                automations = without(automations, room, False, first, last)
                cycle_steps = without(cycle_steps, room, False, first, last)
                switches = without(switches, room, False, first, last)
            if by_from and start <= begins < end:
                back(room, begins, str(change["id"]))
    return replace(
        listed,
        automations=tuple(automations),
        cycle_steps=tuple(cycle_steps),
        switches=tuple(sorted(switches, key=lambda a: a.time)),
        rooms_off=frozenset(rooms_off),
        skipped_changes=tuple(skipped),
    )


def _without_entity(automation: ScheduledAutomation, entity_id: str) -> ScheduledAutomation:
    rooms = {}
    for room, body in automation.rooms.items():
        if isinstance(body, Mapping) and isinstance(body.get("entities"), Mapping) and entity_id in body["entities"]:
            body = {**body, "entities": {e: a for e, a in body["entities"].items() if e != entity_id}}
        rooms[room] = body
    return replace(automation, rooms=rooms)


def _with_holds(
    listed: DayList,
    before: DayList | None,
    holds: list[tuple[Mapping[str, Any], datetime, datetime]],
    start: datetime,
    end: datetime,
    scenes: Mapping[str, Any],
) -> DayList:
    """The client's settings of one entity for a while, laid on a date's list.

    While one lasts, nothing in the list sets that entity: the client's
    setting wins. At its end the entity goes back to what it would have been
    had it not been set: where the schedule has it then, from this date and
    the one before; with nothing there, as it was before the client set it.
    In a room whose scheduling is off then, a light, switch, fan or on/off
    helper goes off, as vacation mode's "everything off" has it, and anything
    else is left as it is (Nosson, 13 December 2026). The moment it goes back
    is fixed with the list (rule 8).
    """
    automations = list(listed.automations)
    cycle_steps = list(listed.cycle_steps)
    switches = list(listed.switches)
    earlier = [*(before.moments if before is not None else ()), *listed.moments]
    # Those that end at one moment go back together, as one entry of the list:
    # the 70 lights and shades of an "All off" took 12 minutes to come back one
    # by one, each with its own check (seen in the test house, 17 December 2026).
    backs: dict[datetime, tuple[list[str], dict[str, Any]]] = {}
    for hold, began, ends in holds:
        entity_id = hold["entity"]
        held = lambda item: began <= item.time < ends and _sets_entity(item, entity_id)  # noqa: E731
        automations = [_without_entity(a, entity_id) if held(a) else a for a in automations]
        cycle_steps = [_without_entity(a, entity_id) if held(a) else a for a in cycle_steps]
        if not start <= ends < end:
            continue
        room = hold["room"]
        if room in listed.rooms_off:
            action = {"state": "off"} if entity_id.split(".", 1)[0] in _SWITCHED_OFF else None
        else:
            ran = sorted((item for item in earlier if item.time < ends), key=lambda a: a.time)
            action = None
            try:
                state = latest_state([expand_scenes(item.rooms, scenes, fade=False) for item in ran])
            except ScheduleError:
                state = {}
            for body in state.values():
                found = (body.get("entities") or {}).get(entity_id) if isinstance(body, Mapping) else None
                if isinstance(found, Mapping) and found:
                    action = found
            if action is None:
                action = hold.get("before")
        if isinstance(action, Mapping) and action:
            ids, rooms = backs.setdefault(ends, ([], {}))
            ids.append(str(hold["id"]))
            rooms.setdefault(room, {"entities": {}})["entities"][entity_id] = dict(action)
    for ends, (ids, rooms) in backs.items():
        # Its identifier names every setting it ends: "hold#a+b+c".
        switches.append(
            ScheduledAutomation(
                "hold#" + "+".join(ids), "Back to the schedule", ends, 0, rooms, part_of="hold", merged=True
            )
        )
    return replace(
        listed,
        automations=tuple(automations),
        cycle_steps=tuple(sorted(cycle_steps, key=lambda a: a.time)),
        switches=tuple(sorted(switches, key=lambda a: a.time)),
    )


def _build_day_list(
    schedule: Mapping[str, Any],
    day: date,
    source: CalendarSource,
    tz: tzinfo,
    *,
    one_week: Mapping[str, Any] | None = None,
    simcha: bool = False,
    changes: Iterable[Any] = (),
    rooms_off: Collection[str] = (),
    house_rooms: Mapping[str, Collection[str]] | None = None,
    away: bool = True,
    room_night: Mapping[str, Any] | None = None,
) -> DayList:
    """Return the fixed list for ``day``, with away mode taken into account.

    While the house is away, the automations of the regular schedule are
    left out and, where a preset runs, the preset's are put in their place.
    Each moment at which away mode starts, ends or changes is added as a
    switch that brings the rooms to where they should then be.

    ``house_rooms`` holds, for each room of the house, the entities that are
    switched on and off. It is what "everything off" switches off. ``away``
    false gives the regular schedule whatever the away dates say.
    """
    changes = list(changes)
    regular = _base_list(
        schedule, day, source, tz,
        one_week=one_week, simcha=simcha, changes=changes, rooms_off=rooms_off,
        room_night=room_night,
    )
    if not away or not has_away(schedule, changes):
        return regular

    client = away_changes(schedule, changes)

    def mode(moment: datetime) -> Mode | None:
        return mode_at(schedule, client, moment, tz)

    bases: dict[tuple[str | None, date], DayList | None] = {(None, day): regular}

    def base(preset_id: str | None, of: date) -> DayList | None:
        """The whole list of the regular schedule or a preset for a date, if it can be fixed."""
        key = (preset_id, of)
        if key not in bases:
            try:
                if preset_id is None:
                    bases[key] = _base_list(
                        schedule, of, source, tz, changes=changes, rooms_off=rooms_off,
                        room_night=room_night,
                    )
                else:
                    bases[key] = _base_list(
                        preset_schedule(schedule, preset_id), of, source, tz,
                        one_week=one_week if of == day else None,
                        simcha=simcha and of == day,
                        changes=changes, rooms_off=rooms_off, lenient=True,
                        room_night=room_night,
                    )
            except _LIST_FAILS:
                bases[key] = None
        return bases[key]

    def kept(automation: ScheduledAutomation, of: Mode | None) -> ScheduledAutomation | None:
        """The automation as it runs in the mode at its own time, or None."""
        now = mode(automation.time)
        if now is None or now.run != ROOMS:
            # By what runs, not by the rooms that keep climate with it.
            same = (now.run if now is not None else None) == (of.run if of is not None else None)
            return automation if same else None
        if of is not None:
            return None  # only the regular schedule runs in the rooms that stay on
        rooms = {room: body for room, body in automation.rooms.items() if room in now.rooms}
        return replace(automation, rooms=rooms)

    def of_preset(automation: ScheduledAutomation, preset_id: str) -> ScheduledAutomation | None:
        found = kept(automation, Mode(preset_id))
        return None if found is None else replace(found, preset=preset_id)

    switches = switch_moments(schedule, client, day, tz)
    preset_ids = {
        found.run
        for found in (mode(rollover_at(day, schedule, tz)), *(after for _, after in switches))
        if found is not None and found.run not in (OFF, ROOMS)
    }

    automations = [a for a in (kept(a, None) for a in regular.automations) if a is not None]
    for preset_id in sorted(preset_ids):
        listed = base(preset_id, day)
        if listed is not None:
            automations += [
                a for a in (of_preset(a, preset_id) for a in listed.automations) if a is not None
            ]
    automations.sort(key=lambda a: a.time)

    cycle_steps = []
    for automation in automations:
        running = mode(automation.time)
        cycle_steps += [
            replace(step, preset=automation.preset)
            for step in _cycle_steps(automation)
            if mode(step.time) == running
        ]

    def state_at(preset_id: str | None, moment: datetime) -> dict[str, Any]:
        """Where a schedule has each room at a moment, from this date and the one before."""
        lists = [base(preset_id, of) for of in (day - timedelta(days=1), day)]
        ran = [
            item
            for listed in lists
            if listed is not None
            for item in listed.moments
            if item.time <= moment
        ]
        ran.sort(key=lambda a: a.time)
        try:
            return latest_state([item.rooms for item in ran])
        except ScheduleError:
            return {}

    def everything_off(but: Collection[str] = ()) -> dict[str, Any]:
        return {
            room: {
                "entities": {
                    # A shade, door or gate is closed; anything else is switched off.
                    entity_id: {"state": "closed" if entity_id.startswith("cover.") else "off"}
                    for entity_id in entities
                }
            }
            for room, entities in (house_rooms or {}).items()
            if room not in but and entities
        }

    made = []
    for moment, after in switches:
        if after is None:
            name, rooms = "Away mode ends", state_at(None, moment)
        elif after.run == OFF:
            name, rooms = "Away mode starts", everything_off()
        elif after.run == ROOMS:
            staying = state_at(None, moment)
            rooms = {
                **everything_off(but=after.rooms),
                **{room: body for room, body in staying.items() if room in after.rooms},
            }
            name = "Away mode starts"
        else:
            # The rooms the preset sets nothing in have no schedule while it runs: they are
            # switched off as in "everything off" (Nosson, 21 December 2026). The others go
            # straight to where the preset has them.
            name = "Away mode starts"
            rooms = {
                **everything_off(but=preset_set_rooms(schedule, after.run)),
                **state_at(after.run, moment),
            }
        if rooms:
            made.append(
                ScheduledAutomation(
                    f"away#{moment.isoformat()}", name, moment, 0, rooms,
                    part_of="away", merged=True,
                )
            )

    return replace(
        regular,
        automations=tuple(automations),
        cycle_steps=tuple(sorted(cycle_steps, key=lambda a: a.time)),
        switches=tuple(made),
    )


# What can stop a date's list from being fixed.
_LIST_FAILS = (
    ScheduleError,
    PastRolloverError,
    ZmanUnavailableError,
    UnresolvedDayError,
    CalendarDataError,
)


def _base_list(
    schedule: Mapping[str, Any],
    day: date,
    source: CalendarSource,
    tz: tzinfo,
    *,
    one_week: Mapping[str, Any] | None = None,
    simcha: bool = False,
    changes: Iterable[Any] = (),
    rooms_off: Collection[str] = (),
    lenient: bool = False,
    room_night: Mapping[str, Any] | None = None,
) -> DayList:
    """Return the fixed list of one schedule for ``day``, away mode aside.

    ``lenient`` is for a preset: a day it does not have runs nothing.

    ``one_week`` is a one-week Shabbos switch for this week, and ``simcha``
    says whether simcha mode is on for this date. ``changes`` holds the
    client's temporary changes and ``rooms_off`` the rooms whose own switch
    is off; both are stored in the house. The changes that apply to this
    date are laid on top of the schedule. Where two touch the same thing,
    the one made later wins.
    """
    check_schedule(schedule)
    settings = schedule["settings"]
    rollover = settings.get("day_rollover", "04:00")

    table = table_for(settings.get("yom_tov_days"), settings.get("purim"))
    resolved = resolve_schedule_day(
        schedule,
        day,
        source,
        lenient,
        as_sunday=runs_as_sunday(changes, day),
        as_hagadol=runs_as_hagadol(changes, day),
    )
    entry = _day_entry(schedule, resolved.day_id, lenient)
    if resolved.sunday_morning:
        entry = _with_sunday_morning(entry, schedule["days"].get(SUNDAY))
    if entry.get("enabled") is False:
        # A day that is switched off runs none of its own automations. A
        # combination day that is off never gets here: the date is then
        # its other day. Running-alongside automations still run.
        entry = {**entry, "automations": []}

    active = active_changes(changes, day, resolved.day_id)
    # The meals the family is out for on this date.
    meals_out = [change["meal"] for change in active if change["kind"] == MEAL_OUT]
    skipped: list[tuple[str, str]] = []
    used: set[str] = set()
    week_changes = [change for change in active if change["kind"] == SHABBOS]
    simcha_changes = [change for change in active if change["kind"] == SIMCHA]
    party_changes = [change for change in active if change["kind"] == DAY_PARTY]
    time_changes = [change for change in active if change["kind"] == TIME]
    room_changes = [change for change in active if change["kind"] == ROOM]
    day_start = datetime.combine(day, _clock(rollover), tz)

    rules = settings.get("early_shabbos_rules", ())
    if resolved.occasion in table.yom_tov:
        # There is no early Shabbos on a Friday that is itself Yom Tov:
        # neither the rules nor the client's one-week switch apply.
        rules = ()
        one_week = None
        week_changes = []
    # Below, the rules are skipped but the client's one-week early switch
    # still applies.
    elif resolved.occasion in table.friday_before_yom_tov:
        # The Shabbos that follows is Yom Tov, and early Shabbos never
        # applies to Yom Tov.
        rules = ()
    elif resolved.occasion in CHOL_HAMOED and not settings.get(
        "early_shabbos_on_chol_hamoed", False
    ):
        # A regular Shabbos on Chol Hamoed, unless the house chose early.
        rules = ()
    shabbos_start = None
    # The client's latest Shabbos change for this date, where it can be used.
    for change in reversed(week_changes):
        asked = (
            {"kind": "late"}
            if change["week"] == "late"
            else {"kind": "early", "start": change["start"]}
        )
        try:
            shabbos_start = resolve_shabbos_start(day, source, tz, rules, one_week=asked)
        except _CHANGE_FAILS as error:
            skipped.append((change["id"], str(error)))
            continue
        break
    else:
        shabbos_start = resolve_shabbos_start(day, source, tz, rules, one_week=one_week)

    def changed_time(automation_id: str, when: datetime, allow: bool) -> datetime:
        """The automation's time after the client's latest usable time change."""
        for change in reversed(time_changes):
            if change["automation"] != automation_id:
                continue
            used.add(change["id"])
            try:
                if "time" in change:
                    asked = fix(change["time"], allow)
                else:
                    asked = when + timedelta(minutes=change["shift_minutes"])
                    check_rollover(asked, day, tz, rollover, allow)
                if asked < day_start:
                    raise ScheduleError("The time is before this day begins")
            except _CHANGE_FAILS as error:
                skipped.append((change["id"], str(error) or type(error).__name__))
                continue
            return asked
        return when

    def moved_line(
        line_id: str, when: datetime, fits: Callable[[datetime], bool]
    ) -> tuple[datetime, datetime | None]:
        """A room's own line after the client's latest usable time change to that line.

        A room's own Night, Morning or other time is a line of its own in
        the client's view, and its time is changed by itself: the house's
        automation and the other rooms' lines keep theirs. The second
        value is the time it had, where it was moved.
        """
        for change in reversed(time_changes):
            if change["automation"] != line_id:
                continue
            used.add(change["id"])
            try:
                if "time" in change:
                    asked = fix(change["time"], True)
                else:
                    asked = when + timedelta(minutes=change["shift_minutes"])
                if not fits(asked):
                    raise ScheduleError("The time does not fit this room on this day")
            except _CHANGE_FAILS as error:
                skipped.append((change["id"], str(error) or type(error).__name__))
                continue
            return (asked, when) if asked != when else (when, None)
        return when, None

    # The automations that set the Meal-Away rooms for the meals the family
    # is out for, and those rooms. Worked out once the date's automations
    # are known, just below.
    carriers: set[str] = set()
    away_rooms: dict[str, Any] = {}

    def out_for_meal(automation: Mapping[str, Any], alongside: bool = False) -> Mapping[str, Any]:
        """The automation's rooms, with those set differently when out for a meal."""
        rooms = automation.get("rooms", {})
        if not meals_out:
            return rooms
        # Settings made on the automation itself, as before the house's list.
        when_out = automation.get("when_out")
        if isinstance(when_out, Mapping):
            for meal in meals_out:
                if isinstance(when_out.get(meal), Mapping):
                    rooms = {**rooms, **when_out[meal]}
        if not alongside and automation.get("id") in carriers:
            rooms = {**rooms, **away_rooms}
        return rooms

    def changed_rooms(automation_id: str, rooms: Mapping[str, Any]) -> Mapping[str, Any]:
        """The automation's rooms with the client's room changes laid on top."""
        for change in room_changes:
            if change["automation"] != automation_id:
                continue
            used.add(change["id"])
            try:
                rooms = _with_room_change(rooms, change, schedule_scenes(schedule))
            except _CHANGE_FAILS as error:
                skipped.append((change["id"], str(error)))
        return rooms

    def runs(spec: Any) -> bool:
        """Whether the automation runs on this date. A date range can say no."""
        return not isinstance(spec, Mapping) or runs_on(spec, day, source, tz)

    def fix(spec: Any, allow_past_rollover: bool) -> datetime:
        if not isinstance(spec, Mapping):
            raise ScheduleError(f"{resolved.day_id}: an automation has no time")
        when = resolve_time(spec, day, source, tz, shabbos_start, rollover)
        check_rollover(when, day, tz, rollover, allow_past_rollover)
        return when

    automations: list[ScheduledAutomation] = []
    night_usual: datetime | None = None
    night_set: datetime | None = None
    morning_set: datetime | None = None
    room_times: Any = None
    night_rooms: dict[str, datetime] = {}
    morning_usual: datetime | None = None
    morning_times: Any = None
    morning_rooms: dict[str, datetime] = {}
    # The rooms' own times on every other automation, by the automation.
    own_times: dict[str, Mapping[str, Any]] = {}
    simcha_at: datetime | None = None
    simcha_rooms: set[str] = set()
    seen: set[str] = set()
    day_allows = bool(entry.get("allow_past_rollover"))

    if meals_out:
        away_rooms = meal_away_rooms(settings, entry)
        if away_rooms:
            running = {
                a.get("id")
                for a in entry.get("automations", ())
                if isinstance(a, Mapping) and a.get("enabled") is not False and runs(a.get("time"))
            }
            for meal in meals_out:
                carriers.update(meal_carriers(resolved.day_id, meal, running))

    for automation in entry.get("automations", ()):
        automation_id = automation.get("id")
        if not automation_id or automation_id in seen:
            raise ScheduleError(
                f"{resolved.day_id}: automation identifier {automation_id!r} is "
                "missing or used twice"
            )
        seen.add(automation_id)
        # Switched off in the form: it is kept in the schedule and does not run.
        if automation.get("enabled") is False:
            continue
        if not runs(automation.get("time")):
            continue
        allow = day_allows or bool(automation.get("allow_past_rollover"))
        scheduled = fix(automation.get("time"), allow)
        when = changed_time(automation_id, scheduled, allow)
        rooms_scheduled = out_for_meal(automation)
        rooms_now = changed_rooms(automation_id, rooms_scheduled)

        if automation_id == MORNING:
            morning_usual = when
            morning_set = scheduled
            morning_times = automation.get("room_times")
            # On a Selichos morning the rooms chosen for it have Morning earlier.
            if is_selichos_morning(source, day, settings.get("selichos", {})):
                morning_times = selichos_room_times(settings.get("selichos"), morning_times)
        if automation_id == NIGHT:
            night_usual = when
            night_set = scheduled
            room_times = automation.get("room_times")
        if automation_id not in (MORNING, NIGHT) and isinstance(
            automation.get("room_times"), Mapping
        ):
            own_times[automation_id] = automation["room_times"]
        if automation_id == NIGHT and (simcha or simcha_changes):
            simcha_set = settings.get("simcha") or {}
            night_time = simcha_set.get("night_time")
            # The time the client entered when turning it on; the latest one made wins.
            asked = next(
                (c["at"] for c in reversed(simcha_changes) if isinstance(c.get("at"), str)), None
            )

            def simcha_when() -> datetime:
                if asked is not None:
                    late = _clock_on(day, asked, day_start, tz)
                    # A night party can run past the day rollover (Nosson, 16
                    # December 2026). A morning clock time that would not be
                    # later than Night is the morning after it, and it has to
                    # come before that date's own Morning, so that a party
                    # room's Night never runs once Morning has set the room.
                    # The moment is still fixed in this day's list (rule 8).
                    if late <= when and _clock(asked).hour < 12:
                        late += timedelta(days=1)
                        morning = _morning_after(schedule, day, source, tz, rollover)
                        if morning is not None and late >= morning:
                            raise ScheduleError(
                                f"{day}: the night party's time is not before the next Morning"
                            )
                        return late
                    check_rollover(late, day, tz, rollover, allow)
                    return late
                if night_time is None:
                    raise ScheduleError("The schedule has no simcha time")
                return fix(night_time, allow)

            late: datetime | None = None
            if simcha:
                if night_time is None:
                    raise ScheduleError("Simcha mode is on but the schedule has no simcha time")
                late = fix(night_time, allow)
            else:
                # Asked for by the client: where it cannot be done, Night
                # keeps its time.
                try:
                    late = simcha_when()
                except _CHANGE_FAILS as error:
                    skipped.extend((change["id"], str(error)) for change in simcha_changes)
                used.update(change["id"] for change in simcha_changes)
            if late is not None:
                # Only the simcha rooms the schedule names are late, and the
                # house's Night keeps its time. A schedule that names none,
                # as one made before simcha rooms, has no late rooms.
                rooms = simcha_set.get("rooms")
                simcha_at = late
                simcha_rooms = (
                    {room for room in rooms if isinstance(room, str)}
                    if isinstance(rooms, list)
                    else set()
                )

        automations.append(
            ScheduledAutomation(
                automation_id,
                automation.get("name", automation_id),
                when,
                automation.get("fade_seconds", 0),
                rooms_now,
                usual=scheduled if scheduled != when else None,
                usual_rooms=rooms_scheduled if rooms_now != rooms_scheduled else None,
            )
        )

    set_up = {a.get("id"): a for a in schedule.get("alongside", ())}
    for applies in alongside_for(day, source, settings.get("selichos", {})):
        automation = set_up.get(applies.id)
        if automation is None or automation.get("enabled") is False:
            continue  # the house has not set this one up, or it is switched off
        if applies.time_key is None:
            spec = automation.get("time")
        else:
            spec = (automation.get("times") or {}).get(applies.time_key)
        if not runs(spec):
            continue
        allow = bool(automation.get("allow_past_rollover"))
        scheduled = fix(spec, allow)
        when = changed_time(applies.id, scheduled, allow)
        rooms_scheduled = out_for_meal(automation, alongside=True)
        rooms_now = changed_rooms(applies.id, rooms_scheduled)
        if isinstance(automation.get("room_times"), Mapping):
            own_times[applies.id] = automation["room_times"]
        automations.append(
            ScheduledAutomation(
                applies.id,
                automation.get("name", applies.id),
                when,
                automation.get("fade_seconds", 0),
                rooms_now,
                alongside=True,
                usual=scheduled if scheduled != when else None,
                usual_rooms=rooms_scheduled if rooms_now != rooms_scheduled else None,
            )
        )

    # Repeating automations Nosson made in the form: on the dates their rule
    # falls on, never on Shabbos or Yom Tov, nor from candle lighting on the
    # day before one.
    holy_from: datetime | None = None
    holy_checked = False
    for automation in schedule.get("alongside", ()):
        if not is_repeating(automation) or automation.get("enabled") is False:
            continue
        automation_id = automation.get("id")
        if (
            not isinstance(automation_id, str)
            or not automation_id.startswith(REPEAT_PREFIX)
            or not repeats_on(automation["repeat"], day)
        ):
            continue
        if is_holy(schedule, day, source):
            continue
        spec = automation.get("time")
        if not runs(spec):
            continue
        allow = bool(automation.get("allow_past_rollover"))
        scheduled = fix(spec, allow)
        if not holy_checked:
            holy_checked = True
            if is_holy(schedule, day + timedelta(days=1), source):
                holy_from = shabbos_start if day.weekday() == FRI_WEEKDAY else None
                holy_from = holy_from or source.zman(day, "candle_lighting") or day_start
        when = changed_time(automation_id, scheduled, allow)
        if holy_from is not None and (scheduled >= holy_from or when >= holy_from):
            continue
        rooms_scheduled = out_for_meal(automation, alongside=True)
        rooms_now = changed_rooms(automation_id, rooms_scheduled)
        if isinstance(automation.get("room_times"), Mapping):
            own_times[automation_id] = automation["room_times"]
        automations.append(
            ScheduledAutomation(
                automation_id,
                automation.get("name", automation_id),
                when,
                automation.get("fade_seconds", 0),
                rooms_now,
                alongside=True,
                usual=scheduled if scheduled != when else None,
                usual_rooms=rooms_scheduled if rooms_now != rooms_scheduled else None,
            )
        )

    # A room the client gave a time of its own runs this automation then.
    # It is fixed in the day's list like any other moment.
    for change in room_changes:
        if "at" not in change or change.get("suspend"):
            continue
        found = next(
            (a for a in automations if a.id == change["automation"] and a.part_of is None), None
        )
        room = change["room"]
        if found is None or room not in found.rooms:
            continue
        try:
            moved = _clock_on(day, change["at"], day_start, tz)
            check_rollover(moved, day, tz, rollover, day_allows)
        except _CHANGE_FAILS as error:
            skipped.append((change["id"], str(error)))
            continue
        automations = [
            replace(a, rooms={r: b for r, b in a.rooms.items() if r != room}) if a is found else a
            for a in automations
        ]
        automations.append(
            ScheduledAutomation(
                f"{found.id}{ROOM_TIME}{room}", found.name, moved, found.fade_seconds,
                {room: found.rooms[room]}, part_of=found.id, alongside=found.alongside,
            )
        )

    # A room the schedule gives a time of its own on an automation runs it
    # then. The client's time for the room, just above, comes first.
    if own_times:
        automations = _with_own_times(automations, own_times, day, day_start, tz, moved_line)

    # A change that names an automation this date does not have is skipped.
    # One to a room's own line is looked at once those lines are made, below.
    for change in (*time_changes, *room_changes, *simcha_changes):
        if change["id"] not in used and "#" not in str(change.get("automation", "")):
            skipped.append((change["id"], "This day has no such automation"))

    if party_changes:
        # The latest one made gives the time.
        asked_party = party_changes[-1]["at"]
        party = (settings.get("day_party") or {}).get("rooms")
        try:
            party_at = _clock_on(day, asked_party, day_start, tz)
            check_rollover(party_at, day, tz, rollover, day_allows)
            if not any(a.id == AFTER_DAY_SEUDA and not a.alongside for a in automations):
                raise ScheduleError("This day has no such automation")
            automations = _with_party_rooms(
                automations, party_at,
                {room for room in party if isinstance(room, str)} if isinstance(party, list) else set(),
            )
        except _CHANGE_FAILS as error:
            skipped.extend((change["id"], str(error)) for change in party_changes)
    late_rooms: set[str] = set()
    if simcha_at is not None:
        automations, late_rooms = _with_simcha_rooms(automations, simcha_at, simcha_rooms)
    if night_usual is not None and (room_night or room_times):
        # Simcha wins: a room that is late for the simcha has no other time that night.
        automations, night_rooms = _with_room_nights(
            automations,
            {room: how for room, how in (room_night or {}).items() if room not in late_rooms},
            night_usual, day, day_start, tz,
            {
                room: how
                for room, how in (room_times if isinstance(room_times, Mapping) else {}).items()
                if room not in late_rooms
            },
            night_set, moved_line,
        )
    if morning_usual is not None and isinstance(morning_times, Mapping) and morning_times:
        automations, morning_rooms = _with_room_mornings(
            automations, morning_times, day, day_start, tz, night_usual, morning_set, moved_line
        )
    for change in time_changes:
        if change["id"] not in used and "#" in str(change.get("automation", "")):
            skipped.append((change["id"], "This day has no such automation"))
    automations.sort(key=lambda a: a.time)
    automations = _cycles_win(automations)
    stay_on = stay_on_minutes(settings)
    if stay_on:
        automations = _lights_stay_on(automations, stay_on, schedule_scenes(schedule))
    cycle_steps = [step for automation in automations for step in _cycle_steps(automation)]
    return DayList(
        day,
        resolved,
        shabbos_start,
        tuple(automations),
        rooms_off_for(active, rooms_off),
        tuple(skipped),
        tuple(sorted(cycle_steps, key=lambda a: a.time)),
        night_usual=night_usual,
        night_rooms=night_rooms,
        morning_usual=morning_usual,
        morning_rooms=morning_rooms,
    )


ROOM_TIME = "#room:"


def _with_own_times(
    automations: list[ScheduledAutomation],
    own_times: Mapping[str, Mapping[str, Any]],
    day: date,
    day_start: datetime,
    tz: tzinfo,
    moved: Callable[..., tuple[datetime, datetime | None]] | None = None,
) -> list[ScheduledAutomation]:
    """Move an automation in each room the schedule gives a time of its own.

    This is every automation but Night and Morning, which have rules of
    their own. What the automation has for the room runs at the room's
    time, and the automation no longer runs in that room. Nothing else
    changes: every other automation sets the room at its own time.

    The room's time is so many minutes from the automation as it runs that
    date, or a clock time. It has to fall after the day's start and before
    the day starts over. A time that does not fit, or a room the
    automation sets nothing in, is ignored: the room runs with the house.
    """
    day_end = datetime.combine(day + timedelta(days=1), day_start.timetz().replace(tzinfo=None), tz)
    for automation_id in sorted(own_times):
        for room in sorted(r for r in own_times[automation_id] if isinstance(r, str)):
            found = next(
                (a for a in automations if a.id == automation_id and a.part_of is None), None
            )
            if found is None or room not in found.rooms:
                continue
            how = own_times[automation_id][room]
            try:
                check_room_time(how)
            except ScheduleError:
                continue
            if "minutes" in how:
                # Counted from the automation's time as the schedule has it:
                # the room's line does not move with a change to the house's.
                moment = (found.usual or found.time) + timedelta(minutes=how["minutes"])
            else:
                moment = _clock_on(day, how["at"], day_start, tz)
            if not day_start < moment < day_end or moment == found.time:
                continue
            was = None
            if moved is not None:
                at = found.time
                moment, was = moved(
                    f"{found.id}{ROOM_TIME}{room}", moment,
                    lambda m: day_start < m < day_end and m != at,
                )
            automations = [
                replace(a, rooms={r: b for r, b in a.rooms.items() if r != room})
                if a is found
                else a
                for a in automations
            ]
            automations.append(
                ScheduledAutomation(
                    f"{found.id}{ROOM_TIME}{room}", found.name, moment, found.fade_seconds,
                    {room: found.rooms[room]}, part_of=found.id, alongside=found.alongside,
                    usual=was,
                )
            )
    return automations


AFTER_DAY_SEUDA = "after_day_seuda"
PARTY_AFTER = "after_day_seuda#party"


def _with_party_rooms(
    automations: list[ScheduledAutomation], party_at: datetime, party_rooms: Collection[str]
) -> list[ScheduledAutomation]:
    """Move After day seuda in the day party rooms to the party time.

    The house's After day seuda keeps its time and leaves those rooms as
    they are. What it has for them runs at the party time. A room that
    another automation sets in between is not set again at the party
    time: that automation has already taken it further. A party time that
    is not later than After day seuda changes nothing.
    """
    after = next((a for a in automations if a.id == AFTER_DAY_SEUDA and not a.alongside), None)
    if after is None or party_at <= after.time:
        return automations
    held = {room: body for room, body in after.rooms.items() if room in party_rooms}
    if not held:
        return automations
    rest = {room: body for room, body in after.rooms.items() if room not in held}
    late = {
        room: body
        for room, body in held.items()
        if not any(
            room in a.rooms and after.time < a.time <= party_at for a in automations if a is not after
        )
    }
    automations = [replace(a, rooms=rest) if a is after else a for a in automations]
    if late:
        automations.append(
            ScheduledAutomation(
                PARTY_AFTER, "After day seuda, party rooms", party_at, after.fade_seconds, late,
                part_of=AFTER_DAY_SEUDA,
            )
        )
    return automations


SIMCHA_NIGHT = "night#simcha"


def _with_simcha_rooms(
    automations: list[ScheduledAutomation], simcha_at: datetime, simcha_rooms: Collection[str]
) -> tuple[list[ScheduledAutomation], set[str]]:
    """Move the Night of the simcha rooms to the simcha time. Also the rooms it moved.

    The house's Night keeps its time and leaves those rooms as they are.
    What Night has for them runs at the simcha time. A simcha time that
    is not later than Night changes nothing: simcha only makes Night later.
    """
    night = next((a for a in automations if a.id == NIGHT and not a.alongside), None)
    if night is None or simcha_at <= night.time:
        return automations, set()
    late = {room: body for room, body in night.rooms.items() if room in simcha_rooms}
    if not late:
        return automations, set()
    rest = {room: body for room, body in night.rooms.items() if room not in late}
    automations = [replace(a, rooms=rest) if a is night else a for a in automations]
    automations.append(
        ScheduledAutomation(
            SIMCHA_NIGHT, "Night, simcha rooms", simcha_at, night.fade_seconds, late, part_of=NIGHT,
        )
    )
    return automations, set(late)


ROOM_NIGHT = "night#own:"
ROOM_NIGHT_MODES = ("child", "adult")
_ROOM_NIGHT_WORDS = "A room's own Night is so many minutes from the house's Night, or a clock time"


def check_room_night(how: Any) -> None:
    """Refuse a room's own Night setting the engine does not understand.

    ``mode`` is "child", earlier than the house's Night, or "adult", later.
    With no mode it is a child's.
    """
    if not isinstance(how, Mapping) or not set(how) <= {"mode", "minutes", "at"}:
        raise ScheduleError(_ROOM_NIGHT_WORDS)
    if how.get("mode", "child") not in ROOM_NIGHT_MODES:
        raise ScheduleError("A room's own Night is a child's, earlier, or an adult's, later")
    if ("minutes" in how) == ("at" in how):
        raise ScheduleError(_ROOM_NIGHT_WORDS)
    if "minutes" in how:
        minutes = how["minutes"]
        if isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= minutes <= 720:
            raise ScheduleError("A room's own Night is between 1 minute and 12 hours away")
    else:
        if not isinstance(how["at"], str):
            raise ScheduleError("A room's own Night clock time is not understood")
        try:
            _clock(how["at"])
        except ValueError:
            raise ScheduleError("A room's own Night clock time is not understood") from None


def check_room_time(how: Any) -> None:
    """Refuse a room's Night time in a schedule that the engine does not understand.

    It is ``{"minutes": n}``, so many minutes after the house's Night or,
    below zero, before it; or ``{"at": "HH:MM"}``, a clock time.
    """
    words = "A room's Night time is so many minutes before or after Night, or a clock time"
    if not isinstance(how, Mapping) or len(how) != 1:
        raise ScheduleError(words)
    if "minutes" in how:
        minutes = how["minutes"]
        if isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= abs(minutes) <= 720:
            raise ScheduleError("A room's Night time is between 1 minute and 12 hours from Night")
    elif "at" in how and isinstance(how["at"], str):
        try:
            _clock(how["at"])
        except ValueError:
            raise ScheduleError("A room's Night clock time is not understood") from None
    else:
        raise ScheduleError(words)


def _morning_after(
    schedule: Mapping[str, Any], day: date, source: CalendarSource, tz: tzinfo, rollover: str
) -> datetime | None:
    """When Morning runs on the date after ``day``, as the schedule has it; None where it has none.

    For the limit of a night party that runs past the day rollover. Only the
    schedule's own Morning is read: a change of the client's to that Morning,
    or a room's own Morning time, is not counted.
    """
    following = day + timedelta(days=1)
    try:
        entry = _day_entry(schedule, resolve_schedule_day(schedule, following, source).day_id, True)
        for automation in (entry or {}).get("automations", ()):
            if (
                isinstance(automation, Mapping)
                and automation.get("id") == MORNING
                and automation.get("enabled") is not False
                and isinstance(automation.get("time"), Mapping)
            ):
                return resolve_time(automation["time"], following, source, tz, None, rollover)
    except Exception:  # noqa: BLE001 - where it cannot be told there is no limit from it
        return None
    return None


def _clock_on(day: date, at: str, day_start: datetime, tz: tzinfo) -> datetime:
    """A clock time in the schedule's ``day``: one before the day's start is after midnight."""
    moment = datetime.combine(day, _clock(at), tz)
    return moment + timedelta(days=1) if moment < day_start else moment


def room_night_time(
    how: Any,
    night_usual: datetime,
    day: date,
    day_start: datetime,
    tz: tzinfo,
    night: datetime | None = None,
    room_time: Any = None,
    counted: datetime | None = None,
) -> tuple[datetime | None, datetime | None]:
    """When a room has its own Night on ``day``, and the time the schedule gives the room.

    The first is None where the room runs with the house. The second is
    None where the schedule gives the room no time of its own.

    The schedule may give the room a time (``room_time``): so many minutes
    from the Night's usual time, or a clock time. The client's child or
    adult night mode (``how``) is counted from that time, or from the
    Night's usual time where the room has none; its clock time is that
    clock time whatever the schedule says.

    A time before the Night's usual time has to fall after the day's
    start. A later one has to fall after the Night as it runs that date
    (``night``, later than usual on a simcha night) and before the day
    starts over. A child's clock time has to be earlier than Night and an
    adult's later. A time that does not fit is dropped: the client's
    first, leaving the schedule's, and then the room runs with the house.

    Minutes are counted from ``counted``, the Night's time as the schedule
    has it, where the client moved the house's Night for that date: a
    room's own Night does not move with it.
    """
    counted = counted or night_usual
    night_runs = max(night_usual, night or night_usual)
    day_end = datetime.combine(day + timedelta(days=1), day_start.timetz().replace(tzinfo=None), tz)

    def fits(moment: datetime) -> bool:
        return day_start < moment < night_usual or night_runs < moment < day_end

    base: datetime | None = None
    try:
        check_room_time(room_time)
    except ScheduleError:
        pass
    else:
        if "minutes" in room_time:
            base = counted + timedelta(minutes=room_time["minutes"])
        else:
            base = _clock_on(day, room_time["at"], day_start, tz)
        if not fits(base):
            base = None

    moment = base
    try:
        check_room_night(how)
    except ScheduleError:
        pass
    else:
        adult = how.get("mode") == "adult"
        if "minutes" in how:
            step = timedelta(minutes=how["minutes"])
            asked = (base or counted) + (step if adult else -step)
            if fits(asked):
                moment = asked
        else:
            asked = _clock_on(day, how["at"], day_start, tz)
            if fits(asked) and (asked > night_runs) == adult:
                moment = asked
    return moment, base


def _with_room_nights(
    automations: list[ScheduledAutomation],
    room_night: Mapping[str, Any],
    night_usual: datetime,
    day: date,
    day_start: datetime,
    tz: tzinfo,
    room_times: Mapping[str, Any] | None = None,
    counted: datetime | None = None,
    moved: Callable[..., tuple[datetime, datetime | None]] | None = None,
) -> tuple[list[ScheduledAutomation], dict[str, datetime]]:
    """Give each room that has one its own Night. Also the times the schedule gives rooms.

    The room's Night settings run at its own time, and the house's Night
    no longer runs in that room. Where its own Night is earlier: from then
    until the house's, automations skip the room, so it stays as its own
    Night left it. Where it is later: the house's Night leaves the room as
    it is, and its own Night runs afterwards.
    """
    room_times = room_times or {}
    bases: dict[str, datetime] = {}
    night = next((a for a in automations if a.id == NIGHT and not a.alongside), None)
    if night is None:
        return automations, bases
    for room in sorted({*room_night, *room_times}):
        how = room_night.get(room)
        body = night.rooms.get(room)
        if body is None:
            continue
        moment, base = room_night_time(
            how, night_usual, day, day_start, tz, night.time, room_times.get(room), counted
        )
        if base is not None:
            bases[room] = base
        if moment is None:
            continue
        own, was = moment, None
        if moved is not None:
            day_end = datetime.combine(
                day + timedelta(days=1), day_start.timetz().replace(tzinfo=None), tz
            )
            at = night.time
            moment, was = moved(
                f"{ROOM_NIGHT}{room}", moment, lambda m: day_start < m < day_end and m != at
            )
        later = moment > night.time
        automations = [
            replace(a, rooms={r: b for r, b in a.rooms.items() if r != room})
            if room in a.rooms and (a is night if later else moment <= a.time <= night.time)
            else a
            for a in automations
        ]
        night = next(a for a in automations if a.id == NIGHT and not a.alongside)
        if own == base:
            name = "Night, the room's own time"
        else:
            name = "Night, adult's room" if how.get("mode") == "adult" else "Night, child's room"
        automations.append(
            ScheduledAutomation(
                f"{ROOM_NIGHT}{room}", name, moment, night.fade_seconds, {room: body}, part_of=NIGHT,
                usual=was,
            )
        )
    return automations, bases


ROOM_MORNING = "morning#own:"


def room_morning_time(
    room_time: Any,
    morning: datetime,
    day: date,
    day_start: datetime,
    tz: tzinfo,
    night: datetime | None = None,
    counted: datetime | None = None,
) -> datetime | None:
    """When a room has its own Morning on ``day``, or None where it runs with the house.

    The schedule gives the room a time: so many minutes from Morning, or a
    clock time. It has to fall after the day's start and before Night
    (before the day starts over, on a date with no Night). A time that
    does not fit, or one that is Morning's own, is dropped.
    """
    try:
        check_room_time(room_time)
    except ScheduleError:
        return None
    if "minutes" in room_time:
        moment = (counted or morning) + timedelta(minutes=room_time["minutes"])
    else:
        moment = _clock_on(day, room_time["at"], day_start, tz)
    end = night
    if end is None or end <= morning:
        end = datetime.combine(day + timedelta(days=1), day_start.timetz().replace(tzinfo=None), tz)
    if not day_start < moment < end or moment == morning:
        return None
    return moment


def _with_room_mornings(
    automations: list[ScheduledAutomation],
    room_times: Mapping[str, Any],
    day: date,
    day_start: datetime,
    tz: tzinfo,
    night: datetime | None = None,
    counted: datetime | None = None,
    moved: Callable[..., tuple[datetime, datetime | None]] | None = None,
) -> tuple[list[ScheduledAutomation], dict[str, datetime]]:
    """Give each room that has one its own Morning. Also each such room's time.

    The room's Morning settings run at its own time, and the house's
    Morning no longer runs in that room. Where its own Morning is later:
    from the house's Morning until then, automations skip the room, so it
    stays as the night left it. Where it is earlier, nothing else changes.

    A room Morning sets nothing in still has its time returned: its
    climate goes by it.
    """
    times: dict[str, datetime] = {}
    morning = next((a for a in automations if a.id == MORNING and not a.alongside), None)
    if morning is None:
        return automations, times
    for room in sorted(room for room in room_times if isinstance(room, str)):
        moment = room_morning_time(
            room_times[room], morning.time, day, day_start, tz, night, counted
        )
        if moment is None:
            continue
        was = None
        if moved is not None:
            end = night
            if end is None or end <= morning.time:
                end = datetime.combine(
                    day + timedelta(days=1), day_start.timetz().replace(tzinfo=None), tz
                )
            at = morning.time
            moment, was = moved(
                f"{ROOM_MORNING}{room}", moment,
                lambda m, end=end: day_start < m < end and m != at,
            )
        times[room] = moment
        body = morning.rooms.get(room)
        if body is None:
            continue
        automations = [
            replace(a, rooms={r: b for r, b in a.rooms.items() if r != room})
            if room in a.rooms and (a is morning or morning.time <= a.time <= moment)
            else a
            for a in automations
        ]
        morning = next(a for a in automations if a.id == MORNING and not a.alongside)
        automations.append(
            ScheduledAutomation(
                f"{ROOM_MORNING}{room}", "Morning, the room's own time", moment,
                morning.fade_seconds, {room: body}, part_of=MORNING, usual=was,
            )
        )
    return automations, times
