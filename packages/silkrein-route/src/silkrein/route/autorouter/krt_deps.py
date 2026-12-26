"""KRT deps probe (SR-1615): can the resolved interpreter import what KRT imports?

Split out of ``routability.py`` (oversized, SR-1663). ``routability`` re-exports
``_krt_deps_problem`` and ``_KRT_DEPS_CACHE``; ``available()`` resolves the
probe through that module, so that is where tests patch it.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

# --- KRT deps probe (SR-1615) ---------------------------------------------------
#
# "The interpreter exists" is not "KRT can start". A venv whose ``scipy/`` and
# ``shapely/`` had lost their ``__init__.py`` imported both as NAMESPACE
# packages: ``import scipy`` succeeded (``scipy.__file__ is None``), while KRT's
# own ``py_router/startup_checks.check_python_dependencies`` — which imports
# ``linear_sum_assignment`` and ``Polygon`` — failed, so every route exited
# with "Missing required Python libraries: scipy, shapely" while
# ``available()`` said True. So probe the SAME imports, under the SAME
# interpreter, and name the libraries the way KRT does. Inlined rather than
# importing the checkout's startup_checks: the pre-SR-522 flat layout has none.
#
# Present is not new enough either (#908): KRT 0.25 refuses to start under a numpy
# or shapely below the floors in its requirements.txt, so an old one also let
# ``available()`` say True and every route exit. The floors come from the checkout
# (argv[1]), since each KRT has its own. The version is read off the module, as
# KRT does; one that cannot be read passes, as it does there.
_KRT_DEPS_PROBE = """\
import json, re, sys
missing = []
try:
    # KRT itself only asks `import numpy`, which a hollow numpy passes (the
    # stale checkout's husk venv had lost every .py file, numpy's included). Ask for
    # a name, so an empty namespace package fails here instead of in the core.
    from numpy import asarray  # noqa: F401
except Exception:
    missing.append("numpy")
try:
    from scipy.optimize import linear_sum_assignment  # noqa: F401
except Exception:
    missing.append("scipy")
try:
    from shapely.geometry import Polygon  # noqa: F401
except Exception:
    missing.append("shapely")
def _v(text):
    nums = [int(n) for n in re.match(r"[0-9.]*", str(text)).group().split(".") if n]
    return nums + [0] * (4 - len(nums))
old = []
for name, floor in json.loads(sys.argv[1]).items():
    have = None if name in missing else getattr(sys.modules[name], "__version__", None)
    if have and any(_v(have)) and _v(have) < _v(floor):
        old.append([name, have, floor])
print("KRT_DEPS_OLD=" + json.dumps(old))
print("KRT_DEPS_MISSING=" + ",".join(missing))
"""

_FLOOR_RE = re.compile(r"^\s*(numpy|scipy|shapely)(?![\w.-])[^#\n]*?[>=]=\s*([0-9][0-9.]*)",
                       re.MULTILINE)

#: ``(interpreter, its mtime_ns, floors) -> problem`` ("" = deps are fine). The probe
#: spawns an interpreter and imports scipy (~0.5 s), and conftest and the
#: engine arms call ``available()`` repeatedly, so it runs once per interpreter
#: per process. (A venv's ``python`` is usually a symlink, so the mtime only
#: catches a replaced interpreter binary, not a repaired site-packages; a
#: repair needs a new process to be seen.)
_KRT_DEPS_CACHE: dict[tuple[str, int, str], str] = {}


def _krt_floors(checkout: Path | None) -> dict[str, str]:
    """``{package: lowest version}`` for the packages routing needs, from the
    checkout's requirements.txt; ``{}`` when it has none."""
    try:
        text = (Path(checkout) / "requirements.txt").read_text() if checkout else ""
    except OSError:
        text = ""
    return dict(_FLOOR_RE.findall(text))


def _probe_verdict(python: str, stdout: str) -> str | None:
    """The problem the probe's output names, ``""`` for none, or ``None`` when
    the probe did not get as far as its last line."""
    got = dict(ln.split("=", 1) for ln in stdout.splitlines() if ln.startswith("KRT_DEPS_"))
    if "KRT_DEPS_MISSING" not in got:
        return None
    missing = [m for m in got["KRT_DEPS_MISSING"].split(",") if m]
    if missing:
        return (f"KRT interpreter {python} cannot import {', '.join(missing)} "
                "the way KRT's startup check does (a package directory without "
                "its __init__.py imports as an empty namespace package and "
                "passes `import scipy`). Repair: "
                f"`{python} -m pip install --force-reinstall {' '.join(missing)}`.")
    old = json.loads(got.get("KRT_DEPS_OLD", "[]"))
    if not old:
        return ""
    named = ", ".join(f"{name} {have} (needs {floor})" for name, have, floor in old)
    wanted = " ".join(f'"{name}>={floor}"' for name, _have, floor in old)
    return (f"KRT interpreter {python} has packages older than this KRT's "
            f"requirements.txt allows: {named}. Repair: "
            f"`{python} -m pip install --upgrade {wanted}`.")


def _krt_deps_problem(python: str, cwd: Path | None = None) -> str:
    """``""`` when ``python`` can import what KRT's startup check imports, new
    enough for the checkout at ``cwd``; otherwise a one-line reason naming the
    missing or too old libraries."""
    floors = json.dumps(_krt_floors(cwd), sort_keys=True)
    try:
        key = (python, os.stat(python).st_mtime_ns, floors)
    except OSError as exc:
        return f"KRT interpreter {python} is not usable: {exc}"
    hit = _KRT_DEPS_CACHE.get(key)
    if hit is not None:
        return hit
    try:
        proc = subprocess.run(
            [python, "-c", _KRT_DEPS_PROBE, floors], stdin=subprocess.DEVNULL,
            capture_output=True, text=True,
            timeout=120, check=False, cwd=str(cwd) if cwd else None)
    except (OSError, subprocess.SubprocessError) as exc:
        problem = f"KRT interpreter {python} could not run the deps probe: {exc}"
    else:
        problem = _probe_verdict(python, proc.stdout)
        if problem is None:
            tail = (proc.stderr or proc.stdout).strip().splitlines()[-1:]
            problem = (f"KRT interpreter {python} could not run the deps probe "
                       f"(exit {proc.returncode}): {' '.join(tail)}")
    _KRT_DEPS_CACHE[key] = problem
    return problem
