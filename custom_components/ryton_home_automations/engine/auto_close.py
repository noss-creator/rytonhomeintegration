"""Covers that close by themselves so long after they are opened.

The house settings may hold ``auto_close``: for a gate, a garage door or any
other cover, how many seconds after it is opened the house closes it. It
applies at all times, whoever or whatever opened it, and is no part of any
day's list.

Nothing here talks to Home Assistant.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

# The shortest and the longest wait, in seconds.
SHORTEST = 1
LONGEST = 3600


def auto_close(settings: Any) -> dict[str, float]:
    """Each cover that closes by itself, with its wait in seconds.

    An entry that is not understood is left out: it must never stop the
    schedule from running.
    """
    listed = settings.get("auto_close") if isinstance(settings, Mapping) else None
    if not isinstance(listed, Mapping):
        return {}
    found: dict[str, float] = {}
    for entity_id, seconds in listed.items():
        if not isinstance(entity_id, str) or not entity_id.startswith("cover."):
            continue
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
            continue
        if SHORTEST <= seconds <= LONGEST:
            found[entity_id] = float(seconds)
    return found
