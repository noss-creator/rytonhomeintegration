"""The app's notifications: which there are, each phone's settings, and what is sent.

The house sends them (APP_PLAN.md, "Notifications"). What a reminder says and
when is worked out here, in the house, and nowhere else (rule 3); its moment
is fixed with the day's list (rule 8). The settings are kept for each phone,
not for the house: each notification can be switched off, and each has its
own settings, which start at the values below.

Built so far (integration 0.54.0): the Shabbos summary on Thursday night, the
candle lighting reminder, a special day tomorrow, vacation mode starting
tomorrow, a temporary change ending tomorrow, the problems, and the two from
the installer. The rest of the plan's list is not built yet.

Runs without Home Assistant.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .away import is_holy
from .calendar_source import CalendarSource
from .day_list import DayList
from .describe import day_name

# Thursday, as Python counts the days of the week.
THU = 3
# The days that are no news: a reminder about tomorrow is for any other day.
_PLAIN = frozenset({"weekday", "sunday", "friday", "shabbos"})

# The groups the app lists them under, in order.
GROUPS = (
    ("before", "Before Shabbos and Yom Tov"),
    ("changes", "Changes in place"),
    ("problems", "Problems"),
    ("installer", "From your installer"),
)


@dataclass(frozen=True)
class Field:
    """One setting of a notification: a clock time, or a number of minutes."""

    key: str
    label: str
    kind: str  # "time" or "minutes"
    default: Any
    low: int | None = None
    high: int | None = None


@dataclass(frozen=True)
class Kind:
    """One notification the house can send."""

    id: str
    group: str
    title: str
    about: str
    fields: tuple[Field, ...] = ()
    # Sent when something happens, not at a time fixed in advance.
    as_it_happens: bool = False


_AT_NIGHT = Field("at", "At", "time", "20:00")

CATALOGUE: tuple[Kind, ...] = (
    Kind(
        "shabbos_summary",
        "before",
        "The coming Shabbos",
        "On Thursday night: candle lighting, whether Shabbos is early, and the meals marked away.",
        (_AT_NIGHT,),
    ),
    Kind(
        "candle_lighting",
        "before",
        "Candle lighting is coming",
        "So many minutes before Shabbos or Yom Tov comes in.",
        (Field("minutes", "Minutes before", "minutes", 40, 5, 180),),
    ),
    Kind(
        "special_tomorrow",
        "before",
        "Tomorrow is a special day",
        "The night before a day with a schedule of its own, as Erev Pesach, a fast or Purim.",
        (_AT_NIGHT,),
    ),
    Kind(
        "away_tomorrow",
        "changes",
        "Vacation mode starts tomorrow",
        "The night before a planned vacation starts.",
        (_AT_NIGHT,),
    ),
    Kind(
        "change_ending",
        "changes",
        "A change ends tomorrow",
        "The night before the last day of a changed time or a room's scheduling switch.",
        (_AT_NIGHT,),
    ),
    Kind(
        "automation_failed",
        "problems",
        "An automation did not reach its state",
        "Something an automation set did not take, after the house's three tries.",
        as_it_happens=True,
    ),
    Kind(
        "list_not_fixed",
        "problems",
        "A day could not be scheduled",
        "The day's list could not be fixed, as where a time is missing in the schedule: that day runs nothing.",
        as_it_happens=True,
    ),
    Kind(
        "zmanim_unread",
        "problems",
        "The zmanim could not be read",
        "The house could not read the Jewish calendar, so nothing is scheduled.",
        as_it_happens=True,
    ),
    Kind(
        "thermostat_refused",
        "problems",
        "A thermostat did not take what was sent",
        "A climate device did not go to what the house set it to.",
        as_it_happens=True,
    ),
    Kind(
        "other_problem",
        "problems",
        "Any other problem",
        "Anything else the house reports as a problem.",
        as_it_happens=True,
    ),
    Kind(
        "schedule_published",
        "installer",
        "A new schedule was published",
        "Your installer published a new schedule for this home.",
        as_it_happens=True,
    ),
    Kind(
        "integration_updated",
        "installer",
        "The home was updated",
        "Ryton Home in this home was updated to a new version.",
        as_it_happens=True,
    ),
)
KINDS = {kind.id: kind for kind in CATALOGUE}


def _clock(text: Any) -> time | None:
    """A clock time written "20:00", or None where it is not one."""
    if not isinstance(text, str) or len(text) != 5 or text[2] != ":":
        return None
    try:
        return time(int(text[:2]), int(text[3:]))
    except ValueError:
        return None


def clean(raw: Any) -> dict[str, Any]:
    """A phone's settings as they are kept: what is not there, or not right, starts as set here.

    ``hold`` keeps notifications until after Shabbos and Yom Tov. Each
    notification has ``on`` and its own settings.
    """
    sent = raw if isinstance(raw, Mapping) else {}
    items_sent = sent.get("items") if isinstance(sent.get("items"), Mapping) else {}
    items: dict[str, dict[str, Any]] = {}
    for kind in CATALOGUE:
        given = items_sent.get(kind.id) if isinstance(items_sent.get(kind.id), Mapping) else {}
        item: dict[str, Any] = {"on": given.get("on") is not False}
        for field in kind.fields:
            value = given.get(field.key)
            if field.kind == "time":
                item[field.key] = value if _clock(value) is not None else field.default
            else:
                right = (
                    isinstance(value, int)
                    and not isinstance(value, bool)
                    and (field.low is None or value >= field.low)
                    and (field.high is None or value <= field.high)
                )
                item[field.key] = value if right else field.default
        items[kind.id] = item
    return {"hold": sent.get("hold") is not False, "items": items}


def described(raw: Any) -> dict[str, Any]:
    """The notifications with a phone's settings, for the app to draw: it builds none in."""
    kept = clean(raw)
    return {
        "hold": kept["hold"],
        "groups": [
            {
                "id": group,
                "title": title,
                "items": [
                    {
                        "id": kind.id,
                        "title": kind.title,
                        "about": kind.about,
                        "on": kept["items"][kind.id]["on"],
                        "fields": [
                            {
                                "key": field.key,
                                "label": field.label,
                                "kind": field.kind,
                                "value": kept["items"][kind.id][field.key],
                                **({"low": field.low} if field.low is not None else {}),
                                **({"high": field.high} if field.high is not None else {}),
                            }
                            for field in kind.fields
                        ],
                    }
                    for kind in CATALOGUE
                    if kind.group == group
                ],
            }
            for group, title in GROUPS
        ],
    }


@dataclass(frozen=True)
class Reminder:
    """One notification fixed for a moment: which it is, when, and what it says."""

    id: str
    at: datetime
    title: str
    body: str


def says(moment: datetime) -> str:
    """A moment's clock time as the app shows it: "4:10 PM"."""
    hour = moment.hour % 12 or 12
    return f"{hour}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'}"


_MEALS = {"night": "Friday night", "day": "Shabbos day", "shalosh_seudos": "shalosh seudos"}


def reminders(
    settings: Any,
    *,
    schedule: Mapping[str, Any],
    today: date,
    source: CalendarSource,
    tz: ZoneInfo,
    today_list: DayList | None,
    tomorrow_list: DayList | None,
    changes: Iterable[Mapping[str, Any]] = (),
) -> list[Reminder]:
    """The reminders of one phone for the schedule's ``today``, in the order they come.

    Each is fixed for its moment from what the day's lists and the calendar
    already say. A moment that cannot be worked out, as where a zman is
    missing, gives no reminder: it never stops the others.
    """
    kept = clean(settings)["items"]
    tomorrow = today + timedelta(days=1)
    house = schedule.get("settings") if isinstance(schedule.get("settings"), Mapping) else {}
    changes = [change for change in changes if isinstance(change, Mapping)]
    found: list[Reminder] = []

    def at(kind: str) -> datetime | None:
        clock = _clock(kept[kind].get("at"))
        return datetime.combine(today, clock, tz) if clock is not None else None

    def on(kind: str) -> bool:
        return bool(kept[kind]["on"])

    # Candle lighting is coming: before Shabbos comes in this week, or Yom Tov.
    if on("candle_lighting") and not is_holy(schedule, today, source) and is_holy(schedule, tomorrow, source):
        candle = source.zman(today, "candle_lighting")
        start = (today_list.shabbos_start if today_list is not None else None) or candle
        if start is not None:
            early = candle is not None and start < candle
            what = "Shabbos" if tomorrow.weekday() == 5 else "Yom Tov"
            found.append(
                Reminder(
                    "candle_lighting",
                    start - timedelta(minutes=int(kept["candle_lighting"]["minutes"])),
                    f"{what} comes in at {says(start)}",
                    f"Early {what} this week: it starts at {says(start)}. Candle lighting is at {says(candle)}."
                    if early and candle is not None
                    else f"Candle lighting is at {says(start)}.",
                )
            )

    # Thursday night: the coming Shabbos.
    moment = at("shabbos_summary")
    if on("shabbos_summary") and moment is not None and today.weekday() == THU:
        candle = source.zman(tomorrow, "candle_lighting")
        if candle is not None:
            start = tomorrow_list.shabbos_start if tomorrow_list is not None else None
            lines = [
                f"Early Shabbos: it starts at {says(start)}. Candle lighting is at {says(candle)}."
                if start is not None and start < candle
                else f"Candle lighting is at {says(candle)}."
            ]
            shabbos = tomorrow + timedelta(days=1)
            away = [
                _MEALS.get(str(change.get("meal")), str(change.get("meal")))
                for change in changes
                if change.get("kind") == "meal_out"
                and change.get("from") in (tomorrow.isoformat(), shabbos.isoformat())
            ]
            lines.append(f"Away for: {', '.join(away)}." if away else "All meals are at home.")
            found.append(Reminder("shabbos_summary", moment, "This Shabbos", " ".join(lines)))

    # Tomorrow is a day with a schedule of its own.
    moment = at("special_tomorrow")
    if on("special_tomorrow") and moment is not None and tomorrow_list is not None:
        day_id = tomorrow_list.day.day_id
        if day_id not in _PLAIN and not day_id.startswith("added_"):
            name = day_name(day_id, house)
            found.append(
                Reminder(
                    "special_tomorrow",
                    moment,
                    f"Tomorrow is {name}",
                    f"The schedule for {name} will run tomorrow.",
                )
            )

    # Vacation mode starts tomorrow.
    moment = at("away_tomorrow")
    if on("away_tomorrow") and moment is not None:
        if any(change.get("kind") == "away" and change.get("from") == tomorrow.isoformat() for change in changes):
            found.append(
                Reminder(
                    "away_tomorrow",
                    moment,
                    "Vacation mode starts tomorrow",
                    "The planned vacation will start tomorrow. It can be changed or cancelled in the app.",
                )
            )

    # A changed time, or a room's scheduling switch, has its last day tomorrow.
    moment = at("change_ending")
    if on("change_ending") and moment is not None:
        ending = [
            change
            for change in changes
            if change.get("kind") in ("time", "room_switch")
            and change.get("until") == tomorrow.isoformat()
            and change.get("from") != change.get("until")
        ]
        if ending:
            times = sum(1 for change in ending if change.get("kind") == "time")
            rooms = len(ending) - times
            parts = [
                *([f"{times} changed {'time' if times == 1 else 'times'}"] if times else []),
                *([f"{rooms} room scheduling {'switch' if rooms == 1 else 'switches'}"] if rooms else []),
            ]
            found.append(
                Reminder(
                    "change_ending",
                    moment,
                    "A change ends tomorrow",
                    f"Tomorrow is the last day of {' and '.join(parts)}. After it the schedule goes back to usual.",
                )
            )

    return sorted(found, key=lambda reminder: reminder.at)


def held_until(
    now: datetime, schedule: Mapping[str, Any], source: CalendarSource
) -> datetime | None:
    """Until when a notification is kept back, where it is Shabbos or Yom Tov now; None where it is not.

    It is kept from when candle lighting comes until havdalah on the last
    day of that unbroken run of Shabbos and Yom Tov. Where a zman cannot be
    read it is not kept back: it is sent, and not lost.
    """
    today = now.date()
    if is_holy(schedule, today, source):
        last = today
    elif is_holy(schedule, today + timedelta(days=1), source):
        candle = source.zman(today, "candle_lighting")
        if candle is None or now < candle:
            return None
        last = today + timedelta(days=1)
    else:
        return None
    while is_holy(schedule, last + timedelta(days=1), source):
        last += timedelta(days=1)
    havdalah = source.zman(last, "havdalah")
    return havdalah if havdalah is not None and now < havdalah else None


def problem_kind(message: str) -> str:
    """Which notification a problem the house reports belongs to, by what it says."""
    if "could not be read" in message and "Jewish Calendar" in message:
        return "zmanim_unread"
    if message.startswith("The list for "):
        return "list_not_fixed"
    if "did not take what was sent" in message:
        return "thermostat_refused"
    if "still failing after" in message or "could not run" in message:
        return "automation_failed"
    return "other_problem"
