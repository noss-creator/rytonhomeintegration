"""Climate: the calculator. Runs without Home Assistant.

The numbers checked here are the ones in PLAN.md, "Climate, agreed on
2 December 2026".
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from engine.climate_calc import (
    BEDROOM,
    CENTRAL,
    COOL,
    DRY,
    FLOOR_HELPER,
    HEAT,
    IDLE,
    LIVING,
    OTHER,
    PRESETS,
    RADIATOR,
    SENSOR,
    SERVICE,
    STRONG,
    Allowed,
    Client,
    Command,
    Device,
    House,
    Outdoors,
    Running,
    Sent,
    Targets,
    Weather,
    base_cool,
    base_heat,
    by_room_sensor,
    client_move,
    cold_walls,
    cutoffs,
    damp,
    day_temperature,
    decide,
    decide_away,
    degrees_to_celsius,
    dehumidifier_on,
    dehumidifier_on_away,
    device_target,
    dew_point,
    fan_speed,
    floor_weather,
    head_start,
    humidifier_on,
    humidity_target,
    is_night,
    keep_apart,
    need,
    outdoors_now,
    presets_of,
    rounded,
    season_next,
    season_over,
    shared_mode,
    switch_on,
    targets,
    to_celsius,
    to_fahrenheit,
    to_send,
    warm_day_ahead,
    weather_moves,
    wind_chill,
)

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
HOUSE = House()


def at(hours: float) -> datetime:
    return NOW + timedelta(hours=hours)


# --- Units ----------------------------------------------------------------------------


def test_units() -> None:
    assert to_fahrenheit(20) == 68
    assert to_celsius(68) == pytest.approx(20)
    assert degrees_to_celsius(9) == 5
    assert to_fahrenheit(to_celsius(71.3)) == pytest.approx(71.3)


@pytest.mark.parametrize(
    ("value", "step", "found"),
    [(70.24, 0.5, 70.0), (70.25, 0.5, 70.5), (70.5, 1, 71), (70.49, 1, 70), (21.3, 0.5, 21.5), (70.3, 0, 70.3)],
)
def test_rounding(value: float, step: float, found: float) -> None:
    assert rounded(value, step) == found


# --- The season -----------------------------------------------------------------------


def test_one_cold_day_barely_moves_the_season() -> None:
    assert season_next(62, 50) == pytest.approx(59.6)


def test_a_cold_week_moves_it_most_of_the_way() -> None:
    assert season_over(62, [50] * 7) == pytest.approx(52.5, abs=0.05)


def test_a_day_with_no_reading_leaves_the_season() -> None:
    assert season_next(62, None) == 62
    assert season_over(62, [None, 50, None]) == pytest.approx(59.6)


def test_a_new_house_starts_from_its_first_day() -> None:
    assert season_next(None, 48) == 48
    assert season_over(None, [None, 40, 50]) == pytest.approx(42)
    assert season_over(None, []) is None


def test_recent_days_count_most() -> None:
    assert season_over(60, [40, 60]) > season_over(60, [60, 40])


def test_a_day_is_the_average_of_its_readings() -> None:
    assert day_temperature([40, 50, 60]) == 50
    assert day_temperature([]) is None


# --- Base targets ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("preset", "numbers"),
    [
        ("standard", (68, 71, 74, 77)),
        ("warmer", (69, 72, 75, 78)),
        ("extra_warm", (70, 73, 76, 79)),
        ("cooler", (67, 70, 73, 76)),
        ("extra_cool", (66, 69, 72, 75)),
    ],
)
def test_each_preset_at_its_ends(preset: str, numbers: tuple[float, ...]) -> None:
    assert PRESETS[preset] == numbers
    for average in (-20, 35):
        assert base_heat(average, preset) == numbers[0]
    for average in (62, 110):
        assert base_heat(average, preset) == numbers[1]
    for average in (-20, 65):
        assert base_cool(average, preset) == numbers[2]
    for average in (85, 110):
        assert base_cool(average, preset) == numbers[3]


def test_targets_slide_in_a_straight_line() -> None:
    assert base_heat(48.5) == pytest.approx(69.5)
    assert base_cool(75) == pytest.approx(75.5)
    assert base_heat(44) == pytest.approx(69)
    assert base_cool(70) == pytest.approx(74.75)


def test_targets_never_fall_as_the_season_warms() -> None:
    for preset in PRESETS:
        heats = [base_heat(average, preset) for average in range(-10, 111)]
        cools = [base_cool(average, preset) for average in range(-10, 111)]
        assert heats == sorted(heats)
        assert cools == sorted(cools)


def test_a_custom_preset() -> None:
    assert base_heat(35, (64, 66)) == 64
    assert base_heat(62, (64, 66)) == 66
    assert base_cool(75, (70, 80)) == 75


# --- Weather --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("outdoor", "normal", "strong"),
    [(40, 0, 0), (45, 0, 0), (30, 0.5, 1.0), (20, 1.0, 2.0), (10, 1.5, 2.5), (-20, 1.5, 2.5), (35, 0.25, 0.5)],
)
def test_cold_walls(outdoor: float, normal: float, strong: float) -> None:
    assert cold_walls(outdoor) == pytest.approx(normal)
    assert cold_walls(outdoor, STRONG) == pytest.approx(strong)
    assert cold_walls(outdoor, "off") == 0


def test_cold_walls_with_no_reading() -> None:
    assert cold_walls(None) == 0


@pytest.mark.parametrize(
    ("outdoor", "wind", "found"),
    [(30, 20, 1), (30, 15, 0), (30, 15.1, 1), (40, 30, 0), (39.9, 30, 1), (None, 30, 0), (30, None, 0)],
)
def test_wind(outdoor: float | None, wind: float | None, found: float) -> None:
    weather = Weather(outdoor=outdoor, wind=wind)
    assert wind_chill(weather) == found
    assert wind_chill(weather, STRONG) == found * 2
    assert wind_chill(weather, "off") == 0


@pytest.mark.parametrize(("dew", "found"), [(None, 0), (55, 0), (60, 0), (60.1, -1), (65, -1), (65.1, -2), (80, -2)])
def test_humidity(dew: float | None, found: float) -> None:
    assert damp(dew) == found


def test_the_forecast_lowers_heating_only_in_the_morning() -> None:
    assert warm_day_ahead(Weather(forecast_high=75, morning=True)) == -1
    assert warm_day_ahead(Weather(forecast_high=74.9, morning=True)) == 0
    assert warm_day_ahead(Weather(forecast_high=90, morning=False)) == 0
    assert warm_day_ahead(Weather(morning=True)) == 0


def test_the_weather_limit() -> None:
    cold_and_windy = Weather(outdoor=5, wind=30)
    assert weather_moves(cold_and_windy, None) == (2.5, 0)
    assert weather_moves(cold_and_windy, None, walls=STRONG, wind=STRONG) == (3.0, 0)
    assert weather_moves(cold_and_windy, None, walls=STRONG, wind=STRONG, limit=None) == (4.5, 0)
    assert weather_moves(cold_and_windy, None, walls=STRONG, wind=STRONG, limit=1) == (1, 0)
    # It holds either way, and for the cooling target too.
    assert weather_moves(Weather(outdoor=70), 70, limit=1) == (0, -1)
    assert weather_moves(Weather(outdoor=70, forecast_high=80, morning=True), None, limit=0.5) == (-0.5, 0)


def test_with_no_weather_nothing_moves() -> None:
    assert weather_moves(Weather(), None) == (0, 0)


def test_dew_point() -> None:
    assert dew_point(77, 50) == pytest.approx(57, abs=0.6)
    assert dew_point(77, 100) == pytest.approx(77, abs=0.1)
    assert dew_point(70, 60) == pytest.approx(55.5, abs=0.6)
    assert dew_point(70, 0) is None
    assert dew_point(70, 120) is None
    assert dew_point(80, 70) > dew_point(80, 50)


# --- Night and morning ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("outdoor", "minutes"),
    [(60, 30), (45, 30), (35, 45), (25, 60), (15, 75), (5, 90), (-30, 90), (40, 37.5), (None, 30)],
)
def test_heating_head_start(outdoor: float | None, minutes: float) -> None:
    assert head_start(outdoor, heating=True) == pytest.approx(minutes)


@pytest.mark.parametrize(("outdoor", "minutes"), [(70, 30), (85, 30), (95, 45), (105, 60), (125, 90), (140, 90)])
def test_cooling_head_start(outdoor: float, minutes: float) -> None:
    assert head_start(outdoor, heating=False) == pytest.approx(minutes)


def test_a_device_can_have_its_own_head_start() -> None:
    assert head_start(45, heating=True, least=10) == 10
    assert head_start(35, heating=True, least=10) == 25
    assert head_start(-40, heating=True, least=10) == 90
    assert head_start(45, heating=True, least=120) == 120


def test_night_runs_from_night_to_day() -> None:
    assert not is_night(NOW, None, None)
    assert not is_night(NOW, at(1), None)  # tonight is still to come
    assert is_night(NOW, at(-1), None)
    assert is_night(NOW, at(-1), at(6))  # the morning is still to come
    assert not is_night(NOW, at(-10), at(-2))  # went to day since
    assert is_night(NOW, at(-1), at(-14))  # yesterday's morning, then tonight
    assert is_night(NOW, NOW, at(-14))  # at the very moment
    assert not is_night(NOW, at(-3), NOW)


def test_night_amounts_by_type() -> None:
    assert Device(type=BEDROOM).night() == (-2, -1)
    assert Device(type=LIVING).night() == (-4, 3)
    assert Device(type=OTHER).night() == (0, 0)
    assert Device(type=CENTRAL).night() == (0, 0)
    assert Device(type=BEDROOM, night_heat=-5).night() == (-5, -1)
    assert Device(type=LIVING, night_cool=0).night() == (-4, 0)


# --- A room's targets -----------------------------------------------------------------


def test_plain_targets() -> None:
    assert targets(HOUSE, Device(), 35) == Targets(68, 74)
    assert targets(HOUSE, Device(), 90) == Targets(71, 77)


def test_a_device_with_its_own_preset_does_not_move_with_the_house() -> None:
    baby = Device(heat_preset="warmer")
    assert targets(HOUSE, baby, 35) == Targets(69, 74)
    assert targets(House(heat_preset="extra_cool", cool_preset="cooler"), baby, 35) == Targets(69, 73)
    assert targets(House(heat_preset="extra_cool"), Device(), 35) == Targets(66, 74)


def test_night_and_the_head_start() -> None:
    bedroom = Device(type=BEDROOM)
    assert targets(HOUSE, bedroom, 35, heat_night=True, cool_night=True) == Targets(66, 73)
    # During the heating head start the heating target is already at day.
    assert targets(HOUSE, bedroom, 35, heat_night=False, cool_night=True) == Targets(68, 73)
    living = Device(type=LIVING)
    assert targets(HOUSE, living, 35, heat_night=True, cool_night=True) == Targets(64, 77)


def test_weather_in_the_targets() -> None:
    found = targets(HOUSE, Device(), 35, Weather(outdoor=10, wind=20), room_dew_point=66)
    # Heating rises to 70.5 and cooling falls to 72: the gap then moves cooling up.
    assert found == Targets(70.5, 73.5)
    assert targets(House(gap=0), Device(), 35, Weather(outdoor=10, wind=20), room_dew_point=66) == Targets(70.5, 72)
    own = Device(walls="off", wind="off")
    assert targets(HOUSE, own, 35, Weather(outdoor=10, wind=20)) == Targets(68, 74)


def test_the_house_button_moves_rooms_that_are_with_the_house() -> None:
    assert client_move(Device(), Client(house_button=2)) == 2
    assert client_move(Device(), Client(house_button=2, room_button=1)) == 3
    assert client_move(Device(), Client(house_button=3, room_button=3)) == 4
    assert client_move(Device(), Client(house_button=-3, room_button=-3)) == -4
    assert client_move(Device(), Client(house_button=3, room_button=3), limit=6) == 6
    assert client_move(Device(), Client(house_button=9)) == 3


def test_a_room_on_its_own_preset_is_moved_only_by_its_own_button() -> None:
    own = Device(cool_preset="cooler")
    assert client_move(own, Client(house_button=3)) == 0
    assert client_move(own, Client(house_button=3, room_button=-2)) == -2
    # A preset the client chose for the room counts the same.
    assert client_move(Device(), Client(house_button=3, room_heat="warmer")) == 0


def test_the_buttons_in_the_targets() -> None:
    assert targets(HOUSE, Device(), 35, client=Client(house_button=2)) == Targets(70, 76)
    assert targets(HOUSE, Device(), 35, client=Client(room_button=-1)) == Targets(67, 73)


def test_which_preset_wins() -> None:
    house = House(heat_preset="cooler", cool_preset="cooler")
    assert presets_of(house, Device()) == ("cooler", "cooler")
    assert presets_of(house, Device(), Client(house_heat="warmer")) == ("warmer", "cooler")
    assert presets_of(house, Device(heat_preset="extra_warm"), Client(house_heat="warmer")) == ("extra_warm", "cooler")
    assert presets_of(
        house, Device(heat_preset="extra_warm"), Client(house_heat="warmer", room_heat="standard", room_cool="extra_cool")
    ) == ("standard", "extra_cool")


def test_the_gap() -> None:
    assert keep_apart(68, 74, 3, 50) == Targets(68, 74)
    assert keep_apart(72, 74, 3, 50) == Targets(72, 75)  # the heating season: cooling moves up
    assert keep_apart(72, 74, 3, 70) == Targets(71, 74)  # otherwise heating moves down
    assert keep_apart(72, 74, 3, 63.5) == Targets(71, 74)
    assert keep_apart(71, 74, 3, 50) == Targets(71, 74)


def test_the_targets_are_always_apart() -> None:
    house = House(heat_preset="extra_warm", cool_preset="extra_cool")
    for average in range(0, 101, 5):
        for outdoor in (-10, 20, 50, 90):
            for dew in (None, 70):
                for night in (False, True):
                    found = targets(
                        house, Device(type=BEDROOM), average, Weather(outdoor=outdoor, wind=30),
                        room_dew_point=dew, heat_night=night, cool_night=night,
                        client=Client(house_button=3, room_button=1),
                    )
                    assert found.cool - found.heat >= house.gap - 1e-9


# --- The cutoffs ----------------------------------------------------------------------


def test_the_heating_cutoff() -> None:
    allowed = cutoffs(Allowed(), 64.9, HOUSE)
    assert allowed.heat
    allowed = cutoffs(allowed, 65, HOUSE)
    assert not allowed.heat
    allowed = cutoffs(allowed, 63.1, HOUSE)
    assert not allowed.heat  # not yet 2 degrees below
    allowed = cutoffs(allowed, 63, HOUSE)
    assert allowed.heat


def test_the_ac_cutoff() -> None:
    allowed = cutoffs(Allowed(), 62.1, HOUSE)
    assert allowed.cool
    allowed = cutoffs(allowed, 62, HOUSE)
    assert not allowed.cool
    allowed = cutoffs(allowed, 63.9, HOUSE)
    assert not allowed.cool
    allowed = cutoffs(allowed, 64, HOUSE)
    assert allowed.cool


def test_no_reading_leaves_the_cutoffs() -> None:
    assert cutoffs(Allowed(heat=False, cool=True), None, HOUSE) == Allowed(heat=False, cool=True)


def test_a_mild_day_allows_neither_then_both() -> None:
    allowed = cutoffs(Allowed(heat=False, cool=False), 63.5, HOUSE)
    assert allowed == Allowed(heat=False, cool=False)
    assert cutoffs(Allowed(), 63.5, HOUSE) == Allowed()


# --- What a device does ---------------------------------------------------------------

AIM = Targets(68, 74)


def test_heats_under_and_cools_over() -> None:
    assert decide(HOUSE, Device(), AIM, Running(), NOW, indoor=66)[0] == Command(HEAT, 68)
    assert decide(HOUSE, Device(), AIM, Running(), NOW, indoor=76)[0] == Command(COOL, 74)
    assert decide(HOUSE, Device(), AIM, Running(), NOW, indoor=70)[0] == Command(IDLE)


def test_between_the_targets_it_stays_in_its_mode() -> None:
    command, kept = decide(HOUSE, Device(), AIM, Running(), NOW, indoor=66)
    command, kept = decide(HOUSE, Device(), AIM, kept, at(0.25), indoor=70)
    assert command == Command(HEAT, 68)
    assert kept.heated == at(0.25)


def test_the_heating_cutoff_and_the_cold_room_exception() -> None:
    off = Allowed(heat=False)
    assert decide(HOUSE, Device(), AIM, Running(), NOW, indoor=66, allowed=off)[0] == Command(IDLE)
    assert decide(HOUSE, Device(), AIM, Running(), NOW, indoor=65, allowed=off)[0] == Command(IDLE)
    assert decide(HOUSE, Device(), AIM, Running(), NOW, indoor=64.9, allowed=off)[0] == Command(HEAT, 68)
    # Once within 3 degrees it stops.
    was = Running(mode=HEAT, heated=NOW)
    assert decide(HOUSE, Device(), AIM, was, at(0.25), indoor=65.5, allowed=off)[0] == Command(IDLE)


def test_the_ac_cutoff_and_the_warm_room_exception() -> None:
    off = Allowed(cool=False)
    assert decide(HOUSE, Device(), AIM, Running(), NOW, indoor=76, allowed=off)[0] == Command(IDLE)
    assert decide(HOUSE, Device(), AIM, Running(), NOW, indoor=77.1, allowed=off)[0] == Command(COOL, 74)
    was = Running(mode=COOL, cooled=NOW)
    assert decide(HOUSE, Device(), AIM, was, at(0.25), indoor=76, allowed=off)[0] == Command(IDLE)


def test_the_minimum_time_between_heating_and_cooling() -> None:
    command, kept = decide(HOUSE, Device(), AIM, Running(), NOW, indoor=66)
    assert command.mode == HEAT
    # An hour on the room is too warm: too soon to cool, so the device is off.
    command, kept = decide(HOUSE, Device(), AIM, kept, at(1), indoor=76)
    assert command == Command(IDLE)
    assert kept.heated == NOW
    command, kept = decide(HOUSE, Device(), AIM, kept, at(1.99), indoor=76)
    assert command == Command(IDLE)
    command, kept = decide(HOUSE, Device(), AIM, kept, at(2), indoor=76)
    assert command == Command(COOL, 74)
    # And back again.
    command, kept = decide(HOUSE, Device(), AIM, kept, at(3), indoor=66)
    assert command == Command(IDLE)
    command, kept = decide(HOUSE, Device(), AIM, kept, at(4), indoor=66)
    assert command == Command(HEAT, 68)


def test_idling_in_a_mode_does_not_hold_the_other_off_for_ever() -> None:
    kept = Running(mode=COOL, cooled=NOW)
    for quarter in range(1, 9):  # two hours of a cold room, looked at every 15 minutes
        command, kept = decide(HOUSE, Device(), AIM, kept, at(quarter / 4), indoor=66)
    assert command == Command(HEAT, 68)


def test_no_minimum_time_when_it_is_set_to_nothing() -> None:
    house = House(between=timedelta(0))
    _, kept = decide(house, Device(), AIM, Running(), NOW, indoor=66)
    assert decide(house, Device(), AIM, kept, at(0.25), indoor=76)[0] == Command(COOL, 74)


def test_a_device_that_only_heats_or_only_cools() -> None:
    assert decide(HOUSE, Device(can_cool=False), AIM, Running(), NOW, indoor=80)[0] == Command(IDLE)
    assert decide(HOUSE, Device(can_heat=False), AIM, Running(), NOW, indoor=60)[0] == Command(IDLE)


def test_with_no_room_temperature_it_keeps_its_mode() -> None:
    assert decide(HOUSE, Device(), AIM, Running(), NOW, indoor=None)[0] == Command(IDLE)
    was = Running(mode=HEAT, heated=NOW)
    assert decide(HOUSE, Device(), AIM, was, at(1), indoor=None)[0] == Command(HEAT, 68)
    assert decide(HOUSE, Device(), AIM, was, at(1), indoor=None, allowed=Allowed(heat=False))[0] == Command(IDLE)


def test_a_shared_system_holds_a_device_to_its_mode() -> None:
    assert decide(HOUSE, Device(), AIM, Running(), NOW, indoor=76, system=HEAT)[0] == Command(IDLE)
    assert decide(HOUSE, Device(), AIM, Running(), NOW, indoor=66, system=HEAT)[0] == Command(HEAT, 68)
    assert decide(HOUSE, Device(), AIM, Running(), NOW, indoor=66, system=COOL)[0] == Command(IDLE)


def test_dry_mode() -> None:
    unit = Device(has_dry=True)
    command, kept = decide(HOUSE, unit, AIM, Running(), NOW, indoor=72, room_dew_point=61)
    assert command == Command(DRY, 74)
    assert kept.drying
    # It runs until the dew point is under 57.
    command, kept = decide(HOUSE, unit, AIM, kept, at(0.25), indoor=72, room_dew_point=58)
    assert command.mode == DRY
    command, kept = decide(HOUSE, unit, AIM, kept, at(0.5), indoor=72, room_dew_point=56.9)
    assert command.mode != DRY
    assert not kept.drying


def test_dry_mode_does_not_start_between_57_and_60() -> None:
    unit = Device(has_dry=True)
    assert decide(HOUSE, unit, AIM, Running(), NOW, indoor=72, room_dew_point=60)[0].mode == IDLE


def test_dry_mode_gives_way_to_cooling_and_heating() -> None:
    unit = Device(has_dry=True)
    # Over its cooling target the room is cooled, which dries it too.
    assert decide(HOUSE, unit, AIM, Running(), NOW, indoor=76, room_dew_point=66)[0] == Command(COOL, 74)
    # Under its heating target it is heated, not dried.
    assert decide(HOUSE, unit, AIM, Running(), NOW, indoor=66, room_dew_point=66)[0] == Command(HEAT, 68)


def test_a_device_with_no_dry_mode_does_not_dry() -> None:
    assert decide(HOUSE, Device(), AIM, Running(), NOW, indoor=72, room_dew_point=70)[0] == Command(IDLE)


def test_no_drying_too_soon_after_heating() -> None:
    unit = Device(has_dry=True)
    was = Running(mode=HEAT, heated=NOW)
    assert decide(HOUSE, unit, AIM, was, at(1), indoor=72, room_dew_point=66)[0].mode == HEAT
    assert decide(HOUSE, unit, AIM, was, at(2), indoor=72, room_dew_point=66)[0].mode == DRY


# --- Away, and a room not in use ------------------------------------------------------


def test_away_with_everything_off() -> None:
    command, kept = decide_away(HOUSE, Device(has_dry=True), Running(mode=COOL), NOW, humidity=90)
    assert command == Command(IDLE)
    assert kept.mode == IDLE


def test_away_heating_kicks_in_below_the_temperature_chosen() -> None:
    house = House(away_heat_below=55)
    command, kept = decide_away(house, Device(), Running(mode=COOL, cooled=NOW), at(0.1))
    assert command == Command(HEAT, 55)
    assert kept.mode == HEAT
    assert decide_away(house, Device(can_heat=False), Running(), NOW)[0] == Command(IDLE)


def test_away_drying() -> None:
    house = House(away_dry_above=65, away_heat_below=55)
    unit = Device(has_dry=True)
    assert decide_away(house, unit, Running(), NOW, humidity=65)[0] == Command(HEAT, 55)
    command, kept = decide_away(house, unit, Running(), NOW, humidity=66)
    assert command == Command(DRY)
    command, kept = decide_away(house, unit, kept, at(1), humidity=61)
    assert command == Command(DRY)
    command, kept = decide_away(house, unit, kept, at(2), humidity=60)
    assert command == Command(HEAT, 55)
    assert decide_away(house, Device(), Running(), NOW, humidity=90)[0] == Command(HEAT, 55)
    assert decide_away(house, unit, Running(), NOW, humidity=None)[0] == Command(HEAT, 55)


# --- Each kind of device --------------------------------------------------------------


def test_radiators_stop_early() -> None:
    assert device_target(HOUSE, Device(kind=RADIATOR), Command(HEAT, 68)) == Command(HEAT, 67.5)
    assert device_target(House(radiator_early=0), Device(kind=RADIATOR), Command(HEAT, 68)) == Command(HEAT, 68)
    assert device_target(HOUSE, Device(kind=RADIATOR), Command(COOL, 74)) == Command(COOL, 74)


def test_the_split_beside_a_floor_heats_only_well_under_the_target() -> None:
    assert device_target(HOUSE, Device(kind=FLOOR_HELPER), Command(HEAT, 68)) == Command(HEAT, 66.5)
    assert device_target(HOUSE, Device(kind=FLOOR_HELPER), Command(COOL, 74)) == Command(COOL, 74)
    assert device_target(HOUSE, Device(), Command(HEAT, 68)) == Command(HEAT, 68)
    assert device_target(HOUSE, Device(kind=RADIATOR), Command(IDLE)) == Command(IDLE)


def test_a_room_sensor_moves_the_target() -> None:
    assert by_room_sensor(68, 70, 68) == 70  # the unit reads warm: aim higher
    assert by_room_sensor(68, 66, 68) == 66
    assert by_room_sensor(68, 80, 68) == 73  # five degrees at most
    assert by_room_sensor(68, 50, 68) == 63
    assert by_room_sensor(68, None, 68) == 68
    assert by_room_sensor(68, 70, None) == 68


def test_a_heater_on_a_plain_switch() -> None:
    heat = Command(HEAT, 68)
    assert not switch_on(heat, 67.6, False)
    assert switch_on(heat, 67.5, False)
    assert switch_on(heat, 67.9, True)
    assert not switch_on(heat, 68, True)
    assert not switch_on(heat, None, True)
    assert not switch_on(Command(IDLE), 60, True)


def test_an_air_conditioner_on_a_plain_switch() -> None:
    cool = Command(COOL, 74)
    assert not switch_on(cool, 74.4, False)
    assert switch_on(cool, 74.5, False)
    assert switch_on(cool, 74.1, True)
    assert not switch_on(cool, 74, True)


@pytest.mark.parametrize(
    ("needs", "average", "found"),
    [
        ([], 50, None),
        ([None, None], 50, None),
        ([HEAT, None], 80, HEAT),  # no rooms disagree: the mode needed
        ([COOL, COOL, None], 40, COOL),
        ([HEAT, HEAT, HEAT, COOL], 80, HEAT),  # a lead of two
        ([HEAT, COOL, COOL, COOL], 40, COOL),
        ([HEAT, HEAT, COOL], 80, COOL),  # a lead of one: the season
        ([HEAT, HEAT, COOL], 40, HEAT),
        ([HEAT, COOL], 63.4, HEAT),
        ([HEAT, COOL], 63.5, COOL),
    ],
)
def test_a_shared_system_votes(needs: list[str | None], average: float, found: str | None) -> None:
    assert shared_mode(needs, average) == found


def test_what_a_room_needs() -> None:
    assert need(AIM, 66) == HEAT
    assert need(AIM, 76) == COOL
    assert need(AIM, 70) is None
    assert need(AIM, 68) is None
    assert need(AIM, None) is None


def test_a_radiant_floor_goes_by_the_forecast() -> None:
    weather = floor_weather([30, 20, 10], [10, 20, 30])
    assert weather.outdoor == 20
    assert weather.wind == 20
    assert floor_weather([]) == Weather()
    # Cold walls and wind come from it like any weather.
    assert weather_moves(weather, None) == (2.0, 0)


# --- Humidity -------------------------------------------------------------------------


def test_a_dehumidifier() -> None:
    assert not dehumidifier_on(60, False)
    assert dehumidifier_on(60.1, False)
    assert dehumidifier_on(57, True)
    assert not dehumidifier_on(56.9, True)
    assert not dehumidifier_on(None, True)


def test_a_dehumidifier_while_away() -> None:
    assert not dehumidifier_on_away(HOUSE, 95, True)  # dehumidifying is off while away
    house = House(away_dry_above=60)
    assert not dehumidifier_on_away(house, 60, False)
    assert dehumidifier_on_away(house, 61, False)
    assert dehumidifier_on_away(house, 56, True)
    assert not dehumidifier_on_away(house, 55, True)
    assert not dehumidifier_on_away(house, None, True)


@pytest.mark.parametrize(
    ("outdoor", "found"), [(None, 40), (50, 40), (20, 40), (19.9, 35), (0, 35), (-0.1, 30), (-30, 30)]
)
def test_a_humidifier_target_in_the_cold(outdoor: float | None, found: float) -> None:
    assert humidity_target(40, outdoor) == found


def test_a_low_humidifier_target_is_not_raised_by_the_cold() -> None:
    assert humidity_target(25, -10) == 25
    assert humidity_target(32, 10) == 32


def test_a_humidifier() -> None:
    assert humidifier_on(40, 50, 39, False)
    assert not humidifier_on(40, 50, 40, False)
    assert humidifier_on(40, 50, 44, True)
    assert not humidifier_on(40, 50, 45, True)
    assert not humidifier_on(40, 10, 37, False)  # the cold lowers the target to 35
    assert not humidifier_on(40, 50, None, True)


# --- A fan ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("indoor", "found"),
    [(None, None), (70, None), (74, None), (74.1, "low"), (74.9, "low"), (75, "medium"), (75.9, "medium"), (76, "high"), (90, "high")],
)
def test_a_climate_fan(indoor: float | None, found: str | None) -> None:
    assert fan_speed(indoor, 74) == found
    assert fan_speed(indoor, 74, night=True) is None


# --- What goes out --------------------------------------------------------------------


def test_a_command_goes_out_only_when_something_changed() -> None:
    command, sent = to_send(Command(HEAT, 68.2), Sent())
    assert command == Command(HEAT, 68)
    again, sent = to_send(Command(HEAT, 68.4), sent)
    assert again is None
    command, sent = to_send(Command(HEAT, 68.5), sent)
    assert command == Command(HEAT, 69)
    command, sent = to_send(Command(IDLE), sent)
    assert command == Command(IDLE)
    assert to_send(Command(IDLE), sent)[0] is None


def test_a_half_degree_device() -> None:
    command, sent = to_send(Command(COOL, 74.3), Sent(), 0.5)
    assert command == Command(COOL, 74.5)
    assert to_send(Command(COOL, 74.6), sent, 0.5)[0] is None
    assert to_send(Command(COOL, 74.8), sent, 0.5)[0] == Command(COOL, 75)


# --- The outdoor temperature ----------------------------------------------------------


def test_the_sensor_comes_first() -> None:
    assert outdoors_now(Outdoors(), 40, 45, NOW) == Outdoors(40, NOW, SENSOR)


def test_the_service_stands_in_for_a_sensor_that_is_offline_or_wrong() -> None:
    assert outdoors_now(Outdoors(), None, 45, NOW) == Outdoors(45, NOW, SERVICE)
    assert outdoors_now(Outdoors(), 400, 45, NOW) == Outdoors(45, NOW, SERVICE)
    assert outdoors_now(Outdoors(), -200, 45, NOW) == Outdoors(45, NOW, SERVICE)


def test_with_neither_the_last_reading_holds_three_hours() -> None:
    was = Outdoors(40, NOW, SENSOR)
    assert outdoors_now(was, None, None, at(2.99)) == was
    assert outdoors_now(was, None, None, at(3)) == Outdoors()
    assert outdoors_now(Outdoors(), None, None, NOW) == Outdoors()


# --- A day in the life ----------------------------------------------------------------


def test_a_winter_night_in_a_bedroom() -> None:
    """The season is cold, it is 15°F and windy, and the bedroom is at night."""
    average = season_over(None, [38, 36, 34, 30, 28, 25, 22])
    weather = Weather(outdoor=15, wind=20)
    bedroom = Device(type=BEDROOM)
    allowed = cutoffs(Allowed(), weather.outdoor, HOUSE)
    aim = targets(HOUSE, bedroom, average, weather, heat_night=True, cool_night=True)
    assert average < 35
    assert aim == Targets(68 + 1.25 + 1 - 2, 74 - 1)
    command, kept = decide(HOUSE, bedroom, aim, Running(), NOW, indoor=66, allowed=allowed)
    assert command == Command(HEAT, 68.25)
    assert to_send(device_target(HOUSE, bedroom, command), Sent(), 0.5)[0] == Command(HEAT, 68.5)
    assert head_start(weather.outdoor, heating=True) == 75


def test_a_summer_afternoon_in_a_living_room() -> None:
    average = season_over(None, [80, 82, 84, 86, 88, 90, 91])
    weather = Weather(outdoor=92, forecast_high=95)
    living = Device(type=LIVING, has_dry=True)
    allowed = cutoffs(Allowed(), weather.outdoor, HOUSE)
    assert allowed == Allowed(heat=False, cool=True)
    dew = dew_point(78, 65)
    aim = targets(HOUSE, living, average, weather, room_dew_point=dew)
    assert aim == Targets(71, 77 - 2)
    assert decide(HOUSE, living, aim, Running(), NOW, indoor=78, allowed=allowed, room_dew_point=dew)[0] == Command(
        COOL, 75
    )
    assert fan_speed(78, aim.cool) == "high"


def test_the_warmer_morning_lifts_a_bedroom_and_a_living_area() -> None:
    for kind in (BEDROOM, LIVING):
        assert targets(HOUSE, Device(type=kind), 35, heat_waking=True, cool_waking=True) == Targets(70, 76)
        assert targets(HOUSE, Device(type=kind), 35, heat_waking=True) == Targets(70, 74)
    for kind in (OTHER, CENTRAL):
        assert targets(HOUSE, Device(type=kind), 35, heat_waking=True, cool_waking=True) == Targets(68, 74)
