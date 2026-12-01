"""Sunday, and days the form adds by a Hebrew or English date.

Runs without Home Assistant. An added day, and Sunday, take over only a
date that would otherwise be a plain weekday.
"""

from __future__ import annotations

import copy
from datetime import date, timedelta

import pytest

from engine.day_list import date_matches

from .test_day_list import SOURCE, build, make_schedule

SUNDAY_2027 = date(2027, 6, 13)
MONDAY_2027 = SUNDAY_2027 + timedelta(days=1)


def with_day(schedule, day_id, **entry):
    schedule["days"][day_id] = {**copy.deepcopy(schedule["days"]["weekday"]), **entry}
    for automation in schedule["days"][day_id]["automations"]:
        automation["rooms"] = {"hall": {"scene": f"scene.{day_id}"}}
    return schedule


def test_a_schedule_with_sunday_runs_it_on_a_plain_sunday():
    schedule = with_day(make_schedule(), "sunday")
    assert build(schedule, SUNDAY_2027).day.day_id == "sunday"
    assert build(schedule, MONDAY_2027).day.day_id == "weekday"
    assert build(schedule, SUNDAY_2027).automations[0].rooms["hall"]["scene"] == "scene.sunday"


def test_a_schedule_with_no_sunday_runs_weekday_on_sunday():
    assert build(make_schedule(), SUNDAY_2027).day.day_id == "weekday"


def test_sunday_switched_off_runs_weekday():
    schedule = with_day(make_schedule(), "sunday", enabled=False)
    assert build(schedule, SUNDAY_2027).day.day_id == "weekday"


def test_a_special_day_on_a_sunday_is_still_that_day():
    schedule = with_day(make_schedule(), "sunday")
    # Erev Yom Kippur 2027 is a Sunday.
    assert build(schedule, date(2027, 10, 10)).day.day_id == "erev_yom_kippur"


def test_an_added_english_date_takes_over_a_plain_weekday_every_year():
    schedule = with_day(make_schedule(), "custom_birthday", date={"calendar": "gregorian", "month": 6, "day": 15})
    assert build(schedule, date(2027, 6, 15)).day.day_id == "custom_birthday"
    assert build(schedule, date(2028, 6, 15)).day.day_id == "custom_birthday"  # a Thursday
    # On a Friday it stays Friday.
    assert build(schedule, date(2029, 6, 15)).day.day_id == "friday"
    assert build(schedule, date(2027, 6, 16)).day.day_id == "weekday"


def test_an_added_day_never_takes_over_shabbos_friday_or_yom_tov():
    schedule = make_schedule()
    # Shabbos, Friday, and Shavuos on a Thursday (2028).
    for when in (date(2027, 6, 19), date(2027, 6, 18), date(2028, 5, 31)):
        kept = build(make_schedule(), when).day.day_id
        assert kept != "weekday"
        with_day(schedule, "custom_x", date={"calendar": "gregorian", "month": when.month, "day": when.day})
        assert build(schedule, when).day.day_id == kept


def test_an_added_day_wins_over_sunday():
    schedule = with_day(make_schedule(), "sunday")
    with_day(schedule, "custom_x", date={"calendar": "gregorian", "month": 6, "day": 13})
    assert build(schedule, SUNDAY_2027).day.day_id == "custom_x"


def test_a_day_added_by_its_day_of_the_week_runs_on_each_plain_one():
    schedule = with_day(make_schedule(), "added_monday", date={"calendar": "weekday", "weekday": "monday"})
    assert build(schedule, MONDAY_2027).day.day_id == "added_monday"
    assert build(schedule, MONDAY_2027 + timedelta(days=7)).day.day_id == "added_monday"
    assert build(schedule, MONDAY_2027 + timedelta(days=1)).day.day_id == "weekday"
    assert build(schedule, SUNDAY_2027).day.day_id == "weekday"
    assert build(schedule, MONDAY_2027).automations[0].rooms["hall"]["scene"] == "scene.added_monday"


def test_a_day_of_the_week_never_takes_over_a_special_day():
    # Over ten years, wherever the date is not a plain weekday, it stays what it was.
    plain = make_schedule()
    for name, number in (("monday", 0), ("tuesday", 1), ("wednesday", 2), ("thursday", 3)):
        schedule = with_day(make_schedule(), f"added_{name}", date={"calendar": "weekday", "weekday": name})
        when = date(2027, 1, 1)
        taken = kept = 0
        while when < date(2037, 1, 1):
            if when.weekday() == number:
                usual = build(plain, when).day.day_id
                now = build(schedule, when).day.day_id
                if usual == "weekday":
                    assert now == f"added_{name}", when
                    taken += 1
                else:
                    assert now == usual, when
                    kept += 1
            when += timedelta(days=1)
        assert taken > 400 and kept > 0


def test_a_day_added_by_its_date_wins_over_one_added_by_its_day_of_the_week():
    # 14 June 2027 is a Monday. The order they are held in does not matter.
    by_date = {"calendar": "gregorian", "month": 6, "day": 14}
    by_week = {"calendar": "weekday", "weekday": "monday"}
    first = with_day(with_day(make_schedule(), "added_week", date=by_week), "added_date", date=by_date)
    second = with_day(with_day(make_schedule(), "added_date", date=by_date), "added_week", date=by_week)
    for schedule in (first, second):
        assert build(schedule, MONDAY_2027).day.day_id == "added_date"
        assert build(schedule, MONDAY_2027 + timedelta(days=7)).day.day_id == "added_week"


def test_a_day_of_the_week_switched_off_runs_weekday():
    schedule = with_day(
        make_schedule(), "added_monday", date={"calendar": "weekday", "weekday": "monday"}, enabled=False
    )
    assert build(schedule, MONDAY_2027).day.day_id == "weekday"


@pytest.mark.parametrize("weekday", [None, 0, "sunday", "friday", "shabbos", "Monday", ""])
def test_a_day_of_the_week_that_is_not_understood_matches_nothing(weekday):
    spec = {"calendar": "weekday", "weekday": weekday}
    for offset in range(7):
        assert not date_matches(spec, SUNDAY_2027 + timedelta(days=offset), SOURCE)


def test_an_added_day_switched_off_gives_way():
    schedule = with_day(make_schedule(), "custom_x", date={"calendar": "gregorian", "month": 6, "day": 15}, enabled=False)
    assert build(schedule, date(2027, 6, 15)).day.day_id == "weekday"


def test_an_added_hebrew_date():
    day = date(2027, 6, 15)
    hebrew = SOURCE.hebrew_date(day)
    spec = {"calendar": "hebrew", "month": hebrew.month, "day": hebrew.day}
    assert date_matches(spec, day, SOURCE)
    assert not date_matches(spec, day + timedelta(days=1), SOURCE)
    schedule = with_day(make_schedule(), "custom_yahrzeit", date=spec)
    assert build(schedule, day).day.day_id == "custom_yahrzeit"


def _find(month, day_of_month, years=range(2026, 2034)):
    """Every date in those years whose Hebrew date is the one asked for."""
    found = []
    day = date(years.start, 1, 1)
    while day.year < years.stop:
        hebrew = SOURCE.hebrew_date(day)
        if hebrew.month == month and hebrew.day == day_of_month:
            found.append(day)
        day += timedelta(days=1)
    return found


def test_a_hebrew_30th_falls_on_the_1st_in_a_year_with_29_days():
    spec = {"calendar": "hebrew", "month": "cheshvan", "day": 30}
    long_years = {d.year for d in _find("cheshvan", 30)}
    for first in _find("kislev", 1):
        before = SOURCE.hebrew_date(first - timedelta(days=1))
        assert date_matches(spec, first, SOURCE) == (before.day == 29)
    assert long_years  # some years do have 30 Cheshvan, and then it is that date
    for thirtieth in _find("cheshvan", 30):
        assert date_matches(spec, thirtieth, SOURCE)


def test_adar_is_adar_ii_in_a_leap_year_and_adar_i_is_adar_in_a_regular_one():
    adar = {"calendar": "hebrew", "month": "adar", "day": 10}
    adar_1 = {"calendar": "hebrew", "month": "adar_1", "day": 10}
    for day in _find("adar_2", 10):
        assert date_matches(adar, day, SOURCE)
        assert not date_matches(adar_1, day, SOURCE)
    for day in _find("adar_1", 10):
        assert date_matches(adar_1, day, SOURCE)
        assert not date_matches(adar, day, SOURCE)
    for day in _find("adar", 10):
        assert date_matches(adar, day, SOURCE)
        assert date_matches(adar_1, day, SOURCE)


def test_29_february_falls_on_1_march_in_other_years():
    spec = {"calendar": "gregorian", "month": 2, "day": 29}
    assert date_matches(spec, date(2028, 2, 29), SOURCE)
    assert not date_matches(spec, date(2028, 3, 1), SOURCE)
    assert date_matches(spec, date(2027, 3, 1), SOURCE)
    assert not date_matches(spec, date(2027, 2, 28), SOURCE)


@pytest.mark.parametrize("spec", [{}, {"calendar": "hebrew"}, {"calendar": "lunar", "month": 1, "day": 1}, {"calendar": "gregorian", "month": "x", "day": 1}])
def test_an_added_day_not_understood_matches_nothing(spec):
    assert not date_matches(spec, date(2027, 6, 15), SOURCE)
