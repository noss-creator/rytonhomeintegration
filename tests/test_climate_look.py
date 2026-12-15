"""Climate: the house's setup, and one look at the house.

Runs without Home Assistant. Uses the pretend house of test_day_list: every
day has Morning at 07:00, Sunset at 18:00 and Night at 23:00, each turning
on one scene in the hall. The rollover is 04:00.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from dataclasses import replace

import pytest

from engine.climate_calc import COOL, DRY, HEAT, IDLE, Weather
from engine.climate_look import (
    AWAY,
    IN_USE,
    PAUSED,
    SUSPENDED,
    ClientKept,
    Kept,
    Seen,
    as_stored,
    at_night,
    away_units,
    changed_by_hand,
    client_sets,
    combined_mode,
    from_stored,
    gather,
    logged,
    look,
    next_moment,
    resume,
    room_moments,
    settings_changed,
    suspend,
    thermostat_sets,
    unit_moments,
)
from engine.climate_setup import is_climate_device, read_setup
from engine.time_resolver import ScheduleError

from .test_day_list import TUESDAY, TZ, at, build, make_schedule

NOW = at(TUESDAY, "12:00")
MONDAY = TUESDAY - timedelta(days=1)


def climate(devices=None, house=None, **more):
    return {
        "climate": {
            "version": 2,
            "outdoor": "sensor.outdoor",
            "weather": "weather.home",
            "house": house or {},
            "devices": devices
            if devices is not None
            else {
                "climate.hall": {"room": "hall", "type": "bedroom"},
                "climate.study": {"room": "study"},
            },
            **more,
        }
    }


def setup_of(devices=None, house=None, **more):
    return read_setup(climate(devices, house, **more))


def hours(count: float) -> datetime:
    return NOW + timedelta(hours=count)


# --- The setup ------------------------------------------------------------------------


def test_no_climate_is_no_setup() -> None:
    assert read_setup(None) is None
    assert read_setup({}) is None
    assert read_setup({"climate": None}) is None


def test_the_climate_rules_of_before_are_no_setup() -> None:
    old = {"climate": {"outdoor": "sensor.outdoor", "rules": [{"id": "cold", "name": "Cold"}]}}
    assert read_setup(old) is None
    assert not is_climate_device(old, "climate.hall")


def test_a_plain_setup() -> None:
    setup = setup_of()
    assert setup.outdoor == "sensor.outdoor"
    assert setup.weather == "weather.home"
    assert not setup.celsius
    assert setup.command_pause == 2
    assert setup.fallback_night == time(23, 0)
    assert setup.fallback_morning == time(7, 0)
    assert setup.house.heat_cutoff == 65
    assert setup.house.weather_limit == 3
    assert setup.house.between == timedelta(hours=2)
    hall = setup.units["climate.hall"]
    assert (hall.kind, hall.room, hall.device.type) == ("split", "hall", "bedroom")
    assert hall.pause == timedelta(hours=1)
    assert hall.device.with_house
    assert is_climate_device(climate(), "climate.hall")
    assert not is_climate_device(climate(), "light.hall")


def test_the_house_settings() -> None:
    setup = setup_of(
        house={
            "heat_preset": "warmer", "cool_preset": {"low": 72, "high": 76}, "walls": "strong",
            "wind": "off", "weather_limit": None, "heat_cutoff": 60, "cool_cutoff": 66,
            "between_hours": 0.5, "gap": 4, "away_heat_below": 55, "away_dry_above": 65,
            "humidity_target": 45, "client_limit": 5,
        },
        command_pause=0, fallback_night="22:30", fallback_morning="06:15",
    )
    house = setup.house
    assert house.heat_preset == "warmer"
    assert house.cool_preset == (72, 76)
    assert (house.walls, house.wind, house.weather_limit) == ("strong", "off", None)
    assert (house.heat_cutoff, house.cool_cutoff, house.gap) == (60, 66, 4)
    assert house.between == timedelta(minutes=30)
    assert (house.away_heat_below, house.away_dry_above, house.humidity_target) == (55, 65, 45)
    assert setup.command_pause == 0
    assert (setup.fallback_night, setup.fallback_morning) == (time(22, 30), time(6, 15))


def test_a_house_in_celsius_is_read_into_fahrenheit() -> None:
    setup = setup_of(
        devices={"climate.hall": {"room": "hall", "night_heat": -1, "heat_preset": {"low": 20, "high": 22}}},
        house={"heat_cutoff": 18, "gap": 2, "away_heat_below": 12, "weather_limit": 1},
        unit="°C",
    )
    assert setup.celsius
    assert setup.house.heat_cutoff == pytest.approx(64.4)
    assert setup.house.gap == pytest.approx(3.6)
    assert setup.house.away_heat_below == pytest.approx(53.6)
    assert setup.house.weather_limit == pytest.approx(1.8)
    hall = setup.units["climate.hall"]
    assert hall.device.night_heat == pytest.approx(-1.8)
    assert hall.device.heat_preset == (pytest.approx(68), pytest.approx(71.6))
    # Left out, the limit is still the calculator's own 3°F.
    assert setup_of(unit="°C").house.weather_limit == pytest.approx(3)


def test_each_kind_of_entity() -> None:
    setup = setup_of(
        devices={
            "climate.a": {"kind": "radiator"},
            "humidifier.b": {},
            "humidifier.c": {"kind": "dehumidifier", "humidity_sensor": "sensor.c"},
            "fan.d": {"room": "hall"},
            "switch.e": {"kind": "switch_heat", "temperature_sensor": "sensor.e", "room": "hall"},
            "input_boolean.f": {"kind": "switch_cool", "temperature_sensor": "sensor.f"},
            "switch.g": {"kind": "dehumidifier"},
        }
    )
    assert [unit.kind for unit in setup.units.values()] == [
        "radiator", "humidifier", "dehumidifier", "fan", "switch_heat", "switch_cool", "dehumidifier",
    ]
    assert not setup.units["switch.e"].device.can_cool
    assert not setup.units["input_boolean.f"].device.can_heat


@pytest.mark.parametrize(
    "broken",
    [
        {"devices": {"light.hall": {}}},
        {"devices": {"climate.hall": {"kind": "fan"}}},
        {"devices": {"fan.hall": {"kind": "split"}}},
        {"devices": {"switch.heater": {"kind": "switch_heat"}}},  # no room sensor
        {"devices": {"switch.heater": {}}},
        {"devices": {"climate.hall": {"type": "kitchen"}}},
        {"devices": {"climate.hall": {"heat_preset": "tropical"}}},
        {"devices": {"climate.hall": {"heat_preset": {"low": 80, "high": 70}}}},
        {"devices": {"climate.hall": {"night_minutes": 1000}}},
        {"devices": {"climate.hall": {"night_minutes": 1.5}}},
        {"devices": {"climate.hall": {"pause_hours": 0}}},
        {"devices": {"climate.hall": {"temperature_sensor": "light.x"}}},
        {"devices": {"climate.hall": {"room": "Hall!"}}},
        {"devices": {"climate.hall": "bedroom"}},
        {"devices": {"Climate Hall": {}}},
        {"devices": []},
        {"house": {"walls": "fierce"}},
        {"house": {"heat_cutoff": "65"}},
        {"house": {"gap": -1}},
        {"house": {"away_heat_below": 200}},
        {"house": []},
        {"outdoor": "weather.home"},
        {"weather": "sensor.outdoor"},
        {"unit": "K"},
        {"command_pause": -1},
        {"fallback_night": "late"},
    ],
)
def test_a_setup_that_is_not_understood_is_refused_whole(broken) -> None:
    body = climate()
    body["climate"].update(broken)
    with pytest.raises(ScheduleError):
        read_setup(body)
    assert not is_climate_device(body, "climate.hall")


def test_only_a_thermostat_is_in_a_shared_system() -> None:
    setup = setup_of(devices={"climate.a": {"system": "vrf"}, "fan.b": {"system": "vrf"}})
    assert setup.units["climate.a"].system == "vrf"
    assert setup.units["fan.b"].system is None


# --- Night and morning ----------------------------------------------------------------


def test_a_room_goes_by_the_houses_night_and_morning() -> None:
    setup = setup_of()
    day_list = build(make_schedule(), TUESDAY)
    assert room_moments(day_list, "hall", TZ, setup) == (at(TUESDAY, "23:00"), at(TUESDAY, "07:00"))
    assert room_moments(day_list, "study", TZ, setup) == (at(TUESDAY, "23:00"), at(TUESDAY, "07:00"))
    assert room_moments(day_list, None, TZ, setup) == (at(TUESDAY, "23:00"), at(TUESDAY, "07:00"))


def test_a_room_goes_by_its_own_night_and_morning() -> None:
    schedule = make_schedule()
    automations = {a["id"]: a for a in schedule["days"]["weekday"]["automations"]}
    automations["night"]["room_times"] = {"hall": {"minutes": -60}, "study": {"minutes": -30}}
    automations["morning"]["room_times"] = {"hall": {"minutes": 30}, "study": {"at": "08:15"}}
    setup = setup_of()
    day_list = build(schedule, TUESDAY)
    assert room_moments(day_list, "hall", TZ, setup) == (at(TUESDAY, "22:00"), at(TUESDAY, "07:30"))
    # The study is set by neither, and still has its Morning time. A room
    # Night sets nothing in has no Night time of its own.
    assert room_moments(day_list, "study", TZ, setup) == (at(TUESDAY, "23:00"), at(TUESDAY, "08:15"))
    # A central zone goes by the house's.
    assert room_moments(day_list, "hall", TZ, setup, central=True) == (
        at(TUESDAY, "23:00"), at(TUESDAY, "07:00"),
    )


def test_a_room_goes_by_the_clients_night_time_and_a_night_party() -> None:
    setup = setup_of()
    child = build(make_schedule(), TUESDAY, room_night={"hall": {"minutes": 120}})
    assert room_moments(child, "hall", TZ, setup)[0] == at(TUESDAY, "21:00")
    adult = build(make_schedule(), TUESDAY, room_night={"hall": {"mode": "adult", "minutes": 60}})
    assert room_moments(adult, "hall", TZ, setup)[0] == at(TUESDAY, "00:00", 1)
    party = build(make_schedule(), TUESDAY, simcha=True)  # the hall, at 01:00
    assert room_moments(party, "hall", TZ, setup)[0] == at(TUESDAY, "01:00", 1)
    assert room_moments(party, "study", TZ, setup)[0] == at(TUESDAY, "23:00")


def test_a_date_with_no_night_or_morning_uses_the_fallback_times() -> None:
    schedule = make_schedule()
    schedule["days"]["weekday"]["automations"] = [
        a for a in schedule["days"]["weekday"]["automations"] if a["id"] == "sunset"
    ]
    day_list = build(schedule, TUESDAY)
    assert room_moments(day_list, "hall", TZ, setup_of()) == (at(TUESDAY, "23:00"), at(TUESDAY, "07:00"))
    late = setup_of(fallback_night="00:30", fallback_morning="06:00")
    assert room_moments(day_list, "hall", TZ, late) == (at(TUESDAY, "00:30", 1), at(TUESDAY, "06:00"))


def test_a_devices_own_minutes() -> None:
    setup = setup_of(devices={"climate.hall": {"room": "hall", "night_minutes": -30, "morning_minutes": 15}})
    lists = [build(make_schedule(), MONDAY), build(make_schedule(), TUESDAY)]
    nights, mornings = unit_moments(lists, setup.units["climate.hall"], TZ, setup)
    assert nights == (at(MONDAY, "22:30"), at(TUESDAY, "22:30"))
    assert mornings == (at(MONDAY, "07:15"), at(TUESDAY, "07:15"))


def test_at_night_with_the_head_start() -> None:
    nights = (at(MONDAY, "23:00"), at(TUESDAY, "23:00"))
    mornings = (at(MONDAY, "07:00"), at(TUESDAY, "07:00"))
    assert at_night(at(TUESDAY, "03:00"), nights, mornings)
    assert at_night(at(TUESDAY, "06:59"), nights, mornings)
    assert not at_night(at(TUESDAY, "07:00"), nights, mornings)
    assert not at_night(at(TUESDAY, "06:30"), nights, mornings, lead=30)
    assert at_night(at(TUESDAY, "06:29"), nights, mornings, lead=30)
    assert not at_night(at(TUESDAY, "22:59"), nights, mornings)
    assert at_night(at(TUESDAY, "23:00"), nights, mornings)
    assert not at_night(NOW, (), ())


def test_the_next_moment() -> None:
    nights = (at(MONDAY, "23:00"), at(TUESDAY, "23:00"))
    mornings = (at(MONDAY, "07:00"), at(TUESDAY, "07:00"))
    assert next_moment(at(TUESDAY, "03:00"), nights, mornings, lead=45) == at(TUESDAY, "06:15")
    assert next_moment(NOW, nights, mornings) == at(TUESDAY, "23:00")
    assert next_moment(at(TUESDAY, "23:30"), nights, mornings) is None


# --- Away, and rooms not in use -------------------------------------------------------

ZONED = {
    "climate.hall": {"room": "hall"},
    "climate.study": {"room": "study"},
    "climate.zone": {"room": "hall", "type": "central", "kind": "zone"},
}


def test_a_room_whose_schedules_are_off_is_not_in_use() -> None:
    setup = setup_of(ZONED)
    assert away_units(setup, None) == set()
    assert away_units(setup, None, rooms_off=["hall"]) == {"climate.hall"}


def test_everything_off() -> None:
    assert away_units(setup_of(ZONED), "off") == set(ZONED)


def test_only_some_rooms() -> None:
    setup = setup_of(ZONED)
    assert away_units(setup, "rooms", ["hall"]) == {"climate.study"}
    assert away_units(setup, "rooms", ["hall"], ["hall"]) == {"climate.hall", "climate.study"}
    assert away_units(setup, "rooms", []) == set(ZONED)


def test_a_preset_runs_climate_only_in_the_rooms_the_client_ticked() -> None:
    setup = setup_of(ZONED)
    assert away_units(setup, "summer") == set(ZONED)
    assert away_units(setup, "summer", ["study"]) == {"climate.hall"}


# --- The season -----------------------------------------------------------------------


def test_readings_are_gathered_into_the_day() -> None:
    kept = Kept()
    for quarter in range(8):  # two hours, a reading every 15 minutes
        kept = gather(kept, TUESDAY, 40 + quarter, NOW + timedelta(minutes=15 * quarter))
    assert kept.day_count == 8
    assert kept.day_sum == sum(40 + q for q in range(8))
    assert kept.season == pytest.approx(43.5)  # a new house goes by what it has


def test_a_sensor_that_reports_often_does_not_weigh_more() -> None:
    kept = gather(Kept(), TUESDAY, 40, NOW)
    kept = gather(kept, TUESDAY, 90, NOW + timedelta(minutes=1))
    kept = gather(kept, TUESDAY, 90, NOW + timedelta(minutes=9))
    assert (kept.day_count, kept.day_sum) == (1, 40)
    kept = gather(kept, TUESDAY, 50, NOW + timedelta(minutes=10))
    assert (kept.day_count, kept.day_sum) == (2, 90)


def test_the_day_is_closed_into_the_average_at_midnight() -> None:
    kept = Kept(average=62, season_day=MONDAY.isoformat(), day_sum=100, day_count=2)
    kept = gather(kept, TUESDAY, 30, NOW)
    assert kept.average == pytest.approx(59.6)
    assert (kept.season_day, kept.day_count, kept.day_sum) == (TUESDAY.isoformat(), 1, 30)


def test_a_day_with_no_reading_leaves_the_average() -> None:
    kept = Kept(average=62, season_day=MONDAY.isoformat())
    assert gather(kept, TUESDAY, None, NOW).average == 62


def test_a_new_house_starts_from_its_first_day() -> None:
    kept = gather(Kept(), MONDAY, 48, at(MONDAY, "12:00"))
    assert kept.average is None
    kept = gather(kept, TUESDAY, 30, NOW)
    assert kept.average == 48


# --- One look -------------------------------------------------------------------------

COLD = Kept(average=30, season_day=TUESDAY.isoformat())


def orders_of(looked):
    return {order.entity_id: order for order in looked.orders}


def test_a_cold_room_is_heated() -> None:
    setup = setup_of()
    looked = look(setup, COLD, NOW, TUESDAY, sensor=45, seen={"climate.hall": Seen(own=64), "climate.study": Seen(own=70)})
    found = orders_of(looked)
    assert (found["climate.hall"].mode, found["climate.hall"].target) == (HEAT, 68)
    assert (found["climate.study"].mode, found["climate.study"].target) == (IDLE, None)
    assert looked.shown["climate.hall"]["state"] == IN_USE
    assert looked.shown["climate.hall"]["heat"] == 68
    assert looked.shown["climate.hall"]["cool"] == 74


def test_the_same_is_not_sent_twice() -> None:
    setup = setup_of()
    seen = {"climate.hall": Seen(own=64), "climate.study": Seen(own=70)}
    looked = look(setup, COLD, NOW, TUESDAY, sensor=45, seen=seen)
    again = look(setup, looked.kept, hours(0.25), TUESDAY, sensor=45, seen=seen)
    assert again.orders == ()
    # Colder outdoors raises the target: cold walls.
    colder = look(setup, again.kept, hours(0.5), TUESDAY, sensor=20, seen=seen)
    assert orders_of(colder)["climate.hall"].target == 69


def test_a_bedroom_at_night_and_the_head_start() -> None:
    setup = setup_of()
    lists = [build(make_schedule(), MONDAY), build(make_schedule(), TUESDAY)]
    moments = {e: unit_moments(lists, unit, TZ, setup) for e, unit in setup.units.items()}
    nights = {e: found[0] for e, found in moments.items()}
    mornings = {e: found[1] for e, found in moments.items()}
    seen = {"climate.hall": Seen(own=60), "climate.study": Seen(own=60)}

    def at_time(clock: str, kept=COLD):
        return look(setup, kept, at(TUESDAY, clock), TUESDAY, sensor=45, seen=seen, nights=nights, mornings=mornings)

    night = at_time("05:00")
    assert orders_of(night)["climate.hall"].target == 66  # a bedroom: 2 degrees down
    assert orders_of(night)["climate.study"].target == 68  # "other": no change
    assert night.shown["climate.hall"]["night"]
    # Half an hour before Morning the heating target is at day already.
    early = at_time("06:30", night.kept)
    assert orders_of(early)["climate.hall"].target == 68
    assert ("climate.hall", "went to day") in early.notes
    evening = at_time("23:00", early.kept)
    assert orders_of(evening)["climate.hall"].target == 66
    assert ("climate.hall", "went to night") in evening.notes


def test_the_room_sensor_moves_the_target_and_its_loss_is_shown() -> None:
    setup = setup_of(devices={"climate.hall": {"room": "hall", "temperature_sensor": "sensor.hall"}})
    looked = look(setup, COLD, NOW, TUESDAY, sensor=45, seen={"climate.hall": Seen(own=68, room=66)})
    assert orders_of(looked)["climate.hall"].target == 70
    assert not looked.shown["climate.hall"]["own_sensor"]
    lost = look(setup, COLD, NOW, TUESDAY, sensor=45, seen={"climate.hall": Seen(own=66)})
    assert orders_of(lost)["climate.hall"].target == 68
    assert lost.shown["climate.hall"]["own_sensor"]


def test_a_house_in_celsius_is_sent_celsius() -> None:
    setup = setup_of(devices={"climate.hall": {"room": "hall"}}, unit="°C")
    looked = look(setup, COLD, NOW, TUESDAY, sensor=45, seen={"climate.hall": Seen(own=60, step=0.5)})
    assert orders_of(looked)["climate.hall"].target == 20
    assert looked.shown["climate.hall"]["heat"] == 20


def test_with_nothing_known_of_the_season_nothing_is_sent() -> None:
    looked = look(setup_of(), Kept(), NOW, TUESDAY, seen={"climate.hall": Seen(own=60)})
    assert looked.orders == ()
    # The first outdoor reading is what a new house goes by.
    looked = look(setup_of(), Kept(), NOW, TUESDAY, sensor=30, seen={"climate.hall": Seen(own=60)})
    assert orders_of(looked)["climate.hall"].mode == HEAT


def test_the_weather_service_stands_in_for_the_sensor() -> None:
    looked = look(setup_of(), COLD, NOW, TUESDAY, service=20, seen={"climate.hall": Seen(own=60)})
    assert looked.kept.outdoors.source == "service"
    assert orders_of(looked)["climate.hall"].target == 69


def test_the_heating_cutoff_is_kept_between_looks() -> None:
    setup = setup_of()
    seen = {"climate.hall": Seen(own=66)}
    warm = look(setup, COLD, NOW, TUESDAY, sensor=66, seen=seen)
    assert orders_of(warm)["climate.hall"].mode == IDLE
    still = look(setup, warm.kept, hours(1), TUESDAY, sensor=64, seen=seen)
    assert still.orders == ()  # not yet 2 degrees under the cutoff
    cooler = look(setup, still.kept, hours(2), TUESDAY, sensor=62, seen=seen)
    assert orders_of(cooler)["climate.hall"].mode == HEAT


def test_a_change_from_heating_to_cooling_is_noted() -> None:
    setup = setup_of(house={"between_hours": 0})
    summer = Kept(average=80, season_day=TUESDAY.isoformat())
    heated = look(setup, summer, NOW, TUESDAY, sensor=63.5, seen={"climate.hall": Seen(own=60)})
    assert orders_of(heated)["climate.hall"].mode == HEAT
    cooled = look(setup, heated.kept, hours(3), TUESDAY, sensor=80, seen={"climate.hall": Seen(own=85)})
    assert orders_of(cooled)["climate.hall"].mode == COOL
    assert ("climate.hall", "went from heating to cooling") in cooled.notes


def test_dry_mode_sends_no_target() -> None:
    setup = setup_of(devices={"climate.hall": {"room": "hall"}})
    summer = Kept(average=80, season_day=TUESDAY.isoformat())
    looked = look(
        setup, summer, NOW, TUESDAY, sensor=80,
        seen={"climate.hall": Seen(own=74, humidity=75, has_dry=True)},
    )
    order = orders_of(looked)["climate.hall"]
    assert (order.mode, order.target) == (DRY, None)


def test_a_thermostat_that_cannot_cool() -> None:
    setup = setup_of(devices={"climate.hall": {"room": "hall"}})
    summer = Kept(average=80, season_day=TUESDAY.isoformat())
    looked = look(setup, summer, NOW, TUESDAY, sensor=90, seen={"climate.hall": Seen(own=85, can_cool=False)})
    assert orders_of(looked)["climate.hall"].mode == IDLE


def test_a_device_that_cannot_be_reached_is_left() -> None:
    looked = look(setup_of(), COLD, NOW, TUESDAY, sensor=45, seen={"climate.hall": Seen(there=False)})
    assert "climate.hall" not in orders_of(looked)
    assert looked.shown["climate.hall"]["state"] == "unavailable"


# --- Away -----------------------------------------------------------------------------


def test_away_with_heating_off() -> None:
    setup = setup_of()
    home = look(setup, COLD, NOW, TUESDAY, sensor=45, seen={"climate.hall": Seen(own=60)})
    away = look(setup, home.kept, hours(1), TUESDAY, sensor=45, seen={"climate.hall": Seen(own=60)}, away=["climate.hall"])
    order = orders_of(away)["climate.hall"]
    assert (order.mode, order.target) == (IDLE, None)
    assert away.shown["climate.hall"]["state"] == AWAY
    assert away.shown["climate.hall"]["heat"] is None


def test_away_heating_kicks_in_below_the_temperature_chosen() -> None:
    setup = setup_of(house={"away_heat_below": 55})
    away = look(setup, COLD, NOW, TUESDAY, sensor=45, seen={"climate.hall": Seen(own=60)}, away=["climate.hall", "climate.study"])
    order = orders_of(away)["climate.hall"]
    assert (order.mode, order.target) == (HEAT, 55)


def test_a_thermostat_that_cannot_go_that_low_is_driven_by_the_house() -> None:
    """Away at 38 on a thermostat that takes no less than 50: it is kept off,
    and the house heats by the room's temperature."""
    setup = setup_of(house={"away_heat_below": 38})
    away = ["climate.hall", "climate.study"]

    def at(indoor, kept, hour):
        seen = {"climate.hall": Seen(own=indoor, lowest=50)}
        found = look(setup, kept, hours(hour), TUESDAY, sensor=20, seen=seen, away=away)
        order = orders_of(found).get("climate.hall")
        return found, (order.mode, order.target) if order else None

    found, order = at(45, COLD, 0)
    assert order == (IDLE, None)  # warm enough: off, not heated to 50
    assert found.shown["climate.hall"]["house_driven"] is True
    found, order = at(38.5, found.kept, 1)
    assert order is None  # still off, nothing new to send
    found, order = at(37.5, found.kept, 2)
    assert order == (HEAT, 50)  # under 38: heating, at the lowest it takes
    found, order = at(42.5, found.kept, 3)
    assert order is None  # it goes on heating until 5 degrees over
    found, order = at(43, found.kept, 4)
    assert order == (IDLE, None)
    # With no room temperature the house does not heat.
    seen = {"climate.hall": Seen(own=None, lowest=50)}
    blind = look(setup, COLD, NOW, TUESDAY, sensor=20, seen=seen, away=away)
    assert orders_of(blind)["climate.hall"].mode == IDLE


def test_a_thermostat_that_can_go_that_low_is_sent_the_away_temperature() -> None:
    setup = setup_of(house={"away_heat_below": 55})
    seen = {"climate.hall": Seen(own=60, lowest=50)}
    away = look(setup, COLD, NOW, TUESDAY, sensor=45, seen=seen, away=["climate.hall", "climate.study"])
    order = orders_of(away)["climate.hall"]
    assert (order.mode, order.target) == (HEAT, 55)
    assert "house_driven" not in away.shown["climate.hall"]


def test_coming_back_sets_the_device_afresh() -> None:
    setup = setup_of(devices={"climate.hall": {"room": "hall"}})
    seen = {"climate.hall": Seen(own=70)}
    home = look(setup, COLD, NOW, TUESDAY, sensor=45, seen=seen)
    away = look(setup, home.kept, hours(1), TUESDAY, sensor=45, seen=seen, away=["climate.hall"])
    assert away.orders == ()  # it was off and stays off
    back = look(setup, away.kept, hours(2), TUESDAY, sensor=45, seen=seen)
    assert orders_of(back)["climate.hall"].mode == IDLE  # sent again, to be sure of it


def test_a_hold_does_not_keep_a_device_on_when_it_becomes_away() -> None:
    setup = setup_of(devices={"climate.hall": {"room": "hall", "pause_hours": 6}})
    seen = {"climate.hall": Seen(own=60)}
    home = look(setup, COLD, NOW, TUESDAY, sensor=45, seen=seen)
    kept = changed_by_hand(home.kept, setup, "climate.hall", hours(0.5))
    held = look(setup, kept, hours(1), TUESDAY, sensor=45, seen=seen)
    assert held.orders == ()
    assert held.shown["climate.hall"]["state"] == PAUSED
    assert held.shown["climate.hall"]["until"] == hours(6.5)
    away = look(setup, held.kept, hours(2), TUESDAY, sensor=45, seen=seen, away=["climate.hall"])
    assert orders_of(away)["climate.hall"].mode == IDLE
    assert away.kept.paused == {}
    # A change by hand while away is not held: the next look sets it again.
    kept = changed_by_hand(away.kept, setup, "climate.hall", hours(2.5))
    assert kept.paused == {}
    assert orders_of(look(setup, kept, hours(3), TUESDAY, sensor=45, seen=seen, away=["climate.hall"]))["climate.hall"].mode == IDLE


# --- A change by hand, suspend and resume -------------------------------------------


def test_a_change_by_hand_holds_for_the_devices_hours() -> None:
    setup = setup_of(devices={"climate.hall": {"room": "hall", "pause_hours": 2}})
    seen = {"climate.hall": Seen(own=60)}
    home = look(setup, COLD, NOW, TUESDAY, sensor=45, seen=seen)
    kept = changed_by_hand(home.kept, setup, "climate.hall", NOW)
    assert look(setup, kept, hours(1.99), TUESDAY, sensor=45, seen=seen).orders == ()
    after = look(setup, kept, hours(2), TUESDAY, sensor=45, seen=seen)
    assert orders_of(after)["climate.hall"].mode == HEAT
    assert ("climate.hall", "the hold after a change by hand ended") in after.notes
    assert changed_by_hand(home.kept, setup, "light.hall", NOW) == home.kept


def test_suspend_and_resume() -> None:
    setup = setup_of(devices={"climate.hall": {"room": "hall"}})
    seen = {"climate.hall": Seen(own=60)}
    home = look(setup, COLD, NOW, TUESDAY, sensor=45, seen=seen)
    kept = suspend(home.kept, "climate.hall", None)
    much_later = look(setup, kept, hours(100), TUESDAY, sensor=45, seen=seen)
    assert much_later.orders == ()
    assert much_later.shown["climate.hall"]["state"] == SUSPENDED
    resumed = look(setup, resume(much_later.kept, "climate.hall"), hours(101), TUESDAY, sensor=45, seen=seen)
    assert orders_of(resumed)["climate.hall"].mode == HEAT
    timed = suspend(home.kept, "climate.hall", hours(3))
    assert look(setup, timed, hours(2), TUESDAY, sensor=45, seen=seen).orders == ()
    assert orders_of(look(setup, timed, hours(3), TUESDAY, sensor=45, seen=seen))["climate.hall"].mode == HEAT


# --- The client's buttons and presets -------------------------------------------------


def test_the_clients_buttons() -> None:
    setup = setup_of()
    client = client_sets(ClientKept(), None, button=2)
    client = client_sets(client, "hall", button=1)
    kept = Kept(average=30, season_day=TUESDAY.isoformat(), client=client)
    looked = look(setup, kept, NOW, TUESDAY, sensor=45, seen={"climate.hall": Seen(own=60), "climate.study": Seen(own=60)})
    assert orders_of(looked)["climate.hall"].target == 71
    assert orders_of(looked)["climate.study"].target == 70


def test_the_clients_presets() -> None:
    setup = setup_of()
    client = client_sets(ClientKept(), None, heat="warmer")
    client = client_sets(client, "hall", heat="extra_cool")
    kept = Kept(average=30, season_day=TUESDAY.isoformat(), client=client)
    looked = look(setup, kept, NOW, TUESDAY, sensor=45, seen={"climate.hall": Seen(own=60), "climate.study": Seen(own=60)})
    assert orders_of(looked)["climate.hall"].target == 66
    assert orders_of(looked)["climate.study"].target == 69


def test_a_device_tied_to_no_room_has_buttons_of_its_own() -> None:
    setup = setup_of({"climate.zone": {"type": "central"}, "climate.study": {"room": "study"}})
    client = client_sets(ClientKept(), None, button=1)
    client = client_sets(client, "climate.zone", button=2)
    kept = Kept(average=30, season_day=TUESDAY.isoformat(), client=client)
    seen = {"climate.zone": Seen(own=60), "climate.study": Seen(own=60)}
    looked = look(setup, kept, NOW, TUESDAY, sensor=45, seen=seen)
    plain = look(setup, replace(kept, client=ClientKept()), NOW, TUESDAY, sensor=45, seen=seen)
    moved = lambda found, entity: orders_of(found)[entity].target  # noqa: E731
    # The zone moves by the house's button and its own; the room only by the house's.
    assert moved(looked, "climate.zone") - moved(plain, "climate.zone") == 3
    assert moved(looked, "climate.study") - moved(plain, "climate.study") == 1


def test_a_thermostat_with_its_own_modes_is_sent_them() -> None:
    modes = ("off", "heat", "cool", "heat_cool")
    assert combined_mode(modes) is None
    assert thermostat_sets(HEAT, 68, modes, ranged=True, lowest=45, highest=95) == (
        HEAT, {"temperature": 68}
    )
    assert thermostat_sets(IDLE, None, modes) == (IDLE, {})
    assert thermostat_sets(DRY, None, ("off", "dry", "heat_cool")) == (DRY, {})
    # One that only heats is not sent its combined mode for cooling.
    assert combined_mode(("off", "heat", "auto")) is None


def test_a_thermostat_with_only_a_range_mode() -> None:
    modes = ("off", "heat_cool")
    assert combined_mode(modes) == "heat_cool"
    # Only the side the calculator wants runs: the other is put at the device's limit.
    assert thermostat_sets(HEAT, 68, modes, ranged=True, lowest=45, highest=95) == (
        "heat_cool", {"target_temp_low": 68, "target_temp_high": 95}
    )
    assert thermostat_sets(COOL, 75, modes, ranged=True, lowest=45, highest=95) == (
        "heat_cool", {"target_temp_low": 45, "target_temp_high": 75}
    )
    assert thermostat_sets(IDLE, None, modes, ranged=True, lowest=45, highest=95) == (IDLE, {})


def test_a_thermostat_that_chooses_by_itself_around_one_temperature() -> None:
    modes = ("off", "auto")
    assert combined_mode(modes) == "auto"
    assert thermostat_sets(HEAT, 68, modes) == ("auto", {"temperature": 68})
    assert thermostat_sets(COOL, 75, modes) == ("auto", {"temperature": 75})
    # A range mode comes before it.
    assert combined_mode(("off", "auto", "heat_cool")) == "heat_cool"


def test_what_the_client_can_set() -> None:
    client = client_sets(ClientKept(), "hall", button=3, heat="warmer", cool="cooler")
    assert client.rooms == {"hall": {"button": 3, "heat": "warmer", "cool": "cooler"}}
    client = client_sets(client, "hall", button=0)
    assert client.rooms == {"hall": {"heat": "warmer", "cool": "cooler"}}
    client = client_sets(client, "hall", heat=None, cool=None)
    assert client.rooms == {}
    for wrong in (4, -4, 1.5, True, "2"):
        with pytest.raises(ValueError):
            client_sets(ClientKept(), None, button=wrong)
    with pytest.raises(ValueError):
        client_sets(ClientKept(), "hall", heat="custom")


# --- The other kinds of device --------------------------------------------------------


def test_a_heater_on_a_plain_switch() -> None:
    setup = setup_of(devices={"switch.heater": {"kind": "switch_heat", "temperature_sensor": "sensor.den", "room": "hall"}})
    cold = look(setup, COLD, NOW, TUESDAY, sensor=45, seen={"switch.heater": Seen(room=66)})
    assert orders_of(cold)["switch.heater"].on is True
    warm = look(setup, cold.kept, hours(1), TUESDAY, sensor=45, seen={"switch.heater": Seen(room=68)})
    assert orders_of(warm)["switch.heater"].on is False
    # With no room temperature it is off.
    blind = look(setup, cold.kept, hours(1), TUESDAY, sensor=45, seen={"switch.heater": Seen()})
    assert orders_of(blind)["switch.heater"].on is False


def test_a_heater_on_a_switch_while_away() -> None:
    devices = {"switch.heater": {"kind": "switch_heat", "temperature_sensor": "sensor.den", "room": "hall"}}
    off = look(setup_of(devices), COLD, NOW, TUESDAY, sensor=45, seen={"switch.heater": Seen(room=40)}, away=["switch.heater"])
    assert orders_of(off)["switch.heater"].on is False
    guarded = setup_of(devices, house={"away_heat_below": 50})
    on = look(guarded, COLD, NOW, TUESDAY, sensor=45, seen={"switch.heater": Seen(room=49)}, away=["switch.heater"])
    assert orders_of(on)["switch.heater"].on is True
    fine = look(guarded, COLD, NOW, TUESDAY, sensor=45, seen={"switch.heater": Seen(room=55)}, away=["switch.heater"])
    assert orders_of(fine)["switch.heater"].on is False


def test_a_dehumidifier_and_a_humidifier() -> None:
    setup = setup_of(devices={"humidifier.dry": {"kind": "dehumidifier", "room": "hall"}, "humidifier.wet": {"room": "hall"}})
    damp = look(setup, COLD, NOW, TUESDAY, sensor=45, seen={"humidifier.dry": Seen(room=75, humidity=70), "humidifier.wet": Seen(humidity=30)})
    assert orders_of(damp)["humidifier.dry"].on is True
    assert orders_of(damp)["humidifier.wet"].on is True
    fine = look(setup, damp.kept, hours(1), TUESDAY, sensor=45, seen={"humidifier.dry": Seen(room=70, humidity=40), "humidifier.wet": Seen(humidity=46)})
    assert orders_of(fine)["humidifier.dry"].on is False
    assert orders_of(fine)["humidifier.wet"].on is False


def test_humidity_devices_while_away() -> None:
    devices = {"humidifier.dry": {"kind": "dehumidifier", "room": "hall"}, "humidifier.wet": {"room": "hall"}}
    seen = {"humidifier.dry": Seen(room=75, humidity=80), "humidifier.wet": Seen(humidity=20)}
    off = look(setup_of(devices), COLD, NOW, TUESDAY, sensor=45, seen=seen, away=list(devices))
    assert orders_of(off)["humidifier.dry"].on is False
    assert orders_of(off)["humidifier.wet"].on is False
    guarded = look(setup_of(devices, house={"away_dry_above": 65}), COLD, NOW, TUESDAY, sensor=45, seen=seen, away=list(devices))
    assert orders_of(guarded)["humidifier.dry"].on is True
    assert orders_of(guarded)["humidifier.wet"].on is False


def test_a_climate_fan() -> None:
    setup = setup_of(devices={"fan.hall": {"room": "hall"}})
    summer = Kept(average=90, season_day=TUESDAY.isoformat())
    hot = look(setup, summer, NOW, TUESDAY, sensor=90, seen={"fan.hall": Seen(room=78.5)})
    assert (orders_of(hot)["fan.hall"].on, orders_of(hot)["fan.hall"].speed) == (True, "medium")
    cool = look(setup, hot.kept, hours(1), TUESDAY, sensor=90, seen={"fan.hall": Seen(room=76)})
    assert (orders_of(cool)["fan.hall"].on, orders_of(cool)["fan.hall"].speed) == (False, None)
    away = look(setup, summer, NOW, TUESDAY, sensor=90, seen={"fan.hall": Seen(room=90)}, away=["fan.hall"])
    assert orders_of(away)["fan.hall"].on is False


def test_a_climate_fan_is_off_at_night() -> None:
    setup = setup_of(devices={"fan.hall": {"room": "hall"}})
    summer = Kept(average=90, season_day=TUESDAY.isoformat())
    looked = look(
        setup, summer, at(TUESDAY, "02:00"), TUESDAY, sensor=90, seen={"fan.hall": Seen(room=85)},
        nights={"fan.hall": (at(MONDAY, "23:00"),)}, mornings={"fan.hall": (at(TUESDAY, "07:00"),)},
    )
    assert orders_of(looked)["fan.hall"].on is False


def test_a_shared_system_votes() -> None:
    devices = {f"climate.r{n}": {"room": f"r{n}", "system": "vrf"} for n in range(1, 5)}
    setup = setup_of(devices, house={"between_hours": 2})
    mild = Kept(average=64, season_day=TUESDAY.isoformat())
    seen = {
        "climate.r1": Seen(own=60), "climate.r2": Seen(own=60), "climate.r3": Seen(own=60),
        "climate.r4": Seen(own=85),
    }
    looked = look(setup, mild, NOW, TUESDAY, sensor=63.5, seen=seen)
    found = orders_of(looked)
    assert [found[f"climate.r{n}"].mode for n in range(1, 5)] == [HEAT, HEAT, HEAT, IDLE]
    # The vote turns: too soon for the system to cool, so everything waits.
    turned = {**seen, "climate.r1": Seen(own=85), "climate.r2": Seen(own=85), "climate.r3": Seen(own=85)}
    soon = look(setup, looked.kept, hours(1), TUESDAY, sensor=63.5, seen=turned)
    assert {order.mode for order in soon.orders} == {IDLE}
    later = look(setup, soon.kept, hours(3), TUESDAY, sensor=63.5, seen=turned)
    assert {order.mode for order in later.orders} == {COOL}


def test_a_radiant_floor_goes_by_the_forecast() -> None:
    setup = setup_of(devices={"climate.floor": {"kind": "floor", "room": "hall"}, "climate.hall": {"room": "hall"}})
    seen = {"climate.floor": Seen(own=60), "climate.hall": Seen(own=60)}
    looked = look(setup, COLD, NOW, TUESDAY, sensor=45, floor=Weather(outdoor=10), seen=seen)
    assert orders_of(looked)["climate.floor"].target == 70  # 68, and 1.5 for cold walls, rounded
    assert orders_of(looked)["climate.hall"].target == 68
    offline = look(setup, COLD, NOW, TUESDAY, sensor=45, seen=seen)
    assert orders_of(offline)["climate.floor"].target == 68


# --- What is stored -------------------------------------------------------------------


def test_what_is_kept_is_stored_and_read_back() -> None:
    setup = setup_of(devices={"climate.hall": {"room": "hall"}, "humidifier.wet": {"room": "hall"}})
    client = client_sets(client_sets(ClientKept(), None, button=-2, cool="cooler"), "hall", button=1, heat="warmer")
    kept = Kept(average=41.5, season_day=TUESDAY.isoformat(), client=client)
    kept = look(setup, kept, NOW, TUESDAY, sensor=45, seen={"climate.hall": Seen(own=60), "humidifier.wet": Seen(humidity=20)}).kept
    kept = suspend(changed_by_hand(kept, setup, "climate.hall", NOW), "humidifier.wet", None)
    import json

    assert from_stored(json.loads(json.dumps(as_stored(kept)))) == kept


@pytest.mark.parametrize("stored", [None, [], "x", {"average": "warm", "paused": {"a": "soon"}, "client": {"rooms": {"hall": {"button": 9}}}, "sent": {"a": [1]}}])
def test_stored_rubbish_is_dropped(stored) -> None:
    assert from_stored(stored) == Kept()


def test_settings_changed() -> None:
    assert settings_changed("heat", {"temperature": 68}, "heat", {"temperature": 70})
    assert settings_changed("heat", {}, "cool", {})
    assert not settings_changed("heat", {"current_temperature": 66}, "heat", {"current_temperature": 67})
    assert not settings_changed("unavailable", {}, "heat", {})
    assert not settings_changed(None, {}, "heat", {})


def test_the_clients_changes_are_logged_for_the_website() -> None:
    kept = replace(Kept(), average=50.0)
    kept = logged(kept, NOW, None, "button", 2)
    kept = logged(kept, NOW + timedelta(minutes=1), "hall", "heat", "warmer", celsius=True)
    kept = logged(kept, NOW + timedelta(minutes=2), "hall", "cool", None)
    first, second, third = kept.log
    assert first == {
        "at": NOW.isoformat(timespec="seconds"), "room": None, "what": "button", "to": 2,
        "average": 50.0, "outdoor": None, "unit": "°F",
    }
    assert second["room"] == "hall" and second["to"] == "warmer"
    assert second["average"] == 10.0 and second["unit"] == "°C"
    assert third["what"] == "cool" and third["to"] is None
    with pytest.raises(ValueError):
        logged(kept, NOW, None, "fan", 1)
    # It is kept through the house's storage, and only what is understood.
    stored = as_stored(kept)
    stored["log"].append({"at": "not a time", "what": "button"})
    assert from_stored(stored).log == kept.log


def test_the_house_keeps_only_the_latest_changes() -> None:
    kept = Kept()
    for minute in range(250):
        kept = logged(kept, NOW + timedelta(minutes=minute), None, "button", minute % 3)
    assert len(kept.log) == 200
    assert kept.log[-1]["at"] == (NOW + timedelta(minutes=249)).isoformat(timespec="seconds")


# --- The warmer morning ---------------------------------------------------------------


def test_the_warmer_morning_lifts_bedrooms_and_living_areas_until_45_minutes_after_morning() -> None:
    setup = setup_of(devices={
        "climate.hall": {"room": "hall", "type": "bedroom"},
        "climate.den": {"room": "den", "type": "living"},
        "climate.study": {"room": "study"},
    })
    lists = [build(make_schedule(), MONDAY), build(make_schedule(), TUESDAY)]
    moments = {e: unit_moments(lists, unit, TZ, setup) for e, unit in setup.units.items()}
    nights = {e: found[0] for e, found in moments.items()}
    mornings = {e: found[1] for e, found in moments.items()}
    seen = {e: Seen(own=60) for e in setup.units}
    on = replace(COLD, client=replace(COLD.client, wake_up=True))

    def at_time(clock: str, kept):
        return look(setup, kept, at(TUESDAY, clock), TUESDAY, sensor=45, seen=seen, nights=nights, mornings=mornings)

    # Still at night: nothing is lifted.
    night = at_time("05:00", on)
    assert orders_of(night)["climate.hall"].target == 66
    assert not night.shown["climate.hall"]["waking"]
    # From the head start, half an hour before Morning, 2 degrees over day.
    early = at_time("06:30", on)
    assert orders_of(early)["climate.hall"].target == 70
    assert orders_of(early)["climate.den"].target == 70
    assert orders_of(early)["climate.study"].target == 68  # "other": no change
    assert early.shown["climate.hall"]["waking"] and not early.shown["climate.study"]["waking"]
    assert orders_of(at_time("07:44", on))["climate.hall"].target == 70
    # 45 minutes after Morning it is over.
    over = at_time("07:45", on)
    assert orders_of(over)["climate.hall"].target == 68
    assert not over.shown["climate.hall"]["waking"]
    # Switched off, the morning is as it always was.
    assert orders_of(at_time("06:30", COLD))["climate.hall"].target == 68


def test_the_warmer_morning_is_kept_and_its_end_is_a_moment_to_look_at() -> None:
    kept = replace(Kept(), client=ClientKept(wake_up=True))
    assert from_stored(as_stored(kept)).client.wake_up is True
    assert from_stored(as_stored(Kept())).client.wake_up is False
    nights, mornings = (at(MONDAY, "23:00"),), (at(TUESDAY, "07:00"),)
    after = at(TUESDAY, "07:10")
    assert next_moment(after, nights, mornings, 30) is None
    assert next_moment(after, nights, mornings, 30, wake_up=True) == at(TUESDAY, "07:45")


def test_a_target_outside_the_devices_limits_is_sent_as_the_nearest_limit() -> None:
    modes = ("off", "heat", "cool")
    # An away temperature of 38 on a thermostat that goes no lower than 50.
    assert thermostat_sets(HEAT, 38, modes, lowest=50, highest=90) == (HEAT, {"temperature": 50})
    assert thermostat_sets(COOL, 95, modes, lowest=50, highest=90) == (COOL, {"temperature": 90})
    assert thermostat_sets(HEAT, 68, modes, lowest=50, highest=90) == (HEAT, {"temperature": 68})
    # With no limits known, it is sent as it is.
    assert thermostat_sets(HEAT, 38, modes) == (HEAT, {"temperature": 38})
    ranged = ("off", "heat_cool")
    assert thermostat_sets(HEAT, 38, ranged, ranged=True, lowest=50, highest=90) == (
        "heat_cool", {"target_temp_low": 50, "target_temp_high": 90}
    )


def test_an_away_room_under_the_away_temperature_is_marked_cold() -> None:
    """More than a passing dip under it, and only while away: for the app's notification."""
    setup = setup_of(house={"away_heat_below": 55})
    away = ["climate.hall", "climate.study"]

    def cold(indoor, is_away=True):
        seen = {"climate.hall": Seen(own=indoor)}
        found = look(setup, COLD, NOW, TUESDAY, sensor=20, seen=seen, away=away if is_away else [])
        return found.shown["climate.hall"].get("cold")

    assert cold(50) == {"room": 50, "below": 55}
    assert cold(54) is None  # within the dip that heating coming on makes
    assert cold(60) is None
    assert cold(50, is_away=False) is None
    # With heating off while away there is no temperature to be under.
    off = look(setup_of(), COLD, NOW, TUESDAY, sensor=20, seen={"climate.hall": Seen(own=30)}, away=away)
    assert off.shown["climate.hall"].get("cold") is None
