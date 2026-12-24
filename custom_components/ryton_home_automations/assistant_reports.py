"""Telling our voice server that a device changed, so that Google Home shows it at once.

Google requires an integration to say when a device changes (Report State)
and when the list of devices does (Request Sync). The house tells the
server only WHICH devices changed, and that the list did; the server then
asks the house how they stand, with the link's own key, as for any request.
So what an assistant is told always comes from the house's own answer.

Each message is signed with the link's own key, which only this house and
the server hold (rule 6). Nothing of the server is here but its address
(rule 1). Sending is never waited for, and nothing depends on it (rule 2):
with no internet the house runs as always and Google asks when it needs to.
From candle lighting until havdalah nothing is sent of how a device stands.
A home with no link sends nothing at all, and listens and waits for nothing:
its timers and its listener are there only while a link is.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any

from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .engine import assistants

_LOGGER = logging.getLogger(__name__)

DATA_REPORTS = f"{DOMAIN}_assistant_reports"
REPORT_URL = "https://voice.rytonho.me/report"
# Changes are gathered for a moment, so a room's lights going off are one message.
GATHER_SECONDS = 3.0
LIST_EVERY = timedelta(minutes=15)
TIMEOUT_SECONDS = 15
# After a start the list is looked at once the house has settled.
FIRST_LIST_SECONDS = 120.0


class AssistantReports:
    def __init__(self, hass: HomeAssistant, scheduler: Any, account: Any) -> None:
        self.hass = hass
        self._scheduler = scheduler
        self._account = account
        self._ids: set[str] = set()
        self._changed: set[str] = set()
        self._gathering: Any = None
        self._listed: str | None = None
        self._stops: list[Any] = []
        self._tasks: set[asyncio.Task[Any]] = set()

    async def async_refresh(self, soon: bool = False) -> None:
        """Listen while the home has a link, and not otherwise. Called at the start and when a link is made."""
        try:
            linked = bool(await self._account.async_link_keys())
        except Exception:  # noqa: BLE001 - a report is never worth a problem in the house
            _LOGGER.debug("The links could not be read for the voice server", exc_info=True)
            return
        if not linked:
            self.stop()
            return
        if not self._stops:
            self._stops.append(self.hass.bus.async_listen(EVENT_STATE_CHANGED, self._changed_state))
            self._stops.append(async_track_time_interval(self.hass, self._look_at_list, LIST_EVERY))
            # After a start the list is looked at once the house has settled; after a linking, at once.
            if soon:
                self._run(self._async_list())
            else:
                self._stops.append(async_call_later(self.hass, FIRST_LIST_SECONDS, self._look_at_list))

    def stop(self) -> None:
        for stop in self._stops:
            stop()
        self._stops.clear()
        if self._gathering is not None:
            self._gathering()
            self._gathering = None
        self._ids = set()
        self._changed = set()
        self._listed = None

    def forget(self) -> None:
        self.stop()
        for task in list(self._tasks):
            task.cancel()

    def _devices(self) -> list[dict[str, Any]]:
        from .assistants import _devices, _scenes

        if self._scheduler.schedule is None:
            return []
        devices = _devices(self.hass, self._scheduler)
        self._ids = {device["entity_id"] for device in devices}
        return [assistants.described(device) for device in devices] + _scenes(self._scheduler)

    @callback
    def _changed_state(self, event: Event) -> None:
        entity_id = event.data.get("entity_id")
        if entity_id not in self._ids:
            return
        old, new = event.data.get("old_state"), event.data.get("new_state")
        if old is not None and new is not None and old.state == new.state and old.attributes == new.attributes:
            return
        self._changed.add(entity_id)
        if self._gathering is None:
            self._gathering = async_call_later(self.hass, GATHER_SECONDS, self._gathered)

    @callback
    def _gathered(self, _now: Any) -> None:
        self._gathering = None
        ids, self._changed = sorted(self._changed)[: assistants.REPORT_MOST], set()
        if ids:
            self._run(self._async_send(ids=ids))

    @callback
    def _look_at_list(self, _now: Any) -> None:
        self._run(self._async_list())

    def _run(self, coroutine: Any) -> None:
        task = self.hass.async_create_background_task(coroutine, "ryton assistant report")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _async_list(self) -> None:
        try:
            if not await self._account.async_link_keys():
                # The last link was ended: nothing more is listened or waited for.
                self.stop()
                return
            listed = assistants.list_mark(self._devices())
        except Exception:  # noqa: BLE001 - a report is never worth a problem in the house
            _LOGGER.debug("The devices could not be listed for the voice server", exc_info=True)
            return
        if listed != self._listed:
            self._listed = listed
            await self._async_send(listed=True)

    async def _async_send(self, ids: list[str] | None = None, listed: bool = False) -> None:
        try:
            keys = await self._account.async_link_keys()
            if not keys:
                return
            if not listed:
                from .voice import async_is_refused

                if await async_is_refused(self.hass, self._scheduler):
                    return
            session = async_get_clientsession(self.hass)
            at = int(dt_util.utcnow().timestamp() * 1000)
            for service, key in keys:
                text = assistants.report_text(self._account.house_id, service, at, ids=ids, listed=listed)
                async with asyncio.timeout(TIMEOUT_SECONDS):
                    async with session.post(
                        REPORT_URL,
                        data=text.encode(),
                        headers={"Content-Type": "application/json", "X-Ryton-Signature": assistants.signature(key, text)},
                    ) as response:
                        if response.status >= 400:
                            _LOGGER.debug("The voice server answered a report with %s", response.status)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - never waited for, never a problem in the house (rule 2)
            _LOGGER.debug("A report did not reach the voice server", exc_info=True)


async def async_setup_assistant_reports(hass: HomeAssistant, scheduler: Any, account: Any) -> AssistantReports:
    reports = AssistantReports(hass, scheduler, account)
    hass.data[DATA_REPORTS] = reports
    await reports.async_refresh()
    return reports


def async_forget_assistant_reports(hass: HomeAssistant) -> None:
    reports = hass.data.pop(DATA_REPORTS, None)
    if reports is not None:
        reports.forget()
