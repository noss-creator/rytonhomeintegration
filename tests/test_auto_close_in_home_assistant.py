"""A cover that closes by itself, watched by the scheduler in a real Home Assistant core.

Uses the pretend house of tests/test_time_travel.py. Needs Home Assistant's
test tools, which do not load on Windows. On GitHub these tests run on Linux.
"""

from __future__ import annotations

from datetime import timedelta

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

GATE = "cover.gate"
NOW = local(START, "10:00")


async def _start(house, seconds=30, state="closed"):
    closed: list[str] = []

    async def close(call) -> None:
        closed.append(call.data["entity_id"])
        house.hass.states.async_set(call.data["entity_id"], "closed")

    house.hass.services.async_register("cover", "close_cover", close)
    house.hass.states.async_set(GATE, state)
    schedule = make_schedule()
    if seconds is not None:
        schedule["settings"]["auto_close"] = {GATE: seconds}
    house.write_schedule(schedule)
    await house.reload_schedule()
    await house.move_to(NOW)
    return closed


async def _open(house):
    house.hass.states.async_set(GATE, "opening")
    house.hass.states.async_set(GATE, "open")
    await house.hass.async_block_till_done()


async def test_a_gate_closes_so_long_after_it_is_opened(house):
    closed = await _start(house)
    await _open(house)
    await house.move_to(NOW + timedelta(seconds=29))
    await house.hass.async_block_till_done()
    assert closed == []
    await house.move_to(NOW + timedelta(seconds=31))
    await house.hass.async_block_till_done()
    assert closed == [GATE]


async def test_a_gate_closed_by_hand_is_not_closed_again(house):
    closed = await _start(house)
    await _open(house)
    house.hass.states.async_set(GATE, "closed")
    await house.hass.async_block_till_done()
    await house.move_to(NOW + timedelta(seconds=60))
    await house.hass.async_block_till_done()
    assert closed == []


async def test_with_no_setting_a_gate_stays_open(house):
    closed = await _start(house, seconds=None)
    await _open(house)
    await house.move_to(NOW + timedelta(seconds=600))
    await house.hass.async_block_till_done()
    assert closed == []


async def test_the_clients_switch_turns_it_off_for_the_whole_house(house):
    closed = await _start(house)
    await house.hass.services.async_call(
        "ryton_home_automations", "set_auto_close", {"auto_close": "off"}, blocking=True
    )
    await _open(house)
    await house.move_to(NOW + timedelta(seconds=60))
    await house.hass.async_block_till_done()
    assert closed == []
    # Switched back on while the gate stands open, it is closed after its wait.
    await house.hass.services.async_call(
        "ryton_home_automations", "set_auto_close", {"auto_close": "on"}, blocking=True
    )
    await house.move_to(NOW + timedelta(seconds=95))
    await house.hass.async_block_till_done()
    assert closed == [GATE]
