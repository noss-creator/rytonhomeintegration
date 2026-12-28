"""A gate or garage door with one button: a pulse (Nosson, 28 December 2026).

Such a door has no open and no close of its own. Every command is the same
pulse, and its mechanism decides what the pulse does by where the door is.
So the house never sends one blind:

- a door already where it was asked to go is sent nothing
- a door on its way there is sent nothing
- a door moving the other way is waited for, and then looked at again
- once the door reports opening or closing, the command is done and is never
  sent again, even if the door then turns back on something in its way
- only where, after the time it takes to open or close and 5 seconds more,
  the door has neither moved nor arrived is the pulse sent again, three
  times in all

The house settings hold ``pulse_doors``: each such cover with how many
seconds it takes to open and to close.

Nothing here talks to Home Assistant.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

# The shortest and the longest time a door takes, in seconds.
SHORTEST = 1
LONGEST = 600
# Added to the door's own time before it is looked at.
MARGIN = 5
ATTEMPTS = 3
# How often the door is looked at while it is waited for.
POLL = 0.5

MOVING = ("opening", "closing")
OPEN, CLOSED, STOP = "open", "closed", "stop"
_NOT_ANSWERING = (None, "unavailable", "unknown", "")

Read = Callable[[], "str | None"]
Send = Callable[[str], Awaitable[None]]
Sleep = Callable[[float], Awaitable[None]]


def pulse_doors(settings: Any) -> dict[str, tuple[float, float]]:
    """Each one-button door, with the seconds it takes to open and to close.

    An entry that is not understood is left out: it must never stop the
    schedule from running.
    """
    listed = settings.get("pulse_doors") if isinstance(settings, Mapping) else None
    if not isinstance(listed, Mapping):
        return {}
    found: dict[str, tuple[float, float]] = {}
    for entity_id, times in listed.items():
        if not isinstance(entity_id, str) or not entity_id.startswith("cover."):
            continue
        if not isinstance(times, Mapping):
            continue
        both = (times.get("open_seconds"), times.get("close_seconds"))
        if any(isinstance(one, bool) or not isinstance(one, (int, float)) for one in both):
            continue
        if all(SHORTEST <= one <= LONGEST for one in both):
            found[entity_id] = (float(both[0]), float(both[1]))
    return found


@dataclass(frozen=True)
class Outcome:
    """What a command to a one-button door came to.

    ``reason`` is None where the command is done. ``moving`` says the door
    was seen on its way, so it is looked at once more when it should have
    arrived. ``sent`` is how many pulses went out.
    """

    reason: str | None = None
    moving: bool = False
    sent: int = 0


async def _wait(read: Read, sleep: Sleep, until: Callable[["str | None"], bool], seconds: float) -> "str | None":
    """Look at the door until ``until`` holds or the time is up. Return how it then stands."""
    waited = 0.0
    state = read()
    while not until(state) and waited < seconds:
        await sleep(POLL)
        waited += POLL
        state = read()
    return state


async def run_door(
    want: str,
    read: Read,
    send: Send,
    sleep: Sleep,
    open_seconds: float,
    close_seconds: float,
    *,
    margin: float = MARGIN,
    attempts: int = ATTEMPTS,
) -> Outcome:
    """Bring a one-button door to ``want``: open, closed, or stop.

    ``read`` gives the door's state as it reports it, ``send`` sends the
    command for ``want``, which to the door is one pulse.
    """
    state = read()
    if state in _NOT_ANSWERING:
        return Outcome("it is not answering, so nothing was sent")

    if want == STOP:
        if state not in MOVING:
            return Outcome()
        sent, error = 0, None
        for _ in range(attempts):
            was = state
            try:
                await send(want)
                sent += 1
            except Exception as err:  # noqa: BLE001 - tried again, and said if it never worked
                error = f"could not be sent: {err}"
            state = await _wait(read, sleep, lambda now: now != was, margin)
            if state != was:
                return Outcome(sent=sent)
        return Outcome(error or f"it did not stop: its state is {state}", sent=sent)

    going = "opening" if want == OPEN else "closing"
    if state in MOVING and state != going:
        # Moving the other way: it is left to finish, never pulsed mid-way.
        other = close_seconds if want == OPEN else open_seconds
        state = await _wait(read, sleep, lambda now: now not in MOVING or now == going, other + margin)
        if state in MOVING and state != going:
            return Outcome(f"it was still {state}, so nothing was sent")
        if state in _NOT_ANSWERING:
            return Outcome("it is not answering, so nothing was sent")
    if state == want:
        return Outcome()
    if state == going:
        return Outcome(moving=True)

    travel = open_seconds if want == OPEN else close_seconds
    sent, error = 0, None
    for _ in range(attempts):
        try:
            await send(want)
            sent += 1
            error = None
        except Exception as err:  # noqa: BLE001 - tried again, and said if it never worked
            error = f"could not be sent: {err}"
        # Opening or closing, either is the door answering: one that turns
        # back on something in its way has still taken the command.
        state = await _wait(read, sleep, lambda now: now in MOVING or now == want, travel + margin)
        if state in MOVING:
            return Outcome(moving=True, sent=sent)
        if state == want:
            return Outcome(sent=sent)
    return Outcome(error or f"it did not move: its state is {state}", sent=sent)
