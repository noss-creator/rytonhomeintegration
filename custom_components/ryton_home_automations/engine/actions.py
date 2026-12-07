"""Turns one automation's rooms into the ordered steps that carry it out.

Scenes go first, one at a time. Entities follow in groups, with a pause
between groups. The numbers are the house's pacing settings. Each call also
says what the entity should look like afterwards, so the result can be
checked and the misses retried.

Nothing here talks to Home Assistant. It only decides what to ask for.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, time, timedelta
from typing import Any

from .controls import check_commands, is_met as command_is_met
from .time_resolver import ScheduleError

# Domains that are not simply switched on and off.
_COVER = "cover"
_SELECTS = ("select", "input_select")
_SCENE = "scene"

# The ways a light is given a colour. One call can hold only one of them.
_COLOURS = frozenset(
    {
        "rgb_color", "rgbw_color", "rgbww_color", "hs_color", "xy_color",
        "color_name", "color_temp_kelvin", "white",
    }
)

# How far a reported brightness or position may be from the one asked for.
_BRIGHTNESS_TOLERANCE = 3  # out of 255
_POSITION_TOLERANCE = 2  # percent


@dataclass(frozen=True)
class Expected:
    """What an entity should report once a call has taken effect."""

    states: tuple[str, ...] = ()
    attribute: str | None = None
    value: float | None = None
    tolerance: float = 0
    # For a command of ``set``: what the schedule says the entity should report.
    expect: Mapping[str, Any] | None = None
    # For commands sent in the same call as the entity's own setting.
    also: tuple[Mapping[str, Any], ...] = ()

    def is_met(self, state: str | None, attributes: Mapping[str, Any]) -> bool:
        if any(not command_is_met(part, state, attributes) for part in self.also):
            return False
        if self.expect is not None:
            return command_is_met(self.expect, state, attributes)
        if self.states and state not in self.states:
            return False
        if self.attribute is not None:
            reported = attributes.get(self.attribute)
            if not isinstance(reported, (int, float)) or isinstance(reported, bool):
                return False
            if abs(reported - self.value) > self.tolerance:
                return False
        return True


@dataclass(frozen=True)
class WhenOn:
    """A light that is on, and brighter (``lower``) or dimmer (``raise``) than a level.

    It is looked at when the automation runs. A light that is off, or
    already at or past the level, or that has no brightness, is left alone.
    """

    direction: str
    brightness: int  # out of 255

    def holds(self, state: str | None, attributes: Mapping[str, Any]) -> bool:
        if state != "on":
            return False
        reported = attributes.get("brightness")
        if not isinstance(reported, (int, float)) or isinstance(reported, bool):
            return False
        if self.direction == "lower":
            return reported > self.brightness + _BRIGHTNESS_TOLERANCE
        return reported < self.brightness - _BRIGHTNESS_TOLERANCE


def when_on_of(entity_id: str, action: Any) -> tuple[str, float] | None:
    """Return ("lower" or "raise", percent) for a light changed only if it is on.

    None where the action is another kind. Raise where it is not understood.
    """
    if not isinstance(action, Mapping) or "when_on" not in action:
        return None
    if entity_id.split(".", 1)[0] != "light":
        raise ScheduleError(f"{entity_id}: only a light can be dimmed if it is on")
    if set(action) - {"fade_seconds"} != {"when_on", "brightness_pct"}:
        raise ScheduleError(
            f"{entity_id}: a light changed only if it is on has a brightness and nothing else"
        )
    direction = action["when_on"]
    if direction not in ("lower", "raise"):
        raise ScheduleError(f"{entity_id}: a light that is on is lowered or raised")
    pct = action["brightness_pct"]
    if isinstance(pct, bool) or not isinstance(pct, (int, float)):
        raise ScheduleError(f"{entity_id}: the brightness is not a number")
    if not 1 <= pct <= 100:
        raise ScheduleError(f"{entity_id}: the brightness is not 1 to 100")
    return direction, pct


@dataclass(frozen=True)
class Call:
    """One service call. ``expected`` is None where the result cannot be checked."""

    room: str
    entity_id: str
    domain: str
    service: str
    data: Mapping[str, Any] = field(default_factory=dict)
    expected: Expected | None = None
    # Where set, the call is made only while this holds, and has taken
    # effect once it no longer does.
    only_if: WhenOn | None = None


@dataclass(frozen=True)
class Step:
    """Calls made together, followed by a pause before the next step."""

    calls: tuple[Call, ...]
    pause_seconds: float


# The warning blink, in seconds: on, off, three times, then a break, and
# the same again. Afterwards each entity goes back to how it was.
_BLINK_ON = 0.2
_BLINK_OFF = 0.05
_BLINK_BREAK = 0.5
_BLINK_TIMES = 3
_BLINK_ROUNDS = 2
# Added to each of them in a house whose lights cannot keep up.
_BLINK_SLOWER_BY = 0.2


def is_blink(entity_id: str, action: Any) -> bool:
    """Whether an action is the warning blink. Raise where it is not understood."""
    if not isinstance(action, Mapping) or "blink" not in action:
        return False
    if set(action) != {"blink"} or action["blink"] is not True:
        raise ScheduleError(f"{entity_id}: the blink is not understood")
    if entity_id.split(".", 1)[0] in (_COVER, _SCENE, *_SELECTS):
        raise ScheduleError(f"{entity_id}: only something switched on and off can blink")
    return True


def blink_pattern(slow: bool = False) -> list[tuple[str, float]]:
    """The blink as steps: "on" or "off", and how long to wait after it."""
    extra = _BLINK_SLOWER_BY if slow else 0
    steps: list[tuple[str, float]] = []
    for _round in range(_BLINK_ROUNDS):
        for number in range(_BLINK_TIMES):
            steps.append(("on", _BLINK_ON + extra))
            last = number == _BLINK_TIMES - 1
            steps.append(("off", (_BLINK_BREAK if last else _BLINK_OFF) + extra))
    # Nothing is waited for after the last one: the entities are put back.
    steps[-1] = ("off", 0)
    return steps


def blink_entities(rooms: Mapping[str, Any], rooms_off: Collection[str] = ()) -> list[str]:
    """The entities an automation blinks, leaving out rooms switched off."""
    found: list[str] = []
    for room, body in rooms.items():
        if room in rooms_off or not isinstance(body, Mapping):
            continue
        entities = body.get("entities")
        if not isinstance(entities, Mapping):
            continue
        found += [
            entity_id
            for entity_id, action in entities.items()
            if is_blink(entity_id, action) and entity_id not in found
        ]
    return found


@dataclass(frozen=True)
class Cycle:
    """An entity switched on and off in turn, from an automation's time to an end.

    The end is either ``for_minutes`` after the start or the clock time
    ``until``. At the end the entity is switched off.
    """

    on_minutes: int
    off_minutes: int
    for_minutes: int | None = None
    until: time | None = None


# The longest a cycle can run.
MAX_CYCLE_MINUTES = 24 * 60

_CYCLE_KEYS = (
    {"on_minutes", "off_minutes", "for_minutes"},
    {"on_minutes", "off_minutes", "until"},
)


def _whole_minutes(entity_id: str, value: Any, what: str) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= MAX_CYCLE_MINUTES
    ):
        raise ScheduleError(
            f"{entity_id}: a cycle's {what} is a whole number of minutes, "
            f"1 to {MAX_CYCLE_MINUTES}"
        )
    return value


def cycle_of(entity_id: str, action: Any) -> Cycle | None:
    """Return the cycle an action asks for, or None where it asks for none."""
    if not isinstance(action, Mapping) or "cycle" not in action:
        return None
    spec = action["cycle"]
    if set(action) != {"cycle"} or not isinstance(spec, Mapping):
        raise ScheduleError(f"{entity_id}: the cycle is not understood")
    if entity_id.split(".", 1)[0] in (_COVER, _SCENE, *_SELECTS):
        raise ScheduleError(f"{entity_id}: only something switched on and off can cycle")
    if set(spec) not in _CYCLE_KEYS:
        raise ScheduleError(
            f"{entity_id}: a cycle has on_minutes, off_minutes and either "
            "for_minutes or until"
        )
    on = _whole_minutes(entity_id, spec["on_minutes"], "time on")
    off = _whole_minutes(entity_id, spec["off_minutes"], "time off")
    if "for_minutes" in spec:
        length = _whole_minutes(entity_id, spec["for_minutes"], "length")
        return Cycle(on, off, for_minutes=length)
    try:
        until = time.fromisoformat(spec["until"])
    except (TypeError, ValueError):
        raise ScheduleError(f"{entity_id}: a cycle's end is not a clock time") from None
    return Cycle(on, off, until=until)


def cycle_moments(cycle: Cycle, start: datetime) -> list[tuple[datetime, str]]:
    """Every moment after ``start`` at which a cycle switches, with "on" or "off".

    The entity is switched on at ``start`` by the automation itself. The
    last moment is the end, and is always "off". An end at a clock time that
    is not after the start is that time on the next day.
    """
    if cycle.for_minutes is not None:
        end = start + timedelta(minutes=cycle.for_minutes)
    else:
        end = datetime.combine(start.date(), cycle.until, start.tzinfo)
        if end <= start:
            end = datetime.combine(
                start.date() + timedelta(days=1), cycle.until, start.tzinfo
            )
    moments: list[tuple[datetime, str]] = []
    at = start
    while True:
        at += timedelta(minutes=cycle.on_minutes)
        if at >= end:
            break
        moments.append((at, "off"))
        at += timedelta(minutes=cycle.off_minutes)
        if at >= end:
            break
        moments.append((at, "on"))
    moments.append((end, "off"))
    return moments


def _entity_calls(
    room: str, entity_id: str, action: Any, automation_fade: float, catching_up: bool = False
) -> list[Call]:
    """The calls that carry out one entity's action, in order.

    Its own setting comes first (on, off, a position, an option), then each
    command of ``set``. An action may hold only one of the two.

    ``catching_up`` is for bringing a room to where it should be now, as
    after a restart: a command marked ``once``, as a button press, is
    something done at a moment and is left out.
    """
    if not isinstance(action, Mapping):
        raise ScheduleError(f"{entity_id}: the action is not understood")
    if "set" not in action:
        return [_entity_call(room, entity_id, action, automation_fade)]
    domain = entity_id.split(".", 1)[0]
    if domain == _SCENE:
        raise ScheduleError(f"{entity_id}: the action does not fit this kind of entity")
    own = {key: value for key, value in action.items() if key != "set"}
    if "cycle" in own or "blink" in own:
        raise ScheduleError(f"{entity_id}: a cycle or a blink has no other settings")
    if "when_on" in own:
        raise ScheduleError(
            f"{entity_id}: a light changed only if it is on has no other settings"
        )
    calls = [_entity_call(room, entity_id, own, automation_fade)] if set(own) - {"fade_seconds"} else []
    for command in check_commands(entity_id, action["set"]):
        if catching_up and command.get("once") is True:
            continue
        expect = command.get("expect")
        if domain == "light" and command["service"] == "turn_on":
            # A light's colour, white temperature and effect go in the call
            # that switches it on, so a fade covers them too.
            first = calls[0] if calls and calls[0].service == "turn_on" else None
            if first is None:
                fade = own.get("fade_seconds", automation_fade)
                first = Call(
                    room, entity_id, domain, "turn_on",
                    {"transition": fade} if fade else {}, Expected(("on",)),
                )
                calls.insert(0, first)
            data = dict(first.data)
            added = dict(command.get("data") or {})
            if _COLOURS & set(added):
                # Home Assistant refuses two colours in one call: the last wins.
                for key in _COLOURS:
                    data.pop(key, None)
            data.update(added)
            calls[0] = replace(
                first, data=data,
                expected=replace(first.expected, also=(*first.expected.also, *([expect] if expect else []))),
            )
            continue
        calls.append(
            Call(
                room, entity_id, domain, command["service"], dict(command.get("data") or {}),
                Expected(expect=expect) if expect else None,
            )
        )
    return calls


def _entity_call(
    room: str, entity_id: str, action: Any, automation_fade: float
) -> Call:
    if not isinstance(action, Mapping):
        raise ScheduleError(f"{entity_id}: the action is not understood")
    domain = entity_id.split(".", 1)[0]
    if cycle_of(entity_id, action) is not None:
        # The automation starts the cycle by switching the entity on. The
        # day's list holds every later moment of it.
        return Call(room, entity_id, domain, "turn_on", {}, Expected(("on",)))
    keys = set(action) - {"fade_seconds"}
    fade = action.get("fade_seconds", automation_fade)

    when_on = when_on_of(entity_id, action)
    if when_on is not None:
        # Sent only if the light is on and past the level when this runs.
        direction, pct = when_on
        data = {"brightness_pct": pct}
        if fade:
            data["transition"] = fade
        return Call(
            room, entity_id, domain, "turn_on", data,
            only_if=WhenOn(direction, round(pct * 255 / 100)),
        )

    if keys == {"option"}:
        if domain not in _SELECTS:
            raise ScheduleError(f"{entity_id}: only a mode list has options")
        option = action["option"]
        return Call(
            room, entity_id, domain, "select_option", {"option": option},
            Expected(states=(option,)),
        )

    if keys == {"position"}:
        if domain != _COVER:
            raise ScheduleError(f"{entity_id}: only a shade has a position")
        position = action["position"]
        if isinstance(position, bool) or not isinstance(position, (int, float)):
            raise ScheduleError(f"{entity_id}: the position is not a number")
        if not 0 <= position <= 100:
            raise ScheduleError(f"{entity_id}: the position is not 0 to 100")
        return Call(
            room, entity_id, domain, "set_cover_position", {"position": position},
            Expected(
                attribute="current_position", value=position,
                tolerance=_POSITION_TOLERANCE,
            ),
        )

    state = action.get("state")

    if domain == _COVER:
        if keys != {"state"} or state not in ("open", "closed"):
            raise ScheduleError(f"{entity_id}: a shade is open, closed or a position")
        if state == "open":
            return Call(room, entity_id, domain, "open_cover", {}, Expected(("open",)))
        return Call(room, entity_id, domain, "close_cover", {}, Expected(("closed",)))

    if domain in _SELECTS or domain == _SCENE:
        raise ScheduleError(f"{entity_id}: the action does not fit this kind of entity")

    if state == "off" and keys == {"state"}:
        data = {"transition": fade} if domain == "light" and fade else {}
        return Call(room, entity_id, domain, "turn_off", data, Expected(("off",)))

    if state == "on" and keys <= {"state", "brightness_pct"}:
        data: dict[str, Any] = {}
        expected = Expected(("on",))
        if "brightness_pct" in action:
            if domain != "light":
                raise ScheduleError(f"{entity_id}: only a light has a brightness")
            pct = action["brightness_pct"]
            if isinstance(pct, bool) or not isinstance(pct, (int, float)):
                raise ScheduleError(f"{entity_id}: the brightness is not a number")
            if not 1 <= pct <= 100:
                raise ScheduleError(f"{entity_id}: the brightness is not 1 to 100")
            data["brightness_pct"] = pct
            expected = Expected(
                ("on",), "brightness", round(pct * 255 / 100), _BRIGHTNESS_TOLERANCE
            )
        if domain == "light" and fade:
            data["transition"] = fade
        return Call(room, entity_id, domain, "turn_on", data, expected)

    raise ScheduleError(f"{entity_id}: the action is not understood")


def room_fade(room: str, body: Mapping[str, Any], otherwise: float) -> float:
    """The fade of one room: its own if it has one, or ``otherwise``."""
    if "fade_seconds" not in body:
        return otherwise
    fade = body["fade_seconds"]
    if isinstance(fade, bool) or not isinstance(fade, (int, float)) or fade < 0:
        raise ScheduleError(f"{room}: the fade is not a number of seconds")
    return fade


def fade_in_room(room: str, body: Mapping[str, Any], automation_fade: float) -> float:
    """The fade a room runs with in an automation.

    An automation's own fade, where it has one, overrides the fade of every
    room in it, and a scene's saved fade. With none, the room's own counts.
    """
    own = room_fade(room, body, 0)  # Raises if it is not a number of seconds.
    return automation_fade if automation_fade and automation_fade > 0 else own


def _after_when_on(entity_id: str, before: Any, action: Any) -> Any:
    """What a light is left as by ``action``, coming after ``before``.

    A light changed only if it is on depends on what came before it. After
    an automation that switched the light on, it is on at the level the two
    come to; where it was switched on with no level, it is left on as it
    is. After one that switched it off, it is off. After a cycle, the cycle
    stands. With nothing before it, it stays as it is: the light is changed
    only if it is found on.
    """
    when_on = when_on_of(entity_id, action)
    if when_on is None or not isinstance(before, Mapping):
        return action
    direction, pct = when_on
    limit = min if direction == "lower" else max
    earlier = when_on_of(entity_id, before)
    if earlier is not None:
        # Two in a row. The same way: the further of the two. Opposite
        # ways: the later one.
        if earlier[0] != direction:
            return action
        return {**action, "brightness_pct": limit(earlier[1], pct)}
    if before.get("state") == "off" or "cycle" in before:
        return before
    if before.get("state") != "on":
        return action
    had = before.get("brightness_pct")
    if isinstance(had, bool) or not isinstance(had, (int, float)):
        return before
    return {**before, "brightness_pct": limit(had, pct)}


def latest_state(missed: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Combine automations that were missed into the state the house should be in now.

    ``missed`` holds the ``rooms`` of each missed automation, in time order.
    Nothing in between is replayed: each room is brought straight to where
    it should be.

    A scene is a snapshot of its whole room. So for each room the result is
    the latest scene that was set there, if any, followed by the entities
    set after that scene, each in the last state asked for. Entities set
    before the scene are dropped, since the scene replaced them.

    The result has the shape of an automation's ``rooms``, except that a
    room may hold both a scene and entities. Pass it to ``plan_steps`` with
    ``merged=True``.
    """
    combined: dict[str, dict[str, Any]] = {}
    for rooms in missed:
        for room, body in rooms.items():
            if not isinstance(body, Mapping):
                raise ScheduleError(f"{room}: the room is not understood")
            if "scene" in body:
                combined[room] = {"scene": body["scene"], "entities": {}}
            # A room may hold a scene with entities set after it, where the
            # client changed a room that uses a scene.
            now = combined.setdefault(room, {"entities": {}})
            for entity_id, action in (body.get("entities") or {}).items():
                if is_blink(entity_id, action):
                    # A blink leaves the entity as it was.
                    continue
                action = _after_when_on(entity_id, now["entities"].get(entity_id), action)
                # Moved to the end, so entities run in the order they
                # were last set.
                now["entities"].pop(entity_id, None)
                now["entities"][entity_id] = action
    return {
        room: {key: value for key, value in body.items() if value}
        for room, body in combined.items()
        if body.get("scene") or body["entities"]
    }


def plan_steps(
    rooms: Mapping[str, Any],
    *,
    fade_seconds: float = 0,
    group_size: int = 5,
    pause_seconds: float = 1,
    rooms_off: Collection[str] = (),
    merged: bool = False,
) -> list[Step]:
    """Return the steps that carry out one automation.

    ``rooms`` is the automation's ``rooms`` from the schedule. ``rooms_off``
    holds the rooms whose scheduling is switched off; they are skipped.

    ``merged`` is for the result of ``latest_state``, where a room may hold
    a scene and entities together. The scene runs first, then the entities.

    ``fade_seconds`` is the automation's own fade. Above 0 it overrides the
    fade of every room, and of a scene; at 0 each room fades by its own.
    """
    if isinstance(group_size, bool) or not isinstance(group_size, int) or group_size < 1:
        raise ScheduleError(f"The group size must be 1 or more, not {group_size!r}")

    scenes: list[Call] = []
    entities: list[Call] = []
    for room, body in rooms.items():
        if room in rooms_off:
            continue
        if not isinstance(body, Mapping):
            raise ScheduleError(f"{room}: the room is not understood")
        has_scene, has_entities = "scene" in body, "entities" in body
        if not (has_scene or has_entities) or (has_scene and has_entities and not merged):
            raise ScheduleError(f"{room}: a room holds either entities or a scene")
        if has_scene:
            scene = body["scene"]
            if not isinstance(scene, str) or not scene.startswith("scene."):
                raise ScheduleError(f"{room}: {scene!r} is not a scene")
            # A scene fades by the automation's fade, or else the room's own.
            own = fade_in_room(room, body, fade_seconds)
            scenes.append(
                Call(room, scene, _SCENE, "turn_on", {"transition": own} if own else {})
            )
        if has_entities:
            fade = fade_in_room(room, body, fade_seconds)
            for entity_id, action in body["entities"].items():
                if is_blink(entity_id, action):
                    # Blinked by the scheduler, apart from these steps.
                    continue
                entities.extend(_entity_calls(room, entity_id, action, fade, merged))

    steps = [Step((scene,), pause_seconds) for scene in scenes]
    for start in range(0, len(entities), group_size):
        steps.append(Step(tuple(entities[start : start + group_size]), pause_seconds))
    return steps
