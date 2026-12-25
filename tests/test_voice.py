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
        "data": {"minutes": 240},
        "say": "All off, for 4 hours.",
    }
    one = plan("all_off", {"room": "den", "only": "lights"}, VIEW, REST)
    assert one["data"] == {"minutes": 240, "rooms": ["den"], "only": "lights"}
    assert one["say"] == "All lights off in Den, for 4 hours."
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


def test_vacation_mode_on_is_said_back_first():
    one = plan("away_on", {}, VIEW, REST)
    assert one["confirm"] == "Turn on vacation mode, with everything off, with no end date?"
    assert one["service"] == "start_away" and one["data"] == {"run": "off", "until": "none"}
    two = plan("away_on", {"until": "motzei"}, VIEW, REST)
    assert two["data"] == {"run": "off", "until": "motzei"}
    assert "Shabbos or Yom Tov ends" in two["confirm"]
    on = {**VIEW, "away": {"name": "Everything off", "by": "client"}}
    assert plan("away_on", {}, on, REST) == {"say": "Vacation mode is already on."}


def test_a_late_seuda_is_a_party_for_that_meal():
    view = {**VIEW, "simcha_rooms": ["den"], "day_party_rooms": []}
    one = plan("late_seuda", {"date": "2026-12-25", "meal": "night", "at": "01:00"}, view, REST)
    assert one["service"] == "add_change"
    assert one["data"]["change"] == {
        "kind": "simcha", "at": "01:00", "from": "2026-12-25", "until": "2026-12-25", "days": "all",
    }
    assert one["say"] == "Late seuda for Friday night, until 1:00 AM."
    assert one["before"] == []
    # One already on that night gives way.
    had = {**view, "changes": [{"id": "p1", "kind": "simcha", "from": "2026-12-25", "until": "2026-12-25"}]}
    two = plan("late_seuda", {"meal": "night", "at": "00:30"}, had, REST)
    assert two["before"] == [{"service": "remove_change", "data": {"id": "p1"}}]
    # No party rooms, no time, no such meal.
    assert "no party rooms" in plan("late_seuda", {"meal": "day", "at": "15:00"}, view, REST)["say"]
    assert "service" not in plan("late_seuda", {"meal": "night"}, view, REST)
    assert "service" not in plan("late_seuda", {"meal": "night", "date": "2027-01-01", "at": "01:00"}, view, REST)


def test_early_shabbos_and_back():
    one = plan("early_shabbos", {"at": "15:30"}, VIEW, REST)
    assert one["data"]["change"] == {
        "kind": "shabbos", "week": "early", "start": {"kind": "clock", "at": "15:30"},
        "from": "2026-12-25", "until": "2026-12-25", "days": "all",
    }
    assert one["say"] == "Shabbos will start at 3:30 PM this week."
    # Not at or after candle lighting.
    assert "service" not in plan("early_shabbos", {"at": "16:14"}, VIEW, REST)
    assert plan("early_shabbos", {"cancel": "1"}, VIEW, REST) == {"say": "Shabbos is not early this week."}
    # Early by the client's change: removing it is going back.
    mine = {**VIEW, "changes": [{"id": "e1", "kind": "shabbos", "week": "early", "from": "2026-12-25", "until": "2026-12-25"}]}
    back = plan("early_shabbos", {"cancel": "1"}, mine, REST)
    assert back["service"] == "remove_change" and back["data"] == {"id": "e1"} and back["before"] == []
    # A new time takes the old one's place.
    again = plan("early_shabbos", {"at": "15:00"}, mine, REST)
    assert again["before"] == [{"service": "remove_change", "data": {"id": "e1"}}]
    # Early by the home's own rules: a regular week is a change of its own.
    house = {**VIEW, "shabbos": {**VIEW["shabbos"], "early": True}}
    late = plan("early_shabbos", {"cancel": "1"}, house, REST)
    assert late["service"] == "add_change" and late["data"]["change"]["week"] == "late"


def test_a_degree_warmer_or_cooler_is_the_homes_fine_tuning():
    assert plan("warmer", {}, VIEW, REST) == {"say": "Your home does not run climate."}
    view = {**VIEW, "climate": {"button_most": 3, "client": {"house_button": 1}}}
    one = plan("warmer", {}, view, REST)
    assert one["service"] == "set_climate" and one["data"] == {"button": 2}
    assert one["say"] == "Your home is set 2 degrees warmer."
    two = plan("warmer", {"step": "cooler"}, view, REST)
    assert two["data"] == {"button": 0} and two["say"] == "Your home's fine tuning is back to 0."
    most = {**VIEW, "climate": {"button_most": 3, "client": {"house_button": 3}}}
    assert "service" not in plan("warmer", {}, most, REST)


# --- more that can be asked (24 December 2026) --------------------------------

MORE = {
    **VIEW,
    "days": [
        {
            "date": "2026-12-24",
            "day_name": "Weekday",
            "can_be_sunday": True,
            "automations": [
                {"id": "morning", "name": "Morning", "time": "07:00", "past": True},
                {"id": "sunset", "name": "Sunset", "time": "16:38"},
                {"id": "night#own:den", "name": "Night, Den", "time": "20:00", "part_of": "night"},
                {"id": "night", "name": "Night", "time": "23:30"},
            ],
        },
        {"date": "2026-12-25", "day_name": "Friday", "can_be_sunday": True, "automations": []},
    ],
    "presets": [{"id": "summer", "name": "Summer"}],
    "rooms_off": ["kitchen"],
    "before_hagadol": None,
    "history": [
        {"at": "2026-12-24T07:00+02:00", "name": "Morning", "failing": ["Den lamp", "Hall shade"]},
        {"at": "2026-12-23T23:30+02:00", "name": "Night"},
    ],
    "climate": {
        "outdoor": 41.4,
        "client": {"house_button": -1, "wake_up": False},
        "devices": [
            {"entity": "climate.den", "name": "Den thermostat", "room": "den", "state": "in_use", "heat": 70, "cool": 76},
            {"entity": "climate.den_ac", "name": "Den AC", "room": "den", "state": "paused"},
        ],
    },
}


def test_what_runs_today_and_what_is_next():
    assert plan("schedule", {}, MORE, REST)["say"] == (
        "Today, Weekday, runs Morning at 7:00 AM, Sunset at 4:38 PM and Night at 11:30 PM."
    )
    assert plan("schedule", {"next": True}, MORE, REST)["say"] == "Next is Sunset, at 4:38 PM."
    assert plan("schedule", {"day": "tomorrow"}, MORE, REST)["say"] == "Nothing is scheduled tomorrow."
    assert "service" not in plan("schedule", {}, MORE, REST)


def test_climate_is_said_from_what_the_house_sends():
    assert plan("outdoor", {}, MORE, REST)["say"] == "It is 41 degrees outdoors."
    assert plan("outdoor", {}, VIEW, REST)["say"] == "Your home has no outdoor temperature to read."
    assert plan("climate", {}, MORE, REST)["say"] == (
        "It is 41 degrees outdoors. Your home is set 1 degree cooler. Paused: Den AC."
    )
    assert plan("room_climate", {"room": "den"}, MORE, REST)["say"] == (
        "Den thermostat heats to 70 degrees and cools to 76 degrees. Den AC is paused."
    )
    assert plan("room_climate", {"room": "kitchen"}, MORE, REST)["say"] == "Kitchen has no climate."
    assert plan("climate", {}, VIEW, REST)["say"] == "Your home does not run climate."


def test_a_rooms_climate_is_paused_and_resumed_device_by_device():
    pause = plan("climate_pause", {"room": "den"}, MORE, REST)
    assert pause["before"] == [{"service": "suspend_climate", "data": {"entity_id": "climate.den"}}]
    assert (pause["service"], pause["data"]) == ("suspend_climate", {"entity_id": "climate.den_ac"})
    resume = plan("climate_pause", {"room": "den", "resume": True}, MORE, REST)
    assert resume["before"] == [] and resume["data"] == {"entity_id": "climate.den_ac"}
    assert resume["say"] == "Climate in Den is resumed."
    assert "service" not in plan("climate_pause", {"room": "kitchen"}, MORE, REST)


def test_warmer_mornings_on_and_off():
    on = plan("wake_up", {}, MORE, REST)
    assert (on["service"], on["data"], on["say"]) == ("set_climate", {"wake_up": True}, "Warmer mornings are on.")
    assert plan("wake_up", {"off": True}, MORE, REST) == {"say": "Warmer mornings are already off."}


def test_the_last_to_run_and_what_did_not_reach_its_state():
    assert plan("history", {}, MORE, REST)["say"] == (
        "The last to run was Morning, today at 7:00 AM. 2 devices did not reach their state: Den lamp and Hall shade."
    )
    assert plan("history", {}, VIEW, REST)["say"] == "Nothing has run yet."


def test_a_rooms_schedule_goes_off_only_after_a_yes():
    assert plan("room_schedule", {"room": "den"}, MORE, REST) == {"say": "The schedule in Den is on."}
    off = plan("room_schedule", {"room": "den", "to": "off"}, MORE, REST)
    assert off["confirm"] == "Turn off the schedule in Den, until you turn it back on?"
    assert (off["service"], off["data"]) == ("set_room_scheduling", {"room": "den", "scheduling": "off"})
    on = plan("room_schedule", {"room": "kitchen", "to": "on"}, MORE, REST)
    assert "confirm" not in on and on["data"] == {"room": "kitchen", "scheduling": "on"}
    assert plan("room_schedule", {"room": "kitchen", "to": "off"}, MORE, REST) == {
        "say": "The schedule in Kitchen is already off."
    }


def test_a_weekday_run_as_sunday_and_a_fridays_holiday_morning():
    today = plan("sunday", {}, MORE, REST)
    assert today["confirm"] == "Run the Sunday schedule today?"
    assert today["data"]["change"] == {
        "kind": "day_as", "day": "sunday", "from": "2026-12-24", "until": "2026-12-24", "days": "all",
    }
    assert plan("sunday", {"day": "tomorrow"}, MORE, REST)["confirm"] == "Run the late holiday morning tomorrow?"
    assert plan("sunday", {"cancel": True}, MORE, REST) == {"say": "Today is not set to run as a holiday."}
    chosen = {**MORE, "changes": [{"id": "s1", "kind": "day_as", "day": "sunday", "from": "2026-12-24", "until": "2026-12-24"}]}
    back = plan("sunday", {"cancel": True}, chosen, REST)
    assert (back["service"], back["data"]) == ("remove_change", {"id": "s1"})
    # A day that is not a plain weekday is not offered.
    assert "service" not in plan("sunday", {}, VIEW, REST)


def test_the_shabbos_before_shabbos_hagadol_only_in_its_week():
    assert "service" not in plan("hagadol", {}, MORE, REST)
    week = {**MORE, "before_hagadol": {"from": "2027-04-04", "shabbos": "2027-04-10", "id": None}}
    chosen = plan("hagadol", {}, week, REST)
    assert chosen["confirm"] == "Run this Shabbos like Shabbos Hagadol?"
    assert chosen["data"]["change"] == {
        "kind": "day_as", "day": "shabbos_hagadol", "from": "2027-04-04", "until": "2027-04-10", "days": "all",
    }
    done = {**week, "before_hagadol": {**week["before_hagadol"], "id": "h1"}}
    assert plan("hagadol", {"cancel": True}, done, REST)["data"] == {"id": "h1"}


def test_vacation_mode_can_run_a_preset_the_home_has():
    summer = plan("away_on", {"preset": "summer"}, MORE, REST)
    assert summer["confirm"] == "Turn on vacation mode, running Summer, with no end date?"
    assert summer["data"] == {"run": "summer", "until": "none"}
    assert plan("away_on", {"preset": "winter"}, MORE, REST) == {"say": "Your home has no such away preset."}
    assert choices(MORE)["presets"] == [{"id": "summer", "name": "Summer"}]


def test_a_short_vacation_for_dates_is_said_back_first():
    until = plan("away_on", {"until": "2027-01-05"}, MORE, REST)
    assert until["confirm"] == "Turn on vacation mode, with everything off, through Tuesday, January 5?"
    assert until["data"] == {"run": "off", "until": "2027-01-05"}
    planned = plan("away_on", {"from": "2026-12-28", "until": "2027-01-05", "preset": "summer"}, MORE, REST)
    assert planned["confirm"] == "Plan a vacation, running Summer, from Monday through Tuesday, January 5?"
    assert planned["data"] == {"run": "summer", "from": "2026-12-28", "until": "2027-01-05"}
    assert planned["say"] == "A vacation is planned, from Monday through Tuesday, January 5."
    # One that starts today starts now; an end that has passed, or is no date, is not taken.
    assert "from" not in plan("away_on", {"from": "2026-12-24", "until": "2026-12-27"}, MORE, REST)["data"]
    assert "service" not in plan("away_on", {"until": "2026-12-20"}, MORE, REST)
    assert "service" not in plan("away_on", {"until": "2026-W53"}, MORE, REST)
    assert "service" not in plan("away_on", {"from": "2026-12-30", "until": "2026-12-28"}, MORE, REST)
    # A vacation can be planned while one is on; turning one on now cannot.
    away = {**MORE, "away": {"run": "off"}}
    assert "service" in plan("away_on", {"from": "2026-12-28", "until": "2027-01-05"}, away, REST)
    assert plan("away_on", {"until": "2027-01-05"}, away, REST) == {"say": "Vacation mode is already on."}


def test_warmer_and_cooler_move_the_homes_presets_a_step():
    climate = {
        **MORE["climate"],
        "set_up": {"house": {"heat": "standard", "cool": "warmer"}, "rooms": {}},
        "presets": [{"id": "warmer", "name": "Warmer"}, {"id": "extra_warm", "name": "Extra warm"}, {"id": "standard", "name": "Standard"}, {"id": "cooler", "name": "Cooler"}],
        "client": {"house_heat": None, "house_cool": None},
    }
    home = {**MORE, "climate": climate}
    warmer = plan("presets", {}, home, REST)
    assert warmer["data"] == {"heat_preset": "warmer", "cool_preset": "extra_warm"}
    assert warmer["say"] == "Your home is warmer: heating on Warmer and cooling on Extra warm."
    assert plan("presets", {"step": "cooler"}, home, REST)["data"] == {"heat_preset": "cooler", "cool_preset": "standard"}
    # The client's own choice is where it moves from; an end stays where it is.
    top = {**home, "climate": {**climate, "client": {"house_heat": "extra_warm", "house_cool": "extra_warm"}}}
    assert "service" not in plan("presets", {}, top, REST)
    one = {**home, "climate": {**climate, "client": {"house_heat": "extra_warm", "house_cool": None}}}
    assert plan("presets", {}, one, REST)["data"] == {"cool_preset": "extra_warm"}
    custom = {**home, "climate": {**climate, "set_up": {"house": {"heat": "custom", "cool": "standard"}, "rooms": {}}}}
    assert "service" not in plan("presets", {}, custom, REST)


def test_a_rooms_schedule_for_dates_is_a_change_asked_back_first():
    asked = plan("room_schedule", {"room": "den", "to": "off", "from": "2026-12-28", "until": "2027-01-03"}, VIEW, REST)
    assert asked["confirm"] == "Turn off the schedule in Den, from Monday through Sunday, January 3?"
    assert asked["service"] == "add_change"
    assert asked["data"]["change"] == {
        "kind": "room_switch", "room": "den", "scheduling": "off",
        "from": "2026-12-28", "until": "2027-01-03", "days": "all",
    }
    # Only an end said: from today.
    one = plan("room_schedule", {"room": "den", "to": "off", "until": "2026-12-24"}, VIEW, REST)
    assert one["data"]["change"]["from"] == "2026-12-24" and "today" in one["confirm"]
    assert plan("room_schedule", {"room": "den", "to": "off", "until": "2026-12-01"}, VIEW, REST) == {
        "say": "Those dates are already past."
    }
    assert "in full" in plan("room_schedule", {"room": "den", "to": "off", "until": "2027-W02"}, VIEW, REST)["say"]


def test_a_rooms_night_time_earlier_later_at_a_time_and_back():
    view = {**VIEW, "rollover": "04:00", "room_night": {"kitchen": {"mode": "child", "minutes": 90}}}
    assert plan("room_night", {"room": "den"}, view, REST) == {"say": "Den follows your home's Night."}
    assert plan("room_night", {"room": "kitchen"}, view, REST) == {
        "say": "Kitchen goes to night 1 hour 30 minutes earlier than your home's Night."
    }
    later = plan("room_night", {"room": "den", "way": "later", "minutes": 60}, view, REST)
    assert later["service"] == "set_room_night"
    assert later["data"] == {"room": "den", "mode": "adult", "minutes": 60}
    assert later["say"] == "Den goes to night 1 hour later than your home's Night. It stays so until you change it."
    assert "confirm" not in later
    assert plan("room_night", {"room": "den", "at": "21:00"}, view, REST)["data"] == {"room": "den", "mode": "child", "at": "21:00"}
    assert plan("room_night", {"room": "den", "at": "01:00"}, view, REST)["data"] == {"room": "den", "mode": "adult", "at": "01:00"}
    assert plan("room_night", {"room": "kitchen", "with_home": True}, view, REST) == {
        "service": "set_room_night", "data": {"room": "kitchen"}, "say": "Kitchen follows your home's Night.",
    }
    assert plan("room_night", {"room": "den", "with_home": True}, view, REST) == {"say": "Den already follows your home's Night."}
    assert plan("room_night", {"room": "den", "way": "later"}, view, REST)["say"].startswith("Say how much")
    assert plan("room_night", {"room": "attic"}, view, REST) == {"say": "Your home has no such room."}


def test_a_night_party_on_a_date_is_asked_back_and_takes_the_place_of_one_that_night():
    assert plan("party", {"at": "01:00"}, VIEW, REST) == {"say": "Your home has no party rooms set up."}
    view = {**VIEW, "simcha_rooms": ["den"], "changes": [
        {"id": "p1", "kind": "simcha", "from": "2026-12-29", "until": "2026-12-29"},
        {"id": "p2", "kind": "simcha", "from": "2026-12-28", "until": "2026-12-30"},
    ]}
    asked = plan("party", {"date": "2026-12-29", "at": "01:00"}, view, REST)
    assert asked["confirm"] == "A night party Tuesday night, until 1:00 AM?"
    assert asked["before"] == [{"service": "remove_change", "data": {"id": "p1"}}]
    assert asked["data"]["change"] == {"kind": "simcha", "at": "01:00", "from": "2026-12-29", "until": "2026-12-29", "days": "all"}
    assert plan("party", {"at": "00:30"}, view, REST)["say"] == "Party mode is on for tonight, until 12:30 AM."
    assert plan("party", {}, view, REST)["say"].startswith("Say what time")
    assert plan("party", {"date": "2026-12-01", "at": "01:00"}, view, REST) == {"say": "That night is already past."}


def test_keeping_a_gate_open_and_letting_it_close_by_itself_again():
    assert plan("keep_open", {}, VIEW, REST) == {"say": "Your home has no gate or door that closes by itself."}
    covers = [
        {"entity": "cover.gate", "name": "Front gate", "seconds": 60},
        {"entity": "cover.garage", "name": "Garage door", "seconds": 120, "keep_open": {"until": None}},
    ]
    view = {**VIEW, "auto_close": {"on": True, "covers": covers}}
    assert plan("keep_open", {}, view, REST) == {"say": "Say which one: Front gate and Garage door."}
    assert plan("keep_open", {"name": "the gate", "minutes": 90}, view, REST) == {
        "service": "keep_open", "data": {"entity_id": "cover.gate", "minutes": 90},
        "say": "Front gate will be kept open for 1 hour 30 minutes. This does not open it.",
    }
    assert plan("keep_open", {"name": "gate", "until": "17:00"}, view, REST)["data"] == {"entity_id": "cover.gate", "until": "17:00"}
    assert plan("keep_open", {"name": "garage"}, view, REST)["say"] == "Garage door will be kept open until it is closed. This does not open it."
    assert plan("keep_open", {"name": "garage door", "end": True}, view, REST) == {
        "service": "end_keep_open", "data": {"entity_id": "cover.garage"}, "say": "Garage door closes by itself again.",
    }
    assert plan("keep_open", {"name": "gate", "end": True}, view, REST) == {"say": "Front gate is not being kept open."}
    off = {**VIEW, "auto_close": {"on": False, "covers": covers[:1]}}
    assert plan("keep_open", {}, off, REST)["say"].startswith("Close after opening is switched off")
