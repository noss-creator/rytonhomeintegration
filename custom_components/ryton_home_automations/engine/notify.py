"""The app's notifications: which there are, each phone's settings, and what is sent.

The house sends them (APP_PLAN.md, "Notifications"). What a reminder says and
when is worked out here, in the house, and nowhere else (rule 3); its moment
is fixed with the day's list (rule 8). The settings are kept for each phone,
not for the house: each notification can be switched off, and each has its
own settings, which start at the values below. Every one starts switched
off: a phone gets only the ones its owner turned on.

Built in integration 0.54.0: the Shabbos summary on Thursday night, the
candle lighting reminder, a special day tomorrow, vacation mode starting
tomorrow, a temporary change ending tomorrow, the problems, and the two from
the installer. Added in 0.55.0: the Yom Tov summary, a meal away or a party
tonight, early Shabbos this week, the Shabbos before Pesach to choose,
Selichos starting, a legal holiday tomorrow, vacation mode ended or on with
Shabbos coming, a change that ended, a climate device left suspended, and a
gate or door that did not close. A repeat of the Shabbos summary
and a room below the away temperature came with 0.56.0. The oven's
times (``settings.oven``, "The oven is" in the form) are in both summaries.

Runs without Home Assistant.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .alongside import is_selichos_morning
from .away import _is_yom_tov, is_holy
from .calendar_source import CalendarSource
from .day_list import DayList, resolve_schedule_day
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
    kind: str  # "time", "minutes", "days" or "switch"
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


def _at(clock: str) -> Field:
    return Field("at", "At", "time", clock)


CATALOGUE: tuple[Kind, ...] = (
    Kind(
        "shabbos_summary",
        "before",
        "Shabbos summary",
        "On Thursday night: candle lighting, whether Shabbos is early, the meals marked away and the oven's times. It can be sent a second time on Thursday.",
        (
            _AT_NIGHT,
            Field("repeat", "Send it a second time", "switch", False),
            Field("again", "The second time at", "time", "22:00"),
        ),
    ),
    Kind(
        "candle_lighting",
        "before",
        "Candle lighting",
        "So many minutes before Shabbos or Yom Tov comes in.",
        (Field("minutes", "Minutes before", "minutes", 40, 5, 180),),
    ),
    Kind(
        "yom_tov_summary",
        "before",
        "Yom Tov summary",
        "Two nights before Yom Tov: candle lighting on Erev Yom Tov, and the meals marked away.",
        (_AT_NIGHT,),
    ),
    Kind(
        "tonight",
        "before",
        "Tonight's plans",
        "On a day you are marked away for the night meal, or a night party is set for tonight.",
        (_at("15:00"),),
    ),
    Kind(
        "early_shabbos",
        "before",
        "Early Shabbos",
        "On Thursday night of a week Shabbos starts early.",
        (_AT_NIGHT,),
    ),
    Kind(
        "hagadol_choice",
        "before",
        "Shabbos before Pesach",
        "On the Thursday before it: whether that Shabbos runs like Shabbos Hagadol is yours to choose.",
        (_AT_NIGHT,),
    ),
    Kind(
        "selichos_tomorrow",
        "before",
        "Selichos start",
        "The night before the first Selichos morning: Morning will be earlier.",
        (_AT_NIGHT,),
    ),
    Kind(
        "holiday_tomorrow",
        "before",
        "Legal holiday",
        "The night before a legal holiday that runs the Sunday schedule.",
        (_AT_NIGHT,),
    ),
    Kind(
        "special_tomorrow",
        "before",
        "Special day tomorrow",
        "The night before a day that runs a schedule of its own and not a plain weekday's, as Erev Pesach, a fast day, Purim or Chanukah: a heads-up that tomorrow the home runs differently.",
        (_AT_NIGHT,),
    ),
    Kind(
        "away_tomorrow",
        "changes",
        "Vacation starts tomorrow",
        "The night before a planned vacation starts.",
        (_AT_NIGHT,),
    ),
    Kind(
        "change_ending",
        "changes",
        "Change ends tomorrow",
        "The night before the last day of a changed time or a room's scheduling switch.",
        (_AT_NIGHT,),
    ),
    Kind(
        "away_ended",
        "changes",
        "Vacation ended",
        "When vacation mode ends by itself and the home goes back to its schedule.",
    ),
    Kind(
        "away_shabbos",
        "changes",
        "Vacation before Shabbos",
        "On Erev Shabbos or Erev Yom Tov, where vacation mode will still be on at candle lighting.",
        (_at("12:00"),),
    ),
    Kind(
        "change_ended",
        "changes",
        "Change ended",
        "The morning after the last day of a changed time or a room's scheduling switch.",
        (_at("08:00"),),
    ),
    Kind(
        "climate_suspended",
        "changes",
        "Climate still paused",
        "After a device has been left suspended for so many days.",
        (_at("09:00"), Field("days", "Days", "days", 3, 1, 30)),
    ),
    Kind(
        "automation_failed",
        "problems",
        "Automation problem",
        "Something an automation set did not take, after the house's three tries.",
        as_it_happens=True,
    ),
    Kind(
        "list_not_fixed",
        "problems",
        "Day not scheduled",
        "The day's list could not be fixed, as where a time is missing in the schedule: that day runs nothing.",
        as_it_happens=True,
    ),
    Kind(
        "zmanim_unread",
        "problems",
        "Zmanim not read",
        "The house could not read the Jewish calendar, so nothing is scheduled.",
        as_it_happens=True,
    ),
    Kind(
        "thermostat_refused",
        "problems",
        "Thermostat problem",
        "A climate device did not go to what the house set it to.",
        as_it_happens=True,
    ),
    Kind(
        "cover_not_closed",
        "problems",
        "Gate left open",
        "A gate or garage door set to close after opening was still open afterwards.",
        as_it_happens=True,
    ),
    Kind(
        "away_cold",
        "problems",
        "Room too cold",
        "While away or not in use, a room dropped under the temperature set to keep it from freezing.",
        as_it_happens=True,
    ),
    Kind(
        "other_problem",
        "problems",
        "Other problems",
        "Anything else the house reports as a problem.",
        as_it_happens=True,
    ),
    Kind(
        "schedule_published",
        "installer",
        "New schedule",
        "Your installer published a new schedule for this home.",
        as_it_happens=True,
    ),
    Kind(
        "integration_updated",
        "installer",
        "Home updated",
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
        # Each starts off: the client turns on the ones they want (Nosson, 15 December 2026).
        item: dict[str, Any] = {"on": given.get("on") is True}
        for field in kind.fields:
            value = given.get(field.key)
            if field.kind == "time":
                item[field.key] = value if _clock(value) is not None else field.default
            elif field.kind == "switch":
                item[field.key] = value if isinstance(value, bool) else field.default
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
    coming: Iterable[DayList] = (),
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
    coming = list(coming)

    def oven(first: date) -> str:
        """The oven's times from ``first`` to the end of that run of Shabbos and Yom Tov."""
        last = first
        while is_holy(schedule, last + timedelta(days=1), source):
            last += timedelta(days=1)
        lines = oven_lines(house.get("oven"), [one for one in coming if first <= one.date <= last], tz)
        return f" Oven: {'; '.join(lines)}." if lines else ""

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
            words = " ".join(lines) + oven(tomorrow)
            found.append(Reminder("shabbos_summary", moment, "This Shabbos", words))
            # A second time on Thursday, where the phone asks for it.
            again = _clock(kept["shabbos_summary"].get("again"))
            if kept["shabbos_summary"].get("repeat") is True and again is not None:
                second = datetime.combine(today, again, tz)
                if second != moment:
                    found.append(Reminder("shabbos_summary_again", second, "This Shabbos", words))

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

    after = tomorrow + timedelta(days=1)

    def meals_away(*days: date) -> str:
        away = [
            _MEALS.get(str(change.get("meal")), str(change.get("meal")))
            for change in changes
            if change.get("kind") == "meal_out" and change.get("from") in [day.isoformat() for day in days]
        ]
        return f"Away for: {', '.join(away)}." if away else "All meals are at home."

    # Two nights before Yom Tov: the coming Yom Tov. On a Thursday the Shabbos summary says it.
    moment = at("yom_tov_summary")
    if (
        on("yom_tov_summary")
        and moment is not None
        and today.weekday() != THU
        and not is_holy(schedule, tomorrow, source)
        and _is_yom_tov(schedule, after, source)
    ):
        candle = source.zman(tomorrow, "candle_lighting")
        try:
            name = day_name(resolve_schedule_day(schedule, after, source).day_id, house)
        except Exception:  # noqa: BLE001 - the name is not worth losing the reminder for
            name = "Yom Tov"
        if candle is not None:
            found.append(
                Reminder(
                    "yom_tov_summary",
                    moment,
                    f"{name} is coming",
                    f"Candle lighting tomorrow is at {says(candle)}. {meals_away(tomorrow, after)}{oven(tomorrow)}",
                )
            )

    # A meal marked away, or a night party, tonight.
    moment = at("tonight")
    if on("tonight") and moment is not None:
        lines = []
        if any(
            change.get("kind") == "meal_out" and change.get("meal") == "night" and change.get("from") == today.isoformat()
            for change in changes
        ):
            lines.append("You are marked away for tonight's meal.")
        for change in changes:
            if (
                change.get("kind") == "simcha"
                and str(change.get("from")) <= today.isoformat() <= str(change.get("until"))
            ):
                clock = _clock(change.get("at"))
                until = f" until {says(datetime.combine(today, clock, tz))}" if clock is not None else ""
                lines.append(f"A night party is set for tonight{until}.")
                break
        if lines:
            found.append(Reminder("tonight", moment, "Tonight", " ".join(lines)))

    # Thursday night of a week Shabbos starts early.
    moment = at("early_shabbos")
    if on("early_shabbos") and moment is not None and today.weekday() == THU and tomorrow_list is not None:
        candle = source.zman(tomorrow, "candle_lighting")
        start = tomorrow_list.shabbos_start
        if candle is not None and start is not None and start < candle:
            found.append(
                Reminder(
                    "early_shabbos",
                    moment,
                    "Early Shabbos this week",
                    f"Shabbos starts at {says(start)} tomorrow. Candle lighting is at {says(candle)}.",
                )
            )

    # The Thursday before the Shabbos before Shabbos Hagadol, where it is the client's to choose.
    moment = at("hagadol_choice")
    if on("hagadol_choice") and moment is not None and today.weekday() == THU:
        try:
            can = bool(getattr(resolve_schedule_day(schedule, after, source), "can_be_hagadol", False))
        except Exception:  # noqa: BLE001 - where it cannot be told, nothing is said
            can = False
        chosen = any(
            change.get("kind") == "day_as"
            and change.get("day") == "shabbos_hagadol"
            and change.get("until") == after.isoformat()
            for change in changes
        )
        if can and not chosen:
            found.append(
                Reminder(
                    "hagadol_choice",
                    moment,
                    "Shabbos before Pesach",
                    "Choose by Friday whether this Shabbos runs like Shabbos Hagadol. It is in the app, under Shabbos before Pesach.",
                )
            )

    # The night before the first Selichos morning: none in the week before it.
    moment = at("selichos_tomorrow")
    selichos = house.get("selichos") if isinstance(house.get("selichos"), Mapping) else None
    if on("selichos_tomorrow") and moment is not None and selichos and selichos.get("rooms"):
        try:
            starts = is_selichos_morning(source, tomorrow, selichos) and not any(
                is_selichos_morning(source, today - timedelta(days=back), selichos) for back in range(7)
            )
        except Exception:  # noqa: BLE001
            starts = False
        if starts:
            found.append(
                Reminder(
                    "selichos_tomorrow",
                    moment,
                    "Selichos start tomorrow",
                    "From tomorrow, Morning will be earlier in the rooms set for Selichos.",
                )
            )

    # A legal holiday tomorrow runs the Sunday schedule.
    moment = at("holiday_tomorrow")
    if on("holiday_tomorrow") and moment is not None and tomorrow_list is not None:
        if getattr(tomorrow_list.day, "as_sunday", None) == "holiday":
            morning = bool(getattr(tomorrow_list.day, "sunday_morning", False))
            found.append(
                Reminder(
                    "holiday_tomorrow",
                    moment,
                    "A legal holiday tomorrow",
                    "Tomorrow's Morning will be Sunday's." if morning else "Tomorrow will run the Sunday schedule.",
                )
            )

    # Vacation mode: still on when Shabbos or Yom Tov comes in, and ending by itself today.
    aways = []
    for change in changes:
        if change.get("kind") != "away" or change.get("run") == "@home":
            continue
        try:
            begins = datetime.fromisoformat(str(change.get("starts_at")))
            ends = datetime.fromisoformat(str(change.get("ends_at")))
        except ValueError:
            continue
        aways.append((begins, ends, bool(change.get("no_end"))))
    moment = at("away_shabbos")
    if (
        on("away_shabbos")
        and moment is not None
        and not is_holy(schedule, today, source)
        and is_holy(schedule, tomorrow, source)
    ):
        candle = source.zman(today, "candle_lighting")
        if candle is not None and any(begins <= candle < ends for begins, ends, _ in aways):
            what = "Shabbos" if tomorrow.weekday() == 5 else "Yom Tov"
            found.append(
                Reminder(
                    "away_shabbos",
                    moment,
                    f"Vacation mode is on, and {what} is coming",
                    f"Vacation mode will still be on at candle lighting, {says(candle)}. If you are home, end it in the app before then.",
                )
            )
    if on("away_ended"):
        for _begins, ends, no_end in aways:
            # One that still covers the moment after it is not the end of being away.
            if no_end or ends.astimezone(tz).date() != today:
                continue
            if any(begins <= ends < other for begins, other, _ in aways if other != ends):
                continue
            found.append(
                Reminder(
                    "away_ended",
                    ends,
                    "Vacation mode has ended",
                    "The home is back on its regular schedule.",
                )
            )
            break

    # A changed time, or a room's scheduling switch, had its last day yesterday.
    moment = at("change_ended")
    if on("change_ended") and moment is not None:
        yesterday = (today - timedelta(days=1)).isoformat()
        ended = [
            change
            for change in changes
            if change.get("kind") in ("time", "room_switch")
            and change.get("until") == yesterday
            and change.get("from") != change.get("until")
        ]
        if ended:
            found.append(
                Reminder(
                    "change_ended",
                    moment,
                    "A change has ended",
                    f"{len(ended)} temporary {'change' if len(ended) == 1 else 'changes'} ended yesterday. The schedule is back to usual.",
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


_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Shabbos", "Sunday")


def oven_lines(ovens: Any, lists: Iterable[DayList], tz: ZoneInfo, most: int = 8) -> list[str]:
    """When the ovens named in the house settings are set to go on and off, read off the days' lists.

    Each is "Friday 4:00 PM on" or what the automation's own setting says. Only
    what an automation sets on the oven itself is read: a scene made in Home
    Assistant is not.
    """
    named = [entity for entity in ovens if isinstance(entity, str)] if isinstance(ovens, list) else []
    if not named:
        return []
    lines: list[str] = []
    for day_list in sorted(lists, key=lambda one: one.date):
        for automation in sorted(day_list.automations, key=lambda one: one.time):
            for room in automation.rooms.values():
                entities = room.get("entities") if isinstance(room, Mapping) else None
                if not isinstance(entities, Mapping):
                    continue
                for entity in named:
                    action = entities.get(entity)
                    if not isinstance(action, Mapping):
                        continue
                    said = [str(one.get("says")) for one in action.get("set") or () if isinstance(one, Mapping) and one.get("says")]
                    words = ", ".join(said) if said else str(action.get("state") or "")
                    if not words:
                        continue
                    moment = automation.time.astimezone(tz)
                    lines.append(f"{_DAYS[moment.weekday()]} {says(moment)} {words}")
    return lines[:most]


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
    if "did not close" in message or "Could not close" in message:
        return "cover_not_closed"
    if "below the away temperature" in message:
        return "away_cold"
    if "still failing after" in message or "could not run" in message:
        return "automation_failed"
    return "other_problem"
