"""What the house offers to Apple's Home app, and what a command from it means (Nosson, 22 December 2026).

No Home Assistant and no HomeKit needed.
"""

from datetime import datetime, timedelta, timezone

from engine.siri import (
    FIRST_AID,
    MAX_DEVICES,
    asked,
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


def test_lights_and_switches_are_offered_and_nothing_else_for_now():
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
