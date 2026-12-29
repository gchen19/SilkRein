"""Where a tool that only reads a project puts its ERC and DRC reports (#872).

:meth:`KiCadCli.erc` and ``drc`` write ``<design>.erc.json`` / ``<design>.drc.json`` beside
the design unless told where. A review that says it changes nothing cannot do that: the
file may be there already, and be somebody else's. :func:`report_path` gives the two such
tools (``verify``, ``design_review``) a folder that only they write to:

* ``<project>.kicad_mcp.records/reports/`` when the project has a design-record index, so
  the index names a file that travels with the project;
* else ``<stem>-<hash of its folder>/`` in ``$SILKREIN_REPORTS_DIR``, by default
  ``$XDG_CACHE_HOME`` (or ``~/.cache``) ``/silkrein/reports``: the last report of each design;
* else, where neither can be written, a new temporary folder.

:func:`no_local_settings` undoes what kicad-cli does to the ``.kicad_prl`` beside a design
it opens.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

from silkrein.core.check_waivers import RECORDS_SUFFIX, records_home
from silkrein.core.workspace import confine

#: The folder of the reports in a project's design records.
REPORTS = "reports"
#: The folder of all other reports. A server held to a workspace root sets it inside the
#: root when its other tools are to open them.
ENV_VAR = "SILKREIN_REPORTS_DIR"


def _in_records(design: Path) -> Path | None:
    """The reports folder in the design records of ``design``, or None: it has no index,
    or one outside the workspace root (an origin record is a file anyone can edit)."""
    home, stem = records_home(design)
    root = home / f"{stem}{RECORDS_SUFFIX}"
    if not (root / "index").is_dir():
        return None
    try:
        confine((root / REPORTS).resolve())
    except ValueError:
        return None
    return root / REPORTS


def _in_cache(design: Path) -> Path | None:
    own, xdg = os.environ.get(ENV_VAR), os.environ.get("XDG_CACHE_HOME")
    try:
        base = Path(own) if own else (
            Path(xdg) if xdg else Path.home() / ".cache") / "silkrein" / REPORTS
    except RuntimeError:                        # no home directory
        return None
    # Two projects of one name in two folders keep a report each.
    key = hashlib.sha256(os.fsencode(design.resolve().parent)).hexdigest()[:12]
    return base / f"{design.stem}-{key}"


def _writable(folder: Path) -> bool:
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    return os.access(folder, os.W_OK | os.X_OK)


def report_path(design: Path | str, kind: str) -> Path:
    """Where the ``kind`` (``"erc"`` / ``"drc"``) report on ``design`` goes: never beside
    it. The folder exists when this returns."""
    design = Path(design)
    for folder in (_in_records(design), _in_cache(design)):
        if folder is not None and _writable(folder):
            break
    else:
        folder = Path(tempfile.mkdtemp(prefix="silkrein_reports_"))
    return folder / f"{design.stem}.{kind}.json"


_UNREADABLE = object()


def _held(path: Path) -> tuple[bytes, int] | object | None:
    """The bytes and the time of ``path``; None when it is not there; ``_UNREADABLE`` when
    it is there and cannot be read, which is not the same and must not be treated as it."""
    try:
        return path.read_bytes(), path.stat().st_mtime_ns
    except FileNotFoundError:
        return None
    except OSError:
        return _UNREADABLE


@contextlib.contextmanager
def no_local_settings(*designs: Path | None) -> Iterator[None]:
    """Leave the ``.kicad_prl`` (KiCad's local view settings) of each of ``designs`` as it
    was before the block: kicad-cli writes one where there is none, and rewrites one of an
    older format. A file that was there and could not be read is left alone. A KiCad that
    is open on the project and saves its settings during the block loses that save: the
    file goes back to what it was, or is removed if there was none."""
    was = {prl: _held(prl) for d in designs if d is not None
           for prl in [Path(d).with_suffix(".kicad_prl")]}
    try:
        yield
    finally:
        for prl, held in was.items():
            if held is _UNREADABLE:
                continue
            with contextlib.suppress(OSError):
                if held is None:
                    prl.unlink(missing_ok=True)
                elif _held(prl) != held:
                    prl.write_bytes(held[0])
                    os.utime(prl, ns=(held[1], held[1]))
