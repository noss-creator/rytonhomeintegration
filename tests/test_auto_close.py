"""Covers that close by themselves: reading the house setting."""

from engine.auto_close import auto_close


def test_each_cover_with_its_wait():
    settings = {"auto_close": {"cover.gate": 30, "cover.garage_door": 90.5}}
    assert auto_close(settings) == {"cover.gate": 30.0, "cover.garage_door": 90.5}


def test_with_no_setting_nothing_closes_by_itself():
    assert auto_close({}) == {}
    assert auto_close(None) == {}
    assert auto_close({"auto_close": None}) == {}
    assert auto_close({"auto_close": ["cover.gate"]}) == {}


def test_what_is_not_understood_is_left_out():
    settings = {
        "auto_close": {
            "cover.gate": 30,
            "light.kitchen": 30,
            "cover.zero": 0,
            "cover.too_long": 3601,
            "cover.text": "30",
            "cover.flag": True,
        }
    }
    assert auto_close(settings) == {"cover.gate": 30.0}
