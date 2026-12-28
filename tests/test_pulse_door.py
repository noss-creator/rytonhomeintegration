"""A gate or garage door with one button: a pulse (Nosson, 28 December 2026)."""

import asyncio

from engine.pulse_door import (
    CLOSED,
    OPEN,
    STOP,
    pulse_doors,
    run_door,
)


class Door:
    """A made-up door. ``answers`` is what each pulse does to its state, in turn."""

    def __init__(self, state, answers=(), later=None):
        self.state = state
        self.answers = list(answers)
        self.sent = []
        self.waited = 0.0
        # (after so many seconds waited, the state it then reports)
        self.later = list(later or [])

    def read(self):
        return self.state

    async def send(self, what):
        self.sent.append(what)
        if self.answers:
            answer = self.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            if answer is not None:
                self.state = answer

    async def sleep(self, seconds):
        self.waited += seconds
        while self.later and self.later[0][0] <= self.waited:
            self.state = self.later.pop(0)[1]

    def run(self, want):
        return asyncio.run(run_door(want, self.read, self.send, self.sleep, 20, 25))


def test_the_setting_is_read_and_a_bad_entry_left_out():
    assert pulse_doors(
        {
            "pulse_doors": {
                "cover.garage": {"open_seconds": 20, "close_seconds": 25},
                "light.den": {"open_seconds": 20, "close_seconds": 25},
                "cover.gate": {"open_seconds": 0, "close_seconds": 25},
                "cover.other": {"open_seconds": True, "close_seconds": 25},
                "cover.half": {"open_seconds": 20},
            }
        }
    ) == {"cover.garage": (20.0, 25.0)}
    assert pulse_doors({}) == {} and pulse_doors(None) == {}


def test_a_door_already_there_is_sent_nothing():
    door = Door("closed")
    outcome = door.run(CLOSED)
    assert outcome.reason is None and door.sent == [] and not outcome.moving


def test_one_pulse_and_done_once_it_reports_moving():
    door = Door("closed", ["opening"])
    outcome = door.run(OPEN)
    assert outcome.reason is None and outcome.moving and door.sent == [OPEN]
    assert door.waited == 0


def test_a_door_that_turns_back_has_still_taken_the_command():
    # Asked to close, something is in its way and it reports opening.
    door = Door("open", ["opening"])
    outcome = door.run(CLOSED)
    assert outcome.reason is None and door.sent == [CLOSED]


def test_no_movement_reported_but_arrived_is_done():
    door = Door("closed", [None], later=[(10, "open")])
    outcome = door.run(OPEN)
    assert outcome.reason is None and not outcome.moving and door.sent == [OPEN]


def test_it_is_tried_again_only_after_the_travel_time_and_5_seconds():
    door = Door("closed", [None, "opening"])
    outcome = door.run(OPEN)
    assert outcome.reason is None and door.sent == [OPEN, OPEN]
    assert door.waited == 25  # 20 to open and 5 more, once


def test_three_tries_in_all_and_then_it_is_said():
    door = Door("open", [None, None, None, None])
    outcome = door.run(CLOSED)
    assert door.sent == [CLOSED] * 3 and outcome.sent == 3
    assert "did not move" in outcome.reason
    assert door.waited == 90  # 25 to close and 5 more, three times


def test_a_door_on_its_way_there_is_sent_nothing():
    door = Door("closing")
    outcome = door.run(CLOSED)
    assert outcome.reason is None and outcome.moving and door.sent == []


def test_a_door_moving_the_other_way_is_waited_for_and_then_pulsed_once():
    door = Door("opening", ["closing"], later=[(8, "open")])
    outcome = door.run(CLOSED)
    assert outcome.reason is None and door.sent == [CLOSED] and door.waited == 8


def test_a_door_that_never_stops_moving_the_other_way_is_left():
    door = Door("opening")
    outcome = door.run(CLOSED)
    assert door.sent == [] and "still opening" in outcome.reason


def test_stop_is_one_pulse_to_a_moving_door():
    door = Door("closing", ["opening"])
    outcome = door.run(STOP)
    assert outcome.reason is None and door.sent == [STOP]


def test_stop_is_sent_again_only_where_nothing_changed():
    door = Door("opening", [None, "open"])
    outcome = door.run(STOP)
    assert outcome.reason is None and door.sent == [STOP, STOP] and door.waited == 5


def test_stop_to_a_door_that_is_not_moving_sends_nothing():
    door = Door("open")
    assert door.run(STOP).reason is None and door.sent == []


def test_a_door_that_is_not_answering_is_sent_nothing():
    door = Door("unavailable")
    outcome = door.run(OPEN)
    assert door.sent == [] and "not answering" in outcome.reason


def test_a_pulse_that_could_not_be_sent_is_tried_again():
    door = Door("closed", [RuntimeError("no"), "opening"])
    outcome = door.run(OPEN)
    assert outcome.reason is None and outcome.sent == 1 and len(door.sent) == 2
