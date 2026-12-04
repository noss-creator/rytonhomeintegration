"""A room's own time is named by the automation and the room."""

from engine.describe import room_title

NAMES = {"den": "Den", "kids": "Kids' Room"}


def name(room):
    return NAMES.get(room, room)


def test_a_rooms_own_night_and_morning_carry_the_rooms_name():
    assert room_title("night#own:den", "Night, the room's own time", name) == "Night, Den"
    assert room_title("night#own:kids", "Night, child's room", name) == "Night, Kids' Room"
    assert room_title("morning#own:den", "Morning, the room's own time", name) == "Morning, Den"


def test_a_rooms_own_time_on_another_automation_carries_the_rooms_name():
    assert room_title("sunset#room:den", "Sunset", name) == "Sunset, Den"
    assert room_title("erev_shabbos#room:den", None, name) == "Erev shabbos, Den"


def test_a_room_with_no_name_keeps_its_identifier():
    assert room_title("night#own:attic", "Night, the room's own time", name) == "Night, attic"


def test_any_other_automation_keeps_its_name():
    assert room_title("night", "Night", name) == "Night"
    assert room_title("night#simcha", "Night, simcha rooms", name) == "Night, simcha rooms"
