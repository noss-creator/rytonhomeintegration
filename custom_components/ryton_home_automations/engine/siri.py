"""What the house offers to Apple's Home app, and what a command from it means.

Siri controls only what is in Apple's Home app, so the house offers its
devices there itself, through a HomeKit bridge of its own (Nosson, 22
December 2026). A command from it is set as one from the app is, by the
house's own way of setting a device, and never past it.

Nothing here talks to Home Assistant or to HomeKit. It decides which devices
are offered and under which numbers, what each shows, what a command asks
the house for, and whether a command is refused.

For now: lights and switches. Shades, thermostats and the rest follow.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

LIGHT = "light"
SWITCH = "switch"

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


def offered(
    floors: Iterable[Mapping[str, Any]],
    hidden: Iterable[str] = (),
) -> tuple[list[dict[str, Any]], list[str]]:
    """The devices offered, in the house's order, and those left out for want of room.

    ``floors`` are the house's floors with their rooms, as the house lists
    them. ``hidden`` are the entities an owner hid in the app for everyone,
    which are not offered. Each device is ``entity_id``, ``room`` (the room's
    id), ``room_name``, ``name``, ``kind`` and, for a light, ``dimmable``.
    """
    hidden = set(hidden)
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for floor in floors:
        for room in floor.get("rooms") or []:
            for entity in room.get("entities") or []:
                entity_id = entity.get("entity_id")
                if not isinstance(entity_id, str) or entity_id in seen or entity_id in hidden:
                    continue
                kind = kind_of(entity_id)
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
                found.append(device)
    return found[:MAX_DEVICES], [device["entity_id"] for device in found[MAX_DEVICES:]]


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


def shows(device: Mapping[str, Any], state: str | None, attributes: Mapping[str, Any]) -> dict[str, Any]:
    """What a device shows in Apple's Home app: ``On`` and, for a dimmable light, ``Brightness``."""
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


def is_reachable(state: str | None) -> bool:
    """Whether the device answers at all."""
    return state not in (None, "unavailable")


def asked(device: Mapping[str, Any], written: Mapping[str, Any]) -> dict[str, Any] | None:
    """The setting a command from Apple's Home app asks the house for, as an automation's.

    ``written`` is what was written: ``On``, ``Brightness`` or both. A light
    dimmed to nothing is switched off. A dimmable light switched on with no
    level comes on at 100%, as from the app. None where nothing was asked.
    """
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
