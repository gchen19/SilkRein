"""SR-3512 — a board KiCad cannot load is not a built board.

``build_project`` never asked KiCad to read the ``.kicad_pcb`` it wrote. Every
reader in the build (the stamps, the parity sync, the BGA and stackup notes) is
our own S-expression parser, which is more lenient than KiCad's: it accepts a
raw line break inside a quoted string, KiCad answers ``Failed to load board``.
So a board holding ``Sensor_Pressure:Honeywell_ABPDAN`` — whose ``fp_text_box``
texts are two and three lines long — was written, re-read, annotated and
returned as ``ok: True``, and the first thing to notice was the caller's DRC.

:func:`check_board_loads` asks ``kicad-cli`` to load the emitted file (a
position-file export to a scratch directory: the cheapest subcommand that loads
a board, about 0.5 s) and :func:`with_board_load` puts the verdict on the
result as ``board_load``:

* ``{"checked": True, "ok": True, "tool": …}`` — KiCad loaded it;
* ``{"checked": True, "ok": False, "tool": …, "message": …}`` — KiCad refused
  it: the build is ``ok: False`` with a ``reason`` and a warning, and the files
  stay on disk for inspection;
* ``{"checked": False, "reason": …}`` — nothing was learnt (no ``kicad-cli``,
  a timeout, an exit that was not a load refusal). Never a pass, never a
  refusal; an exit nobody expected is also warned.

The verdict of one file's bytes is remembered for the life of the process, so
a rebuild that writes the same board does not pay for the load twice.

Every tool that hands a written board back to its caller carries the verdict:
``build_project``, ``build_pcb`` and ``panelize_board`` (SR-3512, SR-3518), and
since #107 ``export_fab_package(panel=…)`` (on its ``panel`` report),
``generate_impedance_coupons`` and the test-point writer. The module lives in
``silkrein-core`` so the fab and layout packages can import it; the internal
rewrite helpers (3D-model strip, net-rename writers) are not checked, since a
later build or DRC loads what they write.
"""
from __future__ import annotations

import hashlib
import subprocess
import tempfile
from pathlib import Path

# kicad-cli's words for a board file its parser rejected (exit 3). The same
# exit code covers a path that does not exist, which says something else.
_LOAD_REFUSAL = "Failed to load board"

_PROBE = "kicad-cli pcb export pos"
_TIMEOUT_S = 300

# sha256 of the board file → its report. Bounded: a long-lived server builds
# many boards.
_SEEN: dict[str, dict] = {}
_SEEN_MAX = 512


def _unchecked(reason: str, *, unexpected: bool = False) -> dict:
    report = {"checked": False, "reason": reason}
    if unexpected:
        report["unexpected"] = True
    return report


def _probe(pcb: Path) -> dict:
    from silkrein.core.cli import _child_env, find_kicad_cli
    try:
        cli = find_kicad_cli()
    except FileNotFoundError as e:
        return _unchecked(f"kicad-cli not found ({e})")
    # kicad-cli drops a ``<stem>.kicad_prl`` (local UI state) beside a board it
    # loads. It is not part of the bundle; leave the directory as it was found.
    prl = pcb.with_suffix(".kicad_prl")
    had_prl = prl.exists()
    # KiCad's temporary files go there too (#1022). kicad-cli keeps a lock file in the
    # temporary directory, shared by every run at once; one that reads it half-written
    # logs that, and then drops the refusal read below. The exit code stays right.
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_board_load_",
                                     ignore_cleanup_errors=True) as td:
        try:
            p = subprocess.run(
                [cli, "pcb", "export", "pos", "--format", "csv",
                 "-o", str(Path(td) / "pos.csv"), str(pcb)],
                capture_output=True, text=True, timeout=_TIMEOUT_S, check=False,
                stdin=subprocess.DEVNULL,    # SR-2258: WinError 6, see cli.KiCadCli._run
                env=_child_env(Path(td)))
        except (OSError, subprocess.TimeoutExpired) as e:
            return _unchecked(f"{_PROBE} did not finish ({type(e).__name__}: {e})",
                              unexpected=True)
        finally:
            if not had_prl:
                prl.unlink(missing_ok=True)
    said = " ".join(((p.stdout or "") + " " + (p.stderr or "")).split())
    if p.returncode == 0:
        return {"checked": True, "ok": True, "tool": _PROBE}
    if _LOAD_REFUSAL in said:
        return {"checked": True, "ok": False, "tool": _PROBE,
                "returncode": p.returncode, "message": said[-400:]}
    return _unchecked(f"{_PROBE} exited {p.returncode} without loading or refusing "
                      f"the board: {said[-400:] or '(no output)'}", unexpected=True)


def check_board_loads(pcb_path: Path | str) -> dict:
    """Does KiCad load the board at ``pcb_path``? See the module docstring for
    the three shapes of the report. Never raises."""
    pcb = Path(pcb_path)
    try:
        key = hashlib.sha256(pcb.read_bytes()).hexdigest()
    except OSError as e:
        return _unchecked(f"board file not readable ({e})")
    hit = _SEEN.get(key)
    if hit is None:
        hit = _probe(pcb)
        if hit.get("checked"):          # an un-run probe is asked again next time
            if len(_SEEN) >= _SEEN_MAX:
                _SEEN.clear()
            _SEEN[key] = hit
    return dict(hit)


def board_load_warnings(report: dict, pcb_path: Path | str) -> list[str]:
    """The warning a build result carries for a report that is not a pass."""
    if report.get("checked"):
        if report["ok"]:
            return []
        return [(f"BOARD UNLOADABLE: KiCad cannot load {Path(pcb_path).name} "
                 f"({report['tool']}: {report['message']}). Nothing downstream — DRC, "
                 "routing, fab export — can read this file; the build is ok: False.")]
    if report.get("unexpected"):
        return [f"board load NOT checked: {report['reason']}"]
    return []


def with_board_load(result: dict, pcb_path: Path | str | None) -> dict:
    """Put KiCad's load verdict for the emitted board on a tool's result
    (``board_load``); a refused board makes the result ``ok: False``."""
    if not pcb_path:
        return result
    report = check_board_loads(pcb_path)
    result["board_load"] = report
    result.setdefault("warnings", []).extend(board_load_warnings(report, pcb_path))
    if report.get("checked") and not report["ok"]:
        result["ok"] = False
        why = f"KiCad cannot load the emitted board ({report['message']})"
        result["reason"] = f"{result['reason']}; {why}" if result.get("reason") else why
    return result
