"""Climate: the house's setup of the calculator, as the schedule holds it.

The schedule's ``climate`` holds the house's settings and each climate
device with its own. Everything in it is in the house's own unit of
temperature; it is turned into °F here, which the calculator works in.

Nothing here talks to Home Assistant.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import time, timedelta
from typing import Any

from .climate_calc import (
    FLOOR,
    FLOOR_HELPER,
    KINDS,
    OTHER,
    PRESET_NAMES,
    PRESETS,
    RADIATOR,
    SPLIT,
    STANDARD,
    STRENGTHS,
    SWITCH_COOL,
    SWITCH_HEAT,
    TYPES,
    ZONE,
    Device,
    House,
    Preset,
    to_fahrenheit,
)
from .time_resolver import ScheduleError

# The version of ``climate`` this is. One without it is the climate rules of
# before 2 December 2026, which no longer run.
VERSION = 2

DEHUMIDIFIER = "dehumidifier"
HUMIDIFIER = "humidifier"
FAN = "fan"
THERMOSTATS = (SPLIT, ZONE, FLOOR, FLOOR_HELPER, RADIATOR)
SWITCHES = (SWITCH_HEAT, SWITCH_COOL)
# Every kind of climate device, with its name.
ALL_KINDS: Mapping[str, str] = {
    **KINDS,
    DEHUMIDIFIER: "Dehumidifier",
    HUMIDIFIER: "Humidifier",
    FAN: "Fan that helps with cooling",
}
# The kinds each sort of entity can be, the first being what it starts as.
KINDS_OF: Mapping[str, tuple[str, ...]] = {
    "climate": THERMOSTATS,
    "humidifier": (HUMIDIFIER, DEHUMIDIFIER),
    "fan": (FAN,),
    "switch": (SWITCH_HEAT, SWITCH_COOL, DEHUMIDIFIER, HUMIDIFIER),
    "input_boolean": (SWITCH_HEAT, SWITCH_COOL, DEHUMIDIFIER, HUMIDIFIER),
}
# The settings each kind of device takes, which the form draws, and no others.
# Cold walls and wind are the house's alone: no device is offered its own.
_HEATS_AND_COOLS = (
    "type", "presets", "night", "moments", "head_start",
    "temperature_sensor", "humidity_sensor", "pause",
)
FIELDS_OF: Mapping[str, tuple[str, ...]] = {
    **{kind: (*_HEATS_AND_COOLS, "system") for kind in THERMOSTATS},
    **{kind: _HEATS_AND_COOLS for kind in SWITCHES},
    DEHUMIDIFIER: ("temperature_sensor", "humidity_sensor", "pause"),
    HUMIDIFIER: ("humidity_target", "humidity_sensor", "pause"),
    FAN: ("type", "presets", "night", "moments", "temperature_sensor", "pause"),
}


def needs_of(domain: str, kind: str) -> tuple[str, ...]:
    """The sensors a device of this kind cannot run without.

    A thermostat reads its own temperature, and a humidifier or dehumidifier
    that is one in Home Assistant its own humidity. A plain switch reads nothing.
    """
    needs: list[str] = []
    if kind in SWITCHES or kind in (FAN, DEHUMIDIFIER):
        needs.append("temperature_sensor")
    if kind in (DEHUMIDIFIER, HUMIDIFIER) and domain != "humidifier":
        needs.append("humidity_sensor")
    return tuple(needs)


# The sorts of entity that start in Climate. A fan and a switch are moved in.
STARTS_IN_CLIMATE = frozenset({"climate", "humidifier"})

CELSIUS = "°C"
FAHRENHEIT = "°F"

SHORTEST_PAUSE_HOURS = 1
LONGEST_PAUSE_HOURS = 168

_ENTITY_ID = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")
_ROOM_ID = re.compile(r"^[a-z0-9_]{1,80}$")


@dataclass(frozen=True)
class Unit:
    """One climate device as the schedule has it."""

    entity_id: str
    kind: str
    # The room it is tied to: whose Night, Morning and switch it goes by.
    room: str | None
    device: Device
    # The least head start before Morning, in minutes.
    head_start: float = 30.0
    # Minutes after its room's Night that it goes to night (below zero, before).
    night_minutes: int = 0
    morning_minutes: int = 0
    temperature_sensor: str | None = None
    humidity_sensor: str | None = None
    pause: timedelta = timedelta(hours=SHORTEST_PAUSE_HOURS)
    # The shared-mode system it belongs to, by a name the installer gave.
    system: str | None = None
    # A humidifier's own target, where it has one.
    humidity_target: float | None = None

    @property
    def central(self) -> bool:
        return self.device.type == "central"


@dataclass(frozen=True)
class Setup:
    """A house's climate setup."""

    house: House
    units: Mapping[str, Unit] = field(default_factory=dict)
    # The house's outdoor sensor, and the weather service Home Assistant has.
    outdoor: str | None = None
    weather: str | None = None
    celsius: bool = False
    # Seconds between one device's command and the next.
    command_pause: float = 2.0
    # For a date with no Night or no Morning.
    fallback_night: time = time(23, 0)
    fallback_morning: time = time(7, 0)


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value


class _Reader:
    """Reads numbers in the house's unit and gives them in °F."""

    def __init__(self, celsius: bool) -> None:
        self.celsius = celsius

    def temperature(self, value: float) -> float:
        return to_fahrenheit(value) if self.celsius else float(value)

    def degrees(self, value: float) -> float:
        return value * 9 / 5 if self.celsius else float(value)

    def number(self, body: Mapping[str, Any], key: str, default: Any, low: float, high: float, what: str) -> Any:
        value = body.get(key, default)
        if value is default:
            return default
        if not _number(value) or not low <= value <= high:
            raise ScheduleError(f"Climate: {what} is not understood")
        return float(value)

    def preset(self, value: Any, what: str) -> Preset | None:
        if value is None:
            return None
        if isinstance(value, str):
            if value not in PRESETS:
                raise ScheduleError(f"Climate: {value!r} is not a preset")
            return value
        if isinstance(value, Mapping) and _number(value.get("low")) and _number(value.get("high")):
            low, high = self.temperature(value["low"]), self.temperature(value["high"])
            if not 40 <= low <= high <= 95:
                raise ScheduleError(f"Climate: the custom {what} preset is out of range")
            return (low, high)
        raise ScheduleError(f"Climate: the {what} preset is not understood")

    def strength(self, value: Any, what: str) -> str | None:
        if value is None:
            return None
        if value not in STRENGTHS:
            raise ScheduleError(f"Climate: {what} is off, normal or strong")
        return value


def _clock(value: Any, default: time, what: str) -> time:
    if value is None:
        return default
    try:
        found = time.fromisoformat(value)
    except (TypeError, ValueError):
        raise ScheduleError(f"Climate: the {what} is not a clock time") from None
    return found.replace(tzinfo=None)


def _entity(value: Any, domains: tuple[str, ...], what: str) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not _ENTITY_ID.match(value) or value.split(".", 1)[0] not in domains:
        raise ScheduleError(f"Climate: {what} is not understood")
    return value


def _read_house(body: Any, read: _Reader) -> House:
    if body is None:
        body = {}
    if not isinstance(body, Mapping):
        raise ScheduleError("Climate: the house's settings are not understood")
    limit = body.get("weather_limit", 3 if not read.celsius else 3 * 5 / 9)
    if limit is not None and (not _number(limit) or not 0 <= read.degrees(limit) <= 20):
        raise ScheduleError("Climate: the weather limit is not understood")

    def degrees(key: str, default: float, most: float, what: str) -> float:
        value = body.get(key)
        if value is None:
            return default
        if not _number(value) or not 0 <= read.degrees(value) <= most:
            raise ScheduleError(f"Climate: {what} is not understood")
        return read.degrees(value)

    def outdoors(key: str, default: float, what: str) -> float:
        value = body.get(key)
        if value is None:
            return default
        if not _number(value) or not 20 <= read.temperature(value) <= 100:
            raise ScheduleError(f"Climate: {what} is not understood")
        return read.temperature(value)

    away_heat = body.get("away_heat_below")
    if away_heat is not None:
        if not _number(away_heat) or not 35 <= read.temperature(away_heat) <= 80:
            raise ScheduleError("Climate: the away heating temperature is not understood")
        away_heat = read.temperature(away_heat)
    away_dry = read.number(body, "away_dry_above", None, 20, 95, "the away humidity")
    hours = read.number(body, "between_hours", 2.0, 0, 24, "the time between heating and cooling")
    return House(
        heat_preset=read.preset(body.get("heat_preset"), "heating") or STANDARD,
        cool_preset=read.preset(body.get("cool_preset"), "cooling") or STANDARD,
        walls=read.strength(body.get("walls"), "cold walls") or "normal",
        wind=read.strength(body.get("wind"), "wind") or "normal",
        weather_limit=None if limit is None else read.degrees(limit),
        heat_cutoff=outdoors("heat_cutoff", 65.0, "the heating cutoff"),
        cold_room=degrees("cold_room", 3.0, 20, "the cold-room exception"),
        cool_cutoff=outdoors("cool_cutoff", 62.0, "the AC cutoff"),
        warm_room=degrees("warm_room", 3.0, 20, "the warm-room exception"),
        between=timedelta(hours=hours),
        gap=degrees("gap", 3.0, 15, "the gap between the targets"),
        floor_helper_gap=degrees("floor_helper_gap", 1.5, 10, "the radiant floor's gap"),
        radiator_early=degrees("radiator_early", 0.5, 5, "the radiators' early stop"),
        client_limit=degrees("client_limit", 4.0, 6, "the client's limit"),
        away_heat_below=away_heat,
        away_dry_above=away_dry,
        humidity_target=read.number(body, "humidity_target", 40.0, 10, 70, "the humidity target"),
    )


def _read_unit(entity_id: Any, body: Any, read: _Reader) -> Unit:
    if not isinstance(entity_id, str) or not _ENTITY_ID.match(entity_id):
        raise ScheduleError(f"Climate: {entity_id!r} is not an entity")
    if not isinstance(body, Mapping):
        raise ScheduleError(f"Climate: {entity_id} is not understood")
    kinds = KINDS_OF.get(entity_id.split(".", 1)[0])
    if kinds is None:
        raise ScheduleError(f"Climate: {entity_id} is not a kind of entity climate can drive")
    kind = body.get("kind", kinds[0])
    if kind not in kinds:
        raise ScheduleError(f"Climate: {entity_id} cannot be {kind!r}")
    type_ = body.get("type", OTHER)
    if type_ not in TYPES:
        raise ScheduleError(f"Climate: {entity_id} has a type that is not understood")
    room = body.get("room")
    if room is not None and (not isinstance(room, str) or not _ROOM_ID.match(room)):
        raise ScheduleError(f"Climate: the room of {entity_id} is not understood")

    def night(key: str) -> float | None:
        value = body.get(key)
        if value is None:
            return None
        if not _number(value) or not -15 <= read.degrees(value) <= 15:
            raise ScheduleError(f"Climate: a night amount of {entity_id} is not understood")
        return read.degrees(value)

    def minutes(key: str) -> int:
        value = body.get(key, 0)
        if isinstance(value, bool) or not isinstance(value, int) or not -720 <= value <= 720:
            raise ScheduleError(f"Climate: the minutes of {entity_id} are not understood")
        return value

    temperature_sensor = _entity(
        body.get("temperature_sensor"), ("sensor",), f"the temperature sensor of {entity_id}"
    )
    if kind in SWITCHES and temperature_sensor is None:
        raise ScheduleError(f"Climate: {entity_id} is on a plain switch and has no room sensor")
    system = body.get("system")
    if system is not None and (not isinstance(system, str) or not 0 < len(system) <= 60):
        raise ScheduleError(f"Climate: the system of {entity_id} is not understood")
    hours = read.number(
        body, "pause_hours", float(SHORTEST_PAUSE_HOURS), SHORTEST_PAUSE_HOURS, LONGEST_PAUSE_HOURS,
        f"the hours a change by hand holds on {entity_id}",
    )
    return Unit(
        entity_id=entity_id,
        kind=kind,
        room=room,
        device=Device(
            type=type_,
            kind=kind if kind in KINDS else SPLIT,
            heat_preset=read.preset(body.get("heat_preset"), "heating"),
            cool_preset=read.preset(body.get("cool_preset"), "cooling"),
            walls=read.strength(body.get("walls"), "cold walls"),
            wind=read.strength(body.get("wind"), "wind"),
            night_heat=night("night_heat"),
            night_cool=night("night_cool"),
            can_heat=kind != SWITCH_COOL,
            can_cool=kind != SWITCH_HEAT,
        ),
        head_start=read.number(body, "head_start", 30.0, 0, 180, f"the head start of {entity_id}"),
        night_minutes=minutes("night_minutes"),
        morning_minutes=minutes("morning_minutes"),
        temperature_sensor=temperature_sensor,
        humidity_sensor=_entity(
            body.get("humidity_sensor"), ("sensor",), f"the humidity sensor of {entity_id}"
        ),
        pause=timedelta(hours=hours),
        system=system if kind in THERMOSTATS else None,
        humidity_target=read.number(
            body, "humidity_target", None, 10, 70, f"the humidity target of {entity_id}"
        ),
    )


def read_setup(schedule: Mapping[str, Any] | None) -> Setup | None:
    """Return the schedule's climate setup, or None when it has none.

    The climate rules of before, which have no ``version``, are no setup.
    Raises ScheduleError when anything in it is not understood: the whole
    of climate is then refused, and the rest of the schedule runs.
    """
    body = (schedule or {}).get("climate")
    if not isinstance(body, Mapping) or body.get("version") != VERSION:
        return None
    unit = body.get("unit", FAHRENHEIT)
    if unit not in (FAHRENHEIT, CELSIUS):
        raise ScheduleError("Climate: the unit of temperature is not understood")
    read = _Reader(unit == CELSIUS)
    listed = body.get("devices", {})
    if not isinstance(listed, Mapping):
        raise ScheduleError("Climate: the devices are not understood")
    pause = body.get("command_pause", 2)
    if not _number(pause) or not 0 <= pause <= 60:
        raise ScheduleError("Climate: the pause between commands is not understood")
    return Setup(
        house=_read_house(body.get("house"), read),
        units={entity_id: _read_unit(entity_id, one, read) for entity_id, one in listed.items()},
        outdoor=_entity(body.get("outdoor"), ("sensor",), "the outdoor sensor"),
        weather=_entity(body.get("weather"), ("weather",), "the weather service"),
        celsius=read.celsius,
        command_pause=float(pause),
        fallback_night=_clock(body.get("fallback_night"), time(23, 0), "fallback night time"),
        fallback_morning=_clock(body.get("fallback_morning"), time(7, 0), "fallback morning time"),
    )


def is_climate_device(schedule: Mapping[str, Any] | None, entity_id: str) -> bool:
    """Whether the schedule's climate drives an entity. Unreadable climate drives none."""
    try:
        setup = read_setup(schedule)
    except ScheduleError:
        return False
    return setup is not None and entity_id in setup.units


def climate_options(temperature_unit: str) -> dict[str, Any]:
    """The calculator's presets, types and kinds, for the form to draw.

    Every temperature is in the house's own unit, and each amount of
    degrees too. The form knows none of these by itself.
    """
    celsius = temperature_unit == CELSIUS

    def temperature(fahrenheit: float) -> float:
        return round((fahrenheit - 32) * 5 / 9, 1) if celsius else fahrenheit

    def degrees(fahrenheit: float) -> float:
        return round(fahrenheit * 5 / 9, 1) if celsius else fahrenheit

    defaults = House()
    return {
        "version": VERSION,
        "unit": CELSIUS if celsius else FAHRENHEIT,
        "presets": [
            {
                "id": preset,
                "name": PRESET_NAMES[preset],
                "heat": [temperature(four[0]), temperature(four[1])],
                "cool": [temperature(four[2]), temperature(four[3])],
            }
            for preset, four in PRESETS.items()
        ],
        "types": [
            {"id": type_, "name": name, "night_heat": degrees(heat), "night_cool": degrees(cool)}
            for type_, (name, heat, cool) in TYPES.items()
        ],
        "kinds": {
            domain: [
                {
                    "id": kind,
                    "name": ALL_KINDS[kind],
                    "fields": list(FIELDS_OF[kind]),
                    "needs": list(needs_of(domain, kind)),
                }
                for kind in kinds
            ]
            for domain, kinds in KINDS_OF.items()
        },
        "strengths": list(STRENGTHS),
        "defaults": {
            "weather_limit": degrees(defaults.weather_limit or 0),
            "heat_cutoff": temperature(defaults.heat_cutoff),
            "cold_room": degrees(defaults.cold_room),
            "cool_cutoff": temperature(defaults.cool_cutoff),
            "warm_room": degrees(defaults.warm_room),
            "between_hours": defaults.between.total_seconds() / 3600,
            "gap": degrees(defaults.gap),
            "floor_helper_gap": degrees(defaults.floor_helper_gap),
            "radiator_early": degrees(defaults.radiator_early),
            "client_limit": degrees(defaults.client_limit),
            "humidity_target": defaults.humidity_target,
            "command_pause": 2,
            "head_start": 30,
            "pause_hours": SHORTEST_PAUSE_HOURS,
            "fallback_night": "23:00",
            "fallback_morning": "07:00",
        },
    }
