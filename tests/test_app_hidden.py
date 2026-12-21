"""What is hidden from the app's lists, and for whom (Nosson, 14 December 2026). No Home Assistant needed."""

from engine.app_hidden import by_owner, clean, is_hidden, put, without_person


def test_nothing_is_hidden_in_the_app_until_someone_hides_it_there():
    assert is_hidden(None, "light.den") is False
    assert is_hidden(None, "light.den", "member") is False


def test_an_owner_hides_for_everyone_and_anyone_else_for_themselves():
    kept = put(None, "light.den", True)
    assert is_hidden(kept, "light.den") is True
    assert is_hidden(kept, "light.den", "member") is True
    # A member hides another: only for them.
    kept = put(kept, "sensor.noise", True, "member")
    assert is_hidden(kept, "sensor.noise", "member") is True
    assert is_hidden(kept, "sensor.noise", "other") is False
    assert is_hidden(kept, "sensor.noise") is False
    # What the owner hid stays hidden for a member, whatever their own choice (21 December 2026).
    assert by_owner(kept, "light.den") is True
    assert by_owner(kept, "sensor.noise") is False
    kept = put(kept, "light.den", False, "member")
    assert is_hidden(kept, "light.den", "member") is True
    assert is_hidden(kept, "light.den", "other") is True
    # The owner brings it back: for everyone who did not hide it themselves.
    kept = put(kept, "light.den", False)
    assert is_hidden(kept, "light.den", "other") is False


def test_the_homes_choice_clears_a_persons_same_one_and_a_removed_person_is_dropped():
    kept = put(None, "sensor.noise", True, "member")
    kept = put(kept, "sensor.noise", True)
    assert clean(kept) == {"house": {"sensor.noise": True}, "people": {}}
    kept = put(kept, "light.den", True, "member")
    assert without_person(kept, "member")["people"] == {}


def test_what_was_first_kept_as_a_list_is_the_homes():
    assert clean(["light.den", 7]) == {"house": {"light.den": True}, "people": {}}
    assert clean("nonsense") == {"house": {}, "people": {}}
