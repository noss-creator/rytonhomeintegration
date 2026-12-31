"""What is asked of the house by voice, in a real Home Assistant core (a Siri Shortcut in the app)."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component.common")

from homeassistant.util import dt as dt_util  # noqa: E402

from custom_components.ryton_home_automations.engine.voice import REFUSED  # noqa: E402
from custom_components.ryton_home_automations.view import DATA_VIEW, async_view_data  # noqa: E402
from custom_components.ryton_home_automations.voice import async_is_refused, async_voice  # noqa: E402

from .test_away_in_home_assistant import DEN, _start  # noqa: E402
from .test_day_list import make_schedule  # noqa: E402
from .test_time_travel import (  # noqa: E402, F401
    START,
    _enable_custom_integrations,
    _instant_waits,
    house,
    local,
)

VOICE = "custom_components.ryton_home_automations.voice"


async def _with_rooms(hass, days, first=None, user_id=None):
    """The house's own view, with the test's two rooms, which its made-up house does not list."""
    view = await async_view_data(hass, days, first, user_id)
    if not view.get("rooms"):
        view["rooms"] = [{"id": "den", "name": "Den", "entities": []}, {"id": "hall", "name": "Hall", "entities": []}]
    return view


async def _ask(house, do, **given):
    with patch(f"{VOICE}.async_view_data", _with_rooms):
        answer = await async_voice(house.hass, None, do, given)
    await house.hass.async_block_till_done()
    return answer


async def test_all_off_by_voice_is_the_houses_own_all_off_and_is_cancelled_by_voice(house):
    await _start(house, make_schedule())
    answer = await _ask(house, "all_off", room="den")
    assert answer["ok"] is True and answer["done"] is True, answer
    assert answer["say"].startswith("All off in ") and answer["say"].endswith("for 4 hours.")
    assert (DEN, "turn_off") in house.light_calls
    assert any(change.get("by") == "all_off" for change in house.hass.data[DATA_VIEW]["scheduler"].changes)
    again = await _ask(house, "cancel_all_off", room="den")
    assert again["ok"] is True and again["say"].endswith("is cancelled."), again
    # With nothing on, the words say so.
    nothing = await _ask(house, "cancel_all_off")
    assert nothing["say"] == "All off was not on.", nothing


async def test_a_question_is_answered_and_what_is_not_known_is_not_done(house):
    await _start(house, make_schedule())
    assert (await _ask(house, "away"))["say"] == "Vacation mode is off."
    assert (await _ask(house, "changes"))["say"] == "No schedule changes are in place."
    unknown = await _ask(house, "unlock")
    assert unknown["ok"] is False
    found = await _ask(house, "choices")
    assert found["ok"] is True and any(room["id"] == "den" for room in found["rooms"]), found
    assert house.light_calls == []


async def test_everything_is_refused_on_shabbos_and_yom_tov_a_question_included(house):
    await _start(house, make_schedule())
    scheduler = house.hass.data[DATA_VIEW]["scheduler"]
    # A Monday morning: not refused.
    assert await async_is_refused(house.hass, scheduler) is False
    now = dt_util.now()
    resting = {"resting": True, "until": now + timedelta(hours=20), "starts": None, "zmanim": [], "kind": "shabbos"}
    with patch(f"{VOICE}.rest_now", return_value=resting):
        assert await async_is_refused(house.hass, scheduler) is True
        for do in ("all_off", "away", "candle_lighting", "choices"):
            answer = await _ask(house, do)
            assert answer == {"ok": False, "refused": True, "say": REFUSED}, (do, answer)
    assert house.light_calls == []
    # A house that cannot tell whether it is Shabbos refuses too.
    with patch(f"{VOICE}.rest_now", side_effect=RuntimeError("no calendar")):
        assert (await _ask(house, "all_off"))["refused"] is True
    assert house.light_calls == []


async def test_vacation_mode_on_waits_for_a_yes_and_early_shabbos_is_a_change(house):
    await _start(house, make_schedule())
    scheduler = house.hass.data[DATA_VIEW]["scheduler"]
    asked = await _ask(house, "away_on")
    assert asked["ok"] is True and asked["confirm"] is True and "done" not in asked, asked
    assert (await _ask(house, "away"))["say"] == "Vacation mode is off."
    done = await _ask(house, "away_on", confirmed="1")
    assert done["ok"] is True and done["done"] is True, done
    assert (await _ask(house, "away"))["say"].startswith("Vacation mode is on"), done
    ended = await _ask(house, "end_away")
    assert ended["ok"] is True, ended
    # Early Shabbos: a change for this week's Friday, and back.
    early = await _ask(house, "early_shabbos", at="13:00")
    if early.get("done"):
        assert any(change.get("kind") == "shabbos" for change in scheduler.changes), early
        back = await _ask(house, "early_shabbos", cancel="1")
        assert back["ok"] is True and back.get("done") is True, back
        assert not any(
            change.get("kind") == "shabbos" and change.get("week") == "early" for change in scheduler.changes
        )


async def test_a_device_is_asked_about_by_its_name(house):
    await _start(house, make_schedule())
    answer = await _ask(house, "device", name="no such thing at all")
    assert answer["ok"] is True and answer["say"] == "Your home has no device called that.", answer
    # A Short Stay is only for a vacation with no end.
    stay = await _ask(house, "stay", until="2030-01-05")
    assert stay["say"].startswith("A short stay is for when"), stay


async def test_an_assistant_reads_the_apps_pages_and_makes_its_requests_and_is_held_back(house):
    """Nosson, 28 December 2026: an AI assistant can do what the app can, less what is never done."""
    await _start(house, make_schedule())
    looked = await _ask(house, "look", what="home")
    assert looked["ok"] is True and looked["data"]["ready"] is True, looked
    assert all("entities" not in room for room in looked["data"]["rooms"])
    assert (await _ask(house, "look", what="people"))["ok"] is False
    # A request that is not the app's own is refused; so is unlocking, a code, and a garage door's opening.
    assert (await _ask(house, "request", service="app_add_person", data={}))["ok"] is False
    unlock = {"room": "hall", "entity_id": "lock.front", "action": {"set": [{"service": "unlock", "data": {}}]}}
    assert (await _ask(house, "request", service="set_entity", data=unlock))["ok"] is False
    # Vacation mode is asked back first, and then done as the app's own request.
    asked = await _ask(house, "request", service="start_away", data={"run": "off", "until": "none"})
    assert asked.get("confirm") is True and "done" not in asked, asked
    done = await _ask(house, "request", service="start_away", data={"run": "off", "until": "none"}, confirmed=True)
    assert done["ok"] is True and done.get("done") is True, done
    assert (await _ask(house, "away"))["say"].startswith("Vacation mode is on")
    assert (await _ask(house, "request", service="end_away", data={}))["ok"] is True
    # Data the service does not take is said plainly, and nothing is done.
    wrong = await _ask(house, "request", service="set_auto_close", data={"auto_close": "maybe"})
    assert wrong["ok"] is False, wrong


async def test_the_shabbos_screen_is_given_zmanim_from_the_real_calendar_reading(house):
    """The house's own reading of the calendar, not a stand-in that holds every date.

    It was read from today only, so yesterday's chatzos could not be looked
    at and the screen was given no zmanim at all (Nosson's iPad, 31 December 2026).
    """
    from custom_components.ryton_home_automations.view import async_rest_now

    await _start(house, make_schedule())
    found = await async_rest_now(house.hass)
    keys = [zman["key"] for zman in found["zmanim"]]
    # The test's calendar has no chatzos, so no night's chatzos either.
    assert "netz" in keys and "shkia" in keys, found


async def test_the_shabbos_screen_is_told_which_weather_service_to_show(house):
    """A forecast service comes before a station; the one climate reads comes before both."""
    from custom_components.ryton_home_automations.view import _weather_shown, async_rest_now

    await _start(house, make_schedule())
    house.hass.states.async_set("weather.a_station", "sunny", {"temperature": 75, "supported_features": 0})
    house.hass.states.async_set("weather.home", "cloudy", {"temperature": 55, "supported_features": 3})
    assert (await async_rest_now(house.hass))["weather"] == "weather.home"
    assert _weather_shown(house.hass, {"climate": {"weather": "weather.a_station"}}) == "weather.a_station"
    assert _weather_shown(house.hass, {"climate": {"weather": "weather.gone"}}) == "weather.home"
