"""The house's own HomeKit bridge, for Siri (Nosson, 22 December 2026).

Siri controls only what is in Apple's Home app. The house offers its devices
there itself, so that a command by voice is set as one from the app is: by
the house's own way of setting a device, three tries, a line in History, and
refused on Shabbos and Yom Tov.

It runs in the house and reaches nothing outside it: no server, no account,
no review. It is off until it is turned on, and then stays on.

What is offered, what a command means and when one is refused is decided in
``engine/siri.py``. This file is the part that talks to Home Assistant and to
HomeKit (the HAP-python library, which Home Assistant installs).

Offered: lights, switches, shades, thermostats, gates and garage doors, and
the sensors Apple's Home app has a kind for.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import socket
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .calendar_reader import async_read_calendar
from .const import DOMAIN
from .engine import siri
from .engine.app_hidden import clean as clean_hidden
from .engine.rest import rest_now

_LOGGER = logging.getLogger(__name__)

DATA_SIRI = f"{DOMAIN}_siri"
STORAGE_KEY = f"{DOMAIN}.siri"
STATE_FILE = f"{DOMAIN}.siri.state"
# Which devices of the app have a bridge of their own, and which has the home's first one.
DEVICES_KEY = f"{DOMAIN}.siri.devices"
# The most bridges one home runs: each is up to 149 devices offered on the home's network.
MOST_BRIDGES = 12

# The first port tried. Home Assistant's own HomeKit bridges start at 21063.
FIRST_PORT = 21760
PORTS_TRIED = 40

# How the house's History names a command from Siri.
LABEL = "Set by voice (Siri)"

# Whether it is Shabbos is worked out again this often, and what was worked
# out is not gone by for longer than this.
REST_EVERY = timedelta(minutes=1)
REST_GOOD_FOR = timedelta(minutes=10)

# The bridge offers its devices anew this long after an owner's last choice.
OFFER_AFTER = 5

# And this long after Home Assistant's devices, entities or rooms last changed:
# a device added, removed, renamed or moved. Several changes come together.
LOOK_AFTER = 20
REGISTRY_EVENTS = (
    "entity_registry_updated",
    "device_registry_updated",
    "area_registry_updated",
)

_NOT_IN_A_NAME = re.compile(r"[^\w\s'.-]", re.UNICODE)


def homekit_name(name: str, entity_id: str) -> str:
    """A device's name as HomeKit takes it: letters, digits, spaces and a few marks."""
    cleaned = " ".join(_NOT_IN_A_NAME.sub(" ", name).split()).strip(" '.-")
    return (cleaned or entity_id.split(".", 1)[-1].replace("_", " "))[:64]


class Refused(Exception):
    """A command that is not carried out. HomeKit is told it could not be done."""


class SiriBridge:
    """The bridge, its devices, and what was kept of it."""

    def __init__(
        self,
        hass: HomeAssistant,
        scheduler: Any,
        syncer: Any,
        version: str,
        key: str = "",
        taken_ports: Any = None,
    ) -> None:
        self.hass = hass
        self.scheduler = scheduler
        self.syncer = syncer
        self.version = version
        # "" is the home's first bridge, whose choices are kept with the home's changes.
        # Any other is the bridge of one device of the app, which keeps its own.
        self.key = key
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{STORAGE_KEY}.{key}" if key else STORAGE_KEY)
        self._state_file = f"{DOMAIN}.siri.{key}.state" if key else STATE_FILE
        # The ports the home's other bridges have.
        self._taken_ports = taken_ports
        self.own: dict[str, Any] = {"categories": None, "added": [], "left_out": [], "one_light": []}
        self.on = False
        self.numbers: dict[str, int] = {}
        self.code: str | None = None
        self.port: int | None = None
        self.driver: Any = None
        self.devices: list[dict[str, Any]] = []
        self.left_out: list[str] = []
        self.problem: str | None = None
        self.rest: dict[str, Any] | None = None
        self._rest_at: datetime | None = None
        # Why it could not be worked out whether it is Shabbos, where it could not.
        self.rest_problem: str | None = None
        self._accessories: dict[str, Any] = {}
        self._unsubs: list[Any] = []
        self._forget_stopping: Any = None
        self._offer_later: Any = None
        self._look_later: Any = None
        # Each light of a room offered as one light, to that one light's id.
        self._shown_by: dict[str, str] = {}
        # The home's settings offered as switches: whether each is on, and the
        # house's answer for the app that it was read from.
        self._settings: dict[str, bool] = {}
        self._settings_view: dict[str, Any] = {}

    # What is kept.

    async def async_load(self) -> None:
        kept = await self._store.async_load() or {}
        self.on = bool(kept.get("on"))
        self.numbers = siri.with_numbers(kept.get("numbers"), ())
        self.code = kept.get("code") if isinstance(kept.get("code"), str) else None
        self.port = kept.get("port") if isinstance(kept.get("port"), int) else None
        if self.key:
            ticked = kept.get("categories")
            self.own = {
                "categories": sorted({c for c in ticked if isinstance(c, str)}) if isinstance(ticked, list) else None,
                **{
                    name: sorted({e for e in kept.get(name) or () if isinstance(e, str)})
                    for name in ("added", "left_out", "one_light")
                },
            }
        if self.on:
            # The devices' states are there once Home Assistant has started.
            async_at_started(self.hass, self._async_start_kept)

    async def _async_save(self) -> None:
        kept: dict[str, Any] = {"on": self.on, "numbers": self.numbers, "code": self.code, "port": self.port}
        if self.key:
            kept.update(self.own)
        await self._store.async_save(kept)

    async def async_forget_all(self) -> None:
        """Stop, and drop everything kept of this bridge: its pairing, its choices, its file."""
        self.on = False
        await self.async_stop()
        await self.hass.async_add_executor_job(_remove, self.hass.config.path(".storage", self._state_file))
        await self._store.async_remove()

    async def _async_start_kept(self, _hass: HomeAssistant) -> None:
        try:
            await self.async_start()
        except Exception as err:  # noqa: BLE001 - the house runs without its bridge
            self.problem = str(err)
            _LOGGER.warning("The Siri bridge did not start: %s", err)

    # On and off.

    async def async_turn_on(self) -> dict[str, Any]:
        self.on = True
        await self._async_save()
        await self.async_stop()
        try:
            await self.async_start()
        except HomeAssistantError as err:
            self.problem = str(err)
            raise
        except Exception as err:  # noqa: BLE001 - said to whoever turned it on
            self.problem = str(err)
            raise HomeAssistantError(f"The Siri bridge did not start: {err}") from err
        return self.status()

    async def async_turn_off(self, forget: bool = False) -> dict[str, Any]:
        """Stop the bridge. With ``forget``, also drop its pairing, so it can be added anew."""
        self.on = False
        await self.async_stop()
        if forget:
            path = self.hass.config.path(".storage", self._state_file)
            await self.hass.async_add_executor_job(_remove, path)
            self.code = None
        await self._async_save()
        return self.status()

    def status(self) -> dict[str, Any]:
        """How the bridge stands. The code and its link only while nothing is paired."""
        running = self.driver is not None
        paired = bool(running and self.driver.state.paired)
        found: dict[str, Any] = {
            "on": self.on,
            "running": running,
            "paired": paired,
            "devices": len(self.devices),
            "left_out": list(self.left_out),
            # In the order of their numbers, each with its room: a sheet to follow in Apple's Home app.
            # ``homekit_name`` and ``model`` are what Apple's Home has each by,
            # for the app to find it there and put it in its room.
            "list": [
                {
                    **row,
                    "homekit_name": homekit_name(row["name"], row["entity_id"]),
                    "model": row["entity_id"][:64],
                }
                for row in siri.listed(self.devices, self.numbers)
            ],
            "problem": self.problem,
            "calendar_problem": self.rest_problem,
        }
        try:
            # What an owner chooses from: each category, and each device with whether it is in.
            found["choices"] = siri.choices(self._could_choose(), *self._choices(), self._one_light())
        except Exception:  # noqa: BLE001 - the bridge's standing is still told
            _LOGGER.debug("The choices for voice control could not be set out", exc_info=True)
        if running and not paired:
            found["code"] = self.code
            try:
                found["link"] = siri.pairing_link(
                    self.code, self.driver.accessory.category, self.driver.state.setup_id
                )
            except Exception as err:  # noqa: BLE001 - the code can still be typed
                found["link"] = None
                found["link_problem"] = f"{type(err).__name__}: {err}"
        return found

    # Starting and stopping.

    def _offered(self) -> tuple[list[dict[str, Any]], list[str]]:
        """The devices offered: of all that could be, those an owner's choices have in."""
        return siri.chosen(self._could_choose(), *self._choices(), self._one_light())

    def _could_choose(self) -> list[dict[str, Any]]:
        """What Siri could be offered: the home's settings as switches, then every device.

        The settings are Siri's alone: Google and Alexa are asked in words.
        An owner ticks them: they are not in until then.
        """
        try:
            runs = self.scheduler.climate.shown() is not None
        except Exception:  # noqa: BLE001 - then the home is taken to run no climate
            runs = False
        return [*self._could_offer(), *siri.settings_offered(runs)]

    def _one_light(self) -> list[str]:
        """The rooms whose lights are offered as one light."""
        if self.key:
            return list(self.own["one_light"])
        return list(getattr(self.scheduler, "siri_one_light", None) or ())

    async def async_choose_one_light(self, room: str, one: bool) -> dict[str, Any]:
        """Offer a room's lights as one light, or each by itself again."""
        if self.key:
            rooms = set(self.own["one_light"])
            (rooms.add if one else rooms.discard)(room)
            self.own["one_light"] = sorted(rooms)
            await self._async_save()
        else:
            await self.scheduler.async_set_siri_one_light(room, one)
        self._offer_soon()
        return self.status()

    def _choices(self) -> tuple[list[str] | None, list[str], list[str], list[str]]:
        """Siri's own choices, and then what the home hides from voice control."""
        scheduler = self.scheduler
        if self.key:
            return (
                self.own["categories"],
                list(self.own["added"]),
                list(self.own["left_out"]),
                list(getattr(scheduler, "hidden_from_voice", None) or ()),
            )
        return (
            getattr(scheduler, "siri_categories", None),
            list(getattr(scheduler, "siri_added", None) or ()),
            list(getattr(scheduler, "siri_left_out", None) or ()),
            list(getattr(scheduler, "hidden_from_voice", None) or ()),
        )

    def _could_offer(self) -> list[dict[str, Any]]:
        """Every device that could be offered, whatever was chosen and however many."""
        inventory = self.syncer.inventory() if self.syncer is not None else {}
        floors = [*inventory.get("floors", []), {"rooms": inventory.get("rooms_with_no_floor", [])}]
        hidden = clean_hidden(getattr(self.scheduler, "hidden_in_app", None))["house"]
        left_out = {entity for entity, is_hidden in hidden.items() if is_hidden}
        classes: dict[str, Any] = {}
        listed: set[str] = set()
        for floor in floors:
            for room in floor.get("rooms") or []:
                for entity in room.get("entities") or []:
                    entity_id = entity.get("entity_id")
                    if not isinstance(entity_id, str):
                        continue
                    listed.add(entity_id)
                    if entity_id.startswith("cover."):
                        state = self.hass.states.get(entity_id)
                        classes[entity_id] = state.attributes.get("device_class") if state else None
        return siri.offered(floors, left_out, classes, self._sensors(listed), limit=None)[0]

    def could_offer(self) -> list[dict[str, Any]]:
        """Every device the house could offer to voice, for Google Assistant and Alexa too."""
        return self._could_offer()

    async def async_choose_category(self, category: str, on: bool) -> dict[str, Any]:
        """Tick a category for Siri, or untick it. The single devices chosen stay as they are."""
        categories, added, left_out, _hidden = self._choices()
        ticked = (
            {c for c, _name in siri.CATEGORIES if siri.category_is_on(c, None)}
            if categories is None else set(categories)
        )
        (ticked.add if on else ticked.discard)(category)
        await self._async_keep_choices(sorted(ticked), added, left_out)
        self._offer_soon()
        return self.status()

    async def async_choose_device(self, entity_id: str, on: bool) -> dict[str, Any]:
        """Put one device in for Siri, or take it out, whatever its category and the home's own hiding."""
        categories, added, left_out, hidden = self._choices()
        device = next((d for d in self._could_choose() if d["entity_id"] == entity_id), None)
        category = siri.category_of(device) if device else None
        added_now, out_now = set(added) - {entity_id}, set(left_out) - {entity_id}
        # Kept only where it differs from what the device would be without it.
        if on != siri.is_chosen(entity_id, category, categories, (), (), hidden):
            (added_now if on else out_now).add(entity_id)
        await self._async_keep_choices(categories, sorted(added_now), sorted(out_now))
        self._offer_soon()
        return self.status()

    async def _async_keep_choices(
        self, categories: list[str] | None, added: list[str], left_out: list[str]
    ) -> None:
        if not self.key:
            await self.scheduler.async_set_siri_choices(categories, added, left_out)
            return
        self.own.update(
            categories=sorted(set(categories)) if categories is not None else None,
            added=sorted(set(added)),
            left_out=sorted(set(left_out)),
        )
        await self._async_save()

    def _offer_soon(self) -> None:
        """Offer the devices anew a little after the last choice, so that a run of taps is one restart."""
        if self._offer_later is not None:
            self._offer_later()
            self._offer_later = None
        if self.driver is None:
            return

        async def offer(_now: datetime) -> None:
            self._offer_later = None
            await self.async_offer_again()

        self._offer_later = async_call_later(self.hass, OFFER_AFTER, offer)

    def _sensors(self, listed: set[str]) -> dict[Any, list[dict[str, Any]]]:
        """By room, what Home Assistant shows there that only reports, as the app lists it."""
        from .view import _reported_by_room

        found: dict[Any, list[dict[str, Any]]] = {}
        try:
            reported = _reported_by_room(self.hass, listed)
        except Exception:  # noqa: BLE001 - the bridge then offers no sensors
            _LOGGER.debug("The sensors could not be read for the Siri bridge", exc_info=True)
            return found
        for room, entities in reported.items():
            if room is None:
                continue
            for entity in entities:
                state = self.hass.states.get(entity["entity_id"])
                if state is None:
                    continue
                found.setdefault(room, []).append({
                    "entity_id": entity["entity_id"],
                    "name": entity["name"],
                    "device_class": state.attributes.get("device_class"),
                    "unit": state.attributes.get("unit_of_measurement"),
                })
        return found

    @staticmethod
    def _listed(devices: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
        """What Apple's Home sees of the devices offered: which, their names and their rooms."""
        return [
            (
                device.get("entity_id"),
                device.get("name"),
                device.get("room"),
                device.get("kind"),
                tuple(member.get("entity_id") for member in device.get("members") or ()),
            )
            for device in devices
        ]

    @callback
    def _registry_changed(self, _event: Event) -> None:
        """A device, entity or room of Home Assistant changed: look, a little later, whether ours did."""
        if self.driver is None:
            return
        if self._look_later is not None:
            self._look_later()

        async def look(_now: datetime) -> None:
            self._look_later = None
            if self.driver is None:
                return
            try:
                now = self._listed(self._offered()[0])
            except Exception:  # noqa: BLE001 - the bridge carries on as it is
                _LOGGER.debug("The Siri bridge could not read the devices anew", exc_info=True)
                return
            # Only where what is offered differs: most changes are of other things.
            if now != self._listed(self.devices):
                await self.async_offer_again()

        self._look_later = async_call_later(self.hass, LOOK_AFTER, look)

    async def async_offer_again(self) -> None:
        """Offer the devices anew, as after one is hidden from voice control. Nothing where it is not running."""
        if self.driver is None:
            return
        await self.async_stop()
        try:
            await self.async_start()
        except Exception as err:  # noqa: BLE001 - the house runs without its bridge
            self.problem = str(err)
            _LOGGER.warning("The Siri bridge did not start again: %s", err)

    async def _async_surroundings(self) -> tuple[Any, str, str | None]:
        """Home Assistant's own mDNS, its id, and the house's address on its network."""
        from homeassistant.components import network, zeroconf
        from homeassistant.helpers import instance_id

        zc = await zeroconf.async_get_async_instance(self.hass)
        uuid = await instance_id.async_get(self.hass)
        try:
            address = await network.async_get_source_ip(self.hass)
        except Exception:  # noqa: BLE001 - HAP-python then finds one itself
            address = None
        return zc, uuid, address

    def _make_driver(self, zc: Any, uuid: str, address: str | None) -> tuple[Any, bool]:
        """Make the driver and read what it kept. Reads files: not in the event loop."""
        from pyhap import util as hap_util
        from pyhap.accessory_driver import AccessoryDriver
        from pyhap.loader import get_loader

        if self.code is None:
            code = hap_util.generate_pincode()
            self.code = code.decode() if isinstance(code, bytes) else str(code)
        taken = set(self._taken_ports(self)) if self._taken_ports is not None else set()
        if self.port is None or self.port in taken or not _port_is_free(self.port):
            self.port = next(
                (
                    port
                    for port in range(FIRST_PORT, FIRST_PORT + PORTS_TRIED)
                    if port not in taken and _port_is_free(port)
                ),
                FIRST_PORT,
            )
        path = self.hass.config.path(".storage", self._state_file)
        wanted: dict[str, Any] = {
            "port": self.port,
            "persist_file": path,
            "pincode": self.code.encode(),
            "loop": self.hass.loop,
            "async_zeroconf_instance": zc,
            # Apart from Home Assistant's own bridges, which are "<id>-hap.local.".
            "zeroconf_server": f"{uuid}-ryton-hap.local.",
            "loader": get_loader(),
        }
        if address:
            wanted["address"] = address
        driver = AccessoryDriver(**wanted)
        if os.path.exists(path):
            driver.load()
            # Apple's Home reads the list of devices again only when this number has
            # moved; otherwise it goes by the list it remembers, and a device added
            # since never shows. Home Assistant's own bridge moves it at each start too.
            state = driver.state
            if hasattr(state, "increment_config_version"):
                state.increment_config_version()
            else:
                state.config_version = state.config_version + 1 if state.config_version < 65535 else 1
            driver.persist()
            return driver, True
        # With nothing kept, HAP-python's address of its own is a random one each start.
        driver.state.mac = hap_util.generate_mac()
        return driver, False

    async def _async_start_driver(self, driver: Any, loaded: bool) -> None:
        await driver.async_start()
        if not loaded:
            await self.hass.async_add_executor_job(driver.persist)

    async def async_start(self) -> None:
        if self.driver is not None:
            return
        self.problem = None
        try:
            from pyhap.accessory import Bridge
        except ImportError as err:
            raise HomeAssistantError(
                "The HomeKit part (HAP-python) is not installed in this Home Assistant"
            ) from err
        self.devices, self.left_out = self._offered()
        self.numbers = siri.with_numbers(self.numbers, [d["entity_id"] for d in self.devices])
        await self._async_refresh_rest()
        await self._async_refresh_settings()
        zc, uuid, address = await self._async_surroundings()
        driver, loaded = await self.hass.async_add_executor_job(self._make_driver, zc, uuid, address)
        await self._async_save()

        bridge = Bridge(driver, "Ryton Home")
        bridge.set_info_service(
            firmware_revision=_revision(self.version),
            manufacturer="Ryton Home",
            model="Ryton Home bridge",
            serial_number=uuid[:32],
        )
        device_class = _device_class()
        self._accessories = {}
        self._shown_by = {}
        for device in self.devices:
            accessory = device_class(driver, self, device, self.numbers[device["entity_id"]])
            bridge.add_accessory(accessory)
            self._accessories[device["entity_id"]] = accessory
            # A room's lights as one light are shown anew when any of them changes.
            for member in device.get("members") or ():
                self._shown_by[member["entity_id"]] = device["entity_id"]
        # As Home Assistant's own bridge does: what was kept is already read.
        driver.accessory = bridge
        await self._async_start_driver(driver, loaded)
        self.driver = driver
        self._unsubs = [
            async_track_time_interval(self.hass, self._async_refresh_rest, REST_EVERY),
            async_track_time_interval(self.hass, self._async_refresh_settings, REST_EVERY),
        ]
        self._unsubs += [self.hass.bus.async_listen(name, self._registry_changed) for name in REGISTRY_EVENTS]
        self._forget_stopping = self.hass.bus.async_listen_once(
            EVENT_HOMEASSISTANT_STOP, self._async_stopping
        )
        watched = [
            entity for entity in self._accessories
            if not entity.startswith((siri.ROOM_LIGHTS, siri.SETTINGS))
        ]
        watched += list(self._shown_by)
        if watched:
            self._unsubs.append(async_track_state_change_event(self.hass, watched, self._state_changed))
        if self.left_out:
            _LOGGER.warning(
                "The Siri bridge offers %s devices; %s more do not fit on one bridge",
                len(self.devices), len(self.left_out),
            )

    async def _async_stopping(self, _event: Event) -> None:
        # The listener is gone once it has run.
        self._forget_stopping = None
        await self.async_stop()

    async def async_stop(self) -> None:
        if self._offer_later is not None:
            self._offer_later()
            self._offer_later = None
        if self._look_later is not None:
            self._look_later()
            self._look_later = None
        for unsub in self._unsubs:
            unsub()
        self._unsubs = []
        if self._forget_stopping is not None:
            self._forget_stopping()
            self._forget_stopping = None
        driver, self.driver = self.driver, None
        self._accessories = {}
        if driver is not None:
            try:
                await driver.async_stop()
            except Exception:  # noqa: BLE001 - it is stopping either way
                _LOGGER.debug("The Siri bridge did not stop cleanly", exc_info=True)

    # Shabbos and Yom Tov.

    async def _async_refresh_rest(self, _now: datetime | None = None) -> None:
        """Work out again whether it is Shabbos or Yom Tov, in the engine (rules 3 and 5)."""
        now = dt_util.now()
        schedule = self.scheduler.schedule
        if schedule is None:
            self.rest, self._rest_at = None, now
            return
        try:
            # From yesterday: the night that began then is looked at too.
            calendar = await async_read_calendar(
                self.hass, now.date() - timedelta(days=1), now.date() + timedelta(days=6)
            )
            found = rest_now(now, schedule, calendar)
        except Exception as err:  # noqa: BLE001 - then every command is refused
            self.rest, self._rest_at = None, now
            self.rest_problem = f"{type(err).__name__}: {err}"
            return
        self.rest_problem = None
        # On an early week Shabbos starts in the house before candle lighting.
        today = now.astimezone(ZoneInfo(self.hass.config.time_zone)).date()
        early = next(
            (
                day_list.shabbos_start
                for day_list in self.scheduler.day_lists
                if day_list.date == today and today.weekday() == 4
            ),
            None,
        )
        self.rest = siri.with_shabbos_start(found, early)
        self._rest_at = now

    def is_refused(self) -> bool:
        now = dt_util.now()
        if self._rest_at is None or now - self._rest_at > REST_GOOD_FOR:
            return True
        return siri.is_refused(now, self.rest)

    # A command, and a device changing.

    @callback
    def written(self, device: dict[str, Any], values: dict[str, Any]) -> None:
        """A command from Apple's Home app. Raises ``Refused`` where it is not carried out."""
        entity_id = device["entity_id"]
        if self.is_refused():
            # What was written is put back, so the Home app does not show it as done.
            self.hass.loop.call_soon(self.show, entity_id)
            raise Refused("It is Shabbos or Yom Tov")
        if device.get("members"):
            wanted = siri.members_asked(device, values)
            if wanted:
                self.hass.async_create_task(self._async_set_members(device, wanted))
            return
        if device["kind"] == siri.SETTING:
            on = values.get("On")
            if on is None:
                return
            asked = siri.setting_asked(entity_id, bool(on), self._settings_view)
            if asked is None:
                # As Early Shabbos switched on, which needs a time: it is put back.
                self.hass.loop.call_soon(self.show, entity_id)
                raise Refused("This cannot be done from a switch")
            self.hass.async_create_task(self._async_set_setting(entity_id, bool(on), *asked))
            return
        state = self.hass.states.get(entity_id)
        action = siri.asked(device, values, state.attributes if state else {})
        if action is None:
            return
        accessory = self._accessories.get(entity_id)
        if accessory is not None:
            accessory.going_to = values.get("TargetPosition")
        self.hass.async_create_task(self._async_set(device, action))

    async def _async_set(self, device: dict[str, Any], action: dict[str, Any]) -> None:
        entity_id = device["entity_id"]
        try:
            made = await self.scheduler.async_set_entity(device["room"], entity_id, action, label=LABEL)
            ok = bool(made.get("ok"))
        except Exception as err:  # noqa: BLE001 - HomeKit was already answered
            _LOGGER.warning("A command from Siri for %s was not carried out: %s", entity_id, err)
            ok = False
        if not ok:
            accessory = self._accessories.get(entity_id)
            if accessory is not None:
                accessory.going_to = None
            self.show(entity_id)

    async def _async_set_members(self, device: dict[str, Any], wanted: list[dict[str, Any]]) -> None:
        """Set a room's lights in one go, as the app's "All lights off" does."""
        try:
            made = await self.scheduler.async_set_entities(wanted, wanted[0]["action"])
            ok = bool(made.get("ok"))
        except Exception as err:  # noqa: BLE001 - HomeKit was already answered
            _LOGGER.warning("A command from Siri for %s was not carried out: %s", device["entity_id"], err)
            ok = False
        if not ok:
            self.show(device["entity_id"])

    async def _async_set_setting(self, setting: str, on: bool, do: str, given: dict[str, Any]) -> None:
        """Do what a setting's switch asked, as the same request by voice is done."""
        from .voice import async_voice

        self._settings[setting] = on
        try:
            made = await async_voice(self.hass, None, do, given)
            if not made.get("ok"):
                _LOGGER.warning("A setting switched from Siri (%s) was not done: %s", setting, made.get("say"))
        except Exception as err:  # noqa: BLE001 - HomeKit was already answered
            _LOGGER.warning("A setting switched from Siri (%s) was not done: %s", setting, err)
        # However it went, every setting is shown as it now stands, the one
        # switched among them: where it was not done, it goes back.
        await self._async_refresh_settings()
        self.show(setting)

    async def _async_refresh_settings(self, _now: datetime | None = None) -> None:
        """Read again whether each setting is on, and show Apple's Home those that changed."""
        if not any(device["kind"] == siri.SETTING for device in self.devices):
            return
        from .view import async_view_data

        try:
            view = await async_view_data(self.hass, 8)
            stands = siri.settings_stand(view)
        except Exception:  # noqa: BLE001 - they are shown as they last stood
            _LOGGER.debug("The home's settings could not be read for the Siri bridge", exc_info=True)
            return
        before, self._settings, self._settings_view = self._settings, stands, view
        for setting, on in stands.items():
            if before.get(setting) != on:
                self.show(setting)

    def values_of(self, device: dict[str, Any]) -> dict[str, Any]:
        """What a device shows now: its own state, or for a room's lights as one, all of theirs."""
        if device["kind"] == siri.SETTING:
            return {"On": bool(self._settings.get(device["entity_id"]))}
        if device.get("members"):
            states = {}
            for member in device["members"]:
                state = self.hass.states.get(member["entity_id"])
                states[member["entity_id"]] = (state.state if state else None, state.attributes if state else {})
            return siri.members_show(device, states)
        state = self.hass.states.get(device["entity_id"])
        return siri.shows(device, state.state if state else None, state.attributes if state else {})

    def answers(self, device: dict[str, Any]) -> bool:
        """Whether a device answers: a room's lights as one do where any of them does."""
        if device.get("members"):
            return any(
                siri.is_reachable(state.state if state else None)
                for state in (self.hass.states.get(member["entity_id"]) for member in device["members"])
            )
        if device["kind"] == siri.SETTING:
            return True
        state = self.hass.states.get(device["entity_id"])
        refused = device["kind"] in siri.SENSOR_KINDS and self.is_refused()
        return siri.is_reachable(state.state if state else None, device, refused)

    @callback
    def _state_changed(self, event: Event) -> None:
        self.show(event.data["entity_id"])

    @callback
    def show(self, entity_id: str) -> None:
        """Tell HomeKit how a device stands now."""
        accessory = self._accessories.get(self._shown_by.get(entity_id, entity_id))
        if accessory is not None:
            accessory.show()


class SiriBridges:
    """The home's bridges: one for each device of the app that adds the home to Siri
    (Nosson, 29 December 2026: "Siri should be new setting for each device signed
    into, even on the same account").

    Apple lets a bridge be in one Apple Home only, so each iPhone or iPad gets a
    bridge of its own, with its own pairing code and its own choice of devices.
    The bridge the home had before this goes to the first device that asks, with
    its pairing and its choices; the administrator's page shows that one.
    """

    def __init__(self, hass: HomeAssistant, scheduler: Any, syncer: Any, version: str) -> None:
        self.hass = hass
        self.scheduler = scheduler
        self.syncer = syncer
        self.version = version
        self._store: Store[dict[str, Any]] = Store(hass, 1, DEVICES_KEY)
        self.home = SiriBridge(hass, scheduler, syncer, version, taken_ports=self._ports_but)
        # The device that has the home's first bridge, and the bridges of the others.
        self.home_of: str | None = None
        self.of_device: dict[str, SiriBridge] = {}

    def _ports_but(self, asking: SiriBridge) -> list[int]:
        return [b.port for b in self.all() if b is not asking and isinstance(b.port, int)]

    def all(self) -> list[SiriBridge]:
        return [self.home, *self.of_device.values()]

    def _made(self, key: str) -> SiriBridge:
        return SiriBridge(self.hass, self.scheduler, self.syncer, self.version, key, self._ports_but)

    async def async_load(self) -> None:
        kept = await self._store.async_load() or {}
        self.home_of = kept.get("home") if isinstance(kept.get("home"), str) else None
        await self.home.async_load()
        for key in kept.get("devices") or ():
            if isinstance(key, str) and re.fullmatch(r"[0-9a-f]{16}", key) and key not in self.of_device:
                self.of_device[key] = self._made(key)
                await self.of_device[key].async_load()

    async def _async_save(self) -> None:
        await self._store.async_save({"home": self.home_of, "devices": sorted(self.of_device)})

    async def async_of(self, device: str | None) -> SiriBridge:
        """The bridge of one device of the app. With no device named, the home's first."""
        if not device:
            return self.home
        key = hashlib.sha256(device.encode()).hexdigest()[:16]
        if key == self.home_of:
            return self.home
        if key in self.of_device:
            return self.of_device[key]
        if self.home_of is None:
            self.home_of = key
            await self._async_save()
            return self.home
        if len(self.of_device) + 1 >= MOST_BRIDGES:
            raise HomeAssistantError(
                "This home has Siri set up on as many devices as it can. Remove it from Siri on one of them first."
            )
        self.of_device[key] = self._made(key)
        await self._async_save()
        return self.of_device[key]

    async def async_removed(self, bridge: SiriBridge) -> None:
        """A device took the home out of Siri: its bridge, where it is that device's own, is dropped whole."""
        for key, found in list(self.of_device.items()):
            if found is bridge:
                del self.of_device[key]
                await bridge.async_forget_all()
                await self._async_save()

    def __getattr__(self, name: str) -> Any:
        """What the rest of the house asks of the one bridge there was is asked of the home's first."""
        if name == "home":
            raise AttributeError(name)
        return getattr(self.home, name)

    def _offer_soon(self) -> None:
        for bridge in self.all():
            bridge._offer_soon()

    async def async_stop(self) -> None:
        for bridge in self.all():
            await bridge.async_stop()


def _device_class() -> type:
    """The accessory of one device. Made here, so HAP-python is needed only once the bridge is on."""
    from pyhap.accessory import Accessory
    from pyhap.const import (
        CATEGORY_GARAGE_DOOR_OPENER,
        CATEGORY_LIGHTBULB,
        CATEGORY_SENSOR,
        CATEGORY_SWITCH,
        CATEGORY_THERMOSTAT,
        CATEGORY_WINDOW_COVERING,
    )

    categories = {
        siri.LIGHT: CATEGORY_LIGHTBULB,
        siri.SHADE: CATEGORY_WINDOW_COVERING,
        siri.THERMOSTAT: CATEGORY_THERMOSTAT,
        siri.DOOR: CATEGORY_GARAGE_DOOR_OPENER,
        **{kind: CATEGORY_SENSOR for kind in siri.SENSOR_KINDS},
    }
    # Each kind of sensor: HomeKit's service, what it shows, and what it shows before its first reading.
    sensors = {
        siri.TEMPERATURE: ("TemperatureSensor", "CurrentTemperature", 0.0),
        siri.HUMIDITY: ("HumiditySensor", "CurrentRelativeHumidity", 0),
        siri.LIGHT_LEVEL: ("LightSensor", "CurrentAmbientLightLevel", 0.0001),
        siri.CONTACT: ("ContactSensor", "ContactSensorState", 0),
        siri.MOTION: ("MotionSensor", "MotionDetected", False),
        siri.OCCUPANCY: ("OccupancySensor", "OccupancyDetected", 0),
        siri.SMOKE: ("SmokeSensor", "SmokeDetected", 0),
        siri.LEAK: ("LeakSensor", "LeakDetected", 0),
        siri.CARBON_MONOXIDE: ("CarbonMonoxideSensor", "CarbonMonoxideDetected", 0),
    }

    class Device(Accessory):
        """One device or sensor of the house, as HomeKit sees it."""

        def __init__(self, driver: Any, owner: SiriBridge, device: dict[str, Any], aid: int) -> None:
            super().__init__(driver, homekit_name(siri.named(device), device["entity_id"]), aid=aid)
            self.owner = owner
            self.device = device
            self.category = categories.get(device["kind"], CATEGORY_SWITCH)
            # Where a shade was last sent, while it is on its way.
            self.going_to: Any = None
            self.set_info_service(
                manufacturer="Ryton Home",
                # The device's own id: an app on the iPhone can read an accessory's
                # model and not its serial number, and finds the device by it.
                model=device["entity_id"][:64],
                serial_number=device["entity_id"][:64],
                firmware_revision=_revision(owner.version),
            )
            first = owner.values_of(device)
            if device["kind"] == siri.SHADE:
                self.service = self.add_preload_service("WindowCovering")
                self.chars = {
                    name: self.service.configure_char(name, value=value) for name, value in first.items()
                }
            elif device["kind"] == siri.THERMOSTAT:
                self._thermostat(first)
            elif device["kind"] == siri.DOOR:
                self.service = self.add_preload_service("GarageDoorOpener")
                self.chars = {
                    name: self.service.configure_char(name, value=value) for name, value in first.items()
                }
            elif device["kind"] in sensors:
                service, name, before = sensors[device["kind"]]
                self.service = self.add_preload_service(service)
                wanted: dict[str, Any] = {"value": first.get(name, before)}
                if device["kind"] == siri.TEMPERATURE:
                    # HomeKit's own limits are 0 to 100 °C: an outdoor sensor goes under.
                    wanted["properties"] = {"minValue": -270, "maxValue": 1000}
                self.chars = {name: self.service.configure_char(name, **wanted)}
            else:
                if device["kind"] == siri.LIGHT:
                    names = ["Brightness"] if device.get("dimmable") else []
                    self.service = self.add_preload_service("Lightbulb", chars=names)
                else:
                    self.service = self.add_preload_service("Switch")
                self.chars = {"On": self.service.configure_char("On", value=first["On"])}
                if device["kind"] == siri.LIGHT and device.get("dimmable"):
                    self.chars["Brightness"] = self.service.configure_char(
                        "Brightness", value=first.get("Brightness", 100)
                    )
            # Everything written in one request comes together.
            self.service.setter_callback = self._written

        def _thermostat(self, first: dict[str, Any]) -> None:
            """A thermostat: only the modes it has, and its own limits, in °C."""
            device = self.device
            ends = [name for name in ("HeatingThresholdTemperature", "CoolingThresholdTemperature") if name in first]
            self.service = self.add_preload_service("Thermostat", chars=ends)
            names = {0: "Off", 1: "Heat", 2: "Cool", 3: "Auto"}
            lowest, highest = siri.limits(device)
            within = {"minValue": lowest, "maxValue": highest, "minStep": 0.1}
            self.chars = {
                "CurrentHeatingCoolingState": self.service.configure_char(
                    "CurrentHeatingCoolingState", value=first["CurrentHeatingCoolingState"]
                ),
                "TargetHeatingCoolingState": self.service.configure_char(
                    "TargetHeatingCoolingState",
                    valid_values={names[number]: number for number in device["modes"]},
                    value=first["TargetHeatingCoolingState"],
                ),
                "CurrentTemperature": self.service.configure_char(
                    "CurrentTemperature", value=first["CurrentTemperature"]
                ),
                "TargetTemperature": self.service.configure_char(
                    "TargetTemperature", properties=within, value=first["TargetTemperature"]
                ),
            }
            for name in ends:
                self.chars[name] = self.service.configure_char(name, properties=within, value=first[name])
            self.service.configure_char(
                "TemperatureDisplayUnits", value=1 if device.get("fahrenheit") else 0
            )

        @property
        def available(self) -> bool:
            return self.owner.answers(self.device)

        def _written(self, values: dict[str, Any]) -> None:
            self.owner.written(self.device, values)

        def show(self) -> None:
            values = self.owner.values_of(self.device)
            moving = values.get("PositionState") in (0, 1)
            if moving and self.going_to is not None:
                values["TargetPosition"] = self.going_to
            elif not moving:
                self.going_to = None
            for name, value in values.items():
                char = self.chars.get(name)
                if char is not None:
                    char.set_value(value)

    return Device


def _revision(version: str) -> str:
    """The integration's version as HomeKit takes one: three numbers."""
    numbers = re.findall(r"\d+", version)[:3]
    return ".".join((numbers + ["0", "0", "0"])[:3])


def _port_is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("", port))
        except OSError:
            return False
    return True


def _remove(path: str) -> None:
    if os.path.exists(path):
        os.remove(path)
