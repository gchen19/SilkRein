"""The MCP tool for antennas other than the inverted-F: dipole, monopole, slot.

One call goes from a frequency to a tuned ``.kicad_pcb``: a flex dipole with a
u.FL land, solved stuck to its plastic wall, is ``structure="dipole",
feed="ufl", environment=[{"shape": "wall", ...}]``. The search is
:mod:`.planar_antenna_tune`; the copper is :mod:`.planar_antenna`.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import math
import shutil
from pathlib import Path

__all__ = ["RESULT_SUFFIX", "openems_synthesize_antenna"]

RESULT_SUFFIX = ".antenna_result.json"
#: The solved S11 beside a constructed antenna's board; a plain ``.s1p`` may be a measurement.
SWEEP_SUFFIX = ".antenna_solved.s1p"

_CABLE = ("the feed is an ideal 50 ohm port: a coax soldered to a {what} carries current on "
          "its shield, which shifts the resonance and the pattern; measure with the real "
          "cable length, or add a choke")
_NOTES = {
    "dipole": [_CABLE.format(what="dipole"),
               "B.Cu is empty: a 1-layer order needs only F.Cu, F.Mask and the outline"],
    "monopole": [("the ground plane is half of this antenna: a different board size, or a "
                 "cable from it, moves the resonance; ground is drawn on F.Cu only"),
                 _CABLE.format(what="small ground plane")],
    "slot": ["both pads sit on one copper sheet, so the feed is a DC short by design",
             "a metal sheet behind the slot takes away half its radiation and detunes it"],
}


def _view(row: dict | None) -> dict | None:
    if row is None:
        return None
    if "error" in row:
        return row
    drop = {"wall_s", *(["health"] if row["healthy"] else [])}
    return {k: v for k, v in row.items() if v is not None and k not in drop}


def _is_number(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _check(max_solves: int, out_pcb: str, band_hz: list | None, f0_hz: float,
           s11_max_db: float, tol_pct: float) -> str | None:
    """What is wrong with the request, before any solve is spent on it."""
    f0_ok = _is_number(f0_hz) and 100e6 <= f0_hz <= 12e9
    band_ok = band_hz is None or (
        isinstance(band_hz, (list, tuple)) and len(band_hz) == 2
        and all(map(_is_number, band_hz)) and band_hz[0] < band_hz[1]
        and f0_ok and 0.6 * f0_hz < band_hz[0] <= f0_hz <= band_hz[1] < 1.4 * f0_hz)
    out = Path(str(out_pcb))
    checks = (
        (isinstance(max_solves, int) and not isinstance(max_solves, bool)
         and 0 <= max_solves <= 8, f"max_solves must be 0 to 8, got {max_solves!r}"),
        (out.name.endswith(".kicad_pcb"), f"out_pcb must end in .kicad_pcb, got {out_pcb!r}"),
        (out.parent.is_dir(), f"out_pcb: no such directory {str(out.parent)!r}"),
        (_is_number(s11_max_db) and -40 <= s11_max_db < 0,
         f"s11_max_db must be a negative number of dB (-10 is usual), got {s11_max_db!r}"),
        (_is_number(tol_pct) and 0 < tol_pct <= 20,
         f"tol_pct must be a percentage in (0, 20], got {tol_pct!r}"),
        (f0_ok, (f"f0_hz must be 100 MHz to 12 GHz in hertz, got {f0_hz!r} "
                 "(for a 13.56 MHz coil use design_nfc_coil)")),
        (band_ok, (f"band_hz must be [low, high] in hertz with f0_hz {f0_hz!r} inside it, "
                   f"got {band_hz!r}")),
    )
    return next((text for fine, text in checks if not fine), None)


def openems_synthesize_antenna(
    structure: str, f0_hz: float, out_pcb: str, band_hz: list | None = None,
    substrate: str | dict = "flex", feed: str = "coax_pads",
    environment: list | None = None, max_length_mm: float | None = None,
    max_width_mm: float | None = None, trace_width_mm: float | None = None,
    ground_mm: list | None = None, s11_max_db: float = -10.0, tol_pct: float = 1.0,
    max_solves: int = 4,
) -> dict:
    """Synthesize the copper of a tuned dipole (flex), monopole or slot antenna at f0.

    Writes a real ``.kicad_pcb`` (footprint ``AE1``, stackup, port, keepout) and
    tunes it with openEMS on that file: 1-2 min per solve at 2.4 GHz, 5 at 868 MHz,
    ``max_solves`` at most, plus a bare one when ``environment`` is given.
    ``max_solves=0`` writes the closed-form start in a second, untuned.

    ``structure``: ``"dipole"`` (two arms, no ground: the flex sticker),
    ``"monopole"`` (arm + printed ground) or ``"slot"`` (in a copper sheet).
    ``max_length_mm`` folds the arms into a meander that fits: the whole board for
    a dipole, the strip beyond the ground for a monopole; ``max_width_mm`` bounds
    the other side. Shorter is narrower-band. ``ground_mm`` = ``[width, length]``.
    Give a monopole its ``band_hz``: it dips either side of f0, not on it.

    ``feed``: ``"coax_pads"`` or ``"ufl"`` (a U.FL land ``J1``).
    ``substrate``: ``"flex"`` (50 um polyimide + coverlay), ``"fr4"``, or
    ``{"base": "flex", "thickness_mm": 0.1, ...}``.

    ``environment``: what it is used on, tuned in place. A flex antenna NEEDS its
    wall: ``[{"shape": "wall", "material": "abs", "thickness_mm": 1.5, "side":
    "bottom"}]``. Other bodies as in ``openems`` ``bodies``; the feed is at
    x = y = 100 mm.

    Returns ``{ok, met, in_place, bare, wall_shift_pct, board, length_mm, history,
    notes, next}``. ``met``: the band is under ``s11_max_db``, or without
    ``band_hz`` the dip is under it within ``tol_pct`` of f0. Read ``total_efficiency``
    beside |S11|. Coarse mesh: expect the built part within a few percent; order
    it 5 % long and trim. A board already at ``out_pcb`` is kept (``replaced``).

    Not covered: the cable and its balun, bending, adhesive, dual band.
    """
    if bad := _check(max_solves, out_pcb, band_hz, f0_hz, s11_max_db, tol_pct):
        return {"ok": False, "error": bad}
    from .planar_antenna import emit_planar_antenna_board
    from .planar_antenna_tune import tune_planar_antenna
    if max_solves:
        from .backend import OpenEMSBackend
        avail = OpenEMSBackend().available()
        if not avail["available"]:
            return {"ok": False, "error": f"{avail['reason']}; max_solves=0 writes the "
                                          "closed-form start without the solver"}
    knobs = {"feed": feed, "max_length_mm": max_length_mm, "max_width_mm": max_width_mm,
             "trace_width_mm": trace_width_mm, "ground_mm": ground_mm}
    try:
        t = tune_planar_antenna(
            structure, f0_hz, substrate=substrate, band_hz=band_hz, bar_db=s11_max_db,
            environment=environment, max_solves=max_solves, tol_pct=tol_pct,
            layout_knobs={k: v for k, v in knobs.items() if v is not None})
        if not t["ok"]:
            return t
        kept = _keep_replaced(Path(out_pcb))
        board = emit_planar_antenna_board(t["layout"], t["substrate"], out_pcb)
        return {**_result(t, board, environment), **({"replaced": kept} if kept else {})}
    except (ValueError, RuntimeError, OSError, TypeError) as exc:
        return {"ok": False, "error": str(exc)}


def _keep_replaced(out_pcb: Path | str) -> dict | None:
    """Copy a board already at ``out_pcb``, and its record and solved sweep, aside (#514); those
    two also when the board they belong to was moved away. Neither stays for the new board."""
    from .ifa_keep import keep_replaced_board
    pcb = Path(out_pcb)
    own = (RESULT_SUFFIX, SWEEP_SUFFIX)
    here = [pcb.with_name(pcb.stem + s) for s in own]
    kept = keep_replaced_board(pcb, own) or _keep_records(
        pcb, own, [f for f in here if f.is_file()])
    for f in here:
        f.unlink(missing_ok=True)
    return kept


def _keep_records(pcb: Path, own: tuple[str, ...], left: list[Path]) -> dict | None:
    if not left:
        return None
    n = 1
    while any(pcb.with_name(f"{pcb.stem}.replaced-{n}{s}").exists() for s in (".kicad_pcb", *own)):
        n += 1
    files = [pcb.with_name(f"{pcb.stem}.replaced-{n}{f.name[len(pcb.stem):]}") for f in left]
    for src, dst in zip(left, files, strict=True):
        shutil.copy2(src, dst)
    return {"files": [str(f) for f in files],
            "restore": "records of a board that is no longer at out_pcb, kept under a new name"}


def _result(t: dict, board: dict, environment: list | None) -> dict:
    lay, best, bare = t["layout"], t["best"], t["bare"]
    out = {"ok": True, "met": t["met"], "stop_reason": t["stop_reason"],
           "structure": lay["structure"], "f0_hz": lay["f0_hz"],
           "in_place" if environment else "free_space": _view(best)}
    if bare is not None:
        out["bare"] = _view(bare)
        if "error" not in bare and best["healthy"] and bare["healthy"]:
            out["wall_shift_pct"] = round(100 * (best["f_dip_hz"] / bare["f_dip_hz"] - 1), 2)
    out |= {"board": board, "length_mm": lay["length_mm"],
            "trace_width_mm": lay["trace_width_mm"], "fold": lay["fold"],
            "history": [_view(r) for r in t["history"]],
            "notes": [*_NOTES[lay["structure"]], *_warnings(t, environment)],
            "next": [("ensure_project_file(pcb_path, fab_profile='flex_2layer' or a rigid "
                     "profile) before run_drc")]}
    if lay["structure"] == "slot":
        out["feed_frac"] = lay["feed_frac"]
    pcb = Path(board["path"])
    side = pcb.with_name(pcb.stem + RESULT_SUFFIX)
    side.write_text(json.dumps({
        "schema": "silkrein.planar_antenna_result/1",
        "pcb_sha256": hashlib.sha256(pcb.read_bytes()).hexdigest(),
        "recorded_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
        "environment": environment, "substrate": t["substrate"], "layout": lay,
        "result": out}, indent=1, default=str))
    return {**out, "result_file": str(side)}


def _warnings(t: dict, environment: list | None) -> list[str]:
    out = []
    if t["best"] is None:
        out.append("NOT SOLVED: this is the closed-form start length; tune it before ordering")
    elif not t["met"]:
        out.append(f"NOT MET: {t['stop_reason']}; the board is the best length solved")
    if t["best"] is not None and not t["best"]["healthy"]:
        out.append("the best run is not healthy (see health, health_reasons): do not use its "
                   "figures")
    if not (t["bare"] or {}).get("healthy", True):
        out.append("the bare run is not healthy (see health, health_reasons): no wall_shift_pct "
                   "is read off it")
    if ((t["best"] or {}).get("radiation_efficiency") or 0) > 1:
        out.append("radiation_efficiency reads over 1: that is the quick solve's error on it, "
                   "up to about 0.1 on a folded arm; compare no closer than that")
    if t["met"] and (margin := t["best"].get("worst_in_band_db")) is not None \
            and t["bar_db"] - margin < 1.0:
        out.append(f"met by only {t['bar_db'] - margin:.1f} dB: a coarse solve is not that "
                   "good; plan for a matching network")
    if t["substrate"]["thickness_mm"] < 0.3 and not environment:
        out.append("tuned in free space: stuck to a plastic wall it will read several percent "
                   "low; pass environment=[{'shape': 'wall', ...}]")
    return out
