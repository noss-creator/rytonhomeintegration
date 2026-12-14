"""What can be set on each kind of entity, and how a set command is run.

A light, a switch, a shade and a mode list have settings of their own in the
schedule (``state``, ``brightness_pct``, ``position``, ``option``). Every
other kind of entity is set through ``set``: a list of commands, each one a
service of the entity's own kind with its data, the words that say it, and
what the entity should report afterwards.

The house describes each entity's settings to the website as ``controls``.
The form draws whatever it is sent and writes the chosen commands into the
schedule as they are. So running a command needs no knowledge of the kind of
entity: a new kind works once the house can describe it. The kinds known
here are described by hand. Any other kind is described from Home
Assistant's own list of that kind's services.

Nothing here talks to Home Assistant.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from .time_resolver import ScheduleError

_SERVICE = re.compile(r"^[a-z][a-z0-9_]{0,60}$")
# The most commands one entity can be given in one automation.
MAX_COMMANDS = 12

# Kinds of entity that only report, and kinds that are not devices of a room.
NEVER = frozenset(
    {
        "sensor", "binary_sensor", "event", "weather", "sun", "zone", "person",
        "device_tracker", "calendar", "camera", "image", "stt", "tts", "todo",
        "conversation", "automation", "script", "notify", "tag", "wake_word",
        "assist_satellite", "ai_task", "geo_location", "air_quality",
        "image_processing", "date", "time", "datetime", "input_datetime",
        "timer", "counter", "schedule", "group", "remote",
    }
)

# The kinds with settings of their own in the schedule.
OWN_FORMAT = frozenset(
    {"light", "switch", "cover", "select", "input_select", "input_boolean", "fan", "scene"}
)


def _words(name: str) -> str:
    """An identifier in words, as "Fan only" for ``fan_only``."""
    text = str(name).replace("_", " ").strip()
    return f"{text[:1].upper()}{text[1:]}"


def _option(
    label: str,
    service: str,
    data: Mapping[str, Any] | None = None,
    *,
    once: bool = False,
    **expect: Any,
) -> dict[str, Any]:
    """One choice of a setting. ``once`` marks something done at a moment, as
    a button press, and not a state to be in: it is never done again when the
    house catches up after a restart."""
    option: dict[str, Any] = {"label": label, "service": service, "data": dict(data or {})}
    if once:
        option["once"] = True
    if expect:
        option["expect"] = expect
    return option


def _choice(key: str, label: str, options: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    if not options:
        return None
    return {"key": key, "label": label, "type": "choice", "options": list(options)}


def _number(
    key: str,
    label: str,
    service: str,
    field: str,
    low: Any,
    high: Any,
    step: Any = 1,
    unit: str = "",
    *,
    scale: float = 1,
    expect: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    numbers = [low, high, step]
    if any(isinstance(n, bool) or not isinstance(n, (int, float)) for n in numbers):
        return None
    if high <= low or step <= 0:
        return None
    control: dict[str, Any] = {
        "key": key, "label": label, "type": "number", "service": service,
        "field": field, "min": low, "max": high, "step": step,
    }
    if unit:
        control["unit"] = unit
    if scale != 1:
        control["scale"] = scale
    if expect:
        control["expect"] = dict(expect)
    return control


def _range(
    key: str,
    label: str,
    service: str,
    fields: tuple[str, str],
    low: Any,
    high: Any,
    step: Any = 1,
    unit: str = "",
    *,
    tolerance: float = 0.5,
) -> dict[str, Any] | None:
    """A low and a high number sent together, each checked on its own attribute."""
    control = _number(key, label, service, fields[0], low, high, step, unit)
    if control is None:
        return None
    del control["field"]
    control.update(
        type="range",
        fields=list(fields),
        labels=["Low", "High"],
        expect={"all": [{"attribute": name, "tolerance": tolerance} for name in fields]},
    )
    return control


def _from_list(
    key: str, label: str, service: str, field: str, values: Any, attribute: str | None = None
) -> dict[str, Any] | None:
    """A choice among the values an entity lists, each checked on ``attribute``."""
    if not isinstance(values, (list, tuple)):
        return None
    options = [
        _option(
            _words(value), service, {field: value},
            **({"attribute": attribute, "text": value} if attribute else {"states": [value]}),
        )
        for value in values
        if isinstance(value, str) and value
    ]
    return _choice(key, label, options)


def _on_off(key: str, label: str, on: str, off: str, attribute: str, field: str) -> dict[str, Any]:
    return {
        "key": key, "label": label, "type": "choice",
        "options": [
            _option("On", on, {field: True}, attribute=attribute, flag=True),
            _option("Off", off, {field: False}, attribute=attribute, flag=False),
        ],
    }


_PLAYING = ["on", "idle", "playing", "paused", "standby", "buffering"]


def known_controls(
    entity_id: str, attributes: Mapping[str, Any], features: int
) -> list[dict[str, Any]] | None:
    """The settings of an entity of a kind known here, or None for any other kind.

    ``attributes`` are the entity's own, and ``features`` its supported
    features. A setting the entity does not support is left out, and so is
    one that needs a code: no code is ever kept in a schedule.
    """
    domain = entity_id.split(".", 1)[0]
    has = lambda bit: bool(features & bit)  # noqa: E731
    unit = str(attributes.get("temperature_unit") or attributes.get("unit_of_measurement") or "")
    found: list[dict[str, Any] | None]

    if domain == "alarm_control_panel":
        options = []
        if not attributes.get("code_arm_required"):
            for bit, state, label in (
                (1, "armed_home", "Arm home"),
                (2, "armed_away", "Arm away"),
                (4, "armed_night", "Arm night"),
                (32, "armed_vacation", "Arm vacation"),
                (16, "armed_custom_bypass", "Arm custom bypass"),
            ):
                if has(bit):
                    options.append(
                        _option(label, f"alarm_{state.replace('armed', 'arm')}", states=[state, "arming"])
                    )
        if not attributes.get("code_format"):
            options.append(_option("Disarm", "alarm_disarm", states=["disarmed"]))
            if has(8):
                options.append(
                    _option("Trigger", "alarm_trigger", once=True, states=["triggered", "pending"])
                )
        found = [_choice("state", "Alarm", options)]

    elif domain in ("button", "input_button"):
        found = [_choice("press", "Button", [_option("Press", "press", once=True)])]

    elif domain == "climate":
        modes = attributes.get("hvac_modes")
        found = [
            _from_list("hvac_mode", "Mode", "set_hvac_mode", "hvac_mode", modes),
            _number(
                "temperature", "Target temperature", "set_temperature", "temperature",
                attributes.get("min_temp"), attributes.get("max_temp"),
                attributes.get("target_temp_step") or 1, unit,
                expect={"attribute": "temperature", "tolerance": 0.5},
            )
            if has(1)
            else None,
            _range(
                "temperature_range", "Low and high temperature", "set_temperature",
                ("target_temp_low", "target_temp_high"),
                attributes.get("min_temp"), attributes.get("max_temp"),
                attributes.get("target_temp_step") or 1, unit, tolerance=0.5,
            )
            if has(2)
            else None,
            _number(
                "humidity", "Target humidity", "set_humidity", "humidity",
                attributes.get("min_humidity", 30), attributes.get("max_humidity", 99), 1, "%",
                expect={"attribute": "humidity", "tolerance": 1},
            )
            if has(4)
            else None,
            _from_list("fan_mode", "Fan", "set_fan_mode", "fan_mode", attributes.get("fan_modes"), "fan_mode")
            if has(8)
            else None,
            _from_list("preset_mode", "Preset", "set_preset_mode", "preset_mode", attributes.get("preset_modes"), "preset_mode")
            if has(16)
            else None,
            _from_list("swing_mode", "Swing", "set_swing_mode", "swing_mode", attributes.get("swing_modes"), "swing_mode")
            if has(32)
            else None,
            _from_list(
                "swing_horizontal_mode", "Sideways swing", "set_swing_horizontal_mode",
                "swing_horizontal_mode", attributes.get("swing_horizontal_modes"), "swing_horizontal_mode",
            )
            if has(512)
            else None,
        ]
        # One target temperature or a low and a high, never both.
        for control in found:
            if control and control["key"] in ("temperature", "temperature_range"):
                control["group"] = "temperature"

    elif domain == "cover":
        # Open, closed and a position are settings of the schedule's own.
        found = [
            _number(
                "tilt", "Tilt", "set_cover_tilt_position", "tilt_position", 0, 100, 1, "%",
                expect={"attribute": "current_tilt_position", "tolerance": 2},
            )
            if has(128)
            else None,
        ]

    elif domain == "fan":
        # On and off are settings of the schedule's own.
        step = attributes.get("percentage_step")
        found = [
            _number(
                "percentage", "Speed", "set_percentage", "percentage", 0, 100,
                round(step, 2) if isinstance(step, (int, float)) and not isinstance(step, bool) and step > 0 else 1,
                "%", expect={"attribute": "percentage", "tolerance": 2},
            )
            if has(1)
            else None,
            _from_list("preset_mode", "Preset", "set_preset_mode", "preset_mode", attributes.get("preset_modes"), "preset_mode")
            if has(8)
            else None,
            _on_off("oscillating", "Oscillate", "oscillate", "oscillate", "oscillating", "oscillating")
            if has(2)
            else None,
            _choice(
                "direction", "Direction",
                [
                    _option("Forward", "set_direction", {"direction": "forward"}, attribute="direction", text="forward"),
                    _option("Reverse", "set_direction", {"direction": "reverse"}, attribute="direction", text="reverse"),
                ],
            )
            if has(4)
            else None,
        ]

    elif domain == "humidifier":
        found = [
            _choice("state", "Power", [_option("On", "turn_on", states=["on"]), _option("Off", "turn_off", states=["off"])]),
            _number(
                "humidity", "Target humidity", "set_humidity", "humidity",
                attributes.get("min_humidity", 0), attributes.get("max_humidity", 100), 1, "%",
                expect={"attribute": "humidity", "tolerance": 1},
            ),
            _from_list("mode", "Mode", "set_mode", "mode", attributes.get("available_modes"), "mode")
            if has(1)
            else None,
        ]

    elif domain == "light":
        # On, off and a brightness are settings of the schedule's own. These
        # go with switching the light on, in the same call.
        modes = attributes.get("supported_color_modes")
        modes = set(modes) if isinstance(modes, (list, tuple)) else set()
        white = _number(
            "color_temp", "White temperature", "turn_on", "color_temp_kelvin",
            attributes.get("min_color_temp_kelvin") or 2000,
            attributes.get("max_color_temp_kelvin") or 6500,
            50, "K", expect={"attribute": "color_temp_kelvin", "tolerance": 100},
        ) if modes & {"color_temp", "rgbww"} else None
        # A colour is sent and not checked: a light reports it back rounded,
        # and scaled to its brightness.
        colour = (
            {"key": "color", "label": "Colour", "type": "color", "service": "turn_on", "field": "rgb_color"}
            if modes & {"hs", "xy", "rgb", "rgbw", "rgbww"}
            else None
        )
        # One or the other, never both.
        for control in (white, colour):
            if control:
                control["group"] = "color"
        found = [
            colour,
            white,
            _from_list("effect", "Effect", "turn_on", "effect", attributes.get("effect_list"), "effect")
            if has(4)
            else None,
        ]

    elif domain == "lawn_mower":
        found = [
            _choice(
                "command", "Mower",
                [
                    *([_option("Start mowing", "start_mowing", once=True, states=["mowing"])] if has(1) else []),
                    *([_option("Pause", "pause", once=True, states=["paused"])] if has(2) else []),
                    *([_option("Return to dock", "dock", once=True, states=["docked", "returning"])] if has(4) else []),
                ],
            )
        ]

    elif domain == "lock":
        options = []
        if not attributes.get("code_format"):
            options = [
                _option("Lock", "lock", states=["locked", "locking"]),
                _option("Unlock", "unlock", states=["unlocked", "unlocking", "open"]),
                *([_option("Open", "open", states=["open", "opening", "unlocked"])] if has(1) else []),
            ]
        found = [_choice("state", "Lock", options)]

    elif domain == "media_player":
        found = [
            _choice(
                "state", "Power",
                [
                    *([_option("On", "turn_on", states=_PLAYING)] if has(128) else []),
                    *([_option("Off", "turn_off", states=["off", "standby"])] if has(256) else []),
                ],
            ),
            _number(
                "volume", "Volume", "volume_set", "volume_level", 0, 100, 1, "%",
                scale=0.01, expect={"attribute": "volume_level", "tolerance": 0.02},
            )
            if has(4)
            else None,
            _on_off("muted", "Mute", "volume_mute", "volume_mute", "is_volume_muted", "is_volume_muted")
            if has(8)
            else None,
            _from_list("source", "Source", "select_source", "source", attributes.get("source_list"), "source")
            if has(2048)
            else None,
            _from_list("sound_mode", "Sound mode", "select_sound_mode", "sound_mode", attributes.get("sound_mode_list"), "sound_mode")
            if has(65536)
            else None,
            _choice(
                "playback", "Playback",
                [
                    *([_option("Play", "media_play", once=True, states=["playing", "buffering"])] if has(16384) else []),
                    *([_option("Pause", "media_pause", once=True, states=["paused", "idle", "off", "standby"])] if has(1) else []),
                    *([_option("Stop", "media_stop", once=True)] if has(4096) else []),
                ],
            ),
        ]

    elif domain in ("number", "input_number"):
        low, high, step = attributes.get("min"), attributes.get("max"), attributes.get("step") or 1
        tolerance = step / 2 if isinstance(step, (int, float)) and not isinstance(step, bool) else 0.5
        found = [
            _number(
                "value", "Value", "set_value", "value", low, high, step, unit,
                expect={"state": True, "tolerance": tolerance},
            )
        ]

    elif domain == "siren":
        found = [
            _choice(
                "state", "Siren",
                [
                    *([_option("On", "turn_on", states=["on"])] if has(1) else []),
                    *([_option("Off", "turn_off", states=["off"])] if has(2) else []),
                ],
            )
        ]

    elif domain in ("text", "input_text"):
        found = [{"key": "value", "label": "Text", "type": "text", "service": "set_value", "field": "value", "expect": {"state": True}}]

    elif domain == "update":
        found = [_choice("install", "Update", [_option("Install the update", "install", once=True)])] if has(1) else []

    elif domain == "vacuum":
        found = [
            _choice(
                "command", "Vacuum",
                [
                    *([_option("Start cleaning", "start", once=True, states=["cleaning"])] if has(8192) else []),
                    *([_option("Pause", "pause", once=True, states=["paused", "idle", "docked"])] if has(4) else []),
                    *([_option("Stop", "stop", once=True)] if has(8) else []),
                    *([_option("Return to dock", "return_to_base", once=True, states=["returning", "docked"])] if has(16) else []),
                    *([_option("Clean spot", "clean_spot", once=True, states=["cleaning"])] if has(1024) else []),
                    *([_option("Locate", "locate", once=True)] if has(512) else []),
                ],
            ),
            _from_list("fan_speed", "Suction", "set_fan_speed", "fan_speed", attributes.get("fan_speed_list"), "fan_speed")
            if has(32)
            else None,
        ]

    elif domain == "valve":
        found = [
            _choice(
                "state", "Valve",
                [
                    *([_option("Open", "open_valve", states=["open", "opening"])] if has(1) else []),
                    *([_option("Closed", "close_valve", states=["closed", "closing"])] if has(2) else []),
                ],
            ),
            _number(
                "position", "Position", "set_valve_position", "position", 0, 100, 1, "% open",
                expect={"attribute": "current_position", "tolerance": 2},
            )
            if has(4)
            else None,
        ]

    elif domain == "water_heater":
        found = [
            _from_list("operation_mode", "Mode", "set_operation_mode", "operation_mode", attributes.get("operation_list"))
            if has(2)
            else None,
            _number(
                "temperature", "Target temperature", "set_temperature", "temperature",
                attributes.get("min_temp"), attributes.get("max_temp"), 1, unit,
                expect={"attribute": "temperature", "tolerance": 0.5},
            )
            if has(1)
            else None,
            _choice(
                "away_mode", "Away mode",
                [
                    _option("On", "set_away_mode", {"away_mode": True}, attribute="away_mode", text="on"),
                    _option("Off", "set_away_mode", {"away_mode": False}, attribute="away_mode", text="off"),
                ],
            )
            if has(4)
            else None,
        ]

    else:
        return None

    return [control for control in found if control]


def _fits(description: Mapping[str, Any], domain: str, features: int) -> bool:
    """Whether a service, as Home Assistant describes it, is one for this entity."""
    target = description.get("target")
    if not isinstance(target, Mapping):
        return False
    wanted = target.get("entity")
    if not wanted:
        return True
    for entry in wanted if isinstance(wanted, list) else [wanted]:
        if not isinstance(entry, Mapping):
            continue
        domains = entry.get("domain")
        if domains and domain not in (domains if isinstance(domains, list) else [domains]):
            continue
        needs = entry.get("supported_features")
        if needs and not any(isinstance(bit, int) and features & bit for bit in needs):
            continue
        return True
    return False


def _field_fits(field: Mapping[str, Any], features: int) -> bool:
    needs = (field.get("filter") or {}).get("supported_features") if isinstance(field.get("filter"), Mapping) else None
    return not needs or any(isinstance(bit, int) and features & bit for bit in needs)


def discovered_controls(
    entity_id: str,
    attributes: Mapping[str, Any],
    features: int,
    services: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """The settings of an entity of a kind not known here, read off its services.

    ``services`` is Home Assistant's description of every service of the
    entity's kind. A service that takes nothing becomes one choice of a
    "Command" setting. A service that takes one plain value (a number, a
    choice, yes or no, or text) becomes a setting of its own. A service that
    needs more than one value, or a value of another sort, is left out.

    What the entity should report afterwards is known only where it has an
    attribute named like the value; anything else is sent and not checked.
    """
    domain = entity_id.split(".", 1)[0]
    commands: list[dict[str, Any]] = []
    controls: list[dict[str, Any]] = []
    for service in sorted(services):
        description = services[service]
        if not _SERVICE.match(service) or service == "toggle" or not isinstance(description, Mapping):
            continue
        if not _fits(description, domain, features):
            continue
        fields = {
            name: field
            for name, field in (description.get("fields") or {}).items()
            if isinstance(field, Mapping) and name != "advanced_fields" and _field_fits(field, features)
        }
        required = [name for name, field in fields.items() if field.get("required")]
        if not fields or (not required and service in ("turn_on", "turn_off")):
            expect = {"turn_on": {"states": ["on"]}, "turn_off": {"states": ["off"]}}.get(service, {})
            commands.append(_option(_words(service), service, once=not expect, **expect))
            continue
        names = required or list(fields)
        if len(names) != 1:
            continue
        name = names[0]
        selector = fields[name].get("selector")
        selector = selector if isinstance(selector, Mapping) else {}
        label = _words(service[4:] if service.startswith("set_") else service)
        reports = name in attributes
        control: dict[str, Any] | None = None
        if "number" in selector:
            spec = selector["number"] if isinstance(selector["number"], Mapping) else {}
            control = _number(
                service, label, service, name,
                spec.get("min", attributes.get("min", 0)), spec.get("max", attributes.get("max", 100)),
                spec.get("step") if isinstance(spec.get("step"), (int, float)) else 1,
                str(spec.get("unit_of_measurement") or ""),
                expect={"attribute": name, "tolerance": 0.5} if reports else None,
            )
        elif "boolean" in selector:
            control = _choice(
                service, label,
                [
                    _option("On", service, {name: True}, **({"attribute": name, "flag": True} if reports else {})),
                    _option("Off", service, {name: False}, **({"attribute": name, "flag": False} if reports else {})),
                ],
            )
        else:
            spec = selector.get("select") if isinstance(selector.get("select"), Mapping) else {}
            listed: Any = [
                option.get("value") if isinstance(option, Mapping) else option
                for option in spec.get("options") or []
            ]
            if not listed:
                # The entity's own list of them, as "fan_modes" for "fan_mode".
                for attribute in (f"{name}s", f"{name}_list", f"available_{name}s", "options"):
                    if isinstance(attributes.get(attribute), (list, tuple)) and attributes[attribute]:
                        listed = attributes[attribute]
                        break
            if listed:
                control = _from_list(service, label, service, name, listed, name if reports else None)
                if control and not reports:
                    for option in control["options"]:
                        option.pop("expect", None)
            elif "text" in selector or not selector:
                control = {"key": service, "label": label, "type": "text", "service": service, "field": name}
        if control:
            controls.append(control)
    command = _choice("command", "Command", commands)
    return [*([command] if command else []), *controls]


def app_control(
    entity_id: str, attributes: Mapping[str, Any], features: Any
) -> dict[str, Any] | None:
    """The choices of an alarm or a lock that only the app offers, or None.

    A schedule never holds a code, so a choice that needs one is left out of
    an entity's settings. Setting a device by hand from the app is another
    matter: the code is typed each time, sent to the house with that one
    command and kept nowhere (Nosson, 9 December 2026). Each such choice is
    marked ``code``: "number" for digits, "text" for anything else. An alarm
    that takes no code at all still reports that arming needs one, so its
    arming is here too, with no mark.
    """
    domain = entity_id.split(".", 1)[0]
    bits = features if isinstance(features, int) and not isinstance(features, bool) else 0
    has = lambda bit: bool(bits & bit)  # noqa: E731
    code_format = attributes.get("code_format")
    code = ("number" if code_format == "number" else "text") if code_format else None

    def marked(option: dict[str, Any]) -> dict[str, Any]:
        return {**option, "code": code} if code else option

    options: list[dict[str, Any]] = []
    if domain == "alarm_control_panel":
        if attributes.get("code_arm_required"):
            for bit, state, label in (
                (1, "armed_home", "Arm home"),
                (2, "armed_away", "Arm away"),
                (4, "armed_night", "Arm night"),
                (32, "armed_vacation", "Arm vacation"),
                (16, "armed_custom_bypass", "Arm custom bypass"),
            ):
                if has(bit):
                    options.append(
                        marked(_option(label, f"alarm_{state.replace('armed', 'arm')}", states=[state, "arming"]))
                    )
        if code:
            options.append(marked(_option("Disarm", "alarm_disarm", states=["disarmed"])))
        label = "Alarm"
    elif domain == "lock":
        if code:
            options = [
                marked(_option("Lock", "lock", states=["locked", "locking"])),
                marked(_option("Unlock", "unlock", states=["unlocked", "unlocking", "open"])),
                *([marked(_option("Open", "open", states=["open", "opening", "unlocked"]))] if has(1) else []),
            ]
        label = "Lock"
    else:
        return None
    if not options:
        return None
    return {"key": "state", "label": label, "type": "choice", "options": options}


# The kinds of entity whose command can carry a code typed in the app.
TAKES_CODE = ("alarm_control_panel", "lock")


def controls_for(
    entity_id: str,
    attributes: Mapping[str, Any],
    features: Any,
    services: Mapping[str, Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Every setting of an entity beyond the schedule's own, for the website."""
    domain = entity_id.split(".", 1)[0]
    if domain in NEVER:
        return []
    bits = features if isinstance(features, int) and not isinstance(features, bool) else 0
    known = known_controls(entity_id, attributes, bits)
    if known is not None:
        return known
    if domain in OWN_FORMAT:
        return []
    return discovered_controls(entity_id, attributes, bits, services or {})


# --- running a command -------------------------------------------------------


def _number_of(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _plain(value: Any) -> bool:
    """A value a command may carry: text, a number, yes or no, or a short
    list of numbers, as a colour."""
    if isinstance(value, (str, int, float, bool)):
        return True
    return (
        isinstance(value, list)
        and 1 <= len(value) <= 5
        and all(isinstance(part, (int, float)) and not isinstance(part, bool) for part in value)
    )


def check_commands(entity_id: str, commands: Any) -> list[Mapping[str, Any]]:
    """Return an action's ``set`` as a list of commands, or raise ScheduleError."""
    if not isinstance(commands, list) or not commands:
        raise ScheduleError(f"{entity_id}: what to set is not understood")
    if len(commands) > MAX_COMMANDS:
        raise ScheduleError(f"{entity_id}: more than {MAX_COMMANDS} settings at once")
    for command in commands:
        if not isinstance(command, Mapping):
            raise ScheduleError(f"{entity_id}: a setting is not understood")
        service = command.get("service")
        if not isinstance(service, str) or not _SERVICE.match(service):
            raise ScheduleError(f"{entity_id}: {service!r} is not a command")
        data = command.get("data", {})
        if not isinstance(data, Mapping) or any(
            not isinstance(key, str) or key == "entity_id" or not _plain(value)
            for key, value in data.items()
        ):
            raise ScheduleError(f"{entity_id}: the values of {service} are not understood")
        expect = command.get("expect")
        if expect is not None and not isinstance(expect, Mapping):
            raise ScheduleError(f"{entity_id}: what {service} is checked by is not understood")
    return commands


def is_met(expect: Mapping[str, Any], state: str | None, attributes: Mapping[str, Any]) -> bool:
    """Whether an entity reports what a command expects of it."""
    every = expect.get("all")
    if isinstance(every, list):
        return all(isinstance(part, Mapping) and is_met(part, state, attributes) for part in every)
    states = expect.get("states")
    if isinstance(states, list) and states and state not in states:
        return False
    attribute = expect.get("attribute")
    if expect.get("state") is True:
        reported: Any = state
    elif isinstance(attribute, str):
        if attribute not in attributes:
            return False
        reported = attributes[attribute]
    else:
        return True
    if "flag" in expect:
        return bool(reported) is bool(expect["flag"]) and isinstance(reported, bool)
    if "value" in expect:
        wanted, got = _number_of(expect["value"]), _number_of(reported)
        if wanted is None or got is None:
            return False
        tolerance = _number_of(expect.get("tolerance")) or 0
        return abs(got - wanted) <= tolerance + 1e-9
    if "text" in expect:
        return str(reported) == str(expect["text"])
    return True


def describe_commands(commands: Any) -> str:
    """An action's ``set`` in words, as "Mode: Cool, Target temperature: 72 °F"."""
    if not isinstance(commands, list):
        return ""
    said = []
    for command in commands:
        if not isinstance(command, Mapping):
            continue
        words = command.get("says")
        said.append(words if isinstance(words, str) and words else _words(str(command.get("service", ""))))
    return ", ".join(said)
