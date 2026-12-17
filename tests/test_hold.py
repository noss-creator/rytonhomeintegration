"""One entity set by the client for a while (a temporary change of kind "hold").

While it lasts, no automation sets that entity. At its end the entity goes
back to what it would have been: where the schedule has it then, or with
nothing there, as it was before; in a room whose scheduling is off, a light
goes off and anything else is left as it is.
"""

from __future__ import annotations

from datetime import date, timedelta

from engine.changes import check_change
from engine.day_list import build_day_list

from .test_day_list import SOURCE, TZ, at, make_schedule

TUESDAY = date(2026, 12, 15)
LAMP = "light.den_lamp"
SHADE = "cover.den_shade"


def schedule_with_den():
    """Morning switches the den's lamp on at 60%; Night switches it off."""
    schedule = make_schedule()
    for automation in schedule["days"]["weekday"]["automations"]:
        if automation["id"] == "morning":
            automation["rooms"]["den"] = {"entities": {LAMP: {"state": "on", "brightness_pct": 60}}}
        if automation["id"] == "night":
            automation["rooms"]["den"] = {"entities": {LAMP: {"state": "off"}}}
    return schedule


def hold(starts, ends, entity=LAMP, before=None, change_id="h1"):
    change = {
        "id": change_id,
        "made_at": starts.isoformat(),
        "kind": "hold",
        "from": starts.date().isoformat(),
        "until": ends.date().isoformat(),
        "days": "all",
        "room": "den",
        "entity": entity,
        "action": {"state": "on", "brightness_pct": 100},
        "starts_at": starts.isoformat(),
        "ends_at": ends.isoformat(),
    }
    if before is not None:
        change["before"] = before
    check_change(change)
    return change


def listed(day, changes, **others):
    return build_day_list(schedule_with_den(), day, SOURCE, TZ, changes=changes, **others)


def den(automation):
    return (automation.rooms.get("den") or {}).get("entities") or {}


def back(day_list):
    return [a for a in day_list.switches if a.part_of == "hold"]


def test_an_automation_while_it_lasts_leaves_the_entity_alone():
    # Set at 22:00 for two hours: Night at 23:00 does not switch the lamp off.
    day_list = listed(TUESDAY, [hold(at(TUESDAY, "22:00"), at(TUESDAY, "00:00", 1))])
    night = next(a for a in day_list.automations if a.id == "night")
    assert LAMP not in den(night)
    # The rest of Night is untouched.
    assert night.rooms["hall"] == {"scene": "scene.weekday"}
    # Morning, before it started, still sets the lamp.
    morning = next(a for a in day_list.automations if a.id == "morning")
    assert den(morning) == {LAMP: {"state": "on", "brightness_pct": 60}}


def test_at_its_end_the_entity_goes_to_where_the_schedule_has_it():
    # Night switched it off at 23:00 while it was held: at midnight it goes off.
    day_list = listed(TUESDAY, [hold(at(TUESDAY, "22:00"), at(TUESDAY, "00:00", 1))])
    [revert] = back(day_list)
    assert revert.time == at(TUESDAY, "00:00", 1)
    assert revert.rooms == {"den": {"entities": {LAMP: {"state": "off"}}}}
    # It runs but is not one of the automations shown.
    assert revert in day_list.moments
    assert revert not in day_list.automations


def test_with_nothing_in_between_it_goes_back_to_the_schedules_earlier_setting():
    # Held from 10:00 to 12:00: the schedule has it on at 60% from Morning.
    day_list = listed(TUESDAY, [hold(at(TUESDAY, "10:00"), at(TUESDAY, "12:00"))])
    [revert] = back(day_list)
    assert revert.rooms == {"den": {"entities": {LAMP: {"state": "on", "brightness_pct": 60}}}}


def test_the_schedule_the_day_before_counts():
    # At 05:00, before Morning, the schedule has it off from last night's Night.
    day_list = listed(TUESDAY, [hold(at(TUESDAY, "05:00"), at(TUESDAY, "06:00"))])
    [revert] = back(day_list)
    assert revert.rooms == {"den": {"entities": {LAMP: {"state": "off"}}}}


def test_an_entity_the_schedule_never_sets_goes_back_to_how_it_was():
    change = hold(at(TUESDAY, "10:00"), at(TUESDAY, "12:00"), entity=SHADE, before={"position": 30})
    [revert] = back(listed(TUESDAY, [change]))
    assert revert.rooms == {"den": {"entities": {SHADE: {"position": 30}}}}


def test_an_entity_with_nothing_to_go_back_to_is_left_as_it_is():
    change = hold(at(TUESDAY, "10:00"), at(TUESDAY, "12:00"), entity=SHADE)
    assert back(listed(TUESDAY, [change])) == []


def test_in_a_room_whose_scheduling_is_off_a_light_goes_off():
    day_list = listed(TUESDAY, [hold(at(TUESDAY, "10:00"), at(TUESDAY, "12:00"))], rooms_off={"den"})
    [revert] = back(day_list)
    assert revert.rooms == {"den": {"entities": {LAMP: {"state": "off"}}}}


def test_in_a_room_whose_scheduling_is_off_anything_else_is_left_as_it_is():
    change = hold(at(TUESDAY, "10:00"), at(TUESDAY, "12:00"), entity=SHADE, before={"position": 30})
    assert back(listed(TUESDAY, [change], rooms_off={"den"})) == []


def test_one_that_runs_past_the_rollover_is_on_both_dates():
    change = hold(at(TUESDAY, "22:00"), at(TUESDAY, "08:00", 1))
    tuesday = listed(TUESDAY, [change])
    wednesday = listed(TUESDAY + timedelta(days=1), [change])
    # Tuesday's Night and Wednesday's Morning both leave the lamp alone.
    assert LAMP not in den(next(a for a in tuesday.automations if a.id == "night"))
    assert LAMP not in den(next(a for a in wednesday.automations if a.id == "morning"))
    # It goes back on Wednesday, to Morning's setting, which it held off.
    assert back(tuesday) == []
    [revert] = back(wednesday)
    assert revert.time == at(TUESDAY, "08:00", 1)
    assert revert.rooms == {"den": {"entities": {LAMP: {"state": "on", "brightness_pct": 60}}}}


def test_one_over_already_changes_nothing():
    change = hold(at(TUESDAY, "10:00", -3), at(TUESDAY, "12:00", -3))
    plain = listed(TUESDAY, [])
    assert listed(TUESDAY, [change]) == plain


def test_settings_that_end_together_go_back_in_one_entry():
    """Seen in the test house, 17 December 2026: an All off's 70 lights came back one by one over 12 minutes."""
    lamp = hold(at(TUESDAY, "10:00"), at(TUESDAY, "12:00"), change_id="h1")
    shade = hold(at(TUESDAY, "10:00"), at(TUESDAY, "12:00"), entity=SHADE, before={"position": 30}, change_id="h2")
    later = hold(at(TUESDAY, "10:00"), at(TUESDAY, "13:00"), entity="cover.den_other", before={"position": 5}, change_id="h3")
    together, alone = back(listed(TUESDAY, [lamp, shade, later]))
    assert together.id == "hold#h1+h2"
    assert together.rooms == {
        "den": {"entities": {LAMP: {"state": "on", "brightness_pct": 60}, SHADE: {"position": 30}}}
    }
    assert alone.id == "hold#h3"
