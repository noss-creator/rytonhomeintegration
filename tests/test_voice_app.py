"""What an AI assistant may ask beyond the spoken requests, and the kinds only assistants are given."""

from engine import assistants
from engine.voice_app import GARAGE, GATE, LOCK, ALARM, action_is, guard, pick

KINDS = {"lock.front": LOCK, "alarm_control_panel.home": ALARM, "cover.garage": GARAGE, "cover.gate": GATE}
kind_of = KINDS.get


def _set(*services):
    return {"set": [{"service": service, "data": {}} for service in services]}


def test_what_is_never_done_and_what_needs_the_pin():
    assert action_is(LOCK, _set("lock")) == "ok"
    assert action_is(LOCK, _set("unlock")) == "never"
    assert action_is(LOCK, _set("lock", "open")) == "never"
    assert action_is(LOCK, {"state": "on"}) == "never"
    assert action_is(ALARM, _set("alarm_arm_away")) == "ok"
    assert action_is(ALARM, _set("alarm_disarm")) == "never"
    assert action_is(GARAGE, {"state": "closed"}) == "ok"
    assert action_is(GARAGE, {"state": "open"}) == "never"
    assert action_is(GARAGE, {"position": 40}) == "never"
    assert action_is(GATE, {"state": "closed"}) == "ok"
    assert action_is(GATE, {"state": "open"}) == "pin"
    assert action_is(None, {"state": "on"}) == "ok"
    assert action_is(LOCK, None) == "ok"


def test_the_guard_looks_through_each_request():
    assert guard("app_add_person", {}, kind_of)["ok"] is False
    assert guard("set_entity", {"entity_id": "light.den", "action": {"state": "on"}}, kind_of) == {
        "ok": True, "pin": False, "heavy": False,
    }
    assert guard("set_entity", {"entity_id": "lock.front", "action": _set("unlock")}, kind_of)["ok"] is False
    assert guard("set_entity", {"entity_id": "lock.front", "action": _set("lock"), "code": "1234"}, kind_of)["ok"] is False
    assert guard("set_entity", {"entity_id": "cover.gate", "action": {"state": "open"}}, kind_of)["pin"] is True
    many = {"entities": [{"entity_id": "cover.garage"}, {"entity_id": "light.den"}], "action": {"state": "open"}}
    assert guard("set_entities", many, kind_of)["ok"] is False
    # At an automation nobody is there to give a PIN: a gate is not opened then either.
    change = {"kind": "room", "from": "2027-01-01", "until": "2027-01-01", "entities": {"cover.gate": {"state": "open"}}}
    assert guard("add_change", {"change": change}, kind_of)["ok"] is False
    change["entities"] = {"cover.gate": None, "light.den": {"state": "off"}}
    assert guard("add_change", {"change": change}, kind_of) == {"ok": True, "pin": False, "heavy": False}
    assert guard("add_change", {"change": {"kind": "hold"}}, kind_of)["ok"] is False
    assert guard("add_change", {"change": {"kind": "day_as", "day": "sunday"}}, kind_of)["heavy"] is True
    assert guard("start_away", {"run": "off", "until": "none"}, kind_of)["heavy"] is True
    assert guard("set_room_scheduling", {"room": "den", "scheduling": "on"}, kind_of)["heavy"] is False


def test_what_is_shown_leaves_out_what_is_never_done():
    view = {
        "today": "2027-01-01",
        "days": [{"date": "2027-01-01", "automations": [{"id": "night", "name": "Night", "time": "23:30", "rooms": [1]}]}],
        "rooms": [{"id": "hall", "name": "Hall", "entities": [{"entity_id": "lock.front", "app_control": {"x": 1}}]}],
        "history": [1],
    }
    home = pick("home", {}, view, kind_of)
    assert home["rooms"] == [{"id": "hall", "name": "Hall", "devices": 1}]
    assert home["days"][0]["automations"] == [{"id": "night", "name": "Night", "time": "23:30"}]
    assert "history" not in home
    room = pick("room", {"room": "hall"}, view, kind_of)
    assert room["entities"] == [{"entity_id": "lock.front", "assistant": "lock only"}]
    assert pick("room", {"room": "attic"}, view, kind_of) is None
    assert pick("people", {}, view, kind_of) is None


def test_locks_fans_and_media_players_for_the_assistants():
    floors = [{"rooms": [{"id": "den", "name": "Den", "entities": [
        {"entity_id": "lock.front", "name": "Front Door"},
        {"entity_id": "lock.coded", "name": "Back Door"},
        {"entity_id": "fan.den", "name": "Fan"},
        {"entity_id": "media_player.tv", "name": "TV"},
        {"entity_id": "media_player.hidden", "name": "Hidden"},
        {"entity_id": "light.den", "name": "Lamp"},
    ]}]}]
    states = {
        "lock.front": {},
        "lock.coded": {"code_format": "number"},
        "fan.den": {"supported_features": 1},
        "media_player.tv": {"supported_features": 128 | 256 | 4 | 8 | 16384 | 1, "device_class": "tv", "volume_level": 0.3},
        "media_player.hidden": {"supported_features": 4},
    }
    found = {d["entity_id"]: d for d in assistants.more_devices(floors, {"media_player.hidden"}, states.get)}
    assert set(found) == {"lock.front", "fan.den", "media_player.tv"}
    lock, fan, tv = found["lock.front"], found["fan.den"], found["media_player.tv"]
    assert assistants.described(tv)["tv"] is True and assistants.described(fan)["speed"] is True
    assert assistants.asked(lock, {"do": "lock"})["set"][0]["service"] == "lock"
    assert assistants.asked(lock, {"do": "unlock"}) is None
    assert assistants.asked(fan, {"do": "speed", "value": 60})["set"][0]["data"] == {"percentage": 60}
    assert assistants.asked(fan, {"do": "speed", "value": 0}) == {"state": "off"}
    assert assistants.asked(tv, {"do": "volume", "value": 45})["set"][0]["data"] == {"volume_level": 0.45}
    assert assistants.asked(tv, {"do": "volume_step", "value": 10}, states["media_player.tv"])["set"][0]["data"] == {"volume_level": 0.4}
    assert assistants.asked(tv, {"do": "pause"})["set"][0]["once"] is True
    assert assistants.asked(tv, {"do": "stop"}) is None
    assert assistants.stands(lock, "locked", {}) == {"online": True, "locked": True, "jammed": False}
    assert assistants.stands(fan, "on", {"percentage": 66})["speed"] == 66
    assert assistants.stands(tv, "playing", {"volume_level": 0.3, "is_volume_muted": False}) == {
        "online": True, "on": True, "playing": "playing", "volume": 30, "muted": False,
    }
    assert assistants.may_open_with_pin("claude", {"kind": "door", "door": "gate"})
