"""Climate: the calculator.

The same in every house. It works out a room's heating and cooling targets
from the season, the weather, the time of day and the client's buttons, and
then what each device may do.

Nothing here talks to Home Assistant, reads a clock or keeps anything: every
function is given what it needs and returns what it found. Every temperature
is in °F; the house converts for a house in °C.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

# --- Units ----------------------------------------------------------------------------


def to_fahrenheit(celsius: float) -> float:
    return celsius * 9 / 5 + 32


def to_celsius(fahrenheit: float) -> float:
    return (fahrenheit - 32) * 5 / 9


def degrees_to_celsius(fahrenheit_degrees: float) -> float:
    """A difference of so many °F, as a difference in °C."""
    return fahrenheit_degrees * 5 / 9


def rounded(value: float, step: float) -> float:
    """A target rounded to the step a device takes. Halves go up."""
    if step <= 0:
        return value
    return round(math.floor(value / step + 0.5) * step, 4)


# --- Step 1: the season ---------------------------------------------------------------

# How much yesterday's day temperature counts in the running average.
SEASON_WEIGHT = 0.2
# With no outdoor reading for this long, the weather step is left out.
OUTDOOR_HOLDS = timedelta(hours=3)


def day_temperature(readings: Collection[float]) -> float | None:
    """A day's temperature: the average of all its outdoor readings."""
    return sum(readings) / len(readings) if readings else None


def season_next(average: float | None, day: float | None) -> float | None:
    """The running average after one more day.

    A day with no reading leaves it as it was. With no average yet, the
    first day's temperature is the start.
    """
    if day is None:
        return average
    if average is None:
        return day
    return (1 - SEASON_WEIGHT) * average + SEASON_WEIGHT * day


def season_over(average: float | None, days: Sequence[float | None]) -> float | None:
    """The running average after several days, the oldest first.

    This is how a new house starts and how missed days are filled in.
    """
    for day in days:
        average = season_next(average, day)
    return average


# --- Step 2: base targets -------------------------------------------------------------

STANDARD = "standard"
# Each preset: heating at the cold end and the warm end of the season, then cooling.
PRESETS: Mapping[str, tuple[float, float, float, float]] = {
    STANDARD: (68, 71, 74, 77),
    "warmer": (69, 72, 75, 78),
    "extra_warm": (70, 73, 76, 79),
    "cooler": (67, 70, 73, 76),
    "extra_cool": (66, 69, 72, 75),
}
PRESET_NAMES: Mapping[str, str] = {
    STANDARD: "Standard",
    "warmer": "Warmer",
    "extra_warm": "Extra warm",
    "cooler": "Cooler",
    "extra_cool": "Extra cool",
}
# The running averages each target slides between.
HEAT_ENDS = (35.0, 62.0)
COOL_ENDS = (65.0, 85.0)

# A preset is one of the names above, or a custom pair: the target at each end.
Preset = str | tuple[float, float]


def _slide(average: float, ends: tuple[float, float], targets: tuple[float, float]) -> float:
    low, high = ends
    if average <= low:
        return targets[0]
    if average >= high:
        return targets[1]
    return targets[0] + (targets[1] - targets[0]) * (average - low) / (high - low)


def _pair(preset: Preset, heating: bool) -> tuple[float, float]:
    if isinstance(preset, str):
        four = PRESETS[preset]
        return (four[0], four[1]) if heating else (four[2], four[3])
    return (float(preset[0]), float(preset[1]))


def base_heat(average: float, preset: Preset = STANDARD) -> float:
    """The heating target before anything moves it."""
    return _slide(average, HEAT_ENDS, _pair(preset, True))


def base_cool(average: float, preset: Preset = STANDARD) -> float:
    """The cooling target before anything moves it."""
    return _slide(average, COOL_ENDS, _pair(preset, False))


# --- Step 3: weather ------------------------------------------------------------------

OFF = "off"
NORMAL = "normal"
STRONG = "strong"
STRENGTHS = (OFF, NORMAL, STRONG)

COLD_BELOW = 40.0
WINDY_ABOVE = 15.0  # miles an hour
DAMP_ABOVE = 60.0  # the dew point
VERY_DAMP_ABOVE = 65.0
DRY_ENOUGH_BELOW = 57.0
WARM_DAY_FROM = 75.0  # today's forecast high


def dew_point(temperature: float, humidity: float) -> float | None:
    """The dew point in °F, from a temperature in °F and a humidity in percent."""
    if not 0 < humidity <= 100:
        return None
    celsius = to_celsius(temperature)
    gamma = math.log(humidity / 100) + 17.625 * celsius / (243.04 + celsius)
    return to_fahrenheit(243.04 * gamma / (17.625 - gamma))


@dataclass(frozen=True)
class Weather:
    """The weather as the house has it. Anything not known is None."""

    outdoor: float | None = None
    wind: float | None = None  # steady wind, miles an hour
    forecast_high: float | None = None  # today's
    # Whether it is between midnight and noon.
    morning: bool = False


def cold_walls(outdoor: float | None, strength: str = NORMAL) -> float:
    if outdoor is None or strength == OFF or outdoor >= COLD_BELOW:
        return 0.0
    per_ten, most = (1.0, 2.5) if strength == STRONG else (0.5, 1.5)
    return min(most, per_ten * (COLD_BELOW - outdoor) / 10)


def wind_chill(weather: Weather, strength: str = NORMAL) -> float:
    if strength == OFF or weather.outdoor is None or weather.wind is None:
        return 0.0
    if weather.wind <= WINDY_ABOVE or weather.outdoor >= COLD_BELOW:
        return 0.0
    return 2.0 if strength == STRONG else 1.0


def damp(room_dew_point: float | None) -> float:
    """How far the cooling target comes down for humidity."""
    if room_dew_point is None or room_dew_point <= DAMP_ABOVE:
        return 0.0
    return -2.0 if room_dew_point > VERY_DAMP_ABOVE else -1.0


def warm_day_ahead(weather: Weather) -> float:
    if weather.forecast_high is None or not weather.morning:
        return 0.0
    return -1.0 if weather.forecast_high >= WARM_DAY_FROM else 0.0


def _limited(value: float, limit: float | None) -> float:
    if limit is None:
        return value
    return max(-limit, min(limit, value))


def weather_moves(
    weather: Weather,
    room_dew_point: float | None,
    *,
    walls: str = NORMAL,
    wind: str = NORMAL,
    limit: float | None = 3.0,
) -> tuple[float, float]:
    """How far weather moves the heating target and the cooling target.

    Each is held within ``limit`` either way; None is no limit.
    """
    heat = cold_walls(weather.outdoor, walls) + wind_chill(weather, wind) + warm_day_ahead(weather)
    return _limited(heat, limit), _limited(damp(room_dew_point), limit)


# --- Step 4: night and morning --------------------------------------------------------

BEDROOM = "bedroom"
LIVING = "living"
OTHER = "other"
CENTRAL = "central"
# Each type: the name, then what night adds to the heating and cooling targets.
TYPES: Mapping[str, tuple[str, float, float]] = {
    BEDROOM: ("Bedroom", -2.0, -1.0),
    LIVING: ("Living area", -4.0, 3.0),
    OTHER: ("Other", 0.0, 0.0),
    CENTRAL: ("Central zone", 0.0, 0.0),
}

# The warmer morning, which the client turns on: for so long after Morning both
# targets are so much higher, in the rooms people wake up into.
WAKE_UP = 2.0
WAKE_UP_MINUTES = 45.0
WAKE_UP_TYPES = (BEDROOM, LIVING)

HEAD_START = 30.0  # minutes
LONGEST_HEAD_START = 90.0
HEAD_START_HEAT_FROM = 45.0
HEAD_START_COOL_FROM = 85.0


def head_start(outdoor: float | None, *, heating: bool, least: float = HEAD_START) -> float:
    """How many minutes before Morning a target goes to day.

    ``least`` at 45°F outdoors or warmer for heating (85°F or cooler for
    cooling), 15 minutes more for each 10°F past it, 90 at most. With no
    outdoor reading it is ``least``.
    """
    if outdoor is None:
        past = 0.0
    elif heating:
        past = max(0.0, HEAD_START_HEAT_FROM - outdoor)
    else:
        past = max(0.0, outdoor - HEAD_START_COOL_FROM)
    return min(max(LONGEST_HEAD_START, least), least + 15 * past / 10)


def is_night(now: datetime, night: datetime | None, day: datetime | None) -> bool:
    """Whether a target is at night: the latest of its two moments passed is ``night``.

    ``night`` is when it last went, or goes, to night, and ``day`` to day
    (Morning less the head start). A moment still to come does not count.
    """
    went_night = night if night is not None and night <= now else None
    went_day = day if day is not None and day <= now else None
    if went_night is None:
        return False
    return went_day is None or went_night > went_day


# --- The house and a device -----------------------------------------------------------

SPLIT = "split"  # split AC, mini-split, VRF head, electric baseboard
ZONE = "zone"  # a central system's zone
FLOOR = "floor"  # radiant floor alone
FLOOR_HELPER = "floor_helper"  # the split in a room with a radiant floor
RADIATOR = "radiator"  # hot-water radiators
SWITCH_HEAT = "switch_heat"  # a heater on a plain switch
SWITCH_COOL = "switch_cool"  # an air conditioner on a plain switch
KINDS: Mapping[str, str] = {
    SPLIT: "Split AC, mini-split, VRF head or electric baseboard",
    ZONE: "Central system zone",
    FLOOR: "Radiant floor alone",
    FLOOR_HELPER: "Split in a room with a radiant floor",
    RADIATOR: "Hot-water radiators",
    SWITCH_HEAT: "Heater on a plain switch",
    SWITCH_COOL: "Air conditioner on a plain switch",
}

# The running average at which the season turns from heating to cooling.
SEASON_TURNS = 63.5
CUTOFF_BACK = 2.0  # how far past a cutoff before heating or cooling is allowed again


@dataclass(frozen=True)
class House:
    """The house's climate settings, each as the plan has it unless changed."""

    heat_preset: Preset = STANDARD
    cool_preset: Preset = STANDARD
    walls: str = NORMAL
    wind: str = NORMAL
    weather_limit: float | None = 3.0
    heat_cutoff: float = 65.0
    cold_room: float = 3.0
    cool_cutoff: float = 62.0
    warm_room: float = 3.0
    between: timedelta = timedelta(hours=2)
    gap: float = 3.0
    floor_helper_gap: float = 1.5
    radiator_early: float = 0.5
    client_limit: float = 4.0
    # Away and not in use. None is off.
    away_heat_below: float | None = None
    away_dry_above: float | None = None
    humidity_target: float = 40.0


@dataclass(frozen=True)
class Device:
    """One climate device's settings. None is "the same as the house"."""

    type: str = OTHER
    kind: str = SPLIT
    heat_preset: Preset | None = None
    cool_preset: Preset | None = None
    walls: str | None = None
    wind: str | None = None
    # What night adds to each target. None is the type's own.
    night_heat: float | None = None
    night_cool: float | None = None
    has_dry: bool = False
    can_heat: bool = True
    can_cool: bool = True

    @property
    def with_house(self) -> bool:
        """Whether the house's warmer/cooler button moves this device."""
        return self.heat_preset is None and self.cool_preset is None

    def night(self) -> tuple[float, float]:
        _, heat, cool = TYPES[self.type]
        return (
            heat if self.night_heat is None else self.night_heat,
            cool if self.night_cool is None else self.night_cool,
        )


@dataclass(frozen=True)
class Client:
    """What the client has set. Each button is in whole degrees, 3 either way."""

    house_button: float = 0.0
    room_button: float = 0.0
    # A preset the client chose, which wins over the form's.
    house_heat: str | None = None
    house_cool: str | None = None
    room_heat: str | None = None
    room_cool: str | None = None


BUTTON_MOST = 3.0


def client_move(device: Device, client: Client, limit: float = 4.0) -> float:
    """How far the client's buttons move a device's targets.

    The house's button moves a device that is with the house. One on a
    preset of its own, the client's or the form's, is moved only by its own.
    """
    own = max(-BUTTON_MOST, min(BUTTON_MOST, client.room_button))
    with_house = device.with_house and client.room_heat is None and client.room_cool is None
    house = max(-BUTTON_MOST, min(BUTTON_MOST, client.house_button)) if with_house else 0.0
    return max(-limit, min(limit, own + house))


def presets_of(house: House, device: Device, client: Client = Client()) -> tuple[Preset, Preset]:
    """The heating and cooling presets a device runs on.

    The client's choice for the room, then the form's for the device, then
    the client's for the house, then the form's for the house.
    """
    heat = client.room_heat or device.heat_preset or client.house_heat or house.heat_preset
    cool = client.room_cool or device.cool_preset or client.house_cool or house.cool_preset
    return heat, cool


@dataclass(frozen=True)
class Targets:
    heat: float
    cool: float


def keep_apart(heat: float, cool: float, gap: float, average: float) -> Targets:
    """Hold the two targets at least ``gap`` apart.

    In the heating season the cooling target moves up; otherwise the
    heating target moves down.
    """
    if cool - heat >= gap:
        return Targets(heat, cool)
    if average < SEASON_TURNS:
        return Targets(heat, heat + gap)
    return Targets(cool - gap, cool)


def targets(
    house: House,
    device: Device,
    average: float,
    weather: Weather = Weather(),
    *,
    room_dew_point: float | None = None,
    heat_night: bool = False,
    cool_night: bool = False,
    client: Client = Client(),
    heat_waking: bool = False,
    cool_waking: bool = False,
) -> Targets:
    """A device's heating and cooling targets for a room in use.

    ``average`` is the season's running average. ``heat_night`` and
    ``cool_night`` say whether each target is at night: they differ during
    the morning head start. With ``weather.outdoor`` unknown the weather
    step leaves out what it cannot tell. ``heat_waking`` and ``cool_waking``
    say whether each target is in the warmer morning: a bedroom's and a
    living area's are then 2°F higher.
    """
    heat_preset, cool_preset = presets_of(house, device, client)
    heat = base_heat(average, heat_preset)
    cool = base_cool(average, cool_preset)

    more_heat, more_cool = weather_moves(
        weather,
        room_dew_point,
        walls=device.walls or house.walls,
        wind=device.wind or house.wind,
        limit=house.weather_limit,
    )
    heat += more_heat
    cool += more_cool

    night_heat, night_cool = device.night()
    if heat_night:
        heat += night_heat
    if cool_night:
        cool += night_cool
    if device.type in WAKE_UP_TYPES:
        if heat_waking:
            heat += WAKE_UP
        if cool_waking:
            cool += WAKE_UP

    moved = client_move(device, client, house.client_limit)
    return keep_apart(heat + moved, cool + moved, house.gap, average)


# --- Steps 6 and 7: what a device may do ----------------------------------------------

HEAT = "heat"
COOL = "cool"
DRY = "dry"
IDLE = "off"


@dataclass(frozen=True)
class Allowed:
    """Whether the outdoor cutoffs allow heating and cooling. Kept between looks."""

    heat: bool = True
    cool: bool = True


def cutoffs(was: Allowed, outdoor: float | None, house: House) -> Allowed:
    """The cutoffs after one more outdoor reading.

    No heating at or above the heating cutoff, allowed again 2°F below it;
    no cooling at or below the AC cutoff, allowed again 2°F above it. With
    no reading it stays as it was.
    """
    if outdoor is None:
        return was
    heat, cool = was.heat, was.cool
    if outdoor >= house.heat_cutoff:
        heat = False
    elif outdoor <= house.heat_cutoff - CUTOFF_BACK:
        heat = True
    if outdoor <= house.cool_cutoff:
        cool = False
    elif outdoor >= house.cool_cutoff + CUTOFF_BACK:
        cool = True
    return Allowed(heat, cool)


@dataclass(frozen=True)
class Running:
    """What the house keeps of one device between looks."""

    mode: str = IDLE
    # When it last heated and last cooled, for the minimum time between them.
    heated: datetime | None = None
    cooled: datetime | None = None
    drying: bool = False
    # A plain switch, a dehumidifier or a humidifier: whether it is on.
    on: bool = False


@dataclass(frozen=True)
class Command:
    """What a device is to do: a mode, and the target it is given in that mode."""

    mode: str
    target: float | None = None


def _too_soon(now: datetime, other: datetime | None, between: timedelta) -> bool:
    return other is not None and now - other < between


def decide(
    house: House,
    device: Device,
    aim: Targets,
    was: Running,
    now: datetime,
    *,
    indoor: float | None,
    allowed: Allowed = Allowed(),
    room_dew_point: float | None = None,
    system: str | None = None,
) -> tuple[Command, Running]:
    """What a device does now, in a room in use, and what is kept of it.

    ``indoor`` is the room's temperature. ``system`` is the mode a
    shared-mode system is in, from ``shared_mode``: the device may then run
    only that mode. The command's target is the room's; ``device_target``
    then shapes it for the kind of device.

    A device heats when the room is under its heating target and cools when
    it is over its cooling target. Between the two it stays in the mode it
    was in, idling at its target, as long as that mode is still allowed.
    The minimum time is counted from when it was last in the other mode,
    idling included.
    With no room temperature it goes by the season: the mode it was in, or
    none.
    """
    may_heat = device.can_heat and system in (None, HEAT)
    may_cool = device.can_cool and system in (None, COOL)
    if indoor is not None:
        heat_ok = may_heat and (allowed.heat or indoor < aim.heat - house.cold_room)
        cool_ok = may_cool and (allowed.cool or indoor > aim.cool + house.warm_room)
    else:
        heat_ok, cool_ok = may_heat and allowed.heat, may_cool and allowed.cool
    # The minimum time between heating and cooling.
    after_heat = _too_soon(now, was.heated, house.between)
    if _too_soon(now, was.cooled, house.between):
        heat_ok = False
    if after_heat:
        cool_ok = False

    # A room that needs the other mode too soon waits with the device off:
    # staying in the old mode would start the wait again at every look.
    mode = IDLE
    if indoor is not None and indoor < aim.heat:
        mode = HEAT if heat_ok else IDLE
    elif indoor is not None and indoor > aim.cool:
        mode = COOL if cool_ok else IDLE
    elif was.mode == HEAT and heat_ok:
        mode = HEAT
    elif was.mode == COOL and cool_ok:
        mode = COOL
    elif was.mode == DRY and cool_ok:
        mode = COOL  # where the drying ends, it is back to cooling

    # Dry mode: a damp room that is at or below its cooling target.
    drying = False
    if device.has_dry and may_cool and not after_heat and room_dew_point is not None:
        # Not a room that is under its heating target: drying cools it.
        cool_enough = indoor is None or aim.heat <= indoor <= aim.cool
        if was.drying:
            drying = room_dew_point >= DRY_ENOUGH_BELOW and cool_enough
        else:
            drying = room_dew_point > DAMP_ABOVE and cool_enough
    if drying:
        mode = DRY

    kept = replace(
        was,
        mode=mode,
        drying=drying,
        heated=now if mode == HEAT else was.heated,
        cooled=now if mode in (COOL, DRY) else was.cooled,
    )
    target = aim.heat if mode == HEAT else aim.cool if mode in (COOL, DRY) else None
    return Command(mode, target), kept


# --- Away, and a room not in use ------------------------------------------------------

AWAY_DRY_BACK = 5.0  # percent under the humidity it starts at


def decide_away(
    house: House,
    device: Device,
    was: Running,
    now: datetime,
    *,
    humidity: float | None = None,
) -> tuple[Command, Running]:
    """What a device does in a room that is away or not in use.

    Heating is off, or set to the house's away temperature, which leaves
    the device to heat only under it. Dry mode runs above the house's away
    humidity until 5% under it. There is no cooling. The outdoor cutoffs
    and the minimum time do not hold back this heating.
    """
    drying = False
    if device.has_dry and house.away_dry_above is not None and humidity is not None:
        if was.drying:
            drying = humidity > house.away_dry_above - AWAY_DRY_BACK
        else:
            drying = humidity > house.away_dry_above
    if drying:
        return Command(DRY), replace(was, mode=DRY, drying=True, cooled=now)
    if device.can_heat and house.away_heat_below is not None:
        return (
            Command(HEAT, house.away_heat_below),
            replace(was, mode=HEAT, drying=False, heated=now),
        )
    return Command(IDLE), replace(was, mode=IDLE, drying=False)


# --- Step 8: each kind of device ------------------------------------------------------


def device_target(house: House, device: Device, command: Command) -> Command:
    """A command's target as this kind of device needs it.

    Hot-water radiators stop early. The split beside a radiant floor heats
    only when the room is well under the target, so its own is lower.
    """
    if command.mode != HEAT or command.target is None:
        return command
    if device.kind == RADIATOR:
        return replace(command, target=command.target - house.radiator_early)
    if device.kind == FLOOR_HELPER:
        return replace(command, target=command.target - house.floor_helper_gap)
    return command


SENSOR_MOVE_MOST = 5.0


def by_room_sensor(target: float, own_reading: float | None, room_reading: float | None) -> float:
    """A device's target moved so that the room's sensor reads right.

    A device steers by its own sensor. Where that reads warmer than the
    room's, its target goes up by the difference, and the other way round,
    5°F at most. With either reading missing the target is as it was.
    """
    if own_reading is None or room_reading is None:
        return target
    return target + max(-SENSOR_MOVE_MOST, min(SENSOR_MOVE_MOST, own_reading - room_reading))


AWAY_BAND = 5.0  # how far over the away temperature the house heats before it stops


def away_heat_on(target: float, indoor: float | None, was_on: bool) -> bool:
    """Whether the house heats an away room itself, through a thermostat that
    cannot be set as low as the away temperature.

    The house is the thermostat: heating comes on once the room is under
    the away temperature and goes off 5°F over it. With no room temperature
    it is off.
    """
    if indoor is None:
        return False
    return indoor < target + AWAY_BAND if was_on else indoor < target


SWITCH_BAND = 0.5  # how far past its target a plain switch runs before it turns


def switch_on(command: Command, indoor: float | None, was_on: bool) -> bool:
    """Whether a heater or air conditioner on a plain switch is on.

    The house is its thermostat: a heater comes on half a degree under the
    target and goes off at it; an air conditioner the other way round. With
    no room temperature it is off.
    """
    if indoor is None or command.target is None:
        return False
    if command.mode == HEAT:
        return indoor < command.target if was_on else indoor <= command.target - SWITCH_BAND
    if command.mode == COOL:
        return indoor > command.target if was_on else indoor >= command.target + SWITCH_BAND
    return False


def shared_mode(needs: Collection[str | None], average: float) -> str | None:
    """The mode of a shared-mode system, from what its rooms in use need.

    Each of ``needs`` is ``heat``, ``cool`` or None. Where no rooms
    disagree the mode needed runs. Otherwise a mode needs a lead of two
    rooms to win, and without one the season decides.
    """
    heat = sum(1 for need in needs if need == HEAT)
    cool = sum(1 for need in needs if need == COOL)
    if not heat and not cool:
        return None
    if not cool:
        return HEAT
    if not heat:
        return COOL
    if heat - cool >= 2:
        return HEAT
    if cool - heat >= 2:
        return COOL
    return HEAT if average < SEASON_TURNS else COOL


def need(aim: Targets, indoor: float | None) -> str | None:
    """What a room needs, for a shared-mode system's vote."""
    if indoor is None:
        return None
    if indoor < aim.heat:
        return HEAT
    if indoor > aim.cool:
        return COOL
    return None


def floor_weather(temperatures: Sequence[float], winds: Sequence[float] = ()) -> Weather:
    """The weather a radiant floor alone goes by: the next 12 hours' forecast.

    The outdoor temperature is their average and the wind their average.
    A floor is slow, so it is aimed at what is coming, not at now.
    """
    return Weather(
        outdoor=sum(temperatures) / len(temperatures) if temperatures else None,
        wind=sum(winds) / len(winds) if winds else None,
    )


# --- Humidity -------------------------------------------------------------------------

HUMIDIFIER_BACK = 5.0  # percent over its target before it goes off


def dehumidifier_on(room_dew_point: float | None, was_on: bool) -> bool:
    """A dehumidifier in a room in use: on above a 60°F dew point, off below 57°F."""
    if room_dew_point is None:
        return False
    return room_dew_point >= DRY_ENOUGH_BELOW if was_on else room_dew_point > DAMP_ABOVE


def dehumidifier_on_away(house: House, humidity: float | None, was_on: bool) -> bool:
    """A dehumidifier in a room that is away or not in use."""
    if house.away_dry_above is None or humidity is None:
        return False
    start = house.away_dry_above
    return humidity > start - AWAY_DRY_BACK if was_on else humidity > start


def humidity_target(target: float, outdoor: float | None) -> float:
    """A humidifier's target, lowered in very cold weather so windows do not fog."""
    if outdoor is None:
        return target
    if outdoor < 0:
        return min(target, 30.0)
    if outdoor < 20:
        return min(target, 35.0)
    return target


def humidifier_on(target: float, outdoor: float | None, humidity: float | None, was_on: bool) -> bool:
    """A humidifier: on below its target, off 5% above it."""
    if humidity is None:
        return False
    aim = humidity_target(target, outdoor)
    return humidity < aim + HUMIDIFIER_BACK if was_on else humidity < aim


# --- A fan moved to climate -----------------------------------------------------------

LOW = "low"
MEDIUM = "medium"
HIGH = "high"


def fan_speed(indoor: float | None, cool_target: float, *, night: bool = False) -> str | None:
    """A climate fan's speed, or None for off.

    Off at or below the room's cooling target, low above it, medium at 1°F
    above and high at 2°F above. Off at night.
    """
    if night or indoor is None or indoor <= cool_target:
        return None
    over = indoor - cool_target
    return HIGH if over >= 2 else MEDIUM if over >= 1 else LOW


# --- What goes out --------------------------------------------------------------------


@dataclass(frozen=True)
class Sent:
    """What a device was last given, so the same is not sent again."""

    mode: str | None = None
    target: float | None = None


def to_send(command: Command, sent: Sent, step: float = 1.0) -> tuple[Command | None, Sent]:
    """The command to send now, or None where nothing changed.

    The target is rounded to the step the device takes. A command goes out
    only when the mode or the rounded target differs from what was sent.
    """
    target = None if command.target is None else rounded(command.target, step)
    now = Sent(command.mode, target)
    if now == sent:
        return None, sent
    return Command(command.mode, target), now


@dataclass(frozen=True)
class Outdoors:
    """The outdoor temperature the house goes by between readings."""

    value: float | None = None
    read_at: datetime | None = None
    # Which it came from: the house's sensor, or the weather service.
    source: str = field(default="")


SENSOR = "sensor"
SERVICE = "service"
IMPOSSIBLE = (-80.0, 140.0)  # a sensor reading outside these is not believed


def believable(reading: float | None) -> bool:
    return reading is not None and IMPOSSIBLE[0] <= reading <= IMPOSSIBLE[1]


def outdoors_now(
    was: Outdoors, sensor: float | None, service: float | None, now: datetime
) -> Outdoors:
    """The outdoor temperature after one more look at the sensor and the service.

    The house's sensor comes first. Where it is offline or reports an
    impossible value, the weather service is read. With neither, the last
    reading holds for 3 hours and is then dropped.
    """
    if believable(sensor):
        return Outdoors(sensor, now, SENSOR)
    if believable(service):
        return Outdoors(service, now, SERVICE)
    if was.read_at is not None and now - was.read_at < OUTDOOR_HOLDS:
        return was
    return Outdoors()
