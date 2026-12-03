"""The Meal-Away rooms of the house settings. Runs without Home Assistant.

Uses the pretend house of test_day_list: every day has Morning, Sunset and
Night, and Friday also has Erev Shabbos.
"""

from __future__ import annotations

from datetime import date

from engine.day_list import meal_away_rooms, meal_carriers

from .test_away import meal_out
from .test_day_list import FRIDAY, build, make_schedule

DINING_OUT = {"entities": {"light.dining": {"state": "off"}}}
SUCCA_OUT = {"entities": {"light.succa": {"state": "off"}}}
SHAVUOS_ON_FRIDAY = date(2027, 6, 11)


def house(ticked=("dining",), **days):
    """The pretend house with Meal-Away settings for two rooms, and a day's own ticks."""
    schedule = make_schedule()
    schedule["settings"]["meal_away"] = {
        "rooms": {"dining": DINING_OUT, "succa": SUCCA_OUT},
        "ticked": list(ticked),
    }
    for day_id, rooms in days.items():
        schedule["days"][day_id]["meal_away_rooms"] = list(rooms)
    return schedule


def rooms_of(schedule, day, changes):
    return {a.id: dict(a.rooms) for a in build(schedule, day, changes=changes).automations}


def test_out_for_the_night_meal_erev_shabbos_sets_the_ticked_rooms():
    got = rooms_of(house(), FRIDAY, [meal_out(FRIDAY, "night")])
    assert got["erev_shabbos"]["dining"] == DINING_OUT
    # A room that is not ticked is not set, and the automation's own rooms run as usual.
    assert "succa" not in got["erev_shabbos"]
    assert got["erev_shabbos"]["hall"] == {"scene": "scene.friday"}
    # No other automation of the date has them.
    assert all("dining" not in rooms for name, rooms in got.items() if name != "erev_shabbos")


def test_at_home_nothing_changes():
    assert rooms_of(house(), FRIDAY, []) == rooms_of(make_schedule(), FRIDAY, [])


def test_a_ticked_room_takes_the_place_of_what_the_automation_does_there():
    schedule = house()
    erev_shabbos = schedule["days"]["friday"]["automations"][1]
    erev_shabbos["rooms"]["dining"] = {"entities": {"light.dining": {"state": "on"}}}
    got = rooms_of(schedule, FRIDAY, [meal_out(FRIDAY, "night")])
    assert got["erev_shabbos"]["dining"] == DINING_OUT


def test_a_day_with_ticks_of_its_own_uses_those():
    got = rooms_of(house(friday=["succa"]), FRIDAY, [meal_out(FRIDAY, "night")])
    assert got["erev_shabbos"]["succa"] == SUCCA_OUT
    assert "dining" not in got["erev_shabbos"]


def test_a_day_can_tick_no_room_at_all():
    got = rooms_of(house(friday=[]), FRIDAY, [meal_out(FRIDAY, "night")])
    assert got == rooms_of(make_schedule(), FRIDAY, [])


def test_a_ticked_room_with_no_setting_is_left_out():
    assert meal_away_rooms({"meal_away": {"rooms": {"dining": DINING_OUT}, "ticked": ["dining", "den"]}}, {}) == {
        "dining": DINING_OUT
    }
    assert meal_away_rooms({}, {}) == {}
    assert meal_away_rooms({"meal_away": {"rooms": {"dining": DINING_OUT}}}, {}) == {}


def test_on_a_date_with_no_automation_before_the_night_meal_sunset_sets_them():
    """A Yom Tov on Friday has no Erev Shabbos: its Sunset comes before the meal."""
    listed = build(house(), SHAVUOS_ON_FRIDAY, changes=[meal_out(SHAVUOS_ON_FRIDAY, "night")])
    assert listed.day.day_id == "shavuos_1__friday"
    got = {a.id: dict(a.rooms) for a in listed.automations}
    assert got["sunset"]["dining"] == DINING_OUT
    assert "dining" not in got["morning"] and "dining" not in got["night"]


def test_sunset_does_not_set_them_where_erev_shabbos_runs():
    got = rooms_of(house(), FRIDAY, [meal_out(FRIDAY, "night")])
    assert "dining" not in got["sunset"]


def test_sunset_sets_them_where_erev_shabbos_is_switched_off():
    schedule = house()
    schedule["days"]["friday"]["automations"][1]["enabled"] = False
    got = rooms_of(schedule, FRIDAY, [meal_out(FRIDAY, "night")])
    assert got["sunset"]["dining"] == DINING_OUT


def test_the_automation_before_each_meal():
    running = {"morning", "before_day_seuda", "shalosh_seudos", "sunset", "before_night_seuda", "night"}
    assert meal_carriers("shabbos", "day", running) == ("before_day_seuda",)
    assert meal_carriers("shabbos", "shalosh_seudos", running) == ("shalosh_seudos",)
    assert meal_carriers("rosh_hashana_1", "night", running) == ("before_night_seuda",)
    assert meal_carriers("purim", "seuda", {"seuda", "sunset"}) == ("seuda",)
    # Only Sunset stands in, and only for the night meal.
    assert meal_carriers("shabbos", "day", {"morning", "sunset"}) == ()
    assert meal_carriers("shabbos", "night", {"morning"}) == ()


def test_yom_kippur_night_and_tisha_bav_have_no_meal_to_be_away_for():
    running = {"erev_yom_tov", "seuda_hamafsekes", "first_seuda", "sunset"}
    assert meal_carriers("erev_yom_kippur", "night", running) == ()
    assert meal_carriers("erev_yom_kippur__friday", "night", running) == ()
    assert meal_carriers("erev_yom_kippur", "first_seuda", running) == ("first_seuda",)
    assert meal_carriers("erev_tisha_bav", "seuda_hamafsekes", running) == ()
    assert meal_carriers("erev_tisha_bav__shabbos", "night", running) == ()


def test_settings_made_on_the_automation_still_run_and_the_ticked_rooms_come_first():
    schedule = house()
    erev_shabbos = schedule["days"]["friday"]["automations"][1]
    erev_shabbos["when_out"] = {
        "night": {
            "dining": {"entities": {"light.dining": {"state": "on"}}},
            "den": {"entities": {"light.den": {"state": "off"}}},
        }
    }
    got = rooms_of(schedule, FRIDAY, [meal_out(FRIDAY, "night")])
    # A room with no Meal-Away setting in the house's list keeps the one on the automation.
    assert got["erev_shabbos"]["den"] == {"entities": {"light.den": {"state": "off"}}}
    assert got["erev_shabbos"]["dining"] == DINING_OUT
