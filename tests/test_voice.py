"""What the house does with something asked by voice, and what it says (engine/voice.py)."""

from __future__ import annotations

from engine.voice import (
    NOT_UNDERSTOOD,
    choices,
    clock,
    plan,
    said_after,
)

VIEW = {
    "ready": True,
    "today": "2026-12-24",  # a Thursday
    "rooms": [{"id": "den", "name": "Den"}, {"id": "kitchen", "name": "Kitchen"}],
    "days": [
        {"date": "2026-12-24", "day_name": "Weekday", "also": ["Rosh Chodesh"]},
        {"date": "2026-12-25", "day_name": "Friday", "also": []},
    ],
    "parshas": {"2026-12-26": "Vayechi"},
    "shabbos": {
        "date": "2026-12-25",
        "candle_lighting": "2026-12-25T16:14+02:00",
        "start": "2026-12-25T16:14+02:00",
        "early": False,
    },
    "meals": [
        {"date": "2026-12-25", "meal": "night", "name": "Friday night", "out": None},
        {"date": "2026-12-26", "meal": "day", "name": "Day meal", "out": "k3f9"},
    ],
    "away": None,
    "away_planned": None,
    "away_home": None,
    "changes": [{"id": "k3f9", "kind": "meal_out"}],
}
REST = {
    "resting": False,
    "starts": None,
    "zmanim": [
        {"key": "netz", "name": "Netz", "at": "06:34:12", "date": "2026-12-24"},
        {"key": "shkia", "name": "Shkia", "at": "16:38", "date": "2026-12-24"},
    ],
}


def test_a_time_is_said_on_a_12_hour_clock():
    assert clock("16:38") == "4:38 PM"
    assert clock("2026-12-25T00:05+02:00") == "12:05 AM"
    assert clock("06:34:12") == "6:34 AM"
    assert clock(None) is None and clock("soon") is None


def test_all_off_is_the_houses_own_service_for_six_hours():
    assert plan("all_off", {}, VIEW, REST) == {
        "service": "all_off",
        "data": {"minutes": 360},
        "say": "All off, for 6 hours.",
    }
    one = plan("all_off", {"room": "den", "only": "lights"}, VIEW, REST)
    assert one["data"] == {"minutes": 360, "rooms": ["den"], "only": "lights"}
    assert one["say"] == "All lights off in Den, for 6 hours."
    assert "service" not in plan("all_off", {"room": "attic"}, VIEW, REST)


def test_cancel_says_so_where_nothing_was_on():
    planned = plan("cancel_all_off", {"only": "shades"}, VIEW, REST)
    assert planned["service"] == "cancel_all_off" and planned["data"] == {"only": "shades"}
    assert said_after(planned, {"ended": 3}) == "All shades closed is cancelled."
    assert said_after(planned, {"ended": 0}) == "All shades closed was not on."


def test_ending_vacation_mode():
    assert plan("end_away", {}, VIEW, REST) == {"say": "Vacation mode is not on."}
    on = {**VIEW, "away": {"by": "client", "name": "Everything off", "no_end": True}}
    assert plan("end_away", {}, on, REST)["service"] == "end_away"
    assert plan("away", {}, on, REST)["say"] == "Vacation mode is on, running Everything off, with no end date."
    # The house's yearly dates are not the client's to end.
    dates = {**VIEW, "away": {"by": "dates", "name": "Summer"}}
    assert "service" not in plan("end_away", {}, dates, REST)
    until = {**VIEW, "away": {"by": "client", "name": "Summer", "ends_at": "2026-12-26T18:20+02:00"}}
    assert plan("away", {}, until, REST)["say"] == "Vacation mode is on, running Summer, until Shabbos at 6:20 PM."


def test_away_for_a_meal_and_home_again():
    out = plan("meal", {"meal": "night"}, VIEW, REST)
    assert out["service"] == "add_change"
    assert out["data"]["change"] == {
        "kind": "meal_out", "meal": "night", "from": "2026-12-25", "until": "2026-12-25", "days": "all",
    }
    assert out["say"] == "You are marked away for Friday night."
    assert plan("meal", {"meal": "day"}, VIEW, REST) == {"say": "You are already marked away for Day meal, Shabbos."}
    home = plan("meal", {"meal": "day", "home": True}, VIEW, REST)
    assert home["service"] == "remove_change" and home["data"] == {"id": "k3f9"}
    assert plan("meal", {"meal": "night", "home": True}, VIEW, REST) == {
        "say": "You are not marked away for Friday night."
    }
    # A meal the house does not list, as one already passed, is not marked.
    assert "service" not in plan("meal", {"meal": "shalosh_seudos"}, VIEW, REST)


def test_the_questions_are_answered_from_what_the_house_sent():
    assert plan("candle_lighting", {}, VIEW, REST)["say"] == "Candle lighting this Friday is at 4:14 PM."
    early = {**VIEW, "shabbos": {**VIEW["shabbos"], "start": "2026-12-25T15:30+02:00", "early": True}}
    assert plan("candle_lighting", {}, early, REST)["say"] == (
        "Candle lighting this Friday is at 4:14 PM. Shabbos starts early this week, at 3:30 PM."
    )
    erev = {**REST, "starts": "2026-12-24T16:13+02:00"}
    assert plan("candle_lighting", {}, VIEW, erev)["say"] == "Candle lighting is today at 4:13 PM."
    assert plan("zman", {"zman": "shkia"}, VIEW, REST)["say"] == "Shkia today is at 4:38 PM."
    assert plan("zman", {"zman": "netz"}, VIEW, REST)["say"] == "Netz today is at 6:34 AM and 12 seconds."
    assert plan("zman", {"zman": "tzeis"}, VIEW, REST)["say"] == "Tzeis is not among today's zmanim."
    assert plan("zman", {"zman": "lunch"}, VIEW, REST)["say"] == NOT_UNDERSTOOD
    assert plan("day", {}, VIEW, REST)["say"] == (
        "Today is Weekday. It is also Rosh Chodesh. This Shabbos is Parshas Vayechi."
    )
    assert plan("day", {"day": "tomorrow"}, VIEW, REST)["say"] == "Tomorrow is Friday. This Shabbos is Parshas Vayechi."
    assert plan("changes", {}, VIEW, REST)["say"] == "1 schedule change is in place. Open Ryton Home to see them."
    assert plan("away", {}, VIEW, REST)["say"] == "Vacation mode is off."


def test_what_is_not_known_is_not_understood_and_a_house_with_no_schedule_says_so():
    assert plan("unlock", {}, VIEW, REST) == {"say": NOT_UNDERSTOOD}
    assert "no schedule" in plan("all_off", {}, {"ready": False}, REST)["say"]


def test_the_phone_is_given_the_rooms_and_meals_to_offer_by_name():
    found = choices(VIEW)
    assert found["rooms"] == [{"id": "den", "name": "Den"}, {"id": "kitchen", "name": "Kitchen"}]
    assert found["meals"][0] == {
        "date": "2026-12-25", "meal": "night", "name": "Friday night", "day": "tomorrow", "out": False,
    }
    assert found["meals"][1]["out"] is True
