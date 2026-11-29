"""Changing one room of one automation on one date, from the room's page.

Runs without Home Assistant. Uses the pretend house of test_day_list, with
the study set like the hall: Morning 07:00, Sunset 18:00, Night 23:00.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from engine.changes import ChangeError, check_change

from .test_changes import change
from .test_day_list import TUESDAY, at, build, make_schedule

LAMP_ON = {"state": "on", "brightness_pct": 40}


def house():
    schedule = make_schedule()
    for entry in schedule["days"].values():
        for automation in entry.get("automations", ()):
            if "hall" in automation.get("rooms", {}):
                automation["rooms"]["study"] = automation["rooms"]["hall"]
    return schedule


def rooms(day_list):
    return [(a.id, a.time, sorted(a.rooms)) for a in day_list.automations]


def room(automation="sunset", **more):
    return change("room", automation=automation, room="study", **more)


def test_a_room_left_out_of_one_automation_stays_as_the_one_before_left_it():
    got = build(house(), TUESDAY, changes=[room(suspend=True)])
    assert rooms(got) == [
        ("morning", at(TUESDAY, "07:00"), ["hall", "study"]),
        ("sunset", at(TUESDAY, "18:00"), ["hall"]),
        ("night", at(TUESDAY, "23:00"), ["hall", "study"]),
    ]
    assert got.skipped_changes == ()


def test_a_room_can_have_one_automation_at_a_time_of_its_own():
    got = build(house(), TUESDAY, changes=[room(at="20:15")])
    assert rooms(got) == [
        ("morning", at(TUESDAY, "07:00"), ["hall", "study"]),
        ("sunset", at(TUESDAY, "18:00"), ["hall"]),
        ("sunset#room:study", at(TUESDAY, "20:15"), ["study"]),
        ("night", at(TUESDAY, "23:00"), ["hall", "study"]),
    ]
    moved = got.automations[2]
    assert moved.part_of == "sunset"
    assert moved.rooms["study"] == build(house(), TUESDAY).automations[1].rooms["study"]


def test_its_entities_and_its_time_can_change_together():
    got = build(house(), TUESDAY, changes=[room(at="17:00", entities={"light.study": LAMP_ON})])
    moved = next(a for a in got.automations if a.id == "sunset#room:study")
    assert moved.time == at(TUESDAY, "17:00")
    assert moved.rooms["study"]["entities"]["light.study"] == LAMP_ON


def test_a_change_from_a_line_is_for_that_date_only():
    got = build(house(), TUESDAY + timedelta(days=1), changes=[room(suspend=True)])
    assert rooms(got) == rooms(build(house(), TUESDAY + timedelta(days=1)))


def test_a_clock_time_is_in_the_house_day_from_the_rollover_to_the_next():
    # After 04:00 is that day; before it, the end of that night.
    early = build(house(), TUESDAY, changes=[room(at="05:00")])
    assert ("sunset#room:study", at(TUESDAY, "05:00"), ["study"]) in rooms(early)
    late = build(house(), TUESDAY, changes=[room(at="01:30")])
    assert ("sunset#room:study", at(TUESDAY + timedelta(days=1), "01:30"), ["study"]) in rooms(late)


def test_a_room_the_automation_does_not_set_is_not_moved():
    got = build(house(), TUESDAY, changes=[change("room", automation="sunset", room="attic", at="20:00")])
    assert rooms(got) == rooms(build(house(), TUESDAY))


def test_a_room_change_is_checked():
    check_change(room(suspend=True))
    check_change(room(at="20:00"))
    check_change(room(entities={"light.study": LAMP_ON}))
    for bad in (
        room(),  # nothing to do
        room(suspend="yes"),
        room(at="8pm"),
        room(at="20:00", suspend=True),
    ):
        with pytest.raises(ChangeError):
            check_change(bad)
