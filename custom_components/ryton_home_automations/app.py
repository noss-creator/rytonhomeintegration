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
import logging
import time
import uuid
from datetime import UTC, datetime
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
    clean_phone_name,
    matches,
    scramble,
    setup_link,
    show_setup_code,
)
from .website import WebsiteError

_LOGGER = logging.getLogger(__name__)

DATA_APP = f"{DOMAIN}_app"
STORE_NAME = f"{DOMAIN}.app"

# The Home Assistant user every phone signs in as.
APP_USER_NAME = "Ryton Home app"
# Home Assistant ties a token to the client it was made for, named by an
# address. The app names itself by this one each time it renews its token.
APP_CLIENT_ID = "https://rytonhome.com/app"
# How a phone's token is named, so the administrator can tell the phones apart.
PHONE_PREFIX = "Ryton Home app: "

API = "/api/ryton_home_app"

# The longest the emailed code can be left out for.
NO_CODE_MAX_DAYS = 90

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
}
# Refusals that count as a failed login for Home Assistant's own guard.
_WRONG_LOGIN = ("wrong", "bad_code")

def _wrong() -> AccountError:
    """The one answer to a wrong email and to a wrong password."""
    return AccountError("wrong", "The email or the password is not right.")


class AppAccount:
    """The house's account for the app, and the phones signed in to it."""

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
        # A new account's email waiting for its code, by the code's challenge; and,
        # once proved, the ticket that makes the account with it.
        self._proving: dict[str, str] = {}
        self._tickets: dict[str, dict[str, Any]] = {}
        # A password nobody has, so that a wrong email takes as long to refuse as a wrong password.
        self._no_password: dict[str, Any] | None = None

    async def async_load(self) -> None:
        self._kept = await self._store.async_load() or {}
        if not self._kept.get("local_id"):
            # A name for this house where the website gave it none.
            self._kept["local_id"] = uuid.uuid4().hex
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
        return bool(self._kept.get("email") and self._kept.get("password"))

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

    def info(self) -> dict[str, Any]:
        """What a signed-in phone is told each time it connects."""
        return {
            "house_id": self.house_id,
            "name": self.name,
            "version": self.version,
            "home": self.home,
            "outside": self.outside,
            # The account's email: a phone signed in to several homes links
            # them by it (integration 0.52.0).
            "email": self._kept.get("email") if self.has_account else None,
        }

    # --- the Home Assistant user and its tokens -------------------------------

    async def _async_user(self, create: bool = False) -> User | None:
        user_id = self._kept.get("user_id")
        user = await self.hass.auth.async_get_user(user_id) if user_id else None
        if user is None and create:
            # Home Assistant makes the first user it is given the owner, who
            # is an administrator. The app's user must never be that.
            if not any(known.is_owner for known in await self.hass.auth.async_get_users()):
                raise AccountError(
                    "not_ready", "Home Assistant has no owner yet. Finish setting it up first."
                )
            user = await self.hass.auth.async_create_user(APP_USER_NAME, group_ids=[GROUP_ID_USER])
            self._kept["user_id"] = user.id
            await self._store.async_save(self._kept)
        return user

    @staticmethod
    def _phones(user: User | None) -> list[RefreshToken]:
        if user is None:
            return []
        return sorted(
            (token for token in user.refresh_tokens.values() if token.client_id == APP_CLIENT_ID),
            key=lambda token: token.created_at,
        )

    async def _async_tokens(self, phone: str, remote_ip: str | None) -> dict[str, Any]:
        """Sign one phone in: its own token, and what it needs to connect."""
        user = await self._async_user(create=True)
        assert user is not None
        token = await self.hass.auth.async_create_refresh_token(
            user,
            client_id=APP_CLIENT_ID,
            client_name=f"{PHONE_PREFIX}{phone}",
            token_type=TOKEN_TYPE_NORMAL,
        )
        # A phone left unused for some months stays signed in. Where this
        # Home Assistant cannot say so, its own 90 days stand.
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
            **self.info(),
        }

    # --- a phone's steps --------------------------------------------------------

    # --- the first phone: the set-up code, the email proved, then the password ----
    #
    # Nosson, 13 December 2026: after the code is scanned the app first asks
    # the house whether it can be used ("check"); and where the house can
    # email, the account's email is proved with an emailed code ("start",
    # "verify") before a password is chosen ("account"). A house with no
    # website cannot email, and makes the account with no code, as before.

    async def async_setup_check(self, data: dict[str, Any], remote_ip: str | None) -> dict[str, Any]:
        """The set-up code scanned: whether it can make the account here. It is not used up."""
        self._door.check_setup_code(data.get("setup_code"), time.time())
        await self._async_owner_known()
        return {
            "ok": True,
            "name": self.name,
            # An account is there already: making one starts over.
            "replaces": self.has_account,
            # Whether the email will be proved with an emailed code.
            "email_code": self._syncer.paired,
        }

    async def async_create_start(self, data: dict[str, Any], remote_ip: str | None) -> dict[str, Any]:
        """The account's email: a code is emailed to it, to prove it is the client's."""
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
        """The emailed code: the email is the client's. Returns a ticket for making the account."""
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

    async def _async_owner_known(self) -> None:
        """Home Assistant makes the first user it is given the owner: it must have one already."""
        if not any(known.is_owner for known in await self.hass.auth.async_get_users()):
            raise AccountError(
                "not_ready", "Home Assistant has no owner yet. Finish setting it up first."
            )

    async def async_create(self, data: dict[str, Any], remote_ip: str | None) -> dict[str, Any]:
        """The first phone: make the account with a set-up code, and sign that phone in.

        Where the house can email, the email is the one proved by the emailed
        code (``ticket``); with none the account is not made.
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

        user = await self._async_user(create=True)
        assert user is not None
        kept = await self.hass.async_add_executor_job(scramble, password)
        # Starting over: every phone of the account before is signed out.
        for token in list(user.refresh_tokens.values()):
            self.hass.auth.async_remove_refresh_token(token)
        self._kept.update(
            email=email, password=kept, user_id=user.id, made=datetime.now(UTC).isoformat()
        )
        # A new account asks for the emailed code, whatever the one before did.
        self._kept.pop("no_code_until", None)
        await self._store.async_save(self._kept)
        self._door = Door()
        tokens = await self._async_tokens(phone, remote_ip)
        self.hass.async_create_task(self.async_tell_website())
        return tokens

    async def _async_right(self, email: Any, password: Any) -> bool:
        """Whether this is the account's email and password. Takes as long either way."""
        try:
            email = clean_email(email)
        except AccountError:
            email = None
        if self.has_account:
            against = self._kept["password"]
        else:
            if self._no_password is None:
                self._no_password = await self.hass.async_add_executor_job(
                    scramble, uuid.uuid4().hex
                )
            against = self._no_password
        right = await self.hass.async_add_executor_job(matches, password, against)
        return bool(self.has_account and right and email == self._kept["email"])

    async def async_sign_in(self, data: dict[str, Any], remote_ip: str | None) -> dict[str, Any]:
        """A later phone, first step: the email and password. A code is emailed.

        While the administrator has left the code out, this step signs the
        phone in where the app says it can take that (``skip_code``), and the
        answer is the one the code's step gives. An app from before that is
        answered as always, with nothing emailed, and whatever it sends as the
        code signs it in. Wrong passwords are counted, and lock signing in,
        as always.
        """
        now = time.time()
        self._door.check_not_locked(now)
        if not await self._async_right(data.get("email"), data.get("password")):
            self._door.wrong_password(now)
            raise _wrong()
        self._door.right_password()
        phone = clean_phone_name(data.get("phone"))
        # The email was just proved at another home with this login: no code is emailed.
        if data.get("skip_code") is True and await self._async_proof_holds(data.get("proof")):
            return await self._async_tokens(phone, remote_ip)
        if self.no_code_until(now) is not None:
            _LOGGER.info("A phone is signing in to the app with no emailed code: %s", phone)
            if data.get("skip_code") is True:
                return await self._async_tokens(phone, remote_ip)
            challenge, _ = self._door.new_challenge("sign_in", phone, now, any_code=True)
            return {"challenge": challenge, "minutes": CODE_SECONDS // 60}
        return await self._async_send_code("sign_in", phone, now)

    async def async_sign_in_code(
        self, data: dict[str, Any], remote_ip: str | None
    ) -> dict[str, Any]:
        """A later phone, second step: the emailed code signs it in."""
        phone = self._door.answer(data.get("challenge"), data.get("code"), "sign_in", time.time())
        if not self.has_account:
            raise _wrong()
        tokens = await self._async_tokens(phone, remote_ip)
        proof = await self._async_leave_proof()
        return {**tokens, "proof": proof} if proof else tokens

    async def _async_leave_proof(self) -> str | None:
        """Note on the website that the account's email was just proved here.

        The phone shows the proof to its other homes with the same login, and
        they sign it in with the password alone (migration 0012; Nosson, 13
        December 2026). Where it cannot be left, nothing else changes.
        """
        if not self._syncer.paired or not self.has_account:
            return None
        proof = uuid.uuid4().hex + uuid.uuid4().hex
        try:
            await self._syncer.async_call_website(
                "automations_put_email_proof", email=self._kept["email"], proof=proof
            )
        except WebsiteError as err:
            _LOGGER.debug("The email's proof was not left on the website: %s", err)
            return None
        return proof

    async def _async_proof_holds(self, proof: Any) -> bool:
        """Whether a proof another home left for this account's email is real and fresh."""
        if not isinstance(proof, str) or not proof or not self._syncer.paired or not self.has_account:
            return False
        try:
            held = await self._syncer.async_call_website(
                "automations_check_email_proof", email=self._kept["email"], proof=proof
            )
        except WebsiteError as err:
            _LOGGER.debug("The email's proof could not be checked: %s", err)
            return False
        return held is True

    async def async_reset(self, data: dict[str, Any], remote_ip: str | None) -> dict[str, Any]:
        """A forgotten password, first step: a code is emailed to the account's email."""
        try:
            email = clean_email(data.get("email"))
        except AccountError:
            email = None
        if not self.has_account or email != self._kept["email"]:
            # Answered as if a code went out, so that nobody learns whose house this is.
            return {"challenge": Door.empty_challenge(), "minutes": CODE_SECONDS // 60}
        return await self._async_send_code(
            "reset", clean_phone_name(data.get("phone")), time.time()
        )

    async def async_reset_code(
        self, data: dict[str, Any], remote_ip: str | None
    ) -> dict[str, Any]:
        """A forgotten password, second step: the code and a new password sign the phone in."""
        # Checked first, so that a password that is too short does not use the code up.
        password = check_new_password(data.get("password"))
        phone = self._door.answer(data.get("challenge"), data.get("code"), "reset", time.time())
        if not self.has_account:
            raise _wrong()
        self._kept["password"] = await self.hass.async_add_executor_job(scramble, password)
        await self._store.async_save(self._kept)
        # Whoever holds the email is in: the count of wrong passwords starts again.
        self._door = Door()
        return await self._async_tokens(phone, remote_ip)

    async def _async_send_code(self, purpose: str, phone: str, now: float) -> dict[str, Any]:
        challenge, code = self._door.new_challenge(purpose, phone, now)
        assert code is not None
        try:
            await self._async_email(code, purpose)
        except AccountError:
            self._door.forget_challenge(challenge)
            raise
        return {"challenge": challenge, "minutes": CODE_SECONDS // 60}

    async def _async_email(self, code: str, purpose: str, send_to: str | None = None) -> None:
        """Ask the website to email a code: to the account's email, or for a new
        account (``create``) to the email being proved."""
        if not self._syncer.paired:
            raise AccountError(
                "no_email",
                "This house is not connected to the Ryton website, so it cannot email a code.",
            )
        failed = AccountError(
            "no_email",
            "The email with the code could not be sent. Check the house's internet and try again.",
        )
        try:
            if purpose == "create":
                # The only email the website sends to an address it does not hold.
                await self._syncer.async_call_website(
                    "automations_send_app_code", code=code, purpose=purpose, send_to=send_to
                )
            else:
                # The website emails only the address it holds for this house.
                await self._async_put_account()
                await self._syncer.async_call_website(
                    "automations_send_app_code", code=code, purpose=purpose
                )
        except WebsiteError as err:
            _LOGGER.warning("The app's code could not be emailed: %s", err)
            raise failed from err

    # --- what the website is told ------------------------------------------------

    async def _async_put_account(self) -> None:
        email = self._kept["email"] if self.has_account else None
        home, outside = self.home, self.outside
        await self._syncer.async_send_once(
            "app_account",
            "automations_put_app_account",
            f"{email} {home} {outside}",
            email=email,
            home_address=home,
            outside_address=outside,
        )

    async def async_tell_website(self) -> None:
        """Send the website the account's email and the house's addresses, where they changed.

        The website tells the app which house an email belongs to. It is told
        nothing else, and never the password.
        """
        if not self._syncer.paired:
            return
        if not self.has_account and not self._syncer.was_sent("app_account"):
            return
        try:
            await self._async_put_account()
        except WebsiteError as err:
            # A website that does not keep accounts yet must not make the sync fail.
            _LOGGER.debug("The app's account was not sent to the website: %s", err)

    # --- the administrator's side ----------------------------------------------

    async def async_status(self) -> dict[str, Any]:
        user = await self._async_user()
        now = time.time()
        out = self._door.setup_code(now)
        no_code = self.no_code_until(now)
        return {
            "account": self.has_account,
            # Until when a phone signs in with the email and password alone.
            "no_code_until": datetime.fromtimestamp(no_code, UTC).isoformat() if no_code else None,
            "email": self._kept.get("email") if self.has_account else None,
            "phones": [
                {
                    "id": token.id,
                    "name": (token.client_name or "").removeprefix(PHONE_PREFIX) or "A phone",
                    "added": token.created_at.isoformat(),
                    "last_used": token.last_used_at.isoformat() if token.last_used_at else None,
                }
                for token in self._phones(user)
            ],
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
            # Used while the house has an account, it starts over.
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
        user = await self._async_user()
        for token in self._phones(user):
            if token.id == phone_id:
                self.hass.auth.async_remove_refresh_token(token)
                return True
        return False

    async def async_may_delete(self, user_id: str | None, password: Any) -> None:
        """Whether a phone may delete the account: raises where it may not (Nosson, 13 December 2026).

        Apple asks that an app with accounts lets one be deleted from the app.
        Only a phone of this account can, and it gives the password again;
        wrong passwords are counted, and lock it, as when signing in. It is
        the house's one account, so every phone is signed out of it.
        """
        await self.async_check_own_password(user_id, password)

    async def async_check_own_password(self, user_id: str | None, password: Any) -> None:
        """A phone of the account gives its password: raises where it is not the account's.

        For linking another home to the same login, changing the password
        and deleting the account. Wrong passwords count as when signing in.
        """
        if not self.has_account or user_id is None or user_id != self._kept.get("user_id"):
            raise AccountError("not_yours", "Only a phone signed in to this account can do that.")
        now = time.time()
        self._door.check_not_locked(now)
        if not await self._async_right(self._kept.get("email"), password):
            self._door.wrong_password(now)
            raise AccountError("wrong", "That is not the account's password.")
        self._door.right_password()

    async def async_set_password(self, user_id: str | None, password: Any) -> None:
        """A phone of the account sets a new password (integration 0.52.0).

        The app does it at every home it is signed in to with this login, so
        the homes keep one password. The phones signed in stay signed in.
        """
        if not self.has_account or user_id is None or user_id != self._kept.get("user_id"):
            raise AccountError("not_yours", "Only a phone signed in to this account can change it.")
        password = check_new_password(password)
        self._kept["password"] = await self.hass.async_add_executor_job(scramble, password)
        await self._store.async_save(self._kept)

    async def async_remove_account(self) -> None:
        """Remove the account, and with it every phone's way in."""
        user = await self._async_user()
        if user is not None:
            await self.hass.auth.async_remove_user(user)
        for key in ("email", "password", "user_id", "made", "no_code_until"):
            self._kept.pop(key, None)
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
    connection.send_result(msg["id"], account.info())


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
    # Answered first, and removed a moment later: removing the account ends this
    # connection, which would otherwise close before the answer is out.
    connection.send_result(msg["id"], {"deleted": True})

    async def remove(_now: Any) -> None:
        await account.async_remove_account()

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
    {vol.Required("type"): f"{DOMAIN}/app/set_password", vol.Required("password"): str}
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
        await account.async_set_password(connection.user.id if connection.user else None, msg["password"])
    except AccountError as err:
        connection.send_error(msg["id"], err.code, err.message)
        return
    connection.send_result(msg["id"], {"ok": True})


@callback
def async_setup_app(hass: HomeAssistant, account: AppAccount) -> None:
    """Offer the app's addresses. They are added once and find the account when called."""
    hass.data[DATA_APP] = account
    websocket_api.async_register_command(hass, ws_app_info)
    websocket_api.async_register_command(hass, ws_app_delete_account)
    websocket_api.async_register_command(hass, ws_app_check_password)
    websocket_api.async_register_command(hass, ws_app_set_password)
    # A Home Assistant with no web server, as in some tests, has nothing to add them to.
    if hass.http is None or hass.data.get(f"{DATA_APP}_views"):
        return
    for view in (
        _HelloView,
        _SetupCheckView,
        _CreateStartView,
        _CreateVerifyView,
        _CreateView,
        _SignInView,
        _SignInCodeView,
        _ResetView,
        _ResetCodeView,
    ):
        hass.http.register_view(view())
    hass.data[f"{DATA_APP}_views"] = True


@callback
def async_remove_app(hass: HomeAssistant) -> None:
    hass.data.pop(DATA_APP, None)


async def async_forget_app(hass: HomeAssistant) -> None:
    """Removing the integration removes the account and its Home Assistant user."""
    store: Store[dict[str, Any]] = Store(hass, 1, STORE_NAME)
    kept = await store.async_load() or {}
    user_id = kept.get("user_id")
    user = await hass.auth.async_get_user(user_id) if user_id else None
    if user is not None:
        try:
            await hass.auth.async_remove_user(user)
        except ValueError:
            _LOGGER.debug("The app's user could not be removed", exc_info=True)
    await store.async_remove()
