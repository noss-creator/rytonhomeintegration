"""The climate rules, run by the house in a real Home Assistant core.

Uses the pretend house of tests/test_time_travel.py, which starts at 03:00
on Monday 23 November 2026. The thermostat and the heater are pretend ones:
each call is recorded and changes what the device reports.

Needs Home Assistant's test tools, which do not load on Windows. On GitHub
these tests run on Linux.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

pytest.importorskip("pytest_homeassistant_custom_component.common")

from homeassistant.exceptions import ServiceValidationError  # noqa: E402

from custom_components.ryton_home_automations.view import (  # noqa: E402
    DATA_VIEW,
    async_view_data,
)

from .test_day_list import make_schedule  # noqa: E402
from .test_time_travel import (  # noqa: E402, F401
    START,
    _enable_custom_integrations,
    _instant_waits,
    house,
    local,
)

OUTDOORS = "sensor.outdoors"
THERMOSTAT = "climate.living_room"
HEATER = "switch.heater"
NOON = local(START, "12:00")


def heat(degrees: float) -> dict:
    return {
        "set": [
            {"key": "hvac_mode", "service": "set_hvac_mode", "data": {"hvac_mode": "heat"},
             "says": "Mode: Heat", "expect": {"states": ["heat"]}},
            {"key": "temperature", "service": "set_temperature", "data": {"temperature": degrees},
             "says": f"Target temperature: {degrees}",
             "expect": {"attribute": "temperature", "value": degrees, "tolerance": 0.5}},
        ]
    }


def with_climate(**more) -> dict:
    schedule = make_schedule()
    schedule["climate"] = {
        "outdoor": OUTDOORS,
        "devices": {THERMOSTAT: {"pause_hours": 2}, HEATER: {"pause_hours": 1}},
        "rules": [
            {"id": "cold", "name": "Cold", "outdoor": {"to": 12},
             "entities": {THERMOSTAT: heat(21), HEATER: {"state": "on"}}},
            {"id": "mild", "name": "Mild", "outdoor": {"from": 12},
             "entities": {THERMOSTAT: heat(18), HEATER: {"state": "off"}}},
        ],
        "backup": [{"id": "no_reading", "name": "No reading", "entities": {THERMOSTAT: heat(20)}}],
        **more,
    }
    return schedule


def outdoors(house, value) -> None:
    house.hass.states.async_set(OUTDOORS, str(value), {"unit_of_measurement": "°C"})


async def _start(house, schedule, reading=8, when=NOON):
    """The house at noon with the schedule taken. Returns the record of what was sent."""
    hass = house.hass
    sent: list[tuple[str, str, dict]] = []

    async def thermostat(call) -> None:
        entity_id = call.data["entity_id"]
        data = {key: value for key, value in call.data.items() if key != "entity_id"}
        sent.append((entity_id, call.service, data))
        now = hass.states.get(entity_id)
        attributes = dict(now.attributes) if now else {}
        state = now.state if now else "off"
        if call.service == "set_hvac_mode":
            state = data["hvac_mode"]
        else:
            attributes["temperature"] = data["temperature"]
        hass.states.async_set(entity_id, state, attributes)

    async def switch(call) -> None:
        entity_id = call.data["entity_id"]
        sent.append((entity_id, call.service, {}))
        hass.states.async_set(entity_id, "on" if call.service == "turn_on" else "off")

    hass.services.async_register("climate", "set_hvac_mode", thermostat)
    hass.services.async_register("climate", "set_temperature", thermostat)
    hass.services.async_register("switch", "turn_on", switch)
    hass.services.async_register("switch", "turn_off", switch)
    hass.states.async_set(THERMOSTAT, "off", {"temperature": 15, "current_temperature": 17})
    hass.states.async_set(HEATER, "off")
    if reading is not None:
        outdoors(house, reading)
    await house.move_to(when)
    house.write_schedule(schedule)
    await house.reload_schedule()
    await hass.async_block_till_done()
    return sent


def _runner(house):
    return house.hass.data[DATA_VIEW]["scheduler"].climate


def _thermostat(house) -> tuple[str, float]:
    state = house.hass.states.get(THERMOSTAT)
    return state.state, state.attributes["temperature"]


async def _after(house, minutes: float) -> None:
    await house.move_to(NOON + timedelta(minutes=minutes))
    await house.hass.async_block_till_done()


async def test_with_no_climate_in_the_schedule_no_device_is_set(house):
    sent = await _start(house, make_schedule())
    outdoors(house, 30)
    await _after(house, 60)
    assert sent == []
    assert _thermostat(house) == ("off", 15)


async def test_with_no_rules_made_no_device_is_set(house):
    schedule = make_schedule()
    schedule["climate"] = {"outdoor": OUTDOORS, "devices": {THERMOSTAT: {"pause_hours": 2}}}
    sent = await _start(house, schedule)
    await _after(house, 60)
    assert sent == []


async def test_the_rule_in_force_sets_its_devices_once(house):
    sent = await _start(house, with_climate())
    assert _thermostat(house) == ("heat", 21)
    assert house.hass.states.get(HEATER).state == "on"
    assert _runner(house).rule.id == "cold"
    count = len(sent)
    outdoors(house, 9)
    await _after(house, 30)
    assert len(sent) == count  # the same band: nothing is sent again


async def test_a_new_band_takes_over_after_15_minutes(house):
    sent = await _start(house, with_climate())
    count = len(sent)
    outdoors(house, 14)
    await _after(house, 14)
    assert len(sent) == count
    assert _thermostat(house) == ("heat", 21)
    await _after(house, 16)
    assert _thermostat(house) == ("heat", 18)
    assert house.hass.states.get(HEATER).state == "off"
    assert _runner(house).rule.id == "mild"


async def test_a_temperature_that_comes_back_changes_nothing(house):
    sent = await _start(house, with_climate())
    count = len(sent)
    outdoors(house, 14)
    await _after(house, 10)
    outdoors(house, 9)
    await _after(house, 40)
    assert len(sent) == count


async def test_a_change_by_hand_is_left_for_the_devices_hours(house):
    await _start(house, with_climate())
    await _after(house, 5)
    # Someone turns the thermostat up at the wall.
    house.hass.states.async_set(THERMOSTAT, "heat", {"temperature": 25, "current_temperature": 17})
    await house.hass.async_block_till_done()
    assert THERMOSTAT in _runner(house).kept.paused
    # A new band comes in: the heater follows it, the thermostat is left.
    outdoors(house, 14)
    await _after(house, 30)
    assert house.hass.states.get(HEATER).state == "off"
    assert _thermostat(house) == ("heat", 25)
    # Two hours after the change it goes back to the rule in force.
    await _after(house, 5 + 119)
    assert _thermostat(house) == ("heat", 25)
    await _after(house, 5 + 121)
    assert _thermostat(house) == ("heat", 18)
    assert _runner(house).kept.paused == {}


async def test_what_the_room_measures_is_not_a_change_by_hand(house):
    await _start(house, with_climate())
    await _after(house, 5)
    house.hass.states.async_set(THERMOSTAT, "heat", {"temperature": 21, "current_temperature": 19})
    await house.hass.async_block_till_done()
    assert _runner(house).kept.paused == {}


async def test_with_no_reading_for_30_minutes_the_backup_rules_run(house):
    await _start(house, with_climate())
    house.hass.states.async_set(OUTDOORS, "unavailable")
    await _after(house, 29)
    assert _thermostat(house) == ("heat", 21)
    await _after(house, 31)
    assert _thermostat(house) == ("heat", 20)
    assert _runner(house).rule.id == "no_reading"
    # The reading comes back and its rule is in force at once.
    outdoors(house, 14)
    await _after(house, 32)
    assert _thermostat(house) == ("heat", 18)


async def test_a_reading_in_another_unit_is_turned_into_the_houses_own(house):
    await _start(house, with_climate(), reading=None)
    house.hass.states.async_set(OUTDOORS, "68", {"unit_of_measurement": "°F"})  # 20 °C
    await _after(house, 1)
    assert _runner(house).rule.id == "mild"


async def test_a_weather_service_gives_the_outdoor_temperature(house):
    schedule = with_climate()
    schedule["climate"]["outdoor"] = "weather.home"
    house.hass.states.async_set("weather.home", "cloudy", {"temperature": 3, "temperature_unit": "°C"})
    await _start(house, schedule, reading=None)
    assert _runner(house).rule.id == "cold"


async def test_a_restart_does_not_send_everything_again(house):
    sent = await _start(house, with_climate())
    count = len(sent)
    await house.stop_integration()
    await house.start_integration()
    await _after(house, 10)
    assert len(sent) == count
    assert _runner(house).rule.id == "cold"


async def test_climate_rules_that_are_not_understood_do_not_stop_the_schedule(house):
    schedule = with_climate()
    schedule["climate"]["rules"][0]["outdoor"] = {"from": 20, "to": 10}
    sent = await _start(house, schedule)
    scheduler = house.hass.data[DATA_VIEW]["scheduler"]
    assert sent == []
    assert any("climate rules are not understood" in p["message"] for p in scheduler.problems)
    # The day's automations are still fixed and still run.
    await house.move_to(local(START, "18:00"))
    assert [scene for _when, scene in house.scenes] == ["scene.weekday"]


async def test_away_with_everything_off_switches_the_climate_devices_off(house):
    await _start(house, with_climate())
    _runner(house).house_entities = lambda: {"living_room": [THERMOSTAT], "den": [HEATER]}
    until = (START + timedelta(days=2)).isoformat()
    await house.hass.services.async_call(
        "ryton_home_automations", "start_away", {"run": "off", "until": until}, blocking=True
    )
    await _after(house, 2)
    assert house.hass.states.get(THERMOSTAT).state == "off"
    assert house.hass.states.get(HEATER).state == "off"
    # Back home, each goes to the rule in force.
    await house.hass.services.async_call("ryton_home_automations", "end_away", {}, blocking=True)
    await _after(house, 4)
    assert _thermostat(house) == ("heat", 21)
    assert house.hass.states.get(HEATER).state == "on"


async def test_each_climate_change_is_in_the_history(house):
    await _start(house, with_climate())
    scheduler = house.hass.data[DATA_VIEW]["scheduler"]
    assert [entry["name"] for entry in scheduler.history] == ["Climate: Cold"]
    assert scheduler.history[0]["failing"] == []


# --- the client: see, suspend, resume ----------------------------------------


async def _call(house, service: str, **data):
    return await house.hass.services.async_call(
        "ryton_home_automations", service, data, blocking=True, return_response=True
    )


async def _shown(house) -> dict:
    return (await async_view_data(house.hass, 1))["climate"]


async def test_the_client_sees_the_rule_in_force_and_each_device(house):
    await _start(house, with_climate())
    shown = await _shown(house)
    assert shown["rule"] == "Cold" and shown["backup"] is False
    assert shown["outdoor"] == 8 and shown["has_source"] is True
    devices = {device["entity"]: device for device in shown["devices"]}
    assert devices[THERMOSTAT]["state"] == "rule"
    assert "heat" in devices[THERMOSTAT]["text"] and "21" in devices[THERMOSTAT]["text"]
    assert devices[HEATER]["state"] == "rule" and devices[HEATER]["text"] == "on"


async def test_with_no_climate_rule_the_client_sees_no_climate(house):
    await _start(house, make_schedule())
    assert await _shown(house) is None


async def test_a_suspended_device_is_left_until_it_is_resumed(house):
    await _start(house, with_climate())
    answer = await _call(house, "suspend_climate", entity_id=THERMOSTAT)
    assert answer == {"suspended": THERMOSTAT, "until": None}
    # A new band comes in: the heater follows it, the thermostat is left.
    outdoors(house, 14)
    await _after(house, 30)
    assert house.hass.states.get(HEATER).state == "off"
    assert _thermostat(house) == ("heat", 21)
    devices = {device["entity"]: device for device in (await _shown(house))["devices"]}
    assert devices[THERMOSTAT]["state"] == "suspended" and devices[THERMOSTAT]["until"] is None
    # Resumed, it is set to the rule in force now.
    await _call(house, "resume_climate", entity_id=THERMOSTAT)
    await house.hass.async_block_till_done()
    assert _thermostat(house) == ("heat", 18)
    assert _runner(house).kept.suspended == {}


async def test_a_suspension_for_some_hours_ends_by_itself(house):
    await _start(house, with_climate())
    await _call(house, "suspend_climate", entity_id=THERMOSTAT, hours=2)
    outdoors(house, 14)
    await _after(house, 119)
    assert _thermostat(house) == ("heat", 21)
    await _after(house, 122)
    assert _thermostat(house) == ("heat", 18)


async def test_a_suspension_is_still_there_after_a_restart(house):
    await _start(house, with_climate())
    await _call(house, "suspend_climate", entity_id=THERMOSTAT)
    await house.stop_integration()
    await house.start_integration()
    assert THERMOSTAT in _runner(house).kept.suspended


async def test_resume_ends_a_pause_after_a_change_by_hand(house):
    await _start(house, with_climate())
    await _after(house, 5)
    house.hass.states.async_set(THERMOSTAT, "heat", {"temperature": 25, "current_temperature": 17})
    await house.hass.async_block_till_done()
    devices = {device["entity"]: device for device in (await _shown(house))["devices"]}
    assert devices[THERMOSTAT]["state"] == "paused" and devices[THERMOSTAT]["until"]
    await _call(house, "resume_climate", entity_id=THERMOSTAT)
    await house.hass.async_block_till_done()
    assert _thermostat(house) == ("heat", 21)


async def test_what_is_not_a_climate_device_cannot_be_suspended(house):
    await _start(house, with_climate())
    with pytest.raises(ServiceValidationError):
        await _call(house, "suspend_climate", entity_id="light.hall")
    with pytest.raises(ServiceValidationError):
        await _call(house, "resume_climate", entity_id="light.hall")


async def test_with_no_climate_rule_nothing_can_be_suspended(house):
    await _start(house, make_schedule())
    with pytest.raises(ServiceValidationError):
        await _call(house, "suspend_climate", entity_id=THERMOSTAT)
