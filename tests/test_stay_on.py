"""A light that would go off and back on within so many minutes stays on.

Runs without Home Assistant. Uses the pretend house of test_day_list: every
day has Morning at 07:00, Sunset at 18:00 and Night at 23:00. The rollover
is 04:00. Here the three automations are given entities of their own.
"""

from __future__ import annotations

from .test_day_list import TUESDAY, build, make_schedule

LAMP = "light.lamp"
ON = {"state": "on", "brightness_pct": 100}
OFF = {"state": "off"}


def house(minutes, *settings, clocks=("07:00", "18:00", "18:10")):
    """Morning, Sunset and Night at ``clocks``, each setting the hall as given."""
    schedule = make_schedule()
    if minutes is not None:
        schedule["settings"]["stay_on_minutes"] = minutes
    automations = schedule["days"]["weekday"]["automations"]
    for automation, clock, entities in zip(automations, clocks, settings):
        automation["time"] = {"kind": "clock", "at": clock}
        automation["rooms"] = {"hall": {"entities": dict(entities)}} if entities is not None else {}
    return schedule


def hall(schedule, automation_id="sunset"):
    listed = build(schedule, TUESDAY)
    found = next(a for a in listed.automations if a.id == automation_id)
    return found.rooms.get("hall", {}).get("entities")


def test_with_the_setting_off_the_light_goes_off():
    for minutes in (None, 0, -5, True, "15"):
        assert hall(house(minutes, {LAMP: ON}, {LAMP: OFF}, {LAMP: ON})) == {LAMP: OFF}


def test_a_light_that_comes_back_on_in_time_does_not_go_off():
    schedule = house(15, {LAMP: ON}, {LAMP: OFF, "switch.fan": OFF}, {LAMP: ON})
    # The rest of what the automation does is untouched.
    assert hall(schedule) == {"switch.fan": OFF}
    assert hall(schedule, "night") == {LAMP: ON}


def test_exactly_the_minutes_still_counts():
    assert hall(house(10, {}, {LAMP: OFF}, {LAMP: ON})) == {}


def test_a_light_that_comes_back_on_later_than_that_goes_off():
    assert hall(house(9, {}, {LAMP: OFF}, {LAMP: ON})) == {LAMP: OFF}


def test_only_lights_stay_on():
    off = {"switch.fan": OFF, "fan.ceiling": OFF}
    assert hall(house(15, {}, off, {"switch.fan": ON, "fan.ceiling": ON})) == off


def test_a_light_that_is_next_switched_off_again_goes_off():
    assert hall(house(15, {}, {LAMP: OFF}, {LAMP: OFF})) == {LAMP: OFF}


def test_another_light_coming_on_does_not_keep_this_one_on():
    assert hall(house(15, {}, {LAMP: OFF}, {"light.other": ON})) == {LAMP: OFF}


def test_the_next_automation_that_sets_the_light_decides():
    """Off, off again, then on: the second off stays on, the first does not."""
    clocks = ("18:00", "18:05", "18:10")
    schedule = house(7, {LAMP: OFF}, {LAMP: OFF}, {LAMP: ON}, clocks=clocks)
    assert hall(schedule, "morning") == {LAMP: OFF}
    assert hall(schedule, "sunset") == {}


def test_an_automation_in_between_that_leaves_the_light_is_passed_over():
    clocks = ("18:00", "18:05", "18:10")
    schedule = house(15, {LAMP: OFF}, {"switch.fan": ON}, {LAMP: ON}, clocks=clocks)
    assert hall(schedule, "morning") == {}


def test_a_blink_in_between_is_passed_over():
    clocks = ("18:00", "18:05", "18:10")
    schedule = house(15, {LAMP: OFF}, {LAMP: {"blink": True}}, {LAMP: ON}, clocks=clocks)
    assert hall(schedule, "morning") == {}


def test_a_cycle_starting_does_not_count_as_on():
    cycle = {"cycle": {"on_minutes": 5, "off_minutes": 5, "for_minutes": 30}}
    assert hall(house(15, {}, {LAMP: OFF}, {LAMP: cycle})) == {LAMP: OFF}


def test_a_cycle_in_between_ends_the_search():
    """Off, a cycle, then on: the cycle is what sets the light next, so it goes off."""
    cycle = {"cycle": {"on_minutes": 1, "off_minutes": 1, "for_minutes": 2}}
    clocks = ("18:00", "18:05", "18:10")
    schedule = house(15, {LAMP: OFF}, {LAMP: cycle}, {LAMP: ON}, clocks=clocks)
    assert hall(schedule, "morning") == {LAMP: OFF}


def test_the_light_coming_on_in_another_room_counts():
    schedule = house(15, {}, {LAMP: OFF}, None)
    night = schedule["days"]["weekday"]["automations"][2]
    night["rooms"] = {"study": {"entities": {LAMP: ON}}}
    assert hall(schedule) == {}


def test_a_scene_made_in_the_form_is_read_as_its_entities():
    schedule = house(15, {}, None, {LAMP: ON})
    schedule["scenes"] = [
        {"id": "ryton_dark", "name": "Dark", "room": "hall",
         "entities": {LAMP: OFF, "light.other": OFF}},
    ]
    schedule["days"]["weekday"]["automations"][1]["rooms"] = {"hall": {"scene": "scene.ryton_dark"}}
    listed = build(schedule, TUESDAY)
    sunset = next(a for a in listed.automations if a.id == "sunset")
    # The scene is run as its entities, without the light that stays on.
    assert sunset.rooms == {"hall": {"entities": {"light.other": OFF}}}


def test_a_light_switched_on_by_a_form_scene_counts():
    schedule = house(15, {}, {LAMP: OFF}, None)
    schedule["scenes"] = [
        {"id": "ryton_bright", "name": "Bright", "room": "hall", "entities": {LAMP: ON}},
    ]
    schedule["days"]["weekday"]["automations"][2]["rooms"] = {"hall": {"scene": "scene.ryton_bright"}}
    assert hall(schedule) == {}


def test_a_list_with_nothing_to_keep_on_is_as_it_was():
    plain = house(None, {LAMP: ON}, {LAMP: OFF}, {LAMP: OFF})
    with_setting = house(15, {LAMP: ON}, {LAMP: OFF}, {LAMP: OFF})
    assert build(with_setting, TUESDAY).automations == build(plain, TUESDAY).automations


def test_a_light_dimmed_only_if_on_in_between_is_passed_over():
    clocks = ("18:00", "18:05", "18:10")
    dim = {"when_on": "lower", "brightness_pct": 60}
    schedule = house(15, {LAMP: OFF}, {LAMP: dim}, {LAMP: ON}, clocks=clocks)
    assert hall(schedule, "morning") == {}
    assert hall(schedule, "sunset") == {LAMP: dim}


def test_a_light_dimmed_only_if_on_does_not_keep_one_on():
    dim = {"when_on": "lower", "brightness_pct": 60}
    assert hall(house(15, {}, {LAMP: OFF}, {LAMP: dim})) == {LAMP: OFF}
