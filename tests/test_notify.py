"""The app's notifications: each phone's settings and the reminders fixed for a day.

Runs without Home Assistant, on the pretend house of test_day_list.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from engine.notify import (
    CATALOGUE,
    clean,
    described,
    held_until,
    problem_kind,
    reminders,
    says,
)

from .test_day_list import FRIDAY, SOURCE, TUESDAY, TZ, at, build, make_schedule

THURSDAY = FRIDAY - timedelta(days=1)
SHABBOS = FRIDAY + timedelta(days=1)


def found(day: date, settings=None, changes=()):
    schedule = make_schedule()
    return reminders(
        settings,
        schedule=schedule,
        today=day,
        source=SOURCE,
        tz=TZ,
        today_list=build(schedule, day),
        tomorrow_list=build(schedule, day + timedelta(days=1)),
        changes=changes,
    )


def test_settings_start_on_with_their_own_values():
    kept = clean(None)
    assert kept["hold"] is True
    assert set(kept["items"]) == {kind.id for kind in CATALOGUE}
    assert kept["items"]["candle_lighting"] == {"on": True, "minutes": 40}
    assert kept["items"]["shabbos_summary"] == {"on": True, "at": "20:00"}


def test_settings_keep_what_is_right_and_drop_what_is_not():
    kept = clean(
        {
            "hold": False,
            "items": {
                "candle_lighting": {"on": False, "minutes": 9999},
                "shabbos_summary": {"at": "21:30"},
                "special_tomorrow": {"at": "9pm"},
                "no_such_thing": {"on": True},
            },
        }
    )
    assert kept["hold"] is False
    assert kept["items"]["candle_lighting"] == {"on": False, "minutes": 40}
    assert kept["items"]["shabbos_summary"]["at"] == "21:30"
    assert kept["items"]["special_tomorrow"]["at"] == "20:00"
    assert "no_such_thing" not in kept["items"]


def test_the_app_is_told_each_notification_and_its_settings():
    told = described({"items": {"candle_lighting": {"minutes": 25}}})
    assert [group["title"] for group in told["groups"]][0] == "Before Shabbos and Yom Tov"
    candle = next(item for group in told["groups"] for item in group["items"] if item["id"] == "candle_lighting")
    assert candle["on"] is True
    assert candle["fields"] == [
        {"key": "minutes", "label": "Minutes before", "kind": "minutes", "value": 25, "low": 5, "high": 180}
    ]


def test_candle_lighting_is_so_many_minutes_before_shabbos_comes_in():
    schedule = make_schedule()
    start = build(schedule, FRIDAY).shabbos_start
    got = [r for r in found(FRIDAY) if r.id == "candle_lighting"]
    assert len(got) == 1
    assert got[0].at == start - timedelta(minutes=40)
    assert says(start) in got[0].title
    moved = [r for r in found(FRIDAY, {"items": {"candle_lighting": {"minutes": 15}}}) if r.id == "candle_lighting"]
    assert moved[0].at == start - timedelta(minutes=15)


def test_no_candle_lighting_on_a_weekday_or_on_shabbos_itself():
    assert not [r for r in found(TUESDAY) if r.id == "candle_lighting"]
    assert not [r for r in found(SHABBOS) if r.id == "candle_lighting"]


def test_one_switched_off_is_not_sent():
    assert not [r for r in found(FRIDAY, {"items": {"candle_lighting": {"on": False}}}) if r.id == "candle_lighting"]


def test_thursday_night_says_the_coming_shabbos():
    got = [r for r in found(THURSDAY) if r.id == "shabbos_summary"]
    assert len(got) == 1
    assert got[0].at == at(THURSDAY, "20:00")
    assert "Candle lighting is at" in got[0].body
    assert "All meals are at home." in got[0].body
    away = found(
        THURSDAY,
        changes=[{"kind": "meal_out", "meal": "night", "from": FRIDAY.isoformat(), "until": FRIDAY.isoformat()}],
    )
    assert "Away for: Friday night." in next(r for r in away if r.id == "shabbos_summary").body
    assert not [r for r in found(TUESDAY) if r.id == "shabbos_summary"]


def test_the_night_before_a_planned_vacation_and_a_change_ending():
    tomorrow = (TUESDAY + timedelta(days=1)).isoformat()
    got = found(
        TUESDAY,
        changes=[
            {"kind": "away", "from": tomorrow, "until": "2027-06-20"},
            {"kind": "time", "automation": "night", "from": "2027-06-10", "until": tomorrow},
            {"kind": "room_switch", "room": "hall", "from": "2027-06-10", "until": tomorrow},
            # One day only: it is not news that it ends.
            {"kind": "time", "automation": "morning", "from": tomorrow, "until": tomorrow},
        ],
    )
    ids = [r.id for r in got]
    assert "away_tomorrow" in ids and "change_ending" in ids
    ending = next(r for r in got if r.id == "change_ending")
    assert "1 changed time and 1 room scheduling switch" in ending.body
    assert all(r.at == at(TUESDAY, "20:00") for r in got)


def test_a_plain_day_tomorrow_is_no_news():
    assert not [r for r in found(TUESDAY) if r.id == "special_tomorrow"]


def test_kept_back_from_candle_lighting_until_havdalah():
    schedule = make_schedule()
    candle = SOURCE.zman(FRIDAY, "candle_lighting")
    havdalah = SOURCE.zman(SHABBOS, "havdalah")
    assert candle is not None and havdalah is not None
    assert held_until(candle - timedelta(minutes=1), schedule, SOURCE) is None
    assert held_until(candle + timedelta(minutes=1), schedule, SOURCE) == havdalah
    assert held_until(datetime(SHABBOS.year, SHABBOS.month, SHABBOS.day, 12, 0, tzinfo=TZ), schedule, SOURCE) == havdalah
    assert held_until(havdalah + timedelta(minutes=1), schedule, SOURCE) is None
    assert held_until(datetime(TUESDAY.year, TUESDAY.month, TUESDAY.day, 12, 0, tzinfo=TZ), schedule, SOURCE) is None


def test_which_notification_a_problem_belongs_to():
    assert problem_kind("Night: 2 still failing after three tries.\nlight.a") == "automation_failed"
    assert problem_kind("The list for 2027-06-15 could not be fixed: no time") == "list_not_fixed"
    assert problem_kind("The Jewish Calendar could not be read, so nothing is scheduled: x") == "zmanim_unread"
    assert problem_kind("Climate: 1 did not take what was sent.\nclimate.den") == "thermostat_refused"
    assert problem_kind("Something else") == "other_problem"
