"""The app's notifications inside Home Assistant: a phone's settings and address, and a problem sent.

Expo's push service is stood in for: nothing leaves the test.
"""

from __future__ import annotations

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from custom_components.ryton_home_automations.const import DOMAIN  # noqa: E402
from custom_components.ryton_home_automations.notifier import DATA_NOTIFIER, PUSH_URL  # noqa: E402

from .test_app_in_home_assistant import first_phone, paired  # noqa: E402, F401 - paired is a fixture
from .test_time_travel import (  # noqa: E402, F401 - the fixtures the paired house stands on
    _enable_custom_integrations,
    _instant_waits,
    house,
)

ADDRESS = "ExponentPushToken[made-up-for-the-test]"


async def test_a_phone_reads_and_sets_its_own_notifications(paired, hass_client_no_auth, hass_ws_client):  # noqa: F811
    hass = paired.hass
    tokens = await first_phone(hass, await hass_client_no_auth())
    socket = await hass_ws_client(hass, tokens["access_token"])

    await socket.send_json({"id": 1, "type": f"{DOMAIN}/app/notifications"})
    said = (await socket.receive_json())["result"]
    assert said["registered"] is False and said["hold"] is True
    assert said["groups"][0]["title"] == "Before Shabbos and Yom Tov"

    await socket.send_json(
        {
            "id": 2,
            "type": f"{DOMAIN}/app/set_notifications",
            "address": ADDRESS,
            "settings": {"hold": False, "items": {"candle_lighting": {"on": True, "minutes": 25}}},
        }
    )
    said = (await socket.receive_json())["result"]
    assert said["registered"] is True and said["hold"] is False
    candle = next(item for group in said["groups"] for item in group["items"] if item["id"] == "candle_lighting")
    assert candle["fields"][0]["value"] == 25


async def test_a_problem_is_sent_to_a_phone_that_has_it_on(
    paired, hass_client_no_auth, hass_ws_client, aioclient_mock  # noqa: F811
):
    hass = paired.hass
    aioclient_mock.post(PUSH_URL, json={"data": [{"status": "ok"}]})
    tokens = await first_phone(hass, await hass_client_no_auth())
    socket = await hass_ws_client(hass, tokens["access_token"])
    await socket.send_json(
        {
            "id": 1,
            "type": f"{DOMAIN}/app/set_notifications",
            "address": ADDRESS,
            "settings": {"hold": False, "items": {"automation_failed": {"on": True}}},
        }
    )
    assert (await socket.receive_json())["success"]

    hass.data[DATA_NOTIFIER].scheduler.report("Night: 1 still failing after three tries.\nlight.hall: its state is on")
    await hass.async_block_till_done()

    sent = [call for call in aioclient_mock.mock_calls if str(call[1]) == PUSH_URL]
    assert len(sent) == 1
    message = sent[0][2][0]
    assert message["to"] == ADDRESS
    assert "still failing" in message["body"]

    # Switched off on that phone, it is not sent.
    await socket.send_json(
        {
            "id": 2,
            "type": f"{DOMAIN}/app/set_notifications",
            "settings": {"hold": False, "items": {"automation_failed": {"on": False}}},
        }
    )
    assert (await socket.receive_json())["success"]
    hass.data[DATA_NOTIFIER].scheduler.report("Night: 1 still failing after three tries.\nlight.hall")
    await hass.async_block_till_done()
    assert len([call for call in aioclient_mock.mock_calls if str(call[1]) == PUSH_URL]) == 1


async def test_only_a_phone_of_the_app_has_notifications(paired, hass_ws_client):  # noqa: F811
    socket = await hass_ws_client(paired.hass)
    await socket.send_json({"id": 1, "type": f"{DOMAIN}/app/notifications"})
    answer = await socket.receive_json()
    assert answer["success"] is False and answer["error"]["code"] == "not_the_app"


async def test_a_phone_asks_for_a_test_of_a_notification(
    paired, hass_client_no_auth, hass_ws_client, aioclient_mock  # noqa: F811
):
    """Sent at once to that phone, whether or not the notification is on; nothing where it has no address."""
    hass = paired.hass
    aioclient_mock.post(PUSH_URL, json={"data": [{"status": "ok"}]})
    tokens = await first_phone(hass, await hass_client_no_auth())
    socket = await hass_ws_client(hass, tokens["access_token"])

    await socket.send_json({"id": 1, "type": f"{DOMAIN}/app/test_notification", "kind": "candle_lighting"})
    assert (await socket.receive_json())["result"] == {"result": "no_address"}

    await socket.send_json({"id": 2, "type": f"{DOMAIN}/app/set_notifications", "address": ADDRESS})
    assert (await socket.receive_json())["success"]
    await socket.send_json({"id": 3, "type": f"{DOMAIN}/app/test_notification", "kind": "candle_lighting"})
    assert (await socket.receive_json())["result"] == {"result": "sent"}
    sent = [call for call in aioclient_mock.mock_calls if str(call[1]) == PUSH_URL]
    assert len(sent) == 1 and sent[0][2][0]["to"] == ADDRESS and sent[0][2][0]["title"].startswith("Test: ")

    await socket.send_json({"id": 4, "type": f"{DOMAIN}/app/test_notification", "kind": "no_such_thing"})
    assert (await socket.receive_json())["result"] == {"result": "unknown"}
