"""One entity set by the client from the app, now or for a while.

The client's setting for a while is a temporary change of kind ``hold``; how
a date's list takes it is in ``day_list``. Here is only how an entity stands
now, as a setting of the schedule's own, to go back to where the schedule
never sets it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def action_from_state(entity_id: str, state: str | None, attributes: Mapping[str, Any]) -> dict[str, Any] | None:
    """How an entity stands now, as a schedule setting, or None where that cannot be said.

    Lights, switches, fans, on/off helpers, shades and mode lists only: the
    kinds with settings of their own. Anything else is not put back.
    """
    if state in (None, "unavailable", "unknown"):
        return None
    domain = entity_id.split(".", 1)[0]
    if domain == "light":
        if state == "off":
            return {"state": "off"}
        if state != "on":
            return None
        brightness = attributes.get("brightness")
        if isinstance(brightness, (int, float)) and not isinstance(brightness, bool) and brightness > 0:
            return {"state": "on", "brightness_pct": max(1, min(100, round(brightness / 255 * 100)))}
        return {"state": "on"}
    if domain in ("switch", "input_boolean", "fan"):
        return {"state": state} if state in ("on", "off") else None
    if domain == "cover":
        position = attributes.get("current_position")
        if isinstance(position, (int, float)) and not isinstance(position, bool):
            return {"position": int(position)}
        return {"state": state} if state in ("open", "closed") else None
    if domain in ("select", "input_select"):
        return {"option": state}
    return None
