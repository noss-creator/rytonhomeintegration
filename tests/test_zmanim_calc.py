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


def test_tzeis_goes_by_the_opinion_chosen():
    day = date(2026, 12, 20)
    usual = zmanim_of(day, JERUSALEM)
    # MyZmanim's "36 minutes as degrees", 8.5 degrees, was 5:18:41 PM that day.
    stars = zmanim_of(day, Place(31.79, 35.22, "Asia/Jerusalem", None, ("degrees", 8.5)))
    theirs = datetime(2026, 12, 20, 17, 18, 41, tzinfo=TZ)
    assert abs(stars["tzeis"] - theirs) <= timedelta(seconds=30)
    fixed = zmanim_of(day, Place(31.79, 35.22, "Asia/Jerusalem", None, ("minutes", 72)))
    assert fixed["tzeis"] - fixed["shkia"] == timedelta(minutes=72)
    assert usual["shkia"] < usual["tzeis"] < stars["tzeis"] < fixed["tzeis"]
    # Nothing else moves.
    assert {k: v for k, v in stars.items() if k != "tzeis"} == {k: v for k, v in usual.items() if k != "tzeis"}
    where = {"latitude": 31.79, "longitude": 35.22, "time_zone": "Asia/Jerusalem", "elevation": 0}
    assert place_from({"zmanim": {"exact": True, "tzeis": {"kind": "degrees", "degrees": 8.5}}}, where).tzeis == ("degrees", 8.5)
    assert place_from({"zmanim": {"exact": True, "tzeis": {"kind": "degrees", "degrees": "x"}}}, where).tzeis == ("zmaniyos", 18.0)


def test_only_a_house_that_asks_gets_them():
    where = {"latitude": 31.79, "longitude": 35.22, "time_zone": "Asia/Jerusalem", "elevation": 790}
    assert place_from({}, where) is None
    assert place_from({"zmanim": {"exact": False}}, where) is None
    assert place_from({"zmanim": {"exact": True}}, where) == JERUSALEM
    assert place_from({"zmanim": {"exact": True, "elevation": True}}, where).elevation == 790


def test_elevation_for_shkia_only_moves_shkia_and_nothing_else():
    day = date(2026, 12, 23)
    level = zmanim_of(day, Place(31.803887, 35.230053, "Asia/Jerusalem"))
    high = zmanim_of(day, Place(31.803887, 35.230053, "Asia/Jerusalem", 765))
    only = zmanim_of(day, Place(31.803887, 35.230053, "Asia/Jerusalem", 765, shkia_only=True))
    assert only["shkia"] == high["shkia"]
    # MyZmanim had shkia at 4:44 PM in Jerusalem that day, and everything else as the level horizon's.
    assert only["shkia"].strftime("%H:%M") == "16:44"
    assert {k: v for k, v in only.items() if k != "shkia"} == {k: v for k, v in level.items() if k != "shkia"}
    where = {"latitude": 31.79, "longitude": 35.22, "time_zone": "Asia/Jerusalem", "elevation": 790}
    place = place_from({"zmanim": {"exact": True, "elevation": "shkia"}}, where)
    assert place.elevation == 790 and place.shkia_only
    assert not place_from({"zmanim": {"exact": True, "elevation": True}}, where).shkia_only


def test_candle_lighting_follows_a_shkia_counted_with_elevation():
    day = date(2026, 12, 25)
    shkia = datetime(2026, 12, 25, 16, 41, tzinfo=TZ)
    read = {(day, "shkia"): shkia, (day, "candle_lighting"): shkia - timedelta(minutes=40)}
    level = exact(read, Place(31.79, 35.22, "Asia/Jerusalem"))
    only = exact(read, Place(31.79, 35.22, "Asia/Jerusalem", 790, shkia_only=True))
    moved = only[(day, "shkia")] - level[(day, "shkia")]
    assert timedelta(minutes=3) < moved < timedelta(minutes=6)
    assert only[(day, "candle_lighting")] - level[(day, "candle_lighting")] == moved
