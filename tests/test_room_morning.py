"""A room with a Morning time of its own, given by the schedule.

Runs without Home Assistant. Uses the pretend house of test_day_list: every
day has Morning at 07:00, Sunset at 18:00 and Night at 23:00, each turning
on one scene in the hall. The rollover is 04:00.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from .test_day_list import FRIDAY, TUESDAY, at, build, make_schedule


def rooms_at(day_list):
    return [(a.id, a.time, sorted(a.rooms)) for a in day_list.automations]


def automation(schedule, automation_id, day_id="weekday"):
    return next(a for a in schedule["days"][day_id]["automations"] if a["id"] == automation_id)


def timed(room_time, day=TUESDAY, day_id="weekday", room="hall", **more):
    """The pretend house with a room's Morning at its own time."""
    schedule = make_schedule()
    automation(schedule, "morning", day_id)["room_times"] = {room: room_time}
    return build(schedule, day, **more)


def test_with_no_room_times_the_list_is_as_it_was():
    schedule = make_schedule()
    automation(schedule, "morning")["room_times"] = {}
    assert build(schedule, TUESDAY) == build(make_schedule(), TUESDAY)
    assert build(make_schedule(), TUESDAY).morning_usual == at(TUESDAY, "07:00")
    assert build(make_schedule(), TUESDAY).morning_rooms == {}


def test_a_rooms_morning_can_be_earlier():
    got = timed({"minutes": -60})
    assert rooms_at(got) == [
        ("morning#own:hall", at(TUESDAY, "06:00"), ["hall"]),
        # The house's Morning no longer runs in that room.
        ("morning", at(TUESDAY, "07:00"), []),
        ("sunset", at(TUESDAY, "18:00"), ["hall"]),
        ("night", at(TUESDAY, "23:00"), ["hall"]),
    ]
    own = got.automations[0]
    usual = next(a for a in build(make_schedule(), TUESDAY).automations if a.id == "morning")
    assert own.rooms == {"hall": usual.rooms["hall"]}
    assert own.part_of == "morning"
    assert own.name == "Morning, the room's own time"
    assert got.morning_rooms == {"hall": at(TUESDAY, "06:00")}
    assert got.morning_usual == at(TUESDAY, "07:00")


def test_a_rooms_morning_can_be_later():
    got = timed({"minutes": 90})
    assert rooms_at(got) == [
        ("morning", at(TUESDAY, "07:00"), []),
        ("morning#own:hall", at(TUESDAY, "08:30"), ["hall"]),
        ("sunset", at(TUESDAY, "18:00"), ["hall"]),
        ("night", at(TUESDAY, "23:00"), ["hall"]),
    ]


def test_a_rooms_morning_can_be_a_clock_time():
    got = timed({"at": "09:15"})
    assert ("morning#own:hall", at(TUESDAY, "09:15"), ["hall"]) in rooms_at(got)
    got = timed({"at": "05:00"})
    assert rooms_at(got)[0] == ("morning#own:hall", at(TUESDAY, "05:00"), ["hall"])


def test_automations_between_the_houses_morning_and_a_later_one_skip_the_room():
    schedule = make_schedule()
    automation(schedule, "morning")["room_times"] = {"hall": {"at": "19:00"}}
    got = build(schedule, TUESDAY)
    assert rooms_at(got) == [
        ("morning", at(TUESDAY, "07:00"), []),
        # The room is still as the night left it.
        ("sunset", at(TUESDAY, "18:00"), []),
        ("morning#own:hall", at(TUESDAY, "19:00"), ["hall"]),
        ("night", at(TUESDAY, "23:00"), ["hall"]),
    ]


def test_an_earlier_morning_leaves_the_rest_of_the_day_alone():
    got = timed({"minutes": -120})
    assert [found for found in rooms_at(got) if found[0] in ("sunset", "night")] == [
        ("sunset", at(TUESDAY, "18:00"), ["hall"]),
        ("night", at(TUESDAY, "23:00"), ["hall"]),
    ]


@pytest.mark.parametrize(
    "room_time",
    [
        {"minutes": -181},  # before the day's start, 04:00
        {"minutes": -180},  # at the day's start
        {"at": "03:30"},  # after midnight: past Night
        {"at": "23:00"},  # at Night
        {"at": "23:30"},
        {"minutes": 720},  # 19:00 is fine; see below
        {"at": "07:00"},  # Morning's own time
        {"minutes": 0},
        {"minutes": 721},
        {"minutes": "60"},
        {"at": "25:00"},
        {"minutes": 60, "at": "08:00"},
        {},
        None,
        "08:00",
    ],
)
def test_a_time_that_does_not_fit_is_ignored(room_time):
    got = timed(room_time)
    if room_time == {"minutes": 720}:
        assert got.morning_rooms == {"hall": at(TUESDAY, "19:00")}
        return
    assert got == build(make_schedule(), TUESDAY)
    assert got.morning_rooms == {}


def test_just_after_the_days_start_fits():
    got = timed({"minutes": -179})
    assert got.morning_rooms == {"hall": at(TUESDAY, "04:01")}


def test_on_a_date_with_no_night_it_can_run_up_to_the_rollover():
    schedule = make_schedule()
    day = schedule["days"]["weekday"]
    day["automations"] = [a for a in day["automations"] if a["id"] != "night"]
    automation(schedule, "morning")["room_times"] = {"hall": {"at": "01:00"}}
    got = build(schedule, TUESDAY)
    assert got.morning_rooms == {"hall": at(TUESDAY, "01:00", 1)}
    automation(schedule, "morning")["room_times"] = {"hall": {"at": "04:00"}}
    assert build(schedule, TUESDAY).morning_rooms == {}


def test_a_room_morning_sets_nothing_in_keeps_its_time_for_climate():
    got = timed({"minutes": 45}, room="study")
    assert rooms_at(got) == rooms_at(build(make_schedule(), TUESDAY))
    assert got.morning_rooms == {"study": at(TUESDAY, "07:45")}


def test_it_belongs_to_its_own_day_only():
    """There is no fallback between days: Friday has no such time."""
    schedule = make_schedule()
    automation(schedule, "morning")["room_times"] = {"hall": {"minutes": 60}}
    assert build(schedule, FRIDAY).morning_rooms == {}
    assert build(schedule, FRIDAY) == build(make_schedule(), FRIDAY)
    automation(schedule, "morning", "friday")["room_times"] = {"hall": {"minutes": -30}}
    assert build(schedule, FRIDAY).morning_rooms == {"hall": at(FRIDAY, "06:30")}
    assert build(schedule, TUESDAY).morning_rooms == {"hall": at(TUESDAY, "08:00")}


def test_a_morning_switched_off_has_no_room_times():
    schedule = make_schedule()
    morning = automation(schedule, "morning")
    morning["room_times"] = {"hall": {"minutes": 60}}
    morning["enabled"] = False
    got = build(schedule, TUESDAY)
    assert got.morning_usual is None
    assert got.morning_rooms == {}
    assert [a.id for a in got.automations] == ["sunset", "night"]


def test_a_rooms_time_on_another_automation_is_not_its_morning():
    """Since 0.37.0 any automation can have room_times (test_room_own_time)."""
    schedule = make_schedule()
    automation(schedule, "sunset")["room_times"] = {"hall": {"minutes": 60}}
    got = build(schedule, TUESDAY)
    assert got.morning_rooms == {}
    assert got.night_rooms == {}


def test_a_rooms_own_night_and_morning_together():
    schedule = make_schedule()
    automation(schedule, "morning")["room_times"] = {"hall": {"minutes": 30}}
    automation(schedule, "night")["room_times"] = {"hall": {"minutes": -60}}
    got = build(schedule, TUESDAY)
    assert rooms_at(got) == [
        ("morning", at(TUESDAY, "07:00"), []),
        ("morning#own:hall", at(TUESDAY, "07:30"), ["hall"]),
        ("sunset", at(TUESDAY, "18:00"), ["hall"]),
        ("night#own:hall", at(TUESDAY, "22:00"), ["hall"]),
        ("night", at(TUESDAY, "23:00"), []),
    ]
    assert got.night_rooms == {"hall": at(TUESDAY, "22:00")}
    assert got.morning_rooms == {"hall": at(TUESDAY, "07:30")}


def test_it_follows_a_change_to_mornings_time():
    """Minutes are counted from Morning as it runs that date."""
    schedule = make_schedule()
    automation(schedule, "morning")["time"] = {"kind": "clock", "at": "08:00"}
    automation(schedule, "morning")["room_times"] = {"hall": {"minutes": 30}}
    got = build(schedule, TUESDAY)
    assert got.morning_rooms == {"hall": at(TUESDAY, "08:30")}


def test_every_day_of_a_year_builds_with_a_rooms_morning():
    schedule = make_schedule()
    for day in schedule["days"].values():
        for one in day["automations"]:
            if one["id"] == "morning":
                one["room_times"] = {"hall": {"minutes": 45}}
    day = TUESDAY
    for _ in range(366):
        got = build(schedule, day)
        ids = [a.id for a in got.automations]
        if "morning" in ids and got.morning_rooms:
            own = next(a for a in got.automations if a.id == "morning#own:hall")
            assert own.time == got.morning_usual + timedelta(minutes=45)
            assert "hall" not in next(a for a in got.automations if a.id == "morning").rooms
        day += timedelta(days=1)


def _time_change(automation_id, **how):
    from .test_changes import change

    return change("time", automation=automation_id, **how)


def test_a_change_to_the_houses_time_leaves_a_rooms_own_line():
    """Each line is changed by itself (Nosson, 22 December 2026)."""
    schedule = make_schedule()
    automation(schedule, "morning")["room_times"] = {"hall": {"minutes": -60}}
    automation(schedule, "night")["room_times"] = {"hall": {"minutes": -30}}
    automation(schedule, "sunset")["room_times"] = {"hall": {"minutes": 20}}
    usual = {a.id: a.time for a in build(schedule, TUESDAY).automations}
    for moved_id in ("morning", "night", "sunset"):
        got = build(schedule, TUESDAY, changes=[_time_change(moved_id, shift_minutes=15)])
        now = {a.id: a.time for a in got.automations}
        assert now[moved_id] == usual[moved_id] + timedelta(minutes=15)
        assert {k: v for k, v in now.items() if k != moved_id} == {
            k: v for k, v in usual.items() if k != moved_id
        }


def test_a_change_to_a_rooms_own_line_moves_only_that_line():
    schedule = make_schedule()
    automation(schedule, "morning")["room_times"] = {"hall": {"minutes": -60}}
    automation(schedule, "night")["room_times"] = {"hall": {"minutes": -30}}
    automation(schedule, "sunset")["room_times"] = {"hall": {"minutes": 20}}
    usual = {a.id: a.time for a in build(schedule, TUESDAY).automations}
    for line in ("morning#own:hall", "night#own:hall", "sunset#room:hall"):
        got = build(schedule, TUESDAY, changes=[_time_change(line, shift_minutes=-10)])
        now = {a.id: a.time for a in got.automations}
        assert now[line] == usual[line] - timedelta(minutes=10)
        assert {k: v for k, v in now.items() if k != line} == {
            k: v for k, v in usual.items() if k != line
        }
        moved = next(a for a in got.automations if a.id == line)
        assert moved.usual == usual[line]
        assert got.skipped_changes == ()
    got = build(schedule, TUESDAY, changes=[_time_change("night#own:hall", time={"kind": "clock", "at": "21:40"})])
    assert next(a for a in got.automations if a.id == "night#own:hall").time == at(TUESDAY, "21:40")
    # A line the date does not have is skipped, and nothing moves.
    got = build(schedule, TUESDAY, changes=[_time_change("night#own:den", shift_minutes=5)])
    assert {a.id: a.time for a in got.automations} == usual
    assert [why for _, why in got.skipped_changes] == ["This day has no such automation"]
