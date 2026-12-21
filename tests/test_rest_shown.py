"""A zman is shown rounded the stricter way (Nosson, 21 December 2026)."""

from datetime import datetime

from engine.rest import shown


def at(clock: str) -> datetime:
    return datetime.fromisoformat(f"2026-12-25T{clock}")


def test_what_brings_shabbos_in_or_ends_a_time_is_the_minute_before():
    for key in ("candle_lighting", "shkia", "chatzos", "sof_zman_shema_gra", "sof_zman_tefilla_mga"):
        assert shown(key, at("16:38:59")) == "16:38"
        assert shown(key, at("16:38:00")) == "16:38"


def test_every_other_zman_is_the_minute_after():
    for key in ("havdalah", "tzeis", "alos", "mincha_gedola", "mincha_ketana", "plag"):
        assert shown(key, at("16:38:01")) == "16:39"
        assert shown(key, at("16:38:00")) == "16:38"
    assert shown("tzeis", at("23:59:30")) == "00:00"


def test_netz_is_to_the_second():
    assert shown("netz", at("06:34:12")) == "06:34:12"
    assert shown("netz", at("06:34:00")) == "06:34"
