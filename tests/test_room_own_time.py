"""A room with a time of its own on an automation other than Night and Morning.

Runs without Home Assistant. Uses the pretend house of test_day_list: every
day has Morning at 07:00, Sunset at 18:00 and Night at 23:00, each turning
on one scene in the hall. The rollover is 04:00.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from .test_day_list import TUESDAY, at, build, make_schedule


def rooms_at(day_list):
    return [(a.id, a.time, sorted(a.rooms)) for a in day_list.automations]


def automation(schedule, automation_id, day_id="weekday"):
    return next(a for a in schedule["days"][day_id]["automations"] if a["id"] == automation_id)


def timed(room_time, room="hall", **more):
    """The pretend house with a room's Sunset at its own time."""
    schedule = make_schedule()
    automation(schedule, "sunset")["room_times"] = {room: room_time}
    return build(schedule, TUESDAY, **more)


USUAL = [
    ("morning", at(TUESDAY, "07:00"), ["hall"]),
    ("sunset", at(TUESDAY, "18:00"), ["hall"]),
    ("night", at(TUESDAY, "23:00"), ["hall"]),
]


def test_with_no_room_times_the_list_is_as_it_was():
    schedule = make_schedule()
    automation(schedule, "sunset")["room_times"] = {}
    assert build(schedule, TUESDAY) == build(make_schedule(), TUESDAY)


def test_a_room_runs_the_automation_later_by_minutes():
    got = timed({"minutes": 60})
    assert rooms_at(got) == [
        ("morning", at(TUESDAY, "07:00"), ["hall"]),
        # The house's Sunset no longer runs in that room.
        ("sunset", at(TUESDAY, "18:00"), []),
        ("sunset#room:hall", at(TUESDAY, "19:00"), ["hall"]),
        ("night", at(TUESDAY, "23:00"), ["hall"]),
    ]
    own = next(a for a in got.automations if a.id == "sunset#room:hall")
    usual = next(a for a in build(make_schedule(), TUESDAY).automations if a.id == "sunset")
    assert own.rooms == {"hall": usual.rooms["hall"]}
    assert own.part_of == "sunset"
    assert own.name == usual.name


def test_a_room_runs_the_automation_earlier_by_minutes():
    assert ("sunset#room:hall", at(TUESDAY, "17:30"), ["hall"]) in rooms_at(timed({"minutes": -30}))


def test_a_room_runs_the_automation_at_a_clock_time():
    assert ("sunset#room:hall", at(TUESDAY, "20:15"), ["hall"]) in rooms_at(timed({"at": "20:15"}))


def test_the_automations_in_between_still_run_in_the_room():
    """Unlike Night and Morning, nothing else skips the room."""
    got = timed({"at": "23:30"})
    assert rooms_at(got) == [
        ("morning", at(TUESDAY, "07:00"), ["hall"]),
        ("sunset", at(TUESDAY, "18:00"), []),
        ("night", at(TUESDAY, "23:00"), ["hall"]),
        ("sunset#room:hall", at(TUESDAY, "23:30"), ["hall"]),
    ]
    early = timed({"at": "06:00"})
    assert rooms_at(early)[:2] == [
        ("sunset#room:hall", at(TUESDAY, "06:00"), ["hall"]),
        ("morning", at(TUESDAY, "07:00"), ["hall"]),
    ]


@pytest.mark.parametrize(
    "room_time",
    [
        {"at": "04:00"},
        {"at": "18:00"},  # the automation's own time
        {"minutes": 0},
        {"minutes": 721},
        {"minutes": -900},
        {"at": "nonsense"},
        "19:00",
        None,
    ],
)
def test_a_time_that_does_not_fit_is_ignored(room_time):
    assert rooms_at(timed(room_time)) == USUAL


def test_just_before_the_day_starts_over_fits():
    """03:59 is the end of this day, a minute before the next one starts."""
    got = rooms_at(timed({"at": "03:59"}))
    assert got[-1] == ("sunset#room:hall", at(TUESDAY + timedelta(days=1), "03:59"), ["hall"])


def test_a_room_the_automation_sets_nothing_in_is_ignored():
    assert rooms_at(timed({"minutes": 60}, room="attic")) == USUAL


def test_an_automation_switched_off_moves_nothing():
    schedule = make_schedule()
    sunset = automation(schedule, "sunset")
    sunset["room_times"] = {"hall": {"minutes": 60}}
    sunset["enabled"] = False
    assert [a.id for a in build(schedule, TUESDAY).automations] == ["morning", "night"]


def test_night_and_morning_keep_their_own_rules():
    schedule = make_schedule()
    automation(schedule, "night")["room_times"] = {"hall": {"minutes": -60}}
    ids = [a.id for a in build(schedule, TUESDAY).automations]
    assert "night#room:hall" not in ids
    assert any(i.startswith("night#") for i in ids)
