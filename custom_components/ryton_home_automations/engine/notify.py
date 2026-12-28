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
the installer. Added in 0.55.0: the Yom Tov summary (since 0.57.0 one notification with the Shabbos summary), a meal away or a party
tonight, early Shabbos this week, the Shabbos before Shabbos Hagadol to choose,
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
    kind: str  # "time", "minutes", "days", "switch" or "choice"
    default: Any
    low: int | None = None
    high: int | None = None
    # Words that follow the field, so that it reads as a sentence: "Warn me [40] minutes before…".
    after: str | None = None
    # How much each press of an arrow changes a number.
    step: int | None = None
    # The key of a switch of the same notification: the field is asked for only while it is on.
    needs: str | None = None
    # For a choice: each value with its words.
    options: tuple[tuple[str, str], ...] = ()
    # For a choice: what choosing a value sets other fields to, where they still stand as the
    # value chosen before set them. The app applies it; the house keeps whatever it is sent.
    sets: Any = None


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
    # The clock time of one the client does not choose a time for.
    fixed: str | None = None
    # More about it, for the "i" beside it in the app.
    tip: str | None = None


_AT_NIGHT = Field("at", "At", "time", "20:00")


def _at(clock: str) -> Field:
    return Field("at", "At", "time", clock)


_SUMMARY_DAYS = (("wed", "Wednesday"), ("thu", "Thursday"), ("fri", "Friday"))


def _DAY_SETS(key: str, usual: str) -> dict[str, dict[str, Any]]:  # noqa: N802
    """The time each day starts at: Friday at noon, so that it comes before Shabbos does."""
    return {"wed": {key: usual}, "thu": {key: usual}, "fri": {key: "12:00"}}


CATALOGUE: tuple[Kind, ...] = (
    Kind(
        "shabbos_summary",
        "before",
        "Shabbos and Yom Tov summary",
        "A notification informing you about the coming Shabbos or Yom Tov: candle lighting or the early Shabbos time, meals marked away and the oven schedule.",
        (
            Field("day", "Sent on", "choice", "thu", options=_SUMMARY_DAYS, sets=_DAY_SETS("at", "20:00")),
            _AT_NIGHT,
            Field("repeat", "Send it a second time", "switch", False),
            Field(
                "again_day",
                "The second time on",
                "choice",
                "thu",
                needs="repeat",
                options=_SUMMARY_DAYS,
                sets=_DAY_SETS("again", "22:00"),
            ),
            Field("again", "The second time at", "time", "22:00", needs="repeat"),
        ),
        tip="Before Yom Tov, it is sent the same number of days ahead: Wednesday is two days before Erev Yom Tov, Thursday the day before, and Friday is Erev Yom Tov itself. On Friday or Erev Yom Tov, choose a time before candle lighting. A later time will not be sent.",
    ),
    Kind(
        "candle_lighting",
        "before",
        "Candle Lighting warning",
        "A notification informing you that candle lighting is approaching.",
        (Field("minutes", "Warn me", "minutes", 40, 5, 180, after="minutes before candle lighting", step=5),),
        tip="On an early Shabbos week, it is sent that many minutes before the early Shabbos time.",
    ),
    Kind(
        "tonight",
        "before",
        "Tonight's plans",
        "A notification informing you that a night party is set for tonight.",
        (_at("15:00"),),
    ),
    Kind(
        "hagadol_choice",
        "before",
        "Shabbos before Shabbos Hagadol",
        "A notification informing you, on the Thursday before, that you can choose to run that Shabbos like Shabbos Hagadol (eating in a different room).",
        (_AT_NIGHT,),
    ),
    Kind(
        "selichos_tomorrow",
        "before",
        "Selichos start",
        "A notification informing you that Selichos start tomorrow and Morning will be earlier. Sent at 8:00 PM the night before.",
        fixed="20:00",
    ),
    Kind(
        "holiday_tomorrow",
        "before",
        "Legal holiday",
        "A notification informing you that tomorrow is a legal holiday and will run the Sunday schedule. Sent at 8:00 PM the night before.",
        fixed="20:00",
    ),
    Kind(
        "away_tomorrow",
        "changes",
        "Vacation starts tomorrow",
        "A notification informing you that a planned vacation will start tomorrow. Sent at 8:00 PM the night before.",
        fixed="20:00",
    ),
    Kind(
        "change_ending",
        "changes",
        "Change ends tomorrow",
        "A notification informing you that a schedule change will end tomorrow. Sent at 8:00 PM the night before its last day.",
        fixed="20:00",
    ),
    Kind(
        "away_ended",
        "changes",
        "Vacation ended",
        "A notification informing you that vacation mode ended and your home is back on its schedule.",
    ),
    Kind(
        "away_shabbos",
        "changes",
        "Vacation before Shabbos",
        "A notification informing you, on Erev Shabbos or Erev Yom Tov, that vacation mode is still on, in case you are home and forgot to end it.",
        (_at("12:00"),),
    ),
    Kind(
        "change_ended",
        "changes",
        "Change ended",
        "A notification informing you that a schedule change has ended. Sent at 8:00 AM the morning after its last day.",
        fixed="08:00",
    ),
    Kind(
        "climate_suspended",
        "changes",
        "Climate still paused",
        "A notification informing you that a climate device has been paused for the number of days you choose. Sent at 9:00 AM.",
        (Field("days", "Warn me after", "days", 3, 1, 30, after="days"),),
        fixed="09:00",
    ),
    Kind(
        "automation_failed",
        "problems",
        "Automation problem",
        "A notification informing you that a device did not respond to an automation after three tries.",
        as_it_happens=True,
    ),
    Kind(
        "list_not_fixed",
        "problems",
        "Day not scheduled",
        "A notification informing you that a day could not be scheduled, for example because a time is missing, and that nothing will run that day.",
        as_it_happens=True,
    ),
    Kind(
        "thermostat_refused",
        "problems",
        "Thermostat problem",
        "A notification informing you that a climate device did not respond to its setting.",
        as_it_happens=True,
    ),
    Kind(
        "cover_not_closed",
        "problems",
        "Gate didn't close",
        "A notification informing you that a gate or garage door set to close after opening did not close.",
        as_it_happens=True,
    ),
    Kind(
        "away_cold",
        "problems",
        "Room too cold",
        "A notification informing you that a room dropped below its minimum temperature while in vacation mode or not in use.",
        as_it_happens=True,
    ),
    Kind(
        "other_problem",
        "problems",
        "Other problems",
        "A notification informing you about any other problem your home reports.",
        as_it_happens=True,
    ),
    Kind(
        "schedule_published",
        "installer",
        "New schedule",
        "A notification informing you that your installer published a new schedule for your home.",
        as_it_happens=True,
    ),
    Kind(
        "integration_updated",
        "installer",
        "Home updated",
        "A notification informing you that your Ryton Home hub was updated to a new version.",
        as_it_happens=True,
    ),
)
KINDS = {kind.id: kind for kind in CATALOGUE}


# What each notification looks like, for the app's Test button: made-up times and names in
# the words the real one uses (Nosson, 16 December 2026).
_SAMPLES: dict[str, tuple[str, str]] = {
    "shabbos_summary": (
        "This Shabbos",
        "Candle lighting 4:23 PM. Away: Friday night. Oven: Fri 3:30 PM on; Shabbos 1:00 PM off.",
    ),
    "candle_lighting": ("Shabbos comes in at 4:23 PM", "Candle lighting is at 4:23 PM."),
    "tonight": ("Tonight", "A night party is set for tonight until 1:00 AM."),
    "hagadol_choice": (
        "Shabbos before Shabbos Hagadol",
        "Choose by Friday if this Shabbos runs like Shabbos Hagadol (eating in a different room). Tap to choose.",
    ),
    "selichos_tomorrow": ("Selichos start tomorrow", "From tomorrow, Morning will be earlier in the rooms set for Selichos."),
    "holiday_tomorrow": ("A legal holiday tomorrow", "Tomorrow will run the Sunday schedule."),
    "away_tomorrow": (
        "Vacation mode starts tomorrow",
        "The planned vacation will start tomorrow. It can be changed or cancelled in the app.",
    ),
    "change_ending": ("A change ends tomorrow", "Last day tomorrow: Night 30 minutes later. Then back to usual."),
    "away_ended": ("Vacation mode has ended", "The home is back on its regular schedule."),
    "away_shabbos": (
        "Vacation mode is on, and Shabbos is coming",
        "Vacation mode will still be on at candle lighting, 4:23 PM. If you are home, end it before then.",
    ),
    "change_ended": ("A change has ended", "1 temporary change ended yesterday. The schedule is back to usual."),
    "climate_suspended": (
        "Climate is still suspended",
        "Paused for 3 days: Den thermostat. Tap to resume it.",
    ),
    "automation_failed": ("Automation problem", "Night: 1 entity did not reach its state: Den lamp."),
    "list_not_fixed": ("Day not scheduled", "Today's list could not be fixed: Night has no time. Nothing runs today."),
    "thermostat_refused": ("Thermostat problem", "Den thermostat did not take what was sent."),
    "cover_not_closed": ("Gate didn't close", "Front gate did not close after it was opened."),
    "away_cold": ("Room too cold", "Den is at 34 °F, under the 38 °F it is kept above while away."),
    "other_problem": ("A problem at home", "The house reported a problem. It is listed in History."),
    "schedule_published": ("New schedule", "Your installer published a new schedule for this home."),
    "integration_updated": ("Your Ryton Home hub was updated", "Your Ryton Home hub was updated to a new version."),
}


def sample(kind: Any) -> tuple[str, str] | None:
    """A test of one notification: its title, marked as a test, and words like the real one's."""
    if kind not in KINDS:
        return None
    title, body = _SAMPLES.get(kind, (KINDS[kind].title, KINDS[kind].about))
    return f"Test: {title}", body


def next_summary(
    settings: Any,
    *,
    schedule: Mapping[str, Any],
    lists: Iterable[DayList],
    source: CalendarSource,
    tz: ZoneInfo,
    changes: Iterable[Mapping[str, Any]] = (),
) -> Reminder | None:
    """The next Shabbos and Yom Tov summary this phone will really get, from the home's own days.

    For the app's Test button (Nosson, 16 December 2026: the summary's test
    reads the home's real data; the other tests stay made-up examples): the
    coming Shabbos's or Yom Tov's own candle lighting, early time, meals
    marked away and oven times, on the day and at the time the phone chose.
    It is looked for on each of the dates given, as if it were switched on.
    """
    kept = clean(settings)
    kept["items"]["shabbos_summary"]["on"] = True
    by_date = {one.date: one for one in lists}
    changes = list(changes)
    for day in sorted(by_date):
        try:
            due = reminders(
                kept,
                schedule=schedule,
                today=day,
                source=source,
                tz=tz,
                today_list=by_date[day],
                tomorrow_list=by_date.get(day + timedelta(days=1)),
                changes=changes,
                coming=[by_date[later] for later in sorted(by_date) if day < later <= day + timedelta(days=5)],
            )
        except Exception:  # noqa: BLE001 - a date that cannot be worked out is passed over
            continue
        for reminder in due:
            if reminder.id == "shabbos_summary":
                return reminder
    return None


# Where the app opens when a notification is tapped (Nosson, 16 December 2026): a tab of the
# app, and after a colon the section of it. The app goes by these words and builds none in.
_OPENS: dict[str, str] = {
    "shabbos_summary": "dashboard:shabbos",
    "candle_lighting": "dashboard:shabbos",
    "tonight": "dashboard:night-party",
    "hagadol_choice": "dashboard:hagadol",
    "selichos_tomorrow": "upcoming",
    "holiday_tomorrow": "upcoming",
    "away_tomorrow": "dashboard:away",
    "change_ending": "dashboard:now",
    "away_ended": "dashboard:away",
    "away_shabbos": "dashboard:away",
    "change_ended": "dashboard:now",
    "climate_suspended": "climate",
    "automation_failed": "history",
    "list_not_fixed": "history",
    "thermostat_refused": "climate",
    "cover_not_closed": "history",
    "away_cold": "climate",
    "other_problem": "history",
    "schedule_published": "upcoming",
    "integration_updated": "settings",
}


def opens(kind: Any) -> str | None:
    """Where the app opens for a notification, by its kind; a second sending opens where the first does."""
    if not isinstance(kind, str):
        return None
    return _OPENS.get(kind.removesuffix("_again"))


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
            elif field.kind == "choice":
                item[field.key] = value if value in [option for option, _ in field.options] else field.default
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
                        **({"tip": kind.tip} if kind.tip else {}),
                        "on": kept["items"][kind.id]["on"],
                        "fields": [
                            {
                                "key": field.key,
                                "label": field.label,
                                "kind": field.kind,
                                "value": kept["items"][kind.id][field.key],
                                **({"low": field.low} if field.low is not None else {}),
                                **({"high": field.high} if field.high is not None else {}),
                                **({"after": field.after} if field.after else {}),
                                **({"step": field.step} if field.step else {}),
                                **({"needs": field.needs} if field.needs else {}),
                                **(
                                    {
                                        "options": [
                                            {
                                                "value": value,
                                                "label": label,
                                                **({"sets": field.sets[value]} if field.sets and value in field.sets else {}),
                                            }
                                            for value, label in field.options
                                        ]
                                    }
                                    if field.options
                                    else {}
                                ),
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

# About what an iPhone shows of a notification before it is cut off: four lines.
MOST_SHOWN = 178


def clipped(text: str, most: int = MOST_SHOWN) -> str:
    """Any notification's words, cut to what an iPhone shows without opening it."""
    text = " ".join(str(text).split())
    return text if len(text) <= most else text[: most - 1].rstrip(" ,;:.") + "…"


def listed(lead: str, items: list[str], tail: str = "", most: int = MOST_SHOWN) -> str:
    """A lead, as many of the items as fit, and a tail; where some are left out, how many more."""
    kept: list[str] = []
    for index, item in enumerate(items):
        left = len(items) - index - 1
        more = f"; +{left} more" if left else ""
        if kept and len(f"{lead}{'; '.join([*kept, item])}{more}.{tail}") > most:
            break
        kept.append(item)
    left = len(items) - len(kept)
    return clipped(f"{lead}{'; '.join(kept)}{f'; +{left} more' if left else ''}.{tail}", most)


def fitted(parts: list[str], oven: list[str], most: int = MOST_SHOWN) -> str:
    """A summary's words, short enough to be read whole on an iPhone (Nosson, 16 December 2026).

    The candle lighting and the meals always go in. The oven's times follow,
    as many as fit; where some are left out it says how many more there are.
    """
    said = " ".join(part for part in parts if part)
    kept: list[str] = []
    for index, line in enumerate(oven):
        left = len(oven) - index - 1
        more = f"; +{left} more" if left else ""
        if len(f"{said} Oven: {'; '.join([*kept, line])}{more}.") > most:
            break
        kept.append(line)
    if not kept:
        return said
    left = len(oven) - len(kept)
    return f"{said} Oven: {'; '.join(kept)}{f'; +{left} more' if left else ''}."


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
    names: Mapping[str, str] | None = None,
) -> list[Reminder]:
    """The reminders of one phone for the schedule's ``today``, in the order they come.

    Each is fixed for its moment from what the day's lists and the calendar
    already say. A moment that cannot be worked out, as where a zman is
    missing, gives no reminder: it never stops the others.
    """
    kept = clean(settings)["items"]
    # The rooms' names, for saying which change it is; a room not in it is said by its identifier.
    names = names or {}
    tomorrow = today + timedelta(days=1)
    house = schedule.get("settings") if isinstance(schedule.get("settings"), Mapping) else {}
    changes = [change for change in changes if isinstance(change, Mapping)]
    found: list[Reminder] = []
    coming = list(coming)

    def oven(first: date) -> list[str]:
        """The oven's times from ``first`` to the end of that run of Shabbos and Yom Tov."""
        last = first
        while is_holy(schedule, last + timedelta(days=1), source):
            last += timedelta(days=1)
        return oven_lines(house.get("oven"), [one for one in coming if first <= one.date <= last], tz)

    def at(kind: str) -> datetime | None:
        clock = _clock(kept[kind].get("at")) or _clock(KINDS[kind].fixed)
        return datetime.combine(today, clock, tz) if clock is not None else None

    def on(kind: str) -> bool:
        return bool(kept[kind]["on"])

    # Candle lighting is coming: before Shabbos comes in this week, or Yom Tov.
    if on("candle_lighting") and not is_holy(schedule, today, source) and is_holy(schedule, tomorrow, source):
        candle = source.zman(today, "candle_lighting")
        start = (today_list.shabbos_start if today_list is not None else None) or candle
        if start is not None:
            early = candle is not None and start < candle
            warned = start - timedelta(minutes=int(kept["candle_lighting"]["minutes"]))

            def before_plag(moment: datetime) -> str:
                """Where the warning comes before plag, it says so, with plag's time."""
                plag = source.zman(today, "plag")
                return f" It is still before plag now: plag is at {says(plag)}." if plag is not None and moment < plag else ""

            what = "Shabbos" if tomorrow.weekday() == 5 else "Yom Tov"
            found.append(
                Reminder(
                    "candle_lighting",
                    warned,
                    f"{what} comes in at {says(start)}",
                    (
                        f"Early {what} this week: it starts at {says(start)}. Candle lighting is at {says(candle)}."
                        if early and candle is not None
                        else f"Candle lighting is at {says(start)}."
                    )
                    + before_plag(warned),
                )
            )

    def list_of(day: date) -> DayList | None:
        for one in (today_list, tomorrow_list, *coming):
            if one is not None and one.date == day:
                return one
        return None

    def meals_away(*days: date) -> str:
        # Each meal once, in the order of the meals: a meal marked away twice was said twice.
        marked = {
            str(change.get("meal"))
            for change in changes
            if change.get("kind") == "meal_out" and change.get("from") in [day.isoformat() for day in days]
        }
        away = [name for meal, name in _MEALS.items() if meal in marked]
        away += sorted(meal for meal in marked if meal not in _MEALS)
        return f"Away: {', '.join(away)}." if away else "All meals home."

    def summary(reminder: str, day_key: str, clock_key: str) -> None:
        """The summary on the day and at the time of these two settings of the phone.

        The day is Thursday unless the phone chose Wednesday or Friday, which is
        so many days before Erev Shabbos, and the same number before Erev Yom
        Tov (Nosson, 15 December 2026). Sent on the day itself, it has to come
        before Shabbos or Yom Tov does.
        """
        clock = _clock(kept["shabbos_summary"].get(clock_key))
        if clock is None:
            return
        moment = datetime.combine(today, clock, tz)
        ahead = {"wed": 2, "thu": 1, "fri": 0}.get(str(kept["shabbos_summary"].get(day_key)), 1)
        erev = today + timedelta(days=ahead)
        when = {0: "today", 1: "tomorrow"}.get(ahead, f"on {erev.strftime('%A')}")
        candle = source.zman(erev, "candle_lighting")
        if candle is None:
            return
        # Before Shabbos: candle lighting or the early time, the meals away and the oven.
        if erev.weekday() == THU + 1:
            erev_list = list_of(erev)
            start = erev_list.shabbos_start if erev_list is not None else None
            if moment < min(candle, start or candle):
                first = (
                    f"Early Shabbos {says(start)}. Candle lighting {says(candle)}."
                    if start is not None and start < candle
                    else f"Candle lighting {says(candle)}."
                )
                found.append(
                    Reminder(
                        reminder,
                        moment,
                        "This Shabbos",
                        fitted([first, meals_away(erev, erev + timedelta(days=1))], oven(erev)),
                    )
                )
            return
        # Before Yom Tov, as many days ahead. Where Erev Yom Tov is a Friday the Shabbos summary
        # says it; where it is itself Shabbos or Yom Tov there is none.
        yom_tov = erev + timedelta(days=1)
        if is_holy(schedule, erev, source) or not _is_yom_tov(schedule, yom_tov, source) or moment >= candle:
            return
        try:
            name = day_name(resolve_schedule_day(schedule, yom_tov, source).day_id, house)
        except Exception:  # noqa: BLE001 - the name is not worth losing the reminder for
            name = "Yom Tov"
        found.append(
            Reminder(
                reminder,
                moment,
                f"{name} is coming",
                fitted([f"Candle lighting {when} {says(candle)}.", meals_away(erev, yom_tov)], oven(erev)),
            )
        )

    if on("shabbos_summary"):
        summary("shabbos_summary", "day", "at")
        mine = kept["shabbos_summary"]
        # A second time, on a day of its own, where the phone asks for it.
        if mine.get("repeat") is True and (mine.get("again_day"), mine.get("again")) != (mine.get("day"), mine.get("at")):
            summary("shabbos_summary_again", "again_day", "again")

    after = tomorrow + timedelta(days=1)

    # A night party tonight. (A meal away is in the summary: Nosson, 15 December 2026.)
    moment = at("tonight")
    if on("tonight") and moment is not None:
        lines = []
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
                    "Shabbos before Shabbos Hagadol",
                    "Choose by Friday if this Shabbos runs like Shabbos Hagadol (eating in a different room). Tap to choose.",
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
                    f"Vacation mode will still be on at candle lighting, {says(candle)}. If you are home, end it before then.",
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
            # Each change is named, so that it is plain which one ends (Nosson, 16 December 2026).
            known = {
                one.id: one.name
                for listed in (today_list, tomorrow_list, *coming)
                if listed is not None
                for one in listed.automations
            }

            def named(change: Mapping[str, Any]) -> str:
                if change.get("kind") == "room_switch":
                    room = str(change.get("room"))
                    return f"{names.get(room, room)}: scheduling {change.get('scheduling', 'changed')}"
                automation = str(change.get("automation"))
                name = known.get(automation) or automation.replace("_", " ").capitalize()
                set_to = change.get("time")
                clock = _clock(str(set_to.get("at") or "")[:5]) if isinstance(set_to, Mapping) else None
                shift = change.get("shift_minutes")
                if clock is not None:
                    return f"{name} at {says(datetime.combine(today, clock, tz))}"
                if isinstance(shift, int) and shift:
                    return f"{name} {abs(shift)} minutes {'later' if shift > 0 else 'earlier'}"
                return f"{name}'s changed time"

            found.append(
                Reminder(
                    "change_ending",
                    moment,
                    "A change ends tomorrow",
                    listed("Last day tomorrow: ", [named(change) for change in ending], " Then back to usual."),
                )
            )

    return sorted(found, key=lambda reminder: reminder.at)


_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Shabbos", "Sun")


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
        # Not a notification of the family's (Nosson, 16 December 2026: it is for the installer,
        # not the client). No phone has it to switch on, so it is sent to none.
        return "zmanim_unread"
    if message.startswith("The list for "):
        return "list_not_fixed"
    if "did not take what was sent" in message:
        return "thermostat_refused"
    if "did not close" in message or "did not open" in message or "Could not close" in message:
        return "cover_not_closed"
    if "below the away temperature" in message:
        return "away_cold"
    if "still failing after" in message or "could not run" in message:
        return "automation_failed"
    return "other_problem"
