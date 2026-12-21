"""What is hidden from the app's lists, and for whom (Nosson, 14 December 2026).

An entity is hidden in a room's list of the app for two reasons, the later
one over the earlier:

1. An owner of the home hid it, or brought it back, in the app: for everyone.
2. Someone who is not an owner hid it in the app: for that person only
   ("owner accounts hiding something should hide from everyone, but not the
   other way around"). They can bring back what they hid themselves, and not
   what an owner hid (Nosson, 21 December 2026).

What Nosson hides in the setup form (``hidden_entities`` of the schedule) is
another matter and hides nothing in the app: "the hidden in the form and
hidden in the app serve different purposes". It is only how the app looks:
an automation that sets the entity still sets it, and the schedule is not
changed (rule 10).

Kept in the house as::

    {"house": {"light.x": true, "sensor.y": false},
     "people": {"<person id>": {"switch.z": true}}}

where true is hidden and false is shown.
"""

from __future__ import annotations

from typing import Any


def _choices(found: Any) -> dict[str, bool]:
    if not isinstance(found, dict):
        return {}
    return {entity: bool(hidden) for entity, hidden in found.items() if isinstance(entity, str)}


def clean(kept: Any) -> dict[str, Any]:
    """What was kept, in the shape above. A plain list, as first kept, is the house's hidden ones."""
    if isinstance(kept, list):
        return {"house": {entity: True for entity in kept if isinstance(entity, str)}, "people": {}}
    if not isinstance(kept, dict):
        return {"house": {}, "people": {}}
    people = kept.get("people")
    return {
        "house": _choices(kept.get("house")),
        "people": {
            person: _choices(own)
            for person, own in (people.items() if isinstance(people, dict) else ())
            if isinstance(person, str) and _choices(own)
        },
    }


def put(kept: Any, entity_id: str, hidden: bool, person: str | None = None) -> dict[str, Any]:
    """Hide an entity or bring it back: for everyone, or for one person where ``person`` is given."""
    held = clean(kept)
    if person is None:
        held["house"] = {**held["house"], entity_id: bool(hidden)}
        # The home's choice is now this for everyone: a person's own, the same way, is no longer needed.
        for own in held["people"].values():
            if own.get(entity_id) is bool(hidden):
                del own[entity_id]
        held["people"] = {who: own for who, own in held["people"].items() if own}
    else:
        held["people"] = {**held["people"], person: {**held["people"].get(person, {}), entity_id: bool(hidden)}}
    return held


def is_hidden(kept: Any, entity_id: str, person: str | None = None) -> bool:
    """Whether an entity is hidden from the app's lists for a person, or for the home where none is given."""
    held = clean(kept)
    # What an owner hid is hidden for everyone: a person's own choice does not bring it back.
    if held["house"].get(entity_id, False):
        return True
    own = held["people"].get(person, {}) if person is not None else {}
    return own.get(entity_id, False)


def by_owner(kept: Any, entity_id: str) -> bool:
    """Whether an owner hid the entity, for everyone. Only an owner brings such a one back."""
    return clean(kept)["house"].get(entity_id, False)


def without_person(kept: Any, person: str) -> dict[str, Any]:
    """With a person's own choices dropped, as when their login is removed."""
    held = clean(kept)
    held["people"] = {who: own for who, own in held["people"].items() if who != person}
    return held
