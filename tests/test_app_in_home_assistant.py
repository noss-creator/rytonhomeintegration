"""The Ryton Home app's account and signing in, inside a real Home Assistant core.

The website is a stand-in: these tests never use the network. The code a
real house would have emailed is read off what the house asked the website
to send.

Needs Home Assistant's test tools, which do not load on Windows. On GitHub
these tests run on Linux. The app itself is not tested here.
"""

from __future__ import annotations

from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest

pytest.importorskip("pytest_homeassistant_custom_component.common")

from homeassistant.util import dt as dt_util  # noqa: E402

from homeassistant.core import Context  # noqa: E402
from homeassistant.exceptions import ServiceValidationError, Unauthorized  # noqa: E402
from homeassistant.setup import async_setup_component  # noqa: E402

from custom_components.ryton_home_automations.app import (  # noqa: E402
    API,
    APP_CLIENT_ID,
    APP_USER_NAME,
    DATA_APP,
    USER_PREFIX,
)
from custom_components.ryton_home_automations.const import DOMAIN, WEBSITE_URL  # noqa: E402
from custom_components.ryton_home_automations.engine.app_account import WRONG_PASSWORDS  # noqa: E402

from .test_day_list import make_schedule  # noqa: E402
from .test_time_travel import (  # noqa: E402, F401
    START,
    _enable_custom_integrations,
    _instant_waits,
    house,
    local,
)

RPC = f"{WEBSITE_URL}/rest/v1/rpc"
HOUSE_ID = "0f8fad5b-d9cb-469f-a165-70867728950e"
HOUSE_KEY = "k" * 64
EMAIL = "family@example.com"
PASSWORD = "a long enough password"


async def _restart(house, entry_data, owner=True):
    """Start the integration again with a web server and an owner, as a real house has."""
    if owner:
        # The first user Home Assistant is given is its owner: whoever set the house up.
        await house.hass.auth.async_create_user("The installer", group_ids=["system-admin"])
    await house.hass.config_entries.async_remove(house.entry.entry_id)
    await house.hass.async_block_till_done()
    house.entry = None
    house.entry_data = entry_data
    for component in ("http", "api", "auth", "websocket_api"):
        assert await async_setup_component(house.hass, component, {})
    await house.start_integration()


@pytest.fixture
async def paired(house, aioclient_mock):
    """The test house, paired with a website that takes whatever it is sent."""
    aioclient_mock.post(f"{RPC}/automations_get_schedule", json={"revision": None, "schedule": None})
    for function in (
        "automations_put_inventory",
        "automations_put_preview",
        "automations_put_report",
        "automations_put_app_account",
        "automations_put_app_people",
        "automations_send_app_code",
        "automations_put_email_proof",
    ):
        aioclient_mock.post(f"{RPC}/{function}", status=204)
    # A proof the website does not hold, unless a test says otherwise.
    aioclient_mock.post(f"{RPC}/automations_check_email_proof", json=False)
    await _restart(house, {"house_id": HOUSE_ID, "house_name": "Test house", "house_key": HOUSE_KEY})
    # Where the emailed codes are read from, for making the account.
    house.hass.data["test_aioclient_mock"] = aioclient_mock
    return house


@pytest.fixture
async def unpaired(house):
    """The test house run from a file, with no website."""
    await _restart(house, {})
    return house


async def app_users(hass):
    """The Home Assistant users of the app's people."""
    return [
        user
        for user in await hass.auth.async_get_users()
        if user.name == APP_USER_NAME or user.name.startswith(USER_PREFIX)
    ]


def calls_to(aioclient_mock, function: str):
    return [
        call[2] for call in aioclient_mock.mock_calls if str(call[1]).endswith(f"/rpc/{function}")
    ]


async def admin(hass, service: str, data=None):
    return await hass.services.async_call(
        DOMAIN, service, data or {}, blocking=True, return_response=True
    )


async def prove(hass, client, code, email=EMAIL, phone="Tatty's phone"):
    """The email proved with the code the house asked the website to email. Returns the ticket."""
    started = await client.post(
        f"{API}/account/start", json={"setup_code": code, "email": email, "phone": phone}
    )
    assert started.status == 200, await started.text()
    emailed = calls_to(hass.data["test_aioclient_mock"], "automations_send_app_code")[-1]
    assert emailed["purpose"] == "create" and emailed["send_to"] == email
    verified = await client.post(
        f"{API}/account/verify",
        json={"challenge": (await started.json())["challenge"], "code": emailed["code"]},
    )
    assert verified.status == 200, await verified.text()
    return (await verified.json())["ticket"]


async def first_phone(hass, client, phone="Tatty's phone", email=EMAIL, password=PASSWORD):
    """Set the account up as the first phone does. Returns what the phone is given.

    A house with a website proves the email with an emailed code first; one
    with none makes the account at once.
    """
    setup = await admin(hass, "app_setup_code")
    body = {"setup_code": setup["code"], "email": email, "password": password, "phone": phone}
    checked = await client.post(f"{API}/account/check", json={"setup_code": setup["code"]})
    assert checked.status == 200, await checked.text()
    if (await checked.json())["email_code"]:
        body["ticket"] = await prove(hass, client, setup["code"], email, phone)
    answer = await client.post(f"{API}/account", json=body)
    assert answer.status == 200, await answer.text()
    return await answer.json()


async def later_phone(hass, client, aioclient_mock, phone="Mommy's phone", password=PASSWORD):
    """Sign a later phone in, with the code the house asked the website to email."""
    started = await client.post(
        f"{API}/sign_in", json={"email": EMAIL, "password": password, "phone": phone}
    )
    assert started.status == 200, await started.text()
    code = calls_to(aioclient_mock, "automations_send_app_code")[-1]["code"]
    answer = await client.post(
        f"{API}/sign_in/code", json={"challenge": (await started.json())["challenge"], "code": code}
    )
    assert answer.status == 200, await answer.text()
    return await answer.json()


async def gets_in(client, tokens) -> bool:
    """Whether Home Assistant takes the phone's token."""
    answer = await client.get(
        "/api/", headers={"Authorization": f"Bearer {tokens['access_token']}"}
    )
    return answer.status == 200


# --- which house this is -------------------------------------------------------


async def test_anyone_is_told_which_house_this_is_and_nothing_more(paired, hass_client_no_auth):
    client = await hass_client_no_auth()
    answer = await client.get(f"{API}/hello")
    assert answer.status == 200
    said = await answer.json()
    assert said == {
        "house_id": HOUSE_ID,
        "name": "Test house",
        "version": said["version"],
        "account": False,
    }
    assert said["version"].count(".") == 2


async def test_a_house_with_no_website_still_has_a_name_of_its_own(unpaired, hass_client_no_auth):
    client = await hass_client_no_auth()
    said = await (await client.get(f"{API}/hello")).json()
    assert len(said["house_id"]) == 32
    # It is the same each time it is asked.
    assert (await (await client.get(f"{API}/hello")).json())["house_id"] == said["house_id"]


# --- the first phone -------------------------------------------------------------


async def test_the_first_phone_makes_the_account_and_is_signed_in(paired, hass_client_no_auth):
    hass = paired.hass
    client = await hass_client_no_auth()
    tokens = await first_phone(hass, client)
    assert tokens["client_id"] == APP_CLIENT_ID
    assert tokens["house_id"] == HOUSE_ID and tokens["name"] == "Test house"
    assert await gets_in(client, tokens)
    assert (await (await client.get(f"{API}/hello")).json())["account"] is True

    status = await admin(hass, "app_status")
    assert status["account"] is True and status["email"] == EMAIL
    assert [phone["name"] for phone in status["phones"]] == ["Tatty's phone"]
    assert status["phones"][0]["id"] == tokens["phone"]


async def test_the_apps_user_is_no_administrator_and_has_no_password_in_home_assistant(
    paired, hass_client_no_auth
):
    hass = paired.hass
    await first_phone(hass, await hass_client_no_auth())
    users = (await app_users(hass))
    assert len(users) == 1
    user = users[0]
    assert user.is_active and not user.is_admin and not user.is_owner
    assert not user.system_generated
    # Nothing Home Assistant's own login page could check.
    assert user.credentials == []


async def test_a_home_assistant_with_no_owner_yet_makes_no_account(house, hass_client_no_auth):
    """Else the app's user would be the first user, and Home Assistant makes that one the owner."""
    await _restart(house, {}, owner=False)
    hass = house.hass
    client = await hass_client_no_auth()
    setup = await admin(hass, "app_setup_code")
    answer = await client.post(
        f"{API}/account",
        json={"setup_code": setup["code"], "email": EMAIL, "password": PASSWORD, "phone": "x"},
    )
    assert answer.status == 503 and (await answer.json())["code"] == "not_ready"
    assert (await app_users(hass)) == []
    assert (await admin(hass, "app_status"))["account"] is False


async def test_the_password_is_not_kept_as_it_was_typed(paired, hass_client_no_auth, hass_storage):
    hass = paired.hass
    await first_phone(hass, await hass_client_no_auth())
    await hass.async_block_till_done()
    kept = hass_storage[f"{DOMAIN}.app"]["data"]
    assert kept["people"][0]["email"] == EMAIL
    assert PASSWORD not in str(kept)


async def test_the_set_up_code_holds_where_the_house_is(paired):
    setup = await admin(paired.hass, "app_setup_code")
    assert len(setup["code"]) == 11 and setup["code"][5] == "-"
    link = urlsplit(setup["link"])
    held = parse_qs(link.query)
    assert (link.scheme, link.netloc) == ("rytonhome", "setup")
    assert held["c"] == [setup["code"].replace("-", "")]
    assert held["h"] == [HOUSE_ID] and held["n"] == ["Test house"]
    assert setup["minutes"] == 15 and setup["replaces"] is False


async def test_a_wrong_set_up_code_makes_no_account(paired, hass_client_no_auth):
    hass = paired.hass
    client = await hass_client_no_auth()
    await admin(hass, "app_setup_code")
    answer = await client.post(f"{API}/account/check", json={"setup_code": "WRONG-WRONG"})
    assert answer.status == 403
    assert (await answer.json())["code"] == "bad_code"
    started = await client.post(
        f"{API}/account/start", json={"setup_code": "WRONG-WRONG", "email": EMAIL, "phone": "x"}
    )
    assert started.status == 403
    # Nothing was emailed.
    assert calls_to(hass.data["test_aioclient_mock"], "automations_send_app_code") == []
    assert (await admin(hass, "app_status"))["account"] is False


async def test_with_no_set_up_code_out_no_account_can_be_made(paired, hass_client_no_auth):
    client = await hass_client_no_auth()
    answer = await client.post(f"{API}/account/check", json={"setup_code": "ABCDE-FGHJK"})
    assert answer.status == 403


async def test_a_set_up_code_is_good_for_one_use(paired, hass_client_no_auth):
    hass = paired.hass
    client = await hass_client_no_auth()
    setup = await admin(hass, "app_setup_code")
    first = await prove(hass, client, setup["code"])
    second = await prove(hass, client, setup["code"])
    body = {"setup_code": setup["code"], "password": PASSWORD}
    assert (await client.post(f"{API}/account", json={**body, "ticket": first})).status == 200
    assert (await client.post(f"{API}/account", json={**body, "ticket": second})).status == 403


async def test_a_mistyped_email_or_short_password_does_not_use_the_set_up_code_up(
    paired, hass_client_no_auth
):
    hass = paired.hass
    client = await hass_client_no_auth()
    setup = await admin(hass, "app_setup_code")
    bad_email = await client.post(
        f"{API}/account/start", json={"setup_code": setup["code"], "email": "family", "phone": "One"}
    )
    assert bad_email.status == 400 and (await bad_email.json())["code"] == "bad_email"
    body = {"setup_code": setup["code"], "password": PASSWORD, "ticket": await prove(hass, client, setup["code"])}
    short = await client.post(f"{API}/account", json={**body, "password": "short"})
    assert short.status == 400 and (await short.json())["code"] == "weak_password"
    assert (await client.post(f"{API}/account", json=body)).status == 200


async def test_the_set_up_code_is_checked_first_and_not_used_up(paired, hass_client_no_auth):
    hass = paired.hass
    client = await hass_client_no_auth()
    setup = await admin(hass, "app_setup_code")
    for _ in range(2):
        checked = await client.post(f"{API}/account/check", json={"setup_code": setup["code"]})
        said = await checked.json()
        assert checked.status == 200 and said["ok"] is True
        assert said["name"] == "Test house" and said["replaces"] is False and said["email_code"] is True
    # The code still makes the account.
    await first_phone(hass, client)


async def test_with_a_website_the_email_must_be_proved(paired, hass_client_no_auth):
    hass = paired.hass
    client = await hass_client_no_auth()
    setup = await admin(hass, "app_setup_code")
    unproved = await client.post(
        f"{API}/account",
        json={"setup_code": setup["code"], "email": EMAIL, "password": PASSWORD, "phone": "x"},
    )
    assert unproved.status == 403 and (await unproved.json())["code"] == "email_unproved"
    started = await client.post(
        f"{API}/account/start", json={"setup_code": setup["code"], "email": EMAIL, "phone": "x"}
    )
    wrong = await client.post(
        f"{API}/account/verify", json={"challenge": (await started.json())["challenge"], "code": "000000"}
    )
    assert wrong.status == 403 and (await wrong.json())["code"] == "bad_code"
    assert (await admin(hass, "app_status"))["account"] is False


async def test_what_is_not_a_request_is_refused(paired, hass_client_no_auth):
    client = await hass_client_no_auth()
    assert (await client.post(f"{API}/account", data="not json")).status == 400
    assert (await client.post(f"{API}/sign_in", json=["a", "list"])).status == 400


async def test_starting_over_signs_every_phone_out(paired, hass_client_no_auth):
    hass = paired.hass
    client = await hass_client_no_auth()
    old = await first_phone(hass, client)
    setup = await admin(hass, "app_setup_code")
    assert setup["replaces"] is True
    # Until the new code is used, nothing changes.
    assert await gets_in(client, old)

    new = await first_phone(hass, client, phone="New phone", email="other@example.com")
    assert not await gets_in(client, old)
    assert await gets_in(client, new)
    status = await admin(hass, "app_status")
    assert status["email"] == "other@example.com"
    assert [phone["name"] for phone in status["phones"]] == ["New phone"]
    # Still the one Home Assistant user.
    users = (await app_users(hass))
    assert len(users) == 1


# --- every phone after that --------------------------------------------------------


async def test_a_later_phone_signs_in_with_the_emailed_code(
    paired, hass_client_no_auth, aioclient_mock
):
    hass = paired.hass
    client = await hass_client_no_auth()
    first = await first_phone(hass, client)
    second = await later_phone(hass, client, aioclient_mock)
    assert await gets_in(client, first) and await gets_in(client, second)
    assert second["refresh_token"] != first["refresh_token"]
    status = await admin(hass, "app_status")
    assert [phone["name"] for phone in status["phones"]] == ["Tatty's phone", "Mommy's phone"]

    # The website was asked to email a code for signing in, with the house's key and no password.
    asked = calls_to(aioclient_mock, "automations_send_app_code")[-1]
    assert asked["house_key"] == HOUSE_KEY and asked["purpose"] == "sign_in"
    assert len(asked["code"]) == 6 and PASSWORD not in str(asked)
    # And it was first told whose house this is, and where.
    told = calls_to(aioclient_mock, "automations_put_app_people")[-1]
    assert told["emails"] == [EMAIL] and told["house_key"] == HOUSE_KEY
    assert PASSWORD not in str(told)


async def test_the_password_alone_does_not_sign_a_phone_in(
    paired, hass_client_no_auth, aioclient_mock
):
    hass = paired.hass
    client = await hass_client_no_auth()
    await first_phone(hass, client)
    started = await client.post(
        f"{API}/sign_in", json={"email": EMAIL, "password": PASSWORD, "phone": "x"}
    )
    said = await started.json()
    assert set(said) == {"challenge", "minutes"}
    code = calls_to(aioclient_mock, "automations_send_app_code")[-1]["code"]
    wrong = "000000" if code != "000000" else "111111"
    answer = await client.post(
        f"{API}/sign_in/code", json={"challenge": said["challenge"], "code": wrong}
    )
    assert answer.status == 403 and (await answer.json())["code"] == "bad_code"
    assert len((await admin(hass, "app_status"))["phones"]) == 1


async def test_with_the_code_left_out_the_email_and_password_sign_a_phone_in(
    paired, hass_client_no_auth, aioclient_mock
):
    hass = paired.hass
    client = await hass_client_no_auth()
    await first_phone(hass, client)
    status = await admin(hass, "app_skip_code", {"days": 60})
    assert status["no_code_until"] is not None
    emails = len(calls_to(aioclient_mock, "automations_send_app_code"))

    answer = await client.post(
        f"{API}/sign_in",
        json={"email": EMAIL, "password": PASSWORD, "phone": "A reviewer", "skip_code": True},
    )
    assert answer.status == 200, await answer.text()
    tokens = await answer.json()
    assert "challenge" not in tokens
    assert await gets_in(client, tokens)

    # An app from before this shows its page for the code: whatever is typed signs it in.
    started = await client.post(
        f"{API}/sign_in", json={"email": EMAIL, "password": PASSWORD, "phone": "An older app"}
    )
    said = await started.json()
    assert set(said) == {"challenge", "minutes"}
    older = await client.post(
        f"{API}/sign_in/code", json={"challenge": said["challenge"], "code": "000000"}
    )
    assert older.status == 200, await older.text()
    assert await gets_in(client, await older.json())

    assert len(calls_to(aioclient_mock, "automations_send_app_code")) == emails
    names = [phone["name"] for phone in (await admin(hass, "app_status"))["phones"]]
    assert "A reviewer" in names and "An older app" in names

    # A wrong password is still refused, and a forgotten password still needs the code.
    wrong = await client.post(
        f"{API}/sign_in", json={"email": EMAIL, "password": "a wrong guess", "phone": "x"}
    )
    assert wrong.status == 403
    reset = await client.post(f"{API}/reset", json={"email": EMAIL, "phone": "x"})
    assert set(await reset.json()) == {"challenge", "minutes"}


async def test_the_code_is_asked_for_again_when_the_days_are_over_or_it_is_turned_back(
    paired, hass_client_no_auth
):
    hass = paired.hass
    client = await hass_client_no_auth()
    await first_phone(hass, client)
    body = {"email": EMAIL, "password": PASSWORD, "phone": "x"}

    await admin(hass, "app_skip_code", {"days": 60})
    # The days are over.
    hass.data[DATA_APP]._kept["no_code_until"] = 1.0
    assert (await admin(hass, "app_status"))["no_code_until"] is None
    assert set(await (await client.post(f"{API}/sign_in", json=body)).json()) == {
        "challenge",
        "minutes",
    }

    await admin(hass, "app_skip_code", {"days": 60})
    status = await admin(hass, "app_skip_code", {"days": 0})
    assert status["no_code_until"] is None
    body = {**body, "skip_code": True}
    assert set(await (await client.post(f"{API}/sign_in", json=body)).json()) == {
        "challenge",
        "minutes",
    }


async def test_a_new_account_asks_for_the_code_whatever_the_one_before_did(
    paired, hass_client_no_auth
):
    hass = paired.hass
    client = await hass_client_no_auth()
    await first_phone(hass, client)
    await admin(hass, "app_skip_code", {"days": 60})
    await first_phone(hass, client, phone="Starting over")
    assert (await admin(hass, "app_status"))["no_code_until"] is None


async def test_a_house_with_no_account_cannot_leave_the_code_out(paired):
    with pytest.raises(ServiceValidationError):
        await admin(paired.hass, "app_skip_code", {"days": 60})


async def test_a_wrong_email_and_a_wrong_password_are_answered_alike(
    paired, hass_client_no_auth, aioclient_mock
):
    hass = paired.hass
    client = await hass_client_no_auth()
    await first_phone(hass, client)
    wrong_password = await client.post(
        f"{API}/sign_in", json={"email": EMAIL, "password": "not the password", "phone": "x"}
    )
    wrong_email = await client.post(
        f"{API}/sign_in", json={"email": "stranger@example.com", "password": PASSWORD, "phone": "x"}
    )
    assert wrong_password.status == wrong_email.status == 403
    assert await wrong_password.json() == await wrong_email.json()
    # No sign-in code was emailed (only the one that proved the email when the account was made).
    sent = calls_to(aioclient_mock, "automations_send_app_code")
    assert [call for call in sent if call["purpose"] != "create"] == []


async def test_a_house_with_no_account_refuses_every_sign_in(paired, hass_client_no_auth):
    client = await hass_client_no_auth()
    answer = await client.post(
        f"{API}/sign_in", json={"email": EMAIL, "password": PASSWORD, "phone": "x"}
    )
    assert answer.status == 403 and (await answer.json())["code"] == "wrong"


async def test_wrong_passwords_lock_signing_in_but_not_the_phones_signed_in(
    paired, hass_client_no_auth
):
    hass = paired.hass
    client = await hass_client_no_auth()
    first = await first_phone(hass, client)
    for _ in range(WRONG_PASSWORDS):
        answer = await client.post(
            f"{API}/sign_in", json={"email": EMAIL, "password": "a wrong guess", "phone": "x"}
        )
        assert answer.status == 403
    locked = await client.post(
        f"{API}/sign_in", json={"email": EMAIL, "password": PASSWORD, "phone": "x"}
    )
    assert locked.status == 429
    said = await locked.json()
    assert said["code"] == "locked" and said["retry_after"] > 0
    assert await gets_in(client, first)


async def test_when_the_email_cannot_be_sent_the_phone_is_told(
    paired, hass_client_no_auth, aioclient_mock
):
    hass = paired.hass
    client = await hass_client_no_auth()
    await first_phone(hass, client)
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{RPC}/automations_put_app_account", status=204)
    aioclient_mock.post(
        f"{RPC}/automations_send_app_code", status=400, json={"message": "email is not set up"}
    )
    answer = await client.post(
        f"{API}/sign_in", json={"email": EMAIL, "password": PASSWORD, "phone": "x"}
    )
    assert answer.status == 503 and (await answer.json())["code"] == "no_email"


async def test_a_house_with_no_website_has_its_first_phone_but_no_later_one(
    unpaired, hass_client_no_auth
):
    hass = unpaired.hass
    client = await hass_client_no_auth()
    first = await first_phone(hass, client)
    assert await gets_in(client, first)
    answer = await client.post(
        f"{API}/sign_in", json={"email": EMAIL, "password": PASSWORD, "phone": "x"}
    )
    assert answer.status == 503 and (await answer.json())["code"] == "no_email"


# --- a forgotten password ----------------------------------------------------------


async def test_a_forgotten_password_is_reset_with_an_emailed_code(
    paired, hass_client_no_auth, aioclient_mock
):
    hass = paired.hass
    client = await hass_client_no_auth()
    await first_phone(hass, client)
    started = await client.post(f"{API}/reset", json={"email": EMAIL, "phone": "Zeidy's phone"})
    assert started.status == 200
    asked = calls_to(aioclient_mock, "automations_send_app_code")[-1]
    assert asked["purpose"] == "reset"
    answer = await client.post(
        f"{API}/reset/code",
        json={
            "challenge": (await started.json())["challenge"],
            "code": asked["code"],
            "password": "a brand new password",
        },
    )
    assert answer.status == 200
    assert await gets_in(client, await answer.json())

    old = await client.post(
        f"{API}/sign_in", json={"email": EMAIL, "password": PASSWORD, "phone": "x"}
    )
    assert old.status == 403
    await later_phone(hass, client, aioclient_mock, password="a brand new password")
    names = [phone["name"] for phone in (await admin(hass, "app_status"))["phones"]]
    assert names == ["Tatty's phone", "Zeidy's phone", "Mommy's phone"]


async def test_a_new_password_chosen_at_another_home_is_passed_along(
    paired, hass_client_no_auth, aioclient_mock
):
    """With the proof a new password leaves, this home takes it and signs the phone in."""
    hass = paired.hass
    client = await hass_client_no_auth()
    await first_phone(hass, client)
    passed = {"email": EMAIL, "password": "a brand new password", "phone": "Zeidy's phone"}
    # A proof the website does not hold: refused, and the password stays.
    refused = await client.post(f"{API}/reset/proof", json={**passed, "proof": "reset-" + "a" * 64})
    assert refused.status == 403 and (await refused.json())["code"] == "no_proof"
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{RPC}/automations_check_email_proof", json=True)
    # A proof that signing in left, not a new password: refused though the website holds it.
    other = await client.post(f"{API}/reset/proof", json={**passed, "proof": "a" * 64})
    assert other.status == 403 and (await other.json())["code"] == "no_proof"
    answer = await client.post(f"{API}/reset/proof", json={**passed, "proof": "reset-" + "a" * 64})
    assert answer.status == 200
    assert await gets_in(client, await answer.json())


async def test_the_second_wrong_password_emails_the_person(paired, hass_client_no_auth, aioclient_mock):
    hass = paired.hass
    client = await hass_client_no_auth()
    await first_phone(hass, client)
    wrong = {"email": EMAIL, "password": "a wrong guess", "phone": "x"}
    assert (await client.post(f"{API}/sign_in", json=wrong)).status == 403
    assert [c for c in calls_to(aioclient_mock, "automations_send_app_code") if c["purpose"] == "warning"] == []
    assert (await client.post(f"{API}/sign_in", json=wrong)).status == 403
    await hass.async_block_till_done()
    warned = [c for c in calls_to(aioclient_mock, "automations_send_app_code") if c["purpose"] == "warning"]
    assert len(warned) == 1 and warned[0]["send_to"] == EMAIL and warned[0]["code"] is None
    # Not locked: the right password is still taken.
    right = await client.post(f"{API}/sign_in", json={"email": EMAIL, "password": PASSWORD, "phone": "x"})
    assert right.status == 200


async def test_a_reset_for_an_email_with_no_account_sends_nothing_and_says_the_same(
    paired, hass_client_no_auth, aioclient_mock
):
    hass = paired.hass
    client = await hass_client_no_auth()
    await first_phone(hass, client)
    known = await client.post(f"{API}/reset", json={"email": EMAIL, "phone": "x"})
    sent = len(calls_to(aioclient_mock, "automations_send_app_code"))
    stranger = await client.post(f"{API}/reset", json={"email": "stranger@example.com", "phone": "x"})
    assert known.status == stranger.status == 200
    assert set(await known.json()) == set(await stranger.json()) == {"challenge", "minutes"}
    assert len(calls_to(aioclient_mock, "automations_send_app_code")) == sent
    answer = await client.post(
        f"{API}/reset/code",
        json={
            "challenge": (await stranger.json())["challenge"],
            "code": "123456",
            "password": "a brand new password",
        },
    )
    assert answer.status == 403


async def test_a_sign_in_code_does_not_reset_the_password(
    paired, hass_client_no_auth, aioclient_mock
):
    hass = paired.hass
    client = await hass_client_no_auth()
    await first_phone(hass, client)
    started = await client.post(
        f"{API}/sign_in", json={"email": EMAIL, "password": PASSWORD, "phone": "x"}
    )
    code = calls_to(aioclient_mock, "automations_send_app_code")[-1]["code"]
    answer = await client.post(
        f"{API}/reset/code",
        json={
            "challenge": (await started.json())["challenge"],
            "code": code,
            "password": "a brand new password",
        },
    )
    assert answer.status == 403


# --- a signed-in phone ---------------------------------------------------------------


async def test_a_phone_renews_its_token_the_way_home_assistant_expects(
    paired, hass_client_no_auth
):
    hass = paired.hass
    client = await hass_client_no_auth()
    tokens = await first_phone(hass, client)
    answer = await client.post(
        "/auth/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": tokens["refresh_token"],
            "client_id": tokens["client_id"],
        },
    )
    assert answer.status == 200, await answer.text()
    renewed = await answer.json()
    assert await gets_in(client, renewed)


async def test_a_signed_in_phone_reads_the_version_and_both_addresses(
    paired, hass_client_no_auth, hass_ws_client
):
    hass = paired.hass
    schedule = make_schedule()
    schedule["settings"]["outside_address"] = "https://test-house.example.com/"
    paired.write_schedule(schedule)
    await paired.reload_schedule()
    tokens = await first_phone(hass, await hass_client_no_auth())
    assert tokens["outside"] == "https://test-house.example.com"

    socket = await hass_ws_client(hass, tokens["access_token"])
    await socket.send_json({"id": 1, "type": f"{DOMAIN}/app/info"})
    said = (await socket.receive_json())["result"]
    assert said["house_id"] == HOUSE_ID and said["name"] == "Test house"
    assert said["outside"] == "https://test-house.example.com"
    assert said["version"].count(".") == 2
    assert said["home"] is None or said["home"].startswith("http")

    # The same connection reads the client's view, as any user of the house can.
    await socket.send_json({"id": 2, "type": f"{DOMAIN}/view"})
    assert (await socket.receive_json())["result"]["ready"] is True


async def test_the_website_is_told_the_email_and_addresses_and_again_when_they_change(
    paired, hass_client_no_auth, aioclient_mock
):
    hass = paired.hass
    await first_phone(hass, await hass_client_no_auth())
    await hass.async_block_till_done()
    told = calls_to(aioclient_mock, "automations_put_app_people")
    assert len(told) == 1
    assert told[0]["emails"] == [EMAIL] and told[0]["outside_address"] is None

    # Nothing changed: the next sync says nothing more.
    await hass.services.async_call(DOMAIN, "sync_now", {}, blocking=True)
    assert len(calls_to(aioclient_mock, "automations_put_app_people")) == 1

    schedule = make_schedule()
    schedule["settings"]["outside_address"] = "https://test-house.example.com"
    paired.write_schedule(schedule)
    await paired.reload_schedule()
    await hass.services.async_call(DOMAIN, "sync_now", {}, blocking=True)
    told = calls_to(aioclient_mock, "automations_put_app_people")
    assert len(told) == 2
    assert told[1]["outside_address"] == "https://test-house.example.com"


async def test_a_house_with_no_account_tells_the_website_nothing_of_one(paired, aioclient_mock):
    await paired.hass.services.async_call(DOMAIN, "sync_now", {}, blocking=True)
    assert calls_to(aioclient_mock, "automations_put_app_account") == []
    assert calls_to(aioclient_mock, "automations_put_app_people") == []


# --- separate logins for each person (Nosson, 13 December 2026) ------------------------


async def test_the_one_account_from_before_becomes_the_owner_and_its_phones_stay_in(
    paired, hass_client_no_auth
):
    hass = paired.hass
    client = await hass_client_no_auth()
    first = await first_phone(hass, client)
    await hass.async_block_till_done()
    account = hass.data[DATA_APP]
    owner = account._kept["people"][0]
    # As a house before 0.52.0 kept it.
    account._kept = {
        "local_id": account._kept["local_id"],
        "email": owner["email"],
        "password": owner["password"],
        "user_id": owner["user_id"],
        "made": owner["made"],
    }
    await account._store.async_save(account._kept)
    await account.async_load()
    assert [(one["email"], one["role"]) for one in account._kept["people"]] == [(EMAIL, "owner")]
    assert "email" not in account._kept
    assert await gets_in(client, first)
    answer = await client.post(f"{API}/sign_in", json={"email": EMAIL, "password": PASSWORD, "phone": "x"})
    assert answer.status == 200 and "challenge" in await answer.json()


async def join(hass, client, email, password="another long password", phone="Her phone"):
    """An invited person joins from their phone, with the code the house had emailed."""
    started = await client.post(f"{API}/join", json={"email": email, "phone": phone})
    assert started.status == 200, await started.text()
    emailed = calls_to(hass.data["test_aioclient_mock"], "automations_send_app_code")[-1]
    assert emailed["purpose"] == "join" and emailed["send_to"] == email
    answer = await client.post(
        f"{API}/join/code",
        json={"challenge": (await started.json())["challenge"], "code": emailed["code"], "password": password},
    )
    assert answer.status == 200, await answer.text()
    joined = await answer.json()
    # Joining proves the email, as the code of signing in does: a proof is left for the person's other homes.
    left = calls_to(hass.data["test_aioclient_mock"], "automations_put_email_proof")[-1]
    assert left["email"] == email and left["proof"] == joined["proof"]
    return joined


async def test_an_owner_adds_a_person_who_joins_with_their_own_login(
    paired, hass_client_no_auth, hass_ws_client, aioclient_mock
):
    hass = paired.hass
    client = await hass_client_no_auth()
    first = await first_phone(hass, client)
    socket = await hass_ws_client(hass, first["access_token"])
    await socket.send_json(
        {"id": 1, "type": f"{DOMAIN}/app/add_person", "email": "Sister@Example.com", "role": "member"}
    )
    added = (await socket.receive_json())["result"]
    assert added["email"] == "sister@example.com" and added["invited"] is True and added["emailed"] is True
    invite = calls_to(aioclient_mock, "automations_send_app_code")[-1]
    assert invite["purpose"] == "invite" and invite["send_to"] == "sister@example.com"
    assert calls_to(aioclient_mock, "automations_put_app_people")[-1]["emails"] == [
        EMAIL,
        "sister@example.com",
    ]
    # Not yet joined: no password signs in with that email.
    refused = await client.post(
        f"{API}/sign_in", json={"email": "sister@example.com", "password": "x" * 10, "phone": "x"}
    )
    assert refused.status == 403

    joined = await join(hass, client, "sister@example.com")
    assert joined["email"] == "sister@example.com" and joined["role"] == "member"
    users = await app_users(hass)
    assert len(users) == 2 and not any(user.is_admin for user in users)

    # A member cannot manage people.
    member = await hass_ws_client(hass, joined["access_token"])
    await member.send_json({"id": 1, "type": f"{DOMAIN}/app/people"})
    answer = await member.receive_json()
    assert answer["success"] is False and answer["error"]["code"] == "not_owner"
    await socket.send_json({"id": 2, "type": f"{DOMAIN}/app/people"})
    listed = (await socket.receive_json())["result"]["people"]
    assert [(one["email"], one["role"], one["invited"]) for one in listed] == [
        (EMAIL, "owner", False),
        ("sister@example.com", "member", False),
    ]
    # Only an owner reaches the house's Siri bridge from the app (Nosson, 23 December 2026).
    await member.send_json({"id": 2, "type": f"{DOMAIN}/app/siri"})
    answer = await member.receive_json()
    assert answer["success"] is False and answer["error"]["code"] == "not_owner"
    await socket.send_json({"id": 3, "type": f"{DOMAIN}/app/siri"})
    answer = await socket.receive_json()
    # Off until it is turned on; a test's house that did not set the bridge up says so.
    assert (answer["success"] and answer["result"]["on"] is False) or answer["error"]["code"] == "not_ready"
    # Each signs in with their own password; the owner's does not open her login.
    wrong = await client.post(
        f"{API}/sign_in", json={"email": "sister@example.com", "password": PASSWORD, "phone": "x"}
    )
    assert wrong.status == 403

    # She deletes her own login: the owner and his phones stay.
    await member.send_json(
        {"id": 3, "type": f"{DOMAIN}/app/delete_account", "password": "another long password"}
    )
    assert (await member.receive_json())["result"] == {"deleted": True, "everyone": False}
    await member.close()
    await socket.close()
    await paired.move_to(dt_util.now() + timedelta(seconds=2))
    status = await admin(hass, "app_status")
    assert [one["email"] for one in status["people"]] == [EMAIL]
    assert await gets_in(client, first)
    assert not await gets_in(client, joined)


async def test_the_last_owner_leaving_deletes_every_login_of_the_home(
    paired, hass_client_no_auth, hass_ws_client
):
    hass = paired.hass
    client = await hass_client_no_auth()
    first = await first_phone(hass, client)
    await admin(hass, "app_add_person", {"email": "member@example.com", "role": "member"})
    joined = await join(hass, client, "member@example.com")
    await admin(hass, "app_add_person", {"email": "later@example.com", "role": "member"})
    socket = await hass_ws_client(hass, first["access_token"])
    await socket.send_json({"id": 1, "type": f"{DOMAIN}/app/delete_account", "password": PASSWORD})
    assert (await socket.receive_json())["result"] == {"deleted": True, "everyone": True}
    await socket.close()
    await paired.move_to(dt_util.now() + timedelta(seconds=2))
    status = await admin(hass, "app_status")
    assert status["account"] is False and status["people"] == []
    assert not await gets_in(client, first)
    assert not await gets_in(client, joined)
    assert await app_users(hass) == []


async def test_with_another_owner_only_the_leaving_owners_login_goes(
    paired, hass_client_no_auth, hass_ws_client
):
    hass = paired.hass
    client = await hass_client_no_auth()
    first = await first_phone(hass, client)
    await admin(hass, "app_add_person", {"email": "member@example.com", "role": "member"})
    joined = await join(hass, client, "member@example.com")
    socket = await hass_ws_client(hass, first["access_token"])
    owner_id = (await admin(hass, "app_status"))["people"][0]["id"]
    await socket.send_json({"id": 2, "type": f"{DOMAIN}/app/set_role", "person": owner_id, "role": "member"})
    answer = await socket.receive_json()
    assert answer["success"] is False and answer["error"]["code"] == "last_owner"
    # Made an owner, she can; then he can leave.
    member_id = (await admin(hass, "app_status"))["people"][1]["id"]
    await socket.send_json({"id": 3, "type": f"{DOMAIN}/app/set_role", "person": member_id, "role": "owner"})
    assert (await socket.receive_json())["success"] is True
    await socket.send_json({"id": 4, "type": f"{DOMAIN}/app/delete_account", "password": PASSWORD})
    assert (await socket.receive_json())["result"] == {"deleted": True, "everyone": False}
    await socket.close()
    await paired.move_to(dt_util.now() + timedelta(seconds=2))
    status = await admin(hass, "app_status")
    assert [(one["email"], one["role"]) for one in status["people"]] == [("member@example.com", "owner")]
    assert await gets_in(client, joined)


async def test_a_kiosk_has_no_account_pages_and_the_administrator_removes_people(
    paired, hass_client_no_auth, hass_ws_client
):
    hass = paired.hass
    client = await hass_client_no_auth()
    await first_phone(hass, client)
    await admin(hass, "app_add_person", {"email": "kiosk@example.com", "role": "kiosk"})
    kiosk = await join(hass, client, "kiosk@example.com", phone="Wall iPad")
    assert kiosk["role"] == "kiosk"
    socket = await hass_ws_client(hass, kiosk["access_token"])
    for number, kind in ((1, "check_password"), (2, "set_password"), (3, "delete_account")):
        await socket.send_json(
            {"id": number, "type": f"{DOMAIN}/app/{kind}", "password": "another long password"}
        )
        answer = await socket.receive_json()
        assert answer["success"] is False and answer["error"]["code"] == "not_owner"
    await socket.close()
    kiosk_id = (await admin(hass, "app_status"))["people"][1]["id"]
    status = await admin(hass, "app_remove_person", {"person": kiosk_id})
    assert [one["email"] for one in status["people"]] == [EMAIL]
    assert not await gets_in(client, kiosk)
    assert len(await app_users(hass)) == 1


async def test_joining_with_an_email_not_invited_sends_nothing(paired, hass_client_no_auth, aioclient_mock):
    hass = paired.hass
    client = await hass_client_no_auth()
    await first_phone(hass, client)
    sent = len(calls_to(aioclient_mock, "automations_send_app_code"))
    answer = await client.post(f"{API}/join", json={"email": "stranger@example.com", "phone": "x"})
    assert answer.status == 404 and (await answer.json())["code"] == "not_invited"
    # Nor for someone who has joined already.
    answer = await client.post(f"{API}/join", json={"email": EMAIL, "phone": "x"})
    assert answer.status == 404
    assert len(calls_to(aioclient_mock, "automations_send_app_code")) == sent


async def test_a_proved_email_that_was_added_and_has_not_joined_is_told_so(
    paired, hass_client_no_auth, aioclient_mock
):
    """The app linking a person's homes then knows this home is not one to sign in to yet."""
    hass = paired.hass
    client = await hass_client_no_auth()
    await first_phone(hass, client)
    await admin(hass, "app_add_person", {"email": "new@example.com", "role": "member"})
    body = {"email": "new@example.com", "password": "whatever it is", "phone": "x", "skip_code": True}
    # With no proof it is a wrong email or password, as for anyone.
    assert (await client.post(f"{API}/sign_in", json=body)).status == 403
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{RPC}/automations_check_email_proof", json=True)
    answer = await client.post(f"{API}/sign_in", json={**body, "proof": "a proof", "proof_only": True})
    assert answer.status == 404 and (await answer.json())["code"] == "not_joined"


# --- the administrator ---------------------------------------------------------------


async def test_one_phone_is_signed_out_and_the_others_stay(
    paired, hass_client_no_auth, aioclient_mock
):
    hass = paired.hass
    client = await hass_client_no_auth()
    first = await first_phone(hass, client)
    second = await later_phone(hass, client, aioclient_mock)
    answer = await admin(hass, "app_sign_out_phone", {"phone": first["phone"]})
    assert answer == {"signed_out": True}
    assert not await gets_in(client, first)
    assert await gets_in(client, second)
    assert (await admin(hass, "app_sign_out_phone", {"phone": first["phone"]})) == {
        "signed_out": False
    }


async def test_removing_the_account_signs_every_phone_out_and_tells_the_website(
    paired, hass_client_no_auth, aioclient_mock
):
    hass = paired.hass
    client = await hass_client_no_auth()
    first = await first_phone(hass, client)
    await hass.async_block_till_done()
    await admin(hass, "app_remove_account")
    assert not await gets_in(client, first)
    status = await admin(hass, "app_status")
    assert status["account"] is False and status["email"] is None and status["phones"] == []
    assert (await app_users(hass)) == []
    assert calls_to(aioclient_mock, "automations_put_app_people")[-1]["emails"] == []
    answer = await client.post(
        f"{API}/sign_in", json={"email": EMAIL, "password": PASSWORD, "phone": "x"}
    )
    assert answer.status == 403


async def test_a_phone_deletes_the_account_with_its_password(
    paired, hass_client_no_auth, hass_ws_client, aioclient_mock
):
    hass = paired.hass
    client = await hass_client_no_auth()
    first = await first_phone(hass, client)
    await hass.async_block_till_done()
    socket = await hass_ws_client(hass, first["access_token"])

    # A wrong password deletes nothing.
    await socket.send_json({"id": 1, "type": f"{DOMAIN}/app/delete_account", "password": "not it"})
    answer = await socket.receive_json()
    assert answer["success"] is False and answer["error"]["code"] == "wrong"
    assert (await admin(hass, "app_status"))["account"] is True

    await socket.send_json({"id": 2, "type": f"{DOMAIN}/app/delete_account", "password": PASSWORD})
    assert (await socket.receive_json())["result"] == {"deleted": True, "everyone": True}
    await socket.close()
    # It is removed a moment after the phone has its answer.
    assert (await admin(hass, "app_status"))["account"] is True
    await paired.move_to(dt_util.now() + timedelta(seconds=2))
    status = await admin(hass, "app_status")
    assert status["account"] is False and status["email"] is None
    assert (await app_users(hass)) == []
    assert calls_to(aioclient_mock, "automations_put_app_people")[-1]["emails"] == []
    assert not await gets_in(client, first)


async def test_a_signed_in_phone_has_its_home_vouch_for_it(paired, hass_client_no_auth, hass_ws_client, aioclient_mock):
    """The home leaves the email's proof for a phone that gives the right password, and for no other."""
    hass = paired.hass
    client = await hass_client_no_auth()
    first = await first_phone(hass, client)
    socket = await hass_ws_client(hass, first["access_token"])
    before = len(calls_to(aioclient_mock, "automations_put_email_proof"))

    await socket.send_json({"id": 1, "type": f"{DOMAIN}/app/vouch", "password": "not it"})
    answer = await socket.receive_json()
    assert answer["success"] is False and answer["error"]["code"] == "wrong"
    assert len(calls_to(aioclient_mock, "automations_put_email_proof")) == before

    await socket.send_json({"id": 2, "type": f"{DOMAIN}/app/vouch", "password": PASSWORD})
    proof = (await socket.receive_json())["result"]["proof"]
    left = calls_to(aioclient_mock, "automations_put_email_proof")[-1]
    assert left["email"] == EMAIL and left["proof"] == proof and len(proof) >= 32


async def test_a_phone_checks_and_sets_the_password(paired, hass_client_no_auth, hass_ws_client):
    hass = paired.hass
    client = await hass_client_no_auth()
    first = await first_phone(hass, client)
    socket = await hass_ws_client(hass, first["access_token"])
    # The phone is told the account's email, to link other homes by it.
    await socket.send_json({"id": 1, "type": f"{DOMAIN}/app/info"})
    assert (await socket.receive_json())["result"]["email"] == EMAIL

    await socket.send_json({"id": 2, "type": f"{DOMAIN}/app/check_password", "password": "not it"})
    answer = await socket.receive_json()
    assert answer["success"] is False and answer["error"]["code"] == "wrong"
    await socket.send_json({"id": 3, "type": f"{DOMAIN}/app/check_password", "password": PASSWORD})
    assert (await socket.receive_json())["result"] == {"ok": True}

    await socket.send_json({"id": 4, "type": f"{DOMAIN}/app/set_password", "password": "short"})
    answer = await socket.receive_json()
    assert answer["success"] is False and answer["error"]["code"] == "weak_password"
    await socket.send_json({"id": 5, "type": f"{DOMAIN}/app/set_password", "password": "a new password"})
    stamp = (await socket.receive_json())["result"]["password_at"]
    assert isinstance(stamp, int)
    # A change a phone kept for later is refused where the password was set again since.
    await socket.send_json({"id": 6, "type": f"{DOMAIN}/app/info"})
    assert (await socket.receive_json())["result"]["password_at"] == stamp
    await socket.send_json(
        {"id": 7, "type": f"{DOMAIN}/app/set_password", "password": "a stale password", "if_at": stamp - 100}
    )
    answer = await socket.receive_json()
    assert answer["success"] is False and answer["error"]["code"] == "changed"
    await socket.send_json(
        {"id": 8, "type": f"{DOMAIN}/app/set_password", "password": "a new password", "if_at": stamp}
    )
    assert (await socket.receive_json())["result"]["ok"] is True
    await socket.close()
    # The phone stays signed in, and the new password is the one that works.
    assert await gets_in(client, first)
    old = await client.post(f"{API}/sign_in", json={"email": EMAIL, "password": PASSWORD, "phone": "x"})
    assert old.status == 403
    new = await client.post(f"{API}/sign_in", json={"email": EMAIL, "password": "a new password", "phone": "x"})
    assert new.status == 200


async def test_one_emailed_code_signs_a_new_phone_in_to_every_home_of_the_login(
    paired, hass_client_no_auth, aioclient_mock
):
    hass = paired.hass
    client = await hass_client_no_auth()
    await first_phone(hass, client)
    # The code is typed back at one home, which leaves a proof on the website.
    signed_in = await later_phone(hass, client, aioclient_mock)
    proof = signed_in["proof"]
    left = calls_to(aioclient_mock, "automations_put_email_proof")[-1]
    assert left["email"] == EMAIL and left["proof"] == proof

    # Another home of the login (this one again, standing in for it): with a
    # proof the website does not hold, a code is emailed as always.
    emails = len(calls_to(aioclient_mock, "automations_send_app_code"))
    asked = await client.post(
        f"{API}/sign_in",
        json={"email": EMAIL, "password": PASSWORD, "phone": "x", "skip_code": True, "proof": "made up"},
    )
    assert "challenge" in await asked.json()
    assert len(calls_to(aioclient_mock, "automations_send_app_code")) == emails + 1

    # With the website holding it, the password alone signs the phone in.
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{RPC}/automations_check_email_proof", json=True)
    answer = await client.post(
        f"{API}/sign_in",
        json={"email": EMAIL, "password": PASSWORD, "phone": "x", "skip_code": True, "proof": proof},
    )
    tokens = await answer.json()
    assert answer.status == 200 and "refresh_token" in tokens
    assert calls_to(aioclient_mock, "automations_send_app_code") == []
    # A proof that does not hold, from an app signing in to the login's other
    # homes by itself, emails nothing.
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{RPC}/automations_check_email_proof", json=False)
    refused = await client.post(
        f"{API}/sign_in",
        json={
            "email": EMAIL,
            "password": PASSWORD,
            "phone": "x",
            "skip_code": True,
            "proof": "made up",
            "proof_only": True,
        },
    )
    assert refused.status == 403 and (await refused.json())["code"] == "no_proof"
    assert calls_to(aioclient_mock, "automations_send_app_code") == []
    aioclient_mock.post(f"{RPC}/automations_check_email_proof", json=True)
    # A wrong password is refused, proof or not.
    wrong = await client.post(
        f"{API}/sign_in",
        json={"email": EMAIL, "password": "not it", "phone": "x", "skip_code": True, "proof": proof},
    )
    assert wrong.status == 403


async def test_only_a_phone_of_the_account_can_delete_it(paired, hass_client_no_auth, hass_ws_client):
    hass = paired.hass
    await first_phone(hass, await hass_client_no_auth())
    # The house's administrator, in Home Assistant, is not a phone of the account.
    socket = await hass_ws_client(hass)
    await socket.send_json({"id": 1, "type": f"{DOMAIN}/app/delete_account", "password": PASSWORD})
    answer = await socket.receive_json()
    assert answer["success"] is False and answer["error"]["code"] == "not_yours"
    await socket.close()
    assert (await admin(hass, "app_status"))["account"] is True


async def test_only_an_administrator_sets_the_account_up(paired, hass_client_no_auth):
    hass = paired.hass
    await first_phone(hass, await hass_client_no_auth())
    app_user = (await app_users(hass))[0]
    child = await hass.auth.async_create_user("A child", group_ids=["system-users"])
    for user in (app_user, child):
        for service, data in (
            ("app_status", {}),
            ("app_setup_code", {}),
            ("app_sign_out_phone", {"phone": "x"}),
            ("app_remove_account", {}),
            ("app_remove_link", {"link": "x"}),
            ("app_skip_code", {"days": 60}),
        ):
            with pytest.raises(Unauthorized):
                await hass.services.async_call(
                    DOMAIN,
                    service,
                    data,
                    blocking=True,
                    return_response=service in ("app_status", "app_setup_code"),
                    context=Context(user_id=user.id),
                )
    assert (await admin(hass, "app_status"))["account"] is True


async def test_removing_the_integration_removes_the_account_and_its_user(
    paired, hass_client_no_auth, hass_storage
):
    hass = paired.hass
    await first_phone(hass, await hass_client_no_auth())
    await hass.config_entries.async_remove(paired.entry.entry_id)
    await hass.async_block_till_done()
    assert (await app_users(hass)) == []
    assert f"{DOMAIN}.app" not in hass_storage


async def test_a_phone_that_signs_in_again_leaves_no_old_entry(paired, hass_client_no_auth):
    """Nosson, 17 December 2026: the list of phones only grew, an entry for each sign-in."""
    hass = paired.hass
    client = await hass_client_no_auth()
    await first_phone(hass, client)
    await admin(hass, "app_skip_code", {"days": 60})
    body = {"email": EMAIL, "password": PASSWORD, "skip_code": True}
    one = "a1b2c3d4-e5f6-4a7b-8c9d-0123456789ab"
    other = "ffffffff-e5f6-4a7b-8c9d-0123456789ab"

    def names(status):
        return sorted(phone["name"] for phone in status["phones"])

    before = names(await admin(hass, "app_status"))
    for _ in range(3):
        answer = await client.post(f"{API}/sign_in", json={**body, "phone": "Pixel", "install": one})
        assert answer.status == 200
    # The same install three times is one entry; another install with the same name is its own.
    assert (await client.post(f"{API}/sign_in", json={**body, "phone": "Pixel", "install": other})).status == 200
    assert names(await admin(hass, "app_status")) == sorted([*before, "Pixel", "Pixel"])
    # A copy of the app that sends no id is left as it was: each sign-in is an entry.
    for _ in range(2):
        assert (await client.post(f"{API}/sign_in", json={**body, "phone": "Old"})).status == 200
    assert names(await admin(hass, "app_status")).count("Old") == 2


async def test_a_phone_not_used_for_nine_months_is_dropped(paired, hass_client_no_auth, freezer):
    hass = paired.hass
    client = await hass_client_no_auth()
    await first_phone(hass, client)
    assert len((await admin(hass, "app_status"))["phones"]) == 1
    freezer.tick(timedelta(days=200))
    assert len((await admin(hass, "app_status"))["phones"]) == 1
    freezer.tick(timedelta(days=71))
    assert (await admin(hass, "app_status"))["phones"] == []


async def test_a_wall_tablet_is_set_up_with_a_kiosk_code_and_renamed(
    paired, hass_client_no_auth, hass_ws_client
):
    hass = paired.hass
    client = await hass_client_no_auth()
    first = await first_phone(hass, client)
    owner = await hass_ws_client(hass, first["access_token"])
    await owner.send_json({"id": 1, "type": f"{DOMAIN}/app/kiosk_code", "name": "Kitchen tablet"})
    made = (await owner.receive_json())["result"]
    assert made["name"] == "Kitchen tablet" and "k=1" in made["link"]
    # The same check as the set-up code says it is a kiosk's, and does not use it up.
    checked = await client.post(f"{API}/account/check", json={"setup_code": made["code"]})
    assert (await checked.json())["kiosk"] is True
    answer = await client.post(f"{API}/kiosk", json={"setup_code": made["code"], "phone": "Kitchen tablet"})
    assert answer.status == 200
    tokens = await answer.json()
    assert tokens["role"] == "kiosk" and await gets_in(client, tokens)
    # One tablet for a code.
    assert (await client.post(f"{API}/kiosk", json={"setup_code": made["code"], "phone": "x"})).status == 403
    await owner.send_json({"id": 2, "type": f"{DOMAIN}/app/people"})
    listed = (await owner.receive_json())["result"]["people"]
    kiosk = next(one for one in listed if one["kiosk"])
    assert kiosk["name"] == "Kitchen tablet" and kiosk["role"] == "kiosk" and kiosk["invited"] is False
    await owner.send_json({"id": 3, "type": f"{DOMAIN}/app/rename_kiosk", "person": kiosk["id"], "name": "Hall tablet"})
    assert (await owner.receive_json())["result"]["name"] == "Hall tablet"
    # The tablet itself cannot make a code, and has no email to change.
    tablet = await hass_ws_client(hass, tokens["access_token"])
    await tablet.send_json({"id": 1, "type": f"{DOMAIN}/app/kiosk_code", "name": "Another"})
    assert (await tablet.receive_json())["error"]["code"] == "not_owner"
    await tablet.close()
    await hass.async_block_till_done()
    # Removed, the tablet is signed out.
    await owner.send_json({"id": 4, "type": f"{DOMAIN}/app/remove_person", "person": kiosk["id"]})
    assert (await owner.receive_json())["success"] is True
    await hass.async_block_till_done()
    assert not await gets_in(client, tokens)


async def test_a_person_changes_their_own_email_with_a_code_sent_to_the_new_one(
    paired, hass_client_no_auth, hass_ws_client, aioclient_mock
):
    hass = paired.hass
    client = await hass_client_no_auth()
    first = await first_phone(hass, client)
    socket = await hass_ws_client(hass, first["access_token"])
    new = "tatty.new@example.com"
    # The password is asked for first.
    await socket.send_json({"id": 1, "type": f"{DOMAIN}/app/change_email", "email": new, "password": "not it"})
    assert (await socket.receive_json())["error"]["code"] == "wrong"
    await socket.send_json({"id": 2, "type": f"{DOMAIN}/app/change_email", "email": new, "password": PASSWORD})
    started = (await socket.receive_json())["result"]
    assert started["changed"] is False
    sent = calls_to(aioclient_mock, "automations_send_app_code")[-1]
    assert sent["send_to"] == new
    # A wrong code changes nothing.
    await socket.send_json(
        {"id": 3, "type": f"{DOMAIN}/app/change_email", "email": new, "challenge": started["challenge"], "code": "000000" if sent["code"] != "000000" else "111111"}
    )
    assert (await socket.receive_json())["success"] is False
    await socket.send_json(
        {"id": 4, "type": f"{DOMAIN}/app/change_email", "email": new, "challenge": started["challenge"], "code": sent["code"]}
    )
    done = (await socket.receive_json())["result"]
    assert done["email"] == new
    assert calls_to(aioclient_mock, "automations_put_app_people")[-1]["emails"] == [new]
    # The new email signs in with the same password; the old one no longer does.
    old = await client.post(f"{API}/sign_in", json={"email": EMAIL, "password": PASSWORD, "phone": "x"})
    assert old.status == 403
    again = await client.post(f"{API}/sign_in", json={"email": new, "password": PASSWORD, "phone": "x"})
    assert again.status == 200
