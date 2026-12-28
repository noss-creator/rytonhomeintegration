"""Google Assistant and Alexa: what the house lists and does for our voice server.

The server holds a link an owner made (``app.py``) and asks the house, at
one address, for the devices the link may control, for how they stand, or
to set some. Which devices, how each is described and what a command means
are decided in the engine (``engine/assistants.py``); a device is set by
the house's own way of setting one, as from the app, and never past it.

From candle lighting until havdalah the house refuses, with no setting
(Nosson, 22 December 2026): a command, and how a device stands, a sensor's
reading included. The list of devices alone is still given then, with
nothing of how they stand, so that linking or a refresh of the list on a
Friday night does not leave the assistant with no devices after Shabbos.

Nothing of the server is here (rule 1). Here the house only answers; that
a device changed it tells the server in ``assistant_reports.py``.
"""

from __future__ import annotations

import asyncio
import logging
from ipaddress import ip_address
from typing import Any

from aiohttp import web
from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .engine import assistants
from .view import DATA_VIEW
from .voice import async_is_refused

_LOGGER = logging.getLogger(__name__)

DATA_ASSISTANTS = f"{DOMAIN}_assistants"
URL = "/api/ryton_home_app/assistant"
LOCAL_URL = "/api/ryton_home_app/local"

# An assistant waits a few seconds in all (Alexa: 8, with the server and the
# function in between), so the house answers by then whether or not every
# device has been checked.
ANSWER_WITHIN = 4.0
# How many devices one request may set.
MOST = 50


def _devices(hass: HomeAssistant, scheduler: Any) -> list[dict[str, Any]]:
    """The devices a link may control: what the house offers to voice, less what is hidden from it."""
    from .siri_bridge import DATA_SIRI

    bridge = hass.data.get(DATA_SIRI)
    if bridge is None:
        return []
    hidden_from_voice = set(getattr(scheduler, "hidden_from_voice", None) or ())
    found = assistants.offered(bridge.could_offer(), hidden_from_voice)
    # Locks, fans and media players: for Google, Alexa and the AI assistants, not Siri's bridge.
    from .engine.app_hidden import clean as clean_hidden

    inventory = bridge.syncer.inventory() if getattr(bridge, "syncer", None) is not None else {}
    floors = [*inventory.get("floors", []), {"rooms": inventory.get("rooms_with_no_floor", [])}]
    hidden = clean_hidden(getattr(scheduler, "hidden_in_app", None))["house"]
    left_out = {entity for entity, is_hidden in hidden.items() if is_hidden} | hidden_from_voice

    def attributes(entity_id: str) -> Any:
        state = hass.states.get(entity_id)
        return state.attributes if state is not None else None

    return found + assistants.more_devices(floors, left_out, attributes)


def _stands(hass: HomeAssistant, device: dict[str, Any]) -> dict[str, Any]:
    state = hass.states.get(device["entity_id"])
    return assistants.stands(device, state.state if state else None, state.attributes if state else {})


def _scenes(scheduler: Any) -> list[dict[str, Any]]:
    """The scenes offered; climate's only in a home that runs climate."""
    climate = getattr(scheduler, "climate", None)
    try:
        runs = climate is not None and climate.shown() is not None
    except Exception:  # noqa: BLE001 - a scene left out is better than no list
        runs = False
    return assistants.scenes(bool(runs))


async def async_assistant(
    hass: HomeAssistant, service: str, data: dict[str, Any], user_id: str | None = None
) -> dict[str, Any]:
    """Answer one request of the server's for an assistant.

    ``do`` is ``devices`` (the list, each as described), ``states`` (how
    each stands, or those named in ``ids``) or ``set`` (``commands``, each
    ``id`` and ``do`` with what goes with it). ``ok`` is whether it was
    answered; ``refused`` is so on Shabbos and Yom Tov.
    """
    scheduler = (hass.data.get(DATA_VIEW) or {}).get("scheduler")
    if scheduler is None or scheduler.schedule is None:
        return {"ok": False, "why": "not_ready"}
    do = data.get("do")
    devices = _devices(hass, scheduler)
    if do == "devices":
        return {"ok": True, "devices": [assistants.described(device) for device in devices] + _scenes(scheduler)}
    if do not in ("states", "set"):
        return {"ok": False, "why": "not_understood"}
    if await async_is_refused(hass, scheduler):
        return {"ok": False, "refused": True, "why": "shabbos"}
    by_id = {device["entity_id"]: device for device in devices}
    scene_ids = {scene["id"] for scene in _scenes(scheduler)}
    if do == "states":
        ids = data.get("ids")
        wanted = [one for one in ids if isinstance(one, str)] if isinstance(ids, list) else list(by_id)

        def stands(one: str) -> dict[str, Any]:
            if one in by_id:
                return _stands(hass, by_id[one])
            # A scene is there or not: it has nothing to say of how it stands.
            if one in scene_ids:
                return {"online": True}
            # One that is not offered, or no longer, is told so, and not how it stands.
            return {"online": False, "unknown": True}

        return {"ok": True, "states": {one: stands(one) for one in wanted}}
    commands = data.get("commands")
    if not isinstance(commands, list) or not commands or len(commands) > MOST:
        return {"ok": False, "why": "not_understood"}
    label = assistants.LABELS[service]
    results: list[dict[str, Any]] = []
    running: dict[asyncio.Task[Any], dict[str, Any]] = {}
    for command in commands:
        entity_id = command.get("id") if isinstance(command, dict) else None
        result: dict[str, Any] = {"id": entity_id}
        results.append(result)
        if entity_id in scene_ids:
            # A scene is one of the house's spoken requests, done as when said to the app.
            wanted = assistants.scene_asked(entity_id, command)
            if wanted is None:
                result["result"] = "cannot"
                continue
            from .voice import async_voice

            answer = await async_voice(hass, user_id, wanted[0], wanted[1])
            result["result"] = "done" if answer.get("ok") else "failed"
            if answer.get("ok"):
                result["state"] = {"online": True}
            continue
        device = by_id.get(entity_id) if isinstance(entity_id, str) else None
        if device is None:
            result["result"] = "unknown"
            continue
        if device.get("kind") == "thermostat" and command.get("do") in ("warmer", "cooler"):
            # "Make it warmer", with no temperature said: the room's fine tuning, a degree.
            from .voice import async_voice

            answer = await async_voice(
                hass, user_id, "room_warmer", {"room": device.get("room"), "step": command["do"]}
            )
            result["result"] = "done" if answer.get("ok") else "cannot"
            if result["result"] == "done":
                result["state"] = _stands(hass, device)
            continue
        state = hass.states.get(entity_id)
        if state is None or state.state == "unavailable":
            result["result"] = "offline"
            continue
        may_open = False
        if assistants.opening(device, command):
            # A gate is opened only with the home's PIN, checked here; a garage door never.
            account = hass.data.get(f"{DOMAIN}_app")
            if assistants.amazon_guards(service, device):
                # Alexa asked for its own voice code before it sent this.
                may_open = True
            elif account is None or not assistants.may_open_with_pin(service, device):
                result["result"] = "cannot"
                continue
            else:
                checked = await account.async_check_voice_pin(command.get("pin"))
                if checked != "ok":
                    result["result"] = checked
                    continue
                may_open = True
        action = assistants.asked(device, command, state.attributes, may_open)
        if action is None:
            result["result"] = "cannot"
            continue
        task = hass.async_create_task(scheduler.async_set_entity(device["room"], entity_id, action, label=label))
        running[task] = result
    if running:
        # The house goes on setting and checking whatever is not done by then.
        await asyncio.wait(running, timeout=ANSWER_WITHIN)
    for task, result in running.items():
        if not task.done():
            result["result"] = "sent"
        elif task.cancelled() or task.exception() is not None:
            _LOGGER.debug("A command by voice for %s was not carried out", result["id"], exc_info=task.exception())
            result["result"] = "failed"
        else:
            result["result"] = "done" if (task.result() or {}).get("ok") else "failed"
        if result["result"] != "failed":
            result["state"] = _stands(hass, by_id[result["id"]])
    return {"ok": True, "results": results}


class _AssistantView(HomeAssistantView):
    """One request of our voice server's, with the key of an owner's link."""

    url = URL
    name = "api:ryton_home_app:assistant"
    requires_auth = True

    async def post(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app[KEY_HASS]
        user = request.get("hass_user")
        account = hass.data.get(f"{DOMAIN}_app")
        # Only a link's own key: a phone's key, or anyone else's, is turned away.
        service = (
            account.link_of(user.id, request.get("hass_refresh_token_id"))
            if account is not None and user is not None
            else None
        )
        if service is None:
            return self.json({"ok": False, "why": "not_a_link"}, status_code=403)
        try:
            data = await request.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            return self.json({"ok": False, "why": "not_understood"}, status_code=400)
        answer = await async_assistant(hass, service, data, user.id)
        if service == assistants.GOOGLE and data.get("do") == "devices" and answer.get("ok"):
            local = await _async_local(hass, account.local_key_of(request.get("hass_refresh_token_id")))
            if local is not None:
                answer = {**answer, "local": local}
        return self.json(answer, headers={"Cache-Control": "no-store"})


async def _async_local(hass: HomeAssistant, key: str | None) -> dict[str, Any] | None:
    """How a Google speaker in the home reaches the house on the home's own network.

    Google's local fulfillment (VOICE_PLAN.md, step 12): the speaker finds
    Home Assistant on the network and sends a command straight to it. It
    speaks only plain HTTP there, so a house that serves HTTPS on its own
    port offers nothing, and everything goes by the server as before.
    """
    http = hass.http
    if key is None or http is None or getattr(http, "ssl_certificate", None):
        return None
    from homeassistant.helpers import instance_id

    return {"uuid": await instance_id.async_get(hass), "port": http.server_port, "key": key}


def _is_in_the_home(remote: str | None) -> bool:
    try:
        address = ip_address(remote or "")
    except ValueError:
        return False
    return address.is_private or address.is_loopback or address.is_link_local


class _LocalView(HomeAssistantView):
    """One request of a Google speaker in the home, with a link's local key.

    Only from the home's own network, only how devices stand and setting
    them, and through the same code as a request by the server: it refuses
    on Shabbos and Yom Tov alike, and a gate is not opened without the PIN.
    """

    url = LOCAL_URL
    name = "api:ryton_home_app:local"
    requires_auth = False
    cors_allowed = False

    async def post(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app[KEY_HASS]
        account = hass.data.get(f"{DOMAIN}_app")
        said = request.headers.get("Authorization", "")
        key = said[7:].strip() if said.lower().startswith("bearer ") else None
        # A request that came through a proxy, as from outside the home, is not from the home.
        from_home = _is_in_the_home(request.remote) and "X-Forwarded-For" not in request.headers
        found = await account.async_link_by_local_key(key) if account is not None and from_home else None
        if found is None:
            return self.json({"ok": False, "why": "not_a_link"}, status_code=403)
        user_id, service = found
        try:
            data = await request.json()
        except ValueError:
            data = None
        if not isinstance(data, dict) or data.get("do") not in ("states", "set"):
            return self.json({"ok": False, "why": "not_understood"}, status_code=400)
        answer = await async_assistant(hass, service, data, user_id)
        return self.json(answer, headers={"Cache-Control": "no-store"})


def async_setup_assistants(hass: HomeAssistant) -> None:
    """Offer the address. It is added once and finds the house when called."""
    # A Home Assistant with no web server, as in some tests, has nothing to add it to.
    if hass.http is None or hass.data.get(DATA_ASSISTANTS):
        return
    hass.http.register_view(_AssistantView())
    hass.http.register_view(_LocalView())
    hass.data[DATA_ASSISTANTS] = True


__all__ = ["URL", "async_assistant", "async_setup_assistants"]
