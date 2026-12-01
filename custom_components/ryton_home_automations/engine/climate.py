"""Climate: the rule in force, by the outdoor temperature, the time and the date.

A climate device is not set by any automation. The schedule holds a list of
rules, in order, and the first whose conditions are all met is in force. The
house keeps each climate device at what that rule says.

Nothing here talks to Home Assistant. Every zman is read from the calendar
source for the date in question (rule 5).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from .actions import _entity_calls
from .calendar_source import ZMAN_KEYS, CalendarSource
from .time_resolver import (
    ScheduleError,
    ZmanUnavailableError,
    _in_date_range,
    _resolve_simple,
)

# The kinds of entity that start in Climate. Any entity can be moved either way.
STARTS_IN_CLIMATE = frozenset({"climate", "humidifier", "fan"})

# How long the outdoor temperature must stay in a new rule's band, in minutes.
SETTLE_MINUTES = 15
LONGEST_SETTLE_MINUTES = 240
# With no reading for this long, the backup rules run.
NO_READING = timedelta(minutes=30)
# A change by hand always holds for at least this many hours.
SHORTEST_PAUSE_HOURS = 1
LONGEST_PAUSE_HOURS = 168

ALL_DAYS = "all"
HOLY_DAYS = "shabbos"  # Shabbos and Yom Tov, from when it comes in to havdalah
OTHER_DAYS = "other"
_DAYS = (ALL_DAYS, HOLY_DAYS, OTHER_DAYS)

_RULE_ID = re.compile(r"^[a-z0-9_]{1,60}$")
_ENTITY_ID = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")


@dataclass(frozen=True)
class Rule:
    """One climate rule."""

    id: str
    name: str
    # Outdoors at or above ``low`` and below ``high``. None leaves that end open.
    low: float | None
    high: float | None
    # The time of day: from one time to another, as time specifications.
    start: Mapping[str, Any] | None
    end: Mapping[str, Any] | None
    # The time of year: month and day, both included.
    first: str | None
    last: str | None
    days: str
    # What each device is set to. A device not listed is left as is.
    entities: Mapping[str, Any]

    @property
    def has_band(self) -> bool:
        return self.low is not None or self.high is not None


@dataclass(frozen=True)
class Climate:
    """A house's climate setup, with the rules of the schedule that is running."""

    # The sensor or weather service the outdoor temperature is read from.
    outdoor: str | None
    settle: timedelta
    # Each entity moved into Climate, with its hours after a change by hand.
    devices: Mapping[str, float]
    # The entities moved out of Climate.
    regular: frozenset[str]
    rules: tuple[Rule, ...]
    backup: tuple[Rule, ...]

    def is_device(self, entity_id: str) -> bool:
        """Whether an entity is a climate device and not a regular one."""
        if entity_id in self.devices:
            return True
        if entity_id in self.regular:
            return False
        return entity_id.split(".", 1)[0] in STARTS_IN_CLIMATE

    def pause(self, entity_id: str) -> timedelta:
        """How long a change by hand holds on a device."""
        return timedelta(hours=self.devices.get(entity_id, SHORTEST_PAUSE_HOURS))


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _time_of_day(rule_id: str, spec: Any) -> Mapping[str, Any]:
    """Check one end of a rule's time of day: a clock time or a zman."""
    if not isinstance(spec, Mapping):
        raise ScheduleError(f"Climate rule {rule_id}: a time of day is not understood")
    kind = spec.get("kind")
    if kind == "clock":
        if spec.get("day_offset", 0) != 0:
            raise ScheduleError(f"Climate rule {rule_id}: a time of day has no day offset")
    elif kind == "zman":
        if spec.get("zman") not in ZMAN_KEYS:
            raise ScheduleError(f"Climate rule {rule_id}: unknown zman {spec.get('zman')!r}")
        if not _number(spec.get("offset_minutes", 0)):
            raise ScheduleError(f"Climate rule {rule_id}: the minutes from a zman are not a number")
    else:
        raise ScheduleError(f"Climate rule {rule_id}: a time of day is a clock time or a zman")
    # A date on which every zman is missing still checks the rest of the time.
    try:
        _resolve_simple(spec, date(2000, 1, 1), _NoZmanim(), _UTC, None)
    except ZmanUnavailableError:
        pass
    return spec


class _NoZmanim:
    def zman(self, day: date, key: str) -> datetime | None:
        return None


class _Utc(tzinfo):
    def utcoffset(self, when: datetime | None) -> timedelta:
        return timedelta(0)

    def dst(self, when: datetime | None) -> timedelta:
        return timedelta(0)

    def tzname(self, when: datetime | None) -> str:
        return "UTC"


_UTC = _Utc()


def _read_rule(body: Any, seen: set[str], *, backup: bool) -> Rule:
    if not isinstance(body, Mapping):
        raise ScheduleError("A climate rule is not understood")
    rule_id = body.get("id")
    if not isinstance(rule_id, str) or not _RULE_ID.match(rule_id):
        raise ScheduleError(f"{rule_id!r} is not a climate rule's identifier")
    if rule_id in seen:
        raise ScheduleError(f"The climate rule {rule_id} is there twice")
    seen.add(rule_id)
    name = body.get("name", rule_id)
    if not isinstance(name, str):
        raise ScheduleError(f"Climate rule {rule_id}: the name is not understood")

    low = high = None
    outdoor = body.get("outdoor")
    if outdoor is not None:
        if backup:
            raise ScheduleError(f"Climate rule {rule_id}: a backup rule has no outdoor temperature")
        if not isinstance(outdoor, Mapping):
            raise ScheduleError(f"Climate rule {rule_id}: the outdoor temperature is not understood")
        low, high = outdoor.get("from"), outdoor.get("to")
        if any(end is not None and not _number(end) for end in (low, high)):
            raise ScheduleError(f"Climate rule {rule_id}: the outdoor temperature is not a number")
        if low is not None and high is not None and low >= high:
            raise ScheduleError(f"Climate rule {rule_id}: the outdoor temperatures are the wrong way round")

    start = end = None
    times = body.get("time")
    if times is not None:
        if not isinstance(times, Mapping):
            raise ScheduleError(f"Climate rule {rule_id}: the time of day is not understood")
        start = _time_of_day(rule_id, times.get("from"))
        end = _time_of_day(rule_id, times.get("to"))

    first = last = None
    dates = body.get("dates")
    if dates is not None:
        if not isinstance(dates, Mapping):
            raise ScheduleError(f"Climate rule {rule_id}: the dates are not understood")
        first, last = dates.get("from"), dates.get("to")
        _in_date_range(date(2000, 1, 1), first, last)

    days = body.get("days", ALL_DAYS)
    if days not in _DAYS:
        raise ScheduleError(f"Climate rule {rule_id}: {days!r} is not a choice of days")

    entities = body.get("entities", {})
    if not isinstance(entities, Mapping):
        raise ScheduleError(f"Climate rule {rule_id}: the devices are not understood")
    for entity_id, action in entities.items():
        if not isinstance(entity_id, str) or not _ENTITY_ID.match(entity_id):
            raise ScheduleError(f"Climate rule {rule_id}: {entity_id!r} is not an entity")
        if entity_id.startswith("scene."):
            raise ScheduleError(f"Climate rule {rule_id}: a scene is not a climate device")
        if isinstance(action, Mapping) and ("cycle" in action or "blink" in action):
            raise ScheduleError(f"Climate rule {rule_id}: {entity_id} cannot cycle or blink")
        _entity_calls("", entity_id, action, 0)  # refuses a setting that is not understood
        commands = action.get("set") if isinstance(action, Mapping) else None
        if isinstance(commands, list) and any(
            isinstance(command, Mapping) and command.get("once") is True for command in commands
        ):
            raise ScheduleError(
                f"Climate rule {rule_id}: {entity_id} has something done at a moment, which a rule cannot hold"
            )

    return Rule(
        id=rule_id, name=name,
        low=None if low is None else float(low), high=None if high is None else float(high),
        start=start, end=end, first=first, last=last, days=days, entities=dict(entities),
    )


def _read_rules(listed: Any, *, backup: bool) -> tuple[Rule, ...]:
    if listed is None:
        return ()
    if not isinstance(listed, list):
        raise ScheduleError("The climate rules are not a list")
    seen: set[str] = set()
    return tuple(_read_rule(body, seen, backup=backup) for body in listed)


def read_climate(schedule: Mapping[str, Any] | None, preset: str | None = None) -> Climate | None:
    """Return the schedule's climate setup, or None when it has none.

    ``preset`` is the away preset that is running: its rules are then the
    ones in force and the regular ones are not looked at. A preset with no
    climate rules has none (rule 9: there is no fallback).

    Raises ScheduleError when anything in it is not understood. Every list of
    rules is checked, whichever is asked for.
    """
    body = (schedule or {}).get("climate")
    if body is None:
        return None
    if not isinstance(body, Mapping):
        raise ScheduleError("The climate setup is not understood")

    outdoor = body.get("outdoor")
    if outdoor is not None and (
        not isinstance(outdoor, str)
        or not _ENTITY_ID.match(outdoor)
        or outdoor.split(".", 1)[0] not in ("sensor", "weather")
    ):
        raise ScheduleError("The outdoor temperature is read from a sensor or a weather service")

    settle = body.get("settle_minutes", SETTLE_MINUTES)
    if not _number(settle) or not 0 <= settle <= LONGEST_SETTLE_MINUTES:
        raise ScheduleError("The climate rules' wait is not a number of minutes")

    devices: dict[str, float] = {}
    listed = body.get("devices", {})
    if not isinstance(listed, Mapping):
        raise ScheduleError("The climate devices are not understood")
    for entity_id, device in listed.items():
        if not isinstance(entity_id, str) or not _ENTITY_ID.match(entity_id):
            raise ScheduleError(f"{entity_id!r} is not an entity")
        if not isinstance(device, Mapping):
            raise ScheduleError(f"{entity_id}: the climate device is not understood")
        hours = device.get("pause_hours", SHORTEST_PAUSE_HOURS)
        if not _number(hours) or not SHORTEST_PAUSE_HOURS <= hours <= LONGEST_PAUSE_HOURS:
            raise ScheduleError(
                f"{entity_id}: a change by hand holds for at least {SHORTEST_PAUSE_HOURS} hour"
            )
        devices[entity_id] = float(hours)

    moved_out = body.get("regular", [])
    if not isinstance(moved_out, list) or any(
        not isinstance(entity_id, str) or not _ENTITY_ID.match(entity_id) for entity_id in moved_out
    ):
        raise ScheduleError("The devices moved out of climate are not understood")
    both = set(moved_out) & set(devices)
    if both:
        raise ScheduleError(f"{sorted(both)[0]} is both a climate device and a regular one")

    lists: dict[str | None, tuple[tuple[Rule, ...], tuple[Rule, ...]]] = {
        None: (_read_rules(body.get("rules"), backup=False), _read_rules(body.get("backup"), backup=True))
    }
    presets = (schedule or {}).get("presets", [])
    for one in presets if isinstance(presets, list) else []:
        if not isinstance(one, Mapping) or not isinstance(one.get("id"), str):
            continue
        own = one.get("climate")
        if own is None:
            lists[one["id"]] = ((), ())
            continue
        if not isinstance(own, Mapping):
            raise ScheduleError(f"The climate rules of the preset {one['id']} are not understood")
        lists[one["id"]] = (
            _read_rules(own.get("rules"), backup=False),
            _read_rules(own.get("backup"), backup=True),
        )

    rules, backup = lists.get(preset, ((), ()))
    return Climate(
        outdoor=outdoor, settle=timedelta(minutes=settle), devices=devices,
        regular=frozenset(moved_out), rules=rules, backup=backup,
    )


# --- Which rule is in force -------------------------------------------------------


def window(
    rule: Rule, day: date, source: CalendarSource, tz: tzinfo
) -> tuple[datetime, datetime] | None:
    """The stretch of a rule's time of day that starts on ``day``.

    Where the end is not after the start, the end is the next date's. Returns
    None for a rule with no time of day, and for a date on which one of its
    zmanim is not in the calendar.
    """
    if rule.start is None or rule.end is None:
        return None
    try:
        start = _resolve_simple(rule.start, day, source, tz, None)
        end = _resolve_simple(rule.end, day, source, tz, None)
        if end <= start:
            end = _resolve_simple(rule.end, day + timedelta(days=1), source, tz, None)
    except ZmanUnavailableError:
        return None
    return (start, end) if end > start else None


def is_holy_at(
    now: datetime,
    tz: tzinfo,
    is_holy: Callable[[date], bool],
    comes_in: Callable[[date], datetime | None],
    havdalah: Callable[[date], datetime | None],
) -> bool:
    """Whether ``now`` is in Shabbos or Yom Tov: from when it comes in to havdalah.

    ``is_holy`` says whether a date is Shabbos, Yom Tov or Yom Kippur.
    ``comes_in`` is the Shabbos start of the date before one (earlier than
    candle lighting on an early week). ``havdalah`` is read for the last date
    of a run. A moment that cannot be told, because the calendar lacks the
    time, raises ZmanUnavailableError.
    """
    today = now.astimezone(tz).date()
    yesterday, tomorrow = today - timedelta(days=1), today + timedelta(days=1)

    def before_havdalah(last: date) -> bool:
        ends = havdalah(last)
        if ends is None:
            raise ZmanUnavailableError(f"{last}: no havdalah on this date")
        return now < ends

    if is_holy(today):
        return True if is_holy(tomorrow) else before_havdalah(today)
    if is_holy(yesterday) and before_havdalah(yesterday):
        return True  # a havdalah after midnight
    if is_holy(tomorrow):
        starts = comes_in(today)
        if starts is None:
            raise ZmanUnavailableError(f"{today}: no candle lighting on this date")
        return now >= starts
    return False


@dataclass(frozen=True)
class At:
    """A moment, with what a rule's conditions are checked against."""

    now: datetime
    tz: tzinfo
    source: CalendarSource
    # Whether the moment is in Shabbos or Yom Tov, from ``is_holy_at``.
    holy: bool = False


def matches(rule: Rule, at: At, outdoor: float | None) -> bool:
    """Whether every condition of a rule is met.

    ``outdoor`` is the outdoor temperature, or None when it is not known: a
    rule with an outdoor band is then not met.
    """
    if rule.has_band:
        if outdoor is None:
            return False
        if rule.low is not None and outdoor < rule.low:
            return False
        if rule.high is not None and outdoor >= rule.high:
            return False
    if rule.days == HOLY_DAYS and not at.holy:
        return False
    if rule.days == OTHER_DAYS and at.holy:
        return False
    today = at.now.astimezone(at.tz).date()
    if rule.first is not None and not _in_date_range(today, rule.first, rule.last):
        return False
    if rule.start is not None:
        # Yesterday's stretch may run past midnight into today.
        for day in (today - timedelta(days=1), today):
            found = window(rule, day, at.source, at.tz)
            if found is not None and found[0] <= at.now < found[1]:
                return True
        return False
    return True


def in_force(rules: Collection[Rule], at: At, outdoor: float | None) -> Rule | None:
    """The first rule, in order, whose conditions are all met."""
    return next((rule for rule in rules if matches(rule, at, outdoor)), None)


def time_edges(rules: Collection[Rule], day: date, source: CalendarSource, tz: tzinfo) -> list[datetime]:
    """The moments on which a rule's time of day starts or ends, for a date's stretches.

    The house fixes these with the day's list and looks again at each one.
    """
    edges: set[datetime] = set()
    for rule in rules:
        found = window(rule, day, source, tz)
        if found is not None:
            edges.update(found)
    return sorted(edges)


# --- The outdoor temperature ------------------------------------------------------


@dataclass(frozen=True)
class Outdoor:
    """What the house holds of the outdoor temperature between readings."""

    # The temperature the rules go by. A new one that would bring in another
    # rule is taken only after it has stayed for the wait.
    steady: float | None = None
    pending_since: datetime | None = None
    unknown_since: datetime | None = None
    # No reading for so long that the backup rules run.
    backup: bool = False

    @property
    def waiting(self) -> bool:
        """Nothing is known yet and it is too soon for the backup rules."""
        return self.steady is None and not self.backup


def take_reading(
    was: Outdoor,
    value: float | None,
    now: datetime,
    same_rule: Callable[[float, float], bool],
    settle: timedelta,
    no_reading: timedelta = NO_READING,
) -> Outdoor:
    """Take one reading of the outdoor temperature, or the lack of one.

    ``same_rule`` says whether two temperatures bring the same rule into
    force at this moment. A reading that would change the rule is taken only
    once readings have stayed that way for ``settle``. A time of day or a
    date changes the rule at once: that is no part of this.
    """
    if value is None:
        since = was.unknown_since or now
        if now - since >= no_reading:
            return Outdoor(unknown_since=since, backup=True)
        return replace(was, unknown_since=since)
    if was.steady is None or same_rule(was.steady, value):
        return Outdoor(steady=value)
    since = was.pending_since or now
    if now - since >= settle:
        return Outdoor(steady=value)
    return Outdoor(steady=was.steady, pending_since=since)


def rule_now(climate: Climate, outdoor: Outdoor, at: At) -> Rule | None:
    """The rule in force at a moment, from the rules or the backup rules."""
    if outdoor.backup:
        return in_force(climate.backup, at, None)
    if outdoor.steady is None:
        return None
    return in_force(climate.rules, at, outdoor.steady)


def reading_taken(climate: Climate, was: Outdoor, value: float | None, at: At) -> Outdoor:
    """``take_reading`` with this climate's rules and wait."""

    def same_rule(one: float, other: float) -> bool:
        return in_force(climate.rules, at, one) is in_force(climate.rules, at, other)

    return take_reading(was, value, at.now, same_rule, climate.settle)


# --- What to set --------------------------------------------------------------------


def _mark(rule: Rule, action: Any) -> str:
    return f"{rule.id}:{json.dumps(action, sort_keys=True, default=str)}"


def to_set(
    climate: Climate,
    rule: Rule | None,
    applied: Mapping[str, str],
    held: Collection[str] = (),
) -> tuple[dict[str, Any], dict[str, str]]:
    """What the house sets now, and what it then remembers having set.

    ``applied`` is what the house remembers: for each device, a mark of the
    rule and setting it was last given. A device is set only when the rule
    in force gives it something else than its mark, so the same setting is
    never sent again and again. ``held`` are the devices left alone for now:
    paused after a change by hand, or suspended by the client. Their marks
    stay as they are.

    A device the rule leaves as is, or one that is no longer a climate
    device, loses its mark. To have a device set afresh, as when a pause
    ends, take its mark out before calling this.
    """
    wanted = {
        entity_id: action
        for entity_id, action in (rule.entities if rule else {}).items()
        if climate.is_device(entity_id)
    }
    actions: dict[str, Any] = {}
    marks: dict[str, str] = {}
    for entity_id in set(wanted) | set(applied):
        if entity_id in held:
            if entity_id in applied:
                marks[entity_id] = applied[entity_id]
            continue
        if entity_id not in wanted:
            continue
        mark = _mark(rule, wanted[entity_id])
        marks[entity_id] = mark
        if applied.get(entity_id) != mark:
            actions[entity_id] = wanted[entity_id]
    return actions, marks


def switched_off(entity_id: str) -> dict[str, Any]:
    """The action that switches a climate device off, as when away mode is everything off."""
    domain = entity_id.split(".", 1)[0]
    if domain in ("light", "switch", "fan", "input_boolean"):
        return {"state": "off"}
    if domain == "climate":
        command = {
            "key": "hvac_mode", "service": "set_hvac_mode", "data": {"hvac_mode": "off"},
            "says": "Mode: Off",
        }
    else:
        command = {"key": "power", "service": "turn_off", "data": {}, "says": "Off"}
    return {"set": [{**command, "expect": {"states": ["off"]}}]}


def pause_ends(changed_at: datetime, climate: Climate, entity_id: str) -> datetime:
    """When a device changed by hand goes back to the rules."""
    return changed_at + climate.pause(entity_id)
