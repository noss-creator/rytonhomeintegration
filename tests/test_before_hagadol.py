"""The client's choice to run the Shabbos before Shabbos Hagadol like Shabbos Hagadol."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from engine.changes import ChangeError, check_change

from .test_day_list import SOURCE, build, make_schedule

# Shabbos 10 April 2027 is 3 Nisan 5787; Shabbos Hagadol is 17 April.
SHABBOS = date(2027, 4, 10)
FRIDAY = SHABBOS - timedelta(days=1)


def _schedule(before="off", hagadol=True):
    schedule = make_schedule()
    days = schedule["days"]
    days["shabbos_hagadol"] = {**days["shabbos"], "enabled": hagadol}
    days["erev_shabbos_hagadol"] = {**days["friday"], "enabled": hagadol}
    days.pop("shabbos_before_hagadol", None)
    days.pop("erev_shabbos_before_hagadol", None)
    if before != "absent":
        days["shabbos_before_hagadol"] = {**days["shabbos"], "enabled": before == "on"}
        days["erev_shabbos_before_hagadol"] = {**days["friday"], "enabled": before == "on"}
    return schedule


def _choice(first=FRIDAY, last=SHABBOS):
    return {
        "id": "h1", "made_at": "2027-04-04T10:00:00+00:00", "kind": "day_as",
        "day": "shabbos_hagadol", "from": first.isoformat(), "until": last.isoformat(),
        "days": "all",
    }


def test_the_dates_are_what_the_test_takes_them_for():
    assert SOURCE.hebrew_date(SHABBOS).day == 3 and SHABBOS.weekday() == 5


@pytest.mark.parametrize("before", ["off", "absent"])
def test_it_is_a_regular_shabbos_until_the_client_chooses(before):
    schedule = _schedule(before)
    for day, regular in ((FRIDAY, "friday"), (SHABBOS, "shabbos")):
        got = build(schedule, day).day
        assert got.day_id == regular and got.can_be_hagadol and not got.as_hagadol


@pytest.mark.parametrize("before", ["off", "absent"])
def test_the_clients_choice_runs_shabbos_hagadol_and_its_friday(before):
    schedule = _schedule(before)
    friday = build(schedule, FRIDAY, changes=[_choice()]).day
    shabbos = build(schedule, SHABBOS, changes=[_choice()]).day
    assert friday.day_id == "erev_shabbos_hagadol" and friday.as_hagadol
    assert shabbos.day_id == "shabbos_hagadol" and shabbos.as_hagadol


def test_a_day_switched_on_in_the_form_runs_every_year_and_is_not_offered():
    schedule = _schedule("on")
    got = build(schedule, SHABBOS, changes=[_choice()]).day
    assert got.day_id == "shabbos_before_hagadol" and not got.can_be_hagadol and not got.as_hagadol


def test_with_shabbos_hagadol_switched_off_there_is_nothing_to_choose():
    schedule = _schedule("off", hagadol=False)
    got = build(schedule, SHABBOS, changes=[_choice()]).day
    assert got.day_id == "shabbos" and not got.can_be_hagadol


def test_no_other_shabbos_is_changed_or_offered():
    schedule = _schedule("off")
    for weeks in (-2, -1, 1, 2):
        day = SHABBOS + timedelta(weeks=weeks)
        got = build(schedule, day, changes=[_choice(day - timedelta(days=1), day)]).day
        assert not got.can_be_hagadol and not got.as_hagadol
    assert build(schedule, SHABBOS + timedelta(weeks=1)).day.day_id == "shabbos_hagadol"


def test_over_many_years_it_is_offered_on_exactly_one_shabbos_a_year():
    schedule = _schedule("off")
    for year in range(2026, 2046):
        found = []
        day = date(year, 3, 1)
        while day < date(year, 5, 1):
            if day.weekday() in (4, 5):
                try:
                    if build(schedule, day).day.can_be_hagadol:
                        found.append(day)
                except Exception:  # a day the made-up schedule lacks
                    pass
            day += timedelta(days=1)
        shabbosos = [d for d in found if d.weekday() == 5]
        assert len(shabbosos) == 1, (year, found)
        assert 1 <= SOURCE.hebrew_date(shabbosos[0]).day <= 7
        assert all(d == shabbosos[0] - timedelta(days=1) for d in found if d.weekday() == 4)


def test_the_change_is_for_a_friday_and_its_shabbos_only():
    check_change(_choice())
    check_change(_choice(SHABBOS, SHABBOS))
    with pytest.raises(ChangeError):
        check_change(_choice(FRIDAY - timedelta(days=1), SHABBOS))
    with pytest.raises(ChangeError):
        check_change({**_choice(), "day": "shabbos"})
