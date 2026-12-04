"""Says in words what an automation changes, for the calendar and the client's view."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from typing import Any

from .scenes import describe_action, expand_scenes


def describe_rooms(
    rooms: Mapping[str, Any],
    scenes: Mapping[str, Mapping[str, Any]],
    room_name: Callable[[str], str],
    entity_name: Callable[[str], str],
    rooms_off: Collection[str] = (),
) -> list[str]:
    """Return a line for each room an automation changes.

    ``scenes`` holds the schedule's own scenes: a room that uses one is shown
    by what the scene sets. A room that uses a scene made in Home Assistant
    is shown by the scene's name. Rooms whose scheduling is off, and rooms
    in which nothing is set, are left out.
    """
    return [
        f"{room_name(room)}: {words}"
        for room, words in describe_by_room(rooms, scenes, entity_name, rooms_off)
    ]


def describe_by_room(
    rooms: Mapping[str, Any],
    scenes: Mapping[str, Mapping[str, Any]],
    entity_name: Callable[[str], str],
    rooms_off: Collection[str] = (),
) -> list[tuple[str, str]]:
    """Return what an automation changes as (room, words), one for each room."""
    found: list[tuple[str, str]] = []
    for room, body in expand_scenes(rooms, scenes).items():
        if room in rooms_off or not isinstance(body, Mapping):
            continue
        parts: list[str] = []
        scene = body.get("scene")
        if isinstance(scene, str):
            parts.append(f"scene {entity_name(scene)}")
        for entity_id, action in (body.get("entities") or {}).items():
            if isinstance(action, Mapping):
                parts.append(f"{entity_name(entity_id)} {describe_action(action).lower()}")
        if parts:
            found.append((room, ", ".join(parts)))
    return found


def own_actions(
    rooms: Mapping[str, Any], scenes: Mapping[str, Mapping[str, Any]]
) -> dict[str, dict[str, Any]]:
    """What an automation sets each entity to, by room, as the schedule has it.

    A scene made in the form is opened up into its entities. A scene made in
    Home Assistant is left out: its entities are not the automation's own.
    """
    found: dict[str, dict[str, Any]] = {}
    for room, body in expand_scenes(rooms, scenes).items():
        if not isinstance(body, Mapping):
            continue
        found[room] = {
            entity_id: dict(action)
            for entity_id, action in (body.get("entities") or {}).items()
            if isinstance(action, Mapping)
        }
    return found


def describe_by_entity(
    rooms: Mapping[str, Any],
    scenes: Mapping[str, Mapping[str, Any]],
    scene_sets: Mapping[str, Mapping[str, str]],
    rooms_off: Collection[str] = (),
) -> list[dict[str, Any]]:
    """Return what an automation sets, one entry for each entity.

    Each entry has the ``room`` of the automation the entity is set in, the
    ``entity``, and ``text``: what it is set to, in words. ``scene_sets``
    holds, for each scene made in Home Assistant, what it sets each of its
    entities to. An entity set by such a scene is ``fixed``: the scene still
    runs, so the entity cannot be left as it is.
    """
    found: list[dict[str, Any]] = []
    for room, body in expand_scenes(rooms, scenes).items():
        if room in rooms_off or not isinstance(body, Mapping):
            continue
        own = {
            entity_id: action
            for entity_id, action in (body.get("entities") or {}).items()
            if isinstance(action, Mapping)
        }
        scene = body.get("scene")
        if isinstance(scene, str):
            for entity_id, words in (scene_sets.get(scene) or {}).items():
                if entity_id not in own:
                    found.append(
                        {"room": room, "entity": entity_id, "text": str(words).lower(), "fixed": True}
                    )
        for entity_id, action in own.items():
            found.append(
                {
                    "room": room,
                    "entity": entity_id,
                    "text": describe_action(action).lower(),
                    "fixed": False,
                }
            )
    return found


_DAY_ENDINGS = (
    ("__friday", " on Friday"),
    ("__shabbos", " on Shabbos"),
)
_DAY_NUMBERS = (("_1", ", first day"), ("_2", ", second day"))


def day_name(day_id: str, settings: Mapping[str, Any] | None = None) -> str:
    """A day's identifier in words, as "Succos, first day on Shabbos".

    With the house's ``settings``: where Purim is on 14 Adar, the day before
    it is called Taanis Esther.
    """
    if day_id == "erev_purim" and settings is not None and settings.get("purim") != "shushan":
        return "Taanis Esther"
    ending = ""
    for suffix, words in _DAY_ENDINGS:
        if day_id.endswith(suffix):
            day_id, ending = day_id[: -len(suffix)], words
    number = ""
    for suffix, words in _DAY_NUMBERS:
        if day_id.endswith(suffix):
            day_id, number = day_id[: -len(suffix)], words
    words = day_id.replace("_", " ").strip()
    return f"{words[:1].upper()}{words[1:]}{number}{ending}"


def automation_title(automation_id: str, name: str | None) -> str:
    """An automation's name, or its identifier in words where it has none."""
    if name and name != automation_id:
        return name
    words = automation_id.replace("_", " ").strip()
    return f"{words[:1].upper()}{words[1:]}"


def room_title(automation_id: str, name: str | None, room_name) -> str:
    """An automation's name, with the room's name where it is one room's own time.

    A room's own Night or Morning ("night#own:den") and a room's own time on
    another automation ("sunset#room:den") are named by the automation and
    the room, as "Night, Den". `room_name` gives a room's name from its
    identifier. Any other automation keeps its name.
    """
    for mark in ("#own:", "#room:"):
        if mark in automation_id:
            part, room = automation_id.split(mark, 1)
            if mark == "#own:":
                # "Night, child's room" and the like: the automation's name only.
                first = (name or "").split(",")[0].strip() or automation_title(part, None)
            else:
                first = automation_title(part, name)
            return f"{first}, {room_name(room)}"
    return automation_title(automation_id, name)
