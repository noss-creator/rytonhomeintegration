"""The decisions of the sync with the website, with no network and no Home Assistant.

The house only ever fetches a schedule. Whatever arrives is checked here
before it is allowed to replace the one the house is running.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from typing import Any

from .climate_setup import KINDS_OF, STARTS_IN_CLIMATE, climate_options
from .day_list import check_schedule
from .time_resolver import ScheduleError

# The kinds of entity a schedule can set.
SCHEDULABLE_DOMAINS = (
    "light", "switch", "cover", "select", "input_select", "input_boolean", "fan",
    "scene",
)


def accept_schedule(
    fetched: Any, house_id: str, have_revision: int | None
) -> dict[str, Any]:
    """Return ``fetched`` if the house may run it, or raise ScheduleError.

    It must be a schedule in a format the engine knows, belong to this
    house, and be newer than the one the house has.
    """
    if not isinstance(fetched, Mapping):
        raise ScheduleError("The website did not send a schedule")
    check_schedule(fetched)
    if str(fetched.get("house_id")) != str(house_id):
        raise ScheduleError("The schedule belongs to another house")
    revision = fetched.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
        raise ScheduleError("The schedule has no revision number")
    if have_revision is not None and revision <= have_revision:
        raise ScheduleError(
            f"The schedule (revision {revision}) is not newer than the house's "
            f"(revision {have_revision})"
        )
    return dict(fetched)


# Kinds of entity that are simply switched on and off.
# Not plain switches (Nosson, 20 December 2026): to the house a refrigerator's power and
# a boiler are switches like any other, and vacation mode must never switch those off.
ON_OFF_DOMAINS = ("light", "input_boolean", "fan")


def rooms_with(inventory: Mapping[str, Any], domains: Collection[str]) -> dict[str, list[str]]:
    """Each room of the house with its entities of the kinds given."""
    rooms = [
        room
        for floor in [*inventory.get("floors", []), {"rooms": inventory.get("rooms_with_no_floor", [])}]
        for room in floor.get("rooms", [])
    ]
    return {
        room["id"]: [
            entity["entity_id"]
            for entity in room.get("entities", [])
            if entity["entity_id"].split(".", 1)[0] in domains
        ]
        for room in rooms
    }


# What "everything off" can switch off, by category (Nosson, 21 December 2026). The
# form draws these as the house sends them and builds none in.
OFF_CATEGORIES = (
    ("lights", "Lights"),
    ("fans", "Fans"),
    ("helpers", "On/off helpers"),
    ("switches", "Switches"),
    ("media", "Media players"),
    ("shades", "Shades"),
    ("doors", "Garage doors and gates"),
)
# What goes off in a house whose settings do not say: as before the settings had it.
DEFAULT_OFF = ("lights", "fans", "helpers")
_OFF_BY_DOMAIN = {
    "light": "lights",
    "fan": "fans",
    "input_boolean": "helpers",
    "switch": "switches",
    "media_player": "media",
}
_DOOR_CLASSES = ("garage", "gate", "door")


def off_category(entity_id: str, device_class: str | None = None) -> str | None:
    """The category of an entity for "everything off", or None where it is in none."""
    domain = entity_id.split(".", 1)[0]
    if domain == "cover":
        return "doors" if device_class in _DOOR_CLASSES else "shades"
    return _OFF_BY_DOMAIN.get(domain)


def on_off_rooms(
    inventory: Mapping[str, Any], away_off: Mapping[str, Any] | None = None
) -> dict[str, list[str]]:
    """Each room of the house with the entities "everything off" switches off.

    ``away_off`` is the house setting of that name: the ``categories`` that go
    off, single entities to ``add`` though their category does not, and single
    entities to ``skip`` though their category does. With none, the lights,
    fans and on/off helpers, as before the setting existed. A climate device
    is never among them: climate has its own away setting. A shade, door or
    gate is closed; anything else is switched off.
    """
    setting = away_off if isinstance(away_off, Mapping) else {}
    listed = setting.get("categories")
    categories = (
        {c for c in listed if isinstance(c, str)} if isinstance(listed, list) else set(DEFAULT_OFF)
    )
    add = {e for e in setting.get("add") or () if isinstance(e, str)}
    skip = {e for e in setting.get("skip") or () if isinstance(e, str)}
    rooms = [
        room
        for floor in [*inventory.get("floors", []), {"rooms": inventory.get("rooms_with_no_floor", [])}]
        for room in floor.get("rooms", [])
    ]

    def goes_off(entity: Mapping[str, Any]) -> bool:
        entity_id = entity["entity_id"]
        category = entity.get("off") or off_category(entity_id)
        if category is None or entity_id in skip:
            return False
        return category in categories or entity_id in add

    return {
        room["id"]: [entity["entity_id"] for entity in room.get("entities", []) if goes_off(entity)]
        for room in rooms
    }


def rooms_entities(inventory: Mapping[str, Any]) -> dict[str, list[str]]:
    """Each room of the house with every entity in it."""
    rooms = [
        room
        for floor in [*inventory.get("floors", []), {"rooms": inventory.get("rooms_with_no_floor", [])}]
        for room in floor.get("rooms", [])
    ]
    return {
        room["id"]: [entity["entity_id"] for entity in room.get("entities", [])] for room in rooms
    }


def fingerprint(value: Any) -> str:
    """A short, stable mark of a value, to tell whether it changed."""
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_inventory(
    floors: Iterable[Mapping[str, Any]],
    areas: Iterable[Mapping[str, Any]],
    entities: Iterable[Mapping[str, Any]],
    outdoor_sources: Iterable[Mapping[str, Any]] = (),
    temperature_unit: str | None = None,
    climate_sensors: Iterable[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Arrange the house's floors, rooms and schedulable entities for the website.

    ``floors`` have ``id``, ``name`` and ``level``. ``areas`` have ``id``,
    ``name`` and ``floor_id``. ``entities`` have ``entity_id``, ``name``,
    ``area_id`` and whatever the entity supports (``options``, ``dimmable``,
    ``position``), for a scene ``sets``: what it sets each of its entities
    to, in words, and ``controls``: its other settings, as the form draws
    them. An entity of another kind with nothing to set, as a sensor, is left
    out. Everything is sorted, so the same house always gives the same result.

    An entity of a kind that starts in Climate is marked ``climate``, and
    ``climate_kind`` where the house can tell which kind of climate device it is.
    ``climate_sensors`` are the temperature and humidity sensors a climate
    device can go by, each with ``entity_id``, ``name``, ``area_id`` and
    ``measures``. ``climate_options`` are the calculator's presets, types
    and kinds, which the form draws as they are sent.
    ``outdoor_sources`` are the sensors and weather services the outdoor
    temperature can be read from, each with ``entity_id`` and ``name``, and
    ``temperature_unit`` is the house's own unit.
    """
    by_room: dict[str | None, list[dict[str, Any]]] = {}
    for entity in entities:
        entity_id = entity["entity_id"]
        if entity_id.split(".", 1)[0] not in SCHEDULABLE_DOMAINS and not entity.get("controls"):
            continue
        record = {"entity_id": entity_id, "name": entity.get("name") or entity_id}
        for key in ("options", "dimmable", "position", "sets", "controls"):
            if entity.get(key):
                record[key] = entity[key]
        if entity_id.split(".", 1)[0] in STARTS_IN_CLIMATE:
            record["climate"] = True
        # Its category for "everything off", where it has one.
        category = off_category(entity_id, entity.get("device_class"))
        if category:
            record["off"] = category
        # The kind of climate device it is, where the house can tell: a
        # dehumidifier is not a humidifier.
        kind = entity.get("climate_kind")
        if kind and kind in KINDS_OF.get(entity_id.split(".", 1)[0], ()):
            record["climate_kind"] = kind
        by_room.setdefault(entity.get("area_id"), []).append(record)

    def room(area: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "id": area["id"],
            "name": area.get("name") or area["id"],
            "entities": sorted(by_room.get(area["id"], []), key=lambda e: e["entity_id"]),
        }

    known_areas = list(areas)
    known_floor_ids = set()
    result_floors = []
    for floor in sorted(floors, key=lambda f: (f.get("level") is None, f.get("level") or 0, f["id"])):
        known_floor_ids.add(floor["id"])
        result_floors.append(
            {
                "id": floor["id"],
                "name": floor.get("name") or floor["id"],
                "level": floor.get("level"),
                "rooms": sorted(
                    (room(a) for a in known_areas if a.get("floor_id") == floor["id"]),
                    key=lambda r: r["id"],
                ),
            }
        )

    known_area_ids = {a["id"] for a in known_areas}
    climate: dict[str, Any] = {}
    sources = sorted(
        ({"entity_id": s["entity_id"], "name": s.get("name") or s["entity_id"]} for s in outdoor_sources),
        key=lambda s: s["entity_id"],
    )
    if sources:
        climate["outdoor_sources"] = sources
    if temperature_unit:
        climate["temperature_unit"] = temperature_unit
        climate["climate_options"] = climate_options(temperature_unit)
    sensors = sorted(
        (
            {
                "entity_id": s["entity_id"], "name": s.get("name") or s["entity_id"],
                "area_id": s.get("area_id"), "measures": s["measures"],
            }
            for s in climate_sensors
            if s.get("measures") in ("temperature", "humidity")
        ),
        key=lambda s: s["entity_id"],
    )
    if sensors:
        climate["climate_sensors"] = sensors
    return {
        **climate,
        "off_categories": [{"id": key, "name": name} for key, name in OFF_CATEGORIES],
        "floors": result_floors,
        "rooms_with_no_floor": sorted(
            (room(a) for a in known_areas if a.get("floor_id") not in known_floor_ids),
            key=lambda r: r["id"],
        ),
        # A schedulable entity with no room. The form shows these under "Whole house".
        "entities_with_no_room": sorted(
            (
                e
                for area_id, found in by_room.items()
                if area_id not in known_area_ids
                for e in found
            ),
            key=lambda e: e["entity_id"],
        ),
    }
