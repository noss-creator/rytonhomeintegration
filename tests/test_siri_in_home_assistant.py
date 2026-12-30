"""The house's own HomeKit bridge, for Siri, in a real Home Assistant core (Nosson, 22 December 2026).

The bridge's accessories are HAP-python's own; only its network side (the
listening port and mDNS) is left out, so nothing here is paired with an
Apple Home.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component.common")
pytest.importorskip("pyhap")

from homeassistant.util import dt as dt_util  # noqa: E402

from custom_components.ryton_home_automations.const import DOMAIN  # noqa: E402
from custom_components.ryton_home_automations.siri_bridge import (  # noqa: E402
    DATA_SIRI,
    Refused,
    SiriBridge,
    homekit_name,
)

from .test_away_in_home_assistant import DEN, HALL, _start  # noqa: E402
from .test_day_list import make_schedule  # noqa: E402
from .test_time_travel import (  # noqa: E402, F401
    START,
    _enable_custom_integrations,
    _instant_waits,
    house,
    local,
)

# The bridge's own reading of what it offers, which the fixture below stands in for.
_REAL_OFFERED = SiriBridge._offered

DEVICES = [
    {"entity_id": DEN, "room": "den", "name": "Den lights", "kind": "light", "dimmable": True},
    {"entity_id": HALL, "room": "hall", "name": "Hall light", "kind": "light", "dimmable": False},
]


@pytest.fixture
def no_network():
    """The bridge with HAP-python's own accessories, and nothing listening or advertised."""

    async def surroundings(self):
        return MagicMock(), "0123456789abcdef0123456789abcdef", "127.0.0.1"

    async def start_driver(self, driver, loaded):
        return None

    with (
        patch.object(SiriBridge, "_async_surroundings", surroundings),
        patch.object(SiriBridge, "_async_start_driver", start_driver),
        patch.object(SiriBridge, "_offered", lambda self: (list(DEVICES), [])),
        # The test's Home Assistant lets no socket be opened, also to look for a free port.
        patch("custom_components.ryton_home_automations.siri_bridge._port_is_free", lambda port: True),
    ):
        yield


async def _call(house, service, **data):
    answer = await house.hass.services.async_call(
        DOMAIN, service, data, blocking=True, return_response=True
    )
    await house.hass.async_block_till_done()
    return answer


async def test_it_is_off_until_turned_on_and_then_gives_its_pairing_code(house, no_network):
    await _start(house, make_schedule())
    first = await _call(house, "siri_status")
    # What an owner chooses from is told as well: every category starts ticked.
    # Every category is in but the home's settings, which an owner ticks.
    assert [c["id"] for c in first.pop("choices")["categories"] if not c["on"]] == ["settings"]
    assert first == {
        "on": False, "running": False, "paired": False, "devices": 0, "left_out": [], "list": [],
        "problem": None, "calendar_problem": None,
    }
    status = await _call(house, "siri_turn_on")
    assert status["on"] is True and status["running"] is True and status["paired"] is False
    assert status["devices"] == 2
    assert [row["entity_id"] for row in status["list"]] == [DEN, HALL]
    assert status["list"][0]["model"] == DEN and status["list"][0]["homekit_name"] == "Den lights"
    # The code as HomeKit has it: 123-45-678.
    assert len(status["code"]) == 10 and status["code"][3] == "-" and status["code"][6] == "-"
    assert status["link"] and status["link"].startswith("X-HM://"), status.get("link_problem")
    off = await _call(house, "siri_turn_off")
    assert off["on"] is False and off["running"] is False and "code" not in off


async def test_a_command_is_set_by_the_house_and_listed_in_history(house, no_network):
    await _start(house, make_schedule())
    await _call(house, "siri_turn_on")
    bridge = house.hass.data[DATA_SIRI].home
    den = bridge._accessories[DEN]
    assert den.chars["On"].value is True
    den.service.setter_callback({"On": False})
    await house.hass.async_block_till_done()
    assert house.light_calls == [(DEN, "turn_off")]
    # History is kept oldest first.
    assert bridge.scheduler.history[-1]["name"].startswith("Set by voice (Siri)")
    # A level from the Home app's slider.
    house.light_calls.clear()
    den.service.setter_callback({"On": True, "Brightness": 40})
    await house.hass.async_block_till_done()
    # The test's light reports no level, so the house tries again: once is enough here.
    assert (DEN, "turn_on") in house.light_calls


async def test_homekit_is_told_when_a_device_changes(house, no_network):
    await _start(house, make_schedule())
    await _call(house, "siri_turn_on")
    den = house.hass.data[DATA_SIRI].home._accessories[DEN]
    house.hass.states.async_set(DEN, "on", {"brightness": 128})
    await house.hass.async_block_till_done()
    assert den.chars["On"].value is True and den.chars["Brightness"].value == 50
    house.hass.states.async_set(DEN, "off")
    await house.hass.async_block_till_done()
    assert den.chars["On"].value is False
    house.hass.states.async_set(DEN, "unavailable")
    await house.hass.async_block_till_done()
    assert den.available is False


async def test_every_command_is_refused_on_shabbos_and_yom_tov(house, no_network):
    await _start(house, make_schedule())
    await _call(house, "siri_turn_on")
    bridge = house.hass.data[DATA_SIRI].home
    den = bridge._accessories[DEN]
    # A Monday morning: not refused.
    assert bridge.is_refused() is False, (bridge.rest_problem, bridge.rest)
    now = dt_util.now()
    bridge.rest = {"resting": True, "until": now + timedelta(hours=20), "starts": None}
    with pytest.raises(Refused):
        den.service.setter_callback({"On": False})
    await house.hass.async_block_till_done()
    assert house.light_calls == []
    # A house that cannot tell whether it is Shabbos refuses too.
    bridge.rest = None
    with pytest.raises(Refused):
        den.service.setter_callback({"On": False})
    await house.hass.async_block_till_done()
    assert house.light_calls == []


async def test_a_device_that_does_not_take_it_is_shown_as_it_is(house, no_network):
    await _start(house, make_schedule())
    await _call(house, "siri_turn_on")
    den = house.hass.data[DATA_SIRI].home._accessories[DEN]
    house.ignore[DEN] = 10
    # HomeKit's own write moves what it shows, before the house has tried.
    den.chars["On"].set_value(False)
    den.service.setter_callback({"On": False})
    await house.hass.async_block_till_done()
    assert house.light_calls.count((DEN, "turn_off")) == 3
    assert den.chars["On"].value is True


def test_a_name_as_homekit_takes_it():
    assert homekit_name("Den lights", "light.den") == "Den lights"
    assert homekit_name("Kitchen (island) #2", "light.k") == "Kitchen island 2"
    assert homekit_name("???", "light.back_porch") == "back porch"


# Shades and thermostats (Nosson, 23 December 2026). The test's house has only
# lights, so the house's own setting of a device is stood in for here: what is
# tried is HAP-python taking the accessories, and what reaches the house.

SHADE = "cover.den_shade"
STAT = "climate.den"
MORE = [
    {"entity_id": SHADE, "room": "den", "room_name": "Den", "name": "Shade", "kind": "shade", "position": True},
    {
        "entity_id": STAT, "room": "den", "room_name": "Den", "name": "Thermostat", "kind": "thermostat",
        "modes": {0: "off", 1: "heat", 2: "cool"}, "single": True, "range": False,
        "fahrenheit": True, "unit": "°F", "low": 45, "high": 95, "step": 1,
    },
    {
        "entity_id": "climate.hall", "room": "hall", "room_name": "Hall", "name": "Zone", "kind": "thermostat",
        "modes": {0: "off", 3: "heat_cool"}, "single": False, "range": True,
        "fahrenheit": False, "unit": "°C", "low": 7, "high": 35, "step": 0.5,
    },
]


async def test_shades_and_thermostats_are_accessories_and_their_commands_reach_the_house(house, no_network):
    await _start(house, make_schedule())
    house.hass.states.async_set(SHADE, "open", {"current_position": 100})
    house.hass.states.async_set(
        STAT, "heat", {"temperature": 72, "current_temperature": 68, "hvac_action": "heating"}
    )
    house.hass.states.async_set(
        "climate.hall", "heat_cool", {"target_temp_low": 19, "target_temp_high": 25, "current_temperature": 21}
    )
    asked = []

    async def set_entity(room, entity_id, action, **more):
        asked.append((room, entity_id, action, more.get("label")))
        return {"ok": True}

    with patch.object(SiriBridge, "_offered", lambda self: (DEVICES + MORE, [])):
        await _call(house, "siri_turn_on")
    bridge = house.hass.data[DATA_SIRI].home
    shade, stat, zone = (bridge._accessories[e] for e in (SHADE, STAT, "climate.hall"))
    assert shade.chars["CurrentPosition"].value == 100 and shade.chars["PositionState"].value == 2
    assert stat.chars["TargetHeatingCoolingState"].value == 1
    assert stat.chars["CurrentHeatingCoolingState"].value == 1
    assert stat.chars["TargetTemperature"].value == pytest.approx(22.2)
    assert stat.chars["CurrentTemperature"].value == pytest.approx(20.0)
    assert zone.chars["TargetHeatingCoolingState"].value == 3
    assert zone.chars["HeatingThresholdTemperature"].value == 19
    assert zone.chars["CoolingThresholdTemperature"].value == 25

    with patch.object(bridge.scheduler, "async_set_entity", set_entity):
        shade.service.setter_callback({"TargetPosition": 30})
        stat.service.setter_callback({"TargetTemperature": 21.1})
        stat.service.setter_callback({"TargetHeatingCoolingState": 2})
        zone.service.setter_callback({"HeatingThresholdTemperature": 20})
        await house.hass.async_block_till_done()
    assert asked[0] == ("den", SHADE, {"position": 30}, "Set by voice (Siri)")
    assert asked[1][2]["set"][0]["data"] == {"temperature": 70}
    assert asked[2][2]["set"][0]["data"] == {"hvac_mode": "cool"}
    assert asked[3][2]["set"][0]["data"] == {"target_temp_low": 20, "target_temp_high": 25}

    # HomeKit is told as they change; a shade on its way shows where it was sent.
    house.hass.states.async_set(SHADE, "closing", {"current_position": 80})
    house.hass.states.async_set(STAT, "cool", {"temperature": 75, "current_temperature": 78, "hvac_action": "cooling"})
    await house.hass.async_block_till_done()
    assert shade.chars["PositionState"].value == 0 and shade.chars["TargetPosition"].value == 30
    assert stat.chars["TargetHeatingCoolingState"].value == 2
    assert stat.chars["TargetTemperature"].value == pytest.approx(23.9)
    house.hass.states.async_set(SHADE, "open", {"current_position": 30})
    await house.hass.async_block_till_done()
    assert shade.chars["PositionState"].value == 2 and shade.chars["TargetPosition"].value == 30

    # On Shabbos nothing reaches the house.
    bridge.rest = {"resting": True, "until": dt_util.now() + timedelta(hours=20), "starts": None}
    asked.clear()
    with patch.object(bridge.scheduler, "async_set_entity", set_entity):
        with pytest.raises(Refused):
            stat.service.setter_callback({"TargetTemperature": 25})
        await house.hass.async_block_till_done()
    assert asked == []


GATE, WARM, FRONT = "cover.gate", "sensor.den_temperature", "binary_sensor.front_door"
DOORS_AND_SENSORS = [
    {"entity_id": GATE, "room": "den", "room_name": "Den", "name": "Gate", "kind": "door"},
    {"entity_id": WARM, "room": "den", "room_name": "Den", "name": "Temperature", "kind": "temperature", "fahrenheit": True},
    {"entity_id": FRONT, "room": "hall", "room_name": "Hall", "name": "Front door", "kind": "contact"},
]


async def test_a_gate_and_sensors_are_accessories_and_a_sensor_gives_nothing_on_shabbos(house, no_network):
    await _start(house, make_schedule())
    house.hass.states.async_set(GATE, "closed", {"device_class": "gate"})
    house.hass.states.async_set(WARM, "68", {"device_class": "temperature", "unit_of_measurement": "°F"})
    house.hass.states.async_set(FRONT, "off", {"device_class": "door"})
    asked = []

    async def set_entity(room, entity_id, action, **more):
        asked.append((room, entity_id, action, more.get("label")))
        return {"ok": True}

    with patch.object(SiriBridge, "_offered", lambda self: (DEVICES + DOORS_AND_SENSORS, [])):
        await _call(house, "siri_turn_on")
    bridge = house.hass.data[DATA_SIRI].home
    gate, warm, front = (bridge._accessories[e] for e in (GATE, WARM, FRONT))
    assert gate.chars["CurrentDoorState"].value == 1 and gate.chars["TargetDoorState"].value == 1
    assert warm.chars["CurrentTemperature"].value == pytest.approx(20.0)
    assert front.chars["ContactSensorState"].value == 0

    with patch.object(bridge.scheduler, "async_set_entity", set_entity):
        gate.service.setter_callback({"TargetDoorState": 0})
        await house.hass.async_block_till_done()
    assert asked == [("den", GATE, {"state": "open"}, "Set by voice (Siri)")]

    house.hass.states.async_set(GATE, "opening", {"device_class": "gate"})
    house.hass.states.async_set(WARM, "14", {"device_class": "temperature", "unit_of_measurement": "°F"})
    house.hass.states.async_set(FRONT, "on", {"device_class": "door"})
    await house.hass.async_block_till_done()
    assert gate.chars["CurrentDoorState"].value == 2 and gate.chars["TargetDoorState"].value == 0
    assert warm.chars["CurrentTemperature"].value == pytest.approx(-10.0)
    assert front.chars["ContactSensorState"].value == 1
    assert warm.available and front.available

    # On Shabbos a sensor gives no reading, and the gate is not opened.
    bridge.rest = {"resting": True, "until": dt_util.now() + timedelta(hours=20), "starts": None}
    assert not warm.available and not front.available and gate.available
    asked.clear()
    with patch.object(bridge.scheduler, "async_set_entity", set_entity):
        with pytest.raises(Refused):
            gate.service.setter_callback({"TargetDoorState": 0})
        await house.hass.async_block_till_done()
    assert asked == []


async def test_a_device_hidden_from_voice_control_is_not_offered(house):
    await _start(house, make_schedule())
    scheduler = house.hass.data[DATA_SIRI].home.scheduler
    bridge = house.hass.data[DATA_SIRI].home
    # The test's house has no rooms in Home Assistant: its room list is stood in.
    rooms = {"floors": [{"rooms": [{"id": "den", "name": "Den", "entities": [
        {"entity_id": DEN, "name": "Den lights", "dimmable": True},
    ]}]}]}
    with patch.object(bridge.syncer, "inventory", lambda: rooms):
        assert DEN in {device["entity_id"] for device in bridge._offered()[0]}
        answer = await _call(house, "set_entity_voice", entity_id=DEN, hidden=True)
        assert answer == {"entity_id": DEN, "hidden": True}
        assert scheduler.hidden_from_voice == [DEN]
        assert DEN not in {device["entity_id"] for device in bridge._offered()[0]}
        await _call(house, "set_entity_voice", entity_id=DEN, hidden=False)
        assert scheduler.hidden_from_voice == []
        assert DEN in {device["entity_id"] for device in bridge._offered()[0]}

        # A category is unticked: its devices are out, but for one put back in by itself.
        status = await bridge.async_choose_category("lights", False)
        lights = next(c for c in status["choices"]["categories"] if c["id"] == "lights")
        assert lights == {"id": "lights", "name": "Lights", "on": False, "devices": 1, "in": 0}
        assert bridge._offered()[0] == []
        status = await bridge.async_choose_device(DEN, True)
        assert scheduler.siri_added == [DEN] and scheduler.siri_left_out == []
        assert status["choices"]["devices"][0]["on"] is True
        assert [device["entity_id"] for device in bridge._offered()[0]] == [DEN]
        # Taken out again, it is simply no longer added.
        await bridge.async_choose_device(DEN, False)
        assert scheduler.siri_added == [] and scheduler.siri_left_out == []
        await bridge.async_choose_category("lights", True)
        assert [device["entity_id"] for device in bridge._offered()[0]] == [DEN]
        # A room's lights as one light: with one light in the room, it stays by itself.
        status = await bridge.async_choose_one_light("den", True)
        assert scheduler.siri_one_light == ["den"]
        (room,) = status["choices"]["light_rooms"]
        assert (room["id"], room["lights"], room["in"], room["one"]) == ("den", 1, 1, True)
        assert [device["entity_id"] for device in bridge._offered()[0]] == [DEN]
        await bridge.async_choose_one_light("den", False)
        assert scheduler.siri_one_light == []
        # Siri's own choice comes before the home's hiding from voice control.
        await _call(house, "set_entity_voice", entity_id=DEN, hidden=True)
        assert bridge._offered()[0] == []
        await bridge.async_choose_device(DEN, True)
        assert scheduler.siri_added == [DEN] and scheduler.hidden_from_voice == [DEN]
        assert [device["entity_id"] for device in bridge._offered()[0]] == [DEN]


async def test_a_device_added_to_home_assistant_is_offered_by_itself(house, no_network):
    """Nosson, 27 December 2026: a new device did not reach Apple's Home until Siri was removed and added."""
    await _start(house, make_schedule())
    bridge = house.hass.data[DATA_SIRI].home
    status = await _call(house, "siri_turn_on")
    assert status["devices"] == 2
    first = bridge.driver

    # A change in Home Assistant that is not of ours: the bridge is left running as it is.
    bridge._registry_changed(None)
    await house.move_to(dt_util.utcnow() + timedelta(seconds=30))
    assert bridge.driver is first

    # A device is added: a little later the bridge offers its devices anew, with it.
    more = [*DEVICES, {"entity_id": "light.porch", "room": "hall", "name": "Porch light", "kind": "light", "dimmable": False}]
    with patch.object(SiriBridge, "_offered", lambda self: (list(more), [])):
        bridge._registry_changed(None)
        await house.move_to(dt_util.utcnow() + timedelta(seconds=30))
        assert bridge.driver is not None and bridge.driver is not first
        assert [device["entity_id"] for device in bridge.devices] == [DEN, HALL, "light.porch"]
        # The two it had keep their numbers, so Apple's Home does not take them for new ones.
        assert bridge.numbers[DEN] < bridge.numbers["light.porch"]
    await _call(house, "siri_turn_off")


async def test_each_device_of_the_app_has_a_bridge_of_its_own(house, no_network):
    """Nosson, 29 December 2026: Siri is set up anew on each device, also of one account."""
    await _start(house, make_schedule())
    bridges = house.hass.data[DATA_SIRI]
    first, second = "a" * 32, "b" * 32
    # The first device to ask has the bridge the home had, as does one that names no device.
    mine = await bridges.async_of(first)
    assert mine is bridges.home and await bridges.async_of(None) is mine
    assert await bridges.async_of(first) is mine
    theirs = await bridges.async_of(second)
    assert theirs is not mine and await bridges.async_of(second) is theirs

    on = await mine.async_turn_on()
    other = await theirs.async_turn_on()
    # Each has its own pairing, on its own port.
    assert on["running"] and other["running"]
    assert mine.port != theirs.port and mine._state_file != theirs._state_file
    assert mine.driver.state.mac != theirs.driver.state.mac

    # A choice made on one device is not the other's.
    rooms = {"floors": [{"rooms": [{"id": "den", "name": "Den", "entities": [
        {"entity_id": DEN, "name": "Den lights", "dimmable": True},
    ]}]}]}
    with patch.object(SiriBridge, "_offered", _REAL_OFFERED), \
            patch.object(bridges.syncer, "inventory", lambda: rooms):
        await theirs.async_choose_category("lights", False)
        assert theirs.own["categories"] is not None and "lights" not in theirs.own["categories"]
        assert theirs._offered()[0] == []
        assert bridges.scheduler.siri_categories is None
        assert [device["entity_id"] for device in mine._offered()[0]] == [DEN]

    # Taken out of Siri on the second device, its bridge is gone whole; the first carries on.
    await theirs.async_turn_off(True)
    await bridges.async_removed(theirs)
    assert list(bridges.of_device) == [] and mine.driver is not None
    # And it starts anew when that device asks again.
    again = await bridges.async_of(second)
    assert again is not theirs and again.own["categories"] is None and again.code is None
    await bridges.async_stop()


async def test_the_homes_settings_are_switches(house, no_network):
    """All off, vacation mode and the like as switches of Apple's Home (Nosson, 30 December 2026)."""
    from custom_components.ryton_home_automations.engine import siri

    await _start(house, make_schedule())
    settings = siri.settings_offered(False)
    with patch.object(SiriBridge, "_offered", lambda self: (list(settings), [])):
        await _call(house, "siri_turn_on")
        bridge = house.hass.data[DATA_SIRI].home
        all_off = bridge._accessories[siri.ALL_OFF_SETTING]
        vacation = bridge._accessories[siri.VACATION_SETTING]
        assert all_off.chars["On"].value is False and vacation.chars["On"].value is False
        assert all_off.available is True

        # All off: held as the app's All off is, and shown as on.
        all_off.service.setter_callback({"On": True})
        await house.hass.async_block_till_done()
        assert any(c.get("kind") == "hold" and c.get("by") == "all_off" for c in bridge.scheduler.changes)
        assert all_off.chars["On"].value is True
        # Off undoes it.
        all_off.service.setter_callback({"On": False})
        await house.hass.async_block_till_done()
        assert not any(c.get("by") == "all_off" for c in bridge.scheduler.changes)
        assert all_off.chars["On"].value is False

        # Vacation mode starts with no asking back, with no end, and ends.
        vacation.service.setter_callback({"On": True})
        await house.hass.async_block_till_done()
        assert any(c.get("kind") == "away" and c.get("no_end") for c in bridge.scheduler.changes)
        assert vacation.chars["On"].value is True
        assert bridge._accessories[siri.VACATION_SHABBOS_SETTING].chars["On"].value is False
        vacation.service.setter_callback({"On": False})
        await house.hass.async_block_till_done()
        assert vacation.chars["On"].value is False

        # Early Shabbos needs a time: it cannot be switched on.
        early = bridge._accessories[siri.EARLY_SHABBOS_SETTING]
        with pytest.raises(Refused):
            early.service.setter_callback({"On": True})
        # And nothing on Shabbos and Yom Tov.
        bridge.rest = {"resting": True, "until": dt_util.now() + timedelta(hours=20), "starts": None}
        with pytest.raises(Refused):
            all_off.service.setter_callback({"On": True})
        await house.hass.async_block_till_done()
        assert not any(c.get("by") == "all_off" for c in bridge.scheduler.changes)
