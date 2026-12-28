"""What the house lists and does for Google Assistant and Alexa.

Those two reach the house through a server of ours, which holds a link an
owner made (Nosson, 22 December 2026). The house tells it, in one plain
shape that either assistant can be given, which devices the link may
control and how each stands, and takes a command for one in the same shape.
The server turns that into Google's or Amazon's own words; the house knows
nothing of theirs, and nothing of the server is here (rule 1).

Offered is what the house offers to Apple's Home (``engine/siri.py``): the
lights, switches, shades, thermostats, gates and garage doors, and the
sensors, less what an owner hid from voice control. Siri's own choices,
made for Apple's limit of 149, do not apply here.

Nothing here talks to Home Assistant. Temperatures are in the thermostat's
or the sensor's own unit, which each device names.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from . import siri

GOOGLE = "google"
ALEXA = "alexa"
# AI assistants, connected to our voice server by its tools (VOICE_PLAN.md, step 11).
# Each is a link as Google's and Alexa's are: an owner's, with a key of its own.
CLAUDE = "claude"
CHATGPT = "chatgpt"
GEMINI = "gemini"
AI = "ai"
SERVICES = (GOOGLE, ALEXA, CLAUDE, CHATGPT, GEMINI, AI)

# How History names a command by voice.
LABELS = {
    GOOGLE: "Set by voice (Google)",
    ALEXA: "Set by voice (Alexa)",
    CLAUDE: "Set by Claude",
    CHATGPT: "Set by ChatGPT",
    GEMINI: "Set by Gemini",
    AI: "Set by an AI assistant",
}
NAMES = {
    GOOGLE: "Google Assistant",
    ALEXA: "Alexa",
    CLAUDE: "Claude",
    CHATGPT: "ChatGPT",
    GEMINI: "Gemini",
    AI: "An AI assistant",
}

GATE = "gate"
GARAGE = "garage"
# Kinds only Google Assistant, Alexa and the AI assistants are given (Nosson, 28
# December 2026: "locks and fans and media"). Siri's bridge does not have them.
LOCK = "lock"
FAN = "fan"
MEDIA = "media"
MORE_KINDS = (LOCK, FAN, MEDIA)


def more_devices(
    floors: Iterable[Mapping[str, Any]],
    hidden: Iterable[str],
    states: Any,
) -> list[dict[str, Any]]:
    """The locks, fans and media players of the house's rooms, as devices.

    ``states`` gives an entity's attributes, or None where it has no state.
    A lock that takes a code is not offered: no code is ever said. A lock is
    only ever locked by voice; that is ``asked``'s to refuse.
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
                domain = entity_id.split(".", 1)[0]
                kind = {"lock": LOCK, "fan": FAN, "media_player": MEDIA}.get(domain)
                attributes = states(entity_id) if kind else None
                if attributes is None:
                    continue
                bits = attributes.get("supported_features")
                bits = bits if isinstance(bits, int) and not isinstance(bits, bool) else 0
                device: dict[str, Any] = {
                    "entity_id": entity_id,
                    "room": room.get("id"),
                    "room_name": str(room.get("name") or ""),
                    "name": str(entity.get("name") or entity_id),
                    "kind": kind,
                }
                if kind == LOCK:
                    if attributes.get("code_format"):
                        continue
                elif kind == FAN:
                    device["speed"] = bool(bits & 1)
                else:
                    device.update(
                        power=bool(bits & 128) and bool(bits & 256),
                        volume=bool(bits & 4),
                        mute=bool(bits & 8),
                        plays=bool(bits & 16384) or bool(bits & 1),
                        stops=bool(bits & 4096),
                        skips=bool(bits & 32) and bool(bits & 16),
                        tv=attributes.get("device_class") == "tv",
                    )
                    if not (device["power"] or device["volume"] or device["plays"]):
                        continue
                seen.add(entity_id)
                found.append(device)
    return found

# The sensors that say whether something is so, and not a number.
_DETECTS = frozenset(
    {siri.CONTACT, siri.MOTION, siri.OCCUPANCY, siri.SMOKE, siri.LEAK, siri.CARBON_MONOXIDE}
)


def clean_service(service: Any) -> str | None:
    """The assistant named, or None where it is not one of ours."""
    return service if service in SERVICES else None


def offered(devices: Iterable[Mapping[str, Any]], hidden_from_voice: Iterable[str] = ()) -> list[dict[str, Any]]:
    """The devices a link may control, of all the house could offer to voice.

    ``devices`` are as ``siri.offered`` gives them with no limit. What an
    owner hid from voice control is left out.
    """
    hidden = set(hidden_from_voice)
    return [dict(device) for device in devices if device.get("entity_id") not in hidden]


def kind_of(device: Mapping[str, Any]) -> str:
    """A device's kind as the server is told it: a door is a gate or a garage door."""
    if device.get("kind") == siri.DOOR:
        return GARAGE if device.get("door") == "garage" else GATE
    return str(device.get("kind"))


def described(device: Mapping[str, Any]) -> dict[str, Any]:
    """One device as the server is told of it: its name, its room, its kind and what it can do."""
    kind = device.get("kind")
    out: dict[str, Any] = {
        "id": device["entity_id"],
        "name": device.get("name") or device["entity_id"],
        "room": device.get("room_name") or "",
        "kind": kind_of(device),
    }
    if kind == siri.LIGHT:
        out["dims"] = bool(device.get("dimmable"))
    elif kind == siri.SHADE:
        out["position"] = bool(device.get("position"))
    elif kind == siri.THERMOSTAT:
        out.update(
            modes=list(device["modes"].values()),
            single=bool(device.get("single")),
            range=bool(device.get("range")),
            unit="F" if device.get("fahrenheit") else "C",
            low=device["low"],
            high=device["high"],
            step=device.get("step", 1),
        )
    elif kind == siri.TEMPERATURE:
        out["unit"] = "F" if device.get("fahrenheit") else "C"
    elif kind == FAN:
        out["speed"] = bool(device.get("speed"))
    elif kind == MEDIA:
        for key in ("power", "volume", "mute", "plays", "stops", "skips", "tv"):
            out[key] = bool(device.get(key))
    elif kind == siri.DOOR:
        # This house itself refuses opening one without the home's PIN: the
        # server offers a gate or garage door only from a house that says so.
        out["guarded"] = True
    return out


# What is not a device, offered to an assistant as a scene (VOICE_PLAN.md, step 10):
# "turn on All off", and where it can be undone, "turn off All off". Each is one of
# the house's spoken requests (engine/voice.py), so it is done exactly as when said
# to the app's shortcuts. Only what is done at once is here: what is said back
# first, as vacation mode on, cannot be a scene, since a scene asks nothing back.
SCENE = "scene"
SCENES: dict[str, dict[str, Any]] = {
    "ryton:all_off": {"name": "All off", "on": ("all_off", {}), "off": ("cancel_all_off", {})},
    "ryton:lights_off": {
        "name": "All lights off",
        "on": ("all_off", {"only": "lights"}),
        "off": ("cancel_all_off", {"only": "lights"}),
    },
    "ryton:shades_closed": {
        "name": "All shades closed",
        "on": ("all_off", {"only": "shades"}),
        "off": ("cancel_all_off", {"only": "shades"}),
    },
    "ryton:warmer_mornings": {
        "name": "Warmer mornings",
        "on": ("wake_up", {}),
        "off": ("wake_up", {"off": True}),
        "climate": True,
    },
}


def scenes(climate: bool) -> list[dict[str, Any]]:
    """The scenes as the server is told of them; climate's only in a home that runs climate."""
    return [
        {"id": scene_id, "name": scene["name"], "room": "", "kind": SCENE, "reversible": "off" in scene}
        for scene_id, scene in SCENES.items()
        if climate or not scene.get("climate")
    ]


def scene_asked(scene_id: Any, command: Mapping[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """The spoken request a scene's command stands for, or None."""
    scene = SCENES.get(scene_id) if isinstance(scene_id, str) else None
    which = {"activate": "on", "deactivate": "off"}.get(str(command.get("do")))
    if scene is None or which is None or which not in scene:
        return None
    do, given = scene[which]
    return do, dict(given)


# A spoken PIN is 4 to 8 digits. Wrong ones are not counted (Nosson, 27 December 2026).


def clean_pin(pin: Any) -> str | None:
    """A PIN as it is kept and compared: 4 to 8 digits, or None."""
    if isinstance(pin, int) and not isinstance(pin, bool):
        pin = str(pin)
    if not isinstance(pin, str):
        return None
    pin = pin.strip()
    return pin if pin.isdigit() and 4 <= len(pin) <= 8 else None


def opening(device: Mapping[str, Any], command: Mapping[str, Any]) -> bool:
    """Whether a command opens a gate or a garage door: that is never done for the asking."""
    return device.get("kind") == siri.DOOR and command.get("do") == "open"


def may_open_with_pin(service: str | None, device: Mapping[str, Any]) -> bool:
    """Whether an assistant can open this one with the home's PIN: a gate, on Google.

    A garage door is never opened by voice (Nosson: "Open gate only").
    Google asks for the PIN and passes it on (Nosson, 22 December 2026: "With
    a PIN"). Alexa's voice PIN is Amazon's own, in its app, and is not ours
    to check: see ``amazon_guards``.
    """
    return service in (GOOGLE, CLAUDE, CHATGPT, GEMINI, AI) and kind_of(device) == GATE


def amazon_guards(service: str | None, device: Mapping[str, Any]) -> bool:
    """Whether opening this one is guarded by Amazon and not by the home's PIN: a gate, on Alexa.

    Our server tells Alexa a gate is a garage door, which Alexa opens only
    after its own asking, with the voice code set in the Alexa app (Nosson,
    27 December 2026: "close and open"). A garage door itself is never
    opened by voice.
    """
    return service == ALEXA and kind_of(device) == GATE


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if value == value and value not in (float("inf"), float("-inf")) else None


def stands(device: Mapping[str, Any], state: str | None, attributes: Mapping[str, Any]) -> dict[str, Any]:
    """How a device stands now, in the same plain shape.

    ``online`` is whether it answers at all. A light or switch: ``on``, and a
    dimmable light's ``brightness`` from 0 to 100. A shade: ``position`` (100
    is open) and ``moving``. A gate or garage door: ``open`` and ``moving``.
    A thermostat: ``mode``, what it is ``doing``, the room's ``temperature``
    and its ``target`` or ``low`` and ``high``. A sensor: ``detected`` or its
    ``reading``.
    """
    kind = device.get("kind")
    out: dict[str, Any] = {"online": siri.is_reachable(state, device)}
    if not out["online"]:
        return out
    if kind in (siri.LIGHT, siri.SWITCH):
        out["on"] = state == "on"
        if kind == siri.LIGHT and device.get("dimmable"):
            level = _number(attributes.get("brightness"))
            if out["on"] and level is not None:
                out["brightness"] = max(1, min(100, round(level * 100 / 255)))
            elif not out["on"]:
                out["brightness"] = 0
    elif kind == siri.SHADE:
        place = _number(attributes.get("current_position"))
        if place is None:
            place = 0 if state == "closed" else 100 if state == "open" else 50
        out["position"] = int(max(0, min(100, round(place))))
        out["moving"] = state if state in ("opening", "closing") else None
    elif kind == siri.DOOR:
        out["open"] = state in ("open", "opening")
        out["moving"] = state if state in ("opening", "closing") else None
    elif kind == siri.THERMOSTAT:
        out["mode"] = state
        action = attributes.get("hvac_action")
        out["doing"] = {"heating": "heating", "preheating": "heating", "cooling": "cooling"}.get(action, "idle")
        for key, name in (
            ("current_temperature", "temperature"),
            ("temperature", "target"),
            ("target_temp_low", "low"),
            ("target_temp_high", "high"),
        ):
            value = _number(attributes.get(key))
            if value is not None:
                out[name] = value
    elif kind == LOCK:
        out["locked"] = state in ("locked", "locking")
        out["jammed"] = state == "jammed"
    elif kind == FAN:
        out["on"] = state == "on"
        speed = _number(attributes.get("percentage"))
        if device.get("speed"):
            out["speed"] = int(max(0, min(100, round(speed)))) if out["on"] and speed is not None else 0
    elif kind == MEDIA:
        out["on"] = state not in ("off", "standby")
        out["playing"] = "playing" if state in ("playing", "buffering") else "paused" if state == "paused" else "stopped"
        level = _number(attributes.get("volume_level"))
        if level is not None:
            out["volume"] = int(max(0, min(100, round(level * 100))))
        if isinstance(attributes.get("is_volume_muted"), bool):
            out["muted"] = attributes["is_volume_muted"]
    elif kind in _DETECTS:
        out["detected"] = state == "on"
    elif kind in siri.SENSOR_KINDS:
        try:
            out["reading"] = float(state)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            out["online"] = False
    return out


def _command(service: str, data: Mapping[str, Any] | None = None, **expect: Any) -> dict[str, Any]:
    """One command of a setting, as the schedule writes it (engine/controls.py)."""
    command: dict[str, Any] = {"service": service, "data": dict(data or {})}
    if expect:
        command["expect"] = expect
    return command


def asked(
    device: Mapping[str, Any],
    command: Mapping[str, Any],
    attributes: Mapping[str, Any] | None = None,
    may_open: bool = False,
) -> dict[str, Any] | None:
    """The setting a command asks the house for, as an automation's, or None where it cannot be done.

    ``command`` is ``do`` with what goes with it: ``on`` and ``off``;
    ``brightness`` with ``value`` from 0 to 100; ``open`` and ``close``;
    ``position`` with ``value`` (100 is open); ``mode`` with ``value``;
    ``temperature`` with ``value``; ``range`` with ``low`` and ``high``. A
    thermostat's mode can come with a temperature in one command.

    A dimmable light switched on with no level comes on at 100%, as from the
    app; dimmed to nothing, it is switched off. A shade that only opens and
    closes goes to the nearer end. A gate or a garage door is closed; a gate
    is opened only with ``may_open``, which the house gives once the home's
    PIN was said, and a garage door never. A sensor is set to nothing.
    """
    kind = device.get("kind")
    do = command.get("do")
    value = _number(command.get("value"))
    if kind in (siri.LIGHT, siri.SWITCH):
        dims = kind == siri.LIGHT and bool(device.get("dimmable"))
        if do == "off":
            return {"state": "off"}
        if do == "on":
            return {"state": "on", "brightness_pct": 100} if dims else {"state": "on"}
        if do == "brightness" and dims and value is not None:
            if value <= 0:
                return {"state": "off"}
            return {"state": "on", "brightness_pct": int(min(100, round(value)))}
        return None
    if kind == siri.SHADE:
        if do == "open":
            return {"state": "open"}
        if do == "close":
            return {"state": "closed"}
        if do == "position" and value is not None:
            if value >= 100:
                return {"state": "open"}
            if value <= 0:
                return {"state": "closed"}
            if device.get("position"):
                return {"position": int(round(value))}
            return {"state": "open" if value >= 50 else "closed"}
        return None
    if kind == siri.DOOR:
        if do == "open":
            return {"state": "open"} if may_open and kind_of(device) == GATE else None
        if do == "close":
            return {"state": "closed"}
        return None
    if kind == LOCK:
        # Locked, and never unlocked: that is done in the app, by the person.
        if do == "lock":
            return {"set": [_command("lock", states=["locked", "locking"])]}
        return None
    if kind == FAN:
        if do == "off" or (do == "speed" and value is not None and value <= 0):
            return {"state": "off"}
        if do == "on":
            return {"state": "on"}
        if do == "speed" and device.get("speed") and value is not None:
            level = int(min(100, round(value)))
            return {
                "state": "on",
                "set": [_command("set_percentage", {"percentage": level}, attribute="percentage", value=level, tolerance=34)],
            }
        return None
    if kind == MEDIA:
        if do in ("on", "off") and device.get("power"):
            return {"set": [_command(f"turn_{do}")]}
        if do == "volume" and device.get("volume") and value is not None:
            level = max(0.0, min(1.0, round(value) / 100))
            return {"set": [_command("volume_set", {"volume_level": level})]}
        if do == "volume_step" and device.get("volume") and value is not None:
            # "Turn it up": so many steps of a hundred from where it stands.
            now = _number((attributes or {}).get("volume_level"))
            if now is None:
                return None
            level = max(0.0, min(1.0, round(now * 100 + value) / 100))
            return {"set": [_command("volume_set", {"volume_level": level})]}
        if do == "mute" and device.get("mute") and isinstance(command.get("value"), bool):
            return {"set": [_command("volume_mute", {"is_volume_muted": command["value"]})]}
        playback = {"play": "media_play", "pause": "media_pause", "stop": "media_stop", "next": "media_next_track", "previous": "media_previous_track"}
        able = {"play": "plays", "pause": "plays", "stop": "stops", "next": "skips", "previous": "skips"}
        if do in playback and device.get(able[do]):
            return {"set": [{**_command(playback[do]), "once": True}]}
        return None
    if kind == siri.THERMOSTAT:
        mode = command.get("mode") if do != "mode" else command.get("value")
        if mode is not None and mode not in device["modes"].values():
            return None
        if do not in ("mode", "temperature", "range"):
            return None
        low, high = device["low"], device["high"]

        def within(number: float | None) -> float | None:
            return None if number is None else max(low, min(high, number))

        return siri.thermostat_commands(
            device,
            mode,
            within(value) if do == "temperature" else within(_number(command.get("temperature"))),
            within(_number(command.get("low"))),
            within(_number(command.get("high"))),
            attributes or {},
        )
    return None


__all__ = [
    "ALEXA",
    "FAN",
    "LOCK",
    "MEDIA",
    "MORE_KINDS",
    "more_devices",
    "GARAGE",
    "SCENE",
    "SCENES",
    "scene_asked",
    "scenes",
    "clean_pin",
    "amazon_guards",
    "may_open_with_pin",
    "opening",
    "GATE",
    "GOOGLE",
    "LABELS",
    "NAMES",
    "SERVICES",
    "asked",
    "clean_service",
    "described",
    "kind_of",
    "offered",
    "stands",
]


# --- telling the server that something changed ---------------------------------
#
# The house says only which devices changed, or that the list did, signed with
# the link's own key. How they stand is then asked of the house itself.

REPORT_MOST = 200


def report_text(house_id: str, service: str, at_ms: int, ids: list[str] | None = None, listed: bool = False) -> str:
    """The message for the server: exactly the text that is signed and sent."""
    import json

    body: dict[str, Any] = {"house_id": house_id, "service": service, "at": int(at_ms)}
    if listed:
        body["list"] = True
    else:
        body["ids"] = list(ids or [])[:REPORT_MOST]
    return json.dumps(body, separators=(",", ":"))


def signature(key: str, text: str) -> str:
    """The message's signature with the link's own key (HMAC-SHA256, in hex)."""
    import hashlib
    import hmac

    return hmac.new(key.encode(), text.encode(), hashlib.sha256).hexdigest()


def list_mark(described_devices: list[dict[str, Any]]) -> str:
    """A mark that changes when the list of devices, or how one is described, does."""
    import hashlib
    import json

    return hashlib.sha256(json.dumps(described_devices, sort_keys=True, default=str).encode()).hexdigest()
