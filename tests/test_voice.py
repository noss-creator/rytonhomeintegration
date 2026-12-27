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


def test_warmer_and_cooler_move_only_the_preset_in_use_a_step():
    climate = {
        **MORE["climate"],
        "set_up": {"house": {"heat": "standard", "cool": "warmer"}, "rooms": {}},
        "presets": [{"id": "warmer", "name": "Warmer"}, {"id": "extra_warm", "name": "Extra warm"}, {"id": "standard", "name": "Standard"}, {"id": "cooler", "name": "Cooler"}],
        "client": {"house_heat": None, "house_cool": None},
    }

    def home(modes, **more):
        devices = [{"entity": f"climate.d{at}", "state": "in_use", "mode": mode} for at, mode in enumerate(modes)]
        return {**MORE, "climate": {**climate, "devices": devices, **more}}

    # The home is heating: only heating's preset moves, and what is said names it.
    warmer = plan("presets", {}, home(["heat", "off"]), REST)
    assert warmer["data"] == {"heat_preset": "warmer"}
    assert warmer["say"] == "Your home is warmer: heating on Warmer."
    assert plan("presets", {"step": "cooler"}, home(["heat"]), REST)["data"] == {"heat_preset": "cooler"}
    # Cooling: only cooling's. Some on each: both.
    assert plan("presets", {}, home(["cool"]), REST)["data"] == {"cool_preset": "extra_warm"}
    assert plan("presets", {}, home(["heat", "cool"]), REST)["data"] == {"heat_preset": "warmer", "cool_preset": "extra_warm"}
    # Neither: the one the change could start, heating for warmer and cooling for cooler.
    assert plan("presets", {}, home(["off"]), REST)["data"] == {"heat_preset": "warmer"}
    assert plan("presets", {"step": "cooler"}, home([]), REST)["data"] == {"cool_preset": "standard"}
    # A paused device, or one on the away setting, is not the home being in use.
    paused = {**MORE, "climate": {**climate, "devices": [{"entity": "climate.a", "state": "paused", "mode": "cool"}]}}
    assert plan("presets", {}, paused, REST)["data"] == {"heat_preset": "warmer"}
    # Neither, and that one is at its end: the one that last ran.
    top = home(["off"], client={"house_heat": "extra_warm", "house_cool": None}, last_ran="cool")
    assert plan("presets", {}, top, REST)["data"] == {"cool_preset": "extra_warm"}
    # A house that says its rooms' temperatures: warmer starts heating only where a
    # room that goes by the house would fall under its new target, in weather that
    # lets heating run. Where it would start nothing, the one that last ran moves.
    def room(indoor, **more):
        return {"entity": "climate.den", "state": "in_use", "mode": "off", "heat": 68.0, "cool": 75.0, "indoor": indoor, "with_house": True, **more}

    def told(devices, **more):
        return {**MORE, "climate": {**climate, "devices": devices, "preset_step": 1.0, "allowed": {"heat": True, "cool": True}, "last_ran": "cool", **more}}

    assert plan("presets", {}, told([room(68.5)]), REST)["data"] == {"heat_preset": "warmer"}
    assert plan("presets", {}, told([room(71.0)]), REST)["data"] == {"cool_preset": "extra_warm"}
    assert plan("presets", {}, told([room(68.5, with_house=False)]), REST)["data"] == {"cool_preset": "extra_warm"}
    assert plan("presets", {}, told([room(68.5)], allowed={"heat": False, "cool": True}), REST)["data"] == {"cool_preset": "extra_warm"}
    assert plan("presets", {}, told([room(71.0)], last_ran=None), REST)["data"] == {"heat_preset": "warmer"}
    assert plan("presets", {"step": "cooler"}, told([room(74.5)], last_ran="heat"), REST)["data"] == {"cool_preset": "standard"}
    assert plan("presets", {"step": "cooler"}, told([room(71.0)], last_ran="heat"), REST)["data"] == {"heat_preset": "cooler"}
    # The one in use is at its end: nothing moves, and it says which.
    said = plan("presets", {}, home(["heat"], client={"house_heat": "extra_warm", "house_cool": None}), REST)
    assert "service" not in said and said["say"] == "Your home's heating is already on its warmest preset."
    custom = home(["heat"], set_up={"house": {"heat": "custom", "cool": "standard"}, "rooms": {}})
    assert "service" not in plan("presets", {}, custom, REST)


def test_a_room_is_made_a_degree_warmer_or_cooler_by_its_fine_tuning():
    warmer = plan("room_warmer", {"room": "den"}, MORE, REST)
    assert warmer["service"] == "set_climate" and warmer["data"] == {"room": "den", "button": 1}
    assert warmer["say"] == "Den is set 1 degree warmer."
    at_most = {**MORE, "climate": {**MORE["climate"], "client": {"rooms": {"den": {"button": -3}}}}}
    assert "service" not in plan("room_warmer", {"room": "den", "step": "cooler"}, at_most, REST)
    assert plan("room_warmer", {"room": "den"}, at_most, REST)["data"] == {"room": "den", "button": -2}
    assert "service" not in plan("room_warmer", {"room": "kitchen"}, MORE, REST)
    assert "service" not in plan("room_warmer", {"room": "den"}, VIEW, REST)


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


TIMED = {
    **VIEW,
    "rollover": "04:00",
    "days": [
        {
            "date": "2026-12-24",
            "day_name": "Weekday",
            "automations": [
                {"id": "morning", "name": "Morning", "time": "2026-12-24T07:00+02:00", "past": True},
                {"id": "night", "name": "Night", "time": "2026-12-24T23:30+02:00", "past": False},
                {"id": "night#own:den", "name": "Night, Den", "time": "2026-12-24T22:00+02:00", "part_of": "night"},
            ],
        },
        {
            "date": "2026-12-25",
            "day_name": "Friday",
            "automations": [{"id": "morning", "name": "Morning", "time": "2026-12-25T07:00+02:00", "past": False}],
        },
    ],
    "changes": [
        {"id": "t1", "kind": "time", "automation": "night", "from": "2026-12-24", "until": "2026-12-24"},
        {"id": "t2", "kind": "time", "automation": "night", "from": "2026-12-20", "until": "2026-12-30"},
    ],
}


def test_an_automations_time_for_one_day_is_asked_back_and_what_ran_is_not_moved():
    # "Eleven" with no evening said is the half of the day nearer Night's own time.
    asked = plan("time", {"name": "night", "at": "11:00", "loose": True}, TIMED, REST)
    assert asked["confirm"] == "Run Night at 11:00 PM today, for that day only?"
    assert asked["data"]["change"] == {
        "kind": "time", "automation": "night", "from": "2026-12-24", "until": "2026-12-24",
        "days": "all", "time": {"kind": "clock", "at": "23:00"},
    }
    # Only the change for that one date gives way.
    assert asked["before"] == [{"service": "remove_change", "data": {"id": "t1"}}]
    after = plan("time", {"name": "the night", "at": "00:30"}, TIMED, REST)
    assert after["data"]["change"]["time"] == {"kind": "clock", "at": "00:30", "day_offset": 1}
    later = plan("time", {"name": "morning", "day": "tomorrow", "way": "later", "minutes": 45}, TIMED, REST)
    assert later["data"]["change"]["shift_minutes"] == 45 and later["data"]["change"]["from"] == "2026-12-25"
    assert later["say"] == "Morning will run 45 minutes later tomorrow, for that day only."
    assert plan("time", {"name": "morning", "way": "earlier", "minutes": 30}, TIMED, REST) == {"say": "Morning already ran today."}
    assert plan("time", {"name": "sunset", "at": "17:00"}, TIMED, REST) == {"say": "Nothing called that runs today."}
    assert plan("time", {"name": "night"}, TIMED, REST)["say"].startswith("Night runs today at 11:30 PM.")
    back = plan("time", {"name": "night", "revert": True}, TIMED, REST)
    assert back["service"] == "remove_change" and back["data"] == {"id": "t1"}
    assert back["before"] == [{"service": "remove_change", "data": {"id": "t2"}}]
    assert plan("time", {"name": "morning", "revert": True}, TIMED, REST) == {"say": "Morning is at its usual time today."}


def test_a_short_stay_only_while_vacation_mode_has_no_end():
    assert plan("stay", {"until": "2026-12-27"}, VIEW, REST)["say"].startswith("A short stay is for when")
    view = {**VIEW, "away_no_end": True}
    asked = plan("stay", {"from": "2026-12-25", "until": "2026-12-27"}, view, REST)
    assert asked["data"] == {"run": "@home", "until": "2026-12-27", "from": "2026-12-25"}
    assert asked["confirm"] == "Run the regular schedule from tomorrow through Sunday, and then go back to vacation mode?"
    assert plan("stay", {"until": "2026-12-26"}, view, REST)["data"] == {"run": "@home", "until": "2026-12-26"}
    assert plan("stay", {}, view, REST)["say"].startswith("Say the dates you are home")


DEVICES = {
    **VIEW,
    "voice_devices": [
        {"id": "light.den", "name": "Lamp", "room": "Den", "room_id": "den", "kind": "light", "stands": {"online": True, "on": True, "brightness": 40}},
        {"id": "light.kitchen", "name": "Lamp", "room": "Kitchen", "room_id": "kitchen", "kind": "light", "stands": {"online": True, "on": False, "brightness": 0}},
        {"id": "cover.garage", "name": "Garage door", "room": "Garage", "room_id": "garage", "kind": "garage", "stands": {"online": True, "open": True, "moving": None}},
        {"id": "climate.den", "name": "Den thermostat", "room": "Den", "room_id": "den", "kind": "thermostat", "stands": {"online": True, "mode": "heat", "doing": "heating", "target": 72.0, "temperature": 68.5}},
        {"id": "sensor.out", "name": "Porch temperature", "room": "Porch", "room_id": "porch", "kind": "temperature", "stands": {"online": False}},
    ],
}


def test_how_a_device_stands_by_the_name_said():
    assert plan("device", {"name": "garage door"}, DEVICES, REST) == {"say": "Garage door is open."}
    assert plan("device", {"name": "the den lamp"}, DEVICES, REST) == {"say": "Lamp is on, at 40 percent."}
    assert plan("device", {"name": "lamp"}, DEVICES, REST) == {"say": "Say which one: Lamp in Den and Lamp in Kitchen."}
    assert plan("device", {"name": "den thermostat"}, DEVICES, REST) == {
        "say": "Den thermostat is heating, set to 72. The room is 68.5."
    }
    assert plan("device", {"name": "porch temperature"}, DEVICES, REST) == {"say": "Porch temperature is not answering."}
    assert plan("device", {"name": "boiler"}, DEVICES, REST) == {"say": "Your home has no device called that."}


def test_a_light_for_a_while_and_nothing_else():
    done = plan("device_for", {"name": "kitchen lamp", "to": "on", "minutes": 120}, DEVICES, REST)
    assert done["service"] == "set_entity"
    assert done["data"] == {"room": "kitchen", "entity_id": "light.kitchen", "action": {"state": "on"}, "minutes": 120}
    assert done["say"] == "Lamp is on for 2 hours. Then it goes back to the schedule."
    assert "confirm" not in done
    assert said_after(done, {"ok": False}) == "Lamp did not answer."
    assert plan("device_for", {"name": "den lamp", "to": "off", "until": "21:00"}, DEVICES, REST)["data"]["until"] == "21:00"
    assert plan("device_for", {"name": "den lamp", "to": "off"}, DEVICES, REST) == {"say": "Say for how long, as: for an hour."}
    assert plan("device_for", {"name": "garage door", "to": "off", "minutes": 5}, DEVICES, REST)["say"].startswith("Only a light or a switch")
