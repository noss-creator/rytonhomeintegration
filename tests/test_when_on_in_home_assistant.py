"""A light dimmed only if it is on, run by the scheduler in a real Home Assistant core.

Uses the pretend house of tests/test_time_travel.py. Needs Home Assistant's
test tools, which do not load on Windows. On GitHub these tests run on Linux.
"""

from __future__ import annotations

import pytest

pytest.importorskip("pytest_homeassistant_custom_component.common")

from .test_day_list import make_schedule  # noqa: E402
from .test_time_travel import (  # noqa: E402, F401
    START,
    _enable_custom_integrations,
    _instant_waits,
    house,
    local,
)

BRIGHT = "light.bright"
DIM = "light.dim"
OFF = "light.off"


async def test_only_a_light_that_is_on_and_brighter_is_dimmed(house):
    schedule = make_schedule()
    dim = {"when_on": "lower", "brightness_pct": 60}
    schedule["days"]["weekday"]["automations"][0]["rooms"] = {
        "dining": {"entities": {BRIGHT: dim, DIM: dim, OFF: dim}}
    }
    house.hass.states.async_set(BRIGHT, "on", {"brightness": 255})
    house.hass.states.async_set(DIM, "on", {"brightness": 77})
    house.hass.states.async_set(OFF, "off")
    house.write_schedule(schedule)
    await house.reload_schedule()
    await house.move_to(local(START, "07:00"))
    assert house.light_calls == [(BRIGHT, "turn_on")]
    assert house.hass.states.get(OFF).state == "off"
    assert house.hass.states.get(DIM).attributes["brightness"] == 77
