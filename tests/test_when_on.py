"""A light changed only if it is on: dimmed, or brought back up.

The house looks at the light when the automation runs. One that is off,
or already at or past the level, is left alone. Runs without Home Assistant.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.actions import latest_state, plan_steps
from engine.describe import describe_by_room
from engine.runner import carry_out
from engine.scenes import schedule_scenes
from engine.time_resolver import ScheduleError

LOWER = {"when_on": "lower", "brightness_pct": 60}
RAISE = {"when_on": "raise", "brightness_pct": 100}


def level(pct):
    return round(pct * 255 / 100)


class House:
    """A pretend Home Assistant whose lights have a brightness."""

    def __init__(self, lights, ignores=None, switched_off_after_send=()):
        # entity -> brightness percent, None for off, "plain" for on with no brightness
        self.lights = dict(lights)
        self.ignores = dict(ignores or {})
        self.switched_off_after_send = set(switched_off_after_send)
        self.sent = []

    async def send(self, call):
        self.sent.append((call.entity_id, call.service, dict(call.data)))
        if self.ignores.get(call.entity_id, 0) > 0:
            self.ignores[call.entity_id] -= 1
            if call.entity_id in self.switched_off_after_send:
                self.lights[call.entity_id] = None
            return
        if call.service == "turn_off":
            self.lights[call.entity_id] = None
        elif "brightness_pct" in call.data:
            self.lights[call.entity_id] = call.data["brightness_pct"]
        elif self.lights.get(call.entity_id) is None:
            self.lights[call.entity_id] = 100

    def get_state(self, entity_id):
        if entity_id not in self.lights:
            return None
        now = self.lights[entity_id]
        if now is None:
            return "off", {}
        if now == "plain":
            return "on", {}
        return "on", {"brightness": level(now)}

    async def sleep(self, seconds):
        pass

    def run(self, entities, **kwargs):
        steps = plan_steps({"den": {"entities": entities}}, **kwargs)
        return asyncio.run(carry_out(steps, self.send, self.get_state, self.sleep))


def test_a_light_that_is_on_and_brighter_is_dimmed():
    house = House({"light.a": 100})
    assert house.run({"light.a": LOWER}) == []
    assert house.sent == [("light.a", "turn_on", {"brightness_pct": 60})]
    assert house.lights["light.a"] == 60


def test_a_light_that_is_off_stays_off():
    house = House({"light.a": None})
    assert house.run({"light.a": LOWER}) == []
    assert house.sent == []
    assert house.lights["light.a"] is None


def test_a_light_already_dimmer_is_left_alone():
    house = House({"light.a": 30, "light.b": 60})
    assert house.run({"light.a": LOWER, "light.b": LOWER}) == []
    assert house.sent == []
    assert house.lights == {"light.a": 30, "light.b": 60}


def test_a_light_with_no_brightness_is_left_alone():
    house = House({"light.a": "plain"})
    assert house.run({"light.a": LOWER}) == []
    assert house.sent == []


def test_a_light_that_is_on_is_brought_back_up():
    house = House({"light.a": 60, "light.b": None, "light.c": 100})
    assert house.run({"light.a": RAISE, "light.b": RAISE, "light.c": RAISE}) == []
    assert house.sent == [("light.a", "turn_on", {"brightness_pct": 100})]
    assert house.lights == {"light.a": 100, "light.b": None, "light.c": 100}


def test_each_light_goes_by_its_own_level():
    house = House({"light.a": 60, "light.b": 20})
    house.run(
        {
            "light.a": {"when_on": "raise", "brightness_pct": 40},
            "light.b": {"when_on": "raise", "brightness_pct": 40},
        }
    )
    # The first is already brighter than 40%, the second is raised to it.
    assert house.lights == {"light.a": 60, "light.b": 40}


def test_it_fades_by_the_rooms_fade_or_its_own():
    house = House({"light.a": 100, "light.b": 100})
    steps = plan_steps(
        {
            "den": {
                "fade_seconds": 30,
                "entities": {"light.a": LOWER, "light.b": {**LOWER, "fade_seconds": 5}},
            }
        }
    )
    asyncio.run(carry_out(steps, house.send, house.get_state, house.sleep))
    assert house.sent == [
        ("light.a", "turn_on", {"brightness_pct": 60, "transition": 30}),
        ("light.b", "turn_on", {"brightness_pct": 60, "transition": 5}),
    ]


def test_a_light_that_did_not_take_it_is_sent_again_and_reported():
    house = House({"light.a": 100}, ignores={"light.a": 1})
    assert house.run({"light.a": LOWER}) == []
    assert len(house.sent) == 2

    house = House({"light.a": 100}, ignores={"light.a": 9})
    failures = house.run({"light.a": LOWER})
    assert [failure.call.entity_id for failure in failures] == ["light.a"]
    assert "brightness" in failures[0].reason


def test_a_light_switched_off_meanwhile_is_not_switched_back_on():
    house = House(
        {"light.a": 100}, ignores={"light.a": 1}, switched_off_after_send={"light.a"}
    )
    assert house.run({"light.a": LOWER}) == []
    assert len(house.sent) == 1
    assert house.lights["light.a"] is None


def test_an_entity_home_assistant_does_not_have_is_reported():
    house = House({})
    failures = house.run({"light.gone": LOWER})
    assert [failure.reason for failure in failures] == ["Home Assistant has no such entity"]
    assert house.sent == []


@pytest.mark.parametrize(
    "entity_id, action",
    [
        ("switch.a", LOWER),
        ("fan.a", LOWER),
        ("light.a", {"when_on": "lower"}),
        ("light.a", {"when_on": "sideways", "brightness_pct": 60}),
        ("light.a", {"when_on": "lower", "brightness_pct": 0}),
        ("light.a", {"when_on": "lower", "brightness_pct": 101}),
        ("light.a", {"when_on": "lower", "brightness_pct": "60"}),
        ("light.a", {"when_on": "lower", "brightness_pct": True}),
        ("light.a", {**LOWER, "state": "on"}),
        ("light.a", {**LOWER, "set": [{"service": "turn_on", "data": {"effect": "x"}}]}),
    ],
)
def test_what_is_not_understood_is_refused(entity_id, action):
    with pytest.raises(ScheduleError):
        plan_steps({"den": {"entities": {entity_id: action}}})


def test_a_scene_cannot_hold_it():
    schedule = {
        "scenes": [
            {"id": "ryton_den", "name": "Den", "room": "den", "entities": {"light.a": LOWER}}
        ]
    }
    with pytest.raises(ScheduleError, match="only if it is on"):
        schedule_scenes(schedule)


def test_it_is_said_in_words():
    rooms = {"den": {"entities": {"light.a": LOWER, "light.b": RAISE}}}
    assert describe_by_room(rooms, {}, lambda entity: entity) == [
        ("den", "light.a dims to 60% if on, light.b brightens to 100% if on")
    ]


# --- catching up after a restart, and coming out of away mode --------------


def missed(*actions):
    return latest_state([{"den": {"entities": {"light.a": action}}} for action in actions])


def left(*actions):
    return missed(*actions)["den"]["entities"]["light.a"]


def test_after_a_light_was_switched_on_it_is_on_at_the_level_the_two_come_to():
    assert left({"state": "on", "brightness_pct": 100}, LOWER) == {
        "state": "on", "brightness_pct": 60,
    }
    assert left({"state": "on", "brightness_pct": 40}, LOWER) == {
        "state": "on", "brightness_pct": 40,
    }
    assert left({"state": "on", "brightness_pct": 60}, RAISE) == {
        "state": "on", "brightness_pct": 100,
    }


def test_after_a_light_was_switched_off_it_is_off():
    assert left({"state": "off"}, LOWER) == {"state": "off"}
    assert left({"state": "off"}, RAISE) == {"state": "off"}


def test_dimmed_and_then_brought_back_is_as_it_was():
    assert left({"state": "on", "brightness_pct": 80}, LOWER, {"when_on": "raise", "brightness_pct": 80}) == {
        "state": "on", "brightness_pct": 80,
    }


def test_with_nothing_before_it_the_light_is_still_changed_only_if_on():
    assert left(LOWER) == LOWER
    assert left(LOWER, {"when_on": "lower", "brightness_pct": 80}) == LOWER
    assert left(LOWER, RAISE) == RAISE
    house = House({"light.a": None})
    steps = plan_steps(missed(LOWER), merged=True)
    asyncio.run(carry_out(steps, house.send, house.get_state, house.sleep))
    assert house.sent == []


def test_a_light_switched_on_with_no_level_is_left_on_as_it_is():
    assert left({"state": "on"}, LOWER) == {"state": "on"}


def test_a_cycle_before_it_stands():
    cycle = {"cycle": {"on_minutes": 5, "off_minutes": 5, "for_minutes": 60}}
    assert left(cycle, LOWER) == cycle


def test_a_later_automation_that_sets_the_light_decides():
    assert left(LOWER, {"state": "on", "brightness_pct": 90}) == {
        "state": "on", "brightness_pct": 90,
    }
