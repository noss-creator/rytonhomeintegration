"""One thing asked of the house by voice: a Siri Shortcut in the app, later Alexa's "ask Ryton Home".

A phone sends what was asked by its name (``do``) with what goes with it,
signed in as its own person of the home. The house refuses everything from
candle lighting until havdalah, with no setting (Nosson, 22 December 2026),
runs its own service for it as the app would, and answers in words for the
assistant to say. What is done and what is said is decided in the engine
(``engine/voice.py``); nothing here works out a time or a kind of day.

The address is an ordinary web address of Home Assistant's, not a websocket
command, because a shortcut runs in the background for a few seconds and
makes one request.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import voluptuous as vol
from aiohttp import web
from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from .calendar_reader import async_read_calendar
from .const import DOMAIN
from .engine import siri, voice_app
from .engine.rest import rest_now
from .engine.voice import DOES, NOT_READY, NOT_UNDERSTOOD, REFUSED, choices, plan, said_after
from .view import DATA_VIEW, async_rest_now, async_view_data

_LOGGER = logging.getLogger(__name__)

DATA_VOICE = f"{DOMAIN}_voice"
URL = "/api/ryton_home_app/voice"

COULD_NOT = "Your home couldn't do that."


async def async_is_refused(hass: HomeAssistant, scheduler: Any) -> bool:
    """Whether it is Shabbos or Yom Tov now, by the house's own word (rules 3 and 5).

    A house that cannot tell refuses: it does not act as if it were not.
    """
    now = dt_util.now()
    try:
        # From yesterday: the night that began then is looked at too.
        calendar = await async_read_calendar(
            hass, now.date() - timedelta(days=1), now.date() + timedelta(days=6)
        )
        found = rest_now(now, scheduler.schedule, calendar)
    except Exception:  # noqa: BLE001 - then every command is refused
        _LOGGER.debug("It could not be worked out whether it is Shabbos", exc_info=True)
        return True
    # On an early week Shabbos starts in the house before candle lighting.
    today = now.astimezone(ZoneInfo(hass.config.time_zone)).date()
    early = next(
        (
            day_list.shabbos_start
            for day_list in scheduler.day_lists
            if day_list.date == today and today.weekday() == 4
        ),
        None,
    )
    return siri.is_refused(now, siri.with_shabbos_start(found, early))


async def async_voice(hass: HomeAssistant, user_id: str | None, do: Any, given: Any) -> dict[str, Any]:
    """Do what was asked by voice and answer with the words to say.

    ``ok`` is whether it was done or answered; ``refused`` is so on Shabbos
    and Yom Tov. The words are always there.
    """
    scheduler = (hass.data.get(DATA_VIEW) or {}).get("scheduler")
    if scheduler is None or scheduler.schedule is None:
        return {"ok": False, "say": NOT_READY}
    if await async_is_refused(hass, scheduler):
        return {"ok": False, "refused": True, "say": REFUSED}
    given = given if isinstance(given, dict) else {}
    view = await async_view_data(hass, 8, user_id=user_id)
    if do == "choices":
        return {"ok": True, "say": "", **choices(view)}
    if do == "look":
        return await _async_look(hass, user_id, given, view)
    if do == "request":
        return await _async_request(hass, user_id, given)
    if do not in DOES:
        return {"ok": False, "say": NOT_UNDERSTOOD}
    if do in ("device", "device_for"):
        # A device is asked for by its name: the ones offered to voice, each with how it stands.
        from .assistants import _devices, _stands
        from .engine import assistants as described

        view = {
            **view,
            "voice_devices": [
                {**described.described(device), "room_id": device.get("room"), "stands": _stands(hass, device)}
                for device in _devices(hass, scheduler)
            ],
        }
    planned = plan(do, given, view, await async_rest_now(hass))
    service = planned.get("service")
    if not service:
        return {"ok": True, "say": planned["say"]}
    # What is said back first is done only once the person said yes.
    if planned.get("confirm") and not given.get("confirmed"):
        return {"ok": True, "confirm": True, "say": planned["confirm"]}
    try:
        # What gives way first, as a change this one takes the place of.
        for first in planned.get("before") or ():
            await hass.services.async_call(
                DOMAIN,
                first["service"],
                first.get("data") or {},
                blocking=True,
                return_response=True,
                context=Context(user_id=user_id),
            )
        answer = await hass.services.async_call(
            DOMAIN,
            service,
            planned.get("data") or {},
            blocking=True,
            return_response=True,
            context=Context(user_id=user_id),
        )
    except HomeAssistantError as err:
        _LOGGER.debug("Asked by voice and not done: %s (%s)", do, err)
        return {"ok": False, "say": COULD_NOT}
    return {"ok": True, "done": True, "say": said_after(planned, answer)}


def _kind_of(hass: HomeAssistant, entity_id: str) -> str | None:
    """What an entity is, where an assistant is held back on it."""
    domain = entity_id.split(".", 1)[0]
    if domain == "lock":
        return voice_app.LOCK
    if domain == "alarm_control_panel":
        return voice_app.ALARM
    if domain == "cover":
        state = hass.states.get(entity_id)
        kind = state.attributes.get("device_class") if state else None
        return {"garage": voice_app.GARAGE, "gate": voice_app.GATE}.get(kind)
    return None


async def _async_look(
    hass: HomeAssistant, user_id: str | None, given: dict[str, Any], view: dict[str, Any]
) -> dict[str, Any]:
    """What the app's pages show, for an AI assistant (Nosson, 28 December 2026)."""
    what = given.get("what")
    if what == "history_entry":
        scheduler = (hass.data.get(DATA_VIEW) or {}).get("scheduler")
        found = next((one for one in scheduler.history if one.get("id") == given.get("entry")), None)
        return {"ok": found is not None, "say": "" if found else "There is no such line.", "data": found}
    if what == "day":
        try:
            first = date.fromisoformat(str(given.get("date")))
        except ValueError:
            return {"ok": False, "say": "Give the date as YYYY-MM-DD."}
        view = await async_view_data(hass, 1, first=first, user_id=user_id)
    found = voice_app.pick(what, given, view, lambda entity_id: _kind_of(hass, entity_id))
    if found is None:
        return {"ok": False, "say": "The home has nothing by that name to show."}
    return {"ok": True, "say": "", "data": found}


async def _async_request(hass: HomeAssistant, user_id: str | None, given: dict[str, Any]) -> dict[str, Any]:
    """One of the app's own requests, for an AI assistant, after the guard has looked through it."""
    service, data = given.get("service"), given.get("data")
    data = data if isinstance(data, dict) else {}
    checked = voice_app.guard(service, data, lambda entity_id: _kind_of(hass, entity_id))
    if not checked["ok"]:
        return {"ok": False, "say": checked["say"]}
    if checked["pin"]:
        account = hass.data.get(f"{DOMAIN}_app")
        answer = await account.async_check_voice_pin(given.get("pin")) if account is not None else "pin_unset"
        if answer != "ok":
            words = {
                "pin_unset": "The home has no gate PIN yet. An owner sets one in the Ryton Home app, under Voice control.",
                "pin_needed": voice_app.NEEDS_PIN,
                "pin_wrong": "That is not the home's gate PIN.",
            }
            return {"ok": False, "pin": answer, "say": words.get(answer, voice_app.NEEDS_PIN)}
    if checked["heavy"] and not given.get("confirmed"):
        return {"ok": True, "confirm": True, "say": voice_app.ASK_FIRST}
    try:
        answer = await hass.services.async_call(
            DOMAIN, service, data, blocking=True, return_response=True, context=Context(user_id=user_id)
        )
    except vol.Invalid as err:
        return {"ok": False, "say": f"The home did not understand that: {str(err)[:300]}"}
    except HomeAssistantError as err:
        _LOGGER.debug("Asked by an assistant and not done: %s (%s)", service, err)
        return {"ok": False, "say": f"{COULD_NOT} {str(err)[:300]}"}
    return {"ok": True, "done": True, "say": "Done.", "data": answer}


class _VoiceView(HomeAssistantView):
    """One request by voice, from a signed-in person of the home."""

    url = URL
    name = "api:ryton_home_app:voice"
    requires_auth = True

    async def post(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app[KEY_HASS]
        user = request.get("hass_user")
        account = hass.data.get(f"{DOMAIN}_app")
        person = account.person_of(user.id) if account is not None and user is not None else None
        # A person of the home's app, or the house's administrator; nobody else.
        if user is None or (person is None and not user.is_admin):
            return self.json({"ok": False, "say": COULD_NOT}, status_code=403)
        try:
            data = await request.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            return self.json({"ok": False, "say": NOT_UNDERSTOOD}, status_code=400)
        answer = await async_voice(hass, user.id, data.get("do"), data.get("given"))
        return self.json(answer, headers={"Cache-Control": "no-store"})


def async_setup_voice(hass: HomeAssistant) -> None:
    """Offer the address. It is added once and finds the house when called."""
    # A Home Assistant with no web server, as in some tests, has nothing to add it to.
    if hass.http is None or hass.data.get(DATA_VOICE):
        return
    hass.http.register_view(_VoiceView())
    hass.data[DATA_VOICE] = True


__all__ = ["URL", "async_is_refused", "async_setup_voice", "async_voice"]
