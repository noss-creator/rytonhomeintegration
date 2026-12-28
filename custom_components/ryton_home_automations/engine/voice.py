"""What the house does with something asked by voice, and the words it answers.

A voice assistant (a Siri Shortcut in the app; later Alexa's "ask Ryton
Home") sends the house one thing to do or one question, by its name. This
module decides, from what the house already sends the app, which of the
house's own services that is and what is said back. It works nothing out of
its own: every time and every kind of day is the house's word (rules 3 and
5), read from the view.

The words are the house's, so they can be mended with a release of the
integration and are the same for every assistant.

``plan`` answers one of:

- ``{"say": "..."}``: a question, or something that cannot be done.
- ``{"say": "...", "service": name, "data": {...}}``: the service to run
  first; ``say_none`` is said in place of ``say`` where the service's answer
  says nothing was there to end.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, timedelta
from typing import Any

# How long "All off" holds when asked by voice (Nosson, 24 December 2026: 4 hours).
ALL_OFF_HOURS = 4

# Said for every command from candle lighting until havdalah (Nosson, 22
# December 2026: the house refuses everything, a reading included).
REFUSED = "That can't be done right now."
NOT_UNDERSTOOD = "Ryton Home didn't understand that."
NOT_READY = "Your home has no schedule yet."

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Shabbos", "Sunday")

# The zmanim that can be asked for by name, as the Shabbos screen lists them.
ZMAN_NAMES = {
    "alos": "Alos",
    "netz": "Netz",
    "sof_zman_shema_mga": "Sof zman Shema, Magen Avraham,",
    "sof_zman_shema_gra": "Sof zman Shema, Gra,",
    "sof_zman_tefilla_mga": "Sof zman Tefilla, Magen Avraham,",
    "sof_zman_tefilla_gra": "Sof zman Tefilla, Gra,",
    "chatzos": "Chatzos",
    "mincha_gedola": "Mincha gedola",
    "mincha_ketana": "Mincha ketana",
    "plag": "Plag",
    "candle_lighting": "Candle lighting",
    "shkia": "Shkia",
    "tzeis": "Tzeis",
    "havdalah": "Havdalah",
    "chatzos_night": "Chatzos of the night",
}

ONLY_WORDS = {None: "All off", "lights": "All lights off", "shades": "All shades closed"}


def clock(text: Any) -> str | None:
    """"4:23 PM" from "16:23", "16:23:10" or a date and time as the house sends it."""
    if not isinstance(text, str):
        return None
    part = text.split("T", 1)[1] if "T" in text else text
    try:
        hour, minute = int(part[0:2]), int(part[3:5])
    except (ValueError, IndexError):
        return None
    if not (0 <= hour < 24 and 0 <= minute < 60):
        return None
    return f"{hour % 12 or 12}:{minute:02d} {'AM' if hour < 12 else 'PM'}"


def day_words(day: Any, today: date) -> str | None:
    """"today", "tomorrow", "Friday" or "Friday, January 8" for a date as the house sends it."""
    try:
        found = day if isinstance(day, date) else date.fromisoformat(str(day)[:10])
    except ValueError:
        return None
    ahead = (found - today).days
    if ahead == 0:
        return "today"
    if ahead == 1:
        return "tomorrow"
    name = WEEKDAYS[found.weekday()]
    if 1 < ahead < 7:
        return name
    return f"{name}, {found.strftime('%B')} {found.day}"


def _when(moment: Any, today: date) -> str | None:
    """"today at 4:23 PM" for a date and time as the house sends it."""
    at, day = clock(moment), day_words(moment, today)
    return f"{day} at {at}" if at and day else None


def _room(view: Mapping[str, Any], room: Any) -> Mapping[str, Any] | None:
    return next(
        (one for one in view.get("rooms") or () if isinstance(one, Mapping) and one.get("id") == room),
        None,
    )


def _all_off(given: Mapping[str, Any], view: Mapping[str, Any]) -> dict[str, Any]:
    only = given.get("only") if given.get("only") in ("lights", "shades") else None
    data: dict[str, Any] = {"minutes": ALL_OFF_HOURS * 60}
    where = ""
    if given.get("room"):
        room = _room(view, given["room"])
        if room is None:
            return {"say": "Your home has no such room."}
        data["rooms"] = [room["id"]]
        where = f" in {room.get('name') or room['id']}"
    if only:
        data["only"] = only
    return {
        "service": "all_off",
        "data": data,
        "say": f"{ONLY_WORDS[only]}{where}, for {ALL_OFF_HOURS} hours.",
    }


def _cancel_all_off(given: Mapping[str, Any], view: Mapping[str, Any]) -> dict[str, Any]:
    only = given.get("only") if given.get("only") in ("lights", "shades") else None
    data: dict[str, Any] = {}
    where = ""
    if given.get("room"):
        room = _room(view, given["room"])
        if room is None:
            return {"say": "Your home has no such room."}
        data["rooms"] = [room["id"]]
        where = f" in {room.get('name') or room['id']}"
    if only:
        data["only"] = only
    return {
        "service": "cancel_all_off",
        "data": data,
        "say": f"{ONLY_WORDS[only]}{where} is cancelled.",
        "say_none": f"{ONLY_WORDS[only]}{where} was not on.",
    }


def _end_away(view: Mapping[str, Any]) -> dict[str, Any]:
    away = view.get("away")
    if isinstance(away, Mapping) and away.get("by") == "dates":
        # The house's own yearly dates are the installer's, not a choice to end.
        return {"say": "Vacation mode is on by your home's yearly dates, and can't be ended by voice."}
    if not away and not view.get("away_planned"):
        return {"say": "Vacation mode is not on."}
    return {
        "service": "end_away",
        "data": {},
        "say": "Vacation mode is ended. Your home is going back to its schedule.",
        "say_none": "Vacation mode is not on.",
    }


def _meal(given: Mapping[str, Any], view: Mapping[str, Any], today: date) -> dict[str, Any]:
    """Away for a meal, or home for it again. The meals are those the house lists."""
    meals = [meal for meal in view.get("meals") or () if isinstance(meal, Mapping)]
    wanted = [meal for meal in meals if meal.get("meal") == given.get("meal")]
    if given.get("date"):
        wanted = [meal for meal in wanted if meal.get("date") == given["date"]]
    if not wanted:
        return {"say": "That meal is not coming up in the next week."}
    meal = wanted[0]
    name = str(meal.get("name") or meal.get("meal"))
    # "Friday night" already says its day.
    said = name if name.lower().startswith("friday") else f"{name}, {day_words(meal.get('date'), today)}"
    if given.get("home"):
        if not meal.get("out"):
            return {"say": f"You are not marked away for {said}."}
        return {
            "service": "remove_change",
            "data": {"id": meal["out"]},
            "say": f"You are marked home for {said}.",
        }
    if meal.get("out"):
        return {"say": f"You are already marked away for {said}."}
    return {
        "service": "add_change",
        "data": {
            "change": {
                "kind": "meal_out",
                "meal": meal["meal"],
                "from": meal["date"],
                "until": meal["date"],
                "days": "all",
            }
        },
        "say": f"You are marked away for {said}.",
    }


def _candle_lighting(view: Mapping[str, Any], rest: Mapping[str, Any], today: date) -> dict[str, Any]:
    starts = clock(rest.get("starts"))
    shabbos = view.get("shabbos")
    early = ""
    if isinstance(shabbos, Mapping) and shabbos.get("early") and clock(shabbos.get("start")):
        on = day_words(shabbos.get("date"), today)
        early = f" Shabbos starts early {'today' if on == 'today' else 'this week'}, at {clock(shabbos['start'])}."
    if starts:
        return {"say": f"Candle lighting is today at {starts}.{early}"}
    if isinstance(shabbos, Mapping) and clock(shabbos.get("candle_lighting")):
        on = day_words(shabbos.get("date"), today)
        day = "today" if on == "today" else "this Friday"
        return {"say": f"Candle lighting {day} is at {clock(shabbos['candle_lighting'])}.{early}"}
    return {"say": "Your home could not read candle lighting just now."}


def _zman(given: Mapping[str, Any], rest: Mapping[str, Any], today: date) -> dict[str, Any]:
    key = given.get("zman")
    if key not in ZMAN_NAMES:
        return {"say": NOT_UNDERSTOOD}
    listed = [zman for zman in rest.get("zmanim") or () if isinstance(zman, Mapping) and zman.get("key") == key]
    # Today's first; where today has none still listed, the next one there is.
    mine = next((zman for zman in listed if zman.get("date") == today.isoformat()), listed[0] if listed else None)
    at = clock(mine.get("at")) if mine else None
    if at is None:
        return {"say": f"{ZMAN_NAMES[key].rstrip(',')} is not among today's zmanim."}
    day = day_words(mine.get("date"), today) or "today"
    # Netz is the one zman shown to the second.
    seconds = ""
    if key == "netz" and isinstance(mine.get("at"), str) and len(mine["at"]) >= 8 and mine["at"][6:8] != "00":
        seconds = f" and {int(mine['at'][6:8])} seconds"
    return {"say": f"{ZMAN_NAMES[key]} {day} is at {at}{seconds}."}


def _day(given: Mapping[str, Any], view: Mapping[str, Any], today: date) -> dict[str, Any]:
    """What kind of day today or tomorrow is, as the house has it, and the week's parsha."""
    which = today + timedelta(days=1) if given.get("day") == "tomorrow" else today
    listed = next(
        (
            day
            for day in view.get("days") or ()
            if isinstance(day, Mapping) and day.get("date") == which.isoformat()
        ),
        None,
    )
    if listed is None or not listed.get("day_name"):
        return {"say": "Your home could not say what kind of day that is."}
    word = "Tomorrow" if which != today else "Today"
    said = f"{word} is {listed['day_name']}."
    also = [name for name in listed.get("also") or () if isinstance(name, str)]
    if also:
        said += f" It is also {' and '.join(also)}."
    saturday = which + timedelta(days=(5 - which.weekday()) % 7)
    parsha = (view.get("parshas") or {}).get(saturday.isoformat())
    if parsha:
        said += f" This Shabbos is Parshas {parsha}."
    return {"say": said}


def _away(view: Mapping[str, Any], today: date) -> dict[str, Any]:
    away, planned = view.get("away"), view.get("away_planned")
    if isinstance(away, Mapping):
        said = f"Vacation mode is on, running {away.get('name')}"
        if away.get("no_end"):
            said += ", with no end date."
        elif _when(away.get("ends_at"), today):
            said += f", until {_when(away['ends_at'], today)}."
        else:
            said += "."
        home = view.get("away_home")
        if isinstance(home, Mapping) and not home.get("on") and _when(home.get("starts_at"), today):
            said += f" You are home from {_when(home['starts_at'], today)}."
        return {"say": said}
    home = view.get("away_home")
    if isinstance(home, Mapping) and home.get("on"):
        back = _when(home.get("ends_at"), today)
        return {"say": f"You are home for now. Vacation mode will be back {back}." if back else "You are home for now."}
    if isinstance(planned, Mapping) and _when(planned.get("starts_at"), today):
        return {
            "say": f"Vacation mode is off. A vacation is planned from {_when(planned['starts_at'], today)},"
            f" running {planned.get('name')}."
        }
    return {"say": "Vacation mode is off."}


def _changes(view: Mapping[str, Any]) -> dict[str, Any]:
    count = len([change for change in view.get("changes") or () if isinstance(change, Mapping)])
    if count == 0:
        return {"say": "No schedule changes are in place."}
    return {
        "say": f"{count} schedule change{' is' if count == 1 else 's are'} in place."
        " Open Ryton Home to see them."
    }


def _time(text: Any) -> str | None:
    """"16:05" where that is what was given, else nothing."""
    if not isinstance(text, str) or clock(text) is None or len(text) < 5 or text[2] != ":":
        return None
    return text[:5]


def _date(text: Any) -> date:
    """A full date as 2027-01-05, and nothing looser: a week or a month is no date."""
    text = str(text)
    if len(text) != 10 or text[4] != "-" or text[7] != "-":
        raise ValueError(text)
    return date.fromisoformat(text)


def _away_on(given: Mapping[str, Any], view: Mapping[str, Any], today: date | None = None) -> dict[str, Any]:
    """Vacation mode on: with no end, until Shabbos or Yom Tov is over, or for dates. Asked back first."""
    motzei = given.get("until") == "motzei"
    until = "until an hour after Shabbos or Yom Tov ends" if motzei else "with no end date"
    end: str = "motzei" if motzei else "none"
    start: date | None = None
    today = today or date.today()
    if given.get("until") not in (None, "", "motzei", "none") or given.get("from"):
        # A Short Vacation: through a date, from now or from a later date's day rollover.
        try:
            last = _date(given.get("until"))
            start = _date(given["from"]) if given.get("from") else None
        except ValueError:
            return {"say": "Say the date vacation mode ends, as in: until January fifth."}
        if start is not None and start <= today:
            start = None
        if last < (start or today):
            return {"say": "That end date has already passed."}
        end = last.isoformat()
        until = f"through {day_words(last, today)}"
        if start is not None:
            until = f"from {day_words(start, today)} {until}"
    if start is None and view.get("away"):
        return {"say": "Vacation mode is already on."}
    run, running = "off", "with everything off"
    if given.get("preset"):
        # A preset the home has, by its id.
        preset = next(
            (one for one in view.get("presets") or () if isinstance(one, Mapping) and one.get("id") == given["preset"]),
            None,
        )
        if preset is None:
            return {"say": "Your home has no such away preset."}
        run, running = str(preset["id"]), f"running {preset.get('name') or preset['id']}"
    if start is not None:
        return {
            "confirm": f"Plan a vacation, {running}, {until}?",
            "service": "start_away",
            "data": {"run": run, "from": start.isoformat(), "until": end},
            "say": f"A vacation is planned, {until}.",
        }
    return {
        "confirm": f"Turn on vacation mode, {running}, {until}?",
        "service": "start_away",
        "data": {"run": run, "until": end},
        "say": f"Vacation mode is on, {running}, {until}." if run != "off" else f"Vacation mode is on, {until}.",
    }


def _late_seuda(given: Mapping[str, Any], view: Mapping[str, Any], today: date) -> dict[str, Any]:
    """A night party or a day party for one coming meal, until the time given."""
    at = _time(given.get("at"))
    if at is None:
        return {"say": "Say what time it should run until."}
    meals = [meal for meal in view.get("meals") or () if isinstance(meal, Mapping)]
    wanted = [meal for meal in meals if meal.get("meal") == (given.get("meal") or "night")]
    if given.get("date"):
        wanted = [meal for meal in wanted if meal.get("date") == given["date"]]
    if not wanted:
        return {"say": "That meal is not coming up in the next week."}
    meal = wanted[0]
    kind = {"night": "simcha", "day": "day_party"}.get(str(meal.get("meal")))
    if kind is None:
        return {"say": "A late seuda is for a night meal or a day meal."}
    if not view.get("simcha_rooms" if kind == "simcha" else "day_party_rooms"):
        return {"say": "Your home has no party rooms set up for that."}
    name = str(meal.get("name") or meal.get("meal"))
    said = name if name.lower().startswith("friday") else f"{name}, {day_words(meal.get('date'), today)}"
    # One already on for that date gives way to the new time.
    before = [
        {"service": "remove_change", "data": {"id": change["id"]}}
        for change in view.get("changes") or ()
        if isinstance(change, Mapping)
        and change.get("kind") == kind
        and change.get("id")
        and str(change.get("from")) <= str(meal["date"]) <= str(change.get("until"))
        and change.get("from") == change.get("until")
    ]
    return {
        "before": before,
        "service": "add_change",
        "data": {
            "change": {"kind": kind, "at": at, "from": meal["date"], "until": meal["date"], "days": "all"}
        },
        "say": f"Late seuda for {said}, until {clock(at)}.",
    }


def _early_shabbos(given: Mapping[str, Any], view: Mapping[str, Any]) -> dict[str, Any]:
    """Shabbos early this week at the time given, or back to a regular week."""
    shabbos = view.get("shabbos")
    if not isinstance(shabbos, Mapping) or not shabbos.get("date"):
        return {"say": "Your home could not read this week's Shabbos just now."}
    friday = str(shabbos["date"])
    mine = [
        change
        for change in view.get("changes") or ()
        if isinstance(change, Mapping)
        and change.get("kind") == "shabbos"
        and change.get("id")
        and str(change.get("from")) <= friday <= str(change.get("until"))
    ]
    before = [{"service": "remove_change", "data": {"id": change["id"]}} for change in mine]
    last = mine[-1] if mine else None
    early = bool(shabbos.get("early")) if last is None else last.get("week") == "early"
    if given.get("cancel"):
        if not early:
            return {"say": "Shabbos is not early this week."}
        said = "Shabbos is back to its regular time this week."
        if shabbos.get("early"):
            # Early by the home's own rules: a regular week is a change of its own.
            return {
                "before": before,
                "service": "add_change",
                "data": {"change": {"kind": "shabbos", "week": "late", "from": friday, "until": friday, "days": "all"}},
                "say": said,
            }
        return {"before": before[:-1], **before[-1], "say": said}
    at = _time(given.get("at"))
    if at is None:
        return {"say": "Say what time Shabbos should start."}
    lighting = str(shabbos.get("candle_lighting") or "")
    lighting = lighting.split("T", 1)[1][:5] if "T" in lighting else lighting[:5]
    if lighting and at >= lighting:
        return {"say": f"Candle lighting this week is at {clock(lighting)}. An early Shabbos has to start before that."}
    return {
        "before": before,
        "service": "add_change",
        "data": {
            "change": {
                "kind": "shabbos",
                "week": "early",
                "start": {"kind": "clock", "at": at},
                "from": friday,
                "until": friday,
                "days": "all",
            }
        },
        "say": f"Shabbos will start at {clock(at)} this week.",
    }


def _warmer(given: Mapping[str, Any], view: Mapping[str, Any]) -> dict[str, Any]:
    """The whole home's fine tuning, a degree warmer or cooler."""
    climate = view.get("climate")
    if not isinstance(climate, Mapping):
        return {"say": "Your home does not run climate."}
    step = -1 if given.get("step") == "cooler" else 1
    most = climate.get("button_most") if isinstance(climate.get("button_most"), int) else 3
    client = climate.get("client") if isinstance(climate.get("client"), Mapping) else {}
    now = client.get("house_button") if isinstance(client.get("house_button"), int) else 0
    new = now + step
    if abs(new) > most:
        return {"say": f"Your home is already {most} degrees {'cooler' if step < 0 else 'warmer'}, the most it goes."}
    if new == 0:
        said = "Your home's fine tuning is back to 0."
    else:
        said = f"Your home is set {abs(new)} degree{'' if abs(new) == 1 else 's'} {'cooler' if new < 0 else 'warmer'}."
    return {"service": "set_climate", "data": {"button": new}, "say": said}


def _room_warmer(given: Mapping[str, Any], view: Mapping[str, Any]) -> dict[str, Any]:
    """One room's fine tuning, a degree warmer or cooler.

    It is what "make the den warmer", said to a thermostat, moves (Nosson,
    27 December 2026: "treat as a fine tuning").
    """
    climate = view.get("climate")
    room = _room(view, given.get("room"))
    if not isinstance(climate, Mapping):
        return {"say": "Your home does not run climate."}
    if room is None:
        return {"say": "Your home has no such room."}
    name = room.get("name") or room["id"]
    if not _room_devices(view, room):
        return {"say": f"{name} has no climate."}
    step = -1 if given.get("step") == "cooler" else 1
    most = climate.get("button_most") if isinstance(climate.get("button_most"), int) else 3
    client = climate.get("client") if isinstance(climate.get("client"), Mapping) else {}
    rooms = client.get("rooms") if isinstance(client.get("rooms"), Mapping) else {}
    own = rooms.get(room["id"]) if isinstance(rooms.get(room["id"]), Mapping) else {}
    now = own.get("button") if isinstance(own.get("button"), int) and not isinstance(own.get("button"), bool) else 0
    new = now + step
    if abs(new) > most:
        return {"say": f"{name} is already {most} degrees {'cooler' if step < 0 else 'warmer'}, the most it goes."}
    if new == 0:
        said = f"{name}'s fine tuning is back to 0."
    else:
        said = f"{name} is set {abs(new)} degree{'' if abs(new) == 1 else 's'} {'cooler' if new < 0 else 'warmer'}."
    return {"service": "set_climate", "data": {"room": room["id"], "button": new}, "say": said}


# The climate presets from coolest to warmest, as the app lists them.
_PRESET_STEPS = ("extra_cool", "cooler", "standard", "warmer", "extra_warm")


def _presets(given: Mapping[str, Any], view: Mapping[str, Any]) -> dict[str, Any]:
    """The whole home's preset in use, one step warmer or cooler (Q12).

    Only the one in use moves (Nosson, 27 December 2026): heating's where
    the home's devices are on heating, cooling's where they are on cooling,
    both where some are on each. With neither, it is the one the change
    would start, heating's for warmer and cooling's for cooler: a room that
    goes by the house's presets, in use, whose temperature the new target
    passes, where the weather lets that side run. Where the change would
    start nothing, or that one is already at its end, the one that last ran.
    A house that does not say its rooms' temperatures (before 0.87.0) is
    taken as one the change could start. What is said names which moved.
    """
    climate = view.get("climate")
    if not isinstance(climate, Mapping):
        return {"say": "Your home does not run climate."}
    step = -1 if given.get("step") == "cooler" else 1
    word = "cooler" if step < 0 else "warmer"
    client = climate.get("client") if isinstance(climate.get("client"), Mapping) else {}
    set_up = (climate.get("set_up") or {}).get("house") if isinstance(climate.get("set_up"), Mapping) else None
    set_up = set_up if isinstance(set_up, Mapping) else {}
    names = {one.get("id"): one.get("name") for one in climate.get("presets") or () if isinstance(one, Mapping)}
    moves: dict[str, str] = {}
    for which in ("heat", "cool"):
        now = client.get(f"house_{which}") or set_up.get(which) or "standard"
        if now not in _PRESET_STEPS:
            return {"say": "Your home's presets were set up by your installer. Open Ryton Home to change them."}
        at = _PRESET_STEPS.index(now) + step
        if 0 <= at < len(_PRESET_STEPS):
            moves[which] = _PRESET_STEPS[at]
    devices = climate.get("devices")
    devices = list(devices.values() if isinstance(devices, Mapping) else devices or ())
    in_use = {
        one.get("mode")
        for one in devices
        if isinstance(one, Mapping) and one.get("state") == "in_use" and one.get("mode") in ("heat", "cool")
    }
    if not in_use:
        could_start = "cool" if step < 0 else "heat"
        last = climate.get("last_ran")
        starts = could_start in moves and _would_start(climate, devices, could_start)
        in_use = {last} if last in ("heat", "cool") and not starts and last in moves or (
            could_start not in moves and last in ("heat", "cool")
        ) else {could_start}
    data = {f"{which}_preset": to for which, to in moves.items() if which in in_use}
    if not data:
        side = " and ".join("heating" if which == "heat" else "cooling" for which in ("heat", "cool") if which in in_use)
        return {"say": f"Your home's {side} is already on its {'coolest' if step < 0 else 'warmest'} preset."}
    said = " and ".join(
        f"{'heating' if key == 'heat_preset' else 'cooling'} on {names.get(value) or value.replace('_', ' ')}"
        for key, value in data.items()
    )
    return {"service": "set_climate", "data": data, "say": f"Your home is {word}: {said}."}


def _would_start(climate: Mapping[str, Any], devices: Any, side: str) -> bool:
    """Whether one step of the house's preset on ``side`` would start a device."""
    step = climate.get("preset_step")
    if not isinstance(step, (int, float)):
        return True
    allowed = climate.get("allowed")
    if isinstance(allowed, Mapping) and allowed.get(side) is False:
        return False
    for one in devices:
        if not isinstance(one, Mapping) or one.get("state") != "in_use" or one.get("with_house") is False:
            continue
        target, indoor = one.get(side), one.get("indoor")
        if not isinstance(target, (int, float)) or not isinstance(indoor, (int, float)):
            continue
        if indoor < target + step if side == "heat" else indoor > target - step:
            return True
    return False


def _listed(names: list[str], most: int = 6) -> str:
    """"A, B and C", cut to what is easily heard, with how many more there are."""
    more = len(names) - most
    names = names[:most]
    if more > 0:
        return f"{', '.join(names)}, and {more} more"
    if len(names) < 2:
        return "".join(names)
    return f"{', '.join(names[:-1])} and {names[-1]}"


def _day_of(given: Mapping[str, Any], view: Mapping[str, Any], today: date) -> tuple[date, Mapping[str, Any] | None]:
    which = today + timedelta(days=1) if given.get("day") == "tomorrow" else today
    listed = next(
        (day for day in view.get("days") or () if isinstance(day, Mapping) and day.get("date") == which.isoformat()),
        None,
    )
    return which, listed


def _schedule(given: Mapping[str, Any], view: Mapping[str, Any], today: date) -> dict[str, Any]:
    """What runs today or tomorrow, and when; or only what is still to run today."""
    which, listed = _day_of(given, view, today)
    if listed is None:
        return {"say": "Your home could not read that day's schedule."}
    word = "tomorrow" if which != today else "today"
    runs = [
        one
        for one in listed.get("automations") or ()
        # A room's own time is part of its automation, which is said once.
        if isinstance(one, Mapping) and not one.get("part_of") and clock(one.get("time"))
    ]
    if given.get("next"):
        coming = [one for one in runs if not one.get("past")]
        if not coming:
            return {"say": "Nothing more is scheduled today."}
        return {"say": f"Next is {coming[0].get('name')}, at {clock(coming[0]['time'])}."}
    if not runs:
        return {"say": f"Nothing is scheduled {word}."}
    said = _listed([f"{one.get('name')} at {clock(one['time'])}" for one in runs], 8)
    return {"say": f"{word.capitalize()}, {listed.get('day_name') or 'the schedule'}, runs {said}."}


def _degrees(view: Mapping[str, Any], value: Any) -> str | None:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    return f"{round(value)} degrees"


def _climate(view: Mapping[str, Any], today: date) -> dict[str, Any]:
    """Climate for the whole home: outdoors, fine tuning, warmer mornings, what is paused."""
    climate = view.get("climate")
    if not isinstance(climate, Mapping):
        return {"say": "Your home does not run climate."}
    parts = []
    outdoor = _degrees(view, climate.get("outdoor"))
    if outdoor:
        parts.append(f"It is {outdoor} outdoors.")
    client = climate.get("client") if isinstance(climate.get("client"), Mapping) else {}
    button = client.get("house_button") if isinstance(client.get("house_button"), int) else 0
    if button:
        parts.append(f"Your home is set {abs(button)} degree{'' if abs(button) == 1 else 's'} {'cooler' if button < 0 else 'warmer'}.")
    if client.get("wake_up"):
        parts.append("Warmer mornings are on.")
    devices = [one for one in climate.get("devices") or () if isinstance(one, Mapping)]
    paused = [str(one.get("name")) for one in devices if one.get("state") in ("paused", "suspended")]
    if paused:
        parts.append(f"Paused: {_listed(paused)}.")
    else:
        parts.append("Nothing is paused.")
    return {"say": " ".join(parts)}


def _outdoor(view: Mapping[str, Any]) -> dict[str, Any]:
    climate = view.get("climate")
    outdoor = _degrees(view, climate.get("outdoor")) if isinstance(climate, Mapping) else None
    if outdoor is None:
        return {"say": "Your home has no outdoor temperature to read."}
    return {"say": f"It is {outdoor} outdoors."}


def _room_devices(view: Mapping[str, Any], room: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    climate = view.get("climate")
    if not isinstance(climate, Mapping):
        return []
    return [one for one in climate.get("devices") or () if isinstance(one, Mapping) and one.get("room") == room["id"]]


def _room_climate(given: Mapping[str, Any], view: Mapping[str, Any]) -> dict[str, Any]:
    """What climate has a room set to."""
    room = _room(view, given.get("room"))
    if room is None:
        return {"say": "Your home has no such room."}
    name = room.get("name") or room["id"]
    devices = _room_devices(view, room)
    if not devices:
        return {"say": f"{name} has no climate."}
    said = []
    for one in devices[:3]:
        if one.get("state") in ("paused", "suspended"):
            said.append(f"{one.get('name')} is paused.")
            continue
        if one.get("state") == "away":
            said.append(f"{one.get('name')} is on the away setting.")
            continue
        heat, cool = _degrees(view, one.get("heat")), _degrees(view, one.get("cool"))
        if heat and cool:
            said.append(f"{one.get('name')} heats to {heat} and cools to {cool}.")
        elif heat or cool:
            said.append(f"{one.get('name')} {'heats' if heat else 'cools'} to {heat or cool}.")
        elif one.get("text"):
            said.append(f"{one.get('name')}: {one['text']}.")
    return {"say": " ".join(said) or f"{name} has nothing to say about its climate just now."}


def _climate_pause(given: Mapping[str, Any], view: Mapping[str, Any]) -> dict[str, Any]:
    """Pause a room's climate devices until they are resumed, or resume them."""
    room = _room(view, given.get("room"))
    if room is None:
        return {"say": "Your home has no such room."}
    name = room.get("name") or room["id"]
    devices = [one for one in _room_devices(view, room) if one.get("entity")]
    if not devices:
        return {"say": f"{name} has no climate."}
    resume = bool(given.get("resume"))
    held = [one for one in devices if one.get("state") in ("paused", "suspended")]
    mine = held if resume else [one for one in devices if one.get("state") != "suspended"]
    if not mine:
        return {"say": f"Climate in {name} is {'not paused' if resume else 'already paused'}."}
    calls = [
        {"service": "resume_climate" if resume else "suspend_climate", "data": {"entity_id": one["entity"]}}
        for one in mine
    ]
    return {
        "before": calls[:-1],
        **calls[-1],
        "say": f"Climate in {name} is {'resumed' if resume else 'paused until you resume it'}.",
    }


def _wake_up(given: Mapping[str, Any], view: Mapping[str, Any]) -> dict[str, Any]:
    climate = view.get("climate")
    if not isinstance(climate, Mapping):
        return {"say": "Your home does not run climate."}
    on = not given.get("off")
    client = climate.get("client") if isinstance(climate.get("client"), Mapping) else {}
    if bool(client.get("wake_up")) == on:
        return {"say": f"Warmer mornings are already {'on' if on else 'off'}."}
    return {"service": "set_climate", "data": {"wake_up": on}, "say": f"Warmer mornings are {'on' if on else 'off'}."}


def _history(view: Mapping[str, Any], today: date) -> dict[str, Any]:
    """The last thing that ran, and whether anything did not reach its state."""
    lines = [one for one in view.get("history") or () if isinstance(one, Mapping) and one.get("name")]
    if not lines:
        return {"say": "Nothing has run yet."}
    last = lines[0]
    when = _when(last.get("at"), today)
    said = f"The last to run was {last['name']}{f', {when}' if when else ''}."
    failing = [str(name) for name in last.get("failing") or () if isinstance(name, str)]
    if last.get("error"):
        said += " It had a problem. Open Ryton Home to see it."
    elif failing:
        said += f" {len(failing)} device{'' if len(failing) == 1 else 's'} did not reach {'its' if len(failing) == 1 else 'their'} state: {_listed(failing, 4)}."
    else:
        said += " Everything was set."
    return {"say": said}


def _span(given: Mapping[str, Any], today: date) -> tuple[date, date] | str | None:
    """The first and last date said, a sentence where they cannot be used, or nothing where none was said."""
    if not given.get("from") and not given.get("until"):
        return None
    try:
        last = _date(given.get("until") or given.get("from"))
        first = _date(given["from"]) if given.get("from") else today
    except ValueError:
        return "Say the dates in full, as in: from Monday until January fifth."
    if first < today or last < first:
        return "Those dates are already past."
    if (last - today).days > 366:
        return "That is more than a year away."
    return first, last


def _room_schedule(given: Mapping[str, Any], view: Mapping[str, Any], today: date) -> dict[str, Any]:
    """A room's schedule: whether it is on, or switching it off or on, with no end or for dates.

    Off, and anything for dates, is asked back first.
    """
    room = _room(view, given.get("room"))
    if room is None:
        return {"say": "Your home has no such room."}
    name = room.get("name") or room["id"]
    off = room["id"] in (view.get("rooms_off") or ())
    to = given.get("to")
    if to not in ("on", "off"):
        return {"say": f"The schedule in {name} is {'off' if off else 'on'}."}
    span = _span(given, today)
    if isinstance(span, str):
        return {"say": span}
    if span is not None:
        first, last = span
        dates = (
            day_words(first, today)
            if first == last
            else f"from {day_words(first, today)} through {day_words(last, today)}"
        )
        return {
            "service": "add_change",
            "data": {
                "change": {
                    "kind": "room_switch",
                    "room": room["id"],
                    "scheduling": to,
                    "from": first.isoformat(),
                    "until": last.isoformat(),
                    "days": "all",
                }
            },
            "say": f"The schedule in {name} is {to}, {dates}.",
            "confirm": f"Turn {to} the schedule in {name}, {dates}?",
        }
    if (to == "off") == off:
        return {"say": f"The schedule in {name} is already {to}."}
    planned: dict[str, Any] = {
        "service": "set_room_scheduling",
        "data": {"room": room["id"], "scheduling": to},
        "say": f"The schedule in {name} is {to}.",
    }
    if to == "off":
        planned["confirm"] = f"Turn off the schedule in {name}, until you turn it back on?"
    return planned


def _length(minutes: int) -> str:
    """"an hour and a half" is not tried for: "1 hour 30 minutes"."""
    hours, rest = divmod(int(minutes), 60)
    parts = []
    if hours:
        parts.append(f"{hours} hour{'' if hours == 1 else 's'}")
    if rest:
        parts.append(f"{rest} minute{'' if rest == 1 else 's'}")
    return " ".join(parts) or "0 minutes"


def _room_night(given: Mapping[str, Any], view: Mapping[str, Any]) -> dict[str, Any]:
    """A room's night-time: how it stands, earlier or later than the home's Night, at a time, or with the home.

    It has no end, as in the app, and the words say so.
    """
    room = _room(view, given.get("room"))
    if room is None:
        return {"say": "Your home has no such room."}
    name = room.get("name") or room["id"]
    nights = view.get("room_night") if isinstance(view.get("room_night"), Mapping) else {}
    now = nights.get(room["id"]) if isinstance(nights.get(room["id"]), Mapping) else None

    def stands(one: Mapping[str, Any] | None) -> str:
        if not one:
            return f"{name} follows your home's Night."
        if one.get("at"):
            return f"{name} goes to night at {clock(str(one['at']))}."
        way = "later" if one.get("mode") == "adult" else "earlier"
        return f"{name} goes to night {_length(one.get('minutes') or 0)} {way} than your home's Night."

    if given.get("with_home"):
        if not now:
            return {"say": f"{name} already follows your home's Night."}
        return {"service": "set_room_night", "data": {"room": room["id"]}, "say": stands(None)}
    at = _time(given.get("at"))
    way = given.get("way") if given.get("way") in ("earlier", "later") else None
    if at is None and way is None:
        return {"say": stands(now)}
    if at is not None:
        # As the app has it: a clock time after midnight and before the day rollover is later, any other earlier.
        rollover = _time(view.get("rollover")) or "04:00"
        made: dict[str, Any] = {"mode": "adult" if at < rollover else "child", "at": at}
    else:
        try:
            minutes = int(given.get("minutes"))
        except (TypeError, ValueError):
            return {"say": "Say how much earlier or later, as: an hour later."}
        if not 1 <= minutes <= 720:
            return {"say": "That can be up to 12 hours."}
        made = {"mode": "adult" if way == "later" else "child", "minutes": minutes}
    return {
        "service": "set_room_night",
        "data": {"room": room["id"], **made},
        "say": f"{stands(made)} It stays so until you change it.",
    }


def _party(given: Mapping[str, Any], view: Mapping[str, Any], today: date) -> dict[str, Any]:
    """A night party on a date of its own, until the time given. Asked back first: it has a date."""
    if not view.get("simcha_rooms"):
        return {"say": "Your home has no party rooms set up."}
    at = _time(given.get("at"))
    if at is None:
        return {"say": "Say what time it should run until, as: a party tonight until one."}
    try:
        day = _date(given["date"]) if given.get("date") else today
    except ValueError:
        return {"say": "Say which night, as: a party on Tuesday until one."}
    if day < today or (day - today).days > 366:
        return {"say": "That night is already past." if day < today else "That is more than a year away."}
    when = "tonight" if day == today else f"{day_words(day, today)} night"
    before = [
        {"service": "remove_change", "data": {"id": change["id"]}}
        for change in view.get("changes") or ()
        if isinstance(change, Mapping)
        and change.get("kind") == "simcha"
        and change.get("id")
        and change.get("from") == change.get("until") == day.isoformat()
    ]
    return {
        "before": before,
        "service": "add_change",
        "data": {
            "change": {"kind": "simcha", "at": at, "from": day.isoformat(), "until": day.isoformat(), "days": "all"}
        },
        "say": f"Party mode is on for {when}, until {clock(at)}.",
        "confirm": f"A night party {when}, until {clock(at)}?",
    }


def _words(text: Any) -> set[str]:
    kept = "".join(letter if letter.isalnum() else " " for letter in str(text or "").lower())
    return {word for word in kept.split() if word not in ("the", "my", "our")}


def _keep_open(given: Mapping[str, Any], view: Mapping[str, Any]) -> dict[str, Any]:
    """Keep a gate or garage door that closes by itself open, or let it close by itself again."""
    closing = view.get("auto_close") if isinstance(view.get("auto_close"), Mapping) else {}
    covers = [
        cover for cover in closing.get("covers") or () if isinstance(cover, Mapping) and cover.get("entity")
    ]
    if not covers:
        return {"say": "Your home has no gate or door that closes by itself."}
    wanted = _words(given.get("name"))
    found = [cover for cover in covers if wanted and wanted <= _words(cover.get("name"))] if wanted else covers
    if not found and wanted:
        found = [cover for cover in covers if wanted & _words(cover.get("name"))]
    if len(found) != 1:
        names = _listed([str(cover.get("name") or cover["entity"]) for cover in covers])
        return {"say": f"Say which one: {names}."}
    cover = found[0]
    name = str(cover.get("name") or cover["entity"])
    if given.get("end"):
        if not cover.get("keep_open"):
            return {"say": f"{name} is not being kept open."}
        return {
            "service": "end_keep_open",
            "data": {"entity_id": cover["entity"]},
            "say": f"{name} closes by itself again.",
        }
    if not closing.get("on"):
        return {"say": "Close after opening is switched off for your home, so nothing closes by itself."}
    data: dict[str, Any] = {"entity_id": cover["entity"]}
    until = _time(given.get("until"))
    how = "until it is closed"
    if until is not None:
        data["until"] = until
        how = f"until {clock(until)}"
    elif given.get("minutes") is not None:
        try:
            minutes = int(given["minutes"])
        except (TypeError, ValueError):
            return {"say": "Say for how long, as: for an hour."}
        if not 1 <= minutes <= 1440:
            return {"say": "That can be up to a day."}
        data["minutes"] = minutes
        how = f"for {_length(minutes)}"
    return {"service": "keep_open", "data": data, "say": f"{name} will be kept open {how}. This does not open it."}


def _sunday(given: Mapping[str, Any], view: Mapping[str, Any], today: date) -> dict[str, Any]:
    """Run today or tomorrow as Sunday (on a Friday, Sunday's Morning), or go back. Asked back first."""
    which, listed = _day_of(given, view, today)
    if listed is None:
        return {"say": "Your home could not read that day's schedule."}
    word = "tomorrow" if which != today else "today"
    mine = [
        change
        for change in view.get("changes") or ()
        if isinstance(change, Mapping)
        and change.get("kind") == "day_as"
        and change.get("day") == "sunday"
        and change.get("id")
        and change.get("from") == which.isoformat() == change.get("until")
    ]
    if given.get("cancel"):
        if not mine:
            return {"say": f"{word.capitalize()} is not set to run as a holiday."}
        return {"service": "remove_change", "data": {"id": mine[-1]["id"]}, "say": f"{word.capitalize()} is back to its usual schedule."}
    if listed.get("as_sunday"):
        return {"say": f"{word.capitalize()} already runs as a holiday."}
    if not listed.get("can_be_sunday"):
        return {"say": f"{word.capitalize()} is not a plain weekday, so it can't run as a holiday."}
    what = "the late holiday morning" if which.weekday() == 4 else "the Sunday schedule"
    return {
        "confirm": f"Run {what} {word}?",
        "service": "add_change",
        "data": {"change": {"kind": "day_as", "day": "sunday", "from": which.isoformat(), "until": which.isoformat(), "days": "all"}},
        "say": f"{word.capitalize()} will run {what}.",
    }


def _hagadol(given: Mapping[str, Any], view: Mapping[str, Any]) -> dict[str, Any]:
    """The Shabbos before Shabbos Hagadol run like Shabbos Hagadol, or back. Asked back first."""
    week = view.get("before_hagadol")
    if not isinstance(week, Mapping) or not week.get("from") or not week.get("shabbos"):
        return {"say": "That is offered only in the week before the Shabbos before Shabbos Hagadol."}
    if given.get("cancel"):
        if not week.get("id"):
            return {"say": "This Shabbos is a regular Shabbos."}
        return {"service": "remove_change", "data": {"id": week["id"]}, "say": "This Shabbos is back to a regular Shabbos."}
    if week.get("id"):
        return {"say": "This Shabbos already runs like Shabbos Hagadol."}
    return {
        "confirm": "Run this Shabbos like Shabbos Hagadol?",
        "service": "add_change",
        "data": {"change": {"kind": "day_as", "day": "shabbos_hagadol", "from": week["from"], "until": week["shabbos"], "days": "all"}},
        "say": "This Shabbos will run like Shabbos Hagadol.",
    }


# What can be asked, by name. A name that is not here is not understood.
def _minutes_of(text: str) -> int:
    return int(text[0:2]) * 60 + int(text[3:5])


def _nearest(at: str, usual: str) -> str:
    """A time heard with no morning or evening said, as the half of the day nearer the usual time."""
    hour = int(at[0:2])
    if hour >= 12:
        return at
    other = f"{hour + 12:02d}{at[2:]}"

    def apart(one: str) -> int:
        gap = abs(_minutes_of(one) - _minutes_of(usual))
        return min(gap, 1440 - gap)

    return other if apart(other) < apart(at) else at


def _automation_time(given: Mapping[str, Any], view: Mapping[str, Any], today: date) -> dict[str, Any]:
    """An automation's time for today or tomorrow only: to a clock time, so long earlier or later, or back.

    Asked back first, as in the app. What already ran is not moved.
    """
    which, listed = _day_of(given, view, today)
    if listed is None:
        return {"say": "Your home could not read that day's schedule."}
    word = "tomorrow" if which != today else "today"
    runs = [
        one
        for one in listed.get("automations") or ()
        if isinstance(one, Mapping) and one.get("id") and not one.get("part_of") and clock(one.get("time"))
    ]
    wanted = _words(given.get("name"))
    if not wanted:
        return {"say": "Say which one, as: move Night to eleven thirty."}
    found = [one for one in runs if _words(one.get("name")) == wanted] or [
        one for one in runs if wanted <= _words(one.get("name"))
    ]
    if len(found) != 1:
        if not found:
            return {"say": f"Nothing called that runs {word}."}
        return {"say": f"Say which one: {_listed([str(one.get('name')) for one in found])}."}
    one = found[0]
    name = str(one.get("name"))
    mine = [
        change
        for change in view.get("changes") or ()
        if isinstance(change, Mapping)
        and change.get("kind") == "time"
        and change.get("automation") == one["id"]
        and change.get("id")
        and str(change.get("from")) <= which.isoformat() <= str(change.get("until"))
    ]
    if given.get("revert"):
        if not mine:
            return {"say": f"{name} is at its usual time {word}."}
        return {
            "before": [{"service": "remove_change", "data": {"id": change["id"]}} for change in mine[1:]],
            "service": "remove_change",
            "data": {"id": mine[0]["id"]},
            "say": f"{name} is back at its usual time.",
            "confirm": f"Put {name} back at its usual time?",
        }
    if one.get("past"):
        return {"say": f"{name} already ran {word}."}
    change: dict[str, Any] = {
        "kind": "time",
        "automation": one["id"],
        "from": which.isoformat(),
        "until": which.isoformat(),
        "days": "all",
    }
    at = _time(given.get("at"))
    way = given.get("way") if given.get("way") in ("earlier", "later") else None
    if at is not None:
        if given.get("loose"):
            at = _nearest(at, str(one["time"]).split("T", 1)[-1][:5])
        rollover = _time(view.get("rollover")) or "04:00"
        change["time"] = {"kind": "clock", "at": at, **({"day_offset": 1} if at < rollover else {})}
        how = f"at {clock(at)}"
    elif way is not None:
        try:
            minutes = int(given.get("minutes"))
        except (TypeError, ValueError):
            return {"say": "Say how much earlier or later, as: half an hour later."}
        if not 1 <= minutes <= 720:
            return {"say": "That can be up to 12 hours."}
        change["shift_minutes"] = minutes if way == "later" else -minutes
        how = f"{_length(minutes)} {way}"
    else:
        return {"say": f"{name} runs {word} at {clock(one['time'])}. Say the new time, or how much earlier or later."}
    # Only a change for that one date gives way; one over more dates stays, and the later one wins.
    before = [
        {"service": "remove_change", "data": {"id": each["id"]}}
        for each in mine
        if each.get("from") == each.get("until")
    ]
    return {
        "before": before,
        "service": "add_change",
        "data": {"change": change},
        "say": f"{name} will run {how} {word}, for that day only.",
        "confirm": f"Run {name} {how} {word}, for that day only?",
    }


def _stay(given: Mapping[str, Any], view: Mapping[str, Any], today: date) -> dict[str, Any]:
    """A Short Stay: home for dates while vacation mode has no end. Asked back first."""
    if not view.get("away_no_end"):
        return {"say": "A short stay is for when vacation mode is on with no end date."}
    span = _span(given, today)
    if span is None or isinstance(span, str):
        return {"say": span or "Say the dates you are home, as in: from Friday until Sunday."}
    first, last = span
    dates = (
        day_words(first, today)
        if first == last
        else f"from {day_words(first, today)} through {day_words(last, today)}"
    )
    data: dict[str, Any] = {"run": "@home", "until": last.isoformat()}
    if first > today:
        data["from"] = first.isoformat()
    return {
        "service": "start_away",
        "data": data,
        "say": f"You are home {dates}. Vacation mode will be back by itself afterwards.",
        "confirm": f"Run the regular schedule {dates}, and then go back to vacation mode?",
    }


def _device(given: Mapping[str, Any], view: Mapping[str, Any]) -> Mapping[str, Any] | dict[str, Any]:
    """The one device meant by the words said, or what to say where it is not one."""
    devices = [one for one in view.get("voice_devices") or () if isinstance(one, Mapping) and one.get("id")]
    wanted = _words(given.get("name"))
    if not wanted:
        return {"say": "Say which device."}

    def said(one: Mapping[str, Any]) -> set[str]:
        return _words(one.get("name"))

    found = (
        [one for one in devices if said(one) == wanted]
        or [one for one in devices if said(one) | _words(one.get("room")) == wanted]
        or [one for one in devices if wanted <= said(one) | _words(one.get("room"))]
    )
    if not found:
        return {"say": "Your home has no device called that."}
    if len(found) > 1:
        names = _listed(
            [str(one.get("name")) + (f" in {one['room']}" if one.get("room") else "") for one in found], 4
        )
        return {"say": f"Say which one: {names}."}
    return found[0]


def _device_stands(given: Mapping[str, Any], view: Mapping[str, Any]) -> dict[str, Any]:
    """How one device stands now, in words."""
    one = _device(given, view)
    if "say" in one:
        return dict(one)
    name, kind = str(one.get("name")), one.get("kind")
    now = one.get("stands") if isinstance(one.get("stands"), Mapping) else {}
    if not now.get("online"):
        return {"say": f"{name} is not answering."}
    if kind in ("light", "switch"):
        level = now.get("brightness")
        dimmed = f", at {level} percent" if now.get("on") and isinstance(level, int) and level < 100 else ""
        return {"say": f"{name} is {'on' if now.get('on') else 'off'}{dimmed}."}
    if kind == "shade":
        if now.get("moving"):
            return {"say": f"{name} is {now['moving']}."}
        place = now.get("position")
        if place in (0, 100):
            return {"say": f"{name} is {'open' if place else 'closed'}."}
        return {"say": f"{name} is {place} percent open."}
    if kind in ("gate", "garage"):
        return {"say": f"{name} is {now.get('moving') or ('open' if now.get('open') else 'closed')}."}
    if kind == "thermostat":
        said = f"{name} is {'off' if now.get('mode') == 'off' else now.get('doing') or 'idle'}"
        if now.get("mode") != "off":
            if isinstance(now.get("target"), (int, float)):
                said += f", set to {now['target']:g}"
            elif isinstance(now.get("low"), (int, float)) and isinstance(now.get("high"), (int, float)):
                said += f", set between {now['low']:g} and {now['high']:g}"
        if isinstance(now.get("temperature"), (int, float)):
            said += f". The room is {now['temperature']:g}"
        return {"say": f"{said}."}
    if kind == "lock":
        return {"say": f"{name} is {'jammed' if now.get('jammed') else 'locked' if now.get('locked') else 'unlocked'}."}
    if kind == "fan":
        speed = now.get("speed")
        at = f", at {speed} percent" if now.get("on") and isinstance(speed, int) and 0 < speed < 100 else ""
        return {"say": f"{name} is {'on' if now.get('on') else 'off'}{at}."}
    if kind == "media":
        if not now.get("on"):
            return {"say": f"{name} is off."}
        volume = f", volume {now['volume']}" if isinstance(now.get("volume"), int) else ""
        return {"say": f"{name} is {now.get('playing') or 'on'}{volume}."}
    if "detected" in now:
        words = {"contact": ("open", "closed"), "motion": ("seeing motion", "clear"), "occupancy": ("occupied", "clear")}
        yes, no = words.get(str(kind), ("on", "off"))
        return {"say": f"{name} is {yes if now['detected'] else no}."}
    if isinstance(now.get("reading"), (int, float)):
        unit = " percent" if kind == "humidity" else " degrees" if kind == "temperature" else ""
        return {"say": f"{name} reads {now['reading']:g}{unit}."}
    return {"say": f"{name} is answering."}


def _device_for(given: Mapping[str, Any], view: Mapping[str, Any]) -> dict[str, Any]:
    """A light or a switch on or off for a while; then it goes back to the schedule by itself."""
    one = _device(given, view)
    if "say" in one:
        return dict(one)
    name = str(one.get("name"))
    if one.get("kind") not in ("light", "switch") or not one.get("room_id"):
        return {"say": f"Only a light or a switch can be set for a while by voice. Open Ryton Home for {name}."}
    to = given.get("to")
    if to not in ("on", "off"):
        return {"say": "Say on or off, as: turn off the den lamp for an hour."}
    data: dict[str, Any] = {"room": one["room_id"], "entity_id": one["id"], "action": {"state": to}}
    until = _time(given.get("until"))
    if until is not None:
        data["until"] = until
        how = f"until {clock(until)}"
    else:
        try:
            minutes = int(given.get("minutes"))
        except (TypeError, ValueError):
            return {"say": "Say for how long, as: for an hour."}
        if not 1 <= minutes <= 1440:
            return {"say": "That can be up to a day."}
        data["minutes"] = minutes
        how = f"for {_length(minutes)}"
    return {
        "service": "set_entity",
        "data": data,
        "say": f"{name} is {to} {how}. Then it goes back to the schedule.",
        "say_failed": f"{name} did not answer.",
    }


DOES = (
    "all_off",
    "cancel_all_off",
    "end_away",
    "away_on",
    "meal",
    "late_seuda",
    "early_shabbos",
    "warmer",
    "room_warmer",
    "candle_lighting",
    "zman",
    "day",
    "away",
    "changes",
    "schedule",
    "climate",
    "outdoor",
    "room_climate",
    "climate_pause",
    "wake_up",
    "history",
    "room_schedule",
    "sunday",
    "hagadol",
    "presets",
    "room_night",
    "party",
    "keep_open",
    "time",
    "stay",
    "device",
    "device_for",
)


def plan(do: Any, given: Mapping[str, Any], view: Mapping[str, Any], rest: Mapping[str, Any]) -> dict[str, Any]:
    """What to do for ``do`` with what was ``given``, from the house's ``view`` and ``rest``."""
    if not view.get("ready"):
        return {"say": NOT_READY}
    try:
        today = date.fromisoformat(str(view.get("today")))
    except ValueError:
        return {"say": NOT_READY}
    if do == "all_off":
        return _all_off(given, view)
    if do == "cancel_all_off":
        return _cancel_all_off(given, view)
    if do == "end_away":
        return _end_away(view)
    if do == "meal":
        return _meal(given, view, today)
    if do == "away_on":
        return _away_on(given, view, today)
    if do == "presets":
        return _presets(given, view)
    if do == "late_seuda":
        return _late_seuda(given, view, today)
    if do == "early_shabbos":
        return _early_shabbos(given, view)
    if do == "warmer":
        return _warmer(given, view)
    if do == "room_warmer":
        return _room_warmer(given, view)
    if do == "candle_lighting":
        return _candle_lighting(view, rest, today)
    if do == "zman":
        return _zman(given, rest, today)
    if do == "day":
        return _day(given, view, today)
    if do == "away":
        return _away(view, today)
    if do == "changes":
        return _changes(view)
    if do == "schedule":
        return _schedule(given, view, today)
    if do == "climate":
        return _climate(view, today)
    if do == "outdoor":
        return _outdoor(view)
    if do == "room_climate":
        return _room_climate(given, view)
    if do == "climate_pause":
        return _climate_pause(given, view)
    if do == "wake_up":
        return _wake_up(given, view)
    if do == "history":
        return _history(view, today)
    if do == "room_schedule":
        return _room_schedule(given, view, today)
    if do == "room_night":
        return _room_night(given, view)
    if do == "party":
        return _party(given, view, today)
    if do == "keep_open":
        return _keep_open(given, view)
    if do == "time":
        return _automation_time(given, view, today)
    if do == "stay":
        return _stay(given, view, today)
    if do == "device":
        return _device_stands(given, view)
    if do == "device_for":
        return _device_for(given, view)
    if do == "sunday":
        return _sunday(given, view, today)
    if do == "hagadol":
        return _hagadol(given, view)
    return {"say": NOT_UNDERSTOOD}


def said_after(planned: Mapping[str, Any], answer: Any) -> str:
    """The words once the service has run: ``say_none`` where it found nothing to end."""
    if isinstance(answer, Mapping) and answer.get("ok") is False and planned.get("say_failed"):
        return str(planned["say_failed"])
    nothing = isinstance(answer, Mapping) and (
        answer.get("ended") in (0, False) or answer.get("removed") is False
    )
    return str(planned["say_none"] if nothing and planned.get("say_none") else planned["say"])


def choices(view: Mapping[str, Any], today: date | None = None) -> dict[str, Any]:
    """What a phone needs to offer by name: the rooms and the coming meals."""
    try:
        today = today or date.fromisoformat(str(view.get("today")))
    except ValueError:
        return {"rooms": [], "meals": []}
    return {
        "rooms": [
            {"id": room["id"], "name": room.get("name") or room["id"]}
            for room in view.get("rooms") or ()
            if isinstance(room, Mapping) and room.get("id")
        ],
        "presets": [
            {"id": preset["id"], "name": preset.get("name") or preset["id"]}
            for preset in view.get("presets") or ()
            if isinstance(preset, Mapping) and preset.get("id")
        ],
        "meals": [
            {
                "date": meal.get("date"),
                "meal": meal.get("meal"),
                "name": meal.get("name"),
                "day": day_words(meal.get("date"), today),
                "out": bool(meal.get("out")),
            }
            for meal in view.get("meals") or ()
            if isinstance(meal, Mapping)
        ],
    }


__all__ = ["DOES", "REFUSED", "choices", "clock", "day_words", "plan", "said_after"]

