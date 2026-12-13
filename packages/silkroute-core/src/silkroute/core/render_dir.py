"""Helper for the repo-local ``renders/`` scratchpad.

Renders (PNGs from canary tests, eyeball runs, etc.) land under
``<repo>/renders/<phase>/<label>/`` so iteration history survives across
sessions. The directory is gitignored at content level — see
``renders/README.md`` for the layout convention.

Test code and ad-hoc scripts should both go through :func:`render_dir`
rather than hardcoding paths, so renders end up in one place.
"""
from __future__ import annotations

import datetime as _dt
from pathlib import Path
from typing import Optional


def _repo_root() -> Path:
    """Resolve the SilkRoute repo root by walking up from this file.

    Layout assumption: this module is at
    ``<repo>/packages/silkroute-core/src/silkroute/core/render_dir.py``
    (moved from ``kicad_mcp/kicad_mcp/`` by SR-3092), so five parents up from
    the file's directory is the repo root.
    """
    return Path(__file__).resolve().parents[5]


def render_dir(
    phase: str, label: str = "current", *, root: Optional[Path] = None,
) -> Path:
    """Return ``<repo>/renders/<phase>/<label>/``, creating it on demand.

    ``label`` defaults to ``"current"`` (rolling latest). Pass an explicit
    label to snapshot — e.g. ``"baseline"`` or ``"after_pin_side"`` —
    callers who want timestamps should compose them via :func:`dated_label`.
    """
    base = (root or _repo_root()) / "renders" / phase / label
    base.mkdir(parents=True, exist_ok=True)
    return base


def dated_label(label: str, *, today: Optional[_dt.date] = None) -> str:
    """Compose ``"YYYY-MM-DD_<label>"`` for snapshot directory names.

    Use this when you want a frozen daily snapshot. Note: two runs on
    the same day land in the same folder, which destroys progress
    history within a session — prefer :func:`datetimed_label` when
    you want to track iteration-by-iteration changes.
    """
    day = today or _dt.date.today()
    return f"{day.isoformat()}_{label}"


def datetimed_label(label: str, *, now: Optional[_dt.datetime] = None) -> str:
    """Compose ``"YYYYMMDD-HHMMSS_<label>"`` for per-run snapshot dirs.

    Use this when iterating — every call produces a unique folder so
    a sequence of runs becomes a navigable timeline of progress. The
    format follows the project-wide convention noted in ``CLAUDE.md``
    (``YYYYMMDD-HHMMSS`` prefix). Pass ``now=`` for deterministic
    test usage.
    """
    when = now or _dt.datetime.now()
    return f"{when.strftime('%Y%m%d-%H%M%S')}_{label}"


def _kicad_mcp_root() -> Path:
    """The ``kicad_mcp/`` package-project dir (one parent above the inner
    package), which hosts the categorized ``renders/`` tree."""
    return _repo_root() / "kicad_mcp"


CATEGORIES = ("pcb", "schematic", "footprint", "gerber")


def category_render_dir(
    category: str,
    label: str,
    *,
    date: "Optional[_dt.date]" = None,
    root: Optional[Path] = None,
) -> Path:
    """Resolve ``kicad_mcp/renders/<category>/<YYYY-MM-DD>/<label>/``, creating
    it on demand. **This is the current convention** (see the ``render-outputs``
    skill); prefer it over :func:`render_dir` for all new renders.

    ``category`` is one of :data:`CATEGORIES` — ``pcb`` (board copper / placement
    / routing), ``schematic`` (sch_gd eyeball), ``footprint`` (land patterns),
    ``gerber`` (exported-fab gerber/drill inspection renders).
    The date subfolder groups a day's work so the *latest* results are trivially
    found by sorting; ``label`` names the specific snapshot within the day.
    """
    if category not in CATEGORIES:
        raise ValueError(f"category {category!r} not in {CATEGORIES}")
    day = (date or _dt.date.today()).isoformat()
    base = (root or _kicad_mcp_root()) / "renders" / category / day / label
    base.mkdir(parents=True, exist_ok=True)
    return base


__all__ = [
    "render_dir", "dated_label", "datetimed_label",
    "category_render_dir", "CATEGORIES",
]
