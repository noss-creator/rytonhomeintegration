"""Lets the tests import the engine on its own, as ``engine``.

The engine needs neither Home Assistant nor the Home Assistant package. It
is loaded here by its folder, not by putting the integration's folder on the
import path: that folder holds files named after Home Assistant's platforms,
such as ``calendar.py``, which would hide Python's own modules of the same
name.
"""

import importlib.util
import sys
from pathlib import Path

_ENGINE = Path(__file__).resolve().parent.parent / "custom_components" / "ryton_home_automations" / "engine"

if "engine" not in sys.modules:
    _spec = importlib.util.spec_from_file_location(
        "engine", _ENGINE / "__init__.py", submodule_search_locations=[str(_ENGINE)]
    )
    _module = importlib.util.module_from_spec(_spec)
    sys.modules["engine"] = _module
    _spec.loader.exec_module(_module)


# --- failures, where they can be read ----------------------------------------

_SAID = 0


def pytest_runtest_logreport(report):
    """On GitHub, note each failure on the run itself, not only in its log.

    The log of a run can be read only by someone signed in to GitHub. A note
    on the run can be read by anyone, as the repository itself can. GitHub
    shows the first ten of a step.
    """
    import os
    import sys

    global _SAID
    if not os.environ.get("GITHUB_ACTIONS") or not report.failed or _SAID >= 10:
        return
    _SAID += 1
    text = str(report.longrepr)[-2500:]
    text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    title = f"{report.nodeid} ({report.when})".replace(",", " ").replace("::", " : ")
    sys.__stdout__.write(f"\n::error title={title}::{text}\n")
    sys.__stdout__.flush()
