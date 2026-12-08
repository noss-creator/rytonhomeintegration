"""The legal holidays, and a date run as Sunday."""

from datetime import date, timedelta

from engine.day_list import resolve_schedule_day
from engine.legal_holidays import is_legal_holiday

from .test_day_list import SOURCE, at, build, make_schedule, times


def _holidays(year):
    first = date(year, 1, 1)
    return [
        first + timedelta(days=n)
        for n in range(366)
        if (first + timedelta(days=n)).year == year and is_legal_holiday(first + timedelta(days=n))
    ]


def test_the_holidays_of_2027():
    assert _holidays(2027) == [
        date(2027, 1, 1),  # New Year's Day, a Friday
        date(2027, 1, 18),  # Martin Luther King Day
        date(2027, 2, 15),  # Presidents' Day
        date(2027, 5, 31),  # Memorial Day
        date(2027, 6, 18),  # Juneteenth is on Shabbos: the Friday
        date(2027, 6, 19),
        date(2027, 7, 4),  # Independence Day is on Sunday
        date(2027, 7, 5),  # and the Monday is had off
        date(2027, 9, 6),  # Labor Day
        date(2027, 10, 11),  # Columbus Day
        date(2027, 11, 11),  # Veterans Day
        date(2027, 11, 25),  # Thanksgiving
        date(2027, 12, 24),  # Christmas is on Shabbos: the Friday
        date(2027, 12, 25),
        date(2027, 12, 31),  # New Year's Day 2028 is on Shabbos: the Friday
    ]


def test_every_year_has_each_holiday_once_on_a_day_off():
    for year in range(2024, 2060):
        found = _holidays(year)
        # Eleven holidays; one on a weekend is counted with its day off.
        on_weekdays = [day for day in found if day.weekday() < 5]
        assert 10 <= len(on_weekdays) <= 12, (year, found)
        assert date(year, 11, 22) <= next(d for d in found if d.month == 11 and d.weekday() == 3 and d.day > 11) <= date(year, 11, 28)


def _with_sunday(schedule):
    weekday = schedule["days"]["weekday"]
    schedule["days"]["sunday"] = {
        "enabled": True,
        "automations": [
            {**automation, "time": {"kind": "clock", "at": "09:30"}}
            if automation["id"] == "morning"
            else automation
            for automation in weekday["automations"]
        ],
    }
    return schedule


LABOR_DAY = date(2027, 9, 6)
A_MONDAY = date(2027, 8, 30)


def test_a_legal_holiday_runs_sunday_where_the_house_has_it_on():
    schedule = _with_sunday(make_schedule())
    assert build(schedule, LABOR_DAY).day.day_id == "weekday"
    schedule["settings"]["legal_holidays"] = True
    got = build(schedule, LABOR_DAY)
    assert got.day.day_id == "sunday" and got.day.as_sunday == "holiday"
    assert ("morning", at(LABOR_DAY, "09:30")) in times(got)
    assert build(schedule, A_MONDAY).day.day_id == "weekday"
    # With Sunday switched off, the holiday is a weekday.
    schedule["days"]["sunday"]["enabled"] = False
    assert build(schedule, LABOR_DAY).day.day_id == "weekday"


def test_a_holiday_friday_has_sundays_morning_only():
    schedule = _with_sunday(make_schedule())
    schedule["settings"]["legal_holidays"] = True
    friday = date(2027, 12, 24)
    usual = build({**schedule, "settings": {**schedule["settings"], "legal_holidays": False}}, friday)
    got = build(schedule, friday)
    assert got.day.day_id == usual.day.day_id == "friday"
    assert got.day.sunday_morning and not usual.day.sunday_morning
    assert ("morning", at(friday, "09:30")) in times(got)
    assert [t for t in times(got) if t[0] != "morning"] == [t for t in times(usual) if t[0] != "morning"]


def test_a_holiday_never_takes_over_a_special_day():
    schedule = _with_sunday(make_schedule())
    schedule["settings"]["legal_holidays"] = True
    for offset in range(366 * 3):
        day = date(2026, 1, 1) + timedelta(days=offset)
        plain = resolve_schedule_day(make_schedule(), day, SOURCE)
        got = resolve_schedule_day(schedule, day, SOURCE)
        if got.day_id != plain.day_id:
            assert plain.day_id == "weekday" and got.day_id == "sunday", day
            assert is_legal_holiday(day) or day.weekday() == 6, day


def _as_sunday(day):
    return {
        "id": "s1", "made_at": "2027-08-01T10:00:00+00:00", "kind": "day_as", "day": "sunday",
        "from": day.isoformat(), "until": day.isoformat(), "days": "all",
    }


def test_the_client_can_run_a_weekday_as_sunday():
    schedule = _with_sunday(make_schedule())
    got = build(schedule, A_MONDAY, changes=[_as_sunday(A_MONDAY)])
    assert got.day.day_id == "sunday" and got.day.as_sunday == "client" and got.day.can_be_sunday
    assert ("morning", at(A_MONDAY, "09:30")) in times(got)
    usual = build(schedule, A_MONDAY)
    assert usual.day.day_id == "weekday" and usual.day.can_be_sunday and usual.day.as_sunday is None
    # The day after is not touched.
    assert build(schedule, A_MONDAY + timedelta(days=1), changes=[_as_sunday(A_MONDAY)]).day.day_id == "weekday"


def test_the_clients_friday_has_sundays_morning_only():
    schedule = _with_sunday(make_schedule())
    friday = date(2027, 9, 3)
    usual = build(schedule, friday)
    got = build(schedule, friday, changes=[_as_sunday(friday)])
    assert got.day.day_id == "friday" and got.day.sunday_morning
    assert ("morning", at(friday, "09:30")) in times(got)
    assert [t for t in times(got) if t[0] != "morning"] == [t for t in times(usual) if t[0] != "morning"]


def test_shabbos_and_special_days_cannot_be_run_as_sunday():
    schedule = _with_sunday(make_schedule())
    for day in (date(2027, 9, 4), date(2027, 10, 2), date(2027, 10, 11)):  # Shabbos, Rosh Hashana, Yom Kippur
        usual = build(schedule, day)
        got = build(schedule, day, changes=[_as_sunday(day)])
        assert got.day.day_id == usual.day.day_id and not got.day.can_be_sunday
        assert times(got) == times(usual)
