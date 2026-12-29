"""The Ryton Home app's way into the house.

A house has one account for the app, an email and a password, kept here in
the house. In Home Assistant it is one user, "Ryton Home app", who is not an
administrator and has no password of Home Assistant's own: it cannot be used
at Home Assistant's login page. Each phone that signs in is given its own
token, so one phone can be signed out without the others.

The first phone makes the account with a set-up code an administrator is
shown. Every phone after that signs in with the email, the password and a
code the website emails when this house asks it to. The password is checked
here and nowhere else; the website never sees it.

An administrator can leave the emailed code out for a number of days, as for
someone who has to look the app over and cannot read the account's email.
Until then a phone signs in with the email and the password alone; after it
the code is asked for again, with nothing to be done. It is kept in this
house and is this house's alone. A forgotten password always needs the code.
An app from before this still shows its page for the code: nothing is
emailed, and whatever is typed there signs the phone in.

A phone that is not signed in can reach only the few addresses below. What
it may try, and how often, is decided in ``engine/app_account.py``.

None of this is needed for the house to run. With no internet a phone that
is already signed in still works at home; only signing another phone in
needs the email, and so the internet.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import time
import uuid
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import Any

import voluptuous as vol
from aiohttp import web

from homeassistant.auth.const import GROUP_ID_USER
from homeassistant.auth.models import TOKEN_TYPE_NORMAL, RefreshToken, User
from homeassistant.components import websocket_api
from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.components.http.ban import process_wrong_login
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.helpers.storage import Store

from .const import CONF_HOUSE_NAME, DOMAIN
from .engine.app_account import (
    CODE_SECONDS,
    SETUP_SECONDS,
    AccountError,
    Door,
    check_new_password,
    clean_address,
    clean_email,
    clean_install,
    clean_phone_name,
    matches,
    scramble,
    setup_link,
    show_setup_code,
)
from .engine import app_people as people
from .engine import assistants
from .website import WebsiteError, WebsiteRefused

_LOGGER = logging.getLogger(__name__)

DATA_APP = f"{DOMAIN}_app"
STORE_NAME = f"{DOMAIN}.app"

# The Home Assistant user the first account signs in as, from before people
# (0.52.0); each person added since has their own, named by this and their email.
APP_USER_NAME = "Ryton Home app"
USER_PREFIX = "Ryton Home: "
# Home Assistant ties a token to the client it was made for, named by an
# address. The app names itself by this one each time it renews its token.
APP_CLIENT_ID = "https://rytonhome.com/app"
# A phone's entry not used for this long is dropped: nine months.
UNUSED_PHONE_DAYS = 270
# How a phone's token is named, so the administrator can tell the phones apart.
PHONE_PREFIX = "Ryton Home app: "
# A link an owner made for Google Assistant or Alexa is an entry of that owner, beside their
# phones, with a name of its own: the assistant's name follows.
VOICE_CLIENT_ID = "https://voice.rytonho.me/"
LINK_PREFIX = "Ryton Home voice: "

API = "/api/ryton_home_app"

# The longest the emailed code can be left out for.
NO_CODE_MAX_DAYS = 90
# A linking page asking again this soon is answered with the code already emailed.
LINK_AGAIN_SECONDS = 60
# How long after an owner says from the app that a linking is coming it needs no code.
LINK_EXPECTED_SECONDS = 300

# What a refused request is answered with.
_STATUS = {
    "bad_request": HTTPStatus.BAD_REQUEST,
    "bad_email": HTTPStatus.BAD_REQUEST,
    "weak_password": HTTPStatus.BAD_REQUEST,
    "wrong": HTTPStatus.FORBIDDEN,
    "bad_code": HTTPStatus.FORBIDDEN,
    "expired": HTTPStatus.GONE,
    "locked": HTTPStatus.TOO_MANY_REQUESTS,
    "too_many_emails": HTTPStatus.TOO_MANY_REQUESTS,
    "no_email": HTTPStatus.SERVICE_UNAVAILABLE,
    "email_unproved": HTTPStatus.FORBIDDEN,
    "not_ready": HTTPStatus.SERVICE_UNAVAILABLE,
    "not_yours": HTTPStatus.FORBIDDEN,
    "not_owner": HTTPStatus.FORBIDDEN,
    "last_owner": HTTPStatus.CONFLICT,
    "already": HTTPStatus.CONFLICT,
    "not_invited": HTTPStatus.NOT_FOUND,
    "no_proof": HTTPStatus.FORBIDDEN,
    "not_joined": HTTPStatus.NOT_FOUND,
    "changed": HTTPStatus.CONFLICT,
}
# Refusals that count as a failed login for Home Assistant's own guard.
_WRONG_LOGIN = ("wrong", "bad_code")

# No condition on when the password was last set.
_ANY_TIME = object()


def _wrong() -> AccountError:
    """The one answer to a wrong email and to a wrong password."""
    return AccountError("wrong", "The email or the password is not right.")


class AppAccount:
    """The house's people for the app, and the phones signed in for each."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, syncer: Any, scheduler: Any, version: str
    ) -> None:
        self.hass = hass
        self.version = version
        self._syncer = syncer
        self._scheduler = scheduler
        self._paired_name: str | None = entry.data.get(CONF_HOUSE_NAME)
        self._store: Store[dict[str, Any]] = Store(hass, 1, STORE_NAME)
        self._kept: dict[str, Any] = {}
        self._door = Door()
        # A new owner's email waiting for its code, by the code's challenge; and,
        # once proved, the ticket that makes the login with it.
        self._proving: dict[str, str] = {}
        self._tickets: dict[str, dict[str, Any]] = {}
        # Whose code a challenge waits for (signing in, a new password, joining), by person id.
        self._whose: dict[str, str] = {}
        # The last code emailed for linking an assistant: (person, service) -> (challenge, when).
        self._link_asked: dict[tuple[str, str], tuple[str, float]] = {}
        # The linkings an owner said from the app are coming: (person, assistant) -> when.
        self._link_expected: dict[tuple[str, str], float] = {}
        # A password nobody has, so that a wrong email takes as long to refuse as a wrong password.
        self._no_password: dict[str, Any] | None = None

    async def async_load(self) -> None:
        self._kept = await self._store.async_load() or {}
        changed = people.migrate(self._kept)
        if not self._kept.get("local_id"):
            # A name for this house where the website gave it none.
            self._kept["local_id"] = uuid.uuid4().hex
            changed = True
        if changed:
            await self._store.async_save(self._kept)

    # --- what the house is, and where --------------------------------------

    @property
    def house_id(self) -> str:
        return str(self._syncer.house_id or self._kept["local_id"])

    @property
    def name(self) -> str:
        return self._paired_name or self.hass.config.location_name or "Home"

    @property
    def home(self) -> str | None:
        """The address inside the house, from Home Assistant's own network setting."""
        try:
            return clean_address(get_url(self.hass, allow_external=False, allow_cloud=False))
        except NoURLAvailableError:
            return None

    @property
    def outside(self) -> str | None:
        """The address from anywhere, as entered in the form's Settings."""
        schedule = self._scheduler.schedule
        settings = schedule.get("settings") if isinstance(schedule, dict) else None
        return clean_address(settings.get("outside_address")) if isinstance(settings, dict) else None

    @property
    def has_account(self) -> bool:
        """Whether anyone has a login here."""
        return bool(people.joined(self._kept))

    def person_of(self, user_id: str | None) -> dict[str, Any] | None:
        """The person a Home Assistant user is, with their kind of login; None for anyone else."""
        person = people.by_user(self._kept, user_id)
        return {"id": person["id"], "role": person.get("role")} if person else None

    def _owner(self) -> dict[str, Any] | None:
        found = people.owners(self._kept)
        return found[0] if found else None

    def no_code_until(self, now: float) -> float | None:
        """Until when a phone signs in with no emailed code, where that is so now."""
        until = self._kept.get("no_code_until")
        if not self.has_account or not isinstance(until, (int, float)) or until <= now:
            return None
        return float(until)

    def hello(self) -> dict[str, Any]:
        """What anyone who reaches the house is told: enough to know it is the right house."""
        return {
            "house_id": self.house_id,
            "name": self.name,
            "version": self.version,
            "account": self.has_account,
        }

    def info(self, user_id: str | None = None) -> dict[str, Any]:
        """What a signed-in phone is told each time it connects."""
        person = people.by_user(self._kept, user_id) if user_id else None
        return {
            "house_id": self.house_id,
            "name": self.name,
            "version": self.version,
            "home": self.home,
            "outside": self.outside,
            # The phone's login: a phone signed in to several homes links
            # them by its email (integration 0.52.0), and its kind of login
            # says what the app shows.
            "email": person.get("email") if person else None,
            "role": person.get("role") if person else None,
            # A kiosk set up by a code has a name and no email.
            "kiosk_name": person.get("name") if person and person.get("kiosk") else None,
            # When this login's password was last set here: a phone that kept a
            # new password for later sets it only if nothing changed since.
            "password_at": person.get("password_at") if person else None,
        }

    # --- the Home Assistant users and their tokens ----------------------------

    async def _async_owner_known(self) -> None:
        """Home Assistant makes the first user it is given the owner: it must have one already."""
        if not any(known.is_owner for known in await self.hass.auth.async_get_users()):
            raise AccountError(
                "not_ready", "Home Assistant has no owner yet. Finish setting it up first."
            )

    async def _async_user(self, person: dict[str, Any], create: bool = False) -> User | None:
        """A person's own Home Assistant user, made where it is asked for and missing."""
        user_id = person.get("user_id")
        user = await self.hass.auth.async_get_user(user_id) if user_id else None
        if user is None and create:
            # Home Assistant makes the first user it is given the owner, who
            # is an administrator. The app's users must never be that.
            await self._async_owner_known()
            user = await self.hass.auth.async_create_user(
                f"{USER_PREFIX}{person.get('email') or 'kiosk, ' + str(person.get('name'))}",
                group_ids=[GROUP_ID_USER],
            )
            person["user_id"] = user.id
            await self._store.async_save(self._kept)
        return user

    async def _async_remove_user(self, person: dict[str, Any]) -> None:
        user = await self._async_user(person)
        if user is not None:
            try:
                await self.hass.auth.async_remove_user(user)
            except ValueError:
                _LOGGER.debug("A person's Home Assistant user could not be removed", exc_info=True)
        person["user_id"] = None

    @staticmethod
    def _phones(user: User | None) -> list[RefreshToken]:
        if user is None:
            return []
        return sorted(
            (token for token in user.refresh_tokens.values() if token.client_id == APP_CLIENT_ID),
            key=lambda token: token.created_at,
        )

    async def _async_drop_old_phones(self, user: User | None = None, install: str | None = None) -> None:
        """Take away the phones' entries that are left over (Nosson, 17 December 2026).

        A phone that signs in again had its earlier entry left behind, and
        nothing ever cleared one: the list of phones only grew. Two kinds go:
        an earlier entry of the same install of the app, where ``user`` and
        ``install`` are given (the app sends a random id it keeps); and any
        phone's entry not used for nine months, whoever's it is. A phone is
        never matched by its name: two phones can both be called "iPhone".
        """
        installs: dict[str, str] = dict(self._kept.get("installs") or {})
        cutoff = datetime.now(UTC) - timedelta(days=UNUSED_PHONE_DAYS)
        users = [await self._async_user(person) for person in people.people(self._kept)]
        alive: set[str] = set()
        for one in users:
            for token in self._phones(one):
                same = (
                    install is not None
                    and user is not None
                    and one is not None
                    and one.id == user.id
                    and installs.get(token.id) == install
                )
                last = token.last_used_at or token.created_at
                if same or last < cutoff:
                    self.hass.auth.async_remove_refresh_token(token)
                else:
                    alive.add(token.id)
        kept = {token_id: which for token_id, which in installs.items() if token_id in alive}
        if kept != (self._kept.get("installs") or {}):
            self._kept["installs"] = kept
            await self._store.async_save(self._kept)

    async def _async_tokens(
        self, person: dict[str, Any], phone: str, remote_ip: str | None, install: Any = None
    ) -> dict[str, Any]:
        """Sign one phone in for a person: its own token, and what it needs to connect."""
        user = await self._async_user(person, create=True)
        assert user is not None
        install = clean_install(install)
        # This install's earlier entry goes, and any phone's left unused for nine months.
        await self._async_drop_old_phones(user, install)
        token = await self.hass.auth.async_create_refresh_token(
            user,
            client_id=APP_CLIENT_ID,
            client_name=f"{PHONE_PREFIX}{phone}",
            token_type=TOKEN_TYPE_NORMAL,
        )
        if install is not None:
            self._kept.setdefault("installs", {})[token.id] = install
            await self._store.async_save(self._kept)
        # Home Assistant's own 90 days are turned off: the house itself drops a
        # phone left unused for nine months (Nosson, 17 December 2026).
        set_expiry = getattr(self.hass.auth, "async_set_expiry", None)
        if set_expiry is not None:
            try:
                answer = set_expiry(token, enable_expiry=False)
                if asyncio.iscoroutine(answer):
                    await answer
            except Exception:  # noqa: BLE001 - the phone is signed in all the same
                _LOGGER.debug("The token's expiry could not be turned off", exc_info=True)
        access = self.hass.auth.async_create_access_token(token, remote_ip)
        return {
            "refresh_token": token.token,
            "access_token": access,
            "expires_in": int(token.access_token_expiration.total_seconds()),
            "client_id": APP_CLIENT_ID,
            "phone": token.id,
            **self.info(user.id),
        }

    # --- the first phone: the set-up code, the email proved, then the password ----
    #
    # Nosson, 13 December 2026: after the code is scanned the app first asks
    # the house whether it can be used ("check"); and where the house can
    # email, the email is proved with an emailed code ("start", "verify")
    # before a password is chosen ("account"). A house with no website cannot
    # email, and makes the login with no code, as before. The person made
    # this way is the home's owner; with people there already, the set-up
    # code starts over, and every one of them is removed.

    async def async_setup_check(self, data: dict[str, Any], remote_ip: str | None) -> dict[str, Any]:
        """The set-up code scanned: whether it can make the login here. It is not used up."""
        # A kiosk's code goes through the same scan (Nosson, 19 December 2026): the
        # app is told so, and sets the tablet up with it at once.
        kiosk = self._door.kiosk_code(data.get("setup_code"), time.time())
        if kiosk is not None:
            await self._async_owner_known()
            return {"ok": True, "kiosk": True, "kiosk_name": kiosk, "name": self.name}
        self._door.check_setup_code(data.get("setup_code"), time.time())
        await self._async_owner_known()
        return {
            "ok": True,
            "name": self.name,
            # People are there already: making one starts over.
            "replaces": self.has_account,
            # Whether the email will be proved with an emailed code.
            "email_code": self._syncer.paired,
        }

    async def async_kiosk(self, data: dict[str, Any], remote_ip: str | None) -> dict[str, Any]:
        """A wall tablet gives its kiosk code: it is registered at the home and signed in.

        It has no email and no password (Nosson, 19 December 2026: "they dont
        need an account they just need to be registered on the owners
        account"). Its own Home Assistant user is no administrator, and its
        kind of login is a kiosk's. An owner, or the administrator, removes it.
        """
        name = self._door.kiosk_code(data.get("setup_code"), time.time(), use=True)
        if name is None:
            raise AccountError("bad_code", "That code is not right, or it has run out. Ask for a new one.")
        await self._async_owner_known()
        kiosk = people.add_kiosk(self._kept, name, datetime.now(UTC).isoformat())
        await self._store.async_save(self._kept)
        return await self._async_tokens(kiosk, clean_phone_name(data.get("phone") or name), remote_ip, data.get("install"))

    def _kiosk_shown(self, name: str, code: str, until: float) -> dict[str, Any]:
        return {
            "name": name,
            "code": show_setup_code(code),
            "link": setup_link(code, self.house_id, self.name, self.home, self.outside, kiosk=True),
            "until": datetime.fromtimestamp(until, UTC).isoformat(),
            "minutes": SETUP_SECONDS // 60,
        }

    async def async_new_kiosk_code(self, by: str | None, name: Any) -> dict[str, Any]:
        """Make the code a wall tablet scans. ``by`` is an owner's user, or None for the administrator."""
        if by is not None:
            self._owner_of(by)
        name = clean_phone_name(name)
        return self._kiosk_shown(name, *self._door.new_kiosk_code(name, time.time()))

    async def async_rename_kiosk(self, by: str | None, person_id: Any, name: Any) -> dict[str, Any]:
        """Give a kiosk another name. ``by`` is an owner's user, or None for the administrator."""
        if by is not None:
            self._owner_of(by)
        kiosk = people.by_id(self._kept, person_id)
        if kiosk is None or not kiosk.get("kiosk"):
            raise AccountError("bad_request", "That kiosk is not at this home.")
        kiosk["name"] = clean_phone_name(name)
        user = await self._async_user(kiosk)
        if user is not None:
            await self.hass.auth.async_update_user(user, name=f"{USER_PREFIX}kiosk, {kiosk['name']}")
        await self._store.async_save(self._kept)
        return people.shown(kiosk)

    # --- a person changes their own email (Nosson, 19 December 2026) -------------------
    #
    # A signed-in phone asks; a code is emailed to the new address, and typed
    # back, before anything changes. The home then leaves the new email's
    # proof on the website, and the phone shows it to the person's other homes
    # on it, which change the email with no code of their own.

    def _new_email_for(self, user_id: str | None, email: Any) -> tuple[dict[str, Any], str]:
        person = self._yours(user_id)
        if person.get("kiosk") or person.get("role") == people.KIOSK:
            raise AccountError("not_owner", "A kiosk has no email.")
        email = clean_email(email)
        if email == person.get("email"):
            raise AccountError("bad_request", "That is already your email.")
        if people.by_email(self._kept, email) is not None:
            raise AccountError("already", "That email already has a login at this home.")
        return person, email

    async def _async_take_email(self, person: dict[str, Any], email: str) -> None:
        person["email"] = email
        user = await self._async_user(person)
        if user is not None:
            await self.hass.auth.async_update_user(user, name=f"{USER_PREFIX}{email}")
        await self._store.async_save(self._kept)
        await self.async_tell_website()

    async def async_change_email(self, user_id: str | None, email: Any, password: Any) -> dict[str, Any]:
        """First step: the password is checked, and a code is emailed to the new address.

        A house with no website changes it at once. The password is asked for
        because whoever holds the email can choose a new password.
        """
        await self.async_check_own_password(user_id, password)
        person, email = self._new_email_for(user_id, email)
        if not self._syncer.paired:
            await self._async_take_email(person, email)
            return {"changed": True, "email": email}
        challenge, code = self._door.new_challenge("email", "", time.time())
        changing: dict[str, tuple[str, str]] = self.__dict__.setdefault("_changing", {})
        changing[challenge] = (person["id"], email)
        try:
            await self._async_email(code, "sign_in", send_to=email)
        except AccountError:
            self._door.forget_challenge(challenge)
            changing.pop(challenge, None)
            raise
        return {"changed": False, "challenge": challenge, "minutes": CODE_SECONDS // 60}

    async def async_change_email_code(self, user_id: str | None, challenge: Any, code: Any) -> dict[str, Any]:
        """Second step: the code typed back. The email is changed, and its proof left for the other homes."""
        person = self._yours(user_id)
        changing: dict[str, tuple[str, str]] = self.__dict__.setdefault("_changing", {})
        held = changing.get(challenge) if isinstance(challenge, str) else None
        if held is None or held[0] != person["id"]:
            raise AccountError("bad_code", "That code is not right.")
        self._door.answer(challenge, code, "email", time.time())
        changing.pop(challenge, None)
        _, email = self._new_email_for(user_id, held[1])
        await self._async_take_email(person, email)
        return {"email": email, "proof": await self._async_leave_proof(person)}

    async def async_change_email_proof(
        self, user_id: str | None, email: Any, proof: Any, password: Any
    ) -> dict[str, Any]:
        """Another home of the person's proved the new email: this one takes it with that proof and the password."""
        await self.async_check_own_password(user_id, password)
        person, email = self._new_email_for(user_id, email)
        if not await self._async_proof_holds({"email": email}, proof):
            raise AccountError("no_proof", "The new email was not proved.")
        await self._async_take_email(person, email)
        return {"email": email}

    async def async_create_start(self, data: dict[str, Any], remote_ip: str | None) -> dict[str, Any]:
        """The owner's email: a code is emailed to it, to prove it is the client's."""
        now = time.time()
        email = clean_email(data.get("email"))
        phone = clean_phone_name(data.get("phone"))
        self._door.check_setup_code(data.get("setup_code"), now)
        await self._async_owner_known()
        if not self._syncer.paired:
            return {"email_code": False}
        challenge, code = self._door.new_challenge("create", phone, now)
        assert code is not None
        try:
            await self._async_email(code, "create", send_to=email)
        except AccountError:
            self._door.forget_challenge(challenge)
            raise
        self._proving[challenge] = email
        return {"email_code": True, "challenge": challenge, "minutes": CODE_SECONDS // 60}

    async def async_create_verify(self, data: dict[str, Any], remote_ip: str | None) -> dict[str, Any]:
        """The emailed code: the email is the client's. Returns a ticket for making the login."""
        now = time.time()
        challenge = data.get("challenge")
        phone = self._door.answer(challenge, data.get("code"), "create", now)
        email = self._proving.pop(challenge, None) if isinstance(challenge, str) else None
        if email is None:
            raise AccountError("expired", "That code has run out. Start again.")
        self._tickets = {name: held for name, held in self._tickets.items() if now < held["until"]}
        ticket = uuid.uuid4().hex
        self._tickets[ticket] = {"email": email, "phone": phone, "until": now + CODE_SECONDS}
        return {"ticket": ticket, "email": email}

    async def async_create(self, data: dict[str, Any], remote_ip: str | None) -> dict[str, Any]:
        """The first phone: make the owner's login with a set-up code, and sign that phone in.

        Where the house can email, the email is the one proved by the emailed
        code (``ticket``); with none the login is not made.
        """
        if self._syncer.paired:
            held = self._tickets.get(data.get("ticket")) if isinstance(data.get("ticket"), str) else None
            if held is None or time.time() >= held["until"]:
                raise AccountError(
                    "email_unproved", "Confirm the email with the code sent to it first."
                )
            email = held["email"]
            phone = held["phone"]
        else:
            email = clean_email(data.get("email"))
            phone = clean_phone_name(data.get("phone"))
        password = check_new_password(data.get("password"))
        # Checked last, so that a mistyped password does not use the code up.
        self._door.use_setup_code(data.get("setup_code"), time.time())
        self._tickets.pop(data.get("ticket"), None)
        await self._async_owner_known()

        kept = await self.hass.async_add_executor_job(scramble, password)
        # Starting over: the owner from before keeps their Home Assistant user,
        # with every phone signed out; everyone else is removed.
        before = self._owner()
        user_id: str | None = None
        for person in list(people.people(self._kept)):
            if person is before:
                user = await self._async_user(person)
                if user is not None:
                    for token in list(user.refresh_tokens.values()):
                        self.hass.auth.async_remove_refresh_token(token)
                    user_id = user.id
                continue
            await self._async_remove_user(person)
        owner = {
            "id": uuid.uuid4().hex,
            "email": email,
            "password": kept,
            "user_id": user_id,
            "role": people.OWNER,
            "made": datetime.now(UTC).isoformat(),
            "password_at": int(time.time()),
        }
        self._kept["people"] = [owner]
        # A new login asks for the emailed code, whatever the one before did.
        self._kept.pop("no_code_until", None)
        await self._store.async_save(self._kept)
        self._door = Door()
        tokens = await self._async_tokens(owner, phone, remote_ip, data.get("install"))
        self.hass.async_create_task(self.async_tell_website())
        return tokens

    # --- a person's password ----------------------------------------------------

    async def _async_right(self, email: Any, password: Any) -> dict[str, Any] | None:
        """The person with this email and password, or None. Takes as long either way."""
        try:
            email = clean_email(email)
        except AccountError:
            email = None
        person = people.by_email(self._kept, email)
        if person is not None and person.get("password"):
            against = person["password"]
        else:
            person = None
            if self._no_password is None:
                self._no_password = await self.hass.async_add_executor_job(
                    scramble, uuid.uuid4().hex
                )
            against = self._no_password
        right = await self.hass.async_add_executor_job(matches, password, against)
        return person if person is not None and right else None

    async def async_sign_in(self, data: dict[str, Any], remote_ip: str | None) -> dict[str, Any]:
        """A later phone, first step: the email and password. A code is emailed to that person.

        While the administrator has left the code out, this step signs the
        phone in where the app says it can take that (``skip_code``), and the
        answer is the one the code's step gives. An app from before that is
        answered as always, with nothing emailed, and whatever it sends as the
        code signs it in. Wrong passwords are counted, and lock signing in,
        as always.
        """
        now = time.time()
        self._door.check_not_locked(now)
        person = await self._async_right(data.get("email"), data.get("password"))
        if person is None:
            # Someone added here who has not joined yet has no password to be
            # right. Where the phone shows that the email was just proved at
            # another home, it is told so, and no wrong password is counted:
            # the app, linking a person's homes, then knows this is no home
            # of theirs to sign in to yet (integration 0.52.1).
            try:
                added = people.by_email(self._kept, clean_email(data.get("email")))
            except AccountError:
                added = None
            if (
                added is not None
                and not added.get("password")
                and data.get("proof") is not None
                and await self._async_proof_holds(added, data.get("proof"))
            ):
                raise AccountError("not_joined", "This email was added to this home and has not joined it yet.")
            self._door.wrong_password(now)
            # The person whose email it is, where they have a password here, is emailed at the
            # second wrong one (Nosson, 17 December 2026). Sent behind the answer, which takes
            # as long either way; a website from before migration 0018 refuses it, and nothing
            # else changes.
            if added is not None and added.get("password") and self._door.warn_due(added["email"], now):
                self.hass.async_create_task(self._async_warn(added["email"]))
            raise _wrong()
        self._door.right_password()
        self._door.right_for(person["email"])
        phone = clean_phone_name(data.get("phone"))
        # The email was just proved at another home with this login: no code is emailed.
        if data.get("skip_code") is True and data.get("proof") is not None:
            if await self._async_proof_holds(person, data.get("proof")):
                return await self._async_tokens(person, phone, remote_ip, data.get("install"))
            if data.get("proof_only") is True:
                # The app is signing in to the login's other homes by itself,
                # after the code was typed at one: with no proof this home
                # emails nothing, and is signed in to on its own later.
                raise AccountError("no_proof", "This home asks for its own emailed code.")
        if self.no_code_until(now) is not None:
            _LOGGER.info("A phone is signing in to the app with no emailed code: %s", phone)
            if data.get("skip_code") is True:
                return await self._async_tokens(person, phone, remote_ip, data.get("install"))
            challenge, _ = self._door.new_challenge("sign_in", phone, now, any_code=True)
            self._whose[challenge] = person["id"]
            return {"challenge": challenge, "minutes": CODE_SECONDS // 60}
        return await self._async_send_code("sign_in", person, phone, now)

    async def _async_warn(self, email: str) -> None:
        try:
            await self._async_email(None, "warning", send_to=email)
        except AccountError as err:
            _LOGGER.debug("The wrong-password email was not sent: %s", err)

    def _person_for(self, challenge: Any) -> dict[str, Any]:
        """Whose code was just answered: the person must still be here."""
        person_id = self._whose.pop(challenge, None) if isinstance(challenge, str) else None
        person = people.by_id(self._kept, person_id)
        if person is None:
            raise _wrong()
        return person

    async def async_sign_in_code(
        self, data: dict[str, Any], remote_ip: str | None
    ) -> dict[str, Any]:
        """A later phone, second step: the emailed code signs it in."""
        challenge = data.get("challenge")
        phone = self._door.answer(challenge, data.get("code"), "sign_in", time.time())
        person = self._person_for(challenge)
        if not person.get("password"):
            raise _wrong()
        tokens = await self._async_tokens(person, phone, remote_ip, data.get("install"))
        proof = await self._async_leave_proof(person)
        return {**tokens, "proof": proof} if proof else tokens

    async def _async_leave_proof(self, person: dict[str, Any], reset: bool = False) -> str | None:
        """Note on the website that this person's email was just proved here.

        The phone shows the proof to its other homes with the same login, and
        they sign it in with the password alone (migration 0012; Nosson, 13
        December 2026). Where it cannot be left, nothing else changes.
        """
        if not self._syncer.paired:
            return None
        # A proof left by a new password chosen with an emailed code says so in its name: only
        # such a one lets the person's other homes take the new password (``async_reset_proof``).
        proof = ("reset-" if reset else "") + uuid.uuid4().hex + uuid.uuid4().hex
        try:
            await self._syncer.async_call_website(
                "automations_put_email_proof", email=person["email"], proof=proof
            )
        except WebsiteError as err:
            _LOGGER.debug("The email's proof was not left on the website: %s", err)
            return None
        return proof

    async def _async_proof_holds(self, person: dict[str, Any], proof: Any) -> bool:
        """Whether a proof another home left for this person's email is real and fresh."""
        if not isinstance(proof, str) or not proof or not self._syncer.paired:
            return False
        try:
            held = await self._syncer.async_call_website(
                "automations_check_email_proof", email=person["email"], proof=proof
            )
        except WebsiteError as err:
            _LOGGER.debug("The email's proof could not be checked: %s", err)
            return False
        return held is True

    async def async_reset(self, data: dict[str, Any], remote_ip: str | None) -> dict[str, Any]:
        """A forgotten password, first step: a code is emailed to that person's email."""
        try:
            email = clean_email(data.get("email"))
        except AccountError:
            email = None
        person = people.by_email(self._kept, email)
        if person is None or not person.get("password"):
            # Answered as if a code went out, so that nobody learns whose house this is.
            return {"challenge": Door.empty_challenge(), "minutes": CODE_SECONDS // 60}
        return await self._async_send_code(
            "reset", person, clean_phone_name(data.get("phone")), time.time()
        )

    async def async_reset_code(
        self, data: dict[str, Any], remote_ip: str | None
    ) -> dict[str, Any]:
        """A forgotten password, second step: the code and a new password sign the phone in."""
        # Checked first, so that a password that is too short does not use the code up.
        password = check_new_password(data.get("password"))
        challenge = data.get("challenge")
        phone = self._door.answer(challenge, data.get("code"), "reset", time.time())
        person = self._person_for(challenge)
        person["password"] = await self.hass.async_add_executor_job(scramble, password)
        person["password_at"] = int(time.time())
        await self._store.async_save(self._kept)
        # Whoever holds the email is in: the count of wrong passwords starts again.
        self._door.right_password()
        self._door.right_for(person["email"])
        tokens = await self._async_tokens(person, phone, remote_ip, data.get("install"))
        proof = await self._async_leave_proof(person, reset=True)
        return {**tokens, "proof": proof} if proof else tokens

    async def async_reset_proof(
        self, data: dict[str, Any], remote_ip: str | None
    ) -> dict[str, Any]:
        """The new password a person just chose at another of their homes, with an emailed code.

        The phone passes it along (Nosson, 17 December 2026: "shouldnt the phone pass it
        along?"): this home takes it, and signs the phone in, where the proof that home left
        for the email is one a new password leaves, and is real and fresh. The emailed code
        proved the email, as this home's own code for a new password would have.
        """
        password = check_new_password(data.get("password"))
        self._door.check_not_locked(time.time())
        try:
            email = clean_email(data.get("email"))
        except AccountError:
            email = None
        person = people.by_email(self._kept, email)
        proof = data.get("proof")
        if (
            person is None
            or not person.get("password")
            or not isinstance(proof, str)
            or not proof.startswith("reset-")
            or not await self._async_proof_holds(person, proof)
        ):
            raise AccountError("no_proof", "This home asks for its own emailed code.")
        person["password"] = await self.hass.async_add_executor_job(scramble, password)
        person["password_at"] = int(time.time())
        await self._store.async_save(self._kept)
        self._door.right_for(person["email"])
        return await self._async_tokens(
            person, clean_phone_name(data.get("phone")), remote_ip, data.get("install")
        )

    # --- a person an owner added joins from their phone ------------------------

    async def async_join(self, data: dict[str, Any], remote_ip: str | None) -> dict[str, Any]:
        """An invited person's email: a code is emailed to it.

        An email that was not added here, or has joined already, is told so:
        the app tries each home the website lists for the email, and the
        website already says which homes those are.
        """
        try:
            email = clean_email(data.get("email"))
        except AccountError:
            email = None
        person = people.by_email(self._kept, email)
        if person is None or person.get("password"):
            raise AccountError(
                "not_invited",
                "That email was not added to this home, or has joined it already. If it has, sign in instead.",
            )
        return await self._async_send_code(
            "join", person, clean_phone_name(data.get("phone")), time.time()
        )

    async def async_join_code(self, data: dict[str, Any], remote_ip: str | None) -> dict[str, Any]:
        """The emailed code and the person's password: their login is made, and the phone signed in.

        A person who has a login at another home of theirs gives the same
        password; the app checks it there first.
        """
        password = check_new_password(data.get("password"))
        challenge = data.get("challenge")
        phone = self._door.answer(challenge, data.get("code"), "join", time.time())
        person = self._person_for(challenge)
        if person.get("password"):
            raise _wrong()
        person["password"] = await self.hass.async_add_executor_job(scramble, password)
        person["password_at"] = int(time.time())
        person["made"] = datetime.now(UTC).isoformat()
        person.pop("invited", None)
        await self._store.async_save(self._kept)
        tokens = await self._async_tokens(person, phone, remote_ip, data.get("install"))
        # The emailed code was just typed back: the email is proved, as when
        # signing in, so the person's other homes take the phone with the
        # password alone where it is the same one (integration 0.52.1).
        proof = await self._async_leave_proof(person)
        return {**tokens, "proof": proof} if proof else tokens

    # --- emails --------------------------------------------------------------------

    async def _async_send_code(
        self, purpose: str, person: dict[str, Any], phone: str, now: float
    ) -> dict[str, Any]:
        challenge, code = self._door.new_challenge(purpose, phone, now)
        assert code is not None
        try:
            await self._async_email(code, purpose, send_to=person["email"])
        except AccountError:
            self._door.forget_challenge(challenge)
            raise
        self._whose[challenge] = person["id"]
        return {"challenge": challenge, "minutes": CODE_SECONDS // 60}

    async def _async_email(self, code: str | None, purpose: str, send_to: str | None = None) -> None:
        """Ask the website to email a person: a code, or (``invite``) that they were added.

        A new owner's email (``create``) goes to the email being proved; every
        other email only to one of the house's people, which the website is
        told first. A website from before migration 0013 takes a sign-in or
        new-password code with no address, and sends it to the one it holds.
        """
        if not self._syncer.paired:
            raise AccountError(
                "no_email",
                "This house is not connected to the Ryton website, so it cannot email a code.",
            )
        failed = AccountError(
            "no_email",
            "The email could not be sent. Check the house's internet and try again.",
        )
        try:
            if purpose == "create":
                await self._syncer.async_call_website(
                    "automations_send_app_code", code=code, purpose=purpose, send_to=send_to
                )
                return
            await self._async_put_people()
            try:
                await self._syncer.async_call_website(
                    "automations_send_app_code", code=code, purpose=purpose, send_to=send_to
                )
            except WebsiteRefused as err:
                # A website from before migration 0021 has no words for linking an
                # assistant: the sign-in email carries the code there.
                if not purpose.startswith("link_") or "bad purpose" not in str(err):
                    raise
                await self._syncer.async_call_website(
                    "automations_send_app_code", code=code, purpose="sign_in", send_to=send_to
                )
        except WebsiteError as err:
            _LOGGER.warning("The app's email could not be sent: %s", err)
            raise failed from err

    # --- what the website is told ------------------------------------------------

    async def _async_put_people(self) -> None:
        """Send the website every person's email and the house's addresses, where they changed.

        A website from before migration 0013 holds one email for a house: it
        is then sent the owner's alone.
        """
        # An email a person is changing to is told too, so that its code can be emailed to it.
        found = sorted({*people.emails(self._kept), *(email for name, (_, email) in getattr(self, "_changing", {}).items() if name in self._door._waiting)})
        home, outside = self.home, self.outside
        try:
            await self._syncer.async_send_once(
                "app_people",
                "automations_put_app_people",
                f"{' '.join(found)} {home} {outside}",
                emails=found,
                home_address=home,
                outside_address=outside,
            )
        except WebsiteRefused as err:
            _LOGGER.debug("The website keeps one email for a house: %s", err)
            owner = self._owner()
            email = owner["email"] if owner else None
            await self._syncer.async_send_once(
                "app_account",
                "automations_put_app_account",
                f"{email} {home} {outside}",
                email=email,
                home_address=home,
                outside_address=outside,
            )

    async def async_tell_website(self) -> None:
        """Send the website the people's emails and the house's addresses, where they changed.

        The website tells the app which house an email belongs to. It is told
        nothing else, and never a password.
        """
        if not self._syncer.paired:
            return
        if (
            not people.people(self._kept)
            and not self._syncer.was_sent("app_account")
            and not self._syncer.was_sent("app_people")
        ):
            return
        try:
            await self._async_put_people()
        except WebsiteError as err:
            # A website that does not keep accounts yet must not make the sync fail.
            _LOGGER.debug("The app's people were not sent to the website: %s", err)

    # --- the administrator's side ----------------------------------------------

    async def async_status(self) -> dict[str, Any]:
        await self._async_drop_old_phones()
        now = time.time()
        out = self._door.setup_code(now)
        no_code = self.no_code_until(now)
        shown_people = []
        all_phones = []
        for person in people.people(self._kept):
            phones = [
                {
                    "id": token.id,
                    "name": (token.client_name or "").removeprefix(PHONE_PREFIX) or "A phone",
                    "added": token.created_at.isoformat(),
                    "last_used": token.last_used_at.isoformat() if token.last_used_at else None,
                    "email": person.get("email"),
                }
                for token in self._phones(await self._async_user(person))
            ]
            all_phones.extend(phones)
            shown_people.append({**people.shown(person), "phones": phones})
        owner = self._owner()
        return {
            "account": self.has_account,
            # Until when a phone signs in with the email and password alone.
            "no_code_until": datetime.fromtimestamp(no_code, UTC).isoformat() if no_code else None,
            # The first owner's email, and every phone: as before people.
            "email": owner.get("email") if owner else None,
            "phones": all_phones,
            "people": shown_people,
            # Google Assistant and Alexa, as owners linked them.
            "links": await self._async_links_shown(),
            "house_id": self.house_id,
            "name": self.name,
            "home": self.home,
            "outside": self.outside,
            "paired": bool(self._syncer.paired),
            "setup": self._setup_shown(*out) if out else None,
        }

    def _setup_shown(self, code: str, until: float) -> dict[str, Any]:
        return {
            "code": show_setup_code(code),
            "link": setup_link(code, self.house_id, self.name, self.home, self.outside),
            "until": datetime.fromtimestamp(until, UTC).isoformat(),
            "minutes": SETUP_SECONDS // 60,
            # Used while the house has people, it starts over.
            "replaces": self.has_account,
        }

    @callback
    def async_new_setup_code(self) -> dict[str, Any]:
        """Make a set-up code for the first phone. It takes the place of any made before."""
        return self._setup_shown(*self._door.new_setup_code(time.time()))

    async def async_set_no_code(self, days: int) -> None:
        """Leave the emailed code out for so many days from now. None: ask for it again."""
        if days <= 0:
            self._kept.pop("no_code_until", None)
        else:
            if not self.has_account:
                raise AccountError("not_ready", "This house has no account for the app yet.")
            self._kept["no_code_until"] = time.time() + min(days, NO_CODE_MAX_DAYS) * 86400
        await self._store.async_save(self._kept)

    async def async_sign_out_phone(self, phone_id: str) -> bool:
        for person in people.people(self._kept):
            for token in self._phones(await self._async_user(person)):
                if token.id == phone_id:
                    self.hass.auth.async_remove_refresh_token(token)
                    return True
        return False

    # --- links: Google Assistant and Alexa, an owner's (Nosson, 22 December 2026) ----
    #
    # A link is the key our voice server holds for one owner of this home: an
    # entry of that owner in Home Assistant, as a phone is, good for this home
    # only (rule 6). Only an owner links. It is made from the app, which is
    # signed in already, or on the server's page with a code emailed to the
    # owner; no password passes through the server.

    @staticmethod
    def _links(user: User | None) -> list[RefreshToken]:
        if user is None:
            return []
        return sorted(
            (token for token in user.refresh_tokens.values() if (token.client_id or "").startswith(VOICE_CLIENT_ID)),
            key=lambda token: token.created_at,
        )

    def link_of(self, user_id: str | None, token_id: str | None) -> str | None:
        """The assistant a request's key is a link of, where it is an owner's link; else None."""
        person = people.by_user(self._kept, user_id)
        if person is None or person.get("role") != people.OWNER or not token_id:
            return None
        token = self.hass.auth.async_get_refresh_token(token_id)
        if token is None or not (token.client_id or "").startswith(VOICE_CLIENT_ID):
            return None
        return assistants.clean_service(token.client_id.removeprefix(VOICE_CLIENT_ID))

    @staticmethod
    def _local_key(token: RefreshToken) -> str:
        """A link's key for the home's own network: made from the link's key, never the key itself."""
        return hmac.new(token.token.encode(), b"ryton-home-local", hashlib.sha256).hexdigest()

    def local_key_of(self, token_id: str | None) -> str | None:
        """The key a Google speaker in the home shows the house, for the link a request came by."""
        token = self.hass.auth.async_get_refresh_token(token_id) if token_id else None
        if token is None or not (token.client_id or "").startswith(VOICE_CLIENT_ID):
            return None
        return self._local_key(token)

    async def async_link_by_local_key(self, key: Any) -> tuple[str, str] | None:
        """The owner's user and the assistant a local key is of, where it is a Google link's."""
        if not isinstance(key, str) or len(key) != 64:
            return None
        for person in people.owners(self._kept):
            user = await self._async_user(person)
            for token in self._links(user):
                service = assistants.clean_service((token.client_id or "").removeprefix(VOICE_CLIENT_ID))
                if service == assistants.GOOGLE and hmac.compare_digest(self._local_key(token), key):
                    return user.id, service
        return None

    async def _async_link(self, person: dict[str, Any], service: str, remote_ip: str | None) -> dict[str, Any]:
        """Make an owner's link for one assistant. An earlier one of theirs for it gives way."""
        user = await self._async_user(person, create=True)
        assert user is not None
        client_id = f"{VOICE_CLIENT_ID}{service}"
        for token in self._links(user):
            if token.client_id == client_id:
                self.hass.auth.async_remove_refresh_token(token)
        token = await self.hass.auth.async_create_refresh_token(
            user,
            client_id=client_id,
            client_name=f"{LINK_PREFIX}{assistants.NAMES[service]}",
            token_type=TOKEN_TYPE_NORMAL,
        )
        # A link is used whenever someone speaks, which may be seldom: it does not run out.
        set_expiry = getattr(self.hass.auth, "async_set_expiry", None)
        if set_expiry is not None:
            try:
                answer = set_expiry(token, enable_expiry=False)
                if asyncio.iscoroutine(answer):
                    await answer
            except Exception:  # noqa: BLE001 - the link is made all the same
                _LOGGER.debug("The link's expiry could not be turned off", exc_info=True)
        _LOGGER.info("%s was linked to this home by %s", assistants.NAMES[service], person.get("email"))
        # From now on the house tells the voice server when a device changes.
        reports = self.hass.data.get(f"{DOMAIN}_assistant_reports")
        if reports is not None:
            await reports.async_refresh(soon=True)
        return {
            "refresh_token": token.token,
            "access_token": self.hass.auth.async_create_access_token(token, remote_ip),
            "expires_in": int(token.access_token_expiration.total_seconds()),
            "client_id": client_id,
            "link": token.id,
            "service": service,
            "house_id": self.house_id,
            "name": self.name,
            "home": self.home,
            "outside": self.outside,
        }

    @staticmethod
    def _service(service: Any) -> str:
        found = assistants.clean_service(service)
        if found is None:
            raise AccountError("bad_request", "That assistant is not one this home can be linked to.")
        return found

    async def async_link_from_app(self, user_id: str | None, service: Any) -> dict[str, Any]:
        """An owner, signed in on a phone, links an assistant: the key the app hands to our server."""
        return await self._async_link(self._owner_of(user_id), self._service(service), None)

    def expect_link(self, user_id: str | None, service: Any) -> None:
        """An owner, signed in on a phone, says a linking is coming (linking from the app).

        For the next few minutes the server's page asks that owner for no code at
        this home, once: the phone's own sign-in stands in for the emailed code.
        Nothing is linked by this itself.
        """
        person = self._owner_of(user_id)
        self._link_expected[(person["id"], self._service(service))] = time.time()

    async def async_link(self, data: dict[str, Any], remote_ip: str | None) -> dict[str, Any]:
        """Linking on the server's page, first step: an owner's email. A code is emailed to it."""
        now = time.time()
        self._door.check_not_locked(now)
        service = self._service(data.get("service"))
        person = people.by_email(self._kept, clean_email(data.get("email")))
        if person is None or not person.get("password"):
            raise AccountError("not_here", "This email has no account at this home.")
        if person.get("role") != people.OWNER:
            raise AccountError("not_owner", "Only an owner of this home can link it.")
        # The owner just said from the app that this linking is coming: no code, once.
        expected = self._link_expected.pop((person["id"], service), None)
        if expected is not None and now - expected < LINK_EXPECTED_SECONDS:
            challenge, _ = self._door.new_challenge("link_app", service, now, any_code=True)
            self._whose[challenge] = person["id"]
            return {"challenge": challenge, "minutes": CODE_SECONDS // 60, "approved": True}
        # Where the administrator left the sign-in code out, as in the test house for the
        # stores' reviewers, no code is emailed: the owner's password is asked for in its
        # place (Nosson, 27 December 2026: "Password instead").
        if self.no_code_until(now) is not None:
            challenge, _ = self._door.new_challenge("link_password", service, now, any_code=True)
            self._whose[challenge] = person["id"]
            return {"challenge": challenge, "minutes": CODE_SECONDS // 60, "password": True}
        # Asked again within a minute, as when the page's button is pressed twice:
        # the code already emailed is the one waited for, and no second email goes out.
        asked = self._link_asked.get((person["id"], service))
        if (
            asked is not None
            and now - asked[1] < LINK_AGAIN_SECONDS
            and self._door.still_waiting(asked[0], "link", now)
        ):
            return {"challenge": asked[0], "minutes": CODE_SECONDS // 60}
        # The code is a link's own: it signs no phone in. Its email names the assistant.
        challenge, code = self._door.new_challenge("link", service, now)
        assert code is not None
        # Kept before the email is asked for, so that a second press that comes
        # while it is being sent finds it.
        self._whose[challenge] = person["id"]
        self._link_asked[(person["id"], service)] = (challenge, now)
        try:
            await self._async_email(code, f"link_{service}", send_to=person["email"])
        except AccountError:
            self._door.forget_challenge(challenge)
            self._whose.pop(challenge, None)
            self._link_asked.pop((person["id"], service), None)
            raise
        return {"challenge": challenge, "minutes": CODE_SECONDS // 60}

    async def async_link_code(self, data: dict[str, Any], remote_ip: str | None) -> dict[str, Any]:
        """Linking on the server's page, second step: the emailed code makes the link."""
        challenge = data.get("challenge")
        now = time.time()
        purpose = "link"
        if self._door.still_waiting(challenge, "link_password", now):
            # A home with the code left out: the owner's password, checked here and counted
            # as when signing in. The challenge is used up only by the right one.
            purpose = "link_password"
            self._door.check_not_locked(now)
            owner = people.by_id(self._kept, self._whose.get(challenge))
            password = data.get("password")
            right = (
                owner is not None
                and isinstance(owner.get("password"), dict)
                and isinstance(password, str)
                and await self.hass.async_add_executor_job(matches, password, owner["password"])
            )
            if not right:
                self._door.wrong_password(now)
                raise _wrong()
            self._door.right_password()
        elif self._door.still_waiting(challenge, "link_app", now):
            purpose = "link_app"
        service = assistants.clean_service(self._door.answer(challenge, data.get("code"), purpose, now))
        person = self._person_for(challenge)
        if service is None or person.get("role") != people.OWNER:
            raise _wrong()
        return await self._async_link(person, service, remote_ip)

    async def _async_links_shown(self, only: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        shown = []
        for person in people.people(self._kept):
            if only is not None and person["id"] != only["id"]:
                continue
            for token in self._links(await self._async_user(person)):
                service = assistants.clean_service((token.client_id or "").removeprefix(VOICE_CLIENT_ID))
                shown.append({
                    "id": token.id,
                    "service": service,
                    "name": assistants.NAMES.get(service or "", "An assistant"),
                    "email": person.get("email"),
                    "added": token.created_at.isoformat(),
                    "last_used": token.last_used_at.isoformat() if token.last_used_at else None,
                })
        return shown

    async def async_links(self, user_id: str | None) -> list[dict[str, Any]]:
        """Every link of this home, for an owner to see."""
        self._owner_of(user_id)
        return await self._async_links_shown()

    async def async_link_keys(self) -> list[tuple[str, str]]:
        """Each link's assistant and own key, for signing what the house tells the server."""
        keys: list[tuple[str, str]] = []
        for person in people.people(self._kept):
            if person.get("role") != people.OWNER:
                continue
            for token in self._links(await self._async_user(person)):
                service = assistants.clean_service((token.client_id or "").removeprefix(VOICE_CLIENT_ID))
                if service:
                    keys.append((service, token.token))
        return keys

    async def async_remove_link(self, by: str | None, link_id: Any) -> bool:
        """End a link: an owner (``by``), or the administrator (None)."""
        if by is not None:
            self._owner_of(by)
        for person in people.people(self._kept):
            for token in self._links(await self._async_user(person)):
                if token.id == link_id:
                    self.hass.auth.async_remove_refresh_token(token)
                    return True
        return False

    # --- the PIN for opening a gate or garage door by voice ----------------------
    #
    # Google asks for it and our server passes on what was said; it is kept
    # here, scrambled as a password is, and checked here, so the server keeps
    # none (Nosson, 22 December 2026: "With a PIN"). One PIN for the home, an
    # owner's to set.

    @property
    def voice_pin_set(self) -> bool:
        return isinstance(self._kept.get("voice_pin"), dict)

    async def async_set_voice_pin(self, user_id: str | None, pin: Any) -> bool:
        """An owner sets the home's PIN, or with none takes it away."""
        self._owner_of(user_id)
        if pin is None:
            self._kept.pop("voice_pin", None)
        else:
            clean = assistants.clean_pin(pin)
            if clean is None:
                raise AccountError("bad_pin", "A PIN is 4 to 8 digits.")
            self._kept["voice_pin"] = await self.hass.async_add_executor_job(scramble, clean)
        await self._store.async_save(self._kept)
        return self.voice_pin_set

    async def async_check_voice_pin(self, pin: Any) -> str:
        """``ok``, or why not: ``pin_unset``, ``pin_needed`` or ``pin_wrong``.

        Wrong ones are not counted and nothing locks (Nosson, 27 December
        2026: "delete that part, its too much").
        """
        kept = self._kept.get("voice_pin")
        if not isinstance(kept, dict):
            return "pin_unset"
        if pin is None or pin == "":
            return "pin_needed"
        clean = assistants.clean_pin(pin)
        if clean is not None and await self.hass.async_add_executor_job(matches, clean, kept):
            return "ok"
        return "pin_wrong"

    async def _async_end_links(self, person: dict[str, Any]) -> None:
        """Someone who is no longer an owner has no link."""
        for token in self._links(await self._async_user(person)):
            self.hass.auth.async_remove_refresh_token(token)

    # --- people: added and removed by an owner, or the administrator -------------

    def _yours(self, user_id: str | None) -> dict[str, Any]:
        """The person a signed-in phone belongs to."""
        person = people.by_user(self._kept, user_id)
        if person is None:
            raise AccountError("not_yours", "Only a phone signed in to this home can do that.")
        return person

    def _owner_of(self, user_id: str | None) -> dict[str, Any]:
        person = self._yours(user_id)
        if person.get("role") != people.OWNER:
            raise AccountError("not_owner", "Only an owner of this home can do that.")
        return person

    def people_shown(self) -> list[dict[str, Any]]:
        return [people.shown(one) for one in people.people(self._kept)]

    async def async_people(self, user_id: str | None) -> list[dict[str, Any]]:
        """Everyone with a login here, for an owner's phone."""
        self._owner_of(user_id)
        return self.people_shown()

    async def async_add_person(self, by: str | None, email: Any, role: Any) -> dict[str, Any]:
        """Add a person by email: they are emailed that they were added, and join from their phone.

        ``by`` is the owner's Home Assistant user, or None for the administrator.
        """
        if by is not None:
            self._owner_of(by)
        elif not self.has_account:
            raise AccountError("not_ready", "Make the first login, the owner's, with the set-up code first.")
        email = clean_email(email)
        person = people.invite(self._kept, email, role, datetime.now(UTC).isoformat())
        await self._store.async_save(self._kept)
        try:
            await self._async_email(None, "invite", send_to=email)
        except AccountError as err:
            # Added all the same; the person can still join, and is told by whoever added them.
            _LOGGER.info("The email saying a person was added was not sent: %s", err)
            return {**people.shown(person), "emailed": False}
        return {**people.shown(person), "emailed": True}

    async def async_resend_invite(self, by: str | None, person_id: Any) -> None:
        """Email a person who was added and has not joined yet, again, that they were added.

        For one who cannot find the first email, or whom it did not reach
        (Nosson, 21 December 2026).
        """
        if by is not None:
            self._owner_of(by)
        person = people.by_id(self._kept, person_id)
        if person is None or not person.get("email"):
            raise AccountError("bad_request", "That person is not at this home.")
        if not person.get("invited"):
            raise AccountError("already", "That person has already joined this home.")
        await self._async_email(None, "invite", send_to=person["email"])

    async def async_remove_person(self, by: str | None, person_id: Any) -> None:
        """Remove a person, and with them every phone of theirs."""
        person = people.by_id(self._kept, person_id)
        if by is not None:
            me = self._owner_of(by)
            if person is me:
                raise AccountError("bad_request", "To remove your own login, use Delete account.")
        if person is None:
            raise AccountError("bad_request", "That person is not at this home.")
        people.may_leave(self._kept, person)
        await self._async_remove_user(person)
        people.remove(self._kept, person)
        await self._store.async_save(self._kept)
        await self.async_tell_website()

    async def async_set_role(self, by: str | None, person_id: Any, role: Any) -> None:
        if by is not None:
            self._owner_of(by)
        person = people.by_id(self._kept, person_id)
        if person is None:
            raise AccountError("bad_request", "That person is not at this home.")
        people.set_role(self._kept, person, role)
        await self._store.async_save(self._kept)
        if person.get("role") != people.OWNER:
            await self._async_end_links(person)

    # --- a signed-in phone's own login ------------------------------------------------

    async def async_may_delete(self, user_id: str | None, password: Any) -> None:
        """Whether a phone may delete its person's login: raises where it may not (Nosson, 13 December 2026).

        Apple asks that an app with accounts lets one be deleted from the app.
        Only a phone of that person can, and it gives the password again;
        wrong passwords are counted, and lock it, as when signing in. A kiosk
        is removed by an owner. The last owner may always leave: then
        everyone goes (see ``deletes_everyone``).
        """
        await self.async_check_own_password(user_id, password)

    def deletes_everyone(self, user_id: str | None) -> bool:
        """Whether deleting this phone's login deletes every login of the home (Nosson, 13 December 2026).

        So it is where the person is the home's last owner: everyone's login
        is deleted and every phone signed out, and the installer gives a new
        set-up code. Where another owner remains, only this login goes.
        """
        person = people.by_user(self._kept, user_id)
        if person is None or person.get("role") != people.OWNER:
            return False
        return not any(one is not person for one in people.owners(self._kept))

    async def async_check_own_password(self, user_id: str | None, password: Any) -> dict[str, Any]:
        """A phone gives its person's password: raises where it is not theirs.

        For linking another home to the same login, changing the password and
        deleting the login. Wrong passwords count as when signing in. Not for
        a kiosk, which has no account pages.
        """
        person = self._yours(user_id)
        if person.get("role") == people.KIOSK:
            raise AccountError("not_owner", "A kiosk's login is changed by an owner of this home.")
        now = time.time()
        self._door.check_not_locked(now)
        if await self._async_right(person.get("email"), password) is not person:
            self._door.wrong_password(now)
            raise AccountError("wrong", "That is not your password.")
        self._door.right_password()
        return person

    async def async_vouch(self, user_id: str | None, password: Any) -> dict[str, Any]:
        """A signed-in phone gives its password: the home notes on the website that it is this person's.

        The phone shows the proof to the account's other homes, which sign it
        in with the password and that proof and email no code: a home added
        to the account shows up on every phone of it, and a code typed on one
        phone opens the home on the others (Nosson, 16 December 2026). It is
        the proof an emailed code leaves, and like it is never taken without
        the right password. Not for a kiosk. Integration 0.58.0.
        """
        person = await self.async_check_own_password(user_id, password)
        proof = await self._async_leave_proof(person)
        if proof is None:
            raise AccountError("failed", "This home could not reach the Ryton Home website just now.")
        return {"proof": proof}

    async def async_set_password(
        self, user_id: str | None, password: Any, if_at: Any = _ANY_TIME
    ) -> int:
        """A phone sets a new password for its person (integration 0.52.0).

        The app does it at every home it is signed in to with this login, so
        the homes keep one password. The phones signed in stay signed in.

        ``if_at``: a phone that could not reach this home when the password
        was changed sets it later, and gives when it last knew the password
        here to have been set. Where it was set again since, from another
        phone, the newer one stays and this one is refused.
        """
        person = self._yours(user_id)
        if person.get("role") == people.KIOSK:
            raise AccountError("not_owner", "A kiosk's login is changed by an owner of this home.")
        password = check_new_password(password)
        if if_at is not _ANY_TIME and person.get("password_at") != if_at:
            raise AccountError("changed", "The password here was changed again since.")
        person["password"] = await self.hass.async_add_executor_job(scramble, password)
        person["password_at"] = int(time.time())
        await self._store.async_save(self._kept)
        return person["password_at"]

    async def async_delete_person(self, user_id: str | None) -> None:
        """Delete the login of the person a phone belongs to, once its password was given."""
        person = people.by_user(self._kept, user_id)
        if person is None:
            return
        if self.deletes_everyone(user_id):
            await self.async_remove_account()
            return
        await self._async_remove_user(person)
        people.remove(self._kept, person)
        if not people.people(self._kept):
            self._kept.pop("no_code_until", None)
            self._door = Door()
        await self._store.async_save(self._kept)
        await self.async_tell_website()

    async def async_remove_account(self) -> None:
        """Remove every login, and with them every phone's way in (the administrator's start over)."""
        for person in list(people.people(self._kept)):
            await self._async_remove_user(person)
        stray = self._kept.pop("stray_user_id", None)
        user = await self.hass.auth.async_get_user(stray) if stray else None
        if user is not None:
            await self.hass.auth.async_remove_user(user)
        self._kept["people"] = []
        self._kept.pop("no_code_until", None)
        await self._store.async_save(self._kept)
        self._door = Door()
        await self.async_tell_website()


# --- the addresses a phone calls before it is signed in -----------------------------


def _refusal(view: HomeAssistantView, err: AccountError) -> web.Response:
    return view.json(
        {"code": err.code, "message": err.message, "retry_after": err.retry_after},
        _STATUS.get(err.code, HTTPStatus.BAD_REQUEST),
    )


# How long after answering a phone the account it deleted is removed.
DELETE_AFTER_SECONDS = 1.0

_NOT_READY = AccountError("not_ready", "The house is starting. Try again in a minute.")


class _HelloView(HomeAssistantView):
    """Which house this is. Nothing here is secret."""

    url = f"{API}/hello"
    name = "api:ryton_home_app:hello"
    requires_auth = False

    async def get(self, request: web.Request) -> web.Response:
        account: AppAccount | None = request.app[KEY_HASS].data.get(DATA_APP)
        if account is None:
            return _refusal(self, _NOT_READY)
        return self.json(account.hello())


class _StepView(HomeAssistantView):
    """One step of a phone signing in. ``step`` names the account's method."""

    requires_auth = False
    step = ""

    async def post(self, request: web.Request) -> web.Response:
        account: AppAccount | None = request.app[KEY_HASS].data.get(DATA_APP)
        if account is None:
            return _refusal(self, _NOT_READY)
        try:
            data = await request.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            return _refusal(self, AccountError("bad_request", "The request was not understood."))
        try:
            answer = await getattr(account, self.step)(data, request.remote)
        except AccountError as err:
            if err.code in _WRONG_LOGIN:
                # Home Assistant notes it as it notes a failed login of its own.
                await process_wrong_login(request)
            return _refusal(self, err)
        return self.json(answer, headers={"Cache-Control": "no-store"})


class _SetupCheckView(_StepView):
    url = f"{API}/account/check"
    name = "api:ryton_home_app:account_check"
    step = "async_setup_check"


class _KioskView(_StepView):
    url = f"{API}/kiosk"
    name = "api:ryton_home_app:kiosk"
    step = "async_kiosk"


class _CreateStartView(_StepView):
    url = f"{API}/account/start"
    name = "api:ryton_home_app:account_start"
    step = "async_create_start"


class _CreateVerifyView(_StepView):
    url = f"{API}/account/verify"
    name = "api:ryton_home_app:account_verify"
    step = "async_create_verify"


class _CreateView(_StepView):
    url = f"{API}/account"
    name = "api:ryton_home_app:account"
    step = "async_create"


class _SignInView(_StepView):
    url = f"{API}/sign_in"
    name = "api:ryton_home_app:sign_in"
    step = "async_sign_in"


class _SignInCodeView(_StepView):
    url = f"{API}/sign_in/code"
    name = "api:ryton_home_app:sign_in_code"
    step = "async_sign_in_code"


class _ResetView(_StepView):
    url = f"{API}/reset"
    name = "api:ryton_home_app:reset"
    step = "async_reset"


class _ResetCodeView(_StepView):
    url = f"{API}/reset/code"
    name = "api:ryton_home_app:reset_code"
    step = "async_reset_code"


class _ResetProofView(_StepView):
    url = f"{API}/reset/proof"
    name = "api:ryton_home_app:reset_proof"
    step = "async_reset_proof"


class _JoinView(_StepView):
    url = f"{API}/join"
    name = "api:ryton_home_app:join"
    step = "async_join"


class _LinkView(_StepView):
    url = f"{API}/link"
    name = "api:ryton_home_app:link"
    step = "async_link"


class _LinkCodeView(_StepView):
    url = f"{API}/link/code"
    name = "api:ryton_home_app:link:code"
    step = "async_link_code"


class _JoinCodeView(_StepView):
    url = f"{API}/join/code"
    name = "api:ryton_home_app:join_code"
    step = "async_join_code"


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/app/info"})
@callback
def ws_app_info(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """What a signed-in phone reads each time it connects: the version and both addresses."""
    account: AppAccount | None = hass.data.get(DATA_APP)
    if account is None:
        connection.send_error(msg["id"], "not_ready", _NOT_READY.message)
        return
    connection.send_result(msg["id"], account.info(connection.user.id if connection.user else None))


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/app/delete_account", vol.Required("password"): str}
)
@websocket_api.async_response
async def ws_app_delete_account(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """A phone signed in to the account deletes it, with its password."""
    account: AppAccount | None = hass.data.get(DATA_APP)
    if account is None:
        connection.send_error(msg["id"], "not_ready", _NOT_READY.message)
        return
    try:
        await account.async_may_delete(connection.user.id if connection.user else None, msg["password"])
    except AccountError as err:
        connection.send_error(msg["id"], err.code, err.message)
        return
    user_id = connection.user.id if connection.user else None
    # Answered first, and removed a moment later: removing the login ends this
    # connection, which would otherwise close before the answer is out. The
    # phone is told whether everyone's login at the home goes with it.
    connection.send_result(
        msg["id"], {"deleted": True, "everyone": account.deletes_everyone(user_id)}
    )


    async def remove(_now: Any) -> None:
        # Only this person's login: the rest of the home's people keep theirs.
        await account.async_delete_person(user_id)

    async_call_later(hass, DELETE_AFTER_SECONDS, remove)


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/app/check_password", vol.Required("password"): str}
)
@websocket_api.async_response
async def ws_app_check_password(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """A phone of the account gives its password, as before linking another home to it."""
    account: AppAccount | None = hass.data.get(DATA_APP)
    if account is None:
        connection.send_error(msg["id"], "not_ready", _NOT_READY.message)
        return
    try:
        await account.async_check_own_password(
            connection.user.id if connection.user else None, msg["password"]
        )
    except AccountError as err:
        connection.send_error(msg["id"], err.code, err.message)
        return
    connection.send_result(msg["id"], {"ok": True})


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/app/vouch", vol.Required("password"): str}
)
@websocket_api.async_response
async def ws_app_vouch(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """A phone of the account, with its password, has this home say so to the account's other homes."""
    account: AppAccount | None = hass.data.get(DATA_APP)
    if account is None:
        connection.send_error(msg["id"], "not_ready", _NOT_READY.message)
        return
    try:
        answer = await account.async_vouch(connection.user.id if connection.user else None, msg["password"])
    except AccountError as err:
        connection.send_error(msg["id"], err.code, err.message)
        return
    connection.send_result(msg["id"], answer)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/app/set_password",
        vol.Required("password"): str,
        vol.Optional("if_at"): vol.Any(None, int),
    }
)
@websocket_api.async_response
async def ws_app_set_password(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """A phone of the account sets a new password."""
    account: AppAccount | None = hass.data.get(DATA_APP)
    if account is None:
        connection.send_error(msg["id"], "not_ready", _NOT_READY.message)
        return
    try:
        stamp = await account.async_set_password(
            connection.user.id if connection.user else None,
            msg["password"],
            msg["if_at"] if "if_at" in msg else _ANY_TIME,
        )
    except AccountError as err:
        connection.send_error(msg["id"], err.code, err.message)
        return
    # When it was set: the phone keeps it, for a change it may have to make later.
    connection.send_result(msg["id"], {"ok": True, "password_at": stamp})


async def _owner_errand(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    errand: Any,
) -> None:
    """Run one of an owner's errands on people, and answer the phone."""
    account: AppAccount | None = hass.data.get(DATA_APP)
    if account is None:
        connection.send_error(msg["id"], "not_ready", _NOT_READY.message)
        return
    user_id = connection.user.id if connection.user else None
    try:
        result = await errand(account, user_id)
    except AccountError as err:
        connection.send_error(msg["id"], err.code, err.message)
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/app/people"})
@websocket_api.async_response
async def ws_app_people(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Everyone with a login at this home, for an owner."""

    async def errand(account: AppAccount, user_id: str | None) -> Any:
        return {"people": await account.async_people(user_id)}

    await _owner_errand(hass, connection, msg, errand)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/app/add_person",
        vol.Required("email"): str,
        vol.Required("role"): vol.In(people.ROLES),
    }
)
@websocket_api.async_response
async def ws_app_add_person(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """An owner adds a person by email."""

    async def errand(account: AppAccount, user_id: str | None) -> Any:
        return await account.async_add_person(user_id, msg["email"], msg["role"])

    await _owner_errand(hass, connection, msg, errand)


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/app/kiosk_code", vol.Required("name"): str}
)
@websocket_api.async_response
async def ws_app_kiosk_code(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """An owner makes the code a wall tablet scans."""

    async def errand(account: AppAccount, user_id: str | None) -> Any:
        return await account.async_new_kiosk_code(user_id, msg["name"])

    await _owner_errand(hass, connection, msg, errand)


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/app/rename_kiosk", vol.Required("person"): str, vol.Required("name"): str}
)
@websocket_api.async_response
async def ws_app_rename_kiosk(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """An owner gives a kiosk another name."""

    async def errand(account: AppAccount, user_id: str | None) -> Any:
        return await account.async_rename_kiosk(user_id, msg["person"], msg["name"])

    await _owner_errand(hass, connection, msg, errand)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/app/change_email",
        vol.Required("email"): str,
        # With the code typed back, the second step; with another home's proof, no code.
        vol.Optional("challenge"): str,
        vol.Optional("code"): str,
        vol.Optional("proof"): str,
        vol.Optional("password"): str,
    }
)
@websocket_api.async_response
async def ws_app_change_email(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """A signed-in phone changes its person's email."""

    async def errand(account: AppAccount, user_id: str | None) -> Any:
        if "proof" in msg:
            return await account.async_change_email_proof(user_id, msg["email"], msg["proof"], msg.get("password"))
        if "challenge" in msg:
            return await account.async_change_email_code(user_id, msg["challenge"], msg.get("code"))
        return await account.async_change_email(user_id, msg["email"], msg.get("password"))

    await _owner_errand(hass, connection, msg, errand)


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/app/resend_invite", vol.Required("person"): str}
)
@websocket_api.async_response
async def ws_app_resend_invite(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """An owner has the home email a person who has not joined yet, again."""

    async def errand(account: AppAccount, user_id: str | None) -> Any:
        await account.async_resend_invite(user_id, msg["person"])
        return {"ok": True}

    await _owner_errand(hass, connection, msg, errand)


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/app/remove_person", vol.Required("person"): str}
)
@websocket_api.async_response
async def ws_app_remove_person(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """An owner removes a person."""

    async def errand(account: AppAccount, user_id: str | None) -> Any:
        await account.async_remove_person(user_id, msg["person"])
        return {"ok": True}

    await _owner_errand(hass, connection, msg, errand)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/app/set_role",
        vol.Required("person"): str,
        vol.Required("role"): vol.In(people.ROLES),
    }
)
@websocket_api.async_response
async def ws_app_set_role(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """An owner changes a person's kind of login."""

    async def errand(account: AppAccount, user_id: str | None) -> Any:
        await account.async_set_role(user_id, msg["person"], msg["role"])
        return {"ok": True}

    await _owner_errand(hass, connection, msg, errand)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/app/siri",
        vol.Optional("action", default="status"): vol.In(
            ("status", "turn_on", "turn_off", "choose_category", "choose_device", "choose_one_light")
        ),
        vol.Optional("forget", default=False): bool,
        # For the two choices: a category of voice control or one device, and whether it is in.
        vol.Optional("category"): vol.In(("lights", "switches", "shades", "thermostats", "doors", "sensors")),
        vol.Optional("entity_id"): str,
        # For a room's lights as one light: the room's id.
        vol.Optional("room"): str,
        vol.Optional("on", default=True): bool,
        # The device of the app that asks: each has a bridge of its own (0.89.0).
        vol.Optional("device"): str,
    }
)
@websocket_api.async_response
async def ws_app_siri(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """An owner looks at the house's HomeKit bridge, or turns it on or off, to add it to Siri from the app.

    The answer is the bridge's own: while nothing is paired, the pairing code
    and its link, and always the devices in order, each with its room.
    """
    from homeassistant.exceptions import HomeAssistantError

    from .siri_bridge import DATA_SIRI

    async def errand(account: AppAccount, user_id: str | None) -> Any:
        account._owner_of(user_id)
        bridges = hass.data.get(DATA_SIRI)
        if bridges is None:
            raise AccountError("not_ready", "This home is still starting. Try again in a moment.")
        try:
            # Each device of the app has a bridge of its own; one that names none has the home's first.
            bridge = await bridges.async_of(clean_install(msg.get("device")))
            if msg["action"] == "turn_on":
                return await bridge.async_turn_on()
            if msg["action"] == "turn_off":
                answer = await bridge.async_turn_off(msg["forget"])
                if msg["forget"]:
                    await bridges.async_removed(bridge)
                return answer
            if msg["action"] == "choose_category" and "category" in msg:
                return await bridge.async_choose_category(msg["category"], msg["on"])
            if msg["action"] == "choose_device" and "entity_id" in msg:
                return await bridge.async_choose_device(msg["entity_id"], msg["on"])
            if msg["action"] == "choose_one_light" and "room" in msg:
                return await bridge.async_choose_one_light(msg["room"], msg["on"])
        except HomeAssistantError as err:
            raise AccountError("siri_failed", str(err)) from err
        return bridge.status()

    await _owner_errand(hass, connection, msg, errand)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/app/voice_links",
        vol.Optional("action", default="list"): vol.In(("list", "link", "expect", "remove", "set_pin", "clear_pin")),
        # For "link": google or alexa. For "remove": the link's id.
        vol.Optional("service"): str,
        vol.Optional("link"): str,
        # For "set_pin": the PIN said before a gate or garage door is opened by voice.
        vol.Optional("pin"): str,
    }
)
@websocket_api.async_response
async def ws_app_voice_links(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """An owner lists the home's links to Google Assistant and Alexa, makes one, or ends one.

    Making one answers with the key for our voice server, which the app hands
    over at once and does not keep.
    """

    async def errand(account: AppAccount, user_id: str | None) -> Any:
        if msg["action"] == "link":
            return await account.async_link_from_app(user_id, msg.get("service"))
        if msg["action"] == "expect":
            account.expect_link(user_id, msg.get("service"))
        if msg["action"] == "remove":
            await account.async_remove_link(user_id, msg.get("link"))
        if msg["action"] == "set_pin":
            await account.async_set_voice_pin(user_id, msg.get("pin") or "")
        if msg["action"] == "clear_pin":
            await account.async_set_voice_pin(user_id, None)
        # Whether a PIN is set is said; the PIN itself cannot be read back.
        return {"links": await account.async_links(user_id), "pin": account.voice_pin_set}

    await _owner_errand(hass, connection, msg, errand)


@callback
def async_setup_app(hass: HomeAssistant, account: AppAccount) -> None:
    """Offer the app's addresses. They are added once and find the account when called."""
    hass.data[DATA_APP] = account
    websocket_api.async_register_command(hass, ws_app_info)
    websocket_api.async_register_command(hass, ws_app_delete_account)
    websocket_api.async_register_command(hass, ws_app_check_password)
    websocket_api.async_register_command(hass, ws_app_set_password)
    websocket_api.async_register_command(hass, ws_app_vouch)
    websocket_api.async_register_command(hass, ws_app_people)
    websocket_api.async_register_command(hass, ws_app_add_person)
    websocket_api.async_register_command(hass, ws_app_remove_person)
    websocket_api.async_register_command(hass, ws_app_resend_invite)
    websocket_api.async_register_command(hass, ws_app_kiosk_code)
    websocket_api.async_register_command(hass, ws_app_rename_kiosk)
    websocket_api.async_register_command(hass, ws_app_change_email)
    websocket_api.async_register_command(hass, ws_app_set_role)
    websocket_api.async_register_command(hass, ws_app_siri)
    websocket_api.async_register_command(hass, ws_app_voice_links)
    # A Home Assistant with no web server, as in some tests, has nothing to add them to.
    if hass.http is None or hass.data.get(f"{DATA_APP}_views"):
        return
    for view in (
        _HelloView,
        _SetupCheckView,
        _KioskView,
        _CreateStartView,
        _CreateVerifyView,
        _CreateView,
        _SignInView,
        _SignInCodeView,
        _ResetView,
        _ResetCodeView,
        _ResetProofView,
        _JoinView,
        _JoinCodeView,
        _LinkView,
        _LinkCodeView,
    ):
        hass.http.register_view(view())
    hass.data[f"{DATA_APP}_views"] = True


@callback
def async_remove_app(hass: HomeAssistant) -> None:
    hass.data.pop(DATA_APP, None)


async def async_forget_app(hass: HomeAssistant) -> None:
    """Removing the integration removes every login and its Home Assistant user."""
    store: Store[dict[str, Any]] = Store(hass, 1, STORE_NAME)
    kept = await store.async_load() or {}
    user_ids = [kept.get("user_id"), kept.get("stray_user_id")] + [
        one.get("user_id") for one in people.people(kept)
    ]
    for user_id in user_ids:
        user = await hass.auth.async_get_user(user_id) if user_id else None
        if user is not None:
            try:
                await hass.auth.async_remove_user(user)
            except ValueError:
                _LOGGER.debug("An app user could not be removed", exc_info=True)
    await store.async_remove()
