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


async def test_a_gate_kept_open_is_not_closed_until_it_is_closed_by_someone(house):
    """Nosson, 16 December 2026: "until I close it"; then it closes by itself again."""
    from custom_components.ryton_home_automations.const import DOMAIN

    closed = await _start(house)
    await house.hass.services.async_call(DOMAIN, "keep_open", {"entity_id": GATE}, blocking=True)
    await _open(house)
    await house.move_to(NOW + timedelta(minutes=10))
    await house.hass.async_block_till_done()
    assert closed == []
    # Closed by someone: the next time it is opened it closes by itself again.
    house.hass.states.async_set(GATE, "closed")
    await house.hass.async_block_till_done()
    await _open(house)
    await house.move_to(NOW + timedelta(minutes=10, seconds=31))
    await house.hass.async_block_till_done()
    assert closed == [GATE]


async def test_a_gate_kept_open_for_a_while_closes_after_it(house):
    from custom_components.ryton_home_automations.const import DOMAIN

    closed = await _start(house)
    await _open(house)
    await house.hass.services.async_call(DOMAIN, "keep_open", {"entity_id": GATE, "minutes": 30}, blocking=True)
    await house.move_to(NOW + timedelta(minutes=29))
    await house.hass.async_block_till_done()
    assert closed == []
    # The time is up: still open, it closes after its usual wait, counted from then.
    await house.move_to(NOW + timedelta(minutes=30, seconds=1))
    await house.hass.async_block_till_done()
    assert closed == []
    await house.move_to(NOW + timedelta(minutes=30, seconds=40))
    await house.hass.async_block_till_done()
    assert closed == [GATE]


async def test_ending_keep_open_closes_a_gate_that_is_open(house):
    from custom_components.ryton_home_automations.const import DOMAIN

    closed = await _start(house)
    await house.hass.services.async_call(DOMAIN, "keep_open", {"entity_id": GATE}, blocking=True)
    await _open(house)
    answer = await house.hass.services.async_call(
        DOMAIN, "end_keep_open", {"entity_id": GATE}, blocking=True, return_response=True
    )
    assert answer == {"ended": True}
    await house.move_to(NOW + timedelta(seconds=31))
    await house.hass.async_block_till_done()
    assert closed == [GATE]


async def _start_pulse(house, answer):
    """A one-button door: each command is a pulse, and ``answer`` is what the door then reports."""
    sent: list[str] = []

    def service(name):
        async def pulse(call) -> None:
            sent.append(name)
            if answer is not None:
                house.hass.states.async_set(call.data["entity_id"], answer)

        return pulse

    for name in ("open_cover", "close_cover", "stop_cover"):
        house.hass.services.async_register("cover", name, service(name))
    house.hass.states.async_set(GATE, "closed")
    schedule = make_schedule()
    schedule["settings"]["auto_close"] = {GATE: 30}
    schedule["settings"]["pulse_doors"] = {GATE: {"open_seconds": 20, "close_seconds": 25}}
    house.write_schedule(schedule)
    await house.reload_schedule()
    await house.move_to(NOW)
    return sent


async def test_a_one_button_door_is_pulsed_once_when_it_reports_moving(house):
    """Nosson, 28 December 2026: once it reports opening or closing the command is done."""
    sent = await _start_pulse(house, "closing")
    await _open(house)
    await house.move_to(NOW + timedelta(seconds=31))
    await house.hass.async_block_till_done()
    assert sent == ["close_cover"]


async def test_a_one_button_door_that_does_not_move_is_pulsed_three_times(house):
    sent = await _start_pulse(house, None)
    await _open(house)
    await house.move_to(NOW + timedelta(seconds=31))
    await house.hass.async_block_till_done()
    assert sent == ["close_cover"] * 3


async def test_a_one_button_door_on_its_way_is_stopped_from_the_app(house):
    from custom_components.ryton_home_automations.const import DOMAIN

    sent = await _start_pulse(house, "open")
    house.hass.states.async_set(GATE, "opening")
    await house.hass.async_block_till_done()
    answer = await house.hass.services.async_call(
        DOMAIN,
        "set_entity",
        {"room": "den", "entity_id": GATE, "action": {"state": "stop"}},
        blocking=True,
        return_response=True,
    )
    assert answer["ok"] is True
    assert sent == ["stop_cover"]
