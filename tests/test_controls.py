"""Settings of every kind of entity, and running a ``set`` command."""

import pytest

from engine.actions import plan_steps
from engine.controls import (
    controls_for,
    describe_commands,
    discovered_controls,
    is_met,
)
from engine.scenes import describe_action
from engine.sync_logic import build_inventory
from engine.time_resolver import ScheduleError


def by_key(controls):
    return {control["key"]: control for control in controls}


def labels(control):
    return [option["label"] for option in control["options"]]


def test_a_sensor_has_nothing_to_set():
    assert controls_for("sensor.odd_co2", {"unit_of_measurement": "ppm"}, 0) == []
    assert controls_for("binary_sensor.odd_door", {}, 0) == []
    assert controls_for("weather.odd", {}, 0, {"get_forecasts": {"target": {}, "fields": {}}}) == []


def test_a_light_keeps_its_own_settings():
    assert controls_for("light.kitchen", {"supported_color_modes": ["brightness"]}, 0) == []
    assert controls_for("switch.plug", {}, 0) == []


def test_an_air_conditioner():
    found = by_key(
        controls_for(
            "climate.odd_air_conditioner",
            {
                "hvac_modes": ["off", "cool", "heat", "fan_only"],
                "min_temp": 61, "max_temp": 86, "temperature_unit": "°F",
            },
            387,
        )
    )
    assert list(found) == ["hvac_mode", "temperature", "temperature_range"]
    assert labels(found["hvac_mode"]) == ["Off", "Cool", "Heat", "Fan only"]
    cool = found["hvac_mode"]["options"][1]
    assert (cool["service"], cool["data"], cool["expect"]) == (
        "set_hvac_mode", {"hvac_mode": "cool"}, {"states": ["cool"]},
    )
    assert found["temperature"]["min"] == 61 and found["temperature"]["unit"] == "°F"


def test_a_lock_with_a_code_is_not_offered():
    assert labels(by_key(controls_for("lock.door", {}, 1))["state"]) == ["Lock", "Unlock", "Open"]
    assert controls_for("lock.door", {"code_format": "number"}, 1) == []


def test_an_alarm_panel_arms_and_disarms_only_without_a_code():
    free = by_key(
        controls_for("alarm_control_panel.odd", {"code_arm_required": False, "code_format": None}, 47)
    )
    assert labels(free["state"]) == ["Arm home", "Arm away", "Arm night", "Arm vacation", "Disarm", "Trigger"]
    assert free["state"]["options"][0]["service"] == "alarm_arm_home"
    coded = by_key(
        controls_for("alarm_control_panel.odd", {"code_arm_required": False, "code_format": "number"}, 3)
    )
    assert labels(coded["state"]) == ["Arm home", "Arm away"]


def test_a_fan_gets_its_speed_beside_on_and_off():
    found = by_key(controls_for("fan.odd", {"percentage_step": 33.333333333333336}, 49))
    assert list(found) == ["percentage"]
    assert found["percentage"]["step"] == 33.33


def test_the_other_kinds_of_the_odd_room():
    assert labels(by_key(controls_for("button.odd_hub_restart", {}, 0))["press"]) == ["Press"]
    speaker = by_key(controls_for("media_player.odd", {"source_list": ["Radio", "AUX"]}, 22973))
    assert {"state", "volume", "muted", "source", "playback"} <= set(speaker)
    assert speaker["volume"]["scale"] == 0.01
    number = by_key(
        controls_for("number.odd", {"min": 10, "max": 600, "step": 10, "unit_of_measurement": "s"}, 0)
    )
    assert number["value"]["expect"] == {"state": True, "tolerance": 5}
    assert labels(by_key(controls_for("siren.odd", {}, 3))["state"]) == ["On", "Off"]
    vacuum = by_key(controls_for("vacuum.odd", {"fan_speed_list": ["Quiet", "Max"]}, 13884))
    assert labels(vacuum["command"]) == [
        "Start cleaning", "Pause", "Stop", "Return to dock", "Clean spot", "Locate",
    ]
    assert labels(vacuum["fan_speed"]) == ["Quiet", "Max"]
    assert labels(by_key(controls_for("valve.odd", {}, 3))["state"]) == ["Open", "Closed"]
    boiler = by_key(
        controls_for(
            "water_heater.odd", {"min_temp": 86, "max_temp": 167, "operation_list": ["off", "eco"]}, 11
        )
    )
    assert list(boiler) == ["operation_mode", "temperature"]
    assert labels(by_key(controls_for("update.odd", {}, 1))["install"]) == ["Install the update"]


GADGET = {"entity": [{"domain": ["gadget"]}]}
SERVICES = {
    "turn_on": {"target": GADGET, "fields": {}},
    "turn_off": {"target": GADGET, "fields": {}},
    "toggle": {"target": GADGET, "fields": {}},
    "set_level": {
        "target": GADGET,
        "fields": {"level": {"required": True, "selector": {"number": {"min": 1, "max": 9, "step": 1}}}},
    },
    "set_program": {
        "target": GADGET,
        "fields": {"program": {"required": True, "selector": {"text": {}}}},
    },
    "set_both": {"target": GADGET, "fields": {"a": {"required": True}, "b": {"required": True}}},
    "needs_feature": {
        "target": {"entity": [{"domain": ["gadget"], "supported_features": [8]}]},
        "fields": {},
    },
    "reload": {"fields": {}},
}


def test_a_kind_never_seen_before_is_read_off_its_services():
    found = by_key(
        controls_for("gadget.new", {"level": 3, "programs": ["eco", "boost"]}, 1, SERVICES)
    )
    assert list(found) == ["command", "set_level", "set_program"]
    assert labels(found["command"]) == ["Turn off", "Turn on"]
    assert found["command"]["options"][1]["expect"] == {"states": ["on"]}
    assert found["set_level"]["min"] == 1 and found["set_level"]["max"] == 9
    # The entity reports its level, so it can be checked; its program it does not.
    assert found["set_level"]["expect"] == {"attribute": "level", "tolerance": 0.5}
    assert labels(found["set_program"]) == ["Eco", "Boost"]
    assert "expect" not in found["set_program"]["options"][0]
    with_feature = discovered_controls("gadget.new", {}, 8, SERVICES)
    assert "Needs feature" in labels(with_feature[0])


COOL = {
    "key": "hvac_mode", "service": "set_hvac_mode", "data": {"hvac_mode": "cool"},
    "says": "Mode: Cool", "expect": {"states": ["cool"]},
}
TEMP = {
    "key": "temperature", "service": "set_temperature", "data": {"temperature": 72},
    "says": "Target temperature: 72 °F",
    "expect": {"attribute": "temperature", "value": 72, "tolerance": 0.5},
}


def calls(rooms):
    return [call for step in plan_steps(rooms) for call in step.calls]


def test_each_command_is_a_call_in_order():
    got = calls({"odd": {"entities": {"climate.ac": {"set": [COOL, TEMP]}}}})
    assert [(c.domain, c.service, dict(c.data)) for c in got] == [
        ("climate", "set_hvac_mode", {"hvac_mode": "cool"}),
        ("climate", "set_temperature", {"temperature": 72}),
    ]
    assert got[0].expected.is_met("cool", {}) and not got[0].expected.is_met("off", {})
    assert got[1].expected.is_met("cool", {"temperature": 72.4})
    assert not got[1].expected.is_met("cool", {"temperature": 70})
    assert not got[1].expected.is_met("cool", {})


def test_a_command_with_nothing_to_check_is_only_sent():
    got = calls({"odd": {"entities": {"button.restart": {"set": [{"service": "press", "data": {}}]}}}})
    assert got[0].service == "press" and got[0].expected is None


def test_a_fan_is_switched_on_and_then_given_its_speed():
    speed = {"service": "set_percentage", "data": {"percentage": 66}, "says": "Speed: 66 %"}
    got = calls({"odd": {"entities": {"fan.ceiling": {"state": "on", "set": [speed]}}}})
    assert [c.service for c in got] == ["turn_on", "set_percentage"]
    assert describe_action({"state": "on", "set": [speed]}) == "On, Speed: 66 %"


@pytest.mark.parametrize(
    "bad",
    [
        {"set": []},
        {"set": "press"},
        {"set": [{"service": "Bad Service"}]},
        {"set": [{"service": "press", "data": {"entity_id": "lock.other"}}]},
        {"set": [{"service": "press", "data": {"x": {"nested": 1}}}]},
        {"set": [COOL], "cycle": {"on_minutes": 1, "off_minutes": 1, "for_minutes": 5}},
    ],
)
def test_a_set_that_is_not_understood_is_refused(bad):
    with pytest.raises(ScheduleError):
        calls({"odd": {"entities": {"climate.ac": bad}}})


def test_what_is_checked():
    assert is_met({"attribute": "fan_mode", "text": "low"}, "cool", {"fan_mode": "low"})
    assert not is_met({"attribute": "fan_mode", "text": "low"}, "cool", {"fan_mode": "high"})
    assert is_met({"state": True, "value": 60, "tolerance": 5}, "60.0", {})
    assert not is_met({"state": True, "value": 60, "tolerance": 5}, "unavailable", {})
    assert is_met({"attribute": "is_volume_muted", "flag": True}, "on", {"is_volume_muted": True})
    assert not is_met({"attribute": "is_volume_muted", "flag": True}, "on", {"is_volume_muted": False})
    assert is_met({}, "anything", {})


def test_commands_in_words():
    assert describe_commands([COOL, TEMP]) == "Mode: Cool, Target temperature: 72 °F"
    assert describe_commands([{"service": "return_to_base"}]) == "Return to base"
    assert describe_action({"set": [COOL]}) == "Mode: Cool"


def test_the_inventory_holds_what_can_be_set_and_leaves_out_sensors():
    control = {"key": "press", "label": "Button", "type": "choice", "options": []}
    inventory = build_inventory(
        [],
        [{"id": "odd", "name": "Odd", "floor_id": None}],
        [
            {"entity_id": "sensor.odd_co2", "name": "CO2", "area_id": "odd", "controls": []},
            {"entity_id": "button.odd_restart", "name": "Restart", "area_id": "odd", "controls": [control]},
            {"entity_id": "light.odd", "name": "Light", "area_id": "odd", "controls": []},
        ],
    )
    entities = inventory["rooms_with_no_floor"][0]["entities"]
    assert [entity["entity_id"] for entity in entities] == ["button.odd_restart", "light.odd"]
    assert entities[0]["controls"] == [control]
    assert "controls" not in entities[1]


def test_a_press_is_not_done_again_when_the_house_catches_up():
    press = {"service": "press", "data": {}, "once": True}
    rooms = {"odd": {"entities": {"button.restart": {"set": [press]}, "climate.ac": {"set": [COOL]}}}}
    assert [c.service for c in calls(rooms)] == ["press", "set_hvac_mode"]
    caught_up = [c.service for step in plan_steps(rooms, merged=True) for c in step.calls]
    assert caught_up == ["set_hvac_mode"]
    assert by_key(controls_for("button.x", {}, 0))["press"]["options"][0]["once"] is True
    assert "once" not in by_key(controls_for("lock.x", {}, 0))["state"]["options"][0]


def test_a_light_gets_its_colour_white_and_effects():
    bulb = by_key(
        controls_for(
            "light.odd_color_bulb",
            {
                "supported_color_modes": ["color_temp", "rgb"],
                "min_color_temp_kelvin": 2200, "max_color_temp_kelvin": 6500,
                "effect_list": ["Colorloop", "Candle"],
            },
            44,
        )
    )
    assert list(bulb) == ["color", "color_temp", "effect"]
    assert bulb["color"]["type"] == "color" and bulb["color"]["field"] == "rgb_color"
    assert bulb["color"]["group"] == bulb["color_temp"]["group"] == "color"
    assert (bulb["color_temp"]["min"], bulb["color_temp"]["max"]) == (2200, 6500)
    assert labels(bulb["effect"]) == ["Colorloop", "Candle"]
    lamp = by_key(controls_for("light.lamp", {"supported_color_modes": ["color_temp"]}, 40))
    assert list(lamp) == ["color_temp"]
    assert controls_for("light.plain", {"supported_color_modes": ["onoff"]}, 0) == []


def test_a_lights_colour_goes_in_the_call_that_switches_it_on():
    colour = {"key": "color", "service": "turn_on", "data": {"rgb_color": [255, 0, 0]}, "says": "Colour: red"}
    effect = {
        "key": "effect", "service": "turn_on", "data": {"effect": "Candle"}, "says": "Effect: Candle",
        "expect": {"attribute": "effect", "text": "Candle"},
    }
    action = {"state": "on", "brightness_pct": 50, "fade_seconds": 3, "set": [colour, effect]}
    got = calls({"odd": {"entities": {"light.bulb": action}}})
    assert len(got) == 1 and got[0].service == "turn_on"
    assert dict(got[0].data) == {
        "brightness_pct": 50, "transition": 3, "rgb_color": [255, 0, 0], "effect": "Candle",
    }
    assert got[0].expected.is_met("on", {"brightness": 128, "effect": "Candle"})
    assert not got[0].expected.is_met("on", {"brightness": 128, "effect": None})
    assert not got[0].expected.is_met("off", {"brightness": 128, "effect": "Candle"})
    # Two colours are never sent together: the last one wins.
    white = {"service": "turn_on", "data": {"color_temp_kelvin": 3000}}
    both = calls({"odd": {"entities": {"light.bulb": {"state": "on", "set": [colour, white]}}}})
    assert dict(both[0].data) == {"color_temp_kelvin": 3000}
    # With no setting of its own, the light is still switched on by it.
    alone = calls({"odd": {"entities": {"light.bulb": {"set": [white]}}}})
    assert [(c.service, dict(c.data)) for c in alone] == [("turn_on", {"color_temp_kelvin": 3000})]
    assert describe_action(action) == "On, 50%, Colour: red, Effect: Candle"


def test_a_thermostats_low_and_high_are_sent_together():
    found = by_key(
        controls_for(
            "climate.t",
            {"hvac_modes": ["heat_cool"], "min_temp": 45, "max_temp": 86, "swing_horizontal_modes": ["on", "off"]},
            1 | 2 | 512,
        )
    )
    assert list(found) == ["hvac_mode", "temperature", "temperature_range", "swing_horizontal_mode"]
    both = found["temperature_range"]
    assert both["type"] == "range" and both["fields"] == ["target_temp_low", "target_temp_high"]
    assert both["group"] == found["temperature"]["group"] == "temperature"
    command = {
        "service": "set_temperature", "data": {"target_temp_low": 68, "target_temp_high": 74},
        "expect": {"all": [
            {"attribute": "target_temp_low", "value": 68, "tolerance": 0.5},
            {"attribute": "target_temp_high", "value": 74, "tolerance": 0.5},
        ]},
    }
    got = calls({"odd": {"entities": {"climate.t": {"set": [command]}}}})
    assert got[0].expected.is_met("heat_cool", {"target_temp_low": 68, "target_temp_high": 74})
    assert not got[0].expected.is_met("heat_cool", {"target_temp_low": 68, "target_temp_high": 80})


def test_a_vacuum_spot_and_an_alarm_trigger():
    vacuum = by_key(controls_for("vacuum.odd", {}, 13884))
    assert labels(vacuum["command"])[-2:] == ["Clean spot", "Locate"]
    panel = by_key(controls_for("alarm_control_panel.odd", {"code_format": None}, 47))
    trigger = panel["state"]["options"][-1]
    assert trigger["label"] == "Trigger" and trigger["once"] is True
    coded = controls_for("alarm_control_panel.odd", {"code_arm_required": True, "code_format": "number"}, 63)
    assert coded == []


# --- what only the app offers: a lock's or an alarm's choices that need a code ---


def test_a_lock_with_a_code_is_offered_to_the_app_only_with_its_code_marked():
    from engine.controls import app_control, known_controls

    attributes = {"code_format": "number"}
    # Never in a schedule: no code is kept there.
    assert known_controls("lock.front", attributes, 0) == []
    control = app_control("lock.front", attributes, 0)
    assert [(o["label"], o["service"], o["code"]) for o in control["options"]] == [
        ("Lock", "lock", "number"),
        ("Unlock", "unlock", "number"),
    ]
    # A lock with no code has its choices already.
    assert app_control("lock.side", {}, 0) is None
    # Anything but digits is typed as text.
    assert app_control("lock.front", {"code_format": "^\\w+$"}, 0)["options"][0]["code"] == "text"


def test_an_alarm_with_a_code_and_one_with_none():
    from engine.controls import app_control

    with_code = app_control(
        "alarm_control_panel.house", {"code_format": "number", "code_arm_required": True}, 1 | 2
    )
    assert [(o["service"], o.get("code")) for o in with_code["options"]] == [
        ("alarm_arm_home", "number"),
        ("alarm_arm_away", "number"),
        ("alarm_disarm", "number"),
    ]
    # Arming needs no code, disarming does.
    disarm_only = app_control(
        "alarm_control_panel.house", {"code_format": "number", "code_arm_required": False}, 1
    )
    assert [o["service"] for o in disarm_only["options"]] == ["alarm_disarm"]
    # An alarm with no code still says arming needs one: its arming is offered, unmarked.
    no_code = app_control("alarm_control_panel.house", {"code_arm_required": True}, 2)
    assert [(o["service"], "code" in o) for o in no_code["options"]] == [("alarm_arm_away", False)]
    assert app_control("light.den", {"code_format": "number"}, 0) is None
