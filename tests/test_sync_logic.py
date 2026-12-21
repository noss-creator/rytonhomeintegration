"""The decisions of the sync with the website. Runs without Home Assistant or a network."""

from __future__ import annotations

import pytest

from engine.sync_logic import accept_schedule, build_inventory, fingerprint
from engine.time_resolver import ScheduleError

from .test_day_list import make_schedule

HOUSE = "0f8fad5b-d9cb-469f-a165-70867728950e"


def fetched(**changes):
    schedule = make_schedule()
    schedule.update({"house_id": HOUSE, "revision": 3})
    schedule.update(changes)
    return schedule


# --- which schedules the house accepts -------------------------------------


def test_a_newer_schedule_for_this_house_is_accepted():
    assert accept_schedule(fetched(), HOUSE, 2)["revision"] == 3
    assert accept_schedule(fetched(), HOUSE, None)["revision"] == 3


@pytest.mark.parametrize("have", [3, 4])
def test_a_schedule_that_is_not_newer_is_refused(have):
    with pytest.raises(ScheduleError, match="not newer"):
        accept_schedule(fetched(), HOUSE, have)


def test_another_houses_schedule_is_refused():
    with pytest.raises(ScheduleError, match="another house"):
        accept_schedule(fetched(house_id="some-other-house"), HOUSE, None)


def test_a_format_the_engine_does_not_know_is_refused():
    with pytest.raises(ScheduleError, match="not understood"):
        accept_schedule(fetched(format_version=2), HOUSE, None)


@pytest.mark.parametrize("revision", [None, 0, -1, "3", True, 2.5])
def test_a_schedule_with_no_proper_revision_is_refused(revision):
    with pytest.raises(ScheduleError):
        accept_schedule(fetched(revision=revision), HOUSE, None)


@pytest.mark.parametrize("junk", [None, "schedule", [], 7, {"days": {}}])
def test_something_that_is_not_a_schedule_is_refused(junk):
    with pytest.raises(ScheduleError):
        accept_schedule(junk, HOUSE, None)


# --- the room and entity list ----------------------------------------------

FLOORS = [
    {"id": "first_floor", "name": "First Floor", "level": 1},
    {"id": "basement", "name": "Basement", "level": -1},
    {"id": "ground_floor", "name": "Ground Floor", "level": 0},
]
AREAS = [
    {"id": "kitchen", "name": "Kitchen", "floor_id": "ground_floor"},
    {"id": "bedroom", "name": "Master Bedroom", "floor_id": "first_floor"},
    {"id": "shed", "name": "Shed", "floor_id": None},
]
ENTITIES = [
    {"entity_id": "light.kitchen_spots", "name": "Kitchen Spots", "area_id": "kitchen", "dimmable": True},
    {"entity_id": "select.kitchen_freezer_mode", "name": "Freezer Mode", "area_id": "kitchen",
     "options": ["Normal", "Sabbath"]},
    {"entity_id": "cover.bedroom_shade", "name": "Shade", "area_id": "bedroom", "position": True},
    {"entity_id": "sensor.kitchen_temperature", "name": "Temperature", "area_id": "kitchen"},
    {"entity_id": "light.shed", "name": "Shed Light", "area_id": "shed"},
    {"entity_id": "switch.loose", "name": "Loose Switch", "area_id": None},
    {"entity_id": "scene.kitchen_shabbos", "name": "Kitchen Shabbos", "area_id": "kitchen"},
]


def test_floors_are_in_order_from_the_bottom_with_their_rooms():
    inventory = build_inventory(FLOORS, AREAS, ENTITIES)
    assert [f["id"] for f in inventory["floors"]] == ["basement", "ground_floor", "first_floor"]
    ground = inventory["floors"][1]
    assert [r["id"] for r in ground["rooms"]] == ["kitchen"]
    assert inventory["floors"][0]["rooms"] == []


def test_only_schedulable_entities_are_listed_with_what_they_support():
    kitchen = build_inventory(FLOORS, AREAS, ENTITIES)["floors"][1]["rooms"][0]
    assert kitchen["entities"] == [
        {"entity_id": "light.kitchen_spots", "name": "Kitchen Spots", "dimmable": True, "off": "lights"},
        {"entity_id": "scene.kitchen_shabbos", "name": "Kitchen Shabbos"},
        {"entity_id": "select.kitchen_freezer_mode", "name": "Freezer Mode",
         "options": ["Normal", "Sabbath"]},
    ]


def test_a_room_with_no_floor_and_an_entity_with_no_room_are_kept_apart():
    inventory = build_inventory(FLOORS, AREAS, ENTITIES)
    assert [r["id"] for r in inventory["rooms_with_no_floor"]] == ["shed"]
    assert inventory["rooms_with_no_floor"][0]["entities"][0]["entity_id"] == "light.shed"
    assert inventory["entities_with_no_room"] == [
        {"entity_id": "switch.loose", "name": "Loose Switch", "off": "switches"}
    ]


def test_the_same_house_gives_the_same_list_whatever_the_order():
    one = build_inventory(FLOORS, AREAS, ENTITIES)
    two = build_inventory(FLOORS[::-1], AREAS[::-1], ENTITIES[::-1])
    assert one == two
    assert fingerprint(one) == fingerprint(two)


def test_a_change_in_the_house_changes_the_fingerprint():
    before = fingerprint(build_inventory(FLOORS, AREAS, ENTITIES))
    more = ENTITIES + [{"entity_id": "light.new", "name": "New", "area_id": "kitchen"}]
    assert fingerprint(build_inventory(FLOORS, AREAS, more)) != before
    renamed = [dict(ENTITIES[0], name="Renamed")] + ENTITIES[1:]
    assert fingerprint(build_inventory(FLOORS, AREAS, renamed)) != before


def test_an_empty_house():
    inventory = build_inventory([], [], [])
    # The categories "everything off" can switch off are always sent, for the form to draw.
    assert [one["id"] for one in inventory.pop("off_categories")] == [
        "lights", "fans", "helpers", "switches", "media", "shades", "doors",
    ]
    assert inventory == {
        "floors": [], "rooms_with_no_floor": [], "entities_with_no_room": [],
    }


def _off_house():
    areas = [{"id": "den", "name": "Den", "floor_id": None}]
    entities = [
        {"entity_id": "light.den", "name": "Lamp", "area_id": "den"},
        {"entity_id": "light.den_night", "name": "Night light", "area_id": "den"},
        {"entity_id": "switch.den_fridge", "name": "Fridge", "area_id": "den"},
        {"entity_id": "switch.den_radio", "name": "Radio", "area_id": "den"},
        {"entity_id": "cover.den_shade", "name": "Shade", "area_id": "den"},
        {"entity_id": "cover.den_garage", "name": "Garage", "area_id": "den", "device_class": "garage"},
        {"entity_id": "fan.den", "name": "Fan", "area_id": "den"},
        {"entity_id": "select.den_mode", "name": "Mode", "area_id": "den", "options": ["a", "b"]},
    ]
    return build_inventory([], areas, entities)


def test_with_no_setting_everything_off_is_lights_fans_and_helpers():
    from engine.sync_logic import on_off_rooms

    assert on_off_rooms(_off_house()) == {"den": ["fan.den", "light.den", "light.den_night"]}


def test_everything_off_goes_by_the_categories_chosen_with_single_entities_added_and_left_out():
    from engine.sync_logic import on_off_rooms

    setting = {
        "categories": ["lights", "shades"],
        "add": ["switch.den_radio"],
        "skip": ["light.den_night"],
    }
    # A garage door is not a shade; the fridge's switch is not added; a mode list is in no category.
    assert on_off_rooms(_off_house(), setting) == {
        "den": ["cover.den_shade", "light.den", "switch.den_radio"]
    }
    assert on_off_rooms(_off_house(), {"categories": ["doors"]}) == {"den": ["cover.den_garage"]}
    assert on_off_rooms(_off_house(), {"categories": []}) == {"den": []}


def test_what_a_scene_sets_is_sent_with_it():
    sets = {"light.kitchen_spots": "On, 75%"}
    inventory = build_inventory(
        [],
        [{"id": "kitchen", "name": "Kitchen", "floor_id": None}],
        [
            {"entity_id": "scene.kitchen_day", "name": "Kitchen Day", "area_id": "kitchen", "sets": sets},
            {"entity_id": "light.kitchen_spots", "name": "Spots", "area_id": "kitchen", "sets": {}},
        ],
    )
    [room] = inventory["rooms_with_no_floor"]
    assert room["entities"] == [
        {"entity_id": "light.kitchen_spots", "name": "Spots", "off": "lights"},
        {"entity_id": "scene.kitchen_day", "name": "Kitchen Day", "sets": sets},
    ]


# --- climate ---------------------------------------------------------------


def test_the_kinds_that_start_in_climate_are_marked():
    entities = [
        {"entity_id": "climate.den", "name": "Thermostat", "area_id": AREAS[0]["id"], "controls": [{"key": "x"}]},
        {"entity_id": "fan.den", "name": "Fan", "area_id": AREAS[0]["id"]},
        {"entity_id": "humidifier.den", "name": "Humidifier", "area_id": AREAS[0]["id"], "controls": [{"key": "x"}]},
        {"entity_id": "water_heater.den", "name": "Boiler", "area_id": AREAS[0]["id"], "controls": [{"key": "x"}]},
        {"entity_id": "light.den", "name": "Lamp", "area_id": AREAS[0]["id"]},
    ]
    inventory = build_inventory(FLOORS, AREAS, entities)
    rooms = [room for floor in inventory["floors"] for room in floor["rooms"]]
    rooms += inventory["rooms_with_no_floor"]
    marked = {
        entity["entity_id"]: entity.get("climate")
        for room in rooms
        for entity in room["entities"]
    }
    assert marked == {
        # A fan starts under Schedules; it is moved to Climate in the form.
        "climate.den": True, "fan.den": None, "humidifier.den": True,
        "water_heater.den": None, "light.den": None,
    }


def test_the_outdoor_sources_and_the_unit_are_sent():
    sources = [
        {"entity_id": "weather.home", "name": "Home"},
        {"entity_id": "sensor.porch_temperature", "name": None},
    ]
    inventory = build_inventory(FLOORS, AREAS, ENTITIES, outdoor_sources=sources, temperature_unit="°F")
    assert inventory["outdoor_sources"] == [
        {"entity_id": "sensor.porch_temperature", "name": "sensor.porch_temperature"},
        {"entity_id": "weather.home", "name": "Home"},
    ]
    assert inventory["temperature_unit"] == "°F"


def test_with_no_outdoor_source_nothing_is_added():
    inventory = build_inventory(FLOORS, AREAS, ENTITIES)
    assert "outdoor_sources" not in inventory and "temperature_unit" not in inventory
    assert "climate_options" not in inventory and "climate_sensors" not in inventory


def test_a_dehumidifier_is_marked_as_one():
    entities = [
        {"entity_id": "humidifier.cellar", "name": "Cellar", "area_id": None, "climate_kind": "dehumidifier",
         "controls": [{"key": "x"}]},
        {"entity_id": "humidifier.nursery", "name": "Nursery", "area_id": None, "controls": [{"key": "x"}]},
        # A kind its sort of entity cannot be is not passed on.
        {"entity_id": "fan.hall", "name": "Hall", "area_id": None, "climate_kind": "dehumidifier"},
    ]
    loose = {e["entity_id"]: e for e in build_inventory([], [], entities)["entities_with_no_room"]}
    assert loose["humidifier.cellar"]["climate_kind"] == "dehumidifier"
    assert "climate_kind" not in loose["humidifier.nursery"]
    assert "climate_kind" not in loose["fan.hall"]


def test_the_calculators_presets_types_and_kinds_are_sent():
    options = build_inventory(FLOORS, AREAS, ENTITIES, temperature_unit="°F")["climate_options"]
    assert options["version"] == 2 and options["unit"] == "°F"
    assert options["presets"][0] == {"id": "standard", "name": "Standard", "heat": [68, 71], "cool": [74, 77]}
    assert [preset["id"] for preset in options["presets"]] == [
        "standard", "warmer", "extra_warm", "cooler", "extra_cool",
    ]
    assert {"id": "bedroom", "name": "Bedroom", "night_heat": -2.0, "night_cool": -1.0} in options["types"]
    assert [kind["id"] for kind in options["kinds"]["climate"]] == [
        "split", "zone", "floor", "floor_helper", "radiator",
    ]
    assert [kind["id"] for kind in options["kinds"]["fan"]] == ["fan"]
    # Each kind says which settings it takes and which sensors it cannot run without.
    kinds = {domain: {kind["id"]: kind for kind in listed} for domain, listed in options["kinds"].items()}
    assert "system" in kinds["climate"]["zone"]["fields"]
    assert kinds["climate"]["zone"]["needs"] == []
    assert kinds["switch"]["switch_heat"]["needs"] == ["temperature_sensor"]
    assert kinds["switch"]["dehumidifier"]["needs"] == ["temperature_sensor", "humidity_sensor"]
    assert kinds["humidifier"]["dehumidifier"]["needs"] == ["temperature_sensor"]
    assert kinds["humidifier"]["humidifier"]["needs"] == []
    assert kinds["fan"]["fan"]["needs"] == ["temperature_sensor"]
    assert options["defaults"]["heat_cutoff"] == 65.0 and options["defaults"]["gap"] == 3.0


def test_the_calculators_numbers_are_sent_in_the_houses_unit():
    options = build_inventory(FLOORS, AREAS, ENTITIES, temperature_unit="°C")["climate_options"]
    assert options["unit"] == "°C"
    assert options["presets"][0]["heat"] == [20.0, 21.7]
    assert options["defaults"]["heat_cutoff"] == 18.3
    assert options["defaults"]["gap"] == 1.7
    assert {"id": "bedroom", "name": "Bedroom", "night_heat": -1.1, "night_cool": -0.6} in options["types"]


def test_the_sensors_a_climate_device_can_go_by_are_sent():
    sensors = [
        {"entity_id": "sensor.den_temperature", "name": "Den", "area_id": "den", "measures": "temperature"},
        {"entity_id": "sensor.den_humidity", "name": None, "area_id": "den", "measures": "humidity"},
        {"entity_id": "sensor.power", "name": "Power", "area_id": "den", "measures": "power"},
    ]
    inventory = build_inventory(FLOORS, AREAS, ENTITIES, climate_sensors=sensors)
    assert inventory["climate_sensors"] == [
        {"entity_id": "sensor.den_humidity", "name": "sensor.den_humidity", "area_id": "den", "measures": "humidity"},
        {"entity_id": "sensor.den_temperature", "name": "Den", "area_id": "den", "measures": "temperature"},
    ]


def test_all_off_finds_the_shades_as_well_as_the_lights():
    """All off closed no shade: it looked in the list of what "everything off" switches (16 December 2026)."""
    from engine.sync_logic import on_off_rooms, rooms_with

    inventory = {
        "floors": [{"rooms": [{"id": "den", "entities": [
            {"entity_id": "light.den"}, {"entity_id": "cover.den_shade"}, {"entity_id": "switch.den_fan"},
        ]}]}],
        "rooms_with_no_floor": [{"id": "porch", "entities": [{"entity_id": "cover.porch_shade"}]}],
    }
    assert rooms_with(inventory, ("light", "cover")) == {
        "den": ["light.den", "cover.den_shade"],
        "porch": ["cover.porch_shade"],
    }
    # A plain switch is left alone: it may be a refrigerator or a boiler.
    assert on_off_rooms(inventory) == {"den": ["light.den"], "porch": []}
