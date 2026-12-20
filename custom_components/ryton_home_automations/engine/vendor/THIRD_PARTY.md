# Packed with the integration

Nothing here is fetched from the internet (rule 2). A newer version is read
through before it replaces what is here.

## zmanim 0.3.1 (python-zmanim), LGPL 2.1 or later

https://github.com/pinnymz/python-zmanim, Pinny Markowitz. A Python port of
Eliyahu Hershfeld's KosherJava zmanim library. Its licence is `zmanim/LICENSE`.

Only its astronomical calculation is packed: `astronomical_calendar.py` and
`util/`. The Hebrew calendar and the limudim are left out.

Changed from the original, on 20 December 2026, so that it needs no package
installed in a house:

- its imports of its own modules are relative (`from .util...`), and it
  imports `julian` from this folder;
- `dateutil` is replaced by Python's own time zones: `tz.gettz(name)` is
  `ZoneInfo(name)`, `tz.tzutc()` is `timezone.utc`, and a time zone is checked
  as a `tzinfo`.

No calculation is changed.

## julian 0.14, MIT

https://github.com/dannyzed/julian, Daniel Zawada. Julian dates. Changed only
in that its `__init__` imports its own module relatively.
