"""The climate calculator, run by the house in a real Home Assistant core.

Uses the pretend house of tests/test_time_travel.py, which starts at 03:00
on Monday 23 November 2026 and is in °C. The thermostat and the heater are
pretend ones: each call is recorded and changes what the device reports.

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
DEN = "sensor.den_temperature"
NOON = local(START, "12:00")


def with_climate(house_settings=None, **more) -> dict:
    schedule = make_schedule()
    schedule["climate"] = {
        "version": 2,
        "unit": "°C",
        "outdoor": OUTDOORS,
        "command_pause": 0,
        "house": house_settings or {},
        "devices": {
            THERMOSTAT: {"room": "hall", "pause_hours": 2},
            HEATER: {"room": "den", "kind": "switch_heat", "temperature_sensor": DEN},
        },
        **more,
    }
    return schedule


def outdoors(house, value) -> None:
    house.hass.states.async_set(OUTDOORS, str(value), {"unit_of_measurement": "°C"})


def den(house, value) -> None:
    house.hass.states.async_set(DEN, str(value), {"unit_of_measurement": "°C"})


def room(house, value) -> None:
    """What the thermostat's own sensor reads."""
    now = house.hass.states.get(THERMOSTAT)
    house.hass.states.async_set(THERMOSTAT, now.state, {**now.attributes, "current_temperature": value})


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
    hass.states.async_set(
        THERMOSTAT, "off",
        {"temperature": 15, "current_temperature": 17, "hvac_modes": ["off", "heat", "cool"]},
    )
    hass.states.async_set(HEATER, "off")
    den(house, 17)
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
    await _after(house, 60)
    assert sent == []
    assert _thermostat(house) == ("off", 15)


async def test_the_climate_rules_of_before_set_nothing(house):
    schedule = make_schedule()
    schedule["climate"] = {
        "outdoor": OUTDOORS,
        "devices": {THERMOSTAT: {"pause_hours": 2}},
        "rules": [{"id": "cold", "name": "Cold", "entities": {THERMOSTAT: {"state": "off"}}}],
    }
    sent = await _start(house, schedule)
    await _after(house, 60)
    assert sent == []


async def test_a_cold_room_is_heated_to_its_target(house):
    sent = await _start(house, with_climate())
    # 8 °C outdoors is the season a new house goes by: heating to 20.7 °C, sent as 21.
    assert _thermostat(house) == ("heat", 21)
    assert house.hass.states.get(HEATER).state == "on"
    assert (THERMOSTAT, "set_hvac_mode", {"hvac_mode": "heat"}) in sent
    assert (THERMOSTAT, "set_temperature", {"temperature": 21}) in sent
    # The day's automations are still fixed and still run.
    await house.move_to(local(START, "18:00"))
    assert [scene for _when, scene in house.scenes] == ["scene.weekday"]


async def test_fixing_the_days_list_does_not_flip_night_and_day(house):
    await _start(house, with_climate())
    tomorrow = START + timedelta(days=1)
    await house.move_to(local(tomorrow, "03:30"))
    await house.hass.async_block_till_done()
    runner = _runner(house)
    scheduler = house.hass.data[DATA_VIEW]["scheduler"]
    assert THERMOSTAT in runner.kept.night
    # A look while the lists are being fixed changes nothing.
    lists, kept = scheduler.day_lists, runner.kept
    scheduler.day_lists, runner.fixing = [], True
    await runner.async_look()
    assert runner.kept == kept
    scheduler.day_lists, runner.fixing = lists, False
    # Over the day rollover, which falls on a quarter hour's look.
    before = len(scheduler.history)
    await house.move_to(local(tomorrow, "04:00"))
    await house.hass.async_block_till_done()
    await house.move_to(local(tomorrow, "04:10"))
    await house.hass.async_block_till_done()
    assert not runner.fixing
    assert THERMOSTAT in runner.kept.night
    assert not [e["name"] for e in scheduler.history[before:] if "went to" in e["name"]]


async def test_a_device_deleted_from_home_assistant_is_no_climate_device(house):
    await _start(house, with_climate())
    assert set(_runner(house).lines) == {THERMOSTAT, HEATER}
    house.hass.states.async_remove(HEATER)
    await _after(house, 15)
    assert set(_runner(house).lines) == {THERMOSTAT}
    shown = await _shown(house)
    assert [device["entity"] for device in shown["devices"]] == [THERMOSTAT]


async def test_the_same_is_not_sent_again(house):
    sent = await _start(house, with_climate())
    first = len(sent)
    await _after(house, 60)
    assert len(sent) == first


async def test_a_heater_on_a_plain_switch_goes_by_the_rooms_sensor(house):
    sent = await _start(house, with_climate())
    assert house.hass.states.get(HEATER).state == "on"
    den(house, 22)
    await _after(house, 15)
    assert house.hass.states.get(HEATER).state == "off"
    assert (HEATER, "turn_off", {}) in sent


async def test_a_change_by_hand_is_left_for_the_devices_hours(house):
    await _start(house, with_climate())
    await _after(house, 5)
    house.hass.states.async_set(
        THERMOSTAT, "heat",
        {"temperature": 25, "current_temperature": 17, "hvac_modes": ["off", "heat", "cool"]},
    )
    await house.hass.async_block_till_done()
    await _after(house, 60)
    assert _thermostat(house) == ("heat", 25)
    await _after(house, 135)
    assert _thermostat(house) == ("heat", 21)


async def test_what_the_room_measures_is_not_a_change_by_hand(house):
    await _start(house, with_climate())
    await _after(house, 5)
    room(house, 18)
    await house.hass.async_block_till_done()
    assert _runner(house).kept.paused == {}


async def test_a_restart_does_not_send_everything_again(house):
    sent = await _start(house, with_climate())
    first = len(sent)
    await house.stop_integration()
    await house.start_integration()
    await house.hass.async_block_till_done()
    assert len(sent) == first


async def test_a_device_that_came_back_otherwise_after_a_restart_is_set_again(house):
    sent = await _start(house, with_climate())
    assert _thermostat(house) == ("heat", 21)
    await house.stop_integration()
    # The device comes back in its mode, with its target lost.
    now = house.hass.states.get(THERMOSTAT)
    house.hass.states.async_set(THERMOSTAT, "heat", {**now.attributes, "temperature": None})
    first = len(sent)
    await house.start_integration()
    await house.hass.async_block_till_done()
    assert (THERMOSTAT, "set_temperature", {"temperature": 21}) in sent[first:]
    assert _thermostat(house) == ("heat", 21)


async def test_climate_that_is_not_understood_does_not_stop_the_schedule(house):
    schedule = with_climate()
    schedule["climate"]["devices"][THERMOSTAT]["type"] = "kitchen"
    sent = await _start(house, schedule)
    assert sent == []
    await house.move_to(local(START, "18:00"))
    assert [scene for _when, scene in house.scenes] == ["scene.weekday"]


async def test_climate_set_up_in_another_unit_sets_nothing(house):
    sent = await _start(house, with_climate(unit="°F"))
    assert sent == []


async def test_away_with_everything_off_switches_the_climate_devices_off(house):
    await _start(house, with_climate())
    until = (START + timedelta(days=2)).isoformat()
    await house.hass.services.async_call(
        "ryton_home_automations", "start_away", {"run": "off", "until": until}, blocking=True
    )
    await _after(house, 16)
    assert house.hass.states.get(THERMOSTAT).state == "off"
    assert house.hass.states.get(HEATER).state == "off"
    # Back home, each is set by the calculator again.
    await house.hass.services.async_call("ryton_home_automations", "end_away", {}, blocking=True)
    await _after(house, 31)
    assert _thermostat(house) == ("heat", 21)
    assert house.hass.states.get(HEATER).state == "on"


async def test_away_heating_kicks_in_below_the_temperature_chosen(house):
    await _start(house, with_climate({"away_heat_below": 12}))
    until = (START + timedelta(days=2)).isoformat()
    await house.hass.services.async_call(
        "ryton_home_automations", "start_away", {"run": "off", "until": until}, blocking=True
    )
    await _after(house, 16)
    assert _thermostat(house) == ("heat", 12)
    assert house.hass.states.get(HEATER).state == "off"  # the den is at 17


# --- the client: see, suspend, resume ----------------------------------------


async def _call(house, service: str, **data):
    return await house.hass.services.async_call(
        "ryton_home_automations", service, data, blocking=True, return_response=True
    )


async def _shown(house) -> dict:
    return (await async_view_data(house.hass, 1))["climate"]


async def test_the_client_sees_the_outdoor_temperature_and_each_device(house):
    await _start(house, with_climate())
    shown = await _shown(house)
    assert shown["outdoor"] == pytest.approx(8) and shown["has_source"] is True
    devices = {device["entity"]: device for device in shown["devices"]}
    assert devices[THERMOSTAT]["state"] == "use" and devices[THERMOSTAT]["mode"] == "heat"
    assert devices[THERMOSTAT]["text"] == "Heating"
    assert devices[THERMOSTAT]["heat"] == pytest.approx(20.7, abs=0.1)
    assert devices[HEATER]["text"] == "Heating"
    assert [preset["id"] for preset in shown["presets"]][0] == "standard"
    assert len(shown["presets"]) == 5 and shown["button_most"] == 3


async def test_the_client_sees_the_preset_set_up_in_the_form(house):
    schedule = with_climate({"heat_preset": "warmer"})
    schedule["climate"]["devices"][THERMOSTAT]["cool_preset"] = "cooler"
    await _start(house, schedule)
    shown = await _shown(house)
    assert shown["set_up"]["house"] == {"heat": "warmer", "cool": "standard"}
    assert shown["set_up"]["rooms"]["hall"] == {"heat": "warmer", "cool": "cooler"}
    assert shown["set_up"]["rooms"]["den"] == {"heat": "warmer", "cool": "standard"}


async def test_with_no_climate_the_client_sees_no_climate(house):
    await _start(house, make_schedule())
    assert await _shown(house) is None


async def test_a_suspended_device_is_left_until_it_is_resumed(house):
    sent = await _start(house, with_climate())
    answer = await _call(house, "suspend_climate", entity_id=THERMOSTAT)
    assert answer == {"suspended": THERMOSTAT, "until": None}
    # Someone sets it to something else: it is left, with no hold counting down.
    await _after(house, 5)
    house.hass.states.async_set(
        THERMOSTAT, "heat",
        {"temperature": 25, "current_temperature": 17, "hvac_modes": ["off", "heat", "cool"]},
    )
    await _after(house, 300)
    assert _thermostat(house) == ("heat", 25)
    devices = {device["entity"]: device for device in (await _shown(house))["devices"]}
    assert devices[THERMOSTAT]["state"] == "suspended" and devices[THERMOSTAT]["until"] is None
    before = len(sent)
    await _call(house, "resume_climate", entity_id=THERMOSTAT)
    await house.hass.async_block_till_done()
    # Resumed, it is set by the calculator again.
    assert len(sent) > before
    assert _thermostat(house)[0] == "heat" and _thermostat(house)[1] < 25
    assert _runner(house).kept.suspended == {}
    names = [entry["name"] for entry in house.hass.data[DATA_VIEW]["scheduler"].history]
    assert any(name.endswith("was suspended") for name in names)
    assert any(name.endswith("was resumed") for name in names)


async def test_a_suspension_is_still_there_after_a_restart(house):
    await _start(house, with_climate())
    await _call(house, "suspend_climate", entity_id=THERMOSTAT)
    await house.stop_integration()
    await house.start_integration()
    assert THERMOSTAT in _runner(house).kept.suspended


async def test_resume_ends_a_hold_after_a_change_by_hand(house):
    await _start(house, with_climate())
    await _after(house, 5)
    house.hass.states.async_set(
        THERMOSTAT, "heat",
        {"temperature": 25, "current_temperature": 17, "hvac_modes": ["off", "heat", "cool"]},
    )
    await house.hass.async_block_till_done()
    devices = {device["entity"]: device for device in (await _shown(house))["devices"]}
    assert devices[THERMOSTAT]["state"] == "paused" and devices[THERMOSTAT]["until"]
    await _call(house, "resume_climate", entity_id=THERMOSTAT)
    await house.hass.async_block_till_done()
    assert _thermostat(house) == ("heat", 21)


async def test_the_clients_button_moves_the_target(house):
    await _start(house, with_climate())
    await _call(house, "set_climate", button=2)
    await house.hass.async_block_till_done()
    # 2 °F warmer: 71.3 °F is 21.8 °C, sent as 22.
    assert _thermostat(house) == ("heat", 22)
    assert (await _shown(house))["client"]["house_button"] == 2
    names = [entry["name"] for entry in house.hass.data[DATA_VIEW]["scheduler"].history]
    assert "Climate: the house was set 2° warmer" in names
    # Back at 0, and it is still there after a restart.
    await _call(house, "set_climate", button=0)
    await _call(house, "set_climate", room="hall", button=-1, heat_preset="warmer")
    await house.stop_integration()
    await house.start_integration()
    client = _runner(house).kept.client
    assert client.house_button == 0
    assert dict(client.rooms["hall"]) == {"button": -1.0, "heat": "warmer"}


async def test_the_client_chooses_a_preset_and_sets_it_back(house):
    await _start(house, with_climate())
    before = _thermostat(house)
    await _call(house, "set_climate", heat_preset="extra_warm")
    await house.hass.async_block_till_done()
    assert _thermostat(house)[1] > before[1]
    assert (await _shown(house))["client"]["house_heat"] == "extra_warm"
    await _call(house, "set_climate", heat_preset="")
    await house.hass.async_block_till_done()
    assert _thermostat(house) == before
    assert (await _shown(house))["client"]["house_heat"] is None


async def test_what_the_client_cannot_set(house):
    await _start(house, with_climate())
    for wrong in (
        {"heat_preset": "custom"}, {"room": "attic", "button": 1}, {"room": "hall"},
    ):
        with pytest.raises(ServiceValidationError):
            await _call(house, "set_climate", **wrong)
    with pytest.raises(Exception):  # noqa: B017, PT011 - refused by the service's own schema
        await _call(house, "set_climate", button=4)


async def test_with_a_preset_the_rooms_chosen_in_the_form_run_climate(house):
    schedule = with_climate()
    schedule["presets"] = [
        {"id": "summer", "name": "Summer", "days": {}, "climate_rooms": ["hall"]}
    ]
    await _start(house, schedule)
    until = (START + timedelta(days=2)).isoformat()
    # Ticks of the client's are no longer read or kept: the preset decides.
    answer = await _call(house, "start_away", run="summer", until=until, climate_rooms=["den"])
    assert "climate_rooms" not in answer["change"]
    await _after(house, 16)
    # The hall's thermostat runs as usual. The den's heater has the away setting: off.
    assert _thermostat(house)[0] == "heat"
    assert house.hass.states.get(HEATER).state == "off"
    devices = {device["entity"]: device for device in (await _shown(house))["devices"]}
    assert devices[THERMOSTAT]["state"] == "use" and devices[HEATER]["state"] == "away"


async def test_what_is_not_a_climate_device_cannot_be_suspended(house):
    await _start(house, with_climate())
    with pytest.raises(ServiceValidationError):
        await _call(house, "suspend_climate", entity_id="light.hall")
    with pytest.raises(ServiceValidationError):
        await _call(house, "resume_climate", entity_id="light.hall")


async def test_with_no_climate_nothing_can_be_suspended(house):
    await _start(house, make_schedule())
    with pytest.raises(ServiceValidationError):
        await _call(house, "suspend_climate", entity_id=THERMOSTAT)


async def test_the_clients_choice_is_answered_before_the_devices_are_set(house):
    await _start(house, with_climate())
    before = _thermostat(house)
    await _call(house, "set_climate", heat_preset="extra_warm")
    # The choice is kept and shown at once; the devices are set after it.
    assert (await _shown(house))["client"]["house_heat"] == "extra_warm"
    await house.hass.async_block_till_done()
    assert _thermostat(house)[1] > before[1]


async def test_the_client_turns_the_warmer_morning_on_and_off(house):
    await _start(house, with_climate())
    assert (await _shown(house))["client"]["wake_up"] is False
    await _call(house, "set_climate", wake_up=True)
    assert (await _shown(house))["client"]["wake_up"] is True
    names = [entry["name"] for entry in house.hass.data[DATA_VIEW]["scheduler"].history]
    assert "Climate: the warmer morning was turned on" in names
    # It is for the whole house, and it is still there after a restart.
    with pytest.raises(ServiceValidationError):
        await _call(house, "set_climate", room="hall", wake_up=True)
    await house.hass.async_block_till_done()
    await house.stop_integration()
    await house.start_integration()
    assert _runner(house).kept.client.wake_up is True
    await _call(house, "set_climate", wake_up=False)
    assert (await _shown(house))["client"]["wake_up"] is False


# --- whose change it is: the house's, or a person's ---------------------------
# (Nosson, 23 December 2026: a thermostat set from the app was not paused every time.)

_BY_HAND = {"temperature": 25, "current_temperature": 17, "hvac_modes": ["off", "heat", "cool"]}


async def _just_resumed(house):
    """A thermostat the house set a moment ago: paused by hand, then resumed."""
    await _start(house, with_climate())
    await _after(house, 5)
    house.hass.states.async_set(THERMOSTAT, "heat", _BY_HAND)
    await house.hass.async_block_till_done()
    await _call(house, "resume_climate", entity_id=THERMOSTAT)
    await house.hass.async_block_till_done()
    assert _runner(house).kept.paused == {} and _thermostat(house) == ("heat", 21)


async def test_a_persons_change_right_after_the_houses_own_command_is_paused(house):
    from homeassistant.core import Context

    await _just_resumed(house)
    house.hass.states.async_set(THERMOSTAT, "heat", _BY_HAND, context=Context(user_id="someone"))
    await house.hass.async_block_till_done()
    assert THERMOSTAT in _runner(house).kept.paused
    assert _thermostat(house) == ("heat", 25)


async def test_a_devices_own_report_right_after_the_houses_command_is_not_a_change_by_hand(house):
    await _just_resumed(house)
    # Halfway through answering: it stands as neither what it was nor what was sent.
    house.hass.states.async_set(THERMOSTAT, "heat", {**_BY_HAND, "temperature": 23})
    await house.hass.async_block_till_done()
    assert _runner(house).kept.paused == {}


async def test_a_devices_own_report_a_minute_after_the_houses_command_is_a_change_by_hand(house):
    await _just_resumed(house)
    await _after(house, 6)
    house.hass.states.async_set(THERMOSTAT, "heat", _BY_HAND)
    await house.hass.async_block_till_done()
    assert THERMOSTAT in _runner(house).kept.paused


async def test_a_report_carrying_the_houses_own_mark_is_never_a_change_by_hand(house):
    from homeassistant.core import Context

    await _start(house, with_climate())
    await _after(house, 5)
    runner = _runner(house)
    assert runner._own  # noqa: SLF001 - the house marked what it sent
    mark = next(iter(runner._own))  # noqa: SLF001
    house.hass.states.async_set(THERMOSTAT, "heat", _BY_HAND, context=Context(id=mark))
    await house.hass.async_block_till_done()
    assert runner.kept.paused == {}


async def test_a_thermostat_set_from_the_app_is_paused_whenever_it_comes(house):
    await _just_resumed(house)
    answer = await house.hass.services.async_call(
        "ryton_home_automations", "set_entity",
        {
            "room": "hall", "entity_id": THERMOSTAT,
            "action": {"set": [{
                "key": "temperature", "service": "set_temperature", "data": {"temperature": 24},
                "says": "Target temperature: 24", "expect": {"attribute": "temperature", "value": 24, "tolerance": 0.5},
            }]},
        },
        blocking=True, return_response=True,
    )
    await house.hass.async_block_till_done()
    assert answer["ok"] is True
    assert THERMOSTAT in _runner(house).kept.paused
    assert _thermostat(house) == ("heat", 24)
    lines = [entry["name"] for entry in (await async_view_data(house.hass, 1))["history"]]
    assert sum("was changed by hand" in line for line in lines) == 2  # once in _just_resumed, once here
