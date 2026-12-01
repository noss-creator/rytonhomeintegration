"""Climate: which rule is in force, the wait, the backup rules and what is set.

Runs without Home Assistant. The zmanim here are made-up values handed to the
engine through its calendar interface. Nothing computes a zman.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from engine.climate import (
    At,
    Kept,
    Outdoor,
    changed_by_hand,
    device_states,
    in_force,
    is_holy_at,
    look,
    mode_key,
    pause_ends,
    read_climate,
    reading_taken,
    resume,
    rule_now,
    settings_changed,
    suspend,
    switched_off,
    switched_off_now,
    take_reading,
    time_edges,
    to_set,
    window,
)
from engine.time_resolver import ScheduleError, ZmanUnavailableError

TZ = ZoneInfo("America/New_York")
THURSDAY = date(2027, 1, 14)
FRIDAY = date(2027, 1, 15)
SHABBOS = date(2027, 1, 16)
SUNDAY = date(2027, 1, 17)

THERMOSTAT = "climate.living_room"
BEDROOM = "climate.bedroom"
FAN = "fan.den"
HEATER = "switch.heater"


def at(day: date, clock: str) -> datetime:
    hour, minute = (int(p) for p in clock.split(":"))
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=TZ)


class FakeSource:
    """Shkia at 17:00 and netz at 07:00 on every date; Shabbos times on that week."""

    def __init__(self, missing: tuple[str, ...] = ()):
        self._missing = missing

    def zman(self, day: date, key: str) -> datetime | None:
        if key in self._missing:
            return None
        if key == "shkia":
            return at(day, "17:00")
        if key == "netz":
            return at(day, "07:00")
        if key == "candle_lighting" and day == FRIDAY:
            return at(day, "16:35")
        if key == "havdalah" and day == SHABBOS:
            return at(day, "17:45")
        return None


SOURCE = FakeSource()


def heat(degrees: float) -> dict:
    return {
        "set": [
            {"key": "hvac_mode", "service": "set_hvac_mode", "data": {"hvac_mode": "heat"},
             "says": "Mode: Heat", "expect": {"states": ["heat"]}},
            {"key": "temperature", "service": "set_temperature", "data": {"temperature": degrees},
             "says": f"Target temperature: {degrees}",
             "expect": {"attribute": "temperature", "value": degrees, "tolerance": 0.5}},
        ]
    }


def rule(rule_id: str, low=None, high=None, entities=None, **more) -> dict:
    body = {"id": rule_id, "name": rule_id.title(), "entities": entities or {THERMOSTAT: heat(21)}}
    if low is not None or high is not None:
        body["outdoor"] = {key: value for key, value in (("from", low), ("to", high)) if value is not None}
    body.update(more)
    return body


def schedule(*rules: dict, backup=(), **more) -> dict:
    return {"climate": {"outdoor": "sensor.outdoors", "rules": list(rules), "backup": list(backup), **more}}


def moment(day: date = THURSDAY, clock: str = "12:00", holy: bool = False, source=SOURCE) -> At:
    return At(at(day, clock), TZ, source, holy)


def name_in_force(climate, outdoor, when: At | None = None, backup: bool = False):
    found = in_force(climate.backup if backup else climate.rules, when or moment(), outdoor)
    return found.id if found else None


# --- Reading the setup ----------------------------------------------------------


def test_a_schedule_with_no_climate_has_none():
    assert read_climate({}) is None
    assert read_climate(None) is None


def test_the_setup_is_read():
    climate = read_climate(
        schedule(
            rule("cold", high=5),
            settle_minutes=20,
            devices={THERMOSTAT: {"pause_hours": 4}, HEATER: {}},
            regular=[FAN],
        )
    )
    assert climate.outdoor == "sensor.outdoors"
    assert climate.settle == timedelta(minutes=20)
    assert [r.id for r in climate.rules] == ["cold"]
    assert climate.pause(THERMOSTAT) == timedelta(hours=4)
    # With no hours given a change by hand holds for the least: one hour.
    assert climate.pause(HEATER) == timedelta(hours=1)
    assert climate.pause(BEDROOM) == timedelta(hours=1)


def test_the_wait_is_15_minutes_unless_set():
    assert read_climate(schedule()).settle == timedelta(minutes=15)


def test_which_entities_are_climate_devices():
    climate = read_climate(schedule(devices={HEATER: {}}, regular=[FAN]))
    assert climate.is_device(THERMOSTAT)
    assert climate.is_device("humidifier.cellar")
    assert climate.is_device("fan.kitchen")
    assert climate.is_device(HEATER)  # moved into climate
    assert not climate.is_device(FAN)  # moved out
    assert not climate.is_device("switch.lamp")
    assert not climate.is_device("water_heater.boiler")
    assert not climate.is_device("light.hall")


def test_a_weather_service_can_give_the_outdoor_temperature():
    assert read_climate({"climate": {"outdoor": "weather.home"}}).outdoor == "weather.home"


@pytest.mark.parametrize(
    "climate",
    [
        "rules",
        {"outdoor": "light.hall"},
        {"outdoor": 5},
        {"settle_minutes": -1},
        {"settle_minutes": 241},
        {"settle_minutes": True},
        {"devices": [THERMOSTAT]},
        {"devices": {THERMOSTAT: 4}},
        {"devices": {THERMOSTAT: {"pause_hours": 0}}},
        {"devices": {THERMOSTAT: {"pause_hours": 0.5}}},
        {"devices": {THERMOSTAT: {"pause_hours": 169}}},
        {"devices": {THERMOSTAT: {"pause_hours": "4"}}},
        {"devices": {"Not An Entity": {}}},
        {"regular": FAN},
        {"regular": [5]},
        {"devices": {FAN: {}}, "regular": [FAN]},
        {"rules": {}},
        {"rules": ["cold"]},
        {"rules": [{"name": "No identifier"}]},
        {"rules": [{"id": "Cold"}]},
        {"rules": [{"id": "cold"}, {"id": "cold"}]},
        {"rules": [{"id": "cold", "name": 5}]},
        {"rules": [{"id": "cold", "outdoor": 5}]},
        {"rules": [{"id": "cold", "outdoor": {"from": "5"}}]},
        {"rules": [{"id": "cold", "outdoor": {"from": 10, "to": 5}}]},
        {"rules": [{"id": "cold", "outdoor": {"from": 5, "to": 5}}]},
        {"rules": [{"id": "cold", "time": "night"}]},
        {"rules": [{"id": "cold", "time": {"from": {"kind": "clock", "at": "22:00"}}}]},
        {"rules": [{"id": "cold", "time": {"from": {"kind": "clock", "at": "25:00"},
                                             "to": {"kind": "clock", "at": "06:00"}}}]},
        {"rules": [{"id": "cold", "time": {"from": {"kind": "clock", "at": "22:00", "day_offset": 1},
                                             "to": {"kind": "clock", "at": "06:00"}}}]},
        {"rules": [{"id": "cold", "time": {"from": {"kind": "zman", "zman": "shabbos_start"},
                                             "to": {"kind": "clock", "at": "06:00"}}}]},
        {"rules": [{"id": "cold", "time": {"from": {"kind": "zman", "zman": "shkia", "offset_minutes": "x"},
                                             "to": {"kind": "clock", "at": "06:00"}}}]},
        {"rules": [{"id": "cold", "time": {"from": {"kind": "later_of", "of": []},
                                             "to": {"kind": "clock", "at": "06:00"}}}]},
        {"rules": [{"id": "cold", "dates": "winter"}]},
        {"rules": [{"id": "cold", "dates": {"from": "11-01"}}]},
        {"rules": [{"id": "cold", "dates": {"from": "November", "to": "03-31"}}]},
        {"rules": [{"id": "cold", "days": "weekend"}]},
        {"rules": [{"id": "cold", "entities": [THERMOSTAT]}]},
        {"rules": [{"id": "cold", "entities": {"Thermostat": {"state": "off"}}}]},
        {"rules": [{"id": "cold", "entities": {THERMOSTAT: "off"}}]},
        {"rules": [{"id": "cold", "entities": {THERMOSTAT: {"state": "warm"}}}]},
        {"rules": [{"id": "cold", "entities": {THERMOSTAT: {"set": []}}}]},
        {"rules": [{"id": "cold", "entities": {"scene.cosy": {"state": "on"}}}]},
        {"rules": [{"id": "cold", "entities": {FAN: {"cycle": {"on_minutes": 5, "off_minutes": 5, "for_minutes": 60}}}}]},
        {"rules": [{"id": "cold", "entities": {FAN: {"blink": True}}}]},
        {"rules": [{"id": "cold", "entities": {"vacuum.robot": {"set": [
            {"key": "start", "service": "start", "data": {}, "says": "Start", "once": True}]}}}]},
        {"backup": [{"id": "night", "outdoor": {"to": 5}}]},
        {"backup": "night"},
    ],
)
def test_what_is_not_understood_is_refused(climate):
    with pytest.raises(ScheduleError):
        read_climate({"climate": climate})


def test_a_mistake_in_a_presets_rules_is_refused_whichever_is_asked_for():
    body = schedule(rule("cold", high=5))
    body["presets"] = [{"id": "summer", "name": "Summer", "climate": {"rules": [{"id": "Bad"}]}}]
    with pytest.raises(ScheduleError):
        read_climate(body)


def test_a_preset_has_climate_rules_of_its_own():
    body = schedule(rule("cold", high=5), backup=[rule("any")], devices={THERMOSTAT: {"pause_hours": 3}})
    body["presets"] = [
        {"id": "summer", "name": "Summer",
         "climate": {"rules": [rule("away_cold", high=0)], "backup": [rule("away_any")]}},
        {"id": "pesach", "name": "Pesach"},
    ]
    regular = read_climate(body)
    summer = read_climate(body, "summer")
    assert [r.id for r in regular.rules] == ["cold"]
    assert [r.id for r in summer.rules] == ["away_cold"]
    assert [r.id for r in summer.backup] == ["away_any"]
    # The devices, the source and the hours are the house's, shared by every preset.
    assert summer.pause(THERMOSTAT) == timedelta(hours=3)
    assert summer.outdoor == regular.outdoor


def test_a_preset_with_no_climate_rules_has_none_and_does_not_fall_back():
    body = schedule(rule("cold", high=5), backup=[rule("any")])
    body["presets"] = [{"id": "pesach", "name": "Pesach"}]
    for preset in ("pesach", "not_a_preset"):
        climate = read_climate(body, preset)
        assert climate.rules == () and climate.backup == ()
        assert rule_now(climate, Outdoor(steady=-5.0), moment()) is None
        assert rule_now(climate, Outdoor(backup=True), moment()) is None


# --- The outdoor band -------------------------------------------------------------


BANDS = read_climate(
    schedule(
        rule("freezing", high=0),
        rule("cold", low=0, high=12),
        rule("mild", low=12, high=24),
        rule("hot", low=24),
    )
)


@pytest.mark.parametrize(
    ("outdoor", "expected"),
    [
        (-30, "freezing"), (-0.1, "freezing"),
        (0, "cold"), (11.9, "cold"),
        (12, "mild"), (23.99, "mild"),
        (24, "hot"), (45, "hot"),
    ],
)
def test_a_band_holds_its_low_end_and_not_its_high_end(outdoor, expected):
    assert name_in_force(BANDS, outdoor) == expected


def test_every_temperature_falls_in_exactly_one_band_of_a_full_set():
    for tenth in range(-400, 500):
        outdoor = tenth / 10
        met = [r.id for r in BANDS.rules if in_force([r], moment(), outdoor)]
        assert len(met) == 1, outdoor


def test_the_first_rule_that_fits_wins():
    climate = read_climate(schedule(rule("below_10", high=10), rule("below_20", high=20), rule("any")))
    assert name_in_force(climate, 5) == "below_10"
    assert name_in_force(climate, 15) == "below_20"
    assert name_in_force(climate, 25) == "any"


def test_with_no_rule_that_fits_none_is_in_force():
    climate = read_climate(schedule(rule("cold", high=5), rule("hot", low=25)))
    assert name_in_force(climate, 15) is None
    assert name_in_force(read_climate(schedule()), 15) is None


def test_a_rule_with_a_band_is_not_met_while_the_temperature_is_not_known():
    climate = read_climate(schedule(rule("cold", high=5), rule("any")))
    assert name_in_force(climate, None) == "any"


# --- The time of day --------------------------------------------------------------


def clock(value: str) -> dict:
    return {"kind": "clock", "at": value}


def zman(key: str, offset: int = 0) -> dict:
    return {"kind": "zman", "zman": key, "offset_minutes": offset}


def timed(start: dict, end: dict, **more) -> dict:
    return rule("timed", time={"from": start, "to": end}, **more)


def test_a_time_of_day_holds_its_start_and_not_its_end():
    climate = read_climate(schedule(timed(clock("08:00"), clock("17:00")), rule("rest")))
    for when, expected in [
        ("07:59", "rest"), ("08:00", "timed"), ("12:00", "timed"),
        ("16:59", "timed"), ("17:00", "rest"), ("23:00", "rest"), ("00:00", "rest"),
    ]:
        assert name_in_force(climate, 10, moment(clock=when)) == expected, when


def test_a_time_of_day_can_run_past_midnight():
    climate = read_climate(schedule(timed(clock("22:00"), clock("06:00")), rule("rest")))
    for when, expected in [
        ("21:59", "rest"), ("22:00", "timed"), ("23:59", "timed"), ("00:00", "timed"),
        ("05:59", "timed"), ("06:00", "rest"), ("12:00", "rest"),
    ]:
        assert name_in_force(climate, 10, moment(clock=when)) == expected, when


def test_every_minute_of_the_day_is_in_one_of_two_halves():
    climate = read_climate(
        schedule(timed(clock("22:30"), clock("06:15")), rule("day", time={"from": clock("06:15"), "to": clock("22:30")}))
    )
    start = at(THURSDAY, "00:00")
    for minute in range(24 * 60):
        when = At(start + timedelta(minutes=minute), TZ, SOURCE)
        local = when.now.time()
        night = local >= datetime(2000, 1, 1, 22, 30).time() or local < datetime(2000, 1, 1, 6, 15).time()
        assert in_force(climate.rules, when, 10).id == ("timed" if night else "day"), local


def test_a_time_of_day_can_go_by_a_zman_with_minutes_before_or_after():
    climate = read_climate(schedule(timed(zman("shkia", -30), zman("netz", 15)), rule("rest")))
    for when, expected in [
        ("16:29", "rest"), ("16:30", "timed"), ("23:00", "timed"),
        ("07:14", "timed"), ("07:15", "rest"), ("12:00", "rest"),
    ]:
        assert name_in_force(climate, 10, moment(clock=when)) == expected, when


def test_the_stretch_of_a_date():
    night = read_climate(schedule(timed(zman("shkia"), clock("06:00")))).rules[0]
    assert window(night, THURSDAY, SOURCE, TZ) == (at(THURSDAY, "17:00"), at(FRIDAY, "06:00"))
    day = read_climate(schedule(timed(clock("08:00"), zman("shkia")))).rules[0]
    assert window(day, THURSDAY, SOURCE, TZ) == (at(THURSDAY, "08:00"), at(THURSDAY, "17:00"))
    assert window(read_climate(schedule(rule("any"))).rules[0], THURSDAY, SOURCE, TZ) is None


def test_a_rule_whose_zman_the_calendar_lacks_is_not_met_that_date():
    climate = read_climate(schedule(timed(zman("shkia"), clock("06:00")), rule("rest")))
    lacking = FakeSource(missing=("shkia",))
    assert window(climate.rules[0], THURSDAY, lacking, TZ) is None
    assert name_in_force(climate, 10, moment(clock="20:00", source=lacking)) == "rest"


def test_the_moments_a_days_stretches_start_and_end():
    climate = read_climate(
        schedule(
            timed(zman("shkia"), clock("06:00")),
            rule("work", time={"from": clock("08:00"), "to": zman("shkia")}),
            rule("rest"),
        )
    )
    assert time_edges(climate.rules, THURSDAY, SOURCE, TZ) == [
        at(THURSDAY, "08:00"), at(THURSDAY, "17:00"), at(FRIDAY, "06:00"),
    ]


def test_clock_changes_do_not_break_a_time_of_day():
    """On the nights the clocks move, a stretch still starts and ends at its clock times."""
    night = read_climate(schedule(timed(clock("22:00"), clock("06:00")))).rules[0]
    for day in (date(2027, 3, 13), date(2027, 11, 6)):  # the clocks move that night
        start, end = window(night, day, SOURCE, TZ)
        assert start == at(day, "22:00")
        assert end == at(day + timedelta(days=1), "06:00")


# --- The time of year -------------------------------------------------------------


def test_a_time_of_year_includes_both_its_dates():
    climate = read_climate(schedule(rule("summer", dates={"from": "06-01", "to": "08-31"}), rule("rest")))
    for day, expected in [
        (date(2027, 5, 31), "rest"), (date(2027, 6, 1), "summer"), (date(2027, 7, 15), "summer"),
        (date(2027, 8, 31), "summer"), (date(2027, 9, 1), "rest"),
    ]:
        assert name_in_force(climate, 10, moment(day)) == expected, day


def test_a_time_of_year_can_run_over_the_new_year():
    climate = read_climate(schedule(rule("winter", dates={"from": "11-15", "to": "03-15"}), rule("rest")))
    for day, expected in [
        (date(2027, 11, 14), "rest"), (date(2027, 11, 15), "winter"), (date(2027, 12, 31), "winter"),
        (date(2028, 1, 1), "winter"), (date(2028, 2, 29), "winter"), (date(2028, 3, 15), "winter"),
        (date(2028, 3, 16), "rest"),
    ]:
        assert name_in_force(climate, 10, moment(day)) == expected, day


def test_across_many_years_winter_and_summer_part_every_date():
    climate = read_climate(
        schedule(
            rule("winter", dates={"from": "10-16", "to": "04-14"}),
            rule("summer", dates={"from": "04-15", "to": "10-15"}),
        )
    )
    day = date(2026, 1, 1)
    while day < date(2046, 1, 1):
        summer = (4, 15) <= (day.month, day.day) <= (10, 15)
        assert name_in_force(climate, 10, moment(day)) == ("summer" if summer else "winter"), day
        day += timedelta(days=1)


def test_the_date_is_the_calendar_date_and_changes_at_midnight():
    climate = read_climate(schedule(rule("june", dates={"from": "06-01", "to": "06-30"}), rule("rest")))
    assert name_in_force(climate, 10, moment(date(2027, 5, 31), "23:59")) == "rest"
    assert name_in_force(climate, 10, moment(date(2027, 6, 1), "00:00")) == "june"


# --- Shabbos and Yom Tov ----------------------------------------------------------


def test_a_rule_can_be_for_shabbos_and_yom_tov_only_or_for_other_days_only():
    climate = read_climate(schedule(rule("holy", days="shabbos"), rule("plain", days="other")))
    assert name_in_force(climate, 10, moment(holy=True)) == "holy"
    assert name_in_force(climate, 10, moment(holy=False)) == "plain"
    every = read_climate(schedule(rule("every", days="all")))
    assert name_in_force(every, 10, moment(holy=True)) == "every"
    assert name_in_force(every, 10, moment(holy=False)) == "every"


def holy_at(when: datetime, holy_dates=(SHABBOS,), comes_in=None, havdalah=None) -> bool:
    return is_holy_at(
        when, TZ,
        lambda day: day in holy_dates,
        comes_in or (lambda day: SOURCE.zman(day, "candle_lighting")),
        havdalah or (lambda day: SOURCE.zman(day, "havdalah")),
    )


def test_shabbos_runs_from_when_it_comes_in_to_havdalah():
    for day, when, expected in [
        (THURSDAY, "23:00", False),
        (FRIDAY, "12:00", False), (FRIDAY, "16:34", False), (FRIDAY, "16:35", True), (FRIDAY, "23:59", True),
        (SHABBOS, "00:00", True), (SHABBOS, "12:00", True), (SHABBOS, "17:44", True),
        (SHABBOS, "17:45", False), (SHABBOS, "23:00", False),
        (SUNDAY, "00:00", False), (SUNDAY, "12:00", False),
    ]:
        assert holy_at(at(day, when)) is expected, (day, when)


def test_on_an_early_week_shabbos_comes_in_at_the_early_time():
    early = lambda day: at(day, "15:10") if day == FRIDAY else None  # noqa: E731
    assert holy_at(at(FRIDAY, "15:09"), comes_in=early) is False
    assert holy_at(at(FRIDAY, "15:10"), comes_in=early) is True


def test_a_run_of_yom_tov_and_shabbos_is_one_stretch():
    """Thursday and Friday Yom Tov into Shabbos: it comes in on Wednesday and goes out on Shabbos."""
    wednesday = THURSDAY - timedelta(days=1)
    run = (THURSDAY, FRIDAY, SHABBOS)
    comes_in = lambda day: at(day, "16:30")  # noqa: E731  candle lighting each of those evenings
    havdalah = lambda day: at(day, "17:45") if day == SHABBOS else None  # noqa: E731
    for day, when, expected in [
        (wednesday, "16:29", False), (wednesday, "16:30", True),
        (THURSDAY, "12:00", True), (THURSDAY, "20:00", True),
        (FRIDAY, "03:00", True), (FRIDAY, "17:30", True),
        (SHABBOS, "17:44", True), (SHABBOS, "17:45", False),
    ]:
        assert holy_at(at(day, when), run, comes_in, havdalah) is expected, (day, when)


def test_a_havdalah_after_midnight_still_ends_it():
    late = lambda day: at(SUNDAY, "00:20") if day == SHABBOS else None  # noqa: E731
    assert holy_at(at(SUNDAY, "00:19"), havdalah=late) is True
    assert holy_at(at(SUNDAY, "00:20"), havdalah=late) is False


def test_a_time_the_calendar_lacks_is_not_made_up():
    nothing = lambda day: None  # noqa: E731
    with pytest.raises(ZmanUnavailableError):
        holy_at(at(FRIDAY, "16:00"), comes_in=nothing)
    with pytest.raises(ZmanUnavailableError):
        holy_at(at(SHABBOS, "16:00"), havdalah=nothing)
    # A plain weekday asks the calendar for neither.
    assert holy_at(at(date(2027, 1, 12), "16:00"), comes_in=nothing, havdalah=nothing) is False


# --- Every condition together -----------------------------------------------------


def test_every_condition_of_a_rule_must_be_met():
    climate = read_climate(
        schedule(
            rule(
                "winter_shabbos_night", high=5, days="shabbos",
                dates={"from": "11-01", "to": "03-31"},
                time={"from": clock("22:00"), "to": clock("07:00")},
            )
        )
    )
    met = moment(FRIDAY, "23:00", holy=True)
    assert name_in_force(climate, 0, met) == "winter_shabbos_night"
    assert name_in_force(climate, 5, met) is None  # too warm
    assert name_in_force(climate, None, met) is None  # not known
    assert name_in_force(climate, 0, moment(FRIDAY, "23:00", holy=False)) is None
    assert name_in_force(climate, 0, moment(FRIDAY, "21:00", holy=True)) is None
    assert name_in_force(climate, 0, moment(date(2027, 6, 18), "23:00", holy=True)) is None


# --- The wait before a band takes over -------------------------------------------


START = at(THURSDAY, "12:00")
WAIT = timedelta(minutes=15)


def minutes(count: float) -> datetime:
    return START + timedelta(minutes=count)


def read(was: Outdoor, value, after: float, climate=BANDS) -> Outdoor:
    return reading_taken(climate, was, value, At(minutes(after), TZ, SOURCE))


def test_the_first_reading_is_taken_at_once():
    assert read(Outdoor(), 8.0, 0) == Outdoor(steady=8.0)


def test_a_reading_in_the_same_band_is_taken_at_once():
    assert read(Outdoor(steady=8.0), 11.5, 1) == Outdoor(steady=11.5)


def test_a_reading_in_another_band_waits_15_minutes():
    state = read(Outdoor(steady=8.0), 13.0, 0)
    assert state == Outdoor(steady=8.0, pending_since=minutes(0))
    state = read(state, 13.2, 14.9)
    assert state.steady == 8.0 and state.pending_since == minutes(0)
    state = read(state, 13.4, 15)
    assert state == Outdoor(steady=13.4)
    assert rule_now(BANDS, state, At(minutes(15), TZ, SOURCE)).id == "mild"


def test_a_reading_that_comes_back_ends_the_wait():
    state = read(Outdoor(steady=11.8), 12.1, 0)
    state = read(state, 11.9, 10)
    assert state == Outdoor(steady=11.9)
    # The next time it crosses, the wait starts again.
    state = read(state, 12.2, 12)
    assert state.pending_since == minutes(12)
    assert read(state, 12.2, 20).steady == 11.9
    assert read(state, 12.2, 27).steady == 12.2


def test_a_temperature_wobbling_at_an_edge_never_changes_the_rule():
    state = Outdoor(steady=11.9)
    for minute in range(0, 600, 5):
        state = read(state, 12.1 if minute % 10 == 0 else 11.9, minute)
        assert rule_now(BANDS, state, At(minutes(minute), TZ, SOURCE)).id == "cold", minute


def test_a_wait_of_no_minutes_takes_every_reading_at_once():
    climate = read_climate(schedule(rule("cold", high=12), rule("mild", low=12), settle_minutes=0))
    assert read(Outdoor(steady=8.0), 13.0, 0, climate) == Outdoor(steady=13.0)


def test_the_wait_is_the_one_the_schedule_gives():
    climate = read_climate(schedule(rule("cold", high=12), rule("mild", low=12), settle_minutes=40))
    state = read(Outdoor(steady=8.0), 13.0, 0, climate)
    assert read(state, 13.0, 39, climate).steady == 8.0
    assert read(state, 13.0, 40, climate).steady == 13.0


def test_a_time_of_day_takes_effect_at_once_with_no_wait():
    climate = read_climate(
        schedule(
            rule("night", high=12, time={"from": clock("22:00"), "to": clock("06:00")}),
            rule("cold", high=12),
            rule("mild", low=12),
        )
    )
    state = Outdoor(steady=8.0)
    assert rule_now(climate, state, moment(clock="21:59")).id == "cold"
    assert rule_now(climate, state, moment(clock="22:00")).id == "night"
    assert rule_now(climate, state, moment(FRIDAY, "06:00")).id == "cold"


# --- No reading: the backup rules ---------------------------------------------------


WITH_BACKUP = read_climate(
    schedule(
        rule("cold", high=12),
        rule("mild", low=12),
        backup=[rule("backup_night", time={"from": clock("22:00"), "to": clock("06:00")}), rule("backup_day")],
    )
)


def test_with_no_reading_the_last_one_holds_for_30_minutes():
    state = read(Outdoor(steady=8.0), None, 0, WITH_BACKUP)
    assert state == Outdoor(steady=8.0, unknown_since=minutes(0))
    state = read(state, None, 29.9, WITH_BACKUP)
    assert not state.backup
    assert rule_now(WITH_BACKUP, state, At(minutes(29.9), TZ, SOURCE)).id == "cold"


def test_after_30_minutes_with_no_reading_the_backup_rules_run():
    state = read(Outdoor(steady=8.0), None, 0, WITH_BACKUP)
    state = read(state, None, 30, WITH_BACKUP)
    assert state == Outdoor(unknown_since=minutes(0), backup=True)
    assert rule_now(WITH_BACKUP, state, moment(clock="12:30")).id == "backup_day"
    assert rule_now(WITH_BACKUP, state, moment(clock="23:00")).id == "backup_night"


def test_a_reading_that_returns_within_30_minutes_carries_on():
    state = read(Outdoor(steady=8.0), None, 0, WITH_BACKUP)
    assert read(state, 9.0, 20, WITH_BACKUP) == Outdoor(steady=9.0)


def test_a_reading_that_returns_ends_the_backup_at_once():
    state = Outdoor(unknown_since=minutes(0), backup=True)
    state = read(state, 14.0, 90, WITH_BACKUP)
    assert state == Outdoor(steady=14.0)
    assert rule_now(WITH_BACKUP, state, At(minutes(90), TZ, SOURCE)).id == "mild"


def test_a_house_that_has_never_had_a_reading_waits_and_then_runs_the_backup():
    state = read(Outdoor(), None, 0, WITH_BACKUP)
    assert state.waiting
    assert rule_now(WITH_BACKUP, state, At(minutes(0), TZ, SOURCE)) is None
    state = read(state, None, 30, WITH_BACKUP)
    assert state.backup and not state.waiting
    assert rule_now(WITH_BACKUP, state, moment(clock="12:30")).id == "backup_day"


def test_with_no_backup_rules_nothing_is_in_force_without_a_reading():
    assert rule_now(BANDS, Outdoor(backup=True), moment()) is None


def test_a_gap_in_the_readings_does_not_shorten_the_wait():
    state = read(Outdoor(steady=8.0), 13.0, 0, WITH_BACKUP)
    state = read(state, None, 5, WITH_BACKUP)
    assert state.steady == 8.0 and state.pending_since == minutes(0)
    state = read(state, 13.0, 10, WITH_BACKUP)
    assert state.steady == 8.0
    assert read(state, 13.0, 15, WITH_BACKUP) == Outdoor(steady=13.0)


def test_take_reading_goes_by_the_question_it_is_given():
    never_same = lambda one, other: False  # noqa: E731
    state = take_reading(Outdoor(steady=1.0), 2.0, minutes(0), never_same, WAIT)
    assert state.pending_since == minutes(0)
    assert take_reading(state, 2.0, minutes(15), never_same, WAIT) == Outdoor(steady=2.0)
    assert take_reading(Outdoor(steady=1.0), None, minutes(0), never_same, WAIT, timedelta(0)).backup


# --- What is set --------------------------------------------------------------------


SETUP = read_climate(
    schedule(
        rule("cold", high=12, entities={THERMOSTAT: heat(21), BEDROOM: heat(19), HEATER: {"state": "on"}}),
        rule("mild", low=12, entities={THERMOSTAT: heat(18), HEATER: {"state": "off"}, "light.hall": {"state": "on"}}),
        devices={HEATER: {"pause_hours": 2}, THERMOSTAT: {"pause_hours": 4}},
    )
)
COLD, MILD = SETUP.rules


def test_a_rule_coming_into_force_sets_each_of_its_devices():
    actions, marks = to_set(SETUP, COLD, {})
    assert actions == {THERMOSTAT: heat(21), BEDROOM: heat(19), HEATER: {"state": "on"}}
    assert set(marks) == {THERMOSTAT, BEDROOM, HEATER}


def test_the_same_setting_is_not_sent_again():
    _, marks = to_set(SETUP, COLD, {})
    assert to_set(SETUP, COLD, marks) == ({}, marks)


def test_another_rule_sets_what_it_holds_and_leaves_the_rest_as_is():
    _, marks = to_set(SETUP, COLD, {})
    actions, after = to_set(SETUP, MILD, marks)
    # The bedroom is not in the mild rule: it is left as is and forgotten.
    assert actions == {THERMOSTAT: heat(18), HEATER: {"state": "off"}}
    assert set(after) == {THERMOSTAT, HEATER}
    # Back to cold: everything is set again, the bedroom too.
    again, _ = to_set(SETUP, COLD, after)
    assert set(again) == {THERMOSTAT, BEDROOM, HEATER}


def test_an_entity_that_is_not_a_climate_device_is_never_set():
    actions, marks = to_set(SETUP, MILD, {})
    assert "light.hall" not in actions and "light.hall" not in marks


def test_a_device_moved_out_of_climate_is_no_longer_set():
    body = schedule(rule("cold", entities={THERMOSTAT: heat(21), FAN: {"state": "on"}}), regular=[FAN])
    climate = read_climate(body)
    actions, marks = to_set(climate, climate.rules[0], {FAN: "old"})
    assert set(actions) == {THERMOSTAT} and set(marks) == {THERMOSTAT}


def test_a_device_held_is_left_alone_and_its_mark_kept():
    _, marks = to_set(SETUP, COLD, {})
    actions, after = to_set(SETUP, MILD, marks, held={THERMOSTAT})
    assert actions == {HEATER: {"state": "off"}}
    assert after[THERMOSTAT] == marks[THERMOSTAT]
    # Still held when the rule is cold again: nothing to do, the mark fits.
    assert THERMOSTAT not in to_set(SETUP, COLD, after, held={THERMOSTAT})[0]


def test_a_device_held_from_the_start_gets_no_mark():
    actions, marks = to_set(SETUP, COLD, {}, held={THERMOSTAT})
    assert THERMOSTAT not in actions and THERMOSTAT not in marks


def test_when_a_pause_ends_the_device_is_set_to_the_rule_then_in_force():
    _, marks = to_set(SETUP, COLD, {})
    # The house takes the mark out when the pause ends, so the device is set afresh.
    without = {entity_id: mark for entity_id, mark in marks.items() if entity_id != THERMOSTAT}
    assert to_set(SETUP, COLD, without)[0] == {THERMOSTAT: heat(21)}
    assert to_set(SETUP, MILD, without)[0] == {THERMOSTAT: heat(18), HEATER: {"state": "off"}}


def test_a_setting_changed_in_the_same_rule_is_sent():
    _, marks = to_set(SETUP, COLD, {})
    edited = read_climate(schedule(rule("cold", high=12, entities={THERMOSTAT: heat(22), BEDROOM: heat(19)})))
    actions, _ = to_set(edited, edited.rules[0], marks)
    assert actions == {THERMOSTAT: heat(22)}


def test_with_no_rule_in_force_nothing_is_set_and_nothing_remembered():
    _, marks = to_set(SETUP, COLD, {})
    assert to_set(SETUP, None, marks) == ({}, {})
    assert to_set(SETUP, None, marks, held={BEDROOM}) == ({}, {BEDROOM: marks[BEDROOM]})


def test_a_change_by_hand_holds_for_the_devices_own_hours():
    changed = at(THURSDAY, "14:10")
    assert pause_ends(changed, SETUP, THERMOSTAT) == at(THURSDAY, "18:10")
    assert pause_ends(changed, SETUP, HEATER) == at(THURSDAY, "16:10")
    assert pause_ends(changed, SETUP, BEDROOM) == at(THURSDAY, "15:10")


def test_switching_a_device_off():
    assert switched_off(FAN) == {"state": "off"}
    assert switched_off(HEATER) == {"state": "off"}
    thermostat = switched_off(THERMOSTAT)["set"][0]
    assert (thermostat["service"], thermostat["data"]) == ("set_hvac_mode", {"hvac_mode": "off"})
    humidifier = switched_off("humidifier.cellar")["set"][0]
    assert humidifier["service"] == "turn_off" and humidifier["expect"] == {"states": ["off"]}
    # Each is a setting the house can carry out.
    body = schedule(rule("off", entities={e: switched_off(e) for e in (FAN, HEATER, THERMOSTAT, "humidifier.cellar")}))
    assert read_climate(body) is not None


# --- Away mode ----------------------------------------------------------------------


HOUSE = {
    "living_room": [THERMOSTAT, "light.lamp"],
    "bedroom": [BEDROOM],
    "den": [FAN, HEATER, "water_heater.boiler"],
}


def test_everything_off_switches_every_climate_device_off():
    off = switched_off_now(SETUP, "off", (), HOUSE, [SETUP.rules])
    # The heater was moved into climate. The lamp and the water heater are regular.
    assert off == {THERMOSTAT, BEDROOM, FAN, HEATER}


def test_only_some_rooms_switches_off_the_devices_of_the_rest():
    assert switched_off_now(SETUP, "rooms", {"den"}, HOUSE, [SETUP.rules]) == {THERMOSTAT, BEDROOM}
    assert switched_off_now(SETUP, "rooms", (), HOUSE, [SETUP.rules]) == {THERMOSTAT, BEDROOM, FAN, HEATER}


def test_a_preset_and_the_regular_schedule_switch_nothing_off():
    assert switched_off_now(SETUP, None, (), HOUSE, [SETUP.rules]) == set()
    assert switched_off_now(SETUP, "summer", (), HOUSE, [SETUP.rules]) == set()


def test_a_device_the_rules_name_that_is_in_no_room_is_switched_off_too():
    assert switched_off_now(SETUP, "off", (), {}, [SETUP.rules]) == {THERMOSTAT, BEDROOM, HEATER}


def test_the_word_for_how_the_house_is_away():
    assert mode_key(None) == ""
    assert mode_key("off") == "off"
    assert mode_key("summer") == "summer"
    assert mode_key("rooms", {"den", "attic"}) == "rooms:attic,den"


# --- One look after another ---------------------------------------------------------


def looked(kept, value, after: float, **more):
    return look(kept, SETUP, At(minutes(after), TZ, SOURCE), value, **more)


def test_the_first_look_sets_the_rule_in_force():
    kept, actions, in_rule = looked(Kept(), 8.0, 0)
    assert in_rule.id == "cold"
    assert actions == {THERMOSTAT: heat(21), BEDROOM: heat(19), HEATER: {"state": "on"}}
    # The next look, with nothing changed, sets nothing.
    again, actions, _ = looked(kept, 8.5, 1)
    assert actions == {}
    assert again.marks == kept.marks


def test_a_new_band_sets_its_devices_only_after_the_wait():
    kept, _, _ = looked(Kept(), 8.0, 0)
    kept, actions, in_rule = looked(kept, 14.0, 5)
    assert actions == {} and in_rule.id == "cold"
    kept, actions, in_rule = looked(kept, 14.0, 20)
    assert in_rule.id == "mild"
    assert actions == {THERMOSTAT: heat(18), HEATER: {"state": "off"}}


def test_a_change_by_hand_holds_a_device_and_then_it_is_set_again():
    kept, _, _ = looked(Kept(), 8.0, 0)
    kept = changed_by_hand(kept, SETUP, THERMOSTAT, minutes(10))
    assert kept.paused == {THERMOSTAT: minutes(10 + 4 * 60)}
    assert THERMOSTAT not in kept.marks
    # A new band meanwhile: the heater follows, the thermostat is left.
    kept, _, _ = looked(kept, 14.0, 30)
    kept, actions, _ = looked(kept, 14.0, 50)
    assert actions == {HEATER: {"state": "off"}}
    # A minute before the four hours are up, still held.
    kept, actions, _ = looked(kept, 14.0, 10 + 4 * 60 - 1)
    assert actions == {} and THERMOSTAT in kept.paused
    # When they are up it is set to the rule then in force.
    kept, actions, _ = looked(kept, 14.0, 10 + 4 * 60)
    assert actions == {THERMOSTAT: heat(18)}
    assert kept.paused == {}


def test_a_second_change_by_hand_counts_the_hours_from_then():
    kept = changed_by_hand(Kept(), SETUP, THERMOSTAT, minutes(0))
    kept = changed_by_hand(kept, SETUP, THERMOSTAT, minutes(90))
    assert kept.paused == {THERMOSTAT: minutes(90 + 240)}


def test_a_change_by_hand_to_a_regular_device_is_nothing_to_climate():
    assert changed_by_hand(Kept(), SETUP, "light.lamp", minutes(0)) == Kept()


def test_a_suspended_device_is_left_until_it_is_resumed():
    kept, _, _ = looked(suspend(Kept(), THERMOSTAT, None), 8.0, 0)
    assert THERMOSTAT not in kept.marks
    kept, actions, _ = looked(kept, 8.0, 5000)
    assert actions == {}
    kept, actions, _ = looked(resume(kept, THERMOSTAT), 8.0, 5001)
    assert actions == {THERMOSTAT: heat(21)}
    assert kept.suspended == {}


def test_a_suspension_with_an_end_ends_by_itself():
    kept, _, _ = looked(suspend(Kept(), THERMOSTAT, minutes(60)), 8.0, 0)
    kept, actions, _ = looked(kept, 8.0, 59)
    assert actions == {}
    kept, actions, _ = looked(kept, 8.0, 60)
    assert actions == {THERMOSTAT: heat(21)} and kept.suspended == {}


def test_resuming_ends_a_pause_too():
    kept, _, _ = looked(Kept(), 8.0, 0)
    kept = changed_by_hand(kept, SETUP, THERMOSTAT, minutes(1))
    kept, actions, _ = looked(resume(kept, THERMOSTAT), 8.0, 2)
    assert actions == {THERMOSTAT: heat(21)} and kept.paused == {}


def test_away_switches_the_devices_off_and_coming_back_sets_them_again():
    kept, _, _ = looked(Kept(), 8.0, 0)
    everything = switched_off_now(SETUP, "off", (), HOUSE, [SETUP.rules])
    kept, actions, _ = looked(kept, 8.0, 10, mode="off", off=everything)
    assert actions == {e: switched_off(e) for e in everything}
    # While away nothing is sent again, whatever the temperature does.
    kept, actions, _ = looked(kept, 14.0, 20, mode="off", off=everything)
    kept, actions, _ = looked(kept, 14.0, 40, mode="off", off=everything)
    assert actions == {}
    # Back home: each device goes to the rule then in force. The fan and the
    # bedroom are not in the mild rule and are left as they are, off.
    kept, actions, in_rule = looked(kept, 14.0, 60)
    assert in_rule.id == "mild"
    assert actions == {THERMOSTAT: heat(18), HEATER: {"state": "off"}}
    assert kept.mode == ""


def test_a_pause_does_not_keep_a_device_on_when_everything_off_starts():
    kept, _, _ = looked(Kept(), 8.0, 0)
    kept = changed_by_hand(kept, SETUP, THERMOSTAT, minutes(5))
    kept = suspend(kept, BEDROOM, None)
    everything = switched_off_now(SETUP, "off", (), HOUSE, [SETUP.rules])
    kept, actions, _ = looked(kept, 8.0, 10, mode="off", off=everything)
    assert THERMOSTAT in actions and BEDROOM in actions
    assert kept.paused == {} and kept.suspended == {}


def test_a_change_by_hand_while_away_holds_and_then_the_device_is_switched_off_again():
    everything = switched_off_now(SETUP, "off", (), HOUSE, [SETUP.rules])
    kept, _, _ = looked(Kept(), 8.0, 0, mode="off", off=everything)
    kept = changed_by_hand(kept, SETUP, THERMOSTAT, minutes(30))
    kept, actions, _ = looked(kept, 8.0, 31, mode="off", off=everything)
    assert actions == {}
    kept, actions, _ = looked(kept, 8.0, 30 + 240, mode="off", off=everything)
    assert actions == {THERMOSTAT: switched_off(THERMOSTAT)}


def test_with_only_some_rooms_the_rooms_kept_follow_the_rules():
    rest = switched_off_now(SETUP, "rooms", {"living_room"}, HOUSE, [SETUP.rules])
    kept, actions, _ = looked(Kept(), 8.0, 0, mode=mode_key("rooms", {"living_room"}), off=rest)
    assert actions == {
        THERMOSTAT: heat(21),
        BEDROOM: switched_off(BEDROOM), FAN: switched_off(FAN), HEATER: switched_off(HEATER),
    }


# --- What a device reports -----------------------------------------------------------


def test_what_counts_as_a_change_to_the_settings_of_a_device():
    was = {"temperature": 21, "current_temperature": 19.5, "fan_mode": "auto", "hvac_action": "heating"}
    assert settings_changed("heat", was, "heat", {**was, "temperature": 23})
    assert settings_changed("heat", was, "off", was)
    assert settings_changed("heat", was, "heat", {**was, "fan_mode": "high"})
    assert settings_changed("on", {"percentage": 33}, "on", {"percentage": 66})


def test_what_a_device_measures_is_not_a_change_to_its_settings():
    was = {"temperature": 21, "current_temperature": 19.5, "hvac_action": "heating"}
    assert not settings_changed("heat", was, "heat", {**was, "current_temperature": 20.1})
    assert not settings_changed("heat", was, "heat", {**was, "hvac_action": "idle"})
    assert not settings_changed("heat", was, "heat", dict(was))


def test_going_out_of_reach_and_coming_back_is_not_a_change():
    was = {"temperature": 21}
    assert not settings_changed("heat", was, "unavailable", {})
    assert not settings_changed("unavailable", {}, "heat", was)
    assert not settings_changed("unknown", {}, "cool", {"temperature": 24})
    assert not settings_changed(None, {}, "heat", was)


# --- What is stored ------------------------------------------------------------------


def test_what_the_house_keeps_comes_back_as_it_was_stored():
    kept, _, _ = looked(Kept(), 8.0, 0)
    kept = changed_by_hand(kept, SETUP, THERMOSTAT, minutes(5))
    kept = suspend(suspend(kept, BEDROOM, None), HEATER, minutes(90))
    kept, _, _ = looked(kept, 14.0, 6, mode="summer")
    assert kept.outdoor.pending_since == minutes(6)
    assert Kept.from_stored(json.loads(json.dumps(kept.as_stored()))) == kept


def test_what_is_stored_and_not_understood_is_dropped():
    assert Kept.from_stored(None) == Kept()
    assert Kept.from_stored("climate") == Kept()
    stored = {
        "outdoor": {"steady": "warm", "pending_since": "yesterday", "backup": "yes"},
        "marks": {THERMOSTAT: 5, BEDROOM: "cold:{}"},
        "paused": {THERMOSTAT: "soon", BEDROOM: "2027-01-14T12:00:00", HEATER: "2027-01-14T12:00:00-05:00"},
        "suspended": {FAN: None, THERMOSTAT: 7},
        "mode": 3,
    }
    kept = Kept.from_stored(stored)
    assert kept.outdoor == Outdoor()
    assert kept.marks == {BEDROOM: "cold:{}"}
    assert list(kept.paused) == [HEATER]
    assert kept.suspended == {FAN: None}
    assert kept.mode == ""


# --- What is shown of climate --------------------------------------------------------


def test_each_device_is_shown_by_where_it_stands():
    kept, _, in_rule = looked(Kept(), 8.0, 0)
    shown = device_states(SETUP, kept, in_rule, [THERMOSTAT, BEDROOM, HEATER, FAN, "light.hall"])
    assert shown == {
        THERMOSTAT: {"state": "rule", "action": heat(21)},
        BEDROOM: {"state": "rule", "action": heat(19)},
        HEATER: {"state": "rule", "action": {"state": "on"}},
        # A climate device the rule in force does not set.
        FAN: {"state": "left"},
        # The hall light is not a climate device, so it is not shown.
    }


def test_with_no_rule_in_force_every_device_is_left():
    shown = device_states(SETUP, Kept(), None, [THERMOSTAT, HEATER])
    assert shown == {THERMOSTAT: {"state": "left"}, HEATER: {"state": "left"}}


def test_a_pause_and_a_suspension_are_shown_with_their_ends():
    kept, _, in_rule = looked(Kept(), 8.0, 0)
    kept = changed_by_hand(kept, SETUP, THERMOSTAT, minutes(5))
    kept = suspend(suspend(kept, BEDROOM, None), HEATER, minutes(90))
    shown = device_states(SETUP, kept, in_rule, [THERMOSTAT, BEDROOM, HEATER])
    assert shown == {
        THERMOSTAT: {"state": "paused", "until": minutes(5) + timedelta(hours=4)},
        BEDROOM: {"state": "suspended", "until": None},
        HEATER: {"state": "suspended", "until": minutes(90)},
    }


def test_a_device_away_mode_switched_off_is_shown_so():
    kept, _, in_rule = looked(Kept(), 8.0, 0, mode="off", off={THERMOSTAT, HEATER})
    shown = device_states(SETUP, kept, in_rule, [THERMOSTAT, BEDROOM], off={THERMOSTAT, HEATER})
    assert shown == {
        THERMOSTAT: {"state": "off"},
        BEDROOM: {"state": "rule", "action": heat(19)},
    }


def test_a_device_suspended_while_away_is_shown_as_suspended():
    kept, _, in_rule = looked(Kept(), 8.0, 0, mode="off", off={THERMOSTAT})
    kept = suspend(kept, THERMOSTAT, None)
    shown = device_states(SETUP, kept, in_rule, [THERMOSTAT], off={THERMOSTAT})
    assert shown == {THERMOSTAT: {"state": "suspended", "until": None}}
