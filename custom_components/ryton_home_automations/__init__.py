"""Ryton Home Automations."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.start import async_at_started
from homeassistant.loader import async_get_integration
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .app import (
    NO_CODE_MAX_DAYS,
    AppAccount,
    async_forget_app,
    async_remove_app,
    async_setup_app,
)
from .engine import app_hidden
from .engine.app_account import AccountError
from . import calendar_reader
from .calendar_reader import async_read_calendar
from .const import DEFAULT_SCHEDULE_FILE, DOMAIN
from .engine.calendar_snapshot import CalendarDataError
from .engine.preview import (
    LOOK_AHEAD_DAYS,
    LOOK_BACK_DAYS,
    build_preview,
    format_preview,
)
from .engine.changes import ChangeError, dates_between
from .engine.day_list import build_day_list, resolve_schedule_day
from .engine.run_through import automations_of_dates, every_automation
from .engine.sync_logic import on_off_rooms, rooms_with
from .engine.time_resolver import ScheduleError
from .scheduler import ENGINE_ERRORS, Scheduler
from .sync import Syncer
from .notifier import async_forget_notifier, async_setup_notifier
from .siri_bridge import DATA_SIRI, SiriBridges
from .view import async_remove_view, async_setup_view
from .assistants import async_setup_assistants
from .assistant_reports import async_forget_assistant_reports, async_setup_assistant_reports
from .voice import async_setup_voice

PLATFORMS = [Platform.CALENDAR, Platform.SCENE, Platform.SENSOR]

SERVICE_PREVIEW = "preview"
SERVICE_RELOAD_SCHEDULE = "reload_schedule"
SERVICE_RUN_THROUGH = "run_through"
SERVICE_STOP_RUN_THROUGH = "stop_run_through"
SERVICE_SYNC_NOW = "sync_now"
SERVICE_ADD_CHANGE = "add_change"
SERVICE_REMOVE_CHANGE = "remove_change"
SERVICE_LIST_CHANGES = "list_changes"
SERVICE_SET_ROOM_SCHEDULING = "set_room_scheduling"
SERVICE_SET_AUTO_CLOSE = "set_auto_close"
SERVICE_SET_ENTITY_HIDDEN = "set_entity_hidden"
SERVICE_SET_ENTITY_VOICE = "set_entity_voice"
SERVICE_SET_ENTITY_ROOM = "set_entity_room"
SERVICE_DAYS_IN_DATES = "days_in_dates"
SERVICE_START_AWAY = "start_away"
SERVICE_SET_ROOM_NIGHT = "set_room_night"
SERVICE_END_AWAY = "end_away"
SERVICE_SUSPEND_CLIMATE = "suspend_climate"
SERVICE_RESUME_CLIMATE = "resume_climate"
SERVICE_SET_CLIMATE = "set_climate"
# One entity set from the app, now or for a while.
SERVICE_SET_ENTITY = "set_entity"
# The house's own HomeKit bridge, for Siri. For administrators only, for now.
SERVICE_SIRI_STATUS = "siri_status"
SERVICE_SIRI_TURN_ON = "siri_turn_on"
SERVICE_SIRI_TURN_OFF = "siri_turn_off"
SIRI_TURN_OFF_SCHEMA = vol.Schema({vol.Optional("forget", default=False): cv.boolean})
SERVICE_SET_ENTITIES = "set_entities"
SERVICE_ALL_OFF = "all_off"
SERVICE_CANCEL_ALL_OFF = "cancel_all_off"
SERVICE_KEEP_OPEN = "keep_open"
SERVICE_END_KEEP_OPEN = "end_keep_open"
SERVICE_END_HOLD = "end_hold"
# The Ryton Home app's account, for administrators only.
SERVICE_APP_STATUS = "app_status"
SERVICE_APP_SETUP_CODE = "app_setup_code"
SERVICE_APP_SIGN_OUT_PHONE = "app_sign_out_phone"
SERVICE_APP_REMOVE_ACCOUNT = "app_remove_account"
SERVICE_APP_REMOVE_LINK = "app_remove_link"
SERVICE_APP_SKIP_CODE = "app_skip_code"
SERVICE_APP_ADD_PERSON = "app_add_person"
SERVICE_APP_REMOVE_PERSON = "app_remove_person"
SERVICE_APP_SET_ROLE = "app_set_role"
SERVICE_APP_KIOSK_CODE = "app_kiosk_code"
SERVICE_APP_RENAME_KIOSK = "app_rename_kiosk"
APP_SERVICES = (
    SERVICE_APP_STATUS,
    SERVICE_APP_SETUP_CODE,
    SERVICE_APP_SIGN_OUT_PHONE,
    SERVICE_APP_REMOVE_ACCOUNT,
    SERVICE_APP_REMOVE_LINK,
    SERVICE_APP_SKIP_CODE,
    SERVICE_APP_ADD_PERSON,
    SERVICE_APP_REMOVE_PERSON,
    SERVICE_APP_SET_ROLE,
    SERVICE_APP_KIOSK_CODE,
    SERVICE_APP_RENAME_KIOSK,
)

ADD_CHANGE_SCHEMA = vol.Schema({vol.Required("change"): dict})
REMOVE_CHANGE_SCHEMA = vol.Schema({vol.Required("id"): cv.string})
ROOM_SCHEDULING_SCHEMA = vol.Schema(
    {vol.Required("room"): cv.string, vol.Required("scheduling"): vol.In(["on", "off"])}
)
AUTO_CLOSE_SCHEMA = vol.Schema({vol.Required("auto_close"): vol.In(["on", "off"])})
ENTITY_HIDDEN_SCHEMA = vol.Schema(
    {vol.Required("entity_id"): cv.entity_id, vol.Required("hidden"): cv.boolean}
)
ENTITY_ROOM_SCHEMA = vol.Schema(
    # The room's id in Home Assistant; none takes the entity out of its room.
    {vol.Required("entity_id"): cv.entity_id, vol.Optional("room"): vol.Any(None, cv.string)}
)
ROOM_NIGHT_SCHEMA = vol.Schema(
    {
        vol.Required("room"): cv.string,
        # A child's Night is earlier than the house's, an adult's later.
        vol.Optional("mode"): vol.In(("child", "adult")),
        # Minutes from the house's Night, or a clock time. Neither turns it off.
        vol.Exclusive("minutes", "how"): vol.All(vol.Coerce(int), vol.Range(min=1, max=720)),
        vol.Exclusive("at", "how"): cv.string,
    }
)
SET_ENTITY_SCHEMA = vol.Schema(
    {
        vol.Required("room"): cv.string,
        vol.Required("entity_id"): cv.entity_id,
        # A setting as an automation's: {"state": "on", "brightness_pct": 40} and so on.
        vol.Required("action"): vol.All(dict, vol.Length(min=1)),
        # For a while: so many minutes, or until a clock time (the next one to come).
        vol.Exclusive("minutes", "while"): vol.All(vol.Coerce(int), vol.Range(min=1, max=1440)),
        vol.Exclusive("until", "while"): cv.time,
        # The code of a lock or an alarm, typed in the app for this one command. Kept nowhere.
        vol.Optional("code"): vol.All(cv.string, vol.Length(min=1, max=64)),
    }
)
SET_ENTITIES_SCHEMA = vol.Schema(
    {
        # Many entities set the same way in one request, as "All lights off".
        vol.Required("entities"): vol.All(
            [vol.Schema({vol.Required("room"): cv.string, vol.Required("entity_id"): cv.entity_id})],
            vol.Length(min=1, max=500),
        ),
        vol.Required("action"): vol.All(dict, vol.Length(min=1)),
        vol.Exclusive("minutes", "while"): vol.All(vol.Coerce(int), vol.Range(min=1, max=1440)),
        vol.Exclusive("until", "while"): cv.time,
    }
)
ALL_OFF_SCHEMA = vol.Schema(
    {
        # The rooms it is for; left out, every room of the house.
        vol.Optional("rooms"): [cv.string],
        # Only the lights, or only the shades; left out, both.
        vol.Optional("only"): vol.In(["lights", "shades"]),
        vol.Exclusive("minutes", "while"): vol.All(vol.Coerce(int), vol.Range(min=1, max=1440)),
        vol.Exclusive("until", "while"): cv.time,
    }
)
CANCEL_ALL_OFF_SCHEMA = vol.Schema(
    {vol.Optional("rooms"): [cv.string], vol.Optional("only"): vol.In(["lights", "shades"])}
)
KEEP_OPEN_SCHEMA = vol.Schema(
    {
        vol.Required("entity_id"): cv.entity_id,
        # For so long, or until a clock time; with neither, until it is closed by someone.
        vol.Exclusive("minutes", "while"): vol.All(vol.Coerce(int), vol.Range(min=1, max=1440)),
        vol.Exclusive("until", "while"): cv.time,
    }
)
END_HOLD_SCHEMA = vol.Schema({vol.Required("entity_id"): cv.entity_id})
START_AWAY_SCHEMA = vol.Schema(
    {
        vol.Required("run"): cv.string,
        vol.Optional("rooms", default=list): [cv.string],
        vol.Required("until"): vol.Any("motzei", "none", cv.date),
        # A later first date; with none it starts now.
        vol.Optional("from"): cv.date,
        # A clock time to start on the first date, and to end on the last
        # date, in place of the house's day rollover.
        vol.Optional("from_time"): cv.time,
        vol.Optional("until_time"): cv.time,
        # With a preset: the rooms that run climate. The rest have the away setting.
        # Left out, they are the rooms ticked for that preset in the form.
        vol.Optional("climate_rooms"): [cv.string],
    }
)
SUSPEND_CLIMATE_SCHEMA = vol.Schema(
    {
        vol.Required("entity_id"): cv.entity_id,
        # With no hours it lasts until the device is resumed.
        vol.Optional("hours"): vol.All(vol.Coerce(float), vol.Range(min=1, max=168)),
    }
)
RESUME_CLIMATE_SCHEMA = vol.Schema({vol.Required("entity_id"): cv.entity_id})
SET_CLIMATE_SCHEMA = vol.Schema(
    {
        # With neither it is the house's. A device is one tied to no room.
        vol.Exclusive("room", "where"): cv.string,
        vol.Exclusive("device", "where"): cv.entity_id,
        # The whole setting in whole degrees, not a step: 0 puts it back.
        vol.Optional("button"): vol.All(vol.Coerce(int), vol.Range(min=-3, max=3)),
        # A preset's name, or "" to go back to what the form has.
        vol.Optional("heat_preset"): cv.string,
        vol.Optional("cool_preset"): cv.string,
        # The warmer morning, for the whole house.
        vol.Optional("wake_up"): cv.boolean,
    }
)
APP_SIGN_OUT_PHONE_SCHEMA = vol.Schema({vol.Required("phone"): cv.string})
APP_ADD_PERSON_SCHEMA = vol.Schema(
    {vol.Required("email"): cv.string, vol.Required("role"): vol.In(["owner", "member", "kiosk"])}
)
APP_REMOVE_PERSON_SCHEMA = vol.Schema({vol.Required("person"): cv.string})
APP_SET_ROLE_SCHEMA = vol.Schema(
    {vol.Required("person"): cv.string, vol.Required("role"): vol.In(["owner", "member", "kiosk"])}
)
APP_SKIP_CODE_SCHEMA = vol.Schema(
    {vol.Required("days"): vol.All(vol.Coerce(int), vol.Range(min=0, max=NO_CODE_MAX_DAYS))}
)
DAYS_IN_DATES_SCHEMA = vol.Schema(
    {vol.Required("from"): cv.date, vol.Required("until"): cv.date}
)
# The longest span of dates a temporary change's days are listed for.
MAX_CHANGE_DAYS = 366

PREVIEW_SCHEMA = vol.Schema(
    {
        vol.Optional("start_date"): cv.date,
        vol.Optional("days", default=7): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=800)
        ),
        vol.Optional("schedule_file", default=DEFAULT_SCHEDULE_FILE): cv.string,
        vol.Optional("output_file"): cv.string,
    }
)

RELOAD_SCHEMA = vol.Schema(
    {vol.Optional("schedule_file", default=DEFAULT_SCHEDULE_FILE): cv.string}
)

RUN_THROUGH_SCHEMA = vol.Schema(
    {
        vol.Optional("start_date"): cv.date,
        vol.Optional("days", default=7): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=400)
        ),
        vol.Optional("each_day_once", default=True): cv.boolean,
        vol.Optional("check_wait_seconds", default=10): vol.All(
            vol.Coerce(float), vol.Range(min=0, max=60)
        ),
        vol.Optional("output_file", default="ryton_run_through.txt"): cv.string,
    }
)


def _config_file(hass: HomeAssistant, name: str) -> Path:
    """Return a path inside Home Assistant's configuration folder."""
    folder = Path(hass.config.config_dir).resolve()
    path = (folder / name).resolve()
    if not path.is_relative_to(folder):
        raise ServiceValidationError(f"{name} is outside the configuration folder")
    return path


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_text(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


async def _async_read_schedule_file(hass: HomeAssistant, name: str) -> Any:
    path = _config_file(hass, name)
    try:
        return await hass.async_add_executor_job(_read_json, path)
    except FileNotFoundError as err:
        raise HomeAssistantError(f"No schedule file at {path}") from err
    except ValueError as err:
        raise HomeAssistantError(f"{path} is not valid JSON: {err}") from err


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Ryton Home Automations."""
    scheduler = Scheduler(hass)
    await scheduler.async_load()
    syncer = Syncer(hass, entry, scheduler)
    await syncer.async_load()
    scheduler.house_rooms = lambda: on_off_rooms(
        syncer.inventory(), ((scheduler.schedule or {}).get("settings") or {}).get("away_off")
    )
    calendar_reader.settings_of = lambda: (scheduler.schedule or {}).get("settings")
    # All off: the lights and the shades. Shades are not among what "everything off" switches.
    scheduler.all_off_rooms = lambda: rooms_with(syncer.inventory(), ("light", "cover"))
    # The schedule's own scenes are offered from the stored schedule.
    entry.runtime_data = scheduler
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    integration = await async_get_integration(hass, DOMAIN)
    await async_setup_view(hass, scheduler, syncer, str(integration.version))
    app_account = AppAccount(hass, entry, syncer, scheduler, str(integration.version))
    await app_account.async_load()
    syncer.app_account = app_account
    async_setup_app(hass, app_account)
    # What is asked by voice: a Siri Shortcut in the app.
    async_setup_voice(hass)
    # What our voice server asks for Google Assistant and Alexa, with an owner's link.
    async_setup_assistants(hass)
    # And the house tells that server when a device changes; never waited for (rule 2).
    await async_setup_assistant_reports(hass, scheduler, app_account)
    # The app's notifications: each phone's reminders are fixed from the lists already there.
    notifier = await async_setup_notifier(hass, scheduler, str(integration.version))
    await notifier.async_fix(scheduler.last_calendar)
    # The house's own HomeKit bridge, for Siri. Off until it is turned on.
    siri_bridge = SiriBridges(hass, scheduler, syncer, str(integration.version))
    await siri_bridge.async_load()
    hass.data[DATA_SIRI] = siri_bridge

    async def handle_preview(call: ServiceCall) -> ServiceResponse:
        """Work out the day and the times of a span of dates. Switches nothing."""
        first = call.data.get("start_date") or dt_util.now().date()
        days = call.data["days"]
        last = first + timedelta(days=days - 1)

        schedule = await _async_read_schedule_file(hass, call.data["schedule_file"])

        try:
            calendar = await async_read_calendar(
                hass,
                first - timedelta(days=LOOK_BACK_DAYS),
                last + timedelta(days=LOOK_AHEAD_DAYS),
            )
        except CalendarDataError as err:
            raise HomeAssistantError(str(err)) from err

        tz = ZoneInfo(hass.config.time_zone)
        rows = await hass.async_add_executor_job(
            build_preview, schedule, calendar, tz, first, days
        )

        output_file = call.data.get("output_file")
        if not output_file:
            return {"rows": rows}

        # With a file the list goes there, and the answer is only a summary.
        output_path = _config_file(hass, output_file)
        await hass.async_add_executor_job(_write_text, output_path, format_preview(rows))
        errors = [row for row in rows if "error" in row]
        return {
            "written_to": str(output_path),
            "dates": len(rows),
            "errors": len(errors),
            "first_errors": [
                {"date": row["date"], "error": row["error"]} for row in errors[:20]
            ],
        }

    async def handle_reload_schedule(call: ServiceCall) -> ServiceResponse:
        """Take the schedule from its file and run the house from it."""
        schedule = await _async_read_schedule_file(hass, call.data["schedule_file"])
        if not isinstance(schedule, dict):
            raise HomeAssistantError("The schedule file does not hold a schedule")
        try:
            changes = await scheduler.async_set_schedule(schedule)
        except ScheduleError as err:
            raise HomeAssistantError(f"The schedule was refused: {err}") from err

        tz = ZoneInfo(hass.config.time_zone)
        return {
            "revision": schedule.get("revision"),
            "jewish_calendar_changes": changes,
            "days": [
                {"date": day_list.date.isoformat(), "day": day_list.day.day_id}
                for day_list in scheduler.day_lists
            ],
            "upcoming": [
                {
                    "id": automation.id,
                    "time": automation.time.astimezone(tz).isoformat(timespec="seconds"),
                    "alongside": automation.alongside,
                }
                for automation in scheduler.upcoming
            ],
        }

    async def handle_run_through(call: ServiceCall) -> ServiceResponse:
        """Carry out automations back to back. This really switches devices."""
        schedule = scheduler.schedule
        if schedule is None:
            raise HomeAssistantError("There is no schedule yet. Reload the schedule first.")

        first = call.data.get("start_date")
        if first is None:
            items = every_automation(schedule)
        else:
            days = call.data["days"]
            tz = ZoneInfo(hass.config.time_zone)
            try:
                calendar = await async_read_calendar(
                    hass,
                    first - timedelta(days=LOOK_BACK_DAYS),
                    first + timedelta(days=days - 1 + LOOK_AHEAD_DAYS),
                )
                day_lists = [
                    build_day_list(schedule, first + timedelta(days=n), calendar, tz)
                    for n in range(days)
                ]
            except ENGINE_ERRORS as err:
                raise HomeAssistantError(str(err)) from err
            items = automations_of_dates(
                day_lists, each_day_once=call.data["each_day_once"]
            )

        output_path = _config_file(hass, call.data["output_file"])

        async def write_report(text: str) -> None:
            await hass.async_add_executor_job(_write_text, output_path, text)

        check_wait = call.data["check_wait_seconds"]
        scheduler.async_start_run_through(items, check_wait, write_report)
        # About one pause per group, three for a typical automation, plus the check.
        estimate = len(items) * (check_wait + 3)
        return {
            "started": True,
            "automations": len(items),
            "about_minutes": round(estimate / 60, 1),
            "report_file": str(output_path),
        }

    async def handle_stop_run_through(call: ServiceCall) -> ServiceResponse:
        return {"stopped": scheduler.async_stop_run_through()}

    async def handle_sync_now(call: ServiceCall) -> ServiceResponse:
        """Check the website for a newer schedule now."""
        result = await syncer.async_sync()
        schedule = scheduler.schedule or {}
        return {
            "paired": syncer.paired,
            "house_id": syncer.house_id,
            "result": result,
            "revision": schedule.get("revision"),
        }

    async def handle_add_change(call: ServiceCall) -> ServiceResponse:
        """Store one of the client's temporary changes. It applies from now."""
        try:
            made = await scheduler.async_add_change(call.data["change"])
        except ChangeError as err:
            raise ServiceValidationError(f"The change was refused: {err}") from err
        return {"change": made}

    async def handle_remove_change(call: ServiceCall) -> ServiceResponse:
        return {"removed": await scheduler.async_remove_change(call.data["id"])}

    async def handle_list_changes(call: ServiceCall) -> ServiceResponse:
        return {"rooms_off": list(scheduler.rooms_off), "changes": list(scheduler.changes)}

    async def handle_set_room_scheduling(call: ServiceCall) -> ServiceResponse:
        """Set a room's own scheduling switch. It stays until it is set again."""
        await scheduler.async_set_room_scheduling(
            call.data["room"], call.data["scheduling"] == "on"
        )
        return {"rooms_off": list(scheduler.rooms_off)}

    async def handle_set_auto_close(call: ServiceCall) -> ServiceResponse:
        """The whole house's switch for covers that close by themselves."""
        await scheduler.async_set_auto_close(call.data["auto_close"] == "on")
        return {"auto_close": "on" if scheduler.auto_close_on else "off"}

    async def handle_set_entity_hidden(call: ServiceCall) -> ServiceResponse:
        """Hide an entity from the app's lists, or bring it back. Only how the app looks."""
        # An owner of the home, or its administrator, hides it for everyone;
        # anyone else, for themselves alone.
        person = app_account.person_of(call.context.user_id)
        own = person["id"] if person and person.get("role") != "owner" else None
        if own and not call.data["hidden"] and app_hidden.by_owner(scheduler.hidden_in_app, call.data["entity_id"]):
            raise ServiceValidationError("An owner of this home hid this device. Only an owner can bring it back.")
        await scheduler.async_set_hidden_in_app(call.data["entity_id"], call.data["hidden"], own)
        return {"for": "me" if own else "everyone"}

    async def handle_set_entity_voice(call: ServiceCall) -> ServiceResponse:
        """Keep an entity out of voice control, or offer it again. An owner's, for the whole home."""
        person = app_account.person_of(call.context.user_id)
        if person is not None:
            allowed = person.get("role") == "owner"
        else:
            user = await hass.auth.async_get_user(call.context.user_id) if call.context.user_id else None
            allowed = user is None or user.is_admin
        if not allowed:
            raise ServiceValidationError("Only an owner of the home can hide a device from voice control")
        await scheduler.async_set_hidden_from_voice(call.data["entity_id"], call.data["hidden"])
        # The bridge offers its devices anew a little later, without the one hidden.
        bridge = hass.data.get(DATA_SIRI)
        if bridge is not None:
            bridge._offer_soon()
        return {"entity_id": call.data["entity_id"], "hidden": call.data["hidden"]}

    async def handle_set_entity_room(call: ServiceCall) -> ServiceResponse:
        """Give an entity a room in Home Assistant, another room, or none (Nosson, 19
        December 2026: "assigning a room should be everywhere ... only by owner").

        It is Home Assistant's own room that changes, so the entity moves in Home
        Assistant, in the app and in the setup form. The schedule is not changed:
        what it sets in the old room has to be set again in the form.
        """
        from homeassistant.helpers import area_registry, entity_registry

        # An owner of the home in the app, or an administrator of Home Assistant.
        person = app_account.person_of(call.context.user_id)
        if person is not None:
            allowed = person.get("role") == "owner"
        else:
            user = await hass.auth.async_get_user(call.context.user_id) if call.context.user_id else None
            allowed = user is None or user.is_admin
        if not allowed:
            raise ServiceValidationError("Only an owner of the home can move a device to another room")
        room = call.data.get("room") or None
        if room is not None and area_registry.async_get(hass).async_get_area(room) is None:
            raise ServiceValidationError("This home has no such room")
        entities = entity_registry.async_get(hass)
        entity_id = call.data["entity_id"]
        if entities.async_get(entity_id) is None:
            raise ServiceValidationError("This device cannot be given a room: Home Assistant keeps no record of it")
        entities.async_update_entity(entity_id, area_id=room)
        return {"entity_id": entity_id, "room": room}

    async def handle_set_room_night(call: ServiceCall) -> ServiceResponse:
        """Give a room its own Night, or take it away. It stays until it is set again."""
        how = {key: call.data[key] for key in ("minutes", "at") if key in call.data}
        if how:
            how["mode"] = call.data.get("mode", "child")
        try:
            await scheduler.async_set_room_night(call.data["room"], how or None)
        except ScheduleError as err:
            raise ServiceValidationError(f"The room's own Night was not set: {err}") from err
        return {"room_night": dict(scheduler.room_night)}

    async def handle_start_away(call: ServiceCall) -> ServiceResponse:
        """Turn away mode on from now, until motzei Shabbos or Yom Tov or the end of a date."""
        until = call.data["until"]
        if until in ("motzei", "none"):
            end = {"kind": until}
        else:
            end = {"kind": "date", "date": until}
        try:
            made = await scheduler.async_start_away(
                call.data["run"], call.data["rooms"], end, call.data.get("from"),
                call.data.get("climate_rooms"),
                call.data.get("from_time"),
                call.data.get("until_time"),
            )
        except ChangeError as err:
            raise ServiceValidationError(f"Away mode was not turned on: {err}") from err
        except ENGINE_ERRORS as err:
            raise HomeAssistantError(f"Away mode was not turned on: {err}") from err
        return {"change": made}

    async def handle_set_entity(call: ServiceCall) -> ServiceResponse:
        """Set one entity now, from the app; for a while, or until the schedule next sets it."""
        now = dt_util.now()
        ends_at = None
        if "minutes" in call.data:
            ends_at = now + timedelta(minutes=call.data["minutes"])
        elif "until" in call.data:
            local = now.astimezone(ZoneInfo(hass.config.time_zone))
            ends_at = local.replace(
                hour=call.data["until"].hour, minute=call.data["until"].minute, second=0, microsecond=0
            )
            if ends_at <= now:
                ends_at += timedelta(days=1)
        try:
            made = await scheduler.async_set_entity(
                call.data["room"],
                call.data["entity_id"],
                call.data["action"],
                ends_at,
                call.data.get("code"),
            )
        except ChangeError as err:
            raise ServiceValidationError(f"It was not set: {err}") from err
        except ENGINE_ERRORS as err:
            raise HomeAssistantError(f"It was not set: {err}") from err
        # "ok": whether the device took it within its three tries; "change": a setting for a while.
        return made

    async def handle_set_entities(call: ServiceCall) -> ServiceResponse:
        """Set many entities the same way in one request, from the app."""
        now = dt_util.now()
        ends_at = None
        if "minutes" in call.data:
            ends_at = now + timedelta(minutes=call.data["minutes"])
        elif "until" in call.data:
            local = now.astimezone(ZoneInfo(hass.config.time_zone))
            ends_at = local.replace(
                hour=call.data["until"].hour, minute=call.data["until"].minute, second=0, microsecond=0
            )
            if ends_at <= now:
                ends_at += timedelta(days=1)
        try:
            return await scheduler.async_set_entities(call.data["entities"], call.data["action"], ends_at)
        except ChangeError as err:
            raise ServiceValidationError(f"They were not set: {err}") from err
        except ENGINE_ERRORS as err:
            raise HomeAssistantError(f"They were not set: {err}") from err

    def ends_from(call: ServiceCall) -> datetime | None:
        """When a setting for a while ends, from the call's minutes or clock time; None with neither."""
        now = dt_util.now()
        if "minutes" in call.data:
            return now + timedelta(minutes=call.data["minutes"])
        if "until" in call.data:
            local = now.astimezone(ZoneInfo(hass.config.time_zone))
            ends_at = local.replace(
                hour=call.data["until"].hour, minute=call.data["until"].minute, second=0, microsecond=0
            )
            return ends_at + timedelta(days=1) if ends_at <= now else ends_at
        return None

    async def handle_all_off(call: ServiceCall) -> ServiceResponse:
        """Every light off and every shade closed for a while, in some rooms or the whole house."""
        ends_at = ends_from(call) or dt_util.now() + timedelta(hours=6)
        try:
            return await scheduler.async_all_off(call.data.get("rooms"), ends_at, call.data.get("only"))
        except ChangeError as err:
            raise ServiceValidationError(f"They were not set: {err}") from err
        except ENGINE_ERRORS as err:
            raise HomeAssistantError(f"They were not set: {err}") from err

    async def handle_cancel_all_off(call: ServiceCall) -> ServiceResponse:
        """End "All off" now: each light and shade goes back to the schedule."""
        return {"ended": await scheduler.async_cancel_all_off(call.data.get("rooms"), call.data.get("only"))}

    async def handle_keep_open(call: ServiceCall) -> ServiceResponse:
        """Keep a gate or door open: for a while, or until it is closed by someone."""
        try:
            await scheduler.async_keep_open(call.data["entity_id"], ends_from(call))
        except ChangeError as err:
            raise ServiceValidationError(f"It was not kept open: {err}") from err
        return {"keep_open": dict(scheduler.keep_open)}

    async def handle_end_keep_open(call: ServiceCall) -> ServiceResponse:
        """Stop keeping a gate or door open: it closes by itself again."""
        return {"ended": await scheduler.async_end_keep_open(call.data["entity_id"])}

    async def handle_end_hold(call: ServiceCall) -> ServiceResponse:
        """End a setting for a while now: the entity goes back to the schedule."""
        return {"ended": await scheduler.async_end_hold(call.data["entity_id"])}

    async def handle_end_away(call: ServiceCall) -> ServiceResponse:
        """End the client's away mode now."""
        return {"ended": await scheduler.async_end_away()}

    async def handle_suspend_climate(call: ServiceCall) -> ServiceResponse:
        """Climate leaves one device alone, for some hours or until it is resumed."""
        hours = call.data.get("hours")
        until = dt_util.now() + timedelta(hours=hours) if hours else None
        try:
            await scheduler.climate.async_suspend(call.data["entity_id"], until)
        except ScheduleError as err:
            raise ServiceValidationError(f"It was not suspended: {err}") from err
        return {"suspended": call.data["entity_id"], "until": until.isoformat() if until else None}

    async def handle_resume_climate(call: ServiceCall) -> ServiceResponse:
        """A suspended device, or one changed by hand, is set by climate again now."""
        try:
            await scheduler.climate.async_resume(call.data["entity_id"])
        except ScheduleError as err:
            raise ServiceValidationError(f"It was not resumed: {err}") from err
        return {"resumed": call.data["entity_id"]}

    async def handle_set_climate(call: ServiceCall) -> ServiceResponse:
        """The client's warmer/cooler button and presets, for the house or one room."""
        given = {}
        if "button" in call.data:
            given["button"] = call.data["button"]
        if "heat_preset" in call.data:
            given["heat"] = call.data["heat_preset"] or None
        if "cool_preset" in call.data:
            given["cool"] = call.data["cool_preset"] or None
        if "wake_up" in call.data:
            given["wake_up"] = call.data["wake_up"]
        if not given:
            raise ServiceValidationError("Nothing was given to set")
        try:
            await scheduler.climate.async_client_sets(
                call.data.get("room"), device=call.data.get("device"), **given
            )
        except (ScheduleError, ValueError) as err:
            raise ServiceValidationError(f"Climate was not changed: {err}") from err
        return {"set": dict(call.data)}

    async def handle_days_in_dates(call: ServiceCall) -> ServiceResponse:
        """Say which of the schedule's days occur in a span of dates.

        This is what the client chooses from when a change is to touch only
        some kinds of day. The engine works it out; nothing else does.
        """
        schedule = scheduler.schedule
        if schedule is None:
            raise HomeAssistantError("There is no schedule yet")
        first, last = call.data["from"], call.data["until"]
        if last < first or (last - first).days >= MAX_CHANGE_DAYS:
            raise ServiceValidationError("The dates must be in order and within a year")
        try:
            calendar = await async_read_calendar(
                hass,
                first - timedelta(days=LOOK_BACK_DAYS),
                last + timedelta(days=LOOK_AHEAD_DAYS),
            )
            found: dict[str, list[str]] = {}
            for day in dates_between(first, last):
                day_id = resolve_schedule_day(schedule, day, calendar).day_id
                found.setdefault(day_id, []).append(day.isoformat())
        except ENGINE_ERRORS as err:
            raise HomeAssistantError(str(err)) from err
        return {
            "days": [{"day": day_id, "dates": dates} for day_id, dates in found.items()]
        }

    async def require_admin(call: ServiceCall) -> None:
        """The app's account is the administrator's to set up, not a client's or a phone's."""
        if call.context.user_id is None:
            return
        user = await hass.auth.async_get_user(call.context.user_id)
        if user is None or not user.is_admin:
            raise Unauthorized(context=call.context)

    async def handle_siri_status(call: ServiceCall) -> ServiceResponse:
        """How the Siri bridge stands, with its pairing code while nothing is paired."""
        await require_admin(call)
        return siri_bridge.status()

    async def handle_siri_turn_on(call: ServiceCall) -> ServiceResponse:
        """Start offering the house's devices to Apple's Home app, from now on."""
        await require_admin(call)
        return await siri_bridge.async_turn_on()

    async def handle_siri_turn_off(call: ServiceCall) -> ServiceResponse:
        """Stop offering them. With ``forget``, its pairing is dropped too."""
        await require_admin(call)
        return await siri_bridge.async_turn_off(call.data["forget"])

    async def handle_app_status(call: ServiceCall) -> ServiceResponse:
        """The app's account as it stands: its email, the phones signed in, the addresses."""
        await require_admin(call)
        return await app_account.async_status()

    async def handle_app_setup_code(call: ServiceCall) -> ServiceResponse:
        """Make the set-up code the first phone scans. Good for some minutes, and for one use."""
        await require_admin(call)
        return app_account.async_new_setup_code()

    async def handle_app_kiosk_code(call: ServiceCall) -> ServiceResponse:
        """Make the code a wall tablet scans to be set up as a kiosk, with no account."""
        await require_admin(call)
        try:
            return await app_account.async_new_kiosk_code(None, call.data["name"])
        except AccountError as err:
            raise ServiceValidationError(err.message) from err

    async def handle_app_rename_kiosk(call: ServiceCall) -> None:
        """Give a kiosk another name."""
        await require_admin(call)
        try:
            await app_account.async_rename_kiosk(None, call.data["person"], call.data["name"])
        except AccountError as err:
            raise ServiceValidationError(err.message) from err

    async def handle_app_sign_out_phone(call: ServiceCall) -> ServiceResponse:
        await require_admin(call)
        return {"signed_out": await app_account.async_sign_out_phone(call.data["phone"])}

    async def handle_app_remove_link(call: ServiceCall) -> ServiceResponse:
        """End one link to Google Assistant or Alexa (the administrator; an owner does it in the app)."""
        await require_admin(call)
        return {"removed": await app_account.async_remove_link(None, call.data["link"])}

    async def handle_app_remove_account(call: ServiceCall) -> ServiceResponse:
        """Remove the app's account. Every phone is signed out."""
        await require_admin(call)
        await app_account.async_remove_account()
        return {"removed": True}

    async def handle_app_add_person(call: ServiceCall) -> ServiceResponse:
        """Add a person to the app by email (Nosson, 13 December 2026). They join from their phone."""
        await require_admin(call)
        try:
            await app_account.async_add_person(None, call.data["email"], call.data["role"])
        except AccountError as err:
            raise ServiceValidationError(err.message) from err
        return await app_account.async_status()

    async def handle_app_remove_person(call: ServiceCall) -> ServiceResponse:
        """Remove a person from the app, and every phone of theirs."""
        await require_admin(call)
        try:
            await app_account.async_remove_person(None, call.data["person"])
        except AccountError as err:
            raise ServiceValidationError(err.message) from err
        return await app_account.async_status()

    async def handle_app_set_role(call: ServiceCall) -> ServiceResponse:
        """Make a person an owner, a member or a kiosk."""
        await require_admin(call)
        try:
            await app_account.async_set_role(None, call.data["person"], call.data["role"])
        except AccountError as err:
            raise ServiceValidationError(err.message) from err
        return await app_account.async_status()

    async def handle_app_skip_code(call: ServiceCall) -> ServiceResponse:
        """Leave the emailed code out of signing in for some days, or ask for it again."""
        await require_admin(call)
        try:
            await app_account.async_set_no_code(call.data["days"])
        except AccountError as err:
            raise ServiceValidationError(str(err)) from err
        return await app_account.async_status()

    for name, handler, schema, response in (
        (SERVICE_APP_STATUS, handle_app_status, None, SupportsResponse.ONLY),
        (SERVICE_APP_SKIP_CODE, handle_app_skip_code, APP_SKIP_CODE_SCHEMA, SupportsResponse.OPTIONAL),
        (SERVICE_APP_SETUP_CODE, handle_app_setup_code, None, SupportsResponse.ONLY),
        (SERVICE_APP_RENAME_KIOSK, handle_app_rename_kiosk, vol.Schema({vol.Required("person"): cv.string, vol.Required("name"): cv.string}), SupportsResponse.NONE),
        (SERVICE_APP_KIOSK_CODE, handle_app_kiosk_code, vol.Schema({vol.Required("name"): cv.string}), SupportsResponse.ONLY),
        (
            SERVICE_APP_SIGN_OUT_PHONE,
            handle_app_sign_out_phone,
            APP_SIGN_OUT_PHONE_SCHEMA,
            SupportsResponse.OPTIONAL,
        ),
        (SERVICE_APP_REMOVE_ACCOUNT, handle_app_remove_account, None, SupportsResponse.OPTIONAL),
        (
            SERVICE_APP_REMOVE_LINK,
            handle_app_remove_link,
            vol.Schema({vol.Required("link"): cv.string}),
            SupportsResponse.OPTIONAL,
        ),
        (SERVICE_APP_ADD_PERSON, handle_app_add_person, APP_ADD_PERSON_SCHEMA, SupportsResponse.OPTIONAL),
        (
            SERVICE_APP_REMOVE_PERSON,
            handle_app_remove_person,
            APP_REMOVE_PERSON_SCHEMA,
            SupportsResponse.OPTIONAL,
        ),
        (SERVICE_APP_SET_ROLE, handle_app_set_role, APP_SET_ROLE_SCHEMA, SupportsResponse.OPTIONAL),
        (SERVICE_ADD_CHANGE, handle_add_change, ADD_CHANGE_SCHEMA, SupportsResponse.OPTIONAL),
        (SERVICE_REMOVE_CHANGE, handle_remove_change, REMOVE_CHANGE_SCHEMA, SupportsResponse.OPTIONAL),
        (SERVICE_LIST_CHANGES, handle_list_changes, None, SupportsResponse.ONLY),
        (
            SERVICE_SET_ROOM_SCHEDULING,
            handle_set_room_scheduling,
            ROOM_SCHEDULING_SCHEMA,
            SupportsResponse.OPTIONAL,
        ),
        (SERVICE_SET_AUTO_CLOSE, handle_set_auto_close, AUTO_CLOSE_SCHEMA, SupportsResponse.OPTIONAL),
        (SERVICE_SET_ENTITY_HIDDEN, handle_set_entity_hidden, ENTITY_HIDDEN_SCHEMA, SupportsResponse.OPTIONAL),
        (SERVICE_SET_ENTITY_VOICE, handle_set_entity_voice, ENTITY_HIDDEN_SCHEMA, SupportsResponse.OPTIONAL),
        (SERVICE_SET_ENTITY_ROOM, handle_set_entity_room, ENTITY_ROOM_SCHEMA, SupportsResponse.OPTIONAL),
        (SERVICE_DAYS_IN_DATES, handle_days_in_dates, DAYS_IN_DATES_SCHEMA, SupportsResponse.ONLY),
        (SERVICE_START_AWAY, handle_start_away, START_AWAY_SCHEMA, SupportsResponse.OPTIONAL),
        (SERVICE_SET_ROOM_NIGHT, handle_set_room_night, ROOM_NIGHT_SCHEMA, SupportsResponse.OPTIONAL),
        (SERVICE_END_AWAY, handle_end_away, None, SupportsResponse.OPTIONAL),
        (SERVICE_SET_ENTITY, handle_set_entity, SET_ENTITY_SCHEMA, SupportsResponse.OPTIONAL),
        (SERVICE_SIRI_STATUS, handle_siri_status, None, SupportsResponse.OPTIONAL),
        (SERVICE_SIRI_TURN_ON, handle_siri_turn_on, None, SupportsResponse.OPTIONAL),
        (SERVICE_SIRI_TURN_OFF, handle_siri_turn_off, SIRI_TURN_OFF_SCHEMA, SupportsResponse.OPTIONAL),
        (SERVICE_SET_ENTITIES, handle_set_entities, SET_ENTITIES_SCHEMA, SupportsResponse.OPTIONAL),
        (SERVICE_ALL_OFF, handle_all_off, ALL_OFF_SCHEMA, SupportsResponse.OPTIONAL),
        (SERVICE_CANCEL_ALL_OFF, handle_cancel_all_off, CANCEL_ALL_OFF_SCHEMA, SupportsResponse.OPTIONAL),
        (SERVICE_KEEP_OPEN, handle_keep_open, KEEP_OPEN_SCHEMA, SupportsResponse.OPTIONAL),
        (SERVICE_END_KEEP_OPEN, handle_end_keep_open, END_HOLD_SCHEMA, SupportsResponse.OPTIONAL),
        (SERVICE_END_HOLD, handle_end_hold, END_HOLD_SCHEMA, SupportsResponse.OPTIONAL),
        (
            SERVICE_SUSPEND_CLIMATE,
            handle_suspend_climate,
            SUSPEND_CLIMATE_SCHEMA,
            SupportsResponse.OPTIONAL,
        ),
        (
            SERVICE_RESUME_CLIMATE,
            handle_resume_climate,
            RESUME_CLIMATE_SCHEMA,
            SupportsResponse.OPTIONAL,
        ),
        (SERVICE_SET_CLIMATE, handle_set_climate, SET_CLIMATE_SCHEMA, SupportsResponse.OPTIONAL),
    ):
        hass.services.async_register(
            DOMAIN, name, handler, schema=schema, supports_response=response
        )

    hass.services.async_register(
        DOMAIN,
        SERVICE_SYNC_NOW,
        handle_sync_now,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_RUN_THROUGH,
        handle_run_through,
        schema=RUN_THROUGH_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_STOP_RUN_THROUGH,
        handle_stop_run_through,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_PREVIEW,
        handle_preview,
        schema=PREVIEW_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_RELOAD_SCHEDULE,
        handle_reload_schedule,
        schema=RELOAD_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )

    async def started(hass: HomeAssistant) -> None:
        """Once Home Assistant is up, fix today's list and catch up on anything missed."""
        await scheduler.async_rebuild(recover=True)
        syncer.async_start()

    entry.async_on_unload(async_at_started(hass, started))
    entry.async_on_unload(scheduler.async_stop)
    entry.async_on_unload(syncer.async_stop)
    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Removing the integration from a house removes everything it stored there.

    Otherwise the schedule it last ran would come back, and run, the next
    time the integration is added.
    """
    for name in ("state", "sync", "changes", "climate", "push"):
        await Store(hass, 1, f"{DOMAIN}.{name}").async_remove()
    await async_forget_app(hass)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload Ryton Home Automations."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    async_remove_view(hass)
    async_remove_app(hass)
    async_forget_notifier(hass)
    async_forget_assistant_reports(hass)
    siri_bridge = hass.data.pop(DATA_SIRI, None)
    if siri_bridge is not None:
        await siri_bridge.async_stop()
    hass.services.async_remove(DOMAIN, SERVICE_PREVIEW)
    hass.services.async_remove(DOMAIN, SERVICE_RELOAD_SCHEDULE)
    hass.services.async_remove(DOMAIN, SERVICE_RUN_THROUGH)
    hass.services.async_remove(DOMAIN, SERVICE_STOP_RUN_THROUGH)
    hass.services.async_remove(DOMAIN, SERVICE_SYNC_NOW)
    for name in (
        SERVICE_ADD_CHANGE,
        SERVICE_REMOVE_CHANGE,
        SERVICE_LIST_CHANGES,
        SERVICE_SET_ROOM_SCHEDULING,
        SERVICE_SET_AUTO_CLOSE,
        SERVICE_SET_ENTITY_HIDDEN,
        SERVICE_SET_ENTITY_VOICE,
        SERVICE_SET_ENTITY_ROOM,
        SERVICE_DAYS_IN_DATES,
        SERVICE_START_AWAY,
        SERVICE_END_AWAY,
        SERVICE_SET_ENTITY,
        SERVICE_SIRI_STATUS,
        SERVICE_SIRI_TURN_ON,
        SERVICE_SIRI_TURN_OFF,
        SERVICE_SET_ENTITIES,
        SERVICE_ALL_OFF,
        SERVICE_CANCEL_ALL_OFF,
        SERVICE_KEEP_OPEN,
        SERVICE_END_KEEP_OPEN,
        SERVICE_END_HOLD,
        SERVICE_SET_ROOM_NIGHT,
        SERVICE_SUSPEND_CLIMATE,
        SERVICE_RESUME_CLIMATE,
        SERVICE_SET_CLIMATE,
        *APP_SERVICES,
    ):
        hass.services.async_remove(DOMAIN, name)
    return True
