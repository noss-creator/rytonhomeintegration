"""Google Assistant and Alexa, in a real Home Assistant core: an owner's link, and what it may do.

Our voice server is stood in for by the test itself: it holds the link's
key and asks the house as the server would.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component.common")

from homeassistant.util import dt as dt_util  # noqa: E402

from custom_components.ryton_home_automations.app import API  # noqa: E402
from custom_components.ryton_home_automations.assistants import URL  # noqa: E402
from custom_components.ryton_home_automations.const import DOMAIN  # noqa: E402
from custom_components.ryton_home_automations.siri_bridge import SiriBridge  # noqa: E402
from custom_components.ryton_home_automations.view import DATA_VIEW  # noqa: E402

from .test_app_in_home_assistant import (  # noqa: E402, F401
    EMAIL,
    PASSWORD,
    admin,
    calls_to,
    first_phone,
    paired,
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

VOICE = "custom_components.ryton_home_automations.assistants"
DEVICES = [
    {"entity_id": DEN, "room": "den", "room_name": "Den", "name": "Den lights", "kind": "light", "dimmable": True},
    {"entity_id": HALL, "room": "hall", "room_name": "Hall", "name": "Hall light", "kind": "light", "dimmable": False},
]


@pytest.fixture
def two_lights():
    """The test's two lights as what the house could offer: its made-up house lists no rooms."""
    with patch.object(SiriBridge, "could_offer", lambda self: [dict(device) for device in DEVICES]):
        yield


async def _linked(hass, socket, service="alexa", number=1):
    await socket.send_json({"id": number, "type": f"{DOMAIN}/app/voice_links", "action": "link", "service": service})
    answer = await socket.receive_json()
    assert answer["success"] is True, answer
    return answer["result"]


def _key(tokens):
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def test_an_owner_links_from_the_app_and_the_link_lists_and_sets_devices(
    paired, hass_client_no_auth, hass_ws_client, two_lights
):
    hass = paired.hass
    client = await hass_client_no_auth()
    # The clock is moved first: a key given before it would have run out.
    await _start(paired, make_schedule())
    phone = await first_phone(hass, client)
    await hass.async_block_till_done()
    paired.light_calls.clear()
    socket = await hass_ws_client(hass, phone["access_token"])
    link = await _linked(hass, socket)
    assert link["service"] == "alexa" and link["refresh_token"] != phone["refresh_token"]

    listed = await client.post(URL, json={"do": "devices"}, headers=_key(link))
    assert listed.status == 200, await listed.text()
    devices = (await listed.json())["devices"]
    # The devices, then what is not a device, as scenes; no climate here, so no warmer mornings.
    assert [device["id"] for device in devices] == [DEN, HALL, "ryton:all_off", "ryton:lights_off", "ryton:shades_closed"]
    assert devices[2] == {"id": "ryton:all_off", "name": "All off", "room": "", "kind": "scene", "reversible": True}
    assert devices[0] == {"id": DEN, "name": "Den lights", "room": "Den", "kind": "light", "dims": True}

    states = await (await client.post(URL, json={"do": "states", "ids": [DEN, "light.nowhere"]}, headers=_key(link))).json()
    assert states["states"][DEN]["on"] is True and states["states"]["light.nowhere"]["unknown"] is True

    made = await client.post(
        URL,
        json={"do": "set", "commands": [{"id": DEN, "do": "off"}, {"id": "light.nowhere", "do": "off"}, {"id": HALL, "do": "open"}]},
        headers=_key(link),
    )
    results = (await made.json())["results"]
    await hass.async_block_till_done()
    assert [one["result"] for one in results] == ["done", "unknown", "cannot"], results
    assert (DEN, "turn_off") in paired.light_calls and (HALL, "turn_off") not in paired.light_calls
    history = hass.data[DATA_VIEW]["scheduler"].history
    assert history[-1]["name"].startswith("Set by voice (Alexa)")

    # What an owner hid from voice control is not listed, and is not set.
    await hass.data[DATA_VIEW]["scheduler"].async_set_hidden_from_voice(DEN, True)
    devices = (await (await client.post(URL, json={"do": "devices"}, headers=_key(link))).json())["devices"]
    assert [device["id"] for device in devices if device["kind"] != "scene"] == [HALL]
    hidden = await (await client.post(URL, json={"do": "set", "commands": [{"id": DEN, "do": "on"}]}, headers=_key(link))).json()
    assert hidden["results"][0]["result"] == "unknown"

    # The owner and the administrator see the link, and ending it turns its key away.
    await socket.send_json({"id": 5, "type": f"{DOMAIN}/app/voice_links"})
    links = (await socket.receive_json())["result"]["links"]
    assert [(one["service"], one["email"]) for one in links] == [("alexa", EMAIL)]
    status = await admin(hass, "app_status")
    assert [one["name"] for one in status["links"]] == ["Alexa"]
    # A link is no phone.
    assert [one["name"] for one in status["phones"]] == ["Tatty's phone"]
    await socket.send_json({"id": 6, "type": f"{DOMAIN}/app/voice_links", "action": "remove", "link": links[0]["id"]})
    assert (await socket.receive_json())["result"]["links"] == []
    gone = await client.post(URL, json={"do": "devices"}, headers=_key(link))
    assert gone.status == 401


async def test_only_a_links_own_key_is_taken_and_nothing_is_done_on_shabbos_and_yom_tov(
    paired, hass_client_no_auth, hass_ws_client, two_lights
):
    hass = paired.hass
    client = await hass_client_no_auth()
    # The clock is moved first: a key given before it would have run out.
    await _start(paired, make_schedule())
    phone = await first_phone(hass, client)
    await hass.async_block_till_done()
    paired.light_calls.clear()
    # A phone's key is no link's, and no key at all is turned away by Home Assistant.
    assert (await client.post(URL, json={"do": "devices"}, headers=_key(phone))).status == 403
    assert (await client.post(URL, json={"do": "devices"})).status == 401
    # The link's key opens this address and is given nothing else of the app's.
    socket = await hass_ws_client(hass, phone["access_token"])
    link = await _linked(hass, socket, "google")
    assert link["client_id"].endswith("/google")

    now = dt_util.now()
    resting = {"resting": True, "until": now + timedelta(hours=20), "starts": None, "zmanim": [], "kind": "shabbos"}
    with patch("custom_components.ryton_home_automations.voice.rest_now", return_value=resting):
        refused = await (await client.post(URL, json={"do": "set", "commands": [{"id": DEN, "do": "off"}]}, headers=_key(link))).json()
        assert refused == {"ok": False, "refused": True, "why": "shabbos"}
        # How a device stands is not said either: a question is refused too.
        asked = await (await client.post(URL, json={"do": "states"}, headers=_key(link))).json()
        assert asked["refused"] is True
        # The list alone is given, with nothing of how anything stands.
        listed = await (await client.post(URL, json={"do": "devices"}, headers=_key(link))).json()
        assert listed["ok"] is True and not any("on" in device or "online" in device for device in listed["devices"])
    await hass.async_block_till_done()
    assert paired.light_calls == []


async def test_linking_on_the_servers_page_is_by_a_code_emailed_to_an_owner(
    paired, hass_client_no_auth, hass_ws_client, aioclient_mock, two_lights
):
    hass = paired.hass
    client = await hass_client_no_auth()
    # The clock is moved first: a key given before it would have run out.
    await _start(paired, make_schedule())
    phone = await first_phone(hass, client)
    await hass.async_block_till_done()
    paired.light_calls.clear()
    # An email with no account here is told so, and nothing is emailed.
    before = len(calls_to(aioclient_mock, "automations_send_app_code"))
    nobody = await client.post(f"{API}/link", json={"email": "someone@example.com", "service": "google"})
    assert nobody.status != 200 and len(calls_to(aioclient_mock, "automations_send_app_code")) == before
    # Siri is no assistant of the server's.
    assert (await client.post(f"{API}/link", json={"email": EMAIL, "service": "siri"})).status != 200

    started = await client.post(f"{API}/link", json={"email": EMAIL, "service": "google"})
    assert started.status == 200, await started.text()
    emailed = calls_to(aioclient_mock, "automations_send_app_code")[-1]
    assert emailed["send_to"] == EMAIL and len(emailed["code"]) == 6
    # The email says which assistant the code is for.
    assert emailed["purpose"] == "link_google"
    challenge = (await started.json())["challenge"]
    # The page's button pressed twice: the same code is waited for, and one email went out.
    sent = len(calls_to(aioclient_mock, "automations_send_app_code"))
    twice = await client.post(f"{API}/link", json={"email": EMAIL, "service": "google"})
    assert (await twice.json())["challenge"] == challenge
    assert len(calls_to(aioclient_mock, "automations_send_app_code")) == sent
    # The code of a link does not sign a phone in.
    as_phone = await client.post(f"{API}/sign_in/code", json={"challenge": challenge, "code": emailed["code"]})
    assert as_phone.status != 200

    started = await client.post(f"{API}/link", json={"email": EMAIL, "service": "google"})
    emailed = calls_to(aioclient_mock, "automations_send_app_code")[-1]
    link = await client.post(
        f"{API}/link/code", json={"challenge": (await started.json())["challenge"], "code": emailed["code"]}
    )
    assert link.status == 200, await link.text()
    link = await link.json()
    assert link["service"] == "google" and "password" not in str(link)
    listed = await client.post(URL, json={"do": "devices"}, headers=_key(link))
    assert listed.status == 200 and [one["id"] for one in (await listed.json())["devices"] if one["kind"] != "scene"] == [DEN, HALL]

    # Linked again, the earlier link of that assistant gives way: one is listed.
    socket = await hass_ws_client(hass, phone["access_token"])
    await _linked(hass, socket, "google")
    status = await admin(hass, "app_status")
    assert [one["service"] for one in status["links"]] == ["google"]
    assert (await client.post(URL, json={"do": "devices"}, headers=_key(link))).status == 401

    # The administrator ends a link from the setup form page.
    assert await admin(hass, "app_remove_link", {"link": status["links"][0]["id"]}) == {"removed": True}
    assert (await admin(hass, "app_status"))["links"] == []
    assert await admin(hass, "app_remove_link", {"link": "no such link"}) == {"removed": False}


async def test_where_the_code_is_left_out_linking_is_by_the_owners_password(
    paired, hass_client_no_auth, aioclient_mock, two_lights
):
    hass = paired.hass
    client = await hass_client_no_auth()
    await _start(paired, make_schedule())
    await first_phone(hass, client)
    await hass.async_block_till_done()
    await admin(hass, "app_skip_code", {"days": 60})
    before = len(calls_to(aioclient_mock, "automations_send_app_code"))
    started = await client.post(f"{API}/link", json={"email": EMAIL, "service": "alexa"})
    assert started.status == 200, await started.text()
    started = await started.json()
    # Nothing is emailed, and the page is told to ask for the password.
    assert started["password"] is True
    assert len(calls_to(aioclient_mock, "automations_send_app_code")) == before
    # No password, or a wrong one, makes no link, and the challenge is still good.
    for body in ({"code": "123456"}, {"password": "not the password"}):
        refused = await client.post(f"{API}/link/code", json={"challenge": started["challenge"], **body})
        assert refused.status != 200
    link = await client.post(f"{API}/link/code", json={"challenge": started["challenge"], "password": PASSWORD})
    assert link.status == 200, await link.text()
    link = await link.json()
    assert link["service"] == "alexa" and PASSWORD not in str(link)
    assert (await client.post(URL, json={"do": "devices"}, headers=_key(link))).status == 200
    # Used once.
    again = await client.post(f"{API}/link/code", json={"challenge": started["challenge"], "password": PASSWORD})
    assert again.status != 200


async def test_an_owner_who_says_from_the_app_that_a_linking_is_coming_is_asked_for_no_code(
    paired, hass_client_no_auth, hass_ws_client, aioclient_mock, two_lights
):
    hass = paired.hass
    client = await hass_client_no_auth()
    await _start(paired, make_schedule())
    phone = await first_phone(hass, client)
    await hass.async_block_till_done()
    socket = await hass_ws_client(hass, phone["access_token"])
    await socket.send_json({"id": 1, "type": f"{DOMAIN}/app/voice_links", "action": "expect", "service": "google"})
    assert (await socket.receive_json())["success"] is True
    before = len(calls_to(aioclient_mock, "automations_send_app_code"))
    # It is for that assistant only: Alexa's linking still emails a code.
    other = await (await client.post(f"{API}/link", json={"email": EMAIL, "service": "alexa"})).json()
    assert "approved" not in other
    assert len(calls_to(aioclient_mock, "automations_send_app_code")) == before + 1
    started = await (await client.post(f"{API}/link", json={"email": EMAIL, "service": "google"})).json()
    assert started["approved"] is True
    assert len(calls_to(aioclient_mock, "automations_send_app_code")) == before + 1
    link = await client.post(f"{API}/link/code", json={"challenge": started["challenge"], "code": ""})
    assert link.status == 200, await link.text()
    link = await link.json()
    assert link["service"] == "google"
    assert (await client.post(URL, json={"do": "devices"}, headers=_key(link))).status == 200
    # Once: the next linking of Google is by an emailed code again.
    again = await (await client.post(f"{API}/link", json={"email": EMAIL, "service": "google"})).json()
    assert "approved" not in again


async def test_an_owner_sets_the_pin_for_opening_a_gate_and_the_house_checks_it(
    paired, hass_client_no_auth, hass_ws_client, two_lights
):
    hass = paired.hass
    client = await hass_client_no_auth()
    await _start(paired, make_schedule())
    phone = await first_phone(hass, client)
    await hass.async_block_till_done()
    account = hass.data[f"{DOMAIN}_app"]
    socket = await hass_ws_client(hass, phone["access_token"])

    async def ask(number, **more):
        await socket.send_json({"id": number, "type": f"{DOMAIN}/app/voice_links", **more})
        return await socket.receive_json()

    # With no PIN nothing is opened, whatever is said.
    assert (await ask(1))["result"]["pin"] is False
    assert await account.async_check_voice_pin("4821") == "pin_unset"
    # A PIN is 4 to 8 digits.
    refused = await ask(2, action="set_pin", pin="12")
    assert refused["success"] is False and refused["error"]["code"] == "bad_pin"
    assert (await ask(3, action="set_pin", pin="4821"))["result"]["pin"] is True
    # It is kept scrambled: it cannot be read back.
    assert "4821" not in str(account._kept["voice_pin"])
    assert await account.async_check_voice_pin(None) == "pin_needed"
    assert await account.async_check_voice_pin("0000") == "pin_wrong"
    assert await account.async_check_voice_pin("4821") == "ok"
    # Wrong ones are not counted: after many, the right one is still taken.
    for _ in range(8):
        assert await account.async_check_voice_pin("1111") == "pin_wrong"
    assert await account.async_check_voice_pin("4821") == "ok"
    # An owner sets it anew in the app; taking it away ends opening.
    assert (await ask(4, action="set_pin", pin="9753"))["result"]["pin"] is True
    assert await account.async_check_voice_pin("9753") == "ok"
    assert (await ask(5, action="clear_pin"))["result"]["pin"] is False
    assert await account.async_check_voice_pin("9753") == "pin_unset"


async def test_a_scene_is_done_as_the_spoken_request_it_stands_for(
    paired, hass_client_no_auth, hass_ws_client, two_lights
):
    hass = paired.hass
    client = await hass_client_no_auth()
    await _start(paired, make_schedule())
    phone = await first_phone(hass, client)
    await hass.async_block_till_done()
    socket = await hass_ws_client(hass, phone["access_token"])
    link = await _linked(hass, socket, "google")

    async def scene(do, scene_id="ryton:lights_off"):
        made = await client.post(URL, json={"do": "set", "commands": [{"id": scene_id, "do": do}]}, headers=_key(link))
        return (await made.json())["results"][0]

    assert (await scene("activate"))["result"] == "done"
    await hass.async_block_till_done()
    # All lights off holds the lights for a while, as from the app.
    scheduler = hass.data[f"{DOMAIN}_view"]["scheduler"]
    assert any(change.get("kind") == "hold" for change in scheduler.changes)
    assert (await scene("deactivate"))["result"] == "done"
    # What a scene cannot do, and a scene the house does not have.
    assert (await scene("on"))["result"] == "cannot"
    assert (await scene("activate", "ryton:vacation"))["result"] == "unknown"
    states = await (await client.post(URL, json={"do": "states", "ids": ["ryton:all_off"]}, headers=_key(link))).json()
    assert states["states"]["ryton:all_off"] == {"online": True}


async def test_the_house_tells_the_server_which_devices_changed_signed_with_the_links_key(
    paired, hass_client_no_auth, hass_ws_client, two_lights
):
    import json

    from custom_components.ryton_home_automations import assistant_reports
    from custom_components.ryton_home_automations.engine import assistants as engine

    hass = paired.hass
    client = await hass_client_no_auth()
    await _start(paired, make_schedule())
    phone = await first_phone(hass, client)
    await hass.async_block_till_done()
    reports = hass.data[assistant_reports.DATA_REPORTS]
    account = hass.data[f"{DOMAIN}_app"]
    sent = []

    class _Answer:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

    class _Session:
        def post(self, url, data=None, headers=None):
            sent.append((url, data.decode(), headers["X-Ryton-Signature"]))
            return _Answer()

    with patch.object(assistant_reports, "async_get_clientsession", lambda _hass: _Session()):
        # With no link the house tells the server nothing, and listens for nothing.
        await reports._async_list()
        await reports._async_send(ids=[DEN])
        assert sent == [] and reports._ids == set() and reports._stops == []

        socket = await hass_ws_client(hass, phone["access_token"])
        await _linked(hass, socket, "google")
        await hass.async_block_till_done(wait_background_tasks=True)
        [(service, key)] = await account.async_link_keys()
        assert service == "google"
        # Once linked the house listens, and the list is told once: again only when it changes.
        assert reports._stops
        await reports._async_list()
        await reports._async_list()
        assert len(sent) == 1
        url, text, signature = sent[0]
        assert url == "https://voice.rytonho.me/report"
        assert json.loads(text) == {"house_id": account.house_id, "service": "google", "at": json.loads(text)["at"], "list": True}
        assert signature == engine.signature(key, text)
        assert reports._ids == {DEN, HALL}

        # A device that changed is named, and nothing of how it stands is sent.
        await reports._async_send(ids=[DEN])
        assert json.loads(sent[1][1])["ids"] == [DEN] and "on" not in json.loads(sent[1][1])
        assert sent[1][2] == engine.signature(key, sent[1][1])

        # On Shabbos and Yom Tov nothing is sent of a device.
        now = dt_util.now()
        resting = {"resting": True, "until": now + timedelta(hours=20), "starts": None, "zmanim": [], "kind": "shabbos"}
        with patch("custom_components.ryton_home_automations.voice.rest_now", return_value=resting):
            await reports._async_send(ids=[DEN])
        assert len(sent) == 2

    # A server that cannot be reached is no problem in the house (rule 2).
    def broken(_hass):
        raise OSError("no internet")

    with patch.object(assistant_reports, "async_get_clientsession", broken):
        await reports._async_send(ids=[DEN])
    reports.forget()


async def test_a_google_speaker_in_the_home_asks_the_house_itself_with_the_links_local_key(
    paired, hass_client_no_auth, hass_ws_client, two_lights
):
    hass = paired.hass
    client = await hass_client_no_auth()
    await _start(paired, make_schedule())
    phone = await first_phone(hass, client)
    await hass.async_block_till_done()
    paired.light_calls.clear()
    socket = await hass_ws_client(hass, phone["access_token"])
    google = await _linked(hass, socket, service="google")
    alexa = await _linked(hass, socket, service="alexa", number=2)
    local_url = "/api/ryton_home_app/local"

    # Google's link is told how the home's own network reaches the house; Alexa's is not.
    listed = await (await client.post(URL, json={"do": "devices"}, headers=_key(google))).json()
    local = listed["local"]
    assert set(local) == {"uuid", "port", "key"} and len(local["key"]) == 64
    assert local["key"] not in (google["refresh_token"], google["access_token"])
    assert "local" not in await (await client.post(URL, json={"do": "devices"}, headers=_key(alexa))).json()

    by_key = {"Authorization": f"Bearer {local['key']}"}
    made = await client.post(local_url, json={"do": "set", "commands": [{"id": DEN, "do": "off"}]}, headers=by_key)
    assert made.status == 200, await made.text()
    assert (await made.json())["results"][0]["result"] == "done"
    await hass.async_block_till_done()
    assert (DEN, "turn_off") in paired.light_calls
    states = await (await client.post(local_url, json={"do": "states", "ids": [HALL]}, headers=by_key)).json()
    assert HALL in states["states"]

    # Only how devices stand and setting them; no other key; nothing that came through a proxy.
    assert (await client.post(local_url, json={"do": "devices"}, headers=by_key)).status == 400
    assert (await client.post(local_url, json={"do": "states"}, headers={"Authorization": "Bearer " + "0" * 64})).status == 403
    assert (await client.post(local_url, json={"do": "states"}, headers=_key(google))).status == 403
    assert (await client.post(local_url, json={"do": "states"})).status == 403
    outside = await client.post(local_url, json={"do": "states"}, headers={**by_key, "X-Forwarded-For": "203.0.113.9"})
    # Home Assistant itself turns such a request away (400) where no proxy is set up; with one, the house does (403).
    assert outside.status in (400, 403)

    # The link ended, its local key ends with it.
    await socket.send_json({"id": 7, "type": f"{DOMAIN}/app/voice_links"})
    links = (await socket.receive_json())["result"]["links"]
    link_id = next(one["id"] for one in links if one["service"] == "google")
    await socket.send_json({"id": 8, "type": f"{DOMAIN}/app/voice_links", "action": "remove", "link": link_id})
    await socket.receive_json()
    assert (await client.post(local_url, json={"do": "states"}, headers=by_key)).status == 403
