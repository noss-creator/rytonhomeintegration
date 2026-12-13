"""Setting one entity from the app, now or for a while, in a real Home Assistant core."""

from __future__ import annotations

import pytest

pytest.importorskip("pytest_homeassistant_custom_component.common")

from custom_components.ryton_home_automations.const import DOMAIN  # noqa: E402

from .test_away_in_home_assistant import DEN, _start  # noqa: E402
from .test_day_list import make_schedule  # noqa: E402
from .test_time_travel import (  # noqa: E402, F401
    START,
    _enable_custom_integrations,
    _instant_waits,
    house,
    local,
)


def night_switches_the_den_off():
    schedule = make_schedule()
    for automation in schedule["days"]["weekday"]["automations"]:
        if automation["id"] == "night":
            automation["rooms"]["den"] = {"entities": {DEN: {"state": "off"}}}
    return schedule


async def _set(house, **data):
    answer = await house.hass.services.async_call(
        DOMAIN, "set_entity", {"room": "den", "entity_id": DEN, **data},
        blocking=True, return_response=True,
    )
    await house.hass.async_block_till_done()
    return answer


async def test_set_with_no_time_is_set_now_and_kept_nowhere(house):
    await _start(house, night_switches_the_den_off())
    change = await _set(house, action={"state": "off"})
    assert change is None
    assert house.light_calls == [(DEN, "turn_off")]


async def test_set_for_a_while_goes_back_to_how_it_was_where_the_schedule_never_set_it(house):
    await _start(house, night_switches_the_den_off())
    change = await _set(house, action={"state": "off"}, minutes=30)
    assert change["kind"] == "hold"
    assert change["before"] == {"state": "on"}
    assert house.light_calls == [(DEN, "turn_off")]
    house.light_calls.clear()
    await house.move_to(local(START, "08:30"))
    assert house.light_calls == [(DEN, "turn_on")]


async def test_an_automation_while_it_lasts_leaves_it_alone_and_it_goes_back_after(house):
    await _start(house, night_switches_the_den_off())
    await house.move_to(local(START, "22:30"))
    house.light_calls.clear()
    await _set(house, action={"state": "on"}, until="23:30")
    house.light_calls.clear()
    # Night at 23:00 would switch the den off: it is held on.
    await house.move_to(local(START, "23:10"))
    assert (DEN, "turn_off") not in house.light_calls
    # At 23:30 it goes to where the schedule has it: off, from Night.
    await house.move_to(local(START, "23:30"))
    assert (DEN, "turn_off") in house.light_calls


async def test_ending_it_now_puts_it_back_now(house):
    await _start(house, night_switches_the_den_off())
    await _set(house, action={"state": "off"}, minutes=120)
    house.light_calls.clear()
    answer = await house.hass.services.async_call(
        DOMAIN, "end_hold", {"entity_id": DEN}, blocking=True, return_response=True
    )
    await house.hass.async_block_till_done()
    assert answer["ended"] is True
    assert house.light_calls == [(DEN, "turn_on")]


async def test_a_device_that_does_not_answer_is_tried_three_times_and_said_to_fail(house):
    await _start(house, night_switches_the_den_off())
    # The den's light ignores every command.
    house.ignore[DEN] = 10
    answer = await _set(house, action={"state": "off"}, minutes=30)
    assert answer["ok"] is False and answer["failing"]
    assert house.light_calls.count((DEN, "turn_off")) == 3
    # Nothing is held for a device that did not take it.
    assert "change" not in answer
