"""The app's notifications, sent by the house (APP_PLAN.md, "Notifications").

The house sends them straight to Expo's push service, with nothing secret in
it: a phone's push address is all it takes. The app gives the house that
address when it signs in, and keeps its notification settings here, for that
phone only. With no internet nothing is sent, and the schedule runs all the
same (rule 2): sending is never waited for by anything else.

What each reminder says and when is worked out in ``engine/notify.py`` and
fixed with the day's list (rule 8). A phone that asks for it has its
notifications kept back from candle lighting until havdalah.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp
import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_point_in_time
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .calendar_reader import async_read_calendar
from .const import DOMAIN
from .engine import notify
from .engine.preview import LOOK_AHEAD_DAYS, LOOK_BACK_DAYS

_LOGGER = logging.getLogger(__name__)

DATA_NOTIFIER = f"{DOMAIN}_notifier"
STORE_NAME = f"{DOMAIN}.push"
# Expo's push service. It takes a phone's push address and nothing else.
PUSH_URL = "https://exp.host/--/api/v2/push/send"
TIMEOUT_SECONDS = 20
# The most kept back over Shabbos and Yom Tov for one phone; the oldest go first.
MOST_HELD = 40


class Notifier:
    """Keeps each phone's push address and settings, and sends what is due."""

    def __init__(self, hass: HomeAssistant, scheduler: Any, version: str) -> None:
        self.hass = hass
        self.scheduler = scheduler
        self.version = version
        self._store: Store[dict[str, Any]] = Store(hass, 1, STORE_NAME)
        # phones: by the phone's own token id in Home Assistant, its push
        # address and settings. held: what waits for havdalah. sent: the
        # reminders already sent, as "date|phone|notification".
        self._kept: dict[str, Any] = {"phones": {}, "held": [], "sent": [], "version": version}
        self._timers: list[CALLBACK_TYPE] = []
        self._held_timer: CALLBACK_TYPE | None = None
        self._calendar: Any = None

    # --- what is kept -------------------------------------------------------

    async def async_load(self) -> None:
        kept = await self._store.async_load()
        was = None
        if isinstance(kept, dict):
            was = kept.get("version")
            self._kept = {
                "phones": kept.get("phones") if isinstance(kept.get("phones"), dict) else {},
                "held": kept.get("held") if isinstance(kept.get("held"), list) else [],
                "sent": kept.get("sent") if isinstance(kept.get("sent"), list) else [],
                "suspended_since": kept.get("suspended_since")
                if isinstance(kept.get("suspended_since"), dict)
                else {},
                "version": self.version,
            }
        if was is not None and was != self.version:
            await self._async_save()
            self.said(
                "integration_updated",
                "Your Ryton Home hub was updated",
                f"It is now on version {self.version}.",
            )

    async def _async_save(self) -> None:
        await self._store.async_save(self._kept)

    def _phone(self, phone_id: str) -> dict[str, Any]:
        return self._kept["phones"].setdefault(phone_id, {"token": None, "settings": {}})

    def _living(self) -> dict[str, dict[str, Any]]:
        """The phones still signed in. One signed out is forgotten, with what was kept back for it."""
        phones = self._kept["phones"]
        gone = [phone_id for phone_id in phones if self.hass.auth.async_get_refresh_token(phone_id) is None]
        for phone_id in gone:
            phones.pop(phone_id, None)
        if gone:
            self._kept["held"] = [one for one in self._kept["held"] if one.get("phone") not in gone]
        return phones

    async def async_set_address(self, phone_id: str, token: str | None) -> None:
        """A phone's push address, or None where it wants none."""
        self._phone(phone_id)["token"] = token
        await self._async_save()
        await self.async_fix(self._calendar)

    async def async_set_settings(self, phone_id: str, settings: Any) -> dict[str, Any]:
        self._phone(phone_id)["settings"] = notify.clean(settings)
        await self._async_save()
        await self.async_fix(self._calendar)
        return self.described(phone_id)

    def described(self, phone_id: str) -> dict[str, Any]:
        """The notifications with this phone's settings, and whether the house has its address."""
        phone = self._kept["phones"].get(phone_id) or {}
        return {**notify.described(phone.get("settings")), "registered": bool(phone.get("token"))}

    # --- the reminders, fixed with the day's list ---------------------------

    async def async_fix(self, calendar: Any) -> None:
        """Fix each phone's reminders for today. Called whenever the day's lists are fixed."""
        self._cancel()
        if calendar is not None:
            self._calendar = calendar
        scheduler = self.scheduler
        if self._calendar is None or scheduler.schedule is None:
            return
        tz = ZoneInfo(self.hass.config.time_zone)
        now = dt_util.now()
        lists = list(scheduler.day_lists)
        today_list = lists[-1] if lists else None
        if today_list is None:
            return
        today = today_list.date
        days = {today.isoformat()}
        self._kept["sent"] = [key for key in self._kept["sent"] if key.split("|", 1)[0] in days]
        # The coming days' lists, for the oven's times in the summaries: only where an oven is named.
        coming: list[Any] = []
        settings = scheduler.schedule.get("settings") or {}
        if isinstance(settings, dict) and settings.get("oven"):
            try:
                coming = list(await scheduler.async_day_lists(today + timedelta(days=1), today + timedelta(days=5)))
            except Exception:  # noqa: BLE001 - the summary is sent without the oven's times
                coming = []
        # The rooms' names, for a reminder that says which room's change it is.
        areas = ar.async_get(self.hass)
        rooms = {area.id: area.name for area in areas.async_list_areas()}
        for phone_id, phone in self._living().items():
            if not phone.get("token"):
                continue
            try:
                due = notify.reminders(
                    phone.get("settings"),
                    schedule=scheduler.schedule,
                    today=today,
                    source=self._calendar,
                    tz=tz,
                    today_list=today_list,
                    tomorrow_list=scheduler.next_day,
                    changes=scheduler.changes,
                    coming=coming,
                    names=rooms,
                )
            except Exception:  # noqa: BLE001 - a reminder must never stop the schedule
                _LOGGER.exception("The reminders could not be worked out")
                continue
            due = [*due, *self._suspended_due(phone, today, tz)]
            for reminder in due:
                key = f"{today.isoformat()}|{phone_id}|{reminder.id}"
                if key in self._kept["sent"]:
                    continue
                if reminder.at <= now:
                    # Vacation mode ending at the day rollover is fixed in the very list that
                    # starts then: it is sent now. Anything else whose time has passed is not.
                    late = (now - reminder.at).total_seconds()
                    if reminder.id == "away_ended" and late < 180 and reminder.at.second == 0:
                        self._kept["sent"].append(key)
                        self.hass.async_create_task(
                            self._async_deliver([phone_id], reminder.title, reminder.body, reminder.id)
                        )
                    continue
                self._timers.append(
                    async_track_point_in_time(self.hass, self._fire(phone_id, key, reminder), reminder.at)
                )
        self._watch_held()

    def _suspended_due(self, phone: dict[str, Any], today: Any, tz: ZoneInfo) -> list[notify.Reminder]:
        """A climate device the client suspended and left so for the phone's number of days.

        The house keeps the day each was first seen suspended; one resumed is forgotten.
        """
        try:
            suspended = set(self.scheduler.climate.kept.suspended)
        except Exception:  # noqa: BLE001 - a house with no climate has none
            suspended = set()
        since = self._kept.setdefault("suspended_since", {})
        for entity_id in list(since):
            if entity_id not in suspended:
                since.pop(entity_id)
        for entity_id in suspended:
            since.setdefault(entity_id, today.isoformat())
        item = notify.clean(phone.get("settings"))["items"]["climate_suspended"]
        clock = notify._clock(notify.KINDS["climate_suspended"].fixed)  # noqa: SLF001
        if not item["on"] or clock is None:
            return []
        long = [
            entity_id
            for entity_id, first in since.items()
            if (today - datetime.fromisoformat(first).date()).days == int(item["days"])
        ]
        if not long:
            return []
        names = [
            (state.name if (state := self.hass.states.get(entity_id)) else entity_id) for entity_id in long
        ]
        return [
            notify.Reminder(
                "climate_suspended",
                datetime.combine(today, clock, tz),
                "Climate is still suspended",
                notify.listed(f"Paused for {item['days']} days: ", names, " Tap to resume."),
            )
        ]

    def _fire(self, phone_id: str, key: str, reminder: notify.Reminder):
        async def fire(_now: datetime) -> None:
            if key in self._kept["sent"]:
                return
            self._kept["sent"].append(key)
            await self._async_deliver([phone_id], reminder.title, reminder.body, reminder.id)

        return fire

    # --- as it happens ------------------------------------------------------

    @callback
    def said(self, kind: str, title: str, body: str) -> None:
        """Send one that is sent as it happens, to the phones that have it on. Never waited for."""
        phones = [
            phone_id
            for phone_id, phone in self._living().items()
            if phone.get("token") and notify.clean(phone.get("settings"))["items"].get(kind, {}).get("on")
        ]
        if phones:
            self.hass.async_create_task(self._async_deliver(phones, title, body, kind))

    @callback
    def problem(self, message: str) -> None:
        """A problem the house reported: its first line is the title, the rest what it says."""
        first, _, rest = message.partition("\n")
        # The first line says what went wrong; what follows it is cut to what an iPhone shows.
        self.said(notify.problem_kind(message), "Ryton Home: a problem", notify.clipped(f"{first} {rest}"))

    # --- sending, and keeping back over Shabbos and Yom Tov -----------------

    async def _async_deliver(self, phone_ids: list[str], title: str, body: str, kind: str | None = None) -> None:
        now = dt_util.now()
        until = None
        if self._calendar is not None and self.scheduler.schedule is not None:
            try:
                until = notify.held_until(now, self.scheduler.schedule, self._calendar)
            except Exception:  # noqa: BLE001 - where it cannot be told, it is sent
                until = None
        send: list[str] = []
        for phone_id in phone_ids:
            phone = self._kept["phones"].get(phone_id)
            if not phone or not phone.get("token"):
                continue
            if until is not None and notify.clean(phone.get("settings"))["hold"]:
                self._kept["held"].append(
                    {"phone": phone_id, "title": title, "body": body, "kind": kind, "until": until.isoformat()}
                )
            else:
                send.append(phone_id)
        if len(self._kept["held"]) > MOST_HELD * max(1, len(self._kept["phones"])):
            self._kept["held"] = self._kept["held"][-MOST_HELD * max(1, len(self._kept["phones"])) :]
        await self._async_save()
        self._watch_held()
        await self._async_push([(phone_id, title, body, kind) for phone_id in send])

    async def async_test(self, phone_id: str, kind: Any) -> str:
        """Send this phone a test of one notification, now (Nosson, 16 December 2026).

        It goes whether or not that notification is switched on, and is not
        held over Shabbos. Answers "sent", "no_address" where the phone has
        not turned notifications on, or "unknown".
        """
        words = notify.sample(kind)
        if words is None:
            return "unknown"
        phone = self._kept["phones"].get(phone_id) or {}
        if not phone.get("token"):
            return "no_address"
        if kind == "shabbos_summary":
            # The summary's test is the real one: this week's own times and meals. The other
            # tests are made-up examples (Nosson, 16 December 2026).
            try:
                words = await self._async_real_summary(phone) or words
            except Exception:  # noqa: BLE001 - the test is still sent, as the example
                _LOGGER.exception("The summary's test could not be read from the home's days")
        await self._async_push([(phone_id, words[0], words[1], kind)])
        return "sent"

    async def _async_real_summary(self, phone: dict[str, Any]) -> tuple[str, str] | None:
        """The next summary as this phone will really get it, or None where it cannot be told."""
        scheduler = self.scheduler
        lists = list(scheduler.day_lists)
        if scheduler.schedule is None or not lists:
            return None
        tz = ZoneInfo(self.hass.config.time_zone)
        today = lists[-1].date
        # A Shabbos is never more than a week off; two more days for a summary sent on Wednesday.
        last = today + timedelta(days=10)
        found = list(await scheduler.async_day_lists(today, last))
        if not found:
            return None
        calendar = await async_read_calendar(
            self.hass, today - timedelta(days=LOOK_BACK_DAYS), last + timedelta(days=LOOK_AHEAD_DAYS)
        )
        due = await self.hass.async_add_executor_job(
            lambda: notify.next_summary(
                phone.get("settings"),
                schedule=scheduler.schedule,
                lists=found,
                source=calendar,
                tz=tz,
                changes=scheduler.changes,
            )
        )
        if due is None:
            return None
        # Only what the real one will say: no line about when it is sent (Nosson, 16 December 2026).
        return f"Test: {due.title}", due.body

    def _watch_held(self) -> None:
        """One timer for the earliest moment something kept back is due."""
        if self._held_timer is not None:
            self._held_timer()
            self._held_timer = None
        moments = [dt_util.parse_datetime(str(one.get("until"))) for one in self._kept["held"]]
        moments = [moment for moment in moments if moment is not None]
        if not moments:
            return
        self._held_timer = async_track_point_in_time(self.hass, self._release, max(min(moments), dt_util.now()))

    async def _release(self, now: datetime) -> None:
        """After havdalah: what was kept back is sent."""
        self._held_timer = None
        due, later = [], []
        for one in self._kept["held"]:
            moment = dt_util.parse_datetime(str(one.get("until")))
            (due if moment is None or moment <= now else later).append(one)
        self._kept["held"] = later
        await self._async_save()
        self._watch_held()
        await self._async_push([(one["phone"], one["title"], one["body"], one.get("kind")) for one in due])

    async def _async_push(self, messages: list[tuple[str, str, str, str | None]]) -> None:
        """Hand the messages to Expo's push service. A failure is logged and nothing else.

        Each carries which notification it is and where the app opens when it
        is tapped (Nosson, 16 December 2026): nothing of the home is in that.
        """
        sending = []
        for phone_id, title, body, kind in messages:
            token = (self._kept["phones"].get(phone_id) or {}).get("token")
            if token:
                where = notify.opens(kind)
                sending.append(
                    (
                        phone_id,
                        {
                            "to": token,
                            "title": title,
                            # Never longer than an iPhone shows without opening it (Nosson, 16 December 2026).
                            "body": notify.clipped(body),
                            "sound": "default",
                            **({"data": {"kind": kind, "open": where}} if kind and where else {}),
                        },
                    )
                )
        if not sending:
            return
        try:
            session = async_get_clientsession(self.hass)
            async with asyncio.timeout(TIMEOUT_SECONDS):
                async with session.post(PUSH_URL, json=[message for _, message in sending]) as response:
                    answer = await response.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            _LOGGER.warning("A notification could not be sent: %s", err)
            return
        # An address the phone no longer has is forgotten: the app gives a new one when it next opens.
        results = answer.get("data") if isinstance(answer, dict) else None
        dropped = False
        if isinstance(results, list):
            for (phone_id, _), result in zip(sending, results):
                details = result.get("details") if isinstance(result, dict) else None
                if isinstance(details, dict) and details.get("error") == "DeviceNotRegistered":
                    self._phone(phone_id)["token"] = None
                    dropped = True
        if dropped:
            await self._async_save()

    def _cancel(self) -> None:
        for cancel in self._timers:
            cancel()
        self._timers = []

    def stop(self) -> None:
        self._cancel()
        if self._held_timer is not None:
            self._held_timer()
            self._held_timer = None


# --- what the app asks ------------------------------------------------------------


def _mine(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]):
    """The notifier and this phone's id, for a phone signed in to the app; an error is sent otherwise."""
    notifier: Notifier | None = hass.data.get(DATA_NOTIFIER)
    app = hass.data.get(f"{DOMAIN}_app")
    phone_id = connection.refresh_token_id
    if notifier is None or app is None:
        connection.send_error(msg["id"], "not_ready", "The house is not ready yet.")
        return None
    if phone_id is None or app.person_of(connection.user.id if connection.user else None) is None:
        connection.send_error(msg["id"], "not_the_app", "This is for a phone signed in to the app.")
        return None
    return notifier, phone_id


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/app/notifications"})
@callback
def ws_notifications(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """The notifications there are, with this phone's settings."""
    found = _mine(hass, connection, msg)
    if found:
        connection.send_result(msg["id"], found[0].described(found[1]))


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/app/set_notifications",
        vol.Optional("settings"): dict,
        # The phone's push address, as "ExponentPushToken[...]"; None where it wants none.
        vol.Optional("address"): vol.Any(None, vol.All(str, vol.Length(max=300))),
    }
)
@websocket_api.async_response
async def ws_set_notifications(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """This phone's settings, its push address, or both."""
    found = _mine(hass, connection, msg)
    if not found:
        return
    notifier, phone_id = found
    if "address" in msg:
        await notifier.async_set_address(phone_id, msg["address"])
    if "settings" in msg:
        await notifier.async_set_settings(phone_id, msg["settings"])
    connection.send_result(msg["id"], notifier.described(phone_id))


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/app/test_notification", vol.Required("kind"): str}
)
@websocket_api.async_response
async def ws_test_notification(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """A test of one notification, sent to this phone at once."""
    found = _mine(hass, connection, msg)
    if not found:
        return
    notifier, phone_id = found
    connection.send_result(msg["id"], {"result": await notifier.async_test(phone_id, msg["kind"])})


async def async_setup_notifier(hass: HomeAssistant, scheduler: Any, version: str) -> Notifier:
    notifier = Notifier(hass, scheduler, version)
    await notifier.async_load()
    hass.data[DATA_NOTIFIER] = notifier
    scheduler.notifier = notifier
    websocket_api.async_register_command(hass, ws_notifications)
    websocket_api.async_register_command(hass, ws_set_notifications)
    websocket_api.async_register_command(hass, ws_test_notification)
    return notifier


def async_forget_notifier(hass: HomeAssistant) -> None:
    notifier: Notifier | None = hass.data.pop(DATA_NOTIFIER, None)
    if notifier is not None:
        notifier.stop()
