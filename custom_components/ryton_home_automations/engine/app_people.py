"""The people of a house's app: each with their own login (Nosson, 13 December 2026).

Before integration 0.52.0 a house had one account for the app. Now it has a
list of people, each with an email, a password kept scrambled here, their own
Home Assistant user, and a kind of login:

* ``owner``: adds and removes people, and everything else.
* ``member``: the whole app, but not people.
* ``kiosk``: for a wall tablet. Controls and schedules, no account pages.

The one account a house had becomes its first owner, unchanged, so a phone
signed in to it stays signed in and its email and password still work.

A person an owner added has no password until they join from their phone:
they are "invited". This module holds the rules and nothing of Home
Assistant's; ``app.py`` does the rest.
"""

from __future__ import annotations

import uuid
from typing import Any

from .app_account import AccountError

OWNER = "owner"
MEMBER = "member"
KIOSK = "kiosk"
ROLES = (OWNER, MEMBER, KIOSK)

# The most people a house's app can have, invited ones included.
MOST_PEOPLE = 50

_OLD_KEYS = ("email", "password", "user_id", "made")


def migrate(kept: dict[str, Any]) -> bool:
    """Move a house's one account into its list of people, as its owner. True where it changed."""
    if isinstance(kept.get("people"), list):
        return False
    people: list[dict[str, Any]] = []
    if kept.get("email") and kept.get("password"):
        people.append(
            {
                "id": uuid.uuid4().hex,
                "email": kept["email"],
                "password": kept["password"],
                "user_id": kept.get("user_id"),
                "role": OWNER,
                "made": kept.get("made"),
            }
        )
    elif kept.get("user_id"):
        # A Home Assistant user left from an account that was half made: kept
        # so that it is removed with the rest.
        kept["stray_user_id"] = kept["user_id"]
    for key in _OLD_KEYS:
        kept.pop(key, None)
    kept["people"] = people
    return True


def people(kept: dict[str, Any]) -> list[dict[str, Any]]:
    found = kept.get("people")
    return found if isinstance(found, list) else []


def joined(kept: dict[str, Any]) -> list[dict[str, Any]]:
    """The people who have a password: everyone but those still invited."""
    return [one for one in people(kept) if one.get("password")]


def by_email(kept: dict[str, Any], email: str | None) -> dict[str, Any] | None:
    if not email:
        return None
    return next((one for one in people(kept) if one.get("email") == email), None)


def by_user(kept: dict[str, Any], user_id: str | None) -> dict[str, Any] | None:
    if not user_id:
        return None
    return next(
        (one for one in [*joined(kept), *kiosks(kept)] if one.get("user_id") == user_id), None
    )


def kiosks(kept: dict[str, Any]) -> list[dict[str, Any]]:
    """The wall tablets set up with a kiosk code: no email and no password (Nosson, 19 December 2026)."""
    return [one for one in people(kept) if one.get("kiosk")]


def add_kiosk(kept: dict[str, Any], name: str, now_iso: str) -> dict[str, Any]:
    """A wall tablet, registered at the home by a code an owner or the administrator made."""
    if len(people(kept)) >= MOST_PEOPLE:
        raise AccountError("bad_request", "This home has as many people as it can have.")
    kiosk = {
        "id": uuid.uuid4().hex,
        "name": name,
        "email": None,
        "password": None,
        "user_id": None,
        "role": KIOSK,
        "kiosk": True,
        "made": now_iso,
    }
    kept.setdefault("people", []).append(kiosk)
    return kiosk


def by_id(kept: dict[str, Any], person_id: Any) -> dict[str, Any] | None:
    if not isinstance(person_id, str):
        return None
    return next((one for one in people(kept) if one.get("id") == person_id), None)


def owners(kept: dict[str, Any]) -> list[dict[str, Any]]:
    return [one for one in joined(kept) if one.get("role") == OWNER]


def check_role(role: Any) -> str:
    if role not in ROLES:
        raise AccountError("bad_request", "A login is an owner, a member or a kiosk.")
    return role


def invite(kept: dict[str, Any], email: str, role: Any, now_iso: str) -> dict[str, Any]:
    """Add a person who will join from their phone. Returns them."""
    role = check_role(role)
    if by_email(kept, email) is not None:
        raise AccountError("already", "That email already has a login at this home.")
    if len(people(kept)) >= MOST_PEOPLE:
        raise AccountError("bad_request", "This home has as many people as it can have.")
    person = {
        "id": uuid.uuid4().hex,
        "email": email,
        "password": None,
        "user_id": None,
        "role": role,
        "invited": now_iso,
    }
    kept.setdefault("people", []).append(person)
    return person


def may_leave(kept: dict[str, Any], person: dict[str, Any]) -> None:
    """Whether a person may be removed, or delete their own login.

    A home with others in it keeps an owner, who can add and remove people.
    """
    others = [one for one in joined(kept) if one is not person]
    if (
        person.get("role") == OWNER
        and person.get("password")
        and others
        and not any(one.get("role") == OWNER for one in others)
    ):
        raise AccountError(
            "last_owner",
            "You are the only owner of this home. Make someone else an owner first, or remove the others.",
        )


def remove(kept: dict[str, Any], person: dict[str, Any]) -> None:
    may_leave(kept, person)
    kept["people"] = [one for one in people(kept) if one is not person]


def set_role(kept: dict[str, Any], person: dict[str, Any], role: Any) -> None:
    role = check_role(role)
    if person.get("role") == OWNER and role != OWNER and person.get("password"):
        if not any(one.get("role") == OWNER for one in joined(kept) if one is not person):
            raise AccountError("last_owner", "A home needs an owner. Make someone else an owner first.")
    person["role"] = role


def emails(kept: dict[str, Any]) -> list[str]:
    """Every email of the house's people, invited ones too, for the website to find the house by."""
    return sorted({one["email"] for one in people(kept) if one.get("email")})


def shown(person: dict[str, Any]) -> dict[str, Any]:
    """A person as an owner or the administrator sees them: never the password."""
    return {
        "id": person["id"],
        "email": person.get("email"),
        "role": person.get("role"),
        # A kiosk set up by a code has a name, and no email or password.
        "name": person.get("name"),
        "kiosk": bool(person.get("kiosk")),
        "invited": not person.get("password") and not person.get("kiosk"),
        "made": person.get("made") or person.get("invited"),
    }
