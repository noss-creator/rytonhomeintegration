"""What the house lists and does for Google Assistant and Alexa (Nosson, 22 December 2026).

No Home Assistant needed.
"""

from engine import siri
from engine.assistants import (
    asked,
    clean_pin,
    clean_service,
    described,
    kind_of,
    amazon_guards,
    may_open_with_pin,
    offered,
    opening,
    stands,
)

THERMOSTAT_CONTROLS = [
    {"key": "hvac_mode", "options": [{"data": {"hvac_mode": m}} for m in ("off", "heat", "cool", "heat_cool")]},
    {"key": "temperature", "min": 50, "max": 90, "step": 1, "unit": "°F"},
    {"key": "temperature_range", "min": 50, "max": 90, "step": 1, "unit": "°F"},
]

FLOORS = [
    {
        "rooms": [
            {
                "id": "den",
                "name": "Den",
                "entities": [
                    {"entity_id": "light.den", "name": "Den lights", "dimmable": True},
                    {"entity_id": "switch.den_fan", "name": "Fan switch"},
                    {"entity_id": "cover.den_shade", "name": "Shade", "position": True, "off": "shades"},
                    {"entity_id": "cover.gate", "name": "Gate", "off": "doors"},
                    {"entity_id": "cover.garage", "name": "Garage door", "off": "doors"},
                    {"entity_id": "cover.front_door", "name": "Front door", "off": "doors"},
                    {"entity_id": "climate.den", "name": "Thermostat", "controls": THERMOSTAT_CONTROLS},
                    {"entity_id": "lock.front", "name": "Front lock"},
                ],
            }
        ]
    }
]
CLASSES = {"cover.gate": "gate", "cover.garage": "garage", "cover.front_door": "door"}
SENSORS = {
    "den": [
        {"entity_id": "sensor.den_temp", "name": "Den temperature", "device_class": "temperature", "unit": "°F"},
        {"entity_id": "binary_sensor.den_motion", "name": "Den motion", "device_class": "motion"},
        {"entity_id": "sensor.den_energy", "name": "Den energy", "device_class": "energy"},
    ]
}


def _all():
    return siri.offered(FLOORS, (), CLASSES, SENSORS, limit=None)[0]


def _one(entity_id):
    return next(device for device in _all() if device["entity_id"] == entity_id)


def test_what_is_offered_is_what_voice_has_less_what_an_owner_hid_from_voice():
    ids = [device["entity_id"] for device in offered(_all())]
    assert ids == [
        "light.den", "switch.den_fan", "cover.den_shade", "cover.gate", "cover.garage", "climate.den",
        "sensor.den_temp", "binary_sensor.den_motion",
    ]
    # A lock, a door that is no gate or garage door, and a sensor no assistant has a kind for are not.
    hidden = [device["entity_id"] for device in offered(_all(), ["light.den", "sensor.den_temp"])]
    assert "light.den" not in hidden and "sensor.den_temp" not in hidden and "switch.den_fan" in hidden


def test_each_device_is_described_in_one_plain_shape():
    assert described(_one("light.den")) == {
        "id": "light.den", "name": "Den lights", "room": "Den", "kind": "light", "dims": True,
    }
    assert described(_one("cover.den_shade"))["position"] is True
    assert kind_of(_one("cover.gate")) == "gate" and kind_of(_one("cover.garage")) == "garage"
    thermostat = described(_one("climate.den"))
    assert thermostat["modes"] == ["off", "heat", "cool", "heat_cool"]
    assert (thermostat["unit"], thermostat["low"], thermostat["high"]) == ("F", 50, 90)
    assert thermostat["single"] is True and thermostat["range"] is True
    assert described(_one("sensor.den_temp"))["unit"] == "F"
    assert described(_one("binary_sensor.den_motion"))["kind"] == "motion"


def test_how_each_device_stands():
    light = _one("light.den")
    assert stands(light, "on", {"brightness": 128}) == {"online": True, "on": True, "brightness": 50}
    assert stands(light, "off", {}) == {"online": True, "on": False, "brightness": 0}
    assert stands(light, "unavailable", {}) == {"online": False}
    assert stands(_one("cover.den_shade"), "opening", {"current_position": 40}) == {
        "online": True, "position": 40, "moving": "opening",
    }
    assert stands(_one("cover.gate"), "closed", {}) == {"online": True, "open": False, "moving": None}
    thermostat = stands(
        _one("climate.den"), "heat", {"hvac_action": "heating", "current_temperature": 68, "temperature": 71}
    )
    assert thermostat == {"online": True, "mode": "heat", "doing": "heating", "temperature": 68, "target": 71}
    assert stands(_one("sensor.den_temp"), "70.5", {}) == {"online": True, "reading": 70.5}
    assert stands(_one("sensor.den_temp"), "unknown", {}) == {"online": False}
    assert stands(_one("binary_sensor.den_motion"), "on", {}) == {"online": True, "detected": True}


def test_a_command_becomes_the_setting_the_app_would_make():
    light, switch = _one("light.den"), _one("switch.den_fan")
    assert asked(light, {"do": "on"}) == {"state": "on", "brightness_pct": 100}
    assert asked(light, {"do": "off"}) == {"state": "off"}
    assert asked(light, {"do": "brightness", "value": 40}) == {"state": "on", "brightness_pct": 40}
    assert asked(light, {"do": "brightness", "value": 0}) == {"state": "off"}
    assert asked(switch, {"do": "on"}) == {"state": "on"}
    assert asked(switch, {"do": "brightness", "value": 40}) is None
    shade = _one("cover.den_shade")
    assert asked(shade, {"do": "open"}) == {"state": "open"}
    assert asked(shade, {"do": "position", "value": 30}) == {"position": 30}
    assert asked({**shade, "position": False}, {"do": "position", "value": 30}) == {"state": "closed"}
    # A gate and a garage door are closed for the asking (Nosson: "yes garage doors as well"),
    # and a gate is opened only once the house has checked the home's PIN.
    assert asked(_one("cover.gate"), {"do": "open"}) is None
    assert asked(_one("cover.gate"), {"do": "open"}, None, True) == {"state": "open"}
    # A garage door is never opened by voice (Nosson: "Open gate only").
    assert asked(_one("cover.garage"), {"do": "open"}, None, True) is None
    assert asked(_one("cover.garage"), {"do": "close"}) == {"state": "closed"}
    assert opening(_one("cover.gate"), {"do": "open"}) and not opening(_one("cover.gate"), {"do": "close"})
    assert not opening(_one("cover.den_shade"), {"do": "open"})
    assert may_open_with_pin("google", _one("cover.gate")) and not may_open_with_pin("alexa", _one("cover.gate"))
    assert not may_open_with_pin("google", _one("cover.garage"))
    # On Alexa a gate's opening is guarded by Amazon's own voice code; a garage door is never opened.
    assert amazon_guards("alexa", _one("cover.gate")) and not amazon_guards("google", _one("cover.gate"))
    assert not amazon_guards("alexa", _one("cover.garage"))
    assert described(_one("cover.gate"))["guarded"] is True and "guarded" not in described(_one("light.den"))
    assert clean_pin(" 4821 ") == "4821" and clean_pin(4821) == "4821"
    assert clean_pin("123") is None and clean_pin("123456789") is None and clean_pin("12a4") is None
    # A sensor is set to nothing, and what is not known is not done.
    assert asked(_one("sensor.den_temp"), {"do": "on"}) is None
    assert asked(light, {"do": "unlock"}) is None


def test_a_thermostat_is_given_a_mode_a_temperature_or_a_range_in_its_own_unit():
    thermostat = _one("climate.den")
    made = asked(thermostat, {"do": "temperature", "value": 72})
    assert [c["data"] for c in made["set"]] == [{"temperature": 72}]
    # Past its limits it is set to the nearest.
    assert asked(thermostat, {"do": "temperature", "value": 120})["set"][0]["data"] == {"temperature": 90}
    both = asked(thermostat, {"do": "mode", "value": "heat", "temperature": 70})
    assert [c["key"] for c in both["set"]] == ["hvac_mode", "temperature"]
    assert asked(thermostat, {"do": "mode", "value": "dry"}) is None
    ranged = asked(thermostat, {"do": "range", "low": 68}, {"target_temp_low": 66, "target_temp_high": 76})
    assert ranged["set"][0]["data"] == {"target_temp_low": 68, "target_temp_high": 76}


def test_only_google_and_alexa_are_assistants_of_ours():
    assert clean_service("google") == "google" and clean_service("alexa") == "alexa"
    assert clean_service("siri") is None and clean_service(None) is None


def test_what_is_not_a_device_is_offered_as_a_scene():
    from engine.assistants import SCENES, scene_asked, scenes
    from engine.voice import DOES

    offered_scenes = {scene["id"]: scene for scene in scenes(climate=False)}
    assert set(offered_scenes) == {"ryton:all_off", "ryton:lights_off", "ryton:shades_closed"}
    assert offered_scenes["ryton:all_off"] == {
        "id": "ryton:all_off", "name": "All off", "room": "", "kind": "scene", "reversible": True,
    }
    # Warmer mornings only in a home that runs climate.
    assert "ryton:warmer_mornings" in {scene["id"] for scene in scenes(climate=True)}
    assert scene_asked("ryton:lights_off", {"do": "activate"}) == ("all_off", {"only": "lights"})
    assert scene_asked("ryton:lights_off", {"do": "deactivate"}) == ("cancel_all_off", {"only": "lights"})
    assert scene_asked("ryton:warmer_mornings", {"do": "deactivate"}) == ("wake_up", {"off": True})
    assert scene_asked("ryton:all_off", {"do": "on"}) is None
    assert scene_asked("ryton:vacation", {"do": "activate"}) is None
    # Every scene is one of the house's spoken requests.
    assert all(scene[which][0] in DOES for scene in SCENES.values() for which in ("on", "off") if which in scene)


def test_what_the_house_tells_the_server_is_signed_with_the_links_own_key():
    import hashlib
    import hmac
    import json

    from engine import assistants as engine

    text = engine.report_text("house-one", "google", 1798106400000, ids=["light.den", "cover.den"])
    assert json.loads(text) == {"house_id": "house-one", "service": "google", "at": 1798106400000, "ids": ["light.den", "cover.den"]}
    assert engine.signature("the-links-own-key", text) == hmac.new(b"the-links-own-key", text.encode(), hashlib.sha256).hexdigest()
    assert engine.signature("another-key", text) != engine.signature("the-links-own-key", text)
    # That the list changed says nothing of which devices.
    assert json.loads(engine.report_text("house-one", "alexa", 5, listed=True)) == {"house_id": "house-one", "service": "alexa", "at": 5, "list": True}
    # No more than two hundred devices in one message.
    assert len(json.loads(engine.report_text("h", "google", 5, ids=[f"light.{n}" for n in range(500)]))["ids"]) == 200
    # The list's mark changes with a name, and not with the order of a device's own fields.
    one = [{"id": "light.den", "name": "Den", "kind": "light"}]
    assert engine.list_mark(one) == engine.list_mark([{"kind": "light", "name": "Den", "id": "light.den"}])
    assert engine.list_mark(one) != engine.list_mark([{"id": "light.den", "name": "Den lights", "kind": "light"}])
