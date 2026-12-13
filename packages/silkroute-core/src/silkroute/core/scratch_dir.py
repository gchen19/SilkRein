"""Ownership of the scratch directories hand-run scripts make — issue SR-885.

Third and last slice of the SR-867 temp-dir arc. SR-867 gave every openEMS solver
entry point an owner for its fallback workdir (:mod:`kicad_mcp.openems.workdir`)
and SR-907 bounded the test suite's under pytest's ``basetemp``. That left one
population unowned: the study/diagnostic scripts under ``kicad_mcp/scripts/``,
24 of which called a bare ``tempfile.mkdtemp()`` and never removed it. Each run
of a corpus sweep leaked one generic ``/tmp/tmp????????`` per fixture — part of
the 2,673 dirs / 837 MB swept off the dev box on 2026-08-04 after ``/`` hit
99 % full.

The contract is the one this repo already uses, in the same vocabulary
(``openems.workdir``'s ``sim_dir`` / ``keep_sim_dir``, ``footprints.drc_runner``'s
``keep_artifacts``) — **declared, bounded retention** rather than a silent
unbounded keep:

.. code-block:: text

    out_dir="…"                → caller named it, kept, untouched
    out_dir=None               → we own it, REMOVED when the script exits
    out_dir=None, keep=True    → we made it, you asked to keep it, kept

Two entry points, because the scripts come in exactly two shapes:

* :func:`scratch_dir` — the dominant one. The directory holds an intermediate
  the script itself consumes (an emitted ``.kicad_sch`` that is immediately
  parsed back into an obstacle pool, a full-page PNG that is cropped, a built
  project whose renders land in ``renders/``). It is *not* the artifact anyone
  reads, so it is removed when the interpreter exits — normal return or
  traceback alike.
* :func:`out_dir_or_scratch` — for scripts that already take a ``--work-dir`` /
  ``--sch-dir`` / ``--board-dir``. A path the caller named is theirs and is
  never touched; only the fallback is ours.

Retention is *declared*, never silent: pass ``keep=True``, or set
``KICAD_MCP_KEEP_SCRATCH=1`` to keep every scratch dir a script makes. Either
way the path is announced **on stderr** — several of these scripts have their
stdout parsed by a parent process (``filter_placement_baseline.py`` reads the
last stdout line as JSON; ``validate_silk_ladder.py`` greps for ``RESULT``),
so a keep notice on stdout would corrupt the measurement it is reporting on.

The removal is at *interpreter exit*, not at the end of the call, because the
call sites hand the path back to a caller that keeps using it::

    def emit(res):
        out = scratch_dir(prefix="render_triples_") / "c.kicad_sch"
        serialize_to_file(..., out, ...)
        return out                       # consumed by the caller, not here

which is also why each call mints its own directory: two live scratch paths
that both end in ``c.kicad_sch`` must not collide, exactly as the bare
``mkdtemp()`` calls guaranteed before.
"""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

#: Set to a truthy value to keep every scratch directory (paths go to stderr).
KEEP_ENV = "KICAD_MCP_KEEP_SCRATCH"

#: Appended to a message that names a directory we are about to remove, so a
#: line pointing at a now-deleted path says how to get it back. Mirrors
#: ``openems.workdir.RERUN_HINT``.
KEEP_HINT = f"(removed on exit — re-run with {KEEP_ENV}=1 to keep it)"

_OWNED: list[Path] = []


def keep_requested() -> bool:
    """True when the environment asks for scratch directories to be kept."""
    return os.environ.get(KEEP_ENV, "").strip().lower() not in ("", "0", "false", "no")


def _remove_owned() -> None:
    """Remove every directory this process owns. Registered with ``atexit``."""
    while _OWNED:
        shutil.rmtree(_OWNED.pop(), ignore_errors=True)


atexit.register(_remove_owned)


def _own(path: Path, *, keep: bool | None) -> Path:
    """Record ``path`` for removal at exit, or announce that we are keeping it."""
    if keep is None:
        keep = keep_requested()
    if keep:
        print(f"[scratch] kept: {path}", file=sys.stderr, flush=True)
    else:
        _OWNED.append(path)
    return path


def scratch_dir(prefix: str = "kicad_mcp_scratch_", *, keep: bool | None = None) -> Path:
    """Return a fresh directory this process owns, removed when it exits.

    ``prefix`` is the ``mkdtemp`` prefix, kept per-call-site so a directory
    that does survive (a ``SIGKILL``, ``KICAD_MCP_KEEP_SCRATCH=1``) still says
    which script made it. Pass ``keep=True`` to keep this one regardless of the
    environment; the path is then printed to stderr.
    """
    return _own(Path(tempfile.mkdtemp(prefix=prefix)), keep=keep)


def out_dir_or_scratch(given: str | os.PathLike[str] | None, *, prefix: str,
                       keep: bool | None = None) -> Path:
    """Resolve a ``--out-dir``-style argument to a directory with an owner.

    ``given`` non-``None`` is the caller's own directory: it is created if
    missing and otherwise left alone — never registered for removal. ``None``
    falls back to :func:`scratch_dir`.
    """
    if given is not None:
        path = Path(given)
        path.mkdir(parents=True, exist_ok=True)
        return path
    return scratch_dir(prefix=prefix, keep=keep)
