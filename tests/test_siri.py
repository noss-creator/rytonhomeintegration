"""What the house offers to Apple's Home app, and what a command from it means (Nosson, 22 December 2026).

No Home Assistant and no HomeKit needed.
"""

from datetime import datetime, timedelta, timezone

from engine.siri import (
    FIRST_AID,
    MAX_DEVICES,
    asked,
    from_celsius,
    limits,
    to_celsius,
    is_reachable,
    is_refused,
    listed,
    named,
    kind_of,
    offered,
    pairing_link,
    shows,
    with_numbers,
    with_shabbos_start,
)

FLOORS = [
    {
        "id": "ground",
        "rooms": [
            {
                "id": "den",
                "name": "Den",
                "entities": [
                    {"entity_id": "light.den", "name": "Den lights", "dimmable": True},
                    {"entity_id": "light.den_lamp", "name": "Den lamp"},
                    {"entity_id": "switch.den_fan", "name": "Den fan switch"},
                    {"entity_id": "cover.den_shade", "name": "Den shade", "position": True},
                    {"entity_id": "climate.den", "name": "Den thermostat", "climate": True},
                ],
            }
        ],
    },
    {
        "rooms": [
            {
                "id": "porch",
                "name": "Porch",
                "entities": [
                    {"entity_id": "input_boolean.guests", "name": "Guests"},
                    {"entity_id": "lock.front", "name": "Front door"},
                ],
            }
        ]
    },
]

DIMMER = {"entity_id": "light.den", "kind": "light", "dimmable": True}
LAMP = {"entity_id": "light.den_lamp", "kind": "light", "dimmable": False}
SWITCH = {"entity_id": "switch.den_fan", "kind": "switch"}

NOW = datetime(2026, 12, 25, 15, 0, tzinfo=timezone.utc)


def test_lights_and_switches_are_offered_and_a_cover_or_thermostat_the_house_did_not_describe_is_not():
    devices, left_out = offered(FLOORS)
    assert [device["entity_id"] for device in devices] == [
        "light.den", "light.den_lamp", "switch.den_fan", "input_boolean.guests",
    ]
    assert left_out == []
    assert devices[0] == {
        "entity_id": "light.den", "room": "den", "room_name": "Den", "name": "Den lights",
        "kind": "light", "dimmable": True,
    }
    assert devices[1]["dimmable"] is False
    assert devices[3] == {
        "entity_id": "input_boolean.guests", "room": "porch", "room_name": "Porch", "name": "Guests",
        "kind": "switch",
    }
    assert kind_of("lock.front") is None
    assert kind_of("cover.den_shade") is None


def test_what_an_owner_hid_in_the_app_is_not_offered():
    devices, _ = offered(FLOORS, hidden=["light.den_lamp", "lock.front"])
    assert "light.den_lamp" not in [device["entity_id"] for device in devices]
    assert len(devices) == 3


def test_a_bridge_takes_only_so_many_and_the_rest_are_named():
    floors = [
        {"rooms": [{"id": "hall", "entities": [{"entity_id": f"light.l{n:03d}"} for n in range(160)]}]}
    ]
    devices, left_out = offered(floors)
    assert len(devices) == MAX_DEVICES
    assert left_out == [f"light.l{n:03d}" for n in range(MAX_DEVICES, 160)]


def test_a_device_keeps_its_number_and_a_number_is_never_given_twice():
    numbers = with_numbers(None, ["light.den", "switch.den_fan"])
    assert numbers == {"light.den": FIRST_AID, "switch.den_fan": FIRST_AID + 1}
    # One gone and one new: the one gone keeps its number, so the new one cannot get it.
    later = with_numbers(numbers, ["switch.den_fan", "light.new"])
    assert later == {"light.den": FIRST_AID, "switch.den_fan": FIRST_AID + 1, "light.new": FIRST_AID + 2}
    # What was kept wrongly is dropped: the bridge's own number is never a device's.
    assert with_numbers({"light.a": 1, "light.b": True, 7: 9, "light.c": 5}, ["light.a"]) == {
        "light.c": 5, "light.a": 6,
    }


def test_what_a_device_shows():
    assert shows(DIMMER, "on", {"brightness": 128}) == {"On": True, "Brightness": 50}
    assert shows(DIMMER, "on", {"brightness": 1}) == {"On": True, "Brightness": 1}
    assert shows(DIMMER, "off", {}) == {"On": False, "Brightness": 0}
    # On with no level reported: the level is left as it was.
    assert shows(DIMMER, "on", {}) == {"On": True}
    assert shows(LAMP, "on", {"brightness": 128}) == {"On": True}
    assert shows(SWITCH, "off", {}) == {"On": False}
    assert shows(SWITCH, "unavailable", {}) == {"On": False}
    assert is_reachable("on") and is_reachable("off")
    assert not is_reachable("unavailable") and not is_reachable(None)


def test_what_a_command_asks_the_house_for():
    assert asked(SWITCH, {"On": True}) == {"state": "on"}
    assert asked(SWITCH, {"On": False}) == {"state": "off"}
    assert asked(LAMP, {"On": True}) == {"state": "on"}
    # A level written to a light that cannot dim is passed over.
    assert asked(LAMP, {"On": True, "Brightness": 40}) == {"state": "on"}
    # A dimmer switched on with no level comes on at 100%, as from the app.
    assert asked(DIMMER, {"On": True}) == {"state": "on", "brightness_pct": 100}
    assert asked(DIMMER, {"On": True, "Brightness": 40}) == {"state": "on", "brightness_pct": 40}
    assert asked(DIMMER, {"Brightness": 40}) == {"state": "on", "brightness_pct": 40}
    assert asked(DIMMER, {"Brightness": 0}) == {"state": "off"}
    # Off wins over a level sent with it.
    assert asked(DIMMER, {"On": False, "Brightness": 40}) == {"state": "off"}
    assert asked(DIMMER, {}) is None


def test_every_command_is_refused_on_shabbos_and_yom_tov():
    havdalah = NOW + timedelta(hours=26)
    resting = {"resting": True, "until": havdalah, "starts": None}
    assert is_refused(NOW, resting) is True
    assert is_refused(havdalah - timedelta(seconds=1), resting) is True
    # What was worked out before havdalah still lets a command through after it.
    assert is_refused(havdalah, resting) is False
    assert is_refused(NOW, {"resting": False, "until": None, "starts": None}) is False


def test_it_is_refused_from_candle_lighting_though_worked_out_before_it():
    candle = NOW + timedelta(minutes=20)
    before = {"resting": False, "until": None, "starts": candle}
    assert is_refused(NOW, before) is False
    assert is_refused(candle, before) is True
    assert is_refused(candle + timedelta(hours=3), before) is True


def test_a_house_that_cannot_tell_whether_it_is_shabbos_refuses():
    assert is_refused(NOW, None) is True
    assert is_refused(NOW, {"resting": True, "until": None}) is True


def test_on_an_early_week_it_is_refused_from_when_shabbos_starts_in_the_house():
    candle = NOW + timedelta(hours=2)
    early = NOW + timedelta(minutes=30)
    rest = with_shabbos_start({"resting": False, "until": None, "starts": candle}, early)
    assert rest["starts"] == early
    assert is_refused(early, rest) is True
    assert is_refused(early - timedelta(seconds=1), rest) is False
    # A start later than candle lighting changes nothing, and so does a day with none.
    assert with_shabbos_start({"resting": False, "starts": candle}, candle + timedelta(hours=1))["starts"] == candle
    assert with_shabbos_start({"resting": False, "starts": None}, early)["starts"] is None
    assert with_shabbos_start(None, early) is None


def test_the_pairing_link_holds_the_category_the_network_flag_and_the_code():
    link = pairing_link("123-45-678", 2, "ABCD")
    assert link.startswith("X-HM://") and link.endswith("ABCD")
    assert len(link) == len("X-HM://") + 9 + 4
    # Read back as HAP-python sets it out: category, flags (2: over the network), the code.
    payload = int(link[len("X-HM://"):-4], 36)
    assert payload & 0x7FFFFFF == 12345678
    assert (payload >> 27) & 0xF == 2
    assert (payload >> 31) & 0xFF == 2
    assert payload >> 39 == 0
    # A short code is still nine characters.
    assert len(pairing_link("000-00-001", 2, "ABCD")) == len(link)


def test_a_device_is_named_with_its_room_unless_its_name_starts_with_it():
    assert named({"name": "Lamp", "room_name": "Den"}) == "Den Lamp"
    assert named({"name": "Den lights", "room_name": "Den"}) == "Den lights"
    assert named({"name": "den lamp", "room_name": "Den"}) == "den lamp"
    assert named({"name": "Guests", "room_name": ""}) == "Guests"
    assert named({"name": "Guests"}) == "Guests"


def test_the_list_to_follow_is_in_the_order_of_the_numbers():
    devices, _ = offered(FLOORS)
    numbers = {"light.den": 5, "light.den_lamp": 2, "switch.den_fan": 9, "input_boolean.guests": 3}
    rows = listed(devices, numbers)
    assert [row["number"] for row in rows] == [2, 3, 5, 9]
    assert rows[0] == {"number": 2, "room": "Den", "name": "Den lamp", "entity_id": "light.den_lamp"}
    assert rows[1] == {"number": 3, "room": "Porch", "name": "Porch Guests", "entity_id": "input_boolean.guests"}


# Shades and thermostats (Nosson, 23 December 2026).

MODES = {
    "key": "hvac_mode", "type": "choice",
    "options": [
        {"label": mode, "service": "set_hvac_mode", "data": {"hvac_mode": mode}}
        for mode in ("off", "heat", "cool", "fan_only")
    ],
}
TARGET = {"key": "temperature", "type": "number", "min": 45, "max": 95, "step": 1, "unit": "°F"}
MORE = [
    {
        "id": "up",
        "rooms": [
            {
                "id": "study",
                "name": "Study",
                "entities": [
                    {"entity_id": "cover.study_shade", "name": "Shade", "position": True, "off": "shades"},
                    {"entity_id": "cover.study_blind", "name": "Blind", "off": "shades"},
                    {"entity_id": "cover.garage", "name": "Garage door", "off": "doors"},
                    {"entity_id": "climate.study", "name": "Thermostat", "controls": [MODES, TARGET]},
                    {"entity_id": "climate.fan_only", "name": "Fan", "controls": [
                        {"key": "hvac_mode", "options": [{"data": {"hvac_mode": "fan_only"}}]}, TARGET,
                    ]},
                    {"entity_id": "climate.no_target", "name": "AC", "controls": [MODES]},
                ],
            }
        ],
    }
]


def _more():
    return {device["entity_id"]: device for device in offered(MORE)[0]}


def test_shades_and_thermostats_are_offered_and_doors_are_not():
    found = _more()
    assert list(found) == ["cover.study_shade", "cover.study_blind", "climate.study"]
    assert found["cover.study_shade"]["kind"] == "shade" and found["cover.study_shade"]["position"] is True
    assert found["cover.study_blind"]["position"] is False
    stat = found["climate.study"]
    assert stat["kind"] == "thermostat"
    assert stat["modes"] == {0: "off", 1: "heat", 2: "cool"}
    assert (stat["low"], stat["high"], stat["step"], stat["fahrenheit"]) == (45, 95, 1, True)
    assert stat["single"] is True and stat["range"] is False


def test_what_a_shade_shows():
    shade = _more()["cover.study_shade"]
    assert shows(shade, "open", {"current_position": 40}) == {
        "CurrentPosition": 40, "TargetPosition": 40, "PositionState": 2,
    }
    assert shows(shade, "closing", {"current_position": 40}) == {
        "CurrentPosition": 40, "TargetPosition": 0, "PositionState": 0,
    }
    assert shows(shade, "opening", {"current_position": 40})["PositionState"] == 1
    assert shows(shade, "closed", {})["CurrentPosition"] == 0
    assert shows(shade, "open", {})["CurrentPosition"] == 100


def test_what_a_shade_is_asked():
    found = _more()
    shade, blind = found["cover.study_shade"], found["cover.study_blind"]
    assert asked(shade, {"TargetPosition": 100}) == {"state": "open"}
    assert asked(shade, {"TargetPosition": 0}) == {"state": "closed"}
    assert asked(shade, {"TargetPosition": 35}) == {"position": 35}
    assert asked(blind, {"TargetPosition": 35}) == {"state": "closed"}
    assert asked(blind, {"TargetPosition": 70}) == {"state": "open"}
    assert asked(shade, {}) is None


def test_a_temperature_goes_to_homekit_in_celsius_and_comes_back_on_the_thermostats_step():
    stat = _more()["climate.study"]
    assert to_celsius(stat, 72) == 22.2
    assert from_celsius(stat, 22.2) == 72
    assert all(from_celsius(stat, to_celsius(stat, f)) == f for f in range(45, 96))
    assert from_celsius(stat, 50) == 95  # past its highest: its highest
    assert limits(stat) == (7.2, 35.0)
    metric = {"fahrenheit": False, "low": 7, "high": 35, "step": 0.5}
    assert from_celsius(metric, 21.3) == 21.5 and from_celsius(metric, 21.0) == 21


def test_what_a_thermostat_shows():
    stat = _more()["climate.study"]
    got = shows(stat, "heat", {"temperature": 72, "current_temperature": 68, "hvac_action": "heating"})
    assert got == {
        "CurrentHeatingCoolingState": 1, "TargetHeatingCoolingState": 1,
        "CurrentTemperature": 20.0, "TargetTemperature": 22.2,
    }
    # A mode HomeKit has none for shows as off; nothing reported still shows something it takes.
    assert shows(stat, "fan_only", {})["TargetHeatingCoolingState"] == 0
    assert shows(stat, None, {})["TargetTemperature"] == 7.2
    both = {**stat, "range": True, "modes": {0: "off", 3: "heat_cool"}}
    got = shows(both, "heat_cool", {"target_temp_low": 68, "target_temp_high": 77, "hvac_action": "idle"})
    assert got["TargetHeatingCoolingState"] == 3 and got["CurrentHeatingCoolingState"] == 0
    assert (got["HeatingThresholdTemperature"], got["CoolingThresholdTemperature"]) == (20.0, 25.0)


def test_what_a_thermostat_is_asked():
    stat = _more()["climate.study"]
    got = asked(stat, {"TargetTemperature": 22.2})
    assert got == {"set": [{
        "key": "temperature", "service": "set_temperature", "data": {"temperature": 72},
        "says": "Target temperature: 72 °F",
        "expect": {"attribute": "temperature", "value": 72, "tolerance": 0.5},
    }]}
    got = asked(stat, {"TargetHeatingCoolingState": 2, "TargetTemperature": 24})
    assert [c["data"] for c in got["set"]] == [{"hvac_mode": "cool"}, {"temperature": 75}]
    assert got["set"][0]["expect"] == {"states": ["cool"]}
    # A mode the thermostat does not have, and nothing written: nothing asked.
    assert asked(stat, {"TargetHeatingCoolingState": 3}) is None
    assert asked(stat, {}) is None
    both = {**stat, "range": True, "modes": {0: "off", 3: "heat_cool"}}
    got = asked(both, {"CoolingThresholdTemperature": 25}, {"target_temp_low": 68, "target_temp_high": 80})
    assert got["set"][0]["data"] == {"target_temp_low": 68, "target_temp_high": 77}


def test_a_thermostats_command_is_one_the_house_takes():
    from engine.controls import check_commands, describe_commands

    stat = _more()["climate.study"]
    commands = asked(stat, {"TargetHeatingCoolingState": 1, "TargetTemperature": 21})["set"]
    assert check_commands("climate.study", commands) == commands
    assert describe_commands(commands) == "Mode: Heat, Target temperature: 70 °F"


# Gates, garage doors and sensors (integration 0.79.0).

from engine import siri  # noqa: E402


def _house_with_doors_and_sensors():
    floors = [
        {
            "rooms": [
                {
                    "id": "yard",
                    "name": "Yard",
                    "entities": [
                        {"entity_id": "cover.gate", "name": "Gate", "off": "doors"},
                        {"entity_id": "cover.garage", "name": "Garage door", "off": "doors"},
                        {"entity_id": "cover.front_door", "name": "Front door", "off": "doors"},
                        {"entity_id": "light.yard", "name": "Yard light"},
                    ],
                }
            ]
        }
    ]
    classes = {"cover.gate": "gate", "cover.garage": "garage", "cover.front_door": "door"}
    sensors = {
        "yard": [
            {"entity_id": "sensor.yard_temperature", "name": "Temperature", "device_class": "temperature", "unit": "°F"},
            {"entity_id": "sensor.yard_energy", "name": "Energy", "device_class": "energy", "unit": "kWh"},
            {"entity_id": "binary_sensor.gate_contact", "name": "Gate contact", "device_class": "door"},
            {"entity_id": "binary_sensor.yard_motion", "name": "Motion", "device_class": "motion"},
        ],
        "nowhere": [{"entity_id": "sensor.lost", "name": "Lost", "device_class": "humidity"}],
    }
    return floors, classes, sensors


def test_a_gate_and_a_garage_door_are_offered_and_a_door_of_another_kind_is_not():
    floors, classes, sensors = _house_with_doors_and_sensors()
    devices, left_out = siri.offered(floors, (), classes, sensors)
    kinds = {device["entity_id"]: device["kind"] for device in devices}
    assert kinds["cover.gate"] == siri.DOOR and kinds["cover.garage"] == siri.DOOR
    assert "cover.front_door" not in kinds
    assert left_out == []
    # With no word of what kind of cover it is, it is not offered as a door.
    assert "cover.gate" not in {d["entity_id"] for d in siri.offered(floors)[0]}


def test_a_door_is_opened_and_closed_and_shows_which_way_it_is_going():
    door = {"entity_id": "cover.gate", "kind": siri.DOOR}
    assert siri.asked(door, {"TargetDoorState": 0}) == {"state": "open"}
    assert siri.asked(door, {"TargetDoorState": 1}) == {"state": "closed"}
    assert siri.asked(door, {}) is None
    assert siri.shows(door, "open", {}) == {"CurrentDoorState": 0, "TargetDoorState": 0, "ObstructionDetected": False}
    assert siri.shows(door, "closing", {})["CurrentDoorState"] == 3
    assert siri.shows(door, "closing", {})["TargetDoorState"] == 1
    assert siri.shows(door, "opening", {})["TargetDoorState"] == 0
    assert siri.shows(door, "unknown", {})["CurrentDoorState"] == 4


def test_only_the_sensors_apples_home_has_a_kind_for_are_offered_and_after_the_devices():
    floors, classes, sensors = _house_with_doors_and_sensors()
    devices, _ = siri.offered(floors, ["binary_sensor.yard_motion"], classes, sensors)
    ids = [device["entity_id"] for device in devices]
    assert ids == ["cover.gate", "cover.garage", "light.yard", "sensor.yard_temperature", "binary_sensor.gate_contact"]
    by_id = {device["entity_id"]: device for device in devices}
    assert by_id["sensor.yard_temperature"]["fahrenheit"] is True
    assert by_id["sensor.yard_temperature"]["room_name"] == "Yard"
    # A full bridge leaves sensors out before any device that can be set.
    many = [{"rooms": [{"id": "r", "name": "R", "entities": [
        {"entity_id": f"light.l{n}", "name": f"L{n}"} for n in range(siri.MAX_DEVICES)
    ]}]}]
    kept, out = siri.offered(many, (), {}, {"r": [{"entity_id": "sensor.t", "name": "T", "device_class": "temperature"}]})
    assert len(kept) == siri.MAX_DEVICES and out == ["sensor.t"]


def test_what_a_sensor_shows_and_that_it_takes_no_command():
    warm = {"entity_id": "sensor.t", "kind": siri.TEMPERATURE, "fahrenheit": True}
    assert siri.shows(warm, "68", {}) == {"CurrentTemperature": 20.0}
    assert siri.shows({"kind": siri.TEMPERATURE}, "-5.5", {}) == {"CurrentTemperature": -5.5}
    assert siri.shows(warm, "unknown", {}) == {}
    assert siri.shows({"kind": siri.HUMIDITY}, "41.6", {}) == {"CurrentRelativeHumidity": 42}
    assert siri.shows({"kind": siri.LIGHT_LEVEL}, "0", {}) == {"CurrentAmbientLightLevel": 0.0001}
    assert siri.shows({"kind": siri.CONTACT}, "on", {}) == {"ContactSensorState": 1}
    assert siri.shows({"kind": siri.MOTION}, "off", {}) == {"MotionDetected": False}
    assert siri.shows({"kind": siri.SMOKE}, "on", {}) == {"SmokeDetected": 1}
    assert siri.shows({"kind": siri.LEAK}, "unavailable", {}) == {}
    assert siri.asked(warm, {"CurrentTemperature": 30}) is None


def test_a_sensor_gives_no_reading_on_shabbos_and_a_device_still_shows_how_it_stands():
    sensor, light = {"kind": siri.TEMPERATURE}, {"kind": siri.LIGHT}
    assert siri.is_reachable("20", sensor) is True
    assert siri.is_reachable("20", sensor, refused=True) is False
    assert siri.is_reachable("unknown", sensor) is False
    assert siri.is_reachable("on", light, refused=True) is True
    assert siri.is_reachable("unavailable", light) is False


def test_an_owner_chooses_categories_and_single_devices():
    floors, classes, sensors = _house_with_doors_and_sensors()
    every, _ = siri.offered(floors, (), classes, sensors, limit=None)
    ids = lambda found: [device["entity_id"] for device in found[0]]  # noqa: E731
    # Never chosen: everything is in.
    assert len(ids(siri.chosen(every, None))) == len(every) == 6
    # Only lights, with the gate added and nothing else.
    assert ids(siri.chosen(every, ["lights"], ["cover.gate"])) == ["cover.gate", "light.yard"]
    # A ticked category with one device taken out.
    assert ids(siri.chosen(every, ["doors"], (), ["cover.garage"])) == ["cover.gate"]
    # Hidden from voice control by the home: out, unless Siri's own choice puts it in.
    assert ids(siri.chosen(every, ["lights", "doors"], (), (), ["light.yard"])) == ["cover.gate", "cover.garage"]
    assert "light.yard" in ids(siri.chosen(every, ["doors"], ["light.yard"], (), ["light.yard"]))
    told = siri.choices(every, ["doors", "sensors"], (), ["cover.garage"])
    by_id = {category["id"]: category for category in told["categories"]}
    assert by_id["doors"] == {"id": "doors", "name": "Gates and garage doors", "on": True, "devices": 2, "in": 1}
    assert by_id["lights"]["on"] is False and by_id["lights"]["in"] == 0
    assert by_id["sensors"]["devices"] == 3 and told["chosen"] == 4 and told["most"] == siri.MAX_DEVICES
    assert [c["id"] for c in told["categories"]] == ["lights", "switches", "shades", "thermostats", "doors", "sensors", "settings"]


def test_the_category_of_an_entity_as_the_house_lists_it():
    assert siri.category_of_entity({"entity_id": "light.a"}) == "lights"
    assert siri.category_of_entity({"entity_id": "input_boolean.a"}) == "switches"
    assert siri.category_of_entity({"entity_id": "cover.a", "off": "doors"}) == "doors"
    assert siri.category_of_entity({"entity_id": "cover.a", "off": "shades"}) == "shades"
    assert siri.category_of_entity({"entity_id": "binary_sensor.a"}) == "sensors"
    assert siri.category_of_entity({"entity_id": "fan.a"}) is None


def _den_lights():
    return [
        {"entity_id": "light.a", "room": "den", "room_name": "Den", "name": "Ceiling", "kind": siri.LIGHT, "dimmable": True},
        {"entity_id": "switch.x", "room": "den", "room_name": "Den", "name": "Fan", "kind": siri.SWITCH},
        {"entity_id": "light.b", "room": "den", "room_name": "Den", "name": "Lamp", "kind": siri.LIGHT, "dimmable": False},
        {"entity_id": "light.k", "room": "kitchen", "room_name": "Kitchen", "name": "Ceiling", "kind": siri.LIGHT, "dimmable": True},
    ]


def test_a_rooms_lights_are_offered_as_one_light():
    devices = _den_lights()
    found, left_out = siri.chosen(devices, None, one_light=["den", "kitchen"])
    # The den's two lights are one, where the first stood; the kitchen's one light is left as it is.
    assert [device["entity_id"] for device in found] == ["ryton_room_lights.den", "switch.x", "light.k"]
    one = found[0]
    assert one["kind"] == siri.LIGHT and one["dimmable"] is True and siri.named(one) == "Den Lights"
    assert [member["entity_id"] for member in one["members"]] == ["light.a", "light.b"]
    assert left_out == []
    # Every light of such a room is part of it, also one taken out for Siri by itself
    # (Nosson, 27 December 2026), and the app is told it is not its own to choose.
    again = siri.chosen(devices, None, (), ["light.b"], one_light=["den"])[0]
    assert [d["entity_id"] for d in again] == ["ryton_room_lights.den", "switch.x", "light.k"]
    assert [member["entity_id"] for member in again[0]["members"]] == ["light.a", "light.b"]
    rows = {row["entity_id"]: row for row in siri.choices(devices, None, (), ["light.b"], one_light=["den"])["devices"]}
    assert rows["light.b"]["on"] is True and rows["light.b"]["one"] is True and "one" not in rows["light.k"]
    # With the one light off again, the light taken out is out as before.
    assert [d["entity_id"] for d in siri.chosen(devices, None, (), ["light.b"])[0]] == ["light.a", "switch.x", "light.k"]
    told = siri.choices(devices, None, one_light=["den"])
    assert told["chosen"] == 3
    assert told["light_rooms"] == [
        {"id": "den", "name": "Den", "lights": 2, "in": 2, "one": True},
        {"id": "kitchen", "name": "Kitchen", "lights": 1, "in": 1, "one": False},
    ]


def test_a_rooms_one_light_shows_and_sets_all_of_them():
    one = siri.chosen(_den_lights(), None, one_light=["den"])[0][0]
    off = {"light.a": ("off", {}), "light.b": ("off", {})}
    assert siri.members_show(one, off) == {"On": False, "Brightness": 0}
    assert siri.members_show(one, {**off, "light.a": ("on", {"brightness": 128})}) == {"On": True, "Brightness": 50}
    # A light that cannot be dimmed and is on is at its full level.
    assert siri.members_show(one, {**off, "light.b": ("on", {})}) == {"On": True, "Brightness": 100}
    assert siri.members_asked(one, {"On": False}) == [
        {"room": "den", "entity_id": "light.a", "action": {"state": "off"}},
        {"room": "den", "entity_id": "light.b", "action": {"state": "off"}},
    ]
    assert siri.members_asked(one, {"On": True}) == [
        {"room": "den", "entity_id": "light.a", "action": {"state": "on", "brightness_pct": 100}},
        {"room": "den", "entity_id": "light.b", "action": {"state": "on"}},
    ]
    # Dimmed: the dimmable one to the level, the other on.
    assert siri.members_asked(one, {"Brightness": 40}) == [
        {"room": "den", "entity_id": "light.a", "action": {"state": "on", "brightness_pct": 40}},
        {"room": "den", "entity_id": "light.b", "action": {"state": "on"}},
    ]
    assert [w["action"] for w in siri.members_asked(one, {"Brightness": 0})] == [{"state": "off"}, {"state": "off"}]


# The home's settings as switches (Nosson, 30 December 2026).

from engine import siri as _siri  # noqa: E402


def _view(**over):
    view = {
        "changes": [],
        "away": None,
        "shabbos": {"date": "2027-01-01", "early": False},
        "climate": {"client": {"wake_up": False}},
        "meals": [
            {"date": "2027-01-01", "meal": "night", "name": "Friday night", "out": None},
            {"date": "2027-01-02", "meal": "day", "name": "Shabbos day", "out": "c7"},
            {"date": "2027-01-08", "meal": "night", "name": "Friday night", "out": "c9"},
        ],
    }
    view.update(over)
    return view


def test_the_settings_are_offered_as_switches_of_their_own_category():
    devices = _siri.settings_offered()
    assert [d["name"] for d in devices] == [
        "All off", "Vacation mode", "Vacation for Shabbos", "Early Shabbos", "Warmer mornings",
        "Night meal away", "Day meal away", "Shalosh seudos away",
    ]
    assert {_siri.category_of(d) for d in devices} == {"settings"}
    assert all(d["entity_id"].startswith(_siri.SETTINGS) for d in devices)
    # A home that runs no climate has no Warmer mornings.
    assert "Warmer mornings" not in [d["name"] for d in _siri.settings_offered(climate=False)]
    # Not in until an owner ticks them, also where no category was ever chosen.
    assert _siri.chosen(devices, None)[0] == []
    assert not _siri.choices(devices, None)["categories"][-1]["on"]
    assert len(_siri.chosen(devices, ["settings"])[0]) == 8
    # One by one too, and ahead of the devices where not everything fits.
    lights = [{"entity_id": f"light.l{n}", "name": "L", "kind": _siri.LIGHT, "room": "den"} for n in range(_siri.MAX_DEVICES)]
    kept, left = _siri.chosen([*lights, *devices], ["lights", "settings"])
    assert [d["entity_id"] for d in kept[:8]] == [d["entity_id"] for d in devices] and len(left) == 8
    kept, _left = _siri.chosen(devices, ["lights"])
    assert kept == []
    kept, _left = _siri.chosen(devices, ["lights"], added=[_siri.ALL_OFF_SETTING])
    assert [d["entity_id"] for d in kept] == [_siri.ALL_OFF_SETTING]


def test_how_each_setting_stands():
    stands = _siri.settings_stand(_view())
    assert stands == {
        _siri.ALL_OFF_SETTING: False,
        _siri.VACATION_SETTING: False,
        _siri.VACATION_SHABBOS_SETTING: False,
        _siri.EARLY_SHABBOS_SETTING: False,
        _siri.WARMER_MORNINGS_SETTING: False,
        # The coming meal of each kind: this Friday night, not next week's.
        f"{_siri.MEAL_SETTING}night": False,
        f"{_siri.MEAL_SETTING}day": True,
        f"{_siri.MEAL_SETTING}shalosh_seudos": False,
    }
    on = _siri.settings_stand(_view(
        changes=[{"kind": "hold", "by": "all_off"}],
        away={"no_end": True},
        shabbos={"early": True},
        climate={"client": {"wake_up": True}},
    ))
    assert on[_siri.ALL_OFF_SETTING] and on[_siri.VACATION_SETTING] and not on[_siri.VACATION_SHABBOS_SETTING]
    assert on[_siri.EARLY_SHABBOS_SETTING] and on[_siri.WARMER_MORNINGS_SETTING]
    # Vacation mode with an end is the Shabbos one.
    dated = _siri.settings_stand(_view(away={"no_end": False}))
    assert dated[_siri.VACATION_SHABBOS_SETTING] and not dated[_siri.VACATION_SETTING]
    # A device set for a while that is not All off does not count.
    assert not _siri.settings_stand(_view(changes=[{"kind": "hold"}]))[_siri.ALL_OFF_SETTING]


def test_what_a_settings_switch_asks_for():
    view = _view()
    assert _siri.setting_asked(_siri.ALL_OFF_SETTING, True, view) == ("all_off", {})
    assert _siri.setting_asked(_siri.ALL_OFF_SETTING, False, view) == ("cancel_all_off", {})
    # A switch cannot ask back, so vacation mode starts as confirmed.
    assert _siri.setting_asked(_siri.VACATION_SETTING, True, view) == ("away_on", {"confirmed": True})
    assert _siri.setting_asked(_siri.VACATION_SHABBOS_SETTING, True, view) == (
        "away_on", {"until": "motzei", "confirmed": True}
    )
    assert _siri.setting_asked(_siri.VACATION_SETTING, False, view) == ("end_away", {})
    # Early Shabbos needs a time: it can only be cancelled.
    assert _siri.setting_asked(_siri.EARLY_SHABBOS_SETTING, True, view) is None
    assert _siri.setting_asked(_siri.EARLY_SHABBOS_SETTING, False, view) == ("early_shabbos", {"cancel": "1"})
    assert _siri.setting_asked(_siri.WARMER_MORNINGS_SETTING, False, view) == ("wake_up", {"off": "1"})
    assert _siri.setting_asked(f"{_siri.MEAL_SETTING}night", True, view) == (
        "meal", {"meal": "night", "date": "2027-01-01"}
    )
    assert _siri.setting_asked(f"{_siri.MEAL_SETTING}day", False, view) == (
        "meal", {"meal": "day", "date": "2027-01-02", "home": "1"}
    )
    # No shalosh seudos is coming.
    assert _siri.setting_asked(f"{_siri.MEAL_SETTING}shalosh_seudos", True, view) is None
