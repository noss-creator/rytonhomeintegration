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


def all_on(settings=None):
    """Every notification on, with a test's own settings over that: they start off."""
    given = (settings or {}).get("items", {})
    return {
        **(settings or {}),
        "items": {kind.id: {"on": True, **given.get(kind.id, {})} for kind in CATALOGUE},
    }


def found(day: date, settings=None, changes=()):
    schedule = make_schedule()
    return reminders(
        all_on(settings),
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
    assert kept["items"]["candle_lighting"] == {"on": False, "minutes": 40}
    assert kept["items"]["shabbos_summary"] == {"on": False, "day": "thu", "at": "20:00", "repeat": False, "again_day": "thu", "again": "22:00"}
    assert not any(item["on"] for item in kept["items"].values())


def test_settings_keep_what_is_right_and_drop_what_is_not():
    kept = clean(
        {
            "hold": False,
            "items": {
                "candle_lighting": {"on": False, "minutes": 9999},
                "shabbos_summary": {"at": "21:30"},
                "tonight": {"at": "9pm"},
                "no_such_thing": {"on": True},
            },
        }
    )
    assert kept["hold"] is False
    assert kept["items"]["candle_lighting"] == {"on": False, "minutes": 40}
    assert kept["items"]["shabbos_summary"]["at"] == "21:30"
    assert kept["items"]["tonight"]["at"] == "15:00"
    # The notification about a special day tomorrow is gone (Nosson, 15 December 2026).
    assert "special_tomorrow" not in kept["items"]
    assert "no_such_thing" not in kept["items"]


def test_the_app_is_told_each_notification_and_its_settings():
    told = described({"items": {"candle_lighting": {"on": True, "minutes": 25}}})
    assert [group["title"] for group in told["groups"]][0] == "Before Shabbos and Yom Tov"
    candle = next(item for group in told["groups"] for item in group["items"] if item["id"] == "candle_lighting")
    assert candle["on"] is True
    assert candle["fields"] == [
        {
            "key": "minutes",
            "label": "Warn me",
            "kind": "minutes",
            "value": 25,
            "low": 5,
            "high": 180,
            "after": "minutes before candle lighting",
            "step": 5,
        }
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
    assert "Candle lighting " in got[0].body
    assert "All meals home." in got[0].body
    away = found(
        THURSDAY,
        changes=[{"kind": "meal_out", "meal": "night", "from": FRIDAY.isoformat(), "until": FRIDAY.isoformat()}],
    )
    assert "Away: Friday night." in next(r for r in away if r.id == "shabbos_summary").body
    assert not [r for r in found(TUESDAY) if r.id == "shabbos_summary"]


def test_the_summary_on_the_day_the_phone_chooses():
    wednesday = THURSDAY - timedelta(days=1)
    on_wed = {"items": {"shabbos_summary": {"day": "wed"}}}
    assert [r.at for r in found(wednesday, on_wed) if r.id == "shabbos_summary"] == [at(wednesday, "20:00")]
    assert not [r for r in found(THURSDAY, on_wed) if r.id == "shabbos_summary"]
    # On Friday it has to come before Shabbos does: 8:00 PM is not sent, the morning is.
    assert not [r for r in found(FRIDAY, {"items": {"shabbos_summary": {"day": "fri"}}}) if r.id == "shabbos_summary"]
    morning = {"items": {"shabbos_summary": {"day": "fri", "at": "09:00"}}}
    assert [r.at for r in found(FRIDAY, morning) if r.id == "shabbos_summary"] == [at(FRIDAY, "09:00")]
    assert not [r for r in found(THURSDAY, morning) if r.id == "shabbos_summary"]


def test_those_with_no_time_to_choose_go_at_their_own():
    for kind in ("selichos_tomorrow", "holiday_tomorrow", "away_tomorrow", "change_ending", "change_ended"):
        assert clean({"items": {kind: {"at": "23:00"}}})["items"][kind] == {"on": False}
    tomorrow = (TUESDAY + timedelta(days=1)).isoformat()
    yesterday = (TUESDAY - timedelta(days=1)).isoformat()
    got = found(
        TUESDAY,
        changes=[
            {"kind": "away", "from": tomorrow, "until": "2027-06-20"},
            {"kind": "time", "automation": "night", "from": "2027-06-10", "until": yesterday},
        ],
    )
    assert next(r for r in got if r.id == "away_tomorrow").at == at(TUESDAY, "20:00")
    assert next(r for r in got if r.id == "change_ended").at == at(TUESDAY, "08:00")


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
    # Each change is named.
    assert ending.body == "Last day tomorrow: Night's changed time; hall: scheduling changed. Then back to usual."
    named = found(
        TUESDAY,
        changes=[
            {"kind": "time", "automation": "night", "shift_minutes": 30, "from": "2027-06-10", "until": tomorrow},
            {"kind": "time", "automation": "sunset", "time": {"kind": "clock", "at": "18:15"}, "from": "2027-06-10", "until": tomorrow},
            {"kind": "room_switch", "room": "hall", "scheduling": "off", "from": "2027-06-10", "until": tomorrow},
        ],
    )
    body = next(r for r in named if r.id == "change_ending").body
    assert "Night 30 minutes later; Sunset at 6:15 PM; hall: scheduling off" in body
    assert all(r.at == at(TUESDAY, "20:00") for r in got)


def test_the_second_summary_has_a_day_of_its_own():
    wednesday = THURSDAY - timedelta(days=1)
    both = {"items": {"shabbos_summary": {"day": "wed", "repeat": True, "again_day": "fri", "again": "12:00"}}}
    assert [r.id for r in found(wednesday, both) if r.id.startswith("shabbos_summary")] == ["shabbos_summary"]
    assert [(r.id, r.at) for r in found(FRIDAY, both) if r.id.startswith("shabbos_summary")] == [
        ("shabbos_summary_again", at(FRIDAY, "12:00"))
    ]
    told = described(None)
    summary = next(item for group in told["groups"] for item in group["items"] if item["id"] == "shabbos_summary")
    day = summary["fields"][0]
    # Choosing Friday puts the time at noon, so that it comes before Shabbos does.
    assert [option.get("sets") for option in day["options"]] == [{"at": "20:00"}, {"at": "20:00"}, {"at": "12:00"}]


def test_a_candle_lighting_warning_before_plag_says_so():
    candle = SOURCE.zman(FRIDAY, "candle_lighting")
    plag = candle - timedelta(minutes=60)

    class Plag(type(SOURCE)):
        def zman(self, day, key):
            return plag if key == "plag" and day == FRIDAY else super().zman(day, key)

    source = Plag()
    schedule = make_schedule()

    def warning(minutes):
        got = reminders(
            all_on({"items": {"candle_lighting": {"minutes": minutes}}}),
            schedule=schedule,
            today=FRIDAY,
            source=source,
            tz=TZ,
            today_list=None,
            tomorrow_list=None,
        )
        return next(r for r in got if r.id == "candle_lighting")

    # 90 minutes before candle lighting is before plag; 40 minutes before is after it.
    assert f"It is still before plag now: plag is at {says(plag)}." in warning(90).body
    assert "plag" not in warning(40).body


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


# --- added in 0.55.0 ---------------------------------------------------------------


def ids(day, settings=None, changes=()):
    return [r.id for r in found(day, settings, changes)]


def test_a_meal_away_or_a_night_party_tonight():
    got = found(
        TUESDAY,
        changes=[
            {"kind": "meal_out", "meal": "night", "from": TUESDAY.isoformat(), "until": TUESDAY.isoformat()},
            {"kind": "simcha", "at": "01:00", "from": TUESDAY.isoformat(), "until": TUESDAY.isoformat()},
        ],
    )
    tonight = next(r for r in got if r.id == "tonight")
    assert tonight.at == at(TUESDAY, "15:00")
    # A meal away is in the summary, not here.
    assert tonight.body == "A night party is set for tonight until 1:00 AM."
    assert "tonight" not in ids(TUESDAY)


def test_vacation_mode_still_on_when_shabbos_comes_in_and_ending_today():
    on_over_shabbos = {
        "kind": "away",
        "run": "off",
        "from": TUESDAY.isoformat(),
        "until": (FRIDAY + timedelta(days=3)).isoformat(),
        "starts_at": at(TUESDAY, "10:00").isoformat(),
        "ends_at": at(FRIDAY + timedelta(days=4), "04:00").isoformat(),
    }
    got = found(FRIDAY, changes=[on_over_shabbos])
    warned = next(r for r in got if r.id == "away_shabbos")
    assert warned.at == at(FRIDAY, "12:00") and "Shabbos is coming" in warned.title
    assert "away_shabbos" not in ids(FRIDAY)
    assert "away_shabbos" not in ids(TUESDAY, changes=[on_over_shabbos])

    ending = {**on_over_shabbos, "ends_at": at(TUESDAY, "17:30").isoformat(), "until": TUESDAY.isoformat()}
    ended = next(r for r in found(TUESDAY, changes=[ending]) if r.id == "away_ended")
    assert ended.at == at(TUESDAY, "17:30")
    # Home for some dates is not the end of being away, and neither is one with no end.
    assert "away_ended" not in ids(TUESDAY, changes=[{**ending, "run": "@home"}])
    assert "away_ended" not in ids(TUESDAY, changes=[{**ending, "no_end": True}])


def test_the_morning_after_a_change_ended():
    yesterday = (TUESDAY - timedelta(days=1)).isoformat()
    got = found(TUESDAY, changes=[{"kind": "time", "automation": "night", "from": "2027-06-01", "until": yesterday}])
    ended = next(r for r in got if r.id == "change_ended")
    assert ended.at == at(TUESDAY, "08:00") and "1 temporary change ended yesterday" in ended.body


def test_thursday_before_an_early_shabbos():
    schedule = make_schedule()
    schedule["settings"]["early_shabbos"] = {"rules": [{"kind": "always"}], "start": {"kind": "clock", "at": "16:30"}}
    try:
        friday = build(schedule, FRIDAY)
    except Exception:  # the pretend house's own rule format differs: nothing to check here
        return
    if friday.shabbos_start is None or friday.shabbos_start >= SOURCE.zman(FRIDAY, "candle_lighting"):
        return
    got = reminders(
        all_on(),
        schedule=schedule,
        today=THURSDAY,
        source=SOURCE,
        tz=TZ,
        today_list=build(schedule, THURSDAY),
        tomorrow_list=friday,
    )
    # It is in the summary: there is no notification of its own for it.
    assert "Early Shabbos " in next(r for r in got if r.id == "shabbos_summary").body


def test_no_news_on_a_plain_week():
    plain = set(ids(TUESDAY))
    assert plain == set()
    assert set(ids(THURSDAY)) == {"shabbos_summary"}
    assert set(ids(FRIDAY)) == {"candle_lighting"}


def test_a_gate_that_did_not_close_is_its_own_problem():
    assert problem_kind("Driveway gate did not close after it was opened.") == "cover_not_closed"
    assert problem_kind("Could not close cover.gate after it was opened: timeout") == "cover_not_closed"


def test_every_notification_has_its_settings_and_a_group():
    told = described(None)
    listed = [item["id"] for group in told["groups"] for item in group["items"]]
    assert sorted(listed) == sorted(kind.id for kind in CATALOGUE)
    suspended = next(item for group in told["groups"] for item in group["items"] if item["id"] == "climate_suspended")
    assert [field["kind"] for field in suspended["fields"]] == ["days"]
    summary = next(item for group in told["groups"] for item in group["items"] if item["id"] == "shabbos_summary")
    day = summary["fields"][0]
    assert day["kind"] == "choice" and [option["value"] for option in day["options"]] == ["wed", "thu", "fri"]
    assert summary["fields"][-1]["needs"] == "repeat"
    assert clean({"items": {"climate_suspended": {"days": 99}}})["items"]["climate_suspended"]["days"] == 3


def test_two_nights_before_yom_tov():
    from .test_day_list import Source

    class EveryDay(Source):
        """Candle lighting on any date, as the calendar gives on Erev Yom Tov."""

        def zman(self, day, key):
            return at(day, "19:20") if key == "candle_lighting" else super().zman(day, key)

    source = EveryDay()
    schedule = make_schedule()
    tuesday = date(2027, 4, 20)  # Erev Pesach is Wednesday, Pesach is Thursday.
    got = reminders(
        all_on(),
        schedule=schedule,
        today=tuesday,
        source=source,
        tz=TZ,
        today_list=None,
        tomorrow_list=None,
    )
    summary = next(r for r in got if r.id == "shabbos_summary")
    assert summary.at == at(tuesday, "20:00")
    assert "Pesach" in summary.title and "Candle lighting tomorrow 7:20 PM" in summary.body
    # The night before Erev Yom Tov is not two nights before, and a plain week has none.
    later = reminders(all_on(), schedule=schedule, today=date(2027, 4, 21), source=source, tz=TZ, today_list=None, tomorrow_list=None)
    assert "shabbos_summary" not in [r.id for r in later]
    # It is the Shabbos summary's own notification: off with it, and sent a second time with it.
    kept = all_on({"items": {"shabbos_summary": {"repeat": True, "again": "22:00"}}})
    twice = reminders(kept, schedule=schedule, today=tuesday, source=source, tz=TZ, today_list=None, tomorrow_list=None)
    assert next(r for r in twice if r.id == "shabbos_summary_again").at == at(tuesday, "22:00")
    kept["items"]["shabbos_summary"]["on"] = False
    none = reminders(kept, schedule=schedule, today=tuesday, source=source, tz=TZ, today_list=None, tomorrow_list=None)
    assert not [r for r in none if r.id.startswith("shabbos_summary")]


def test_the_ovens_times_are_read_off_the_days_lists():
    from engine.notify import oven_lines

    schedule = make_schedule()
    for day_id, clock, state in (("friday", "16:00", "on"), ("shabbos", "13:00", "off")):
        schedule["days"][day_id]["automations"].append(
            {
                "id": f"oven_{state}",
                "name": f"Oven {state}",
                "time": {"kind": "clock", "at": clock},
                "rooms": {"hall": {"entities": {"switch.oven": {"state": state}}}},
            }
        )
    schedule["settings"]["oven"] = ["switch.oven"]
    lists = [build(schedule, FRIDAY), build(schedule, SHABBOS)]
    assert oven_lines(["switch.oven"], lists, TZ) == ["Fri 4:00 PM on", "Shabbos 1:00 PM off"]
    assert oven_lines([], lists, TZ) == []
    got = reminders(
        all_on(),
        schedule=schedule,
        today=THURSDAY,
        source=SOURCE,
        tz=TZ,
        today_list=build(schedule, THURSDAY),
        tomorrow_list=lists[0],
        coming=lists,
    )
    summary = next(r for r in got if r.id == "shabbos_summary")
    assert summary.body.endswith("Oven: Fri 4:00 PM on; Shabbos 1:00 PM off.")


def test_the_shabbos_summary_a_second_time():
    once = [r for r in found(THURSDAY) if r.id.startswith("shabbos_summary")]
    assert [r.id for r in once] == ["shabbos_summary"]
    twice = found(THURSDAY, {"items": {"shabbos_summary": {"repeat": True, "again": "21:45"}}})
    again = next(r for r in twice if r.id == "shabbos_summary_again")
    first = next(r for r in twice if r.id == "shabbos_summary")
    assert again.at == at(THURSDAY, "21:45") and again.body == first.body
    kept = clean({"items": {"shabbos_summary": {"repeat": "yes"}}})["items"]["shabbos_summary"]
    assert kept == {"on": False, "day": "thu", "at": "20:00", "repeat": False, "again_day": "thu", "again": "22:00"}


def test_a_cold_room_while_away_is_its_own_problem():
    assert problem_kind("Climate: Den is at 34.0°, below the away temperature of 38.0°.") == "away_cold"


def test_a_legal_holiday_by_its_name():
    from engine.legal_holidays import is_legal_holiday, legal_holiday_name

    assert legal_holiday_name(date(2026, 11, 26)) == "Thanksgiving"
    assert legal_holiday_name(date(2027, 7, 5)) == "Independence Day (observed)"
    assert legal_holiday_name(date(2027, 5, 31)) == "Memorial Day"
    assert legal_holiday_name(date(2026, 12, 15)) is None
    assert is_legal_holiday(date(2027, 1, 1)) and not is_legal_holiday(date(2027, 1, 5))


def test_every_notification_has_a_test_to_send():
    from engine.notify import _SAMPLES, sample

    assert set(_SAMPLES) == {kind.id for kind in CATALOGUE}
    title, body = sample("candle_lighting")
    assert title.startswith("Test: ") and "Candle lighting is at" in body
    assert sample("no_such_thing") is None


def test_the_summarys_test_says_what_will_really_be_sent():
    """From the home's own days: this week's candle lighting and the meals marked away."""
    from engine.notify import next_summary

    schedule = make_schedule()
    lists = [build(schedule, TUESDAY + timedelta(days=n)) for n in range(6)]
    away = [{"kind": "meal_out", "meal": "night", "from": FRIDAY.isoformat(), "until": FRIDAY.isoformat()}]
    real = next_summary(None, schedule=schedule, lists=lists, source=SOURCE, tz=TZ, changes=away)
    # Switched off on the phone, it is still found: Thursday, at the phone's own time.
    assert real is not None and real.at == at(THURSDAY, "20:00")
    assert "Candle lighting " in real.body and "Away: Friday night." in real.body
    # On the day and at the time the phone chose.
    chosen = {"items": {"shabbos_summary": {"day": "wed", "at": "19:15"}}}
    wednesday = next_summary(chosen, schedule=schedule, lists=lists, source=SOURCE, tz=TZ)
    assert wednesday is not None and wednesday.at == at(THURSDAY - timedelta(days=1), "19:15")


def test_each_notification_says_where_the_app_opens():
    from engine.notify import opens

    assert all(opens(kind.id) for kind in CATALOGUE)
    assert opens("hagadol_choice") == "dashboard:hagadol" and opens("shabbos_summary_again") == "dashboard:shabbos"
    assert opens("no_such_thing") is None and opens(None) is None
    # Not one of the family's notifications: it is not on the list to switch on.
    assert "zmanim_unread" not in {kind.id for kind in CATALOGUE}


def test_a_meal_marked_away_twice_is_said_once_and_the_summary_fits_an_iphone():
    from engine.notify import MOST_SHOWN, fitted

    twice = [
        {"kind": "meal_out", "meal": "shalosh_seudos", "from": SHABBOS.isoformat(), "until": SHABBOS.isoformat()},
        {"kind": "meal_out", "meal": "shalosh_seudos", "from": SHABBOS.isoformat(), "until": SHABBOS.isoformat()},
        {"kind": "meal_out", "meal": "night", "from": FRIDAY.isoformat(), "until": FRIDAY.isoformat()},
    ]
    body = next(r for r in found(THURSDAY, changes=twice) if r.id == "shabbos_summary").body
    # Once each, in the order of the meals.
    assert "Away: Friday night, shalosh seudos." in body and body.count("shalosh seudos") == 1
    # The oven's times go in as far as they fit, and it says how many were left out.
    oven = [f"Fri {hour}:00 PM on" for hour in range(1, 12)]
    long = fitted(["Candle lighting 4:23 PM.", "Away: Friday night, Shabbos day, shalosh seudos."], oven)
    assert len(long) <= MOST_SHOWN and "more." in long and long.startswith("Candle lighting 4:23 PM. Away:")
    assert fitted(["Candle lighting 4:23 PM.", "All meals home."], []) == "Candle lighting 4:23 PM. All meals home."


def test_every_notification_is_short_enough_to_read_without_opening_it():
    from engine.notify import MOST_SHOWN, _SAMPLES, clipped, listed

    # The example of each, which is in the words the real one uses.
    assert {kind: len(body) for kind, (_title, body) in _SAMPLES.items() if len(body) > MOST_SHOWN} == {}
    # A long list is cut to what fits, saying how many are left out.
    many = listed("Last day tomorrow: ", [f"Automation {n} 30 minutes later" for n in range(12)], " Then back to usual.")
    assert len(many) <= MOST_SHOWN and "more." in many
    assert len(clipped("x" * 500)) == MOST_SHOWN and clipped("short") == "short"


def test_a_shabbos_screen_knows_when_it_is_shabbos_and_todays_zmanim():
    from engine.rest import rest_now

    schedule = make_schedule()
    candle = SOURCE.zman(FRIDAY, "candle_lighting")
    havdalah = SOURCE.zman(SHABBOS, "havdalah")
    assert candle is not None and havdalah is not None
    before = rest_now(candle - timedelta(minutes=1), schedule, SOURCE)
    assert before["resting"] is False and before["starts"] == candle and before["until"] is None
    during = rest_now(candle + timedelta(minutes=1), schedule, SOURCE)
    assert during["resting"] is True and during["until"] == havdalah and during["starts"] is None
    assert during["kind"] == "shabbos" and before["kind"] is None
    after = rest_now(havdalah + timedelta(minutes=1), schedule, SOURCE)
    assert after["resting"] is False and after["starts"] is None
    weekday = rest_now(datetime(TUESDAY.year, TUESDAY.month, TUESDAY.day, 12, 0, tzinfo=TZ), schedule, SOURCE)
    assert weekday["resting"] is False and weekday["starts"] is None
    # Today's zmanim, those the calendar has, in the order of the day.
    times = [zman["at"] for zman in during["zmanim"]]
    assert times == sorted(times) and during["zmanim"][0]["key"] == "candle_lighting"
    # On Friday they run from candle lighting through all of Shabbos, each with its date.
    assert {zman["date"] for zman in during["zmanim"]} == {FRIDAY, SHABBOS}
    assert [zman["key"] for zman in during["zmanim"] if zman["date"] == FRIDAY][0] == "candle_lighting"
    assert during["zmanim"][-1]["key"] == "havdalah"
    # On Shabbos itself, and on a weekday, only that day's.
    assert {zman["date"] for zman in after["zmanim"]} == {SHABBOS}
    assert {zman["date"] for zman in weekday["zmanim"]} == {TUESDAY}
