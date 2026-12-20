"""The house's own zmanim, against MyZmanim's for Jerusalem."""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from engine.zmanim_calc import Place, exact, place_from, zmanim_of

TZ = ZoneInfo("Asia/Jerusalem")
JERUSALEM = Place(31.79, 35.22, "Asia/Jerusalem")

# Read from myzmanim.com for Jerusalem on 20 December 2026 (its "level region" sunrise and sunset).
MYZMANIM = {
    "alos": "05:16:31",
    "netz": "06:34:38",
    "sof_zman_shema_mga": "08:26:35",
    "sof_zman_shema_gra": "09:05:38",
    "sof_zman_tefilla_gra": "09:55:58",
    "chatzos": "11:36:39",
    "plag": "15:35:44",
    "shkia": "16:38:40",
}


def test_each_zman_is_within_half_a_minute_of_myzmanim():
    ours = zmanim_of(date(2026, 12, 20), JERUSALEM)
    for key, at in MYZMANIM.items():
        theirs = datetime.fromisoformat(f"2026-12-20T{at}").replace(tzinfo=TZ)
        assert abs(ours[key] - theirs) <= timedelta(seconds=30), (key, ours[key], theirs)


def test_elevation_moves_only_sunrise_and_sunset_and_what_is_counted_from_them():
    level = zmanim_of(date(2026, 12, 20), JERUSALEM)
    high = zmanim_of(date(2026, 12, 20), Place(31.79, 35.22, "Asia/Jerusalem", 790))
    assert high["netz"] < level["netz"] and high["shkia"] > level["shkia"]
    assert high["alos"] == level["alos"]
    assert high["sof_zman_shema_mga"] == level["sof_zman_shema_mga"]


def test_they_come_in_the_order_of_the_day():
    ours = zmanim_of(date(2027, 6, 21), JERUSALEM)
    order = ["alos", "netz", "sof_zman_shema_mga", "sof_zman_shema_gra", "sof_zman_tefilla_gra",
             "chatzos", "mincha_gedola", "mincha_ketana", "plag", "shkia", "tzeis"]
    times = [ours[key] for key in order]
    assert times == sorted(times)


def test_candle_lighting_and_havdalah_keep_their_minutes_from_sunset():
    day = date(2026, 12, 25)
    shkia = datetime(2026, 12, 25, 16, 41, tzinfo=TZ)
    read = {
        (day, "shkia"): shkia,
        (day, "candle_lighting"): shkia - timedelta(minutes=40),
        (day, "netz"): datetime(2026, 12, 25, 6, 35, tzinfo=TZ),
    }
    out = exact(read, JERUSALEM)
    assert set(out) == set(read)
    assert out[(day, "shkia")] - out[(day, "candle_lighting")] == timedelta(minutes=40)
    assert out[(day, "shkia")].second != 0 or out[(day, "netz")].second != 0
    assert abs(out[(day, "shkia")] - shkia) < timedelta(minutes=6)


def test_only_a_house_that_asks_gets_them():
    where = {"latitude": 31.79, "longitude": 35.22, "time_zone": "Asia/Jerusalem", "elevation": 790}
    assert place_from({}, where) is None
    assert place_from({"zmanim": {"exact": False}}, where) is None
    assert place_from({"zmanim": {"exact": True}}, where) == JERUSALEM
    assert place_from({"zmanim": {"exact": True, "elevation": True}}, where).elevation == 790
