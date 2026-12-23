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
    assert await _call(house, "siri_status") == {
        "on": False, "running": False, "paired": False, "devices": 0, "left_out": [], "list": [],
        "problem": None, "calendar_problem": None,
    }
    status = await _call(house, "siri_turn_on")
    assert status["on"] is True and status["running"] is True and status["paired"] is False
    assert status["devices"] == 2
    assert [row["entity_id"] for row in status["list"]] == [DEN, HALL]
    # The code as HomeKit has it: 123-45-678.
    assert len(status["code"]) == 10 and status["code"][3] == "-" and status["code"][6] == "-"
    assert status["link"] and status["link"].startswith("X-HM://"), status.get("link_problem")
    off = await _call(house, "siri_turn_off")
    assert off["on"] is False and off["running"] is False and "code" not in off


async def test_a_command_is_set_by_the_house_and_listed_in_history(house, no_network):
    await _start(house, make_schedule())
    await _call(house, "siri_turn_on")
    bridge = house.hass.data[DATA_SIRI]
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
    den = house.hass.data[DATA_SIRI]._accessories[DEN]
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
    bridge = house.hass.data[DATA_SIRI]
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
    den = house.hass.data[DATA_SIRI]._accessories[DEN]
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
