"""The Ryton Home app's account: its password, the set-up code, and the codes
emailed to a phone that is signing in.

A house has one account, an email and a password. The first phone makes it
with a set-up code an administrator is shown. Every phone after that signs
in with the email, the password and a code sent to the email.

Nothing here knows of Home Assistant, the website or the clock: the moment is
passed in, in seconds, so every rule can be tested. What is kept between a
phone's steps is kept in memory only. After a restart a phone starts its
sign-in again.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from typing import Any

# How long a set-up code is good for, and how many wrong tries end it.
SETUP_SECONDS = 15 * 60
SETUP_TRIES = 5
# How long an emailed code is good for, and how many wrong tries end it.
CODE_SECONDS = 10 * 60
CODE_TRIES = 5
# A person is not locked out for mistyping (Nosson, 17 December 2026: "dont lock after five,
# but send an email after 2"). Signing in is locked for the span only after this many wrong
# passwords within it, which nobody types by hand: it is there so that a program cannot go
# on guessing a password without end.
WRONG_PASSWORDS = 30
LOCK_SECONDS = 15 * 60
# The person is emailed once this many wrong passwords were entered for their email within
# the span, and not again for an hour.
WARN_AFTER = 2
WARN_AGAIN_SECONDS = 60 * 60
# The most emails sent in an hour.
EMAILS_AN_HOUR = 5

MIN_PASSWORD = 8
MAX_PASSWORD = 200
MAX_EMAIL = 200
MAX_PHONE_NAME = 60

# No 0, 1, I or O: a set-up code can be read off a screen and typed.
_SETUP_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_SETUP_LENGTH = 10

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# What scrambling a password costs. Kept with each password, so that it can
# be raised later without locking anyone out.
_SCRYPT = {"n": 2**14, "r": 8, "p": 1}


class AccountError(Exception):
    """A phone's request was refused. ``code`` is for the app, ``message`` for a person."""

    def __init__(self, code: str, message: str, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retry_after = retry_after


# --- what a phone sends -----------------------------------------------------


def clean_email(email: Any) -> str:
    """An email as it is kept and compared: trimmed, in small letters."""
    if not isinstance(email, str):
        raise AccountError("bad_email", "Enter an email address.")
    cleaned = email.strip().lower()
    if len(cleaned) > MAX_EMAIL or not _EMAIL.match(cleaned):
        raise AccountError("bad_email", "That does not look like an email address.")
    return cleaned


def check_new_password(password: Any) -> str:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        raise AccountError(
            "weak_password", f"The password needs at least {MIN_PASSWORD} characters."
        )
    if len(password) > MAX_PASSWORD:
        raise AccountError("weak_password", "That password is too long.")
    return password


def clean_phone_name(name: Any) -> str:
    """The name a phone gives itself, as shown to the administrator."""
    if not isinstance(name, str):
        return "A phone"
    cleaned = " ".join(name.split())[:MAX_PHONE_NAME]
    return cleaned or "A phone"


def clean_install(install: Any) -> str | None:
    """The random id an install of the app gives itself, or None where it gave none or one not usable.

    The house knows a phone that signs in again by it, and drops its earlier
    entry. It is letters, digits and dashes, 16 to 64 of them.
    """
    if not isinstance(install, str):
        return None
    if not 16 <= len(install) <= 64 or not all(c.isalnum() or c == "-" for c in install):
        return None
    return install


def clean_setup_code(code: Any) -> str:
    """A set-up code as typed: any dashes and spaces are dropped."""
    if not isinstance(code, str):
        return ""
    return re.sub(r"[\s-]", "", code).upper()


def show_setup_code(code: str) -> str:
    """A set-up code as shown, in two halves: ABCDE-FGHJK."""
    half = len(code) // 2
    return f"{code[:half]}-{code[half:]}"


# --- the password -----------------------------------------------------------


def scramble(password: str, salt: bytes | None = None) -> dict[str, Any]:
    """A password as it is kept. The password cannot be read back from it."""
    salt = salt if salt is not None else secrets.token_bytes(16)
    made = hashlib.scrypt(password.encode("utf-8"), salt=salt, dklen=32, **_SCRYPT)
    return {"salt": salt.hex(), "hash": made.hex(), **_SCRYPT}


def matches(password: Any, kept: Any) -> bool:
    """Whether a password is the one that was scrambled."""
    if not isinstance(password, str) or not isinstance(kept, dict):
        return False
    try:
        made = hashlib.scrypt(
            password.encode("utf-8"),
            salt=bytes.fromhex(kept["salt"]),
            dklen=32,
            n=int(kept["n"]),
            r=int(kept["r"]),
            p=int(kept["p"]),
        )
        return hmac.compare_digest(made, bytes.fromhex(kept["hash"]))
    except (KeyError, TypeError, ValueError):
        return False


# --- what is remembered between a phone's steps ---------------------------------


class Door:
    """The set-up code, the wrong passwords counted, and the emailed codes waiting."""

    def __init__(self) -> None:
        self._setup: dict[str, Any] | None = None
        self._wrong: list[float] = []
        self._locked_until = 0.0
        # For each email: when wrong passwords were entered for it, and when it was last warned.
        self._wrong_for: dict[str, list[float]] = {}
        self._warned: dict[str, float] = {}
        self._emails: list[float] = []
        self._waiting: dict[str, dict[str, Any]] = {}

    # The set-up code.

    def new_setup_code(self, now: float) -> tuple[str, float]:
        """Make a set-up code, in place of any made before. Returns it and when it ends."""
        code = "".join(secrets.choice(_SETUP_LETTERS) for _ in range(_SETUP_LENGTH))
        self._setup = {"code": code, "until": now + SETUP_SECONDS, "tries": 0}
        return code, self._setup["until"]

    # A kiosk's codes: several can be out, each for one tablet.

    def new_kiosk_code(self, name: str, now: float) -> tuple[str, float]:
        """Make a code that sets one wall tablet up. Returns it and when it ends."""
        self._kiosk_codes = {
            code: kept for code, kept in getattr(self, "_kiosk_codes", {}).items() if now < kept["until"]
        }
        if len(self._kiosk_codes) >= 10:
            raise AccountError("too_many", "Too many kiosk codes are out. Wait for them to run out.")
        code = "".join(secrets.choice(_SETUP_LETTERS) for _ in range(_SETUP_LENGTH))
        self._kiosk_codes[code] = {"name": name, "until": now + SETUP_SECONDS}
        return code, now + SETUP_SECONDS

    def kiosk_code(self, code: Any, now: float, use: bool = False) -> str | None:
        """The name of the kiosk a code is for, where it is good now; with ``use`` it is used up."""
        codes: dict[str, dict[str, Any]] = getattr(self, "_kiosk_codes", {})
        typed = clean_setup_code(code)
        found = None
        for one, kept in codes.items():
            if now < kept["until"] and hmac.compare_digest(typed, one):
                found = one
        if found is None:
            return None
        name = codes[found]["name"]
        if use:
            del codes[found]
        return name

    def setup_code(self, now: float) -> tuple[str, float] | None:
        """The set-up code that is good now, if there is one."""
        if self._setup is None or now >= self._setup["until"]:
            self._setup = None
            return None
        return self._setup["code"], self._setup["until"]

    def check_setup_code(self, code: Any, now: float) -> None:
        """Whether a set-up code is the one out, without using it up. A wrong one
        counts against the code that is out, as when it is used."""
        refused = AccountError(
            "bad_code",
            "That set-up code is not right, or it has run out. Ask for a new one.",
        )
        if self.setup_code(now) is None:
            raise refused
        assert self._setup is not None
        if not hmac.compare_digest(clean_setup_code(code), self._setup["code"]):
            self._setup["tries"] += 1
            if self._setup["tries"] >= SETUP_TRIES:
                self._setup = None
            raise refused

    def use_setup_code(self, code: Any, now: float) -> None:
        """Accept a set-up code, once. A wrong one counts against the code that is out."""
        self.check_setup_code(code, now)
        self._setup = None

    # Wrong passwords.

    def check_not_locked(self, now: float) -> None:
        if now < self._locked_until:
            wait = int(self._locked_until - now) + 1
            raise AccountError(
                "locked",
                "Too many wrong tries. Signing in is locked for a while.",
                retry_after=wait,
            )

    def wrong_password(self, now: float) -> None:
        self._wrong = [at for at in self._wrong if now - at < LOCK_SECONDS] + [now]
        if len(self._wrong) >= WRONG_PASSWORDS:
            self._wrong = []
            self._locked_until = now + LOCK_SECONDS

    def right_password(self) -> None:
        self._wrong = []

    def warn_due(self, email: str, now: float) -> bool:
        """Note a wrong password entered for this email. True when its person is to be emailed:
        at the second within the span, and then not again for an hour."""
        tries = [at for at in self._wrong_for.get(email, []) if now - at < LOCK_SECONDS] + [now]
        self._wrong_for[email] = tries
        if len(tries) < WARN_AFTER or now - self._warned.get(email, -WARN_AGAIN_SECONDS) < WARN_AGAIN_SECONDS:
            return False
        self._warned[email] = now
        self._wrong_for[email] = []
        return True

    def right_for(self, email: str) -> None:
        """The right password was entered for this email: its wrong ones are forgotten."""
        self._wrong_for.pop(email, None)

    # Emailed codes.

    def new_challenge(
        self, purpose: str, phone: str, now: float, any_code: bool = False
    ) -> tuple[str, str | None]:
        """Start waiting for a code. Returns the challenge's name and the code to email.

        With ``any_code`` nothing is emailed and whatever is typed is taken:
        for a house whose administrator left the code out, and an app that
        shows its page for the code all the same. The code returned is None.
        """
        code: str | None = None
        if not any_code:
            self._emails = [at for at in self._emails if now - at < 3600]
            if len(self._emails) >= EMAILS_AN_HOUR:
                raise AccountError(
                    "too_many_emails",
                    "Too many codes were sent. Wait an hour and try again.",
                    retry_after=int(3600 - (now - self._emails[0])) + 1,
                )
            self._emails.append(now)
            code = f"{secrets.randbelow(10**6):06d}"
        self._waiting = {
            name: held for name, held in self._waiting.items() if now < held["until"]
        }
        name = secrets.token_urlsafe(24)
        self._waiting[name] = {
            "purpose": purpose,
            "phone": phone,
            "code": code,
            "until": now + CODE_SECONDS,
            "tries": 0,
        }
        return name, code

    @staticmethod
    def empty_challenge() -> str:
        """A challenge's name that no code answers, for an email that has no account.

        The phone is answered the same way whether or not the email is known.
        """
        return secrets.token_urlsafe(24)

    def still_waiting(self, name: Any, purpose: str, now: float) -> bool:
        """Whether a code of this purpose is still waited for under this name, untried."""
        held = self._waiting.get(name) if isinstance(name, str) else None
        return (
            held is not None
            and held["purpose"] == purpose
            and now < held["until"]
            and held["tries"] == 0
        )

    def forget_challenge(self, name: str) -> None:
        """Stop waiting, where the email could not be sent."""
        self._waiting.pop(name, None)
        if self._emails:
            self._emails.pop()

    def answer(self, name: Any, code: Any, purpose: str, now: float) -> str:
        """Accept an emailed code, once. Returns the phone's name."""
        refused = AccountError("bad_code", "That code is not right.")
        held = self._waiting.get(name) if isinstance(name, str) else None
        if held is None or held["purpose"] != purpose:
            raise refused
        if now >= held["until"]:
            del self._waiting[name]
            raise AccountError("expired", "That code has run out. Start again.")
        given = re.sub(r"\s", "", code) if isinstance(code, str) else ""
        if held["code"] is not None and not hmac.compare_digest(given, held["code"]):
            held["tries"] += 1
            if held["tries"] >= CODE_TRIES:
                del self._waiting[name]
                raise AccountError(
                    "expired", "Too many wrong tries. Start again for a new code."
                )
            raise refused
        del self._waiting[name]
        return held["phone"]


# --- the set-up code as a QR code ---------------------------------------------


def setup_link(
    code: str, house_id: str, name: str, home: str | None, outside: str | None, kiosk: bool = False
) -> str:
    """What the QR code holds: the set-up code, and where the house is.

    The app reads it; it is also a link that opens the app.
    """
    from urllib.parse import urlencode

    parts = {"v": "1", "c": code, "h": house_id, "n": name}
    if kiosk:
        # A kiosk's code: the tablet that scans it is set up at once, with no account.
        parts["k"] = "1"
    if home:
        parts["i"] = home
    if outside:
        parts["o"] = outside
    return f"rytonhome://setup?{urlencode(parts)}"


def clean_address(address: Any) -> str | None:
    """An address of the house as the app uses it: http or https, no path, no ending slash."""
    if not isinstance(address, str):
        return None
    found = re.match(r"^\s*(https?://[^/\s?#]+)/?\s*$", address, re.IGNORECASE)
    if found is None:
        return None
    return found.group(1)
