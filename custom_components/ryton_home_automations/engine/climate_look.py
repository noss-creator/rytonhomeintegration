"""Climate: one look at the house, and what it keeps between looks.

The house reads its sensors and hands them here; this works out what each
climate device is to do now, by the calculator, and what goes out to it.
Nothing here talks to Home Assistant or reads a clock.

Every temperature read is in °F. What goes out to a device, and what is
shown, is in the house's own unit.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Any

from .climate_calc import (
    BUTTON_MOST,
    COOL,
    DRY,
    HEAT,
    IDLE,
    PRESETS,
    WAKE_UP_MINUTES,
    WAKE_UP_TYPES,
    Allowed,
    Client,
    Command,
    Outdoors,
    Running,
    Targets,
    Weather,
    by_room_sensor,
    cutoffs,
    decide,
    away_heat_on,
    decide_away,
    dehumidifier_on,
    dehumidifier_on_away,
    device_target,
    dew_point,
    fan_speed,
    head_start,
    humidifier_on,
    is_night,
    need,
    outdoors_now,
    rounded,
    season_next,
    shared_mode,
    switch_on,
    targets,
    to_celsius,
)
from .climate_setup import (
    DEHUMIDIFIER,
    FAN,
    HUMIDIFIER,
    SWITCHES,
    THERMOSTATS,
    Setup,
    Unit,
)
from .climate_calc import FLOOR, SWITCH_HEAT
from .day_list import MORNING, NIGHT, DayList

# How often an outdoor reading is counted into the day's temperature.
SAMPLE_EVERY = timedelta(minutes=10)

AWAY_OFF = "off"
AWAY_ROOMS = "rooms"

# --- Night and morning ------------------------------------------------------------


def _on(day: date, clock: time, tz: tzinfo, *, night: bool) -> datetime:
    """A fallback clock time on a date. A night time before noon is after midnight."""
    moment = datetime.combine(day, clock, tz)
    return moment + timedelta(days=1) if night and clock.hour < 12 else moment


def room_moments(
    day_list: DayList, room: str | None, tz: tzinfo, setup: Setup, *, central: bool = False
) -> tuple[datetime, datetime]:
    """When a room goes to night and to day on a date, from its fixed list.

    The room's Night is the Night that runs in that room: its own, a night
    party's, or the house's. A room Night sets nothing in goes by the time
    the schedule gives the room, and failing that by the house's. Morning
    is the same. A central zone, and a device tied to no room, go by the
    house's. A date with no Night or no Morning uses the fallback times.
    """

    def moment(base_id: str, own: Mapping[str, datetime], fallback: datetime) -> datetime:
        found = [
            a for a in day_list.automations
            if not a.alongside and (a.id == base_id or a.part_of == base_id)
        ]
        house = max((a.time for a in found if a.id == base_id), default=None)
        if central or room is None:
            return house or fallback
        in_room = max((a.time for a in found if room in a.rooms), default=None)
        return in_room or own.get(room) or house or fallback

    day = day_list.date
    return (
        moment(NIGHT, day_list.night_rooms, _on(day, setup.fallback_night, tz, night=True)),
        moment(MORNING, day_list.morning_rooms, _on(day, setup.fallback_morning, tz, night=False)),
    )


def unit_moments(
    day_lists: Sequence[DayList], unit: Unit, tz: tzinfo, setup: Setup
) -> tuple[tuple[datetime, ...], tuple[datetime, ...]]:
    """Every moment a device goes to night, and every Morning of its, over some dates.

    Its own minutes before or after are counted in. The head start is not:
    it goes by the weather at the time.
    """
    nights: list[datetime] = []
    mornings: list[datetime] = []
    for day_list in day_lists:
        night, morning = room_moments(day_list, unit.room, tz, setup, central=unit.central)
        nights.append(night + timedelta(minutes=unit.night_minutes))
        mornings.append(morning + timedelta(minutes=unit.morning_minutes))
    return tuple(nights), tuple(mornings)


def at_night(
    now: datetime, nights: Collection[datetime], mornings: Collection[datetime], lead: float = 0.0
) -> bool:
    """Whether a target is at night now. ``lead`` is the head start, in minutes."""
    ahead = timedelta(minutes=lead)
    went_night = max((moment for moment in nights if moment <= now), default=None)
    went_day = max((moment - ahead for moment in mornings if moment - ahead <= now), default=None)
    return is_night(now, went_night, went_day)


def waking(
    now: datetime, nights: Collection[datetime], mornings: Collection[datetime], lead: float = 0.0
) -> bool:
    """Whether a target is in the warmer morning now.

    From when it goes to day, the head start before Morning, until 45
    minutes after that Morning. Not once it has gone to night again.
    """
    ahead = timedelta(minutes=lead)
    morning = max((moment for moment in mornings if moment - ahead <= now), default=None)
    if morning is None or now >= morning + timedelta(minutes=WAKE_UP_MINUTES):
        return False
    return not any(morning - ahead < moment <= now for moment in nights)


def next_moment(
    now: datetime, nights: Collection[datetime], mornings: Collection[datetime], lead: float = 0.0,
    *, wake_up: bool = False,
) -> datetime | None:
    """The next moment a target changes between night and day.

    With ``wake_up``, also the next moment a warmer morning ends.
    """
    ahead = timedelta(minutes=lead)
    coming = [m for m in nights if m > now] + [m - ahead for m in mornings if m - ahead > now]
    if wake_up:
        after = timedelta(minutes=WAKE_UP_MINUTES)
        coming += [m + after for m in mornings if m + after > now]
    return min(coming, default=None)


# --- Away, and rooms not in use -----------------------------------------------------


def away_units(
    setup: Setup,
    run: str | None,
    kept_rooms: Collection[str] = (),
    rooms_off: Collection[str] = (),
) -> set[str]:
    """The devices that are away or in a room not in use.

    ``run`` is how the house is away: None, ``off``, ``rooms`` or a preset.
    ``kept_rooms`` are the rooms that run climate as usual: those ticked
    with "only some rooms", and those the client ticked for a preset.
    ``rooms_off`` are the rooms whose Schedules On/Off is off.

    A central zone has no room's switch. It is away with everything off,
    and with some rooms or a preset when no room is kept.
    """
    found: set[str] = set()
    for entity_id, unit in setup.units.items():
        if unit.central or unit.room is None:
            away = run == AWAY_OFF or (run is not None and not kept_rooms)
        elif run is None:
            away = unit.room in rooms_off
        elif run == AWAY_OFF:
            away = True
        else:
            away = unit.room not in kept_rooms or unit.room in rooms_off
        if away:
            found.add(entity_id)
    return found


# --- What the house reads, and what goes out ------------------------------------------


@dataclass(frozen=True)
class Seen:
    """What the house reads of one device and its room. Temperatures in °F."""

    # The device's own reading of the temperature, and the room's separate sensor.
    own: float | None = None
    room: float | None = None
    humidity: float | None = None
    has_dry: bool = False
    can_heat: bool = True
    can_cool: bool = True
    # The step its target takes, in the house's unit.
    step: float = 1.0
    # Whether it can be reached at all.
    there: bool = True
    # The lowest target a thermostat takes, where it says.
    lowest: float | None = None


@dataclass(frozen=True)
class Order:
    """What one device is to be set to. A target is in the house's unit."""

    entity_id: str
    kind: str
    mode: str | None = None  # a thermostat: heat, cool, dry or off
    target: float | None = None
    on: bool | None = None  # a switch, a humidifier, a dehumidifier, a fan
    speed: str | None = None  # a fan: low, medium or high

    @property
    def mark(self) -> list[Any]:
        return [self.mode, self.target, self.on, self.speed]


# A thermostat with no heating and no cooling mode of its own is set through
# its combined mode: one that keeps a range, or failing that one that chooses
# by itself around one temperature.
COMBINED_MODES = ("heat_cool", "auto")


def combined_mode(modes: Collection[str]) -> str | None:
    """The mode a thermostat heats and cools through, where it has neither of its own."""
    if HEAT in modes or COOL in modes:
        return None
    return next((mode for mode in COMBINED_MODES if mode in modes), None)


def thermostat_sets(
    mode: str | None,
    target: float | None,
    modes: Collection[str],
    *,
    ranged: bool = False,
    lowest: float | None = None,
    highest: float | None = None,
) -> tuple[str | None, dict[str, float]]:
    """The mode and temperatures a thermostat is sent for what the calculator says.

    One with a heating or cooling mode of its own is sent just that. One
    with only a combined mode is sent it: with a range, the side the
    calculator wants is the target and the other side is put at the
    device's own limit, so that only that side runs; with one temperature,
    the target. ``lowest`` and ``highest`` are the device's limits, in the
    house's unit, as ``target`` is.

    A target outside the device's limits is sent as the nearest limit: a
    thermostat refuses anything else, as an away temperature of 38 on one
    that goes no lower than 50.
    """
    sent = mode
    combined = combined_mode(modes) if mode in (HEAT, COOL) else None
    if combined is not None:
        sent = combined
    if target is None:
        return sent, {}
    if lowest is not None and target < lowest:
        target = lowest
    if highest is not None and target > highest:
        target = highest
    if combined is not None and ranged and lowest is not None and highest is not None:
        if mode == HEAT:
            return sent, {"target_temp_low": target, "target_temp_high": max(highest, target)}
        return sent, {"target_temp_low": min(lowest, target), "target_temp_high": target}
    return sent, {"temperature": target}


@dataclass(frozen=True)
class ClientKept:
    """What the client set: buttons and presets, for the house, by room, and for
    a device tied to no room by its entity."""

    house_button: float = 0.0
    house_heat: str | None = None
    house_cool: str | None = None
    rooms: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    # The warmer morning, for the whole house.
    wake_up: bool = False

    def of(self, room: str | None) -> Client:
        own = self.rooms.get(room, {}) if room else {}
        return Client(
            house_button=self.house_button,
            room_button=float(own.get("button", 0) or 0),
            house_heat=self.house_heat,
            house_cool=self.house_cool,
            room_heat=own.get("heat"),
            room_cool=own.get("cool"),
        )


def _button(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value):
        raise ValueError("A warmer/cooler button moves by whole degrees")
    if not -BUTTON_MOST <= value <= BUTTON_MOST:
        raise ValueError("A warmer/cooler button goes 3 degrees either way")
    return float(value)


def _preset(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if value not in PRESETS:
        raise ValueError(f"{value!r} is not a preset")
    return value


def client_sets(
    was: ClientKept, room: str | None, *, button: Any = None, heat: Any = ..., cool: Any = ...
) -> ClientKept:
    """The client moves a button or chooses a preset, for the house or one room.

    ``button`` is the whole setting, not a step: 0 puts it back. ``heat``
    and ``cool`` are a preset's name, or None to go back to the form's.
    Anything not given stays as it was. Raises ValueError for one that is
    not understood.
    """
    if room is None:
        return replace(
            was,
            house_button=was.house_button if button is None else _button(button),
            house_heat=was.house_heat if heat is ... else _preset(heat),
            house_cool=was.house_cool if cool is ... else _preset(cool),
        )
    own = dict(was.rooms.get(room, {}))
    if button is not None:
        own["button"] = _button(button)
    if heat is not ...:
        own["heat"] = _preset(heat)
    if cool is not ...:
        own["cool"] = _preset(cool)
    own = {key: value for key, value in own.items() if value}
    rooms = {other: kept for other, kept in was.rooms.items() if other != room}
    if own:
        rooms[room] = own
    return replace(was, rooms=rooms)


@dataclass(frozen=True)
class Kept:
    """What the house keeps of climate between one look and the next."""

    # The season's running average, and the day whose readings are being gathered.
    average: float | None = None
    season_day: str | None = None
    day_sum: float = 0.0
    day_count: int = 0
    sampled_at: datetime | None = None
    outdoors: Outdoors = Outdoors()
    allowed: Allowed = Allowed()
    running: Mapping[str, Running] = field(default_factory=dict)
    systems: Mapping[str, Running] = field(default_factory=dict)
    # For each device, what it was last sent.
    sent: Mapping[str, list[Any]] = field(default_factory=dict)
    # Each device changed by hand, with when the calculator takes it again.
    paused: Mapping[str, datetime] = field(default_factory=dict)
    # Each device the client suspended, with when it ends; None is until resumed.
    suspended: Mapping[str, datetime | None] = field(default_factory=dict)
    client: ClientKept = ClientKept()
    # The devices that were away, and those at night, at the last look.
    away: frozenset[str] = frozenset()
    night: frozenset[str] = frozenset()
    # The client's button and preset changes, the latest last, for the website.
    log: tuple[Mapping[str, Any], ...] = ()

    @property
    def season(self) -> float | None:
        """The average to go by: the running one, or what a new house has so far."""
        if self.average is not None:
            return self.average
        if self.day_count:
            return self.day_sum / self.day_count
        return self.outdoors.value


def _text(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment else None


def _moment(value: Any) -> datetime | None:
    try:
        found = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return found if found.tzinfo is not None else None


def _table(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        return None
    return float(value)


def _running_out(running: Running) -> dict[str, Any]:
    return {
        "mode": running.mode, "heated": _text(running.heated), "cooled": _text(running.cooled),
        "drying": running.drying, "on": running.on,
    }


def _running_in(stored: Any) -> Running:
    stored = _table(stored)
    mode = stored.get("mode")
    return Running(
        mode=mode if mode in (HEAT, COOL, DRY, IDLE) else IDLE,
        heated=_moment(stored.get("heated")),
        cooled=_moment(stored.get("cooled")),
        drying=stored.get("drying") is True,
        on=stored.get("on") is True,
    )


# How many of the client's changes the house keeps to send. The website keeps them all.
LOG_KEPT = 200
BUTTON = "button"
LOG_WHAT = (BUTTON, HEAT, COOL)


def _log_in(stored: Any) -> tuple[Mapping[str, Any], ...]:
    found = []
    for entry in stored if isinstance(stored, list) else ():
        if (
            isinstance(entry, Mapping)
            and _moment(entry.get("at")) is not None
            and entry.get("what") in LOG_WHAT
            and (entry.get("room") is None or isinstance(entry.get("room"), str))
        ):
            found.append(dict(entry))
    return tuple(found[-LOG_KEPT:])


def logged(
    kept: Kept, now: datetime, room: str | None, what: str, to: Any, *, celsius: bool = False
) -> Kept:
    """Note a button or preset change of the client's, for the website.

    ``what`` is ``button``, ``heat`` or ``cool``; ``to`` the button's whole
    setting, or the preset's name, None for back to what was set up. With
    it go the running average and the outdoor temperature then, in the
    house's unit.
    """
    if what not in LOG_WHAT:
        raise ValueError(f"{what!r} is not a change of the client's")

    def out(fahrenheit: float | None) -> float | None:
        if fahrenheit is None:
            return None
        return round((fahrenheit - 32) * 5 / 9 if celsius else fahrenheit, 1)

    entry = {
        "at": now.isoformat(timespec="seconds"),
        "room": room,
        "what": what,
        "to": to,
        "average": out(kept.season),
        "outdoor": out(kept.outdoors.value),
        "unit": "°C" if celsius else "°F",
    }
    return replace(kept, log=(*kept.log, entry)[-LOG_KEPT:])


def as_stored(kept: Kept) -> dict[str, Any]:
    """What is kept, as it is written to the house's storage."""
    return {
        "average": kept.average,
        "season_day": kept.season_day,
        "day_sum": kept.day_sum,
        "day_count": kept.day_count,
        "sampled_at": _text(kept.sampled_at),
        "outdoors": {
            "value": kept.outdoors.value, "read_at": _text(kept.outdoors.read_at),
            "source": kept.outdoors.source,
        },
        "allowed": {"heat": kept.allowed.heat, "cool": kept.allowed.cool},
        "running": {entity_id: _running_out(one) for entity_id, one in kept.running.items()},
        "systems": {name: _running_out(one) for name, one in kept.systems.items()},
        "sent": {entity_id: list(mark) for entity_id, mark in kept.sent.items()},
        "paused": {entity_id: _text(until) for entity_id, until in kept.paused.items()},
        "suspended": {entity_id: _text(until) for entity_id, until in kept.suspended.items()},
        "client": {
            "wake_up": kept.client.wake_up,
            "house_button": kept.client.house_button,
            "house_heat": kept.client.house_heat,
            "house_cool": kept.client.house_cool,
            "rooms": {room: dict(own) for room, own in kept.client.rooms.items()},
        },
        "away": sorted(kept.away),
        "night": sorted(kept.night),
        "log": [dict(entry) for entry in kept.log],
    }


def from_stored(stored: Any) -> Kept:
    """Read what was stored. Anything not understood is dropped, never raised."""
    stored = _table(stored)
    outdoors = _table(stored.get("outdoors"))
    allowed = _table(stored.get("allowed"))
    client = _table(stored.get("client"))
    rooms: dict[str, dict[str, Any]] = {}
    for room, own in _table(client.get("rooms")).items():
        if not isinstance(room, str) or not isinstance(own, Mapping):
            continue
        try:
            found = client_sets(
                ClientKept(), room,
                button=own.get("button"), heat=own.get("heat"), cool=own.get("cool"),
            ).rooms.get(room)
        except ValueError:
            continue
        if found:
            rooms[room] = dict(found)
    try:
        of_house = client_sets(
            ClientKept(), None,
            button=client.get("house_button") or 0,
            heat=client.get("house_heat"), cool=client.get("house_cool"),
        )
    except ValueError:
        of_house = ClientKept()
    season_day = stored.get("season_day")
    count = stored.get("day_count")
    source = outdoors.get("source")

    def names(value: Any) -> frozenset[str]:
        return frozenset(v for v in value if isinstance(v, str)) if isinstance(value, list) else frozenset()

    return Kept(
        average=_float(stored.get("average")),
        season_day=season_day if isinstance(season_day, str) else None,
        day_sum=_float(stored.get("day_sum")) or 0.0,
        day_count=count if isinstance(count, int) and not isinstance(count, bool) and count > 0 else 0,
        sampled_at=_moment(stored.get("sampled_at")),
        outdoors=Outdoors(
            _float(outdoors.get("value")), _moment(outdoors.get("read_at")),
            source if isinstance(source, str) else "",
        ),
        allowed=Allowed(allowed.get("heat") is not False, allowed.get("cool") is not False),
        running={
            entity_id: _running_in(one)
            for entity_id, one in _table(stored.get("running")).items() if isinstance(entity_id, str)
        },
        systems={
            name: _running_in(one)
            for name, one in _table(stored.get("systems")).items() if isinstance(name, str)
        },
        sent={
            entity_id: list(mark)
            for entity_id, mark in _table(stored.get("sent")).items()
            if isinstance(entity_id, str) and isinstance(mark, list) and len(mark) == 4
        },
        paused={
            entity_id: until
            for entity_id, text in _table(stored.get("paused")).items()
            if isinstance(entity_id, str) and (until := _moment(text)) is not None
        },
        suspended={
            entity_id: _moment(text)
            for entity_id, text in _table(stored.get("suspended")).items()
            if isinstance(entity_id, str) and (text is None or _moment(text) is not None)
        },
        client=replace(of_house, rooms=rooms, wake_up=client.get("wake_up") is True),
        away=names(stored.get("away")),
        night=names(stored.get("night")),
        log=_log_in(stored.get("log")),
    )


# --- The season -----------------------------------------------------------------------


def gather(kept: Kept, today: date, outdoor: float | None, now: datetime) -> Kept:
    """Count one outdoor reading into the day, and close the day before at midnight.

    At the first look of a new date the day before is closed: its average
    goes into the running average. A day with no reading leaves it as it
    was. A reading is counted at most every ten minutes, so a sensor that
    reports often does not weigh more.
    """
    day = today.isoformat()
    if kept.season_day != day:
        closing = kept.day_sum / kept.day_count if kept.day_count else None
        kept = replace(
            kept,
            average=season_next(kept.average, closing) if kept.season_day is not None else kept.average,
            season_day=day, day_sum=0.0, day_count=0, sampled_at=None,
        )
    if outdoor is None:
        return kept
    if kept.sampled_at is not None and timedelta(0) <= now - kept.sampled_at < SAMPLE_EVERY:
        return kept
    return replace(
        kept, day_sum=kept.day_sum + outdoor, day_count=kept.day_count + 1, sampled_at=now
    )


# --- One look ---------------------------------------------------------------------------

IN_USE = "use"
AWAY = "away"
PAUSED = "paused"
SUSPENDED = "suspended"
# How far under the away temperature, in °F, a room is before it is said to be cold.
AWAY_COLD_MARGIN = 2.0
NOT_THERE = "unavailable"


@dataclass(frozen=True)
class Looked:
    """What one look found."""

    kept: Kept
    # What goes out now: only what differs from what each device was last sent.
    orders: tuple[Order, ...]
    # Where each device stands, for whatever shows it.
    shown: Mapping[str, Mapping[str, Any]]
    # What happened that is worth a line in History: each a device and words.
    notes: tuple[tuple[str, str], ...]


def _out(setup: Setup, fahrenheit: float) -> float:
    """A temperature in the house's own unit."""
    return to_celsius(fahrenheit) if setup.celsius else fahrenheit


_MODE_WORDS = {HEAT: "heating", COOL: "cooling", DRY: "drying", IDLE: "off"}


def look(
    setup: Setup,
    kept: Kept,
    now: datetime,
    today: date,
    *,
    sensor: float | None = None,
    service: float | None = None,
    weather: Weather = Weather(),
    floor: Weather | None = None,
    seen: Mapping[str, Seen] | None = None,
    nights: Mapping[str, Collection[datetime]] | None = None,
    mornings: Mapping[str, Collection[datetime]] | None = None,
    away: Collection[str] = (),
) -> Looked:
    """One look at climate.

    ``sensor`` and ``service`` are the outdoor temperature from the house's
    sensor and from the weather service; ``weather`` holds the wind, the
    forecast and whether it is before noon (its ``outdoor`` is not used).
    ``floor`` is the weather a radiant floor alone goes by. ``seen`` is
    what the house reads of each device, ``nights`` and ``mornings`` each
    device's moments from ``unit_moments``, and ``away`` the devices away
    or not in use, from ``away_units``.
    """
    seen = seen or {}
    nights = nights or {}
    mornings = mornings or {}
    away = set(away) & set(setup.units)
    house = setup.house
    notes: list[tuple[str, str]] = []

    sent = {e: mark for e, mark in kept.sent.items() if e in setup.units}
    paused = {e: until for e, until in kept.paused.items() if e in setup.units}
    suspended = {e: until for e, until in kept.suspended.items() if e in setup.units}
    for table, words in ((paused, "the hold after a change by hand ended"), (suspended, "the suspension ended")):
        for entity_id, until in list(table.items()):
            if until is not None and until <= now:
                del table[entity_id]
                sent.pop(entity_id, None)
                notes.append((entity_id, words))
    # A hold does not keep a device on when it becomes away or not in use.
    for entity_id in away - kept.away:
        paused.pop(entity_id, None)
        suspended.pop(entity_id, None)
    for entity_id in kept.away - away:
        sent.pop(entity_id, None)

    outdoors = outdoors_now(kept.outdoors, sensor, service, now)
    outdoor = outdoors.value
    kept = gather(replace(kept, outdoors=outdoors), today, outdoor, now)
    average = kept.season
    allowed = cutoffs(kept.allowed, outdoor, house)
    weather = replace(weather, outdoor=outdoor)

    # Each device's targets and what its room reads.
    held = set(paused) | set(suspended)
    aims: dict[str, Targets] = {}
    indoors: dict[str, float | None] = {}
    dews: dict[str, float | None] = {}
    at_nights: dict[str, tuple[bool, bool]] = {}
    wakings: dict[str, bool] = {}
    devices = {}
    for entity_id, unit in setup.units.items():
        read = seen.get(entity_id, Seen())
        device = unit.device
        if unit.kind in THERMOSTATS:
            device = replace(
                device, has_dry=read.has_dry, can_heat=read.can_heat, can_cool=read.can_cool
            )
        devices[entity_id] = device
        indoor = read.room if read.room is not None else read.own
        indoors[entity_id] = indoor
        dews[entity_id] = (
            dew_point(indoor, read.humidity)
            if indoor is not None and read.humidity is not None else None
        )
        unit_nights, unit_mornings = nights.get(entity_id, ()), mornings.get(entity_id, ())
        heat_night = at_night(
            now, unit_nights, unit_mornings, head_start(outdoor, heating=True, least=unit.head_start)
        )
        cool_night = at_night(
            now, unit_nights, unit_mornings, head_start(outdoor, heating=False, least=unit.head_start)
        )
        at_nights[entity_id] = (heat_night, cool_night)
        heat_waking = cool_waking = False
        if kept.client.wake_up and device.type in WAKE_UP_TYPES:
            heat_waking = waking(
                now, unit_nights, unit_mornings,
                head_start(outdoor, heating=True, least=unit.head_start),
            )
            cool_waking = waking(
                now, unit_nights, unit_mornings,
                head_start(outdoor, heating=False, least=unit.head_start),
            )
        wakings[entity_id] = heat_waking
        if average is not None:
            aims[entity_id] = targets(
                house, device, average,
                floor if unit.kind == FLOOR and floor is not None and floor.outdoor is not None else weather,
                room_dew_point=dews[entity_id],
                heat_night=heat_night, cool_night=cool_night,
                # A device tied to no room has buttons and presets of its own.
                client=kept.client.of(unit.room or entity_id),
                heat_waking=heat_waking, cool_waking=cool_waking,
            )

    # Each shared-mode system: its rooms in use vote.
    systems = dict(kept.systems)
    system_modes: dict[str, str] = {}
    names = sorted({unit.system for unit in setup.units.values() if unit.system})
    for name in names:
        votes = [
            need(aims[e], indoors[e])
            for e, unit in setup.units.items()
            if unit.system == name and e in aims and e not in away and e not in held
        ]
        wanted = shared_mode(votes, average) if average is not None else None
        was = systems.get(name, Running())
        if wanted is None:
            wanted = was.mode if was.mode in (HEAT, COOL) else IDLE
        # The minimum time holds for the whole system.
        other = was.cooled if wanted == HEAT else was.heated if wanted == COOL else None
        if other is not None and now - other < house.between:
            wanted = IDLE
        systems[name] = replace(
            was, mode=wanted,
            heated=now if wanted == HEAT else was.heated,
            cooled=now if wanted == COOL else was.cooled,
        )
        system_modes[name] = wanted

    running = {e: one for e, one in kept.running.items() if e in setup.units}
    orders: list[Order] = []
    shown: dict[str, dict[str, Any]] = {}
    night_now: set[str] = set()
    for entity_id, unit in setup.units.items():
        read = seen.get(entity_id, Seen())
        device = devices[entity_id]
        was = running.get(entity_id, Running())
        aim = aims.get(entity_id)
        indoor = indoors[entity_id]
        heat_night, cool_night = at_nights[entity_id]
        if heat_night:
            night_now.add(entity_id)
        is_away = entity_id in away
        line: dict[str, Any] = {
            "kind": unit.kind,
            "room": unit.room,
            "state": IN_USE,
            "night": heat_night,
            # In the warmer morning the client turned on.
            "waking": wakings.get(entity_id, False),
            "heat": None if aim is None or is_away else round(_out(setup, aim.heat), 1),
            "cool": None if aim is None or is_away else round(_out(setup, aim.cool), 1),
            # The room's temperature as climate reads it, for "warmer" by voice.
            "indoor": None if indoor is None else round(_out(setup, indoor), 1),
            # Running on the device's own sensor because the room's is offline.
            "own_sensor": unit.temperature_sensor is not None and read.room is None
            and unit.kind in THERMOSTATS,
        }
        shown[entity_id] = line
        if entity_id in suspended:
            line.update(state=SUSPENDED, until=suspended[entity_id])
            continue
        if entity_id in paused:
            line.update(state=PAUSED, until=paused[entity_id])
            continue
        if is_away:
            line["state"] = AWAY
            # Away, and the room is colder than the away temperature by more than a
            # passing dip: said in the app's notifications, once for the room.
            below = house.away_heat_below
            if below is not None and indoor is not None and indoor < below - AWAY_COLD_MARGIN:
                line["cold"] = {"room": round(_out(setup, indoor), 1), "below": round(_out(setup, below), 1)}
        if not read.there:
            line["state"] = NOT_THERE
            continue

        order: Order | None = None
        if unit.kind in THERMOSTATS or unit.kind in SWITCHES:
            if is_away:
                command, now_running = decide_away(house, device, was, now, humidity=read.humidity)
            elif aim is None:
                continue  # nothing is known of the season yet
            else:
                system = system_modes.get(unit.system) if unit.system else None
                command, now_running = decide(
                    house, device, aim, was, now,
                    indoor=indoor, allowed=allowed, room_dew_point=dews[entity_id],
                    system=None if unit.system is None else system,
                )
                if unit.system is not None and system == IDLE:
                    command, now_running = Command(IDLE), replace(was, mode=IDLE, drying=False)
                command = device_target(house, device, command)
            if (
                is_away
                and unit.kind in THERMOSTATS
                and command.mode == HEAT
                and command.target is not None
                and read.lowest is not None
                and command.target < read.lowest
            ):
                # The thermostat cannot be set as low as the away
                # temperature. It is kept off, and the house heats the
                # room itself: on under that temperature, at the lowest the
                # thermostat takes, and off again a little over it.
                heating = away_heat_on(command.target, indoor, was.on)
                if heating:
                    command = Command(HEAT, read.lowest)
                    now_running = replace(now_running, mode=HEAT, on=True)
                else:
                    command = Command(IDLE)
                    now_running = replace(was, mode=IDLE, drying=False, on=False)
                line["house_driven"] = True
            if unit.kind in SWITCHES:
                is_on = switch_on(command, indoor, was.on)
                now_running = replace(now_running, on=is_on)
                order = Order(entity_id, unit.kind, on=is_on)
                line["mode"] = (HEAT if unit.kind == SWITCH_HEAT else COOL) if is_on else IDLE
            else:
                target = command.target
                if target is not None and command.mode != DRY:
                    if unit.temperature_sensor is not None:
                        target = by_room_sensor(target, read.own, read.room)
                    target = rounded(_out(setup, target), read.step)
                else:
                    target = None
                order = Order(entity_id, unit.kind, mode=command.mode, target=target)
                line["mode"] = command.mode
            if (
                was.mode != now_running.mode
                and {was.mode, now_running.mode} <= {HEAT, COOL, DRY}
                and not is_away
            ):
                notes.append(
                    (entity_id, f"went from {_MODE_WORDS[was.mode]} to {_MODE_WORDS[now_running.mode]}")
                )
            running[entity_id] = now_running
        elif unit.kind == DEHUMIDIFIER:
            is_on = (
                dehumidifier_on_away(house, read.humidity, was.on) if is_away
                else dehumidifier_on(dews[entity_id], was.on)
            )
            running[entity_id] = replace(was, on=is_on)
            order = Order(entity_id, unit.kind, on=is_on)
        elif unit.kind == HUMIDIFIER:
            is_on = not is_away and humidifier_on(
                house.humidity_target if unit.humidity_target is None else unit.humidity_target,
                outdoor, read.humidity, was.on,
            )
            running[entity_id] = replace(was, on=is_on)
            order = Order(entity_id, unit.kind, on=is_on)
        elif unit.kind == FAN:
            speed = None if is_away or aim is None else fan_speed(indoor, aim.cool, night=cool_night)
            running[entity_id] = replace(was, on=speed is not None)
            order = Order(entity_id, unit.kind, on=speed is not None, speed=speed)
        if order is None:
            continue
        line["on"] = order.on
        if sent.get(entity_id) != order.mark:
            sent[entity_id] = order.mark
            orders.append(order)

    for entity_id in night_now - kept.night:
        if entity_id not in away and entity_id not in held:
            notes.append((entity_id, "went to night"))
    for entity_id in (kept.night & set(setup.units)) - night_now:
        if entity_id not in away and entity_id not in held:
            notes.append((entity_id, "went to day"))

    return Looked(
        kept=replace(
            kept,
            allowed=allowed, running=running, systems={n: systems[n] for n in names},
            sent=sent, paused=paused, suspended=suspended,
            away=frozenset(away), night=frozenset(night_now),
        ),
        orders=tuple(orders),
        shown=shown,
        notes=tuple(notes),
    )


# --- A change by hand, and the client -------------------------------------------------


def changed_by_hand(kept: Kept, setup: Setup, entity_id: str, now: datetime) -> Kept:
    """A device was changed by something other than the calculator.

    It is left alone for its own number of hours, counted from now, and
    then set afresh. One that is away or not in use is not held: the next
    look sets it again.
    """
    unit = setup.units.get(entity_id)
    if unit is None:
        return kept
    sent = {other: mark for other, mark in kept.sent.items() if other != entity_id}
    if entity_id in kept.away:
        return replace(kept, sent=sent)
    return replace(kept, sent=sent, paused={**kept.paused, entity_id: now + unit.pause})


def suspend(kept: Kept, entity_id: str, until: datetime | None) -> Kept:
    """The client suspends a device: it is left alone until then, or until resumed."""
    return replace(kept, suspended={**kept.suspended, entity_id: until})


def resume(kept: Kept, entity_id: str) -> Kept:
    """The client resumes a device: its hold or suspension ends and it is set afresh."""

    def without(table: Mapping[str, Any]) -> dict[str, Any]:
        return {other: value for other, value in table.items() if other != entity_id}

    return replace(
        kept, sent=without(kept.sent), paused=without(kept.paused), suspended=without(kept.suspended)
    )


# The attributes that are a device's settings. What it measures is not among them.
SETTINGS = (
    "temperature", "target_temp_low", "target_temp_high", "fan_mode", "swing_mode",
    "swing_horizontal_mode", "preset_mode", "humidity", "mode", "percentage",
    "oscillating", "direction",
)
_NOT_REPORTING = ("unavailable", "unknown")


def settings_changed(
    old_state: str | None, old_attributes: Mapping[str, Any],
    new_state: str | None, new_attributes: Mapping[str, Any],
) -> bool:
    """Whether a device's settings differ between two of its reports.

    A device going out of reach or coming back, and a change in what it
    measures, as the room's temperature, are not changes to its settings.
    """
    if old_state is None or new_state is None:
        return False
    if old_state in _NOT_REPORTING or new_state in _NOT_REPORTING:
        return False
    if old_state != new_state:
        return True
    return any(old_attributes.get(key) != new_attributes.get(key) for key in SETTINGS)
