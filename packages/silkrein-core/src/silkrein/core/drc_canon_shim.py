"""A ``kicad-cli`` stand-in on KRT's PATH that canonicalises DRC opens (SR-2692).

KRT's plane-finalize oracle (``kicad_oracle.py``) finds kicad-cli with
``shutil.which`` and routes the endpoints of every ``unconnected_items`` entry,
in report order. kicad-cli names different endpoints, and a different order,
from run to run on the same bytes, so KRT's copper forked on that noise.

:func:`shim_env` returns the env vars that put a ``kicad-cli`` wrapper first on
PATH for a KRT subprocess. The wrapper runs :func:`main`: every call goes to the
real kicad-cli unchanged, except ``pcb drc --format json -o OUT`` — that one runs
on a private copy of the board (with ``--save-board`` when the caller asked for
``--refill-zones``, so the copy carries the fills KiCad graded, and with
``cli.DRC_COMPLETENESS_ARGS``, SR-3436), and OUT is then
rewritten by :func:`kicad_mcp.drc_anchor_canon.canonicalize`. Any failure in the
rewrite leaves KiCad's own report in place and says so on stderr; the caller's
board is never written.

The private copy also has its legacy ``F&B.Cu`` NPTH pads written ``*.Cu``
(:mod:`kicad_mcp.npth_layers`, SR-2852): kicad-cli 10.0.0 gives the legacy token no
inner-layer hole, so the oracle's refill poured In1/In2 straight across those holes
(solar_charger's J1/J2 pegs) and its DRC saw no ``hole_clearance``. That is the
same rewrite ``run_drc`` / ``run_refill_zones`` make (SR-2727), and like ``run_drc``'s
it lands only on a copy. Zones that share an id get their own there as well
(:mod:`silkrein.core.zone_ids`), or the refill never ends.

``SILKREIN_DRC_ANCHOR_CANON=0`` turns it off.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .cli import DRC_COMPLETENESS_ARGS

#: The real kicad-cli the wrapper forwards to.
REAL_ENV = "SILKREIN_REAL_KICAD_CLI"
#: ``0`` disables the wrapper (no PATH change at all).
SWITCH_ENV = "SILKREIN_DRC_ANCHOR_CANON"

_VALUE_OPTS = {"-o", "--output", "--format", "--units", "-D", "--define-var"}
_SIDECARS = (".kicad_pro", ".kicad_dru", ".kicad_prl")
#: The wrapper directory this process wrote (one per process).
_SHIM: dict[str, Path] = {}


def _real_kicad_cli(path: str | None = None) -> str | None:
    """The first ``kicad-cli`` on PATH that is not one of our wrappers."""
    for d in (path if path is not None else os.environ.get("PATH", "")).split(os.pathsep):
        cand = Path(d or ".") / "kicad-cli"
        if cand.is_file() and os.access(cand, os.X_OK) and not _is_shim(cand):
            return str(cand)
    return None


def _is_shim(p: Path) -> bool:
    try:
        head = p.read_bytes()[:2048]
    except OSError:
        return False
    # The legacy name stays recognised: a wrapper written before SR-3087 moved
    # this module names ``kicad_mcp.drc_canon_shim``.
    return b"silkrein.core.drc_canon_shim" in head or b"kicad_mcp.drc_canon_shim" in head


def _write_shim() -> Path:
    cached = _SHIM.get("dir")
    if cached is not None and (cached / "kicad-cli").exists():
        return cached
    d = Path(tempfile.mkdtemp(prefix="kicad_mcp_drc_shim_"))
    # ``<src>/silkrein/core/drc_canon_shim.py``: the import root is three up.
    pkg_root = str(Path(__file__).resolve().parents[2])
    code = (f"import sys; sys.path.insert(0, {pkg_root!r}); "
            "from silkrein.core.drc_canon_shim import main; sys.exit(main(sys.argv[1:]))")
    py, body = shlex.quote(sys.executable), shlex.quote(code)
    script = d / "kicad-cli"
    script.write_text(f'#!/bin/sh\nexec {py} -c {body} "$@"\n')
    script.chmod(0o755)
    _SHIM["dir"] = d
    return d


def shim_env(environ: dict | None = None) -> dict[str, str]:
    """Env vars for a KRT subprocess: ``PATH`` with the wrapper first + the real
    kicad-cli's path. Empty (nothing changes) when switched off, when kicad-cli is
    not installed, or off POSIX."""
    env = os.environ if environ is None else environ
    if env.get(SWITCH_ENV, "1") == "0" or os.name != "posix":
        return {}
    real = env.get(REAL_ENV) or _real_kicad_cli(env.get("PATH", ""))
    if not real:
        return {}
    d = _write_shim()
    return {"PATH": str(d) + os.pathsep + env.get("PATH", ""), REAL_ENV: real}


def _parse(argv: list[str]) -> tuple[int, str] | None:
    """``(index of INPUT_FILE, output path)`` for ``pcb drc --format json -o OUT``."""
    if argv[:2] != ["pcb", "drc"]:
        return None
    fmt, out, pos = None, None, []
    i = 2
    while i < len(argv):
        a = argv[i]
        if a in _VALUE_OPTS and i + 1 < len(argv):
            if a == "--format":
                fmt = argv[i + 1]
            elif a in ("-o", "--output"):
                out = argv[i + 1]
            i += 2
            continue
        if not a.startswith("-"):
            pos.append(i)
        i += 1
    if fmt != "json" or not out or len(pos) != 1:
        return None
    return pos[0], out


def _stage(board: str, tmp: Path) -> Path:
    src = Path(board)
    for ext in _SIDECARS:
        side = src.with_suffix(ext)
        if side.exists():
            shutil.copyfile(side, tmp / side.name)
    dst = tmp / src.name
    shutil.copyfile(src, dst)
    _normalize_npth(dst)
    return dst


def _say_defect(exc: Exception, what: str) -> None:
    """SR-3354: a step that failed for a reason other than an unreadable file or
    report is a defect in the shim — say so (with the traceback) on stderr."""
    from .unrun_check import mark
    for msg in mark({}, exc, expected=(OSError, ValueError), what=what):
        print(f"kicad_mcp drc shim: {msg}", file=sys.stderr)


def _normalize_npth(staged: Path) -> list[str]:
    """Write the staged copy's legacy ``F&B.Cu`` NPTH pads ``*.Cu`` (SR-2852); their
    uuids. Best-effort: a failure leaves the copy as kicad-cli would read it."""
    from .npth_layers import normalize
    try:
        return normalize(staged)
    except Exception as exc:  # never a reason to fail KRT's DRC
        print(f"kicad_mcp drc shim: legacy NPTH pads left as written "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
        _say_defect(exc, "drc shim NPTH normalisation")
        return []


def _distinct_zone_ids(staged: Path) -> dict[str, str]:
    """Give the staged copy's zones distinct ids; ``{new: old}``. Best-effort."""
    from .zone_ids import renumber
    try:
        return renumber(staged)
    except Exception as exc:  # never a reason to fail KRT's DRC
        print(f"silkrein drc shim: zone ids left as written "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
        _say_defect(exc, "drc shim zone ids")
        return {}


def _rewrite(out: str, graded: Path, source: str, new_ids: dict[str, str]) -> None:
    from .drc_anchor_canon import canonicalize
    from .zone_ids import restore_report_ids
    with open(out, encoding="utf-8") as f:
        report = json.load(f)
    report = restore_report_ids(canonicalize(report, graded), new_ids)
    report["source"] = source
    with open(out, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)


def main(argv: list[str]) -> int:
    real = os.environ.get(REAL_ENV) or _real_kicad_cli()
    if not real:
        print("kicad_mcp drc shim: no real kicad-cli found", file=sys.stderr)
        return 127
    parsed = _parse(argv)
    if parsed is None:
        return subprocess.call([real, *argv], stdin=subprocess.DEVNULL)
    idx, out = parsed
    tmp = Path(tempfile.mkdtemp(prefix="kicad_mcp_drc_canon_"))
    try:
        board = argv[idx]
        staged = _stage(board, tmp)
        new_ids = _distinct_zone_ids(staged)
        args = list(argv)
        args[idx] = str(staged)
        if "--refill-zones" in args and "--save-board" not in args:
            args.append("--save-board")
        args += [a for a in DRC_COMPLETENESS_ARGS if a not in args]   # SR-3436
        rc = subprocess.call([real, *args], stdin=subprocess.DEVNULL)
        if rc in (0, 5) and os.path.exists(out):
            try:
                _rewrite(out, staged, board, new_ids)
            except Exception as exc:  # KiCad's report stands
                print(f"kicad_mcp drc shim: anchors left as kicad-cli wrote them "
                      f"({type(exc).__name__}: {exc})", file=sys.stderr)
                _say_defect(exc, "drc shim anchor canonicalisation")
        return rc
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
