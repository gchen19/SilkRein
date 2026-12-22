"""KRT deps probe (SR-1615): can the resolved interpreter import what KRT imports?

Split out of ``routability.py`` (oversized, SR-1663). ``routability`` re-exports
``_krt_deps_problem`` and ``_KRT_DEPS_CACHE``; ``available()`` resolves the
probe through that module, so that is where tests patch it.
"""
from __future__ import annotations

import os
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
_KRT_DEPS_PROBE = """\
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
print("KRT_DEPS_MISSING=" + ",".join(missing))
"""

#: ``(interpreter, its mtime_ns) -> problem`` ("" = deps import). The probe
#: spawns an interpreter and imports scipy (~0.5 s), and conftest and the
#: engine arms call ``available()`` repeatedly, so it runs once per interpreter
#: per process. (A venv's ``python`` is usually a symlink, so the mtime only
#: catches a replaced interpreter binary, not a repaired site-packages; a
#: repair needs a new process to be seen.)
_KRT_DEPS_CACHE: dict[tuple[str, int], str] = {}


def _krt_deps_problem(python: str, cwd: Path | None = None) -> str:
    """``""`` when ``python`` can import what KRT's startup check imports;
    otherwise a one-line reason naming the missing libraries."""
    try:
        key = (python, os.stat(python).st_mtime_ns)
    except OSError as exc:
        return f"KRT interpreter {python} is not usable: {exc}"
    hit = _KRT_DEPS_CACHE.get(key)
    if hit is not None:
        return hit
    try:
        proc = subprocess.run(
            [python, "-c", _KRT_DEPS_PROBE], stdin=subprocess.DEVNULL,
            capture_output=True, text=True,
            timeout=120, check=False, cwd=str(cwd) if cwd else None)
    except (OSError, subprocess.SubprocessError) as exc:
        problem = f"KRT interpreter {python} could not run the deps probe: {exc}"
    else:
        tag = next((ln for ln in proc.stdout.splitlines()
                    if ln.startswith("KRT_DEPS_MISSING=")), None)
        if tag is None:
            tail = (proc.stderr or proc.stdout).strip().splitlines()[-1:]
            problem = (f"KRT interpreter {python} could not run the deps probe "
                       f"(exit {proc.returncode}): {' '.join(tail)}")
        else:
            missing = [m for m in tag.split("=", 1)[1].split(",") if m]
            problem = "" if not missing else (
                f"KRT interpreter {python} cannot import {', '.join(missing)} "
                "the way KRT's startup check does (a package directory without "
                "its __init__.py imports as an empty namespace package and "
                "passes `import scipy`). Repair: "
                f"`{python} -m pip install --force-reinstall "
                f"{' '.join(missing)}`.")
    _KRT_DEPS_CACHE[key] = problem
    return problem
