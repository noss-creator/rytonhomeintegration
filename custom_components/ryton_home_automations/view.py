"""The client's view: its page in the sidebar, and what that page reads.

The page is for short-term changes only. It reads the upcoming schedule from
the engine, and makes its changes through the integration's own actions. It
never changes the schedule, and it needs no internet.

A second sidebar entry, for administrators only, opens the setup form on the
website.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import voluptuous as vol
from homeassistant.helpers import config_validation as cv

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .calendar_reader import async_read_calendar
from .const import DOMAIN, FORM_URL
from .engine.calendar_source import TISHREI
from .engine.legal_holidays import legal_holiday_name
from .hebrew_dates import HdateHebrewDates
from .engine.parshas import parshas
from .engine.away import (
    HOME,
    OFF,
    ROOMS,
    away_changes,
    meal_dates,
    meals_on,
    preset_climate_rooms,
    preset_set_rooms,
    mode_at,
    motzei_end,
    motzei_name,
    rollover_at,
    schedule_date,
    schedule_presets,
)
from .engine.app_hidden import by_owner, is_hidden
from .engine.changes import AWAY, HOLD, MEAL_OUT
from .engine.controls import TAKES_CODE, app_control
from .engine.day_list import build_day_list, meal_carriers, resolve_schedule_day
from .engine.preview import LOOK_AHEAD_DAYS, LOOK_BACK_DAYS
from .engine.rest import rest_now, shown
from .engine.describe import (
    automation_title,
    room_title,
    day_name,
    describe_by_entity,
    describe_by_room,
    own_actions,
)
from .engine.scenes import schedule_scenes
from .engine.time_resolver import ScheduleError

_LOGGER = logging.getLogger(__name__)

STATIC_URL = f"/{DOMAIN}_static"
VIEW_PATH = "ryton-home-automations"
FORM_PATH = "ryton-setup-form"
DATA_VIEW = f"{DOMAIN}_view"


# How many days of meals the client can be away for: today and the six days after. It was
# eight, so on a Friday the Friday night of the week after was already listed beside
# tonight's (Nosson, 19 December 2026). Where the last of them goes into Shabbos or Yom Tov,
# as on Motzei Shabbos, that Shabbos or Yom Tov is listed too (``meal_dates``).
MEAL_DAYS = 7


def _ended(change: Any, now: Any) -> bool:
    """Whether an away choice, or a setting for a while, is over. It is kept a while, but no longer shown.

    A setting for a while stayed listed until its date was past, so the app
    showed "Cancel All off" long after its time was up (Nosson, 17 December 2026).
    """
    if not isinstance(change, dict) or change.get("kind") not in (AWAY, HOLD):
        return False
    try:
        return dt_util.parse_datetime(change["ends_at"]) <= now
    except (KeyError, TypeError, ValueError):
        return True


def _meal_passed(listed: Any, meal: str, now: Any) -> bool:
    """Whether the automation that comes before ``meal`` on that date has run.

    It is the first of the date's automations that set the Meal-Away rooms
    for the meal. A meal with none of them on the date is never passed.
    """
    times = {automation.id: automation.time for automation in listed.automations}
    carriers = meal_carriers(listed.day.day_id, meal, set(times))
    moments = [times[carrier] for carrier in carriers if carrier in times]
    return bool(moments) and min(moments) <= now


async def _async_away_and_meals(hass: HomeAssistant, scheduler: Any, now: Any, tz: Any) -> dict[str, Any]:
    """Away mode as it stands now, what the client can choose, and the coming meals."""
    schedule = scheduler.schedule
    changes = list(scheduler.changes)
    today = schedule_date(now, schedule, tz)
    try:
        presets = schedule_presets(schedule)
    except ScheduleError:
        presets = {}
    try:
        calendar = await async_read_calendar(
            hass,
            today - timedelta(days=LOOK_BACK_DAYS),
            today + timedelta(days=LOOK_AHEAD_DAYS + MEAL_DAYS + 6),
        )
    except Exception:  # noqa: BLE001 - the view still shows the rest
        _LOGGER.debug("The calendar could not be read for the client's view", exc_info=True)
        calendar = None

    def work() -> dict[str, Any]:
        every = away_changes(schedule, changes)
        try:
            mode = mode_at(schedule, every, now, tz)
        except ScheduleError:
            mode = None
        # Home for some dates is shown by itself, not as an away choice.
        client = [change for change in every if change["run"] != HOME]
        # The away choice with no end, where there is one still on.
        endless = next(
            (
                change
                for change in reversed(client)
                if change.get("no_end") and dt_util.parse_datetime(change["ends_at"]) > now
            ),
            None,
        )
        home = None
        if endless is not None:
            home = next(
                (
                    {
                        "id": change["id"],
                        "starts_at": change["starts_at"],
                        "ends_at": change["ends_at"],
                        # Whether the house is home now, on its regular schedule.
                        "on": dt_util.parse_datetime(change["starts_at"]) <= now,
                        # What it goes back to afterwards.
                        "away_name": {OFF: "Everything off", ROOMS: "Only some rooms"}.get(
                            endless["run"],
                            (presets.get(endless["run"]) or {}).get("name") or endless["run"],
                        ),
                    }
                    for change in reversed(every)
                    if change["run"] == HOME and dt_util.parse_datetime(change["ends_at"]) > now
                ),
                None,
            )
        current = next(
            (
                change
                for change in reversed(client)
                if dt_util.parse_datetime(change["starts_at"])
                <= now
                < dt_util.parse_datetime(change["ends_at"])
            ),
            None,
        )
        away = None
        if mode is not None:
            preset = presets.get(mode.run) or {}
            ends_at = current["ends_at"] if current else None
            if current is None:
                # The house's yearly dates: they end at the rollover of the
                # first date they no longer cover.
                try:
                    day = today + timedelta(days=1)
                    for _ in range(400):
                        after = mode_at(schedule, [], rollover_at(day, schedule, tz), tz)
                        if after is None or after.run != mode.run:
                            break
                        day += timedelta(days=1)
                    ends_at = rollover_at(day, schedule, tz).astimezone(tz).isoformat(timespec="minutes")
                except ScheduleError:
                    ends_at = None
            away = {
                "run": mode.run,
                "name": {OFF: "Everything off", ROOMS: "Only some rooms"}.get(
                    mode.run, preset.get("name") or mode.run
                ),
                "rooms": sorted(mode.rooms),
                # The client's own choice, or the dates set up for this house.
                "by": "client" if current else "dates",
                "id": current["id"] if current else None,
                "ends_at": ends_at,
                # It runs until the client ends it.
                "no_end": bool(current and current.get("no_end")),
            }
        # An away choice of the client's still to start.
        planned = next(
            (
                {
                    "id": change["id"],
                    "run": change["run"],
                    "name": {OFF: "Everything off", ROOMS: "Only some rooms"}.get(
                        change["run"], (presets.get(change["run"]) or {}).get("name") or change["run"]
                    ),
                    "rooms": sorted(change.get("rooms") or ()),
                    "starts_at": change["starts_at"],
                    "ends_at": change["ends_at"],
                    "no_end": bool(change.get("no_end")),
                }
                for change in client
                if dt_util.parse_datetime(change["starts_at"]) > now
            ),
            None,
        )
        meals, motzei = [], None
        if calendar is not None:
            out = {
                (change.get("from"), change.get("meal")): change.get("id")
                for change in changes
                if isinstance(change, dict) and change.get("kind") == MEAL_OUT
            }
            try:
                dates = meal_dates(schedule, today, calendar, MEAL_DAYS)
            except Exception:  # noqa: BLE001 - then the plain seven days
                dates = [today + timedelta(days=n) for n in range(MEAL_DAYS)]
            for day in dates:
                try:
                    # A meal with an automation of its own is on the dates that have it.
                    listed = None
                    try:
                        listed = build_day_list(schedule, day, calendar, tz, away=False)
                        ids = [automation.id for automation in listed.automations]
                    except Exception:  # noqa: BLE001 - the other meals are still listed
                        ids = []
                    found = meals_on(schedule, day, calendar, ids)
                except Exception:  # noqa: BLE001 - one date must not hide the others
                    continue
                for meal, name in found:
                    # A meal whose automation has run is over for the client:
                    # marking it away, or a party for it, would change nothing
                    # (Nosson, 13 December 2026).
                    if listed is not None and _meal_passed(listed, meal, now):
                        continue
                    meals.append(
                        {
                            "date": day.isoformat(),
                            "meal": meal,
                            "name": name,
                            "out": out.get((day.isoformat(), meal)),
                        }
                    )
            try:
                last, ends_at = motzei_end(schedule, today, calendar)
                motzei = {
                    "last": last.isoformat(),
                    "ends_at": ends_at.astimezone(tz).isoformat(timespec="minutes"),
                    "name": motzei_name(schedule, last, calendar),
                }
            except Exception:  # noqa: BLE001 - then only "until a date" is offered
                motzei = None
        # This week's Friday as the house's own settings have it, before
        # any one-week change of the client's.
        shabbos = None
        if calendar is not None:
            friday = today + timedelta(days=(4 - today.weekday()) % 7)
            try:
                usual = build_day_list(schedule, friday, calendar, tz, away=False)
                candle_lighting = calendar.zman(friday, "candle_lighting")
                shkia = calendar.zman(friday, "shkia")
                plag = calendar.zman(friday, "plag")

                def clock(moment: Any) -> str | None:
                    return moment.astimezone(tz).isoformat(timespec="minutes") if moment else None

                def as_shown(key: str, moment: Any) -> str | None:
                    if moment is None:
                        return None
                    local = moment.astimezone(tz)
                    return f"{local.date().isoformat()}T{shown(key, local)}{local.strftime('%z')[:3]}:{local.strftime('%z')[3:]}"

                if candle_lighting is not None and usual.shabbos_start is not None:
                    shabbos = {
                        "date": friday.isoformat(),
                        # Each rounded the stricter way, as every zman shown is.
                        "shkia": as_shown("shkia", shkia),
                        "plag": as_shown("plag", plag),
                        "candle_lighting": as_shown("candle_lighting", candle_lighting),
                        "start": clock(usual.shabbos_start),
                        "early": usual.shabbos_start < candle_lighting,
                    }
            except Exception:  # noqa: BLE001 - the view still shows the rest
                shabbos = None
        # The Shabbos before Shabbos Hagadol, in the week it ends: whether the
        # client can have it, and its Friday, run as Shabbos Hagadol.
        hagadol = None
        if calendar is not None:
            saturday = today + timedelta(days=(5 - today.weekday()) % 7)
            try:
                can = [
                    day
                    for day in (saturday - timedelta(days=1), saturday)
                    if resolve_schedule_day(schedule, day, calendar).can_be_hagadol
                ]
                if saturday in can:
                    mine = next(
                        (
                            change
                            for change in changes
                            if isinstance(change, dict)
                            and change.get("kind") == "day_as"
                            and change.get("day") == "shabbos_hagadol"
                            and change.get("until") == saturday.isoformat()
                        ),
                        None,
                    )
                    hagadol = {
                        "from": can[0].isoformat(),
                        "shabbos": saturday.isoformat(),
                        "id": mine["id"] if mine else None,
                    }
            except Exception:  # noqa: BLE001 - the view still shows the rest
                hagadol = None
        return {
            "shabbos": shabbos,
            # The parsha of each coming Shabbos, by its date, for the app to name a week by.
            "parshas": parshas(today, 60, (schedule.get("settings") or {}).get("yom_tov_days") != 1),
            "before_hagadol": hagadol,
            "away": away,
            "away_planned": planned,
            # Home for some dates inside an away with no end, on now or planned.
            "away_home": home,
            # Whether an away choice with no end is on or planned.
            "away_no_end": endless is not None,
            "presets": [
                {
                    "id": preset_id,
                    "name": preset.get("name") or preset_id,
                    # The rooms that run climate with it: those chosen in the
                    # form, or every room the preset sets.
                    "climate_rooms": sorted(preset_climate_rooms(scheduler.schedule, preset_id)),
                    # The rooms the preset sets something in: the others go off while it runs.
                    "rooms": sorted(preset_set_rooms(scheduler.schedule, preset_id)),
                }
                for preset_id, preset in presets.items()
            ],
            "motzei": motzei,
            "meals": meals,
        }

    return await hass.async_add_executor_job(work)


def _climate_shown(hass: HomeAssistant, scheduler: Any, rooms: Any, tz: Any) -> dict[str, Any] | None:
    """What the client sees of climate: the outdoor temperature and where each device stands."""
    shown = scheduler.climate.shown()
    if shown is None:
        return None
    where: dict[str, tuple[str, str, str | None]] = {}
    for room in rooms:
        for entity in room.get("entities") or ():
            if isinstance(entity, dict) and isinstance(entity.get("entity_id"), str):
                where[entity["entity_id"]] = (room["id"], room["name"], entity.get("name"))
    devices = []
    for entity_id, stands in shown["devices"].items():
        room_id, room_name, name = where.get(entity_id, (None, None, None))
        if not name:
            state = hass.states.get(entity_id)
            name = state.name if state else entity_id
        until = stands.get("until")
        devices.append(
            {
                "entity": entity_id,
                "name": name,
                "room": room_id,
                "room_name": room_name,
                "state": stands["state"],
                "until": until.astimezone(tz).isoformat(timespec="minutes") if until else None,
                # What climate has it doing, in words.
                "text": stands.get("text"),
                "mode": stands.get("mode"),
                # Its targets, whether it is at night, and whether it runs on
                # its own sensor because the room's is offline.
                "kind": stands.get("kind"),
                "heat": stands.get("heat"),
                "cool": stands.get("cool"),
                "indoor": stands.get("indoor"),
                "with_house": stands.get("with_house"),
                "night": stands.get("night"),
                # In the warmer morning the client turned on.
                "waking": bool(stands.get("waking")),
                "own_sensor": stands.get("own_sensor"),
            }
        )
    return {**shown, "devices": devices}


# Kinds of entity that are no thing of a room to look at: Home Assistant's own
# workings, and scenes, which the room list has already.
_NOT_SHOWN = frozenset(
    {
        "automation", "script", "scene", "zone", "person", "sun", "tts", "stt",
        "conversation", "wake_word", "assist_satellite", "ai_task", "notify", "tag",
        "event", "update", "calendar", "todo", "geo_location", "image_processing",
        "device_tracker", "group", "schedule", "timer", "counter",
    }
)


def _reported_by_room(hass: HomeAssistant, listed: set[str]) -> dict[str | None, list[dict[str, Any]]]:
    """The entities Home Assistant shows in each room that the schedule's room list
    does not have, as sensors (Nosson, 14 December 2026: "all entities that
    show in the hass should show in the app"; integration 0.53.0).

    They only report, or are of a kind no schedule sets: the app lists them
    with how they stand and sets nothing on them. They are sent to the app's
    view only, never to the form. As in Home Assistant's own pages, one that
    is disabled, hidden, or a device's diagnostic or configuration entity is
    left out.

    Those with no room are under ``None`` (Nosson, 19 December 2026: the app
    has every device, also one with no room; integration 0.68.0).
    """
    entities = er.async_get(hass)
    devices = dr.async_get(hass)
    found: dict[str | None, list[dict[str, Any]]] = {}
    rooms = ar.async_get(hass)
    for entry in entities.entities.values():
        if entry.entity_id in listed or entry.domain in _NOT_SHOWN:
            continue
        if entry.disabled_by is not None or entry.hidden_by is not None or entry.entity_category is not None:
            continue
        area_id = entry.area_id
        if area_id is None and entry.device_id:
            device = devices.async_get(entry.device_id)
            area_id = device.area_id if device else None
        if area_id is not None and rooms.async_get_area(area_id) is None:
            area_id = None
        state = hass.states.get(entry.entity_id)
        if area_id is None and state is None:
            # With no room and no state it is nothing anyone can see.
            continue
        found.setdefault(area_id, []).append(
            {
                "entity_id": entry.entity_id,
                "name": (state.name if state else None) or entry.name or entry.original_name or entry.entity_id,
                "reports": True,
            }
        )
    for room in found.values():
        room.sort(key=lambda entity: str(entity["name"]).lower())
    return found


def _for_the_app(hass: HomeAssistant, entity: dict[str, Any]) -> dict[str, Any]:
    """An entity with the choices only the app offers: those of a lock or an
    alarm that need a code, typed each time (see ``app_control``)."""
    entity_id = entity.get("entity_id")
    if not isinstance(entity_id, str) or entity_id.split(".", 1)[0] not in TAKES_CODE:
        return entity
    state = hass.states.get(entity_id)
    if state is None:
        return entity
    control = app_control(entity_id, state.attributes, state.attributes.get("supported_features"))
    return {**entity, "app_control": control} if control else entity


def _simcha_clock(settings: Any) -> str | None:
    """The schedule's simcha time as HH:MM, where it has one."""
    night_time = (settings.get("simcha") or {}).get("night_time")
    at = night_time.get("at") if isinstance(night_time, dict) else None
    return at[:5] if isinstance(at, str) else None


async def async_view_data(
    hass: HomeAssistant, days: int, first: Any = None, user_id: str | None = None
) -> dict[str, Any]:
    """Everything the client's view shows: the coming days, the rooms, the changes.

    ``first`` is a later date to start the days on, for one date of the year.
    ``user_id`` is who is looking: what is hidden from the app's lists can
    differ from one person of the home to another.
    """
    held = hass.data.get(DATA_VIEW) or {}
    scheduler, syncer = held.get("scheduler"), held.get("syncer")
    if scheduler is None or scheduler.schedule is None:
        return {"ready": False, "days": [], "rooms": [], "rooms_off": [], "changes": []}

    tz = ZoneInfo(hass.config.time_zone)
    now = dt_util.now()
    today = now.astimezone(tz).date()
    areas = ar.async_get(hass)

    def room_name(room: str) -> str:
        area = areas.async_get_area(room)
        return area.name if area else room

    def entity_name(entity_id: str) -> str:
        state = hass.states.get(entity_id)
        return state.name if state else entity_id

    try:
        scenes = schedule_scenes(scheduler.schedule)
    except ScheduleError:
        scenes = {}

    inventory = syncer.inventory() if syncer is not None else {}
    floors = [*inventory.get("floors", []), {"rooms": inventory.get("rooms_with_no_floor", [])}]
    # What each scene made in Home Assistant sets its entities to, in words.
    scene_sets = {
        entity["entity_id"]: entity["sets"]
        for floor in floors
        for room in floor.get("rooms", [])
        for entity in room["entities"]
        if entity.get("sets")
    }

    # Yesterday's list too: its Night may still be to come, after midnight.
    if first is not None and first > today:
        lists = await scheduler.async_day_lists(first, first + timedelta(days=days - 1))
    else:
        lists = await scheduler.async_day_lists(
            today - timedelta(days=1), today + timedelta(days=days - 1)
        )
    shown = []
    for day_list in lists:
        automations = [
            {
                "id": automation.id,
                "name": room_title(automation.id, automation.name, room_name),
                "time": automation.time.astimezone(tz).isoformat(timespec="minutes"),
                # The time it had before a change of the client's moved it.
                "usual": automation.usual.astimezone(tz).isoformat(timespec="minutes")
                if automation.usual
                else None,
                # What it set, by room, before a change of the client's.
                "usual_actions": own_actions(automation.usual_rooms, scenes)
                if automation.usual_rooms is not None
                else None,
                "past": automation.time <= now,
                "alongside": automation.alongside,
                # The automation a room's own time belongs to, as "sunset".
                "part_of": automation.part_of,
                # What it sets each entity to, by room, for changing one room.
                "actions": own_actions(automation.rooms, scenes),
                "rooms": [
                    {"room": room, "name": room_name(room), "text": words}
                    for room, words in describe_by_room(
                        automation.rooms, scenes, entity_name, day_list.rooms_off
                    )
                ],
                # The same, one entry for each entity it sets.
                "sets": describe_by_entity(
                    automation.rooms, scenes, scene_sets, day_list.rooms_off
                ),
            }
            for automation in day_list.automations
        ]
        if day_list.date < today:
            automations = [automation for automation in automations if not automation["past"]]
            if not automations:
                continue
        shown.append(
            {
                "date": day_list.date.isoformat(),
                "day": day_list.day.day_id,
                # A day added in the form carries its own name.
                "day_name": (scheduler.schedule["days"].get(day_list.day.day_id) or {}).get("name")
                or day_name(day_list.day.day_id, scheduler.schedule.get("settings")),
                "shabbos_start": day_list.shabbos_start.astimezone(tz).isoformat(timespec="minutes")
                if day_list.shabbos_start and day_list.date.weekday() == 4
                else None,
                # Why this date runs Sunday, or this Friday Sunday's Morning:
                # "client" or "holiday". And whether the client can choose it.
                "as_sunday": day_list.day.as_sunday,
                # What else the calendar has on the date, for the app: Rosh Chodesh, a legal holiday.
                "also": _also_on(day_list.date),
                "as_hagadol": day_list.day.as_hagadol,
                "sunday_morning": day_list.day.sunday_morning,
                "can_be_sunday": day_list.day.can_be_sunday,
                "rooms_off": sorted(day_list.rooms_off),
                # When Night runs with no simcha: a room's own Night is counted from it.
                "night_usual": day_list.night_usual.astimezone(tz).isoformat(timespec="minutes")
                if day_list.night_usual
                else None,
                # The rooms the schedule gives a Night time of their own.
                "night_rooms": {
                    room: when.astimezone(tz).isoformat(timespec="minutes")
                    for room, when in day_list.night_rooms.items()
                },
                "automations": automations,
            }
        )

    # An entity hidden in the form is not listed on its room's page. It is
    # still sent, marked, so that what an automation sets keeps its name.
    hidden = scheduler.schedule.get("hidden_entities")
    hidden = {entity for entity in hidden if isinstance(entity, str)} if isinstance(hidden, list) else set()
    # Two lists, for two purposes (Nosson, 14 December 2026). What the form
    # hid ("hidden") is left out of the client's view in Home Assistant. What
    # was hidden in the app ("hidden_here"), by an owner for everyone or by
    # this person for themselves, is left out of the app, and the app can
    # bring it back. Neither hides anything in the other.
    account = hass.data.get(f"{DOMAIN}_app")
    looking = account.person_of(user_id) if account is not None and user_id else None
    looking_id = looking["id"] if looking else None
    kept_hidden = getattr(scheduler, "hidden_in_app", None)
    # What an owner keeps out of voice control; the app shows it in Device settings.
    not_by_voice = set(getattr(scheduler, "hidden_from_voice", None) or ())
    # The gates and garage doors with one button, a pulse: the app's button
    # goes by how the door stands, and says Stop while it moves (Nosson, 28 December 2026).
    one_button = set(scheduler.pulse_doors())

    def marked(entity: dict[str, Any]) -> dict[str, Any]:
        entity_id = entity.get("entity_id")
        if entity_id in one_button:
            entity = {**entity, "one_button": True}
        if entity_id in not_by_voice:
            entity = {**entity, "hidden_from_voice": True}
        if entity_id in hidden:
            entity = {**entity, "hidden": True}
        if isinstance(entity_id, str) and is_hidden(kept_hidden, entity_id, looking_id):
            entity = {**entity, "hidden_here": True}
            # Hidden by an owner, and the one looking is not one: they cannot bring it back.
            if looking and looking.get("role") != "owner" and by_owner(kept_hidden, entity_id):
                entity["hidden_by_owner"] = True
        return entity

    reported = _reported_by_room(
        hass,
        {
            entity["entity_id"]
            for floor in floors
            for room in floor.get("rooms", [])
            for entity in room["entities"]
            if isinstance(entity.get("entity_id"), str)
        }
        | {
            entity["entity_id"]
            for entity in inventory.get("entities_with_no_room", [])
            if isinstance(entity.get("entity_id"), str)
        },
    )
    # The devices with no room in Home Assistant: those a schedule could set, with
    # their settings, and then what only reports. The app lists them under "Room not
    # assigned", and an owner can give one a room (integration 0.68.0).
    no_room = [
        _for_the_app(hass, marked(entity)) for entity in inventory.get("entities_with_no_room", [])
    ] + [marked(entity) for entity in reported.get(None, [])]
    rooms = [
        {
            "id": room["id"],
            "name": room["name"],
            "floor": floor.get("name"),
            # The icon the room has in Home Assistant, as "mdi:sofa", or None.
            "icon": (area.icon if (area := areas.async_get_area(room["id"])) else None),
            "entities": [
                _for_the_app(hass, marked(entity))
                for entity in room["entities"]
            ]
            # What Home Assistant shows in the room and no schedule sets: a
            # sensor, a camera. The app lists it with how it stands.
            + [marked(entity) for entity in reported.get(room["id"], [])],
        }
        for floor in floors
        for room in floor.get("rooms", [])
    ]
    settings = scheduler.schedule.get("settings", {})
    # The automations of every day of the schedule, for choosing one to change.
    automations_by_day = {
        day_id: [
            {"id": a.get("id"), "name": automation_title(str(a.get("id")), a.get("name"))}
            for a in (entry.get("automations") or [])
            if isinstance(a, dict) and a.get("id")
        ]
        for day_id, entry in (scheduler.schedule.get("days") or {}).items()
        if isinstance(entry, dict)
    }
    alongside = [
        {"id": a.get("id"), "name": automation_title(str(a.get("id")), a.get("name"))}
        for a in (scheduler.schedule.get("alongside") or [])
        if isinstance(a, dict) and a.get("id")
    ]
    return {
        **await _async_away_and_meals(hass, scheduler, now, tz),
        "ready": True,
        "today": today.isoformat(),
        "now": now.astimezone(tz).isoformat(timespec="minutes"),
        "days": shown,
        "rooms": rooms,
        "no_room": no_room,
        "rooms_off": list(scheduler.rooms_off),
        "room_night": dict(scheduler.room_night),
        # The gates and doors that close by themselves after they are
        # opened, and the client's one switch for all of them.
        "auto_close": {
            "on": scheduler.auto_close_on,
            "covers": [
                {
                    "entity": entity_id,
                    "name": (state.name if (state := hass.states.get(entity_id)) else entity_id),
                    "seconds": seconds,
                    # The client is keeping it open: until a moment, or with no moment until it is closed.
                    **(
                        {"keep_open": {"until": scheduler.keep_open[entity_id]}}
                        if entity_id in scheduler.keep_open
                        else {}
                    ),
                }
                for entity_id, seconds in scheduler.auto_close_covers().items()
            ],
        },
        # Climate: the outdoor temperature and each device. None where no climate runs.
        "climate": _climate_shown(hass, scheduler, rooms, tz),
        # What each automation that ran came to, newest first.
        # A line that has its details says so; they are asked for when it is opened.
        "history": [
            {**{key: value for key, value in one.items() if key != "sets"}, **({"details": True} if one.get("sets") else {})}
            for one in reversed(scheduler.history)
        ],
        "changes": [change for change in scheduler.changes if not _ended(change, now)],
        "has_simcha_time": bool((settings.get("simcha") or {}).get("night_time")),
        # The time the schedule suggests for a simcha night, and the rooms
        # simcha mode is for. A schedule that names none has none.
        "simcha_time": _simcha_clock(settings),
        # The rooms day party mode is for, and the time the schedule suggests.
        "day_party_rooms": [
            room for room in (settings.get("day_party") or {}).get("rooms") or () if isinstance(room, str)
        ],
        "day_party_time": (settings.get("day_party") or {}).get("at")
        if isinstance((settings.get("day_party") or {}).get("at"), str)
        else None,
        "simcha_rooms": [
            room for room in (settings.get("simcha") or {}).get("rooms") if isinstance(room, str)
        ]
        if isinstance((settings.get("simcha") or {}).get("rooms"), list)
        else [],
        # The room that is the succa, for the warning before a night party on Succos.
        "succa_room": settings.get("succa_room")
        if isinstance(settings.get("succa_room"), str)
        else None,
        "rollover": settings.get("day_rollover", "04:00"),
        "automations_by_day": automations_by_day,
        "alongside": alongside,
    }


def _also_on(day: date) -> list[str]:
    """What else the calendar has on ``day``, by name: Rosh Chodesh, and a legal holiday.

    For showing only: nothing the schedule runs on is read from here. The
    Hebrew date comes from the hdate library, as the list of days before does.
    """
    found: list[str] = []
    try:
        hebrew = HdateHebrewDates().hebrew_date(day)
        # The 30th of a month and the 1st of the next are Rosh Chodesh; 1 Tishrei is Rosh Hashana.
        if hebrew.day == 30 or (hebrew.day == 1 and hebrew.month != TISHREI):
            found.append("Rosh Chodesh")
    except Exception:  # noqa: BLE001 - shown without it
        pass
    holiday = legal_holiday_name(day)
    if holiday:
        found.append(holiday)
    return found


async def async_year_data(hass: HomeAssistant, days: int | None = None) -> dict[str, Any]:
    """The coming year, each date with its automations by time and name only.

    ``days`` asks for only so many dates from today: the view reads the
    first two months before the rest, so its calendar is there at once.

    For the Upcoming tab's search. What an automation does in each room is
    asked for one date at a time, as the view's days.
    """
    held = hass.data.get(DATA_VIEW) or {}
    scheduler = held.get("scheduler")
    if scheduler is None or scheduler.schedule is None:
        return {"days": []}
    tz = ZoneInfo(hass.config.time_zone)
    now = dt_util.now()
    today = now.astimezone(tz).date()
    areas = ar.async_get(hass)

    def room_name(room: str) -> str:
        area = areas.async_get_area(room)
        return area.name if area else room

    lists = await scheduler.async_day_lists(today, today + timedelta(days=(days or YEAR_DAYS) - 1))
    days = scheduler.schedule.get("days") or {}
    return {
        "days": [
            {
                "date": day_list.date.isoformat(),
                # The kind of day, for a time change on the same kind of day.
                "day": day_list.day.day_id,
                "day_name": (days.get(day_list.day.day_id) or {}).get("name")
                or day_name(day_list.day.day_id, scheduler.schedule.get("settings")),
                "automations": [
                    {
                        "id": automation.id,
                        "name": room_title(automation.id, automation.name, room_name),
                        "time": automation.time.astimezone(tz).isoformat(timespec="minutes"),
                        "usual": automation.usual.astimezone(tz).isoformat(timespec="minutes")
                        if automation.usual
                        else None,
                        "past": automation.time <= now,
                        "rooms": len(automation.rooms),
                    }
                    for automation in day_list.automations
                ],
            }
            for day_list in lists
        ]
    }


# How many days the Upcoming tab's search covers.
YEAR_DAYS = 366


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/year",
        vol.Optional("days"): vol.All(int, vol.Range(min=1, max=YEAR_DAYS)),
    }
)
@websocket_api.async_response
async def ws_year(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    connection.send_result(msg["id"], await async_year_data(hass, msg.get("days")))


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/day", vol.Required("date"): cv.date}
)
@websocket_api.async_response
async def ws_day(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """One date as the view shows its days, with what each automation does in each room."""
    data = await async_view_data(
        hass, 1, first=msg["date"], user_id=connection.user.id if connection.user else None
    )
    connection.send_result(msg["id"], {"days": data.get("days", [])})


async def async_zmanim(hass: HomeAssistant, dates: list[Any]) -> dict[str, Any]:
    """Candle lighting and havdalah on some dates, as the Jewish Calendar has them (rule 5).

    For the client choosing when being away starts and ends (Nosson, 14
    December 2026). A date with neither has neither; one that cannot be read
    is left out.
    """
    tz = ZoneInfo(hass.config.time_zone)
    found: dict[str, Any] = {}
    for day in dates:
        try:
            calendar = await async_read_calendar(hass, day, day)
            times = {key: calendar.zman(day, key) for key in ("candle_lighting", "havdalah")}
        except Exception:  # noqa: BLE001 - a date that cannot be read is only left out
            continue
        found[day.isoformat()] = {
            key: shown(key, moment.astimezone(tz)) if moment is not None else None
            for key, moment in times.items()
        }
    return found


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/zmanim",
        vol.Required("dates"): vol.All([cv.date], vol.Length(min=1, max=4)),
    }
)
@websocket_api.async_response
async def ws_zmanim(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    connection.send_result(msg["id"], {"zmanim": await async_zmanim(hass, msg["dates"])})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/view",
        vol.Optional("days", default=7): vol.All(int, vol.Range(min=1, max=31)),
    }
)
@websocket_api.async_response
async def ws_view(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    connection.send_result(
        msg["id"],
        await async_view_data(hass, msg["days"], user_id=connection.user.id if connection.user else None),
    )


def _weather_shown(hass: HomeAssistant, schedule: Any) -> str | None:
    """The weather service a Shabbos screen shows (Nosson, 31 December 2026).

    The one climate reads, as chosen in the form; with none, the first that
    gives a forecast by the day, and then any. A house can have several, as a
    weather station beside a forecast service, and a screen that took the
    first it met showed the wrong one.
    """
    climate = schedule.get("climate") if isinstance(schedule, dict) else None
    chosen = climate.get("weather") if isinstance(climate, dict) else None
    usable = lambda state: state is not None and state.state not in ("unavailable", "unknown")  # noqa: E731
    if isinstance(chosen, str) and chosen.startswith("weather.") and usable(hass.states.get(chosen)):
        return chosen
    found = sorted(
        (state for state in hass.states.async_all("weather") if usable(state)),
        key=lambda state: state.entity_id,
    )
    for state in found:
        features = state.attributes.get("supported_features")
        # 1 is Home Assistant's mark for a forecast by the day.
        if isinstance(features, int) and features & 1:
            return state.entity_id
    return found[0].entity_id if found else None


async def async_rest_now(hass: HomeAssistant) -> dict[str, Any]:
    """Whether it is Shabbos or Yom Tov now, and today's zmanim, for a tablet's Shabbos screen.

    Worked out in the engine (rule 3) from the Jewish Calendar's own zmanim
    (rule 5). Where it cannot be read, it is not Shabbos as far as a screen
    is told, and there are no zmanim.
    """
    scheduler = (hass.data.get(DATA_VIEW) or {}).get("scheduler")
    nothing = {"resting": False, "until": None, "starts": None, "zmanim": [], "kind": None, "weather": None}
    if scheduler is None or scheduler.schedule is None:
        return nothing
    nothing["weather"] = _weather_shown(hass, scheduler.schedule)
    now = dt_util.now()
    tz = ZoneInfo(hass.config.time_zone)
    try:
        # A run of Shabbos and Yom Tov is at most three days. From yesterday:
        # the chatzos of the night that began then is worked out from it. Read
        # from today only, it could not be, and the screen had no zmanim at all
        # (Nosson's iPad, 31 December 2026; so since the night's chatzos, 0.76.0).
        calendar = await async_read_calendar(
            hass, now.date() - timedelta(days=1), now.date() + timedelta(days=6)
        )
        found = rest_now(now, scheduler.schedule, calendar)
    except Exception:  # noqa: BLE001 - a calendar that cannot be read shows nothing
        _LOGGER.warning("The Shabbos screen's zmanim could not be worked out", exc_info=True)
        return nothing
    stamp = lambda moment: moment.astimezone(tz).isoformat(timespec="minutes") if moment else None  # noqa: E731
    return {
        "resting": found["resting"],
        "until": stamp(found["until"]),
        "starts": stamp(found["starts"]),
        "kind": found["kind"],
        "weather": nothing["weather"],
        "zmanim": [
            {
                "key": zman["key"],
                "name": zman["name"],
                "at": shown(zman["key"], zman["at"].astimezone(tz)),
                "date": zman["date"].isoformat(),
            }
            for zman in found["zmanim"]
        ],
    }


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/history_entry", vol.Required("entry"): cv.string}
)
@websocket_api.async_response
async def ws_history_entry(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """One line of History with every device it set (Nosson, 20 December 2026)."""
    scheduler = (hass.data.get(DATA_VIEW) or {}).get("scheduler")
    found = next(
        (one for one in (scheduler.history if scheduler else []) if one.get("id") == msg["entry"]), None
    )
    connection.send_result(msg["id"], {"entry": found})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/rest_now"})
@websocket_api.async_response
async def ws_rest_now(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    connection.send_result(msg["id"], await async_rest_now(hass))


async def async_setup_view(hass: HomeAssistant, scheduler: Any, syncer: Any, version: str) -> None:
    """Offer the view's data, and add the two sidebar entries where the sidebar exists."""
    hass.data[DATA_VIEW] = {"scheduler": scheduler, "syncer": syncer}
    websocket_api.async_register_command(hass, ws_view)
    websocket_api.async_register_command(hass, ws_year)
    websocket_api.async_register_command(hass, ws_day)
    websocket_api.async_register_command(hass, ws_zmanim)
    websocket_api.async_register_command(hass, ws_rest_now)
    websocket_api.async_register_command(hass, ws_history_entry)

    # A Home Assistant with no screens, as in the tests, has no sidebar.
    if "frontend" not in hass.config.components or hass.http is None:
        return
    try:
        from homeassistant.components import panel_custom
        from homeassistant.components.http import StaticPathConfig
    except ImportError:
        return

    if not hass.data.get(f"{DATA_VIEW}_static"):
        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL, str(Path(__file__).parent / "frontend"), False)]
        )
        hass.data[f"{DATA_VIEW}_static"] = True

    module_url = f"{STATIC_URL}/client-view.js?v={version}"
    # The one-colour Ryton icon, "ryton:logo", for the sidebar and the entities.
    # It is a file of the integration's own; nothing is fetched from the internet.
    if not hass.data.get(f"{DATA_VIEW}_icons"):
        try:
            from homeassistant.components.frontend import add_extra_js_url

            add_extra_js_url(hass, f"{STATIC_URL}/ryton-icons.js?v={version}")
            hass.data[f"{DATA_VIEW}_icons"] = True
        except ImportError:
            pass
    house_id = getattr(syncer, "house_id", None)
    try:
        await panel_custom.async_register_panel(
            hass,
            webcomponent_name="ryton-client-view",
            frontend_url_path=VIEW_PATH,
            sidebar_title="Ryton Home Automations",
            sidebar_icon="ryton:logo",
            module_url=module_url,
            require_admin=False,
            config={},
        )
        await panel_custom.async_register_panel(
            hass,
            webcomponent_name="ryton-setup-form",
            frontend_url_path=FORM_PATH,
            sidebar_title="Ryton setup form",
            sidebar_icon="mdi:cog-outline",
            module_url=module_url,
            require_admin=True,
            config={"url": f"{FORM_URL}/houses/{house_id}" if house_id else FORM_URL},
        )
    except ValueError as err:
        _LOGGER.warning("The sidebar entries could not be added: %s", err)


@callback
def async_remove_view(hass: HomeAssistant) -> None:
    hass.data.pop(DATA_VIEW, None)
    if "frontend" not in hass.config.components:
        return
    from homeassistant.components import frontend

    for path in (VIEW_PATH, FORM_PATH):
        frontend.async_remove_panel(hass, path, warn_if_unknown=False)
