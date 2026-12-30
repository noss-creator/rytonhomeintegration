"""What the house offers to Apple's Home app, and what a command from it means.

Siri controls only what is in Apple's Home app, so the house offers its
devices there itself, through a HomeKit bridge of its own (Nosson, 22
December 2026). A command from it is set as one from the app is, by the
house's own way of setting a device, and never past it.

Nothing here talks to Home Assistant or to HomeKit. It decides which devices
are offered and under which numbers, what each shows, what a command asks
the house for, and whether a command is refused.

Offered: lights, switches, shades, thermostats, gates and garage doors, and
the sensors Apple's Home app has a kind for.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

LIGHT = "light"
SWITCH = "switch"
SHADE = "shade"
THERMOSTAT = "thermostat"
# A gate or a garage door. Apple's Home app has one kind for both.
DOOR = "door"
TEMPERATURE = "temperature"
HUMIDITY = "humidity"
LIGHT_LEVEL = "light_level"
CONTACT = "contact"
MOTION = "motion"
OCCUPANCY = "occupancy"
SMOKE = "smoke"
LEAK = "leak"
CARBON_MONOXIDE = "carbon_monoxide"

# The sensors offered: those Apple's Home app has a kind for, by how Home
# Assistant classes them. Any other sensor, as an energy meter, is not offered.
_SENSORS = {
    ("sensor", "temperature"): TEMPERATURE,
    ("sensor", "humidity"): HUMIDITY,
    ("sensor", "illuminance"): LIGHT_LEVEL,
    ("binary_sensor", "door"): CONTACT,
    ("binary_sensor", "window"): CONTACT,
    ("binary_sensor", "opening"): CONTACT,
    ("binary_sensor", "garage_door"): CONTACT,
    ("binary_sensor", "motion"): MOTION,
    ("binary_sensor", "occupancy"): OCCUPANCY,
    ("binary_sensor", "presence"): OCCUPANCY,
    ("binary_sensor", "smoke"): SMOKE,
    ("binary_sensor", "moisture"): LEAK,
    ("binary_sensor", "carbon_monoxide"): CARBON_MONOXIDE,
}
SENSOR_KINDS = frozenset(_SENSORS.values())

# What each on/off sensor shows, as HomeKit names it, and whether as a number.
_DETECTS = {
    CONTACT: ("ContactSensorState", True),
    MOTION: ("MotionDetected", False),
    OCCUPANCY: ("OccupancyDetected", True),
    SMOKE: ("SmokeDetected", True),
    LEAK: ("LeakDetected", True),
    CARBON_MONOXIDE: ("CarbonMonoxideDetected", True),
}

# A thermostat's modes as HomeKit numbers them: off, heat, cool, and "auto",
# which is a thermostat keeping a range or choosing by itself.
_MODE_NUMBER = {"off": 0, "heat": 1, "cool": 2, "heat_cool": 3, "auto": 3}

# The kinds of entity offered, each with the kind of HomeKit accessory it is.
_KINDS = {"light": LIGHT, "switch": SWITCH, "input_boolean": SWITCH}

# HomeKit takes at most 150 accessories on one bridge, the bridge among them.
MAX_DEVICES = 149

# An accessory's number has to stay its own for as long as the bridge is
# paired: Apple's Home app keeps the room and the name it was given by that
# number. The bridge is 1.
FIRST_AID = 2


def kind_of(entity_id: str) -> str | None:
    """The kind of accessory an entity is offered as, or None where it is not offered."""
    return _KINDS.get(entity_id.split(".", 1)[0])


# The categories an owner chooses from for Siri, in the order shown.
CATEGORIES = (
    ("lights", "Lights"),
    ("switches", "Switches"),
    ("shades", "Shades"),
    ("thermostats", "Thermostats"),
    ("doors", "Gates and garage doors"),
    ("sensors", "Sensors"),
    ("settings", "Home settings"),
)
# One of the home's own settings, offered as a switch (see ``settings_offered``).
SETTING = "setting"
# A category that is in only once an owner ticks it. The settings are: "turn
# everything on" said to Siri switches every switch of Apple's Home, and so
# would start vacation mode and All off.
ASKED_FOR = frozenset({"settings"})
_CATEGORY_OF_KIND = {
    LIGHT: "lights", SWITCH: "switches", SHADE: "shades", THERMOSTAT: "thermostats", DOOR: "doors",
    SETTING: "settings",
}


def category_of(device: Mapping[str, Any]) -> str:
    """The category a device of the bridge is chosen under."""
    return _CATEGORY_OF_KIND.get(device.get("kind"), "sensors")


def category_of_entity(entity: Mapping[str, Any]) -> str | None:
    """The category of an entity as the house lists it, before it is known what kind of device it makes."""
    entity_id = str(entity.get("entity_id") or "")
    domain = entity_id.split(".", 1)[0]
    if domain == "cover":
        return "doors" if entity.get("off") == "doors" else "shades"
    if domain in ("sensor", "binary_sensor"):
        return "sensors"
    return {"light": "lights", "switch": "switches", "input_boolean": "switches", "climate": "thermostats"}.get(domain)


def is_chosen(
    entity_id: str,
    category: str | None,
    categories: Iterable[str] | None,
    added: Iterable[str] = (),
    left_out: Iterable[str] = (),
    hidden: Iterable[str] = (),
) -> bool:
    """Whether an owner's choices for Siri have a device offered to Apple's Home.

    These choices are Siri's own, made because Apple's Home takes only 149
    devices from one bridge, and they come before the home's setting that
    hides a device from voice control (Nosson, 23 December 2026: "this is
    siri specific and overrides the setting due to the 149 limit").

    ``categories`` are the categories ticked, or None where none was ever
    chosen: then every category is in, as every house starts (Nosson, 22
    December 2026: "everything should be on by default"). ``left_out`` are
    the devices taken out for Siri one by one and ``added`` those put in one
    by one: either is the last word for its device. For any other device,
    its category has to be ticked, and it is out where the home hides it
    from voice control (``hidden``).
    """
    if entity_id in set(left_out):
        return False
    if entity_id in set(added):
        return True
    return category_is_on(category, categories) and entity_id not in set(hidden)


def category_is_on(category: str | None, categories: Iterable[str] | None) -> bool:
    """Whether a category is ticked. With none ever chosen, every one is but those that are asked for."""
    if categories is None:
        return category not in ASKED_FOR
    return category in set(categories)


# A room's lights offered as one light have an id of their own, which is no entity's.
ROOM_LIGHTS = "ryton_room_lights."


def room_lights_id(room: Any) -> str:
    return f"{ROOM_LIGHTS}{room}"


def as_one(devices: Iterable[Mapping[str, Any]], rooms: Iterable[Any]) -> list[dict[str, Any]]:
    """The devices with the lights of each room in ``rooms`` made one light (Nosson, 23 December 2026).

    Made to bring the number of devices down, for Apple's limit: the room's
    lights that are chosen are offered as one dimmable light, "<room> Lights",
    in the place of the first of them. It is dimmable where any of them is.
    ``members`` are the lights it stands for. A room with one light chosen,
    or none, is left as it is.
    """
    rooms = set(rooms)
    lights: dict[Any, list[Mapping[str, Any]]] = {}
    for device in devices:
        if device.get("kind") == LIGHT and device.get("room") in rooms:
            lights.setdefault(device.get("room"), []).append(device)
    found: list[dict[str, Any]] = []
    done: set[Any] = set()
    for device in devices:
        room = device.get("room")
        if device.get("kind") != LIGHT or len(lights.get(room, ())) < 2:
            found.append(dict(device))
            continue
        if room in done:
            continue
        done.add(room)
        members = lights[room]
        found.append({
            "entity_id": room_lights_id(room),
            "room": room,
            "room_name": device.get("room_name") or "",
            "name": "Lights",
            "kind": LIGHT,
            "dimmable": any(member.get("dimmable") for member in members),
            "members": [
                {"entity_id": member["entity_id"], "kind": LIGHT, "dimmable": bool(member.get("dimmable"))}
                for member in members
            ],
        })
    return found


def in_one_light(devices: Iterable[Mapping[str, Any]], one_light: Iterable[Any]) -> set[str]:
    """The lights that are in because their room's lights are offered as one light.

    Every light of such a room is part of the one light, whatever was chosen
    for it by itself (Nosson, 27 December 2026: "the other lights in the room
    should turn on (meaning added to siri) and get grayed out"). A room with
    one light is not such a room.
    """
    rooms = set(one_light)
    lights: dict[Any, list[str]] = {}
    for device in devices:
        if device.get("kind") == LIGHT and device.get("room") in rooms:
            lights.setdefault(device.get("room"), []).append(device["entity_id"])
    return {entity for found in lights.values() if len(found) > 1 for entity in found}


def chosen(
    devices: Iterable[Mapping[str, Any]],
    categories: Iterable[str] | None,
    added: Iterable[str] = (),
    left_out: Iterable[str] = (),
    hidden: Iterable[str] = (),
    one_light: Iterable[Any] = (),
) -> tuple[list[dict[str, Any]], list[str]]:
    """Of every device that could be offered, those chosen, and those left out for want of room.

    ``one_light`` are the rooms whose lights are offered as one light.
    """
    devices = list(devices)
    as_one_light = in_one_light(devices, one_light)
    kept = as_one(
        [
            device for device in devices
            if device["entity_id"] in as_one_light
            or is_chosen(device["entity_id"], category_of(device), categories, added, left_out, hidden)
        ],
        one_light,
    )
    # The settings first, so that they are not the ones that do not fit.
    kept.sort(key=lambda device: device.get("kind") != SETTING)
    return kept[:MAX_DEVICES], [device["entity_id"] for device in kept[MAX_DEVICES:]]


def choices(
    devices: Iterable[Mapping[str, Any]],
    categories: Iterable[str] | None,
    added: Iterable[str] = (),
    left_out: Iterable[str] = (),
    hidden: Iterable[str] = (),
    one_light: Iterable[Any] = (),
) -> dict[str, Any]:
    """The owner's choices set out for the app: each category, then each device with whether it is in.

    A light that is in because its room's lights are one light is marked ``one``.
    ``light_rooms`` are the rooms with lights, each with how many of its
    lights are in and whether they are offered as one light; ``chosen`` is
    how many devices Apple's Home is offered, such a room's lights counted once.
    """
    devices = list(devices)
    one_light = set(one_light)
    as_one_light = in_one_light(devices, one_light)
    rows = [
        {
            "entity_id": device["entity_id"],
            "name": device.get("name") or device["entity_id"],
            "room": device.get("room_name") or "",
            "category": category_of(device),
            "on": device["entity_id"] in as_one_light
            or is_chosen(device["entity_id"], category_of(device), categories, added, left_out, hidden),
            # In by its room's one light: not its own to choose while that is on.
            **({"one": True} if device["entity_id"] in as_one_light else {}),
        }
        for device in devices
    ]
    return {
        "categories": [
            {
                "id": category,
                "name": name,
                "on": category_is_on(category, categories),
                "devices": sum(1 for row in rows if row["category"] == category),
                "in": sum(1 for row in rows if row["category"] == category and row["on"]),
            }
            for category, name in CATEGORIES
        ],
        "devices": rows,
        "light_rooms": [
            {**room, "one": room["id"] in one_light}
            for room in _light_rooms(devices, {row["entity_id"] for row in rows if row["on"]})
        ],
        "chosen": len(as_one(
            [device for device, row in zip(devices, rows) if row["on"]], one_light
        )),
        "most": MAX_DEVICES,
    }


def _light_rooms(devices: Iterable[Mapping[str, Any]], on: set[str]) -> list[dict[str, Any]]:
    rooms: dict[Any, dict[str, Any]] = {}
    for device in devices:
        if device.get("kind") != LIGHT:
            continue
        room = rooms.setdefault(
            device.get("room"),
            {"id": device.get("room"), "name": device.get("room_name") or "", "lights": 0, "in": 0},
        )
        room["lights"] += 1
        room["in"] += device["entity_id"] in on
    return list(rooms.values())


def members_show(device: Mapping[str, Any], states: Mapping[str, tuple[str | None, Mapping[str, Any]]]) -> dict[str, Any]:
    """What a room's lights show as one light: on where any is on, at the brightest one's level.

    ``states`` is each light's state and attributes, by its id.
    """
    values: dict[str, Any] = {"On": False}
    if device.get("dimmable"):
        values["Brightness"] = 0
    for member in device.get("members") or ():
        state, attributes = states.get(member["entity_id"], (None, {}))
        own = shows(member, state, attributes)
        if not own["On"]:
            continue
        values["On"] = True
        if device.get("dimmable"):
            # A light that is on and cannot be dimmed is at its full level.
            values["Brightness"] = max(values["Brightness"], own.get("Brightness", 100))
    return values


def members_asked(device: Mapping[str, Any], written: Mapping[str, Any]) -> list[dict[str, Any]]:
    """What a command to a room's one light asks of each of its lights, each as it can be set."""
    found = []
    for member in device.get("members") or ():
        action = asked(member, written)
        level = written.get("Brightness")
        if action is None and _is_number(level) and not member.get("dimmable"):
            # Dimmed to a level: a light that cannot be dimmed is on, and at nothing, off.
            action = {"state": "on" if level > 0 else "off"}
        if action is not None:
            found.append({"room": device.get("room"), "entity_id": member["entity_id"], "action": action})
    return found


def sensor_kind(entity_id: str, device_class: Any) -> str | None:
    """The kind of sensor an entity is offered as, or None where Apple's Home has none for it."""
    return _SENSORS.get((entity_id.split(".", 1)[0], device_class))


def offered(
    floors: Iterable[Mapping[str, Any]],
    hidden: Iterable[str] = (),
    classes: Mapping[str, Any] | None = None,
    sensors: Mapping[Any, Iterable[Mapping[str, Any]]] | None = None,
    limit: int | None = MAX_DEVICES,
) -> tuple[list[dict[str, Any]], list[str]]:
    """The devices offered, in the house's order, and those left out for want of room.

    ``floors`` are the house's floors with their rooms, as the house lists
    them. ``hidden`` are the entities an owner hid in the app for everyone,
    which are not offered. Each device is ``entity_id``, ``room`` (the room's
    id), ``room_name``, ``name``, ``kind`` and, for a light, ``dimmable``.

    A shade is a cover the house counts among the shades (``off`` of
    ``shades``): never a garage door, a gate or a door. A thermostat is a
    climate entity with a target temperature and a mode HomeKit has.

    ``classes`` is how Home Assistant classes each cover: a cover the house
    counts among the doors is offered where it is a gate or a garage door,
    and never a door of another kind. ``sensors`` are, by room id, the
    entities that only report (``entity_id``, ``name``, ``device_class``,
    ``unit``); those Apple's Home has a kind for are offered after every
    device that can be set, so that where the bridge is full it is sensors
    that are left out. With ``limit`` None, every device that could be
    offered is given, for an owner to choose from.
    """
    hidden = set(hidden)
    classes = classes or {}
    reporting: list[dict[str, Any]] = []
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for floor in floors:
        for room in floor.get("rooms") or []:
            for entity in room.get("entities") or []:
                entity_id = entity.get("entity_id")
                if not isinstance(entity_id, str) or entity_id in seen or entity_id in hidden:
                    continue
                more = _shade(entity) or _door(entity, classes.get(entity_id)) or _thermostat(entity)
                kind = more["kind"] if more else kind_of(entity_id)
                if kind is None:
                    continue
                seen.add(entity_id)
                device = {
                    "entity_id": entity_id,
                    "room": room.get("id"),
                    "room_name": str(room.get("name") or ""),
                    "name": str(entity.get("name") or entity_id),
                    "kind": kind,
                }
                if kind == LIGHT:
                    device["dimmable"] = bool(entity.get("dimmable"))
                if more:
                    device.update(more)
                found.append(device)
            for entity in (sensors or {}).get(room.get("id")) or []:
                entity_id = entity.get("entity_id")
                if not isinstance(entity_id, str) or entity_id in seen or entity_id in hidden:
                    continue
                kind = sensor_kind(entity_id, entity.get("device_class"))
                if kind is None:
                    continue
                seen.add(entity_id)
                device = {
                    "entity_id": entity_id,
                    "room": room.get("id"),
                    "room_name": str(room.get("name") or ""),
                    "name": str(entity.get("name") or entity_id),
                    "kind": kind,
                }
                if kind == TEMPERATURE:
                    device["fahrenheit"] = "F" in str(entity.get("unit") or "")
                reporting.append(device)
    found += reporting
    if limit is None:
        return found, []
    return found[:limit], [device["entity_id"] for device in found[limit:]]


def with_numbers(kept: Any, entity_ids: Iterable[str]) -> dict[str, int]:
    """Each entity's accessory number: the one it had, or the next one never used.

    A number is never given to another entity, also once its own is gone,
    since Apple's Home app would take the new device for the old one.
    """
    numbers = {
        entity_id: number
        for entity_id, number in (kept.items() if isinstance(kept, Mapping) else ())
        if isinstance(entity_id, str) and isinstance(number, int) and not isinstance(number, bool)
        and number >= FIRST_AID
    }
    following = max(numbers.values(), default=FIRST_AID - 1) + 1
    for entity_id in entity_ids:
        if entity_id not in numbers:
            numbers[entity_id] = following
            following += 1
    return numbers


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _shade(entity: Mapping[str, Any]) -> dict[str, Any] | None:
    """What is kept of a shade, or None where the entity is not one."""
    entity_id = str(entity.get("entity_id") or "")
    if entity_id.split(".", 1)[0] != "cover" or entity.get("off") != "shades":
        return None
    return {"kind": SHADE, "position": bool(entity.get("position"))}


def _door(entity: Mapping[str, Any], device_class: Any) -> dict[str, Any] | None:
    """What is kept of a gate or a garage door, or None where the entity is neither."""
    entity_id = str(entity.get("entity_id") or "")
    if entity_id.split(".", 1)[0] != "cover" or entity.get("off") != "doors":
        return None
    if device_class not in ("gate", "garage"):
        return None
    return {"kind": DOOR, "door": device_class}


def _thermostat(entity: Mapping[str, Any]) -> dict[str, Any] | None:
    """What is kept of a thermostat, from the settings the house describes it by, or None."""
    entity_id = str(entity.get("entity_id") or "")
    if entity_id.split(".", 1)[0] != "climate":
        return None
    controls = {
        control.get("key"): control
        for control in entity.get("controls") or []
        if isinstance(control, Mapping)
    }
    single, both = controls.get("temperature"), controls.get("temperature_range")
    limits = single or both
    if not limits or not all(_is_number(limits.get(key)) for key in ("min", "max")):
        return None
    modes: dict[int, str] = {}
    for option in (controls.get("hvac_mode") or {}).get("options") or []:
        mode = (option.get("data") or {}).get("hvac_mode") if isinstance(option, Mapping) else None
        number = _MODE_NUMBER.get(mode)
        # A thermostat with both combined modes: the one that keeps a range.
        if number is not None and (number not in modes or mode == "heat_cool"):
            modes[number] = mode
    if not modes:
        return None
    unit = str(limits.get("unit") or "")
    step = limits.get("step")
    return {
        "kind": THERMOSTAT,
        "modes": dict(sorted(modes.items())),
        "single": single is not None,
        "range": both is not None,
        "fahrenheit": "F" in unit,
        "unit": unit,
        "low": limits["min"],
        "high": limits["max"],
        "step": step if _is_number(step) and step > 0 else 1,
    }


def to_celsius(device: Mapping[str, Any], value: float) -> float:
    """A temperature of the house, as HomeKit takes every temperature: in °C."""
    celsius = (value - 32) * 5 / 9 if device.get("fahrenheit") else value
    return round(celsius, 1)


def from_celsius(device: Mapping[str, Any], celsius: float) -> float:
    """A temperature from HomeKit in the house's unit, on the thermostat's own step and within its limits."""
    value = celsius * 9 / 5 + 32 if device.get("fahrenheit") else celsius
    step = device.get("step") or 1
    value = round(round(value / step) * step, 2)
    value = max(device["low"], min(device["high"], value))
    return int(value) if float(value).is_integer() else value


def limits(device: Mapping[str, Any]) -> tuple[float, float]:
    """A thermostat's lowest and highest setting, in °C."""
    return to_celsius(device, device["low"]), to_celsius(device, device["high"])


def _shade_shows(state: str | None, attributes: Mapping[str, Any]) -> dict[str, Any]:
    place = attributes.get("current_position")
    if _is_number(place):
        place = int(max(0, min(100, round(place))))
    else:
        place = 0 if state == "closed" else 100 if state == "open" else 50
    if state == "opening":
        return {"CurrentPosition": place, "TargetPosition": 100, "PositionState": 1}
    if state == "closing":
        return {"CurrentPosition": place, "TargetPosition": 0, "PositionState": 0}
    return {"CurrentPosition": place, "TargetPosition": place, "PositionState": 2}


def _door_shows(state: str | None) -> dict[str, Any]:
    now = {"open": 0, "closed": 1, "opening": 2, "closing": 3}.get(state or "", 4)
    return {
        "CurrentDoorState": now,
        "TargetDoorState": 0 if now in (0, 2) else 1,
        "ObstructionDetected": False,
    }


def _sensor_shows(device: Mapping[str, Any], state: str | None) -> dict[str, Any]:
    """A sensor's reading. Nothing where it has none, so that the last one stays."""
    kind = device["kind"]
    if kind in _DETECTS:
        name, as_number = _DETECTS[kind]
        if state not in ("on", "off"):
            return {}
        return {name: int(state == "on") if as_number else state == "on"}
    try:
        reading = float(state)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return {}
    if reading != reading or reading in (float("inf"), float("-inf")):
        return {}
    if kind == TEMPERATURE:
        return {"CurrentTemperature": max(-270.0, min(1000.0, to_celsius(device, reading)))}
    if kind == HUMIDITY:
        return {"CurrentRelativeHumidity": max(0, min(100, round(reading)))}
    return {"CurrentAmbientLightLevel": max(0.0001, min(100000.0, round(reading, 4)))}


def _thermostat_shows(
    device: Mapping[str, Any], state: str | None, attributes: Mapping[str, Any]
) -> dict[str, Any]:
    modes = device["modes"]
    lowest, highest = limits(device)

    def shown(value: Any) -> float | None:
        if not _is_number(value):
            return None
        return max(lowest, min(highest, to_celsius(device, value)))

    mode = _MODE_NUMBER.get(state or "")
    if mode not in modes:
        # A mode HomeKit has none for, as fan only: off, where the thermostat has it.
        mode = 0 if 0 in modes else next(iter(modes))
    doing = {"heating": 1, "preheating": 1, "cooling": 2}.get(attributes.get("hvac_action"), 0)
    low, high = shown(attributes.get("target_temp_low")), shown(attributes.get("target_temp_high"))
    target = shown(attributes.get("temperature"))
    if target is None and low is not None and high is not None:
        target = round((low + high) / 2, 1)
    room = attributes.get("current_temperature")
    room = max(0.0, min(100.0, to_celsius(device, room))) if _is_number(room) else None
    if target is None:
        target = max(lowest, min(highest, room)) if room is not None else lowest
    values: dict[str, Any] = {
        "CurrentHeatingCoolingState": doing,
        "TargetHeatingCoolingState": mode,
        "CurrentTemperature": room if room is not None else target,
        "TargetTemperature": target,
    }
    if device.get("range"):
        values["HeatingThresholdTemperature"] = low if low is not None else target
        values["CoolingThresholdTemperature"] = high if high is not None else target
    return values


def shows(device: Mapping[str, Any], state: str | None, attributes: Mapping[str, Any]) -> dict[str, Any]:
    """What a device shows in Apple's Home app.

    ``On`` and, for a dimmable light, ``Brightness``. A shade: where it is,
    where it is going and which way. A thermostat: its mode, what it is doing,
    the room's temperature and its target, every temperature in °C.
    """
    if device.get("kind") == SHADE:
        return _shade_shows(state, attributes)
    if device.get("kind") == THERMOSTAT:
        return _thermostat_shows(device, state, attributes)
    if device.get("kind") == DOOR:
        return _door_shows(state)
    if device.get("kind") in SENSOR_KINDS:
        return _sensor_shows(device, state)
    on = state == "on"
    values: dict[str, Any] = {"On": on}
    if device.get("kind") == LIGHT and device.get("dimmable"):
        level = attributes.get("brightness")
        if on and isinstance(level, (int, float)) and not isinstance(level, bool):
            # A light that is on is never shown at 0%.
            values["Brightness"] = max(1, min(100, round(level * 100 / 255)))
        elif not on:
            values["Brightness"] = 0
    return values


def is_reachable(state: str | None, device: Mapping[str, Any] | None = None, refused: bool = False) -> bool:
    """Whether the device answers at all.

    A sensor with no reading does not answer. Nor does any sensor while
    commands are refused: on Shabbos and Yom Tov a sensor's reading is not
    given either (Nosson, 22 December 2026, "Refuse everything").
    """
    if device is not None and device.get("kind") in SENSOR_KINDS:
        return not refused and state not in (None, "unavailable", "unknown")
    return state not in (None, "unavailable")


def _shade_asked(device: Mapping[str, Any], written: Mapping[str, Any]) -> dict[str, Any] | None:
    place = written.get("TargetPosition")
    if not _is_number(place):
        return None
    if place >= 100:
        return {"state": "open"}
    if place <= 0:
        return {"state": "closed"}
    if device.get("position"):
        return {"position": int(round(place))}
    # A shade that only opens and closes goes to the nearer end.
    return {"state": "open" if place >= 50 else "closed"}


def thermostat_commands(
    device: Mapping[str, Any],
    mode: str | None,
    target: Any,
    low: Any,
    high: Any,
    attributes: Mapping[str, Any],
) -> dict[str, Any] | None:
    """A thermostat's setting, as its own commands, from a mode and temperatures in its own unit.

    ``mode`` is Home Assistant's name of it, or None where none was said.
    The two ends of a range go together: the one not said stays as the
    thermostat has it. None where nothing can be set.
    """
    commands: list[dict[str, Any]] = []
    unit = f" {device['unit']}" if device.get("unit") else ""
    if mode is not None:
        commands.append({
            "key": "hvac_mode", "service": "set_hvac_mode", "data": {"hvac_mode": mode},
            "says": f"Mode: {mode.replace('_', ' ').capitalize()}",
            "expect": {"states": [mode]},
        })
    if _is_number(target) and device.get("single") and mode != "heat_cool":
        commands.append({
            "key": "temperature", "service": "set_temperature", "data": {"temperature": target},
            "says": f"Target temperature: {target}{unit}",
            "expect": {"attribute": "temperature", "value": target, "tolerance": 0.5},
        })
    if device.get("range") and (_is_number(low) or _is_number(high)):
        low = low if _is_number(low) else attributes.get("target_temp_low")
        high = high if _is_number(high) else attributes.get("target_temp_high")
        if _is_number(low) and _is_number(high) and low <= high:
            commands.append({
                "key": "temperature_range", "service": "set_temperature",
                "data": {"target_temp_low": low, "target_temp_high": high},
                "says": f"Low and high temperature: {low} to {high}{unit}",
                "expect": {"all": [
                    {"attribute": "target_temp_low", "value": low, "tolerance": 0.5},
                    {"attribute": "target_temp_high", "value": high, "tolerance": 0.5},
                ]},
            })
    return {"set": commands} if commands else None


def _thermostat_asked(
    device: Mapping[str, Any], written: Mapping[str, Any], attributes: Mapping[str, Any]
) -> dict[str, Any] | None:
    def ours(value: Any) -> Any:
        return from_celsius(device, value) if _is_number(value) else None

    return thermostat_commands(
        device,
        device["modes"].get(written.get("TargetHeatingCoolingState")),
        ours(written.get("TargetTemperature")),
        ours(written.get("HeatingThresholdTemperature")),
        ours(written.get("CoolingThresholdTemperature")),
        attributes,
    )


def asked(
    device: Mapping[str, Any],
    written: Mapping[str, Any],
    attributes: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """The setting a command from Apple's Home app asks the house for, as an automation's.

    ``written`` is what was written: ``On``, ``Brightness`` or both. A light
    dimmed to nothing is switched off. A dimmable light switched on with no
    level comes on at 100%, as from the app. None where nothing was asked.

    A shade is opened, closed or sent to a place. A thermostat is given a
    mode, a temperature or both, as its own commands; ``attributes`` are the
    thermostat's as it stands, for the end of a range that was not said.
    """
    if device.get("kind") == SHADE:
        return _shade_asked(device, written)
    if device.get("kind") == THERMOSTAT:
        return _thermostat_asked(device, written, attributes or {})
    if device.get("kind") == DOOR:
        target = written.get("TargetDoorState")
        return {"state": "open"} if target == 0 else {"state": "closed"} if target == 1 else None
    if device.get("kind") in SENSOR_KINDS:
        return None
    on = written.get("On")
    level = written.get("Brightness")
    dims = device.get("kind") == LIGHT and device.get("dimmable")
    if not dims or not isinstance(level, (int, float)) or isinstance(level, bool):
        level = None
    if on is not None and not on:
        return {"state": "off"}
    if level is not None:
        if level <= 0:
            return {"state": "off"}
        return {"state": "on", "brightness_pct": int(min(100, round(level)))}
    if on:
        return {"state": "on", "brightness_pct": 100} if dims else {"state": "on"}
    return None


def is_refused(now: datetime, rest: Mapping[str, Any] | None) -> bool:
    """Whether a command at ``now`` is refused: it is Shabbos or Yom Tov.

    From candle lighting, or when Shabbos starts in the house on an early
    week, until havdalah of the run's last day, every command is refused,
    and no house can be set otherwise (Nosson, 22 December 2026). ``rest`` is
    what the house last worked out: ``resting`` with ``until``, and
    ``starts`` where it is to start later today. Where the house could not
    work it out (None), every command is refused: a house that cannot tell
    whether it is Shabbos does not act as if it were not.
    """
    if rest is None:
        return True
    until = rest.get("until")
    if rest.get("resting"):
        return until is None or now < until
    starts = rest.get("starts")
    return starts is not None and now >= starts


def with_shabbos_start(rest: Mapping[str, Any] | None, shabbos_start: datetime | None) -> dict[str, Any] | None:
    """``rest`` with its start moved to when Shabbos starts in the house, on an early week."""
    if rest is None:
        return None
    starts = rest.get("starts")
    if not rest.get("resting") and starts is not None and shabbos_start is not None:
        starts = min(starts, shabbos_start)
    return {**rest, "starts": starts}


_BASE36 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def pairing_link(code: str, category: int, setup_id: str) -> str:
    """The link a pairing QR code holds, as HomeKit sets it out.

    Worked out here, so that no further library is needed for it: the
    accessory's category, that it is reached over the network, and the
    pairing code, as one number in base 36, then the bridge's set-up id.
    """
    payload = (category & 0xFF) << 31 | 2 << 27 | (int(code.replace("-", "")) & 0x7FFFFFF)
    digits = ""
    while payload:
        payload, digit = divmod(payload, 36)
        digits = _BASE36[digit] + digits
    return "X-HM://" + digits.rjust(9, "0") + setup_id


def named(device: Mapping[str, Any]) -> str:
    """A device's name in Apple's Home app: its room's name, then its own.

    Apple's Home app asks for each device's room without saying which device
    it means, and a bridge cannot tell it the room (Nosson, 23 December
    2026). A name that already starts with its room's name is left as it is.
    """
    name = str(device.get("name") or "").strip()
    room = str(device.get("room_name") or "").strip()
    if not room or name.casefold().startswith(room.casefold()):
        return name
    return f"{room} {name}"


def listed(devices: Iterable[Mapping[str, Any]], numbers: Mapping[str, int]) -> list[dict[str, Any]]:
    """The devices in the order of their numbers, each with its room, to follow while setting up."""
    rows = [
        {
            "number": numbers.get(device["entity_id"]),
            "room": device.get("room_name") or "",
            "name": named(device),
            "entity_id": device["entity_id"],
        }
        for device in devices
    ]
    return sorted(rows, key=lambda row: (row["number"] is None, row["number"] or 0))


# The home's own settings as switches (Nosson, 30 December 2026: "making any one off
# shortcuts that don't need more input into settings in apple home"). Siri switches a
# device of Apple's Home by its plain name, where a shortcut's wording was not heard
# right. Each has an id of its own, which is no entity's.
SETTINGS = "ryton_setting."
ALL_OFF_SETTING = f"{SETTINGS}all_off"
VACATION_SETTING = f"{SETTINGS}vacation"
VACATION_SHABBOS_SETTING = f"{SETTINGS}vacation_shabbos"
EARLY_SHABBOS_SETTING = f"{SETTINGS}early_shabbos"
WARMER_MORNINGS_SETTING = f"{SETTINGS}warmer_mornings"
MEAL_SETTING = f"{SETTINGS}meal_"
# The meals that are a switch: the coming one of each. A day's own seuda is not.
_MEAL_NAMES = (
    ("night", "Night meal away"),
    ("day", "Day meal away"),
    ("shalosh_seudos", "Shalosh seudos away"),
)
_SETTING_NAMES = (
    (ALL_OFF_SETTING, "All off"),
    (VACATION_SETTING, "Vacation mode"),
    (VACATION_SHABBOS_SETTING, "Vacation for Shabbos"),
    (EARLY_SHABBOS_SETTING, "Early Shabbos"),
    (WARMER_MORNINGS_SETTING, "Warmer mornings"),
    *((f"{MEAL_SETTING}{meal}", name) for meal, name in _MEAL_NAMES),
)


def settings_offered(climate: bool = True) -> list[dict[str, Any]]:
    """The home's settings as devices of the bridge. Warmer mornings only in a home that runs climate."""
    return [
        {"entity_id": setting, "name": name, "kind": SETTING, "room": None, "room_name": ""}
        for setting, name in _SETTING_NAMES
        if climate or setting != WARMER_MORNINGS_SETTING
    ]


def _coming_meal(view: Mapping[str, Any], meal: str) -> Mapping[str, Any] | None:
    return next(
        (m for m in view.get("meals") or () if isinstance(m, Mapping) and m.get("meal") == meal),
        None,
    )


def settings_stand(view: Mapping[str, Any]) -> dict[str, bool]:
    """Whether each setting is on now, from what the house shows the app.

    Vacation mode is on where it is on with no end, and Vacation for Shabbos
    where it is on with an end. A meal's switch is the coming meal of its kind.
    """
    away = view.get("away") if isinstance(view.get("away"), Mapping) else None
    shabbos = view.get("shabbos") if isinstance(view.get("shabbos"), Mapping) else {}
    climate = view.get("climate") if isinstance(view.get("climate"), Mapping) else {}
    client = climate.get("client") if isinstance(climate.get("client"), Mapping) else {}
    stands = {
        ALL_OFF_SETTING: any(
            isinstance(change, Mapping) and change.get("kind") == "hold" and change.get("by") == "all_off"
            for change in view.get("changes") or ()
        ),
        VACATION_SETTING: bool(away and away.get("no_end")),
        VACATION_SHABBOS_SETTING: bool(away and not away.get("no_end")),
        EARLY_SHABBOS_SETTING: bool(shabbos.get("early")),
        WARMER_MORNINGS_SETTING: bool(client.get("wake_up")),
    }
    for meal, _name in _MEAL_NAMES:
        coming = _coming_meal(view, meal)
        stands[f"{MEAL_SETTING}{meal}"] = bool(coming and coming.get("out"))
    return stands


def setting_asked(setting: str, on: bool, view: Mapping[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """What a setting's switch asks the house for, as a spoken request: what to do and with what.

    None where it cannot be done from a switch: Early Shabbos cannot be
    switched on, since it needs a time, and a meal with none coming.
    Vacation mode is started without being asked back: a switch cannot ask.
    """
    if setting == ALL_OFF_SETTING:
        return ("all_off" if on else "cancel_all_off", {})
    if setting == VACATION_SETTING:
        return ("away_on", {"confirmed": True}) if on else ("end_away", {})
    if setting == VACATION_SHABBOS_SETTING:
        return ("away_on", {"until": "motzei", "confirmed": True}) if on else ("end_away", {})
    if setting == EARLY_SHABBOS_SETTING:
        return None if on else ("early_shabbos", {"cancel": "1"})
    if setting == WARMER_MORNINGS_SETTING:
        return ("wake_up", {} if on else {"off": "1"})
    if setting.startswith(MEAL_SETTING):
        coming = _coming_meal(view, setting[len(MEAL_SETTING):])
        if coming is None:
            return None
        given = {"meal": coming.get("meal"), "date": coming.get("date")}
        return ("meal", given if on else {**given, "home": "1"})
    return None
