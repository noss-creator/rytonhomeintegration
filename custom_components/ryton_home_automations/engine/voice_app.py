"""What an AI assistant may ask of the house beyond the spoken requests.

Nosson, 28 December 2026: an AI assistant "should be able to control
anything and everything the app can", with a PIN for opening a gate and
never unlocking, disarming or opening a garage door. So an assistant is
given two more requests on the house's spoken address:

- ``look``: what the app's pages show, read from the house's own answer
  for the app (``pick``). Nothing is worked out here.
- ``request``: one of the services the app itself calls (``REQUESTS``),
  with the app's own data, after ``guard`` has looked through it.

This module is pure: ``kind_of`` tells it what an entity is.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

# The services of the house that the app's pages call. Nothing of people,
# logins, links, Siri or the administrator is here.
REQUESTS = (
    "add_change",
    "remove_change",
    "set_room_scheduling",
    "set_auto_close",
    "start_away",
    "end_away",
    "set_room_night",
    "suspend_climate",
    "resume_climate",
    "set_climate",
    "set_entity",
    "set_entities",
    "all_off",
    "cancel_all_off",
    "keep_open",
    "end_keep_open",
    "end_hold",
)

# The kinds of change the app makes with add_change. A ``hold`` is made
# only by the house's set_entity, never by hand.
CHANGE_KINDS = ("time", "room", "room_switch", "shabbos", "simcha", "day_party", "meal_out", "day_as")

# What the house asks back about before it is done.
HEAVY_CHANGES = ("room_switch", "day_as")

LOCK, ALARM, GARAGE, GATE = "lock", "alarm", "garage", "gate"

NEVER = "That is never done by an assistant: unlocking, disarming an alarm, and opening a garage door are done in the Ryton Home app."
NO_CODE = "A code is never given through an assistant. Use the Ryton Home app."
NOT_OFFERED = "That is not one of the requests an assistant can make."
NEEDS_PIN = "Opening a gate needs the home's gate PIN. Ask the user for it and send it as pin."
ASK_FIRST = "Not done yet. Tell the user exactly what this will change and for which dates, and ask whether to go ahead."


def _commands(action: Any) -> list[str]:
    """The services an action's own commands name."""
    listed = action.get("set") if isinstance(action, Mapping) else None
    return [str(one.get("service")) for one in listed or () if isinstance(one, Mapping)]


def _closes(action: Any) -> bool:
    """Whether an action on a door only closes it."""
    if not isinstance(action, Mapping):
        return False
    if set(action) == {"state"}:
        return action["state"] == "closed"
    if set(action) == {"position"}:
        return action["position"] == 0
    commands = _commands(action)
    return bool(commands) and set(action) == {"set"} and all(one == "close_cover" for one in commands)


def action_is(kind: str | None, action: Any) -> str:
    """``ok``, ``never`` or ``pin`` for one action on an entity of ``kind``.

    ``None`` as the action leaves the entity as it is, which is always fine.
    """
    if action is None or kind is None:
        return "ok"
    if not isinstance(action, Mapping):
        return "never"
    commands = _commands(action)
    if kind == LOCK:
        return "ok" if commands and set(action) == {"set"} and all(one == "lock" for one in commands) else "never"
    if kind == ALARM:
        fine = commands and set(action) == {"set"} and all(one.startswith("alarm_arm") for one in commands)
        return "ok" if fine else "never"
    if kind == GARAGE:
        return "ok" if _closes(action) else "never"
    if kind == GATE:
        return "ok" if _closes(action) else "pin"
    return "ok"


def _worst(found: list[str]) -> str:
    return "never" if "never" in found else "pin" if "pin" in found else "ok"


def guard(service: Any, data: Any, kind_of: Callable[[str], str | None]) -> dict[str, Any]:
    """Whether a request may go to the house's service.

    ``{"ok": True}``, with ``pin`` where the home's gate PIN has to be
    checked first and ``heavy`` where the user is asked first; or
    ``{"ok": False, "say": ...}``.
    """
    if service not in REQUESTS or not isinstance(data, Mapping):
        return {"ok": False, "say": NOT_OFFERED}
    if "code" in data:
        return {"ok": False, "say": NO_CODE}
    found: list[str] = []
    heavy = False
    if service == "set_entity":
        found.append(action_is(kind_of(str(data.get("entity_id"))), data.get("action")))
    elif service == "set_entities":
        entities = data.get("entities")
        for one in entities if isinstance(entities, list) else ():
            if isinstance(one, Mapping):
                found.append(action_is(kind_of(str(one.get("entity_id"))), data.get("action")))
        heavy = isinstance(entities, list) and len(entities) > 10
    elif service == "add_change":
        change = data.get("change")
        if not isinstance(change, Mapping) or change.get("kind") not in CHANGE_KINDS:
            return {"ok": False, "say": NOT_OFFERED}
        entities = change.get("entities")
        if isinstance(entities, Mapping):
            # At an automation a gate is not opened either: nobody is asked for a PIN then.
            found.extend(
                "never" if action_is(kind_of(str(entity)), action) != "ok" else "ok"
                for entity, action in entities.items()
            )
        heavy = change.get("kind") in HEAVY_CHANGES or (
            change.get("kind") in ("time", "room", "simcha") and change.get("from") != change.get("until")
        )
    elif service == "start_away":
        heavy = True
    elif service == "set_room_scheduling":
        heavy = data.get("scheduling") == "off"
    worst = _worst(found)
    if worst == "never":
        return {"ok": False, "say": NEVER}
    return {"ok": True, "pin": worst == "pin", "heavy": heavy}


# --- looking ------------------------------------------------------------------

LOOKS = ("home", "room", "day", "changes", "history", "climate")


def _room_line(room: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in room.items()
        if key not in ("entities", "reports", "days", "schedule") and not isinstance(value, (list, dict))
    } | {"devices": len(room.get("entities") or ())}


def _entity(entity: Mapping[str, Any], kind_of: Callable[[str], str | None]) -> dict[str, Any]:
    """A room's entity as the app has it, less what an assistant may never do."""
    shown = dict(entity)
    shown.pop("app_control", None)
    kind = kind_of(str(entity.get("entity_id") or entity.get("id") or ""))
    if kind in (LOCK, ALARM, GARAGE, GATE):
        shown["assistant"] = {
            LOCK: "lock only",
            ALARM: "arm only",
            GARAGE: "close only",
            GATE: "close; open only with the home's gate PIN",
        }[kind]
    return shown


def pick(what: Any, given: Mapping[str, Any], view: Mapping[str, Any], kind_of: Callable[[str], str | None]) -> dict[str, Any] | None:
    """The part of the app's own answer that was asked for, or None."""
    if what == "home":
        return {
            key: value
            for key, value in view.items()
            if key not in ("days", "rooms", "no_room", "history", "climate", "automations_by_day")
        } | {
            "rooms": [_room_line(room) for room in view.get("rooms") or () if isinstance(room, Mapping)],
            "days": [
                {key: value for key, value in day.items() if key != "automations"}
                | {
                    "automations": [
                        {key: one.get(key) for key in ("id", "name", "time", "usual") if one.get(key) is not None}
                        for one in day.get("automations") or ()
                        if isinstance(one, Mapping)
                    ]
                }
                for day in view.get("days") or ()
                if isinstance(day, Mapping)
            ],
        }
    if what == "room":
        wanted = given.get("room")
        for room in view.get("rooms") or ():
            if isinstance(room, Mapping) and room.get("id") == wanted:
                return {
                    **room,
                    "entities": [
                        _entity(entity, kind_of)
                        for entity in room.get("entities") or ()
                        if isinstance(entity, Mapping)
                    ],
                }
        return None
    if what == "day":
        return {"days": view.get("days") or []}
    if what in ("changes", "history", "climate"):
        return {what: view.get(what)}
    return None


__all__ = [
    "ASK_FIRST",
    "LOOKS",
    "NEEDS_PIN",
    "NEVER",
    "NOT_OFFERED",
    "REQUESTS",
    "action_is",
    "guard",
    "pick",
]
