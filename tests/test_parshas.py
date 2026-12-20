"""The parsha of each Shabbos, for showing in the app."""

from datetime import date

import pytest

pytest.importorskip("hdate")

from engine.parshas import parshas  # noqa: E402


def test_each_shabbos_has_its_parsha_and_yom_tov_has_none():
    # Asked on a Sunday, the first is that week's Shabbos.
    found = parshas(date(2026, 12, 20), 60, diaspora=True)
    assert found["2026-12-26"] == "Vayechi"
    assert found["2027-01-02"] == "Shemos"
    assert all(date.fromisoformat(day).weekday() == 5 for day in found)
    # Shabbos Chol Hamoed Pesach has none.
    assert "2027-04-24" not in found
    # A Shabbos itself is the first.
    assert next(iter(parshas(date(2026, 12, 26), 1, diaspora=True))) == "2026-12-26"


def test_israel_and_the_diaspora_part_after_a_yom_tov_on_shabbos():
    # 8th day of Pesach 2027 is not a Shabbos; Shavuos 2026 second day was: 23 May 2026.
    abroad = parshas(date(2026, 5, 23), 1, diaspora=True)
    israel = parshas(date(2026, 5, 23), 1, diaspora=False)
    assert abroad == {} and israel == {"2026-05-23": "Naso"}
