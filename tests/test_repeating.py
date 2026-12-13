"""Repeating automations: their rules, and their place in the day's list.

Runs without Home Assistant. Hebrew dates come from tests/hdate_source.py.
"""

from __future__ import annotations

import copy
from calendar import monthrange
from datetime import date, timedelta

import pytest

from engine.day_tables import table_for
from engine.away import is_holy
from engine.repeating import repeats_on

from .test_day_list import SOURCE, Source, at, build, make_schedule

_SCHEDULES = {1: make_schedule(1), 2: make_schedule(2)}

FIRST = date(2000, 1, 1)
LAST = date(2049, 12, 31)  # 50 years


def _all_days(first=FIRST, last=LAST):
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]


def _roborock(repeat, clock="12:00", **extra):
    return {
        "id": "repeat_roborock",
        "name": "Roborock",
        "repeat": repeat,
        "time": {"kind": "clock", "at": clock},
        "rooms": {"kitchen": {"entities": {"vacuum.roborock": {"set": [{"once": True}]}}}},
        **extra,
    }


def _with(automation, yom_tov_days=2):
    schedule = make_schedule(yom_tov_days)
    schedule["alongside"].append(automation)
    return schedule


def _ran(schedule, day, source=None):
    if source is None:
        got = build(schedule, day)
    else:
        from engine.day_list import build_day_list

        from .test_day_list import TZ

        got = build_day_list(schedule, day, source, TZ)
    return [a for a in got.automations if a.id == "repeat_roborock"]


# --- the rules ---------------------------------------------------------------


def test_weekly_falls_on_every_chosen_day_and_no_other():
    rule = {"every": "week", "weekdays": ["tuesday", "friday"]}
    for day in _all_days():
        assert repeats_on(rule, day) == (day.weekday() in (1, 4))


def test_every_two_weeks_counts_from_the_week_of_its_start():
    start = date(2026, 12, 13)  # a Sunday
    rule = {"every": "week", "weekdays": ["tuesday"], "weeks": 2, "from": "2026-12-16"}
    got = [d for d in _all_days(start, start + timedelta(days=70)) if repeats_on(rule, d)]
    # The Tuesday of the start's week is before its start date, so it does not run.
    assert got == [date(2026, 12, 29), date(2027, 1, 12), date(2027, 1, 26), date(2027, 2, 9)]
    for a, b in zip(got, got[1:]):
        assert (b - a).days == 14


def test_every_three_weeks_over_years_is_always_21_days_apart():
    rule = {"every": "week", "weekdays": ["wednesday"], "weeks": 3, "from": "2001-01-01"}
    got = [d for d in _all_days() if repeats_on(rule, d)]
    assert got[0] == date(2001, 1, 3)
    assert all((b - a).days == 21 for a, b in zip(got, got[1:]))


def test_every_n_weeks_needs_a_start():
    assert not repeats_on({"every": "week", "weekdays": ["tuesday"], "weeks": 2}, date(2026, 12, 15))


def test_monthly_by_date_falls_once_a_month_on_the_last_day_when_short():
    rule = {"every": "month", "day": 31}
    got = [d for d in _all_days() if repeats_on(rule, d)]
    assert len(got) == 50 * 12
    for d in got:
        assert d.day == monthrange(d.year, d.month)[1]
    assert repeats_on({"every": "month", "day": 30}, date(2028, 2, 29))
    assert repeats_on({"every": "month", "day": 30}, date(2027, 2, 28))


def test_monthly_by_date_on_an_ordinary_day():
    rule = {"every": "month", "day": 1}
    got = [d for d in _all_days() if repeats_on(rule, d)]
    assert len(got) == 600 and all(d.day == 1 for d in got)


@pytest.mark.parametrize("week", [1, 2, 3, 4, "last"])
def test_monthly_by_weekday_falls_once_a_month_on_that_weekday(week):
    rule = {"every": "month", "week": week, "weekday": "tuesday"}
    got = [d for d in _all_days() if repeats_on(rule, d)]
    assert len(got) == 600
    months = {(d.year, d.month) for d in got}
    assert len(months) == 600
    for d in got:
        assert d.weekday() == 1
        if week == "last":
            assert d.day + 7 > monthrange(d.year, d.month)[1]
        else:
            assert (d.day - 1) // 7 + 1 == week


def test_from_holds_back_any_rule():
    rule = {"every": "month", "day": 1, "from": "2027-03-15"}
    assert not repeats_on(rule, date(2027, 3, 1))
    assert repeats_on(rule, date(2027, 4, 1))


@pytest.mark.parametrize(
    "rule",
    [
        None,
        {},
        {"every": "year"},
        {"every": "week", "weekdays": []},
        {"every": "week", "weekdays": ["tuesdy"]},
        {"every": "week", "weekdays": ["tuesday"], "weeks": 0},
        {"every": "week", "weekdays": ["tuesday"], "weeks": True},
        {"every": "week", "weekdays": ["tuesday"], "from": "not a date"},
        {"every": "month", "day": 0},
        {"every": "month", "day": 32},
        {"every": "month", "week": 5, "weekday": "tuesday"},
        {"every": "month", "week": 1},
    ],
)
def test_a_rule_not_understood_never_falls(rule):
    assert not any(repeats_on(rule, d) for d in _all_days(date(2026, 1, 1), date(2027, 12, 31)))


# --- Shabbos and Yom Tov -------------------------------------------------------


@pytest.mark.parametrize("yom_tov_days", [1, 2])
def test_shabbos_and_yom_tov_are_known_every_year(yom_tov_days):
    holy = [d for d in _all_days() if is_holy(_SCHEDULES[yom_tov_days], d, SOURCE)]
    saturdays = sum(1 for d in _all_days() if d.weekday() == 5)
    # Every Shabbos, and each year's Yom Tov days that fall on weekdays.
    weekday_yom_tov = [d for d in holy if d.weekday() != 5]
    years = LAST.year - FIRST.year + 1
    per_year = 13 if yom_tov_days == 2 else 8  # Rosh Hashana 2, Yom Kippur, and the festivals
    assert len(holy) - len(weekday_yom_tov) == saturdays
    assert len(weekday_yom_tov) < years * per_year
    assert len(weekday_yom_tov) > years * per_year * 0.6


def test_it_runs_on_its_day_at_its_time():
    tuesday = date(2027, 6, 15)
    [found] = _ran(_with(_roborock({"every": "week", "weekdays": ["tuesday"]})), tuesday)
    assert found.time == at(tuesday, "12:00")
    assert found.alongside is True
    assert "kitchen" in found.rooms
    assert _ran(_with(_roborock({"every": "week", "weekdays": ["tuesday"]})), tuesday + timedelta(days=1)) == []


def test_it_is_skipped_on_shabbos():
    shabbos = date(2027, 6, 19)
    assert _ran(_with(_roborock({"every": "week", "weekdays": ["saturday"]})), shabbos) == []


@pytest.mark.parametrize("yom_tov_days", [1, 2])
def test_it_is_skipped_on_every_yom_tov_for_five_years(yom_tov_days):
    schedule = _with(
        _roborock({"every": "week", "weekdays": list(("monday", "tuesday", "wednesday", "thursday", "sunday"))}, "10:00"),
        yom_tov_days,
    )
    for day in _all_days(date(2026, 9, 1), date(2031, 12, 31)):
        if day.weekday() in (4, 5):
            continue
        expected = not is_holy(schedule, day, SOURCE)
        # The day before Yom Tov runs it at 10:00, before candle lighting.
        assert bool(_ran(schedule, day, _ErevSource())) == expected, day


def test_on_friday_it_runs_before_shabbos_starts_and_not_after():
    friday = date(2027, 6, 18)  # candle lighting at 17:42 in the test calendar
    assert _ran(_with(_roborock({"every": "week", "weekdays": ["friday"]}, "12:00")), friday)
    assert _ran(_with(_roborock({"every": "week", "weekdays": ["friday"]}, "17:41")), friday)
    assert _ran(_with(_roborock({"every": "week", "weekdays": ["friday"]}, "17:42")), friday) == []
    assert _ran(_with(_roborock({"every": "week", "weekdays": ["friday"]}, "20:00")), friday) == []


class _ErevSource(Source):
    """The test calendar, with candle lighting on the day before Yom Tov too."""

    def zman(self, day, key):
        if key == "candle_lighting" and day.weekday() != 4:
            if is_holy(_SCHEDULES[2], day + timedelta(days=1), self):
                return at(day, "18:20")
        return super().zman(day, key)


def test_on_the_day_before_yom_tov_it_stops_at_candle_lighting():
    erev_pesach = date(2027, 4, 21)  # 14 Nisan 5787, a Wednesday
    assert SOURCE.hebrew_date(erev_pesach).day == 14
    source = _ErevSource()
    early = _with(_roborock({"every": "week", "weekdays": ["wednesday"]}, "12:00"))
    late = _with(_roborock({"every": "week", "weekdays": ["wednesday"]}, "19:00"))
    assert _ran(early, erev_pesach, source)
    assert _ran(late, erev_pesach, source) == []


def test_with_no_candle_lighting_on_the_day_before_yom_tov_it_does_not_run():
    erev_pesach = date(2027, 4, 21)
    schedule = _with(_roborock({"every": "week", "weekdays": ["wednesday"]}, "12:00"))
    assert _ran(schedule, erev_pesach) == []


# --- the rest of it -------------------------------------------------------------


def test_switched_off_it_does_not_run():
    tuesday = date(2027, 6, 15)
    assert _ran(_with(_roborock({"every": "week", "weekdays": ["tuesday"]}, enabled=False)), tuesday) == []


def test_an_id_without_the_prefix_is_not_run_as_repeating():
    tuesday = date(2027, 6, 15)
    automation = _roborock({"every": "week", "weekdays": ["tuesday"]})
    automation["id"] = "roborock"
    assert [a for a in build(_with(automation), tuesday).automations if a.id == "roborock"] == []


def test_a_rule_not_understood_leaves_the_rest_of_the_day():
    tuesday = date(2027, 6, 15)
    got = build(_with(_roborock({"every": "fortnight"})), tuesday)
    assert [a.id for a in got.automations if not a.alongside] == ["morning", "sunset", "night"]


def test_a_preset_has_its_own():
    schedule = make_schedule()
    preset = copy.deepcopy({"days": schedule["days"], "alongside": []})
    preset["alongside"].append(_roborock({"every": "week", "weekdays": ["tuesday"]}))
    schedule["presets"] = [{"id": "away", "name": "Away", **preset}]
    from engine.away import preset_schedule

    variant = preset_schedule(schedule, "away")
    tuesday = date(2027, 6, 15)
    assert _ran(variant, tuesday)
    assert _ran(schedule, tuesday) == []


def test_a_presets_repeating_automation_does_not_keep_climate_running():
    from engine.away import preset_climate_rooms

    schedule = make_schedule()
    roborock = _roborock({"every": "week", "weekdays": ["tuesday"]})
    omer = {
        "id": "sefiras_haomer",
        "name": "Sefiras haomer",
        "time": {"kind": "zman", "zman": "tzeis"},
        "rooms": {"porch": {"scene": "scene.omer"}},
    }
    schedule["presets"] = [{"id": "away", "name": "Away", "days": {}, "alongside": [roborock, omer]}]
    assert preset_climate_rooms(schedule, "away") == frozenset({"porch"})
