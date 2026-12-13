"""The rules for the people of a house's app (Nosson, 13 December 2026). No Home Assistant needed."""

import pytest

from engine import app_people as people
from engine.app_account import AccountError


def house_from_before():
    return {"local_id": "x", "email": "a@b.co", "password": {"hash": "h"}, "user_id": "u1", "made": "then"}


def test_the_one_account_from_before_becomes_the_owner():
    kept = house_from_before()
    assert people.migrate(kept) is True
    assert [(one["email"], one["role"], one["user_id"]) for one in kept["people"]] == [("a@b.co", "owner", "u1")]
    assert "email" not in kept and "password" not in kept and "user_id" not in kept
    # Once is enough.
    assert people.migrate(kept) is False


def test_a_house_with_no_account_has_no_people():
    kept = {"local_id": "x"}
    people.migrate(kept)
    assert kept["people"] == []
    stray = {"user_id": "u9"}
    people.migrate(stray)
    assert stray["people"] == [] and stray["stray_user_id"] == "u9"


def test_an_invited_person_has_no_login_until_they_join():
    kept = house_from_before()
    people.migrate(kept)
    person = people.invite(kept, "c@d.co", "member", "now")
    assert people.shown(person)["invited"] is True
    assert people.by_email(kept, "c@d.co") is person
    assert people.joined(kept) == [kept["people"][0]]
    assert people.emails(kept) == ["a@b.co", "c@d.co"]
    with pytest.raises(AccountError) as err:
        people.invite(kept, "c@d.co", "member", "now")
    assert err.value.code == "already"
    with pytest.raises(AccountError):
        people.invite(kept, "e@f.co", "boss", "now")


def test_a_home_with_others_keeps_an_owner():
    kept = house_from_before()
    people.migrate(kept)
    owner = kept["people"][0]
    member = people.invite(kept, "c@d.co", "member", "now")
    # Invited only: the owner can still leave.
    people.may_leave(kept, owner)
    member["password"] = {"hash": "m"}
    with pytest.raises(AccountError) as err:
        people.may_leave(kept, owner)
    assert err.value.code == "last_owner"
    with pytest.raises(AccountError):
        people.set_role(kept, owner, "member")
    people.set_role(kept, member, "owner")
    people.set_role(kept, owner, "kiosk")
    people.remove(kept, owner)
    assert [one["email"] for one in kept["people"]] == ["c@d.co"]
    # The last person may always leave.
    people.remove(kept, member)
    assert kept["people"] == []


def test_people_are_found_by_their_user_only_once_joined():
    kept = house_from_before()
    people.migrate(kept)
    invited = people.invite(kept, "c@d.co", "kiosk", "now")
    invited["user_id"] = "u2"
    assert people.by_user(kept, "u1") is kept["people"][0]
    assert people.by_user(kept, "u2") is None
    assert people.by_id(kept, invited["id"]) is invited
