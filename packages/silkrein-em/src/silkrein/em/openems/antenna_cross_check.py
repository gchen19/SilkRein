"""A second solver's opinion of an antenna verdict (#86).

``openems_antenna_gate`` grades a board on one FDTD solve. Its own run checks (energy
decay, passivity, dropped copper) see a run that went wrong; they do not see a run that
went well on the wrong model. :func:`antenna_cross_check` solves the same board with
EMerge, a finite-element solver that shares the exporter's drawing stages and nothing
after them (mesh, boundary, port, solver), and compares the antenna's own sweep, without
its match parts, against the one the gate recorded beside the board.

**It is advice.** It reads the gate's two sidecars and writes neither: a verdict's
``passed`` cannot move, whatever ``agree`` says. ``agree`` has three values. ``True``:
every figure is within :data:`TOLERANCE` and :data:`GAMMA_RMS`; ``not_compared`` names those
it says nothing on: a dip or a band edge that a sweep does not have, or an edge too flat
to place. ``False``: the resonance
or the complex reflection is not, and nothing known explains it, so look at the rig before
the board. ``None``: the comparison says nothing, and ``why`` says for what reason, a board
of a kind the two solvers were never compared on being the usual one.

What it cannot see: copper the exporter leaves out for both, a wrong laminate or
frequency in the board file, and anything smaller than the tolerance.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import numpy as np

from . import antenna_estimate as est
from . import gate_stackup
from .antenna_gate import load_zin_sweep, verdict_path_for, void_reasons
from .ifa_coverage import band_coverage

__all__ = ["TOLERANCE", "antenna_cross_check", "compare_sweeps", "judge"]

#: The most each figure may differ, as #86 set them from the first four boards measured.
#: The boards and the broken rigs they were tried on: tests/fixtures/openems_86.
TOLERANCE = {"delta_f_pct": 2.0, "delta_band_pct": 2.0, "s11_rms_db": 2.5}
#: A declared solder mask lowers an inverted-F's resonance by 1.5 to 1.7 % (measured,
#: LIMITATIONS.md) and EMerge's model has none, so a gate sweep up to this much lower is
#: not evidence against its rig.
MASK_SHIFT_PCT = 2.0
#: An edge of the band is a figure only where |S11| crosses the bar steeply. One that a
#: level change of this much moves past the tolerance says how flat the curve is there: on
#: the 5.5 GHz board, whose bare port only grazes -10 dB, the solvers' edges are 9 % apart
#: with |S11| within 1.5 dB.
EDGE_LEVEL_DB = 1.0
#: The most two sound models' complex reflections may differ, rms over the sweep: 0.20 on
#: the worst of ten sound boards, 0.27 on the least broken rig, so it was set between the
#: two on the same boards that show it. |S11| in dB cannot stand for it at either end. In
#: a deep dip a few ohms move it by decibels and carry the band's edge past 2 % (a gated
#: 2.44 GHz board, EMerge 31 ohm against 42); on a badly matched port it hides what turns
#: the phase. So past this the two disagree whatever the decibels say, and a level or an
#: edge past its own limit is no verdict while this holds.
GAMMA_RMS = 0.25
#: The figures a few ohms move; the resonance is not one of them.
LEVEL_FIGURES = ("delta_band_pct", "s11_rms_db")
BAR_MISSED = "the gate's sweep passes the bar and the second solver's does not"
BAR_MET = "the second solver's sweep passes the bar and the gate's does not"
_GRID = 801


def _s11_db(z: np.ndarray, z0: float) -> np.ndarray:
    return 20 * np.log10(np.maximum(np.abs(_gamma(z, z0)), 1e-6))


def _gamma(z: np.ndarray, z0: float) -> np.ndarray:
    return (z - z0) / (z + z0)


def _dip(f: np.ndarray, s: np.ndarray) -> float | None:
    """Where |S11| is least, or ``None`` when that is an end of the sweep."""
    i = int(np.argmin(s))
    return None if i in (0, len(f) - 1) else float(f[i])


def _pct(a: float, b: float) -> float:
    return round(100.0 * (a / b - 1.0), 2)


def _span(f: np.ndarray, s: np.ndarray, bar_db: float,
          band_hz: list) -> tuple[list | None, bool]:
    """The antenna's own edges at the bar, or ``None`` without two of them in the sweep,
    and whether that is because the sweep cuts the span off: such a one meets the bar."""
    c = band_coverage(f, s, bar_db=bar_db, band_hz=band_hz)
    clipped = bool(c["bandwidth_clipped_by_sweep"])
    return (None if clipped else c["edges_at_bar_hz"]), clipped


def _edges(f: np.ndarray, s: np.ndarray, bar_db: float, band_hz: list) -> list | None:
    return _span(f, s, bar_db, band_hz)[0]


def _sharp(f: np.ndarray, s: np.ndarray, bar_db: float, band_hz: list) -> list[bool]:
    """Which of the two edges :data:`EDGE_LEVEL_DB` leaves where it is."""
    at, *near = (_edges(f, s, bar_db + d, band_hz) for d in (0, -EDGE_LEVEL_DB, EDGE_LEVEL_DB))
    if not at or not all(near):
        return [False, False]
    return [all(abs(_pct(n[i], at[i])) <= TOLERANCE["delta_band_pct"] for n in near)
            for i in (0, 1)]


def compare_sweeps(gate: tuple, second: tuple, *, f0_hz: float, band_hz: list,
                   bar_db: float, z0: float = 50.0) -> dict:
    """Two ``(freq_hz, z)`` sweeps of one port, over the frequencies both cover. Every
    ``delta`` is the second solver's figure less the gate's, a percentage of the gate's."""
    lo, hi = max(gate[0][0], second[0][0]), min(gate[0][-1], second[0][-1])
    if not lo <= band_hz[0] < band_hz[1] <= hi:
        return {"compared_hz": None}
    f = np.linspace(lo, hi, _GRID)
    z_g, z_s = (np.interp(f, x, z.real) + 1j * np.interp(f, x, z.imag) for x, z in (gate, second))
    s_g, s_s = _s11_db(z_g, z0), _s11_db(z_s, z0)
    dip_g, dip_s = _dip(f, s_g), _dip(f, s_s)
    edges, clipped = zip(*(_span(f, s, bar_db, band_hz) for s in (s_g, s_s)), strict=True)
    missed = [e is None and not c for e, c in zip(edges, clipped, strict=True)]
    sharp, sharp_s = (_sharp(f, s, bar_db, band_hz) for s in (s_g, s_s))
    moved = [_pct(b, a) for a, b, ok in zip(*edges, sharp, strict=True) if ok] if all(edges) else []
    at = [complex(np.interp(f0_hz, f, z.real), np.interp(f0_hz, f, z.imag)) for z in (z_g, z_s)]
    gap = at[1] - at[0]
    delta_f = _pct(dip_s, dip_g) if dip_g and dip_s else None
    delta_band = max(moved, key=abs, default=None)
    skipped = (["delta_band_pct"] if delta_band is None else
               [f"{end} band edge" for end, ok in zip(("lower", "upper"), sharp, strict=True)
                if not ok])
    return {
        "compared_hz": [float(lo), float(hi)],
        "f_s11_min_hz": dip_s, "gate_f_s11_min_hz": dip_g,
        "delta_f_pct": delta_f,
        "s11_rms_db": round(float(np.sqrt(np.mean((s_s - s_g) ** 2))), 2),
        "gamma_rms": round(float(np.sqrt(np.mean(
            np.abs(_gamma(z_s, z0) - _gamma(z_g, z0)) ** 2))), 3),
        "band_edges_hz": edges[1], "gate_band_edges_hz": edges[0],
        "band_edges_sharp": sharp,
        "bar_met_by_gate_only": missed[1] and any(sharp),
        "bar_met_by_second_only": missed[0] and any(sharp_s),
        "delta_band_pct": delta_band,
        "not_compared": [*(["delta_f_pct"] if delta_f is None else []), *skipped],
        "z_at_f0": [round(at[1].real, 1), round(at[1].imag, 1)],
        "delta_z_at_f0": [round(gap.real, 1), round(gap.imag, 1)],
    }


def _over(figures: dict) -> list[str]:
    """The figures past :data:`TOLERANCE`, in words."""
    if figures["compared_hz"] is None:
        return []
    out = [f"{name} is {figures[name]:g}, past {limit:g}"
           for name, limit in {**TOLERANCE, "gamma_rms": GAMMA_RMS}.items()
           if figures[name] is not None and abs(figures[name]) > limit]
    if (figures["f_s11_min_hz"] is None) != (figures["gate_f_s11_min_hz"] is None):
        out.append("one solver finds a dip in the sweep and the other finds none")
    if figures["bar_met_by_gate_only"]:
        out.append(BAR_MISSED)
    if figures["bar_met_by_second_only"]:
        out.append(BAR_MET)
    return out


def _level_only(over: list[str]) -> bool:
    """Whether ``over`` names nothing but levels and edges, the reflections being alike."""
    return all(o.startswith((*LEVEL_FIGURES, BAR_MISSED, BAR_MET)) for o in over)


def judge(gate: tuple, second: tuple, *, not_comparable: list[str], masked: bool,
          **ask: Any) -> dict:
    """:func:`compare_sweeps` with ``agree`` and ``why`` (module docstring)."""
    finite = np.isfinite(gate[1]).all() and np.isfinite(second[1]).all()
    figures = compare_sweeps(gate, second, **ask) if finite else {"compared_hz": None}
    if figures["compared_hz"] is None:
        return {**figures, "agree": None, "why": [
            "the two sweeps do not both span the band" if finite
            else "a sweep holds values that are not numbers"]}
    over = _over(figures)
    if not_comparable:
        return {**figures, "agree": None, "why": [*not_comparable, *over]}
    if not over:
        return {**figures, "agree": True, "why": []}
    if masked:
        for k in np.linspace(1 - MASK_SHIFT_PCT / 100, 1, 9):
            moved = compare_sweeps(gate, (second[0] * k, second[1]), **ask)
            if moved["compared_hz"] is not None and not _over(moved):
                return {**figures, "agree": None, "why": [
                    *over, ("the board's solder mask is not in EMerge's model, and moving its "
                            f"sweep down by {100 * (1 - k):.2g} % removes the difference")]}
    if _level_only(over):
        return {**figures, "agree": None, "why": [
            *over, (f"the reflections differ by {figures['gamma_rms']:g} rms, within the "
                    f"{GAMMA_RMS:g} of two sound models: a few ohms, not another antenna")]}
    return {**figures, "agree": False, "why": over}


def _recorded(pcb: Path, antenna_ref: str) -> tuple[dict, dict]:
    """The gate's ``(sweep, verdict)`` of this board, or a refusal."""
    sweep = load_zin_sweep(pcb, antenna_ref)
    try:
        verdict = json.loads(verdict_path_for(pcb).read_text())["antennas"][antenna_ref]
    except (OSError, ValueError, KeyError, TypeError):
        verdict = None
    if sweep is None or verdict is None:
        msg = (f"no recorded sweep of {antenna_ref!r} beside the board: run {est.GATE} first, "
               "which writes it")
        raise est.EstimateRefused(msg)
    if sweep["stale"] or verdict.get("pcb_sha256") != sweep["pcb_sha256"]:
        msg = f"the board was edited after its recorded sweep: run {est.GATE} again"
        raise est.EstimateRefused(msg)
    return sweep, verdict


def _solved_file(pcb: Path, stack: dict) -> Path:
    """The board with the laminate the verdict was graded on (#717)."""
    if stack.get("source") != gate_stackup.FAB:
        return pcb
    laminate = gate_stackup.fab_laminate(pcb, {
        "fab_profile": stack["fab_profile"], "entry": stack["entry"],
        "finished_thickness_mm": stack["finished_thickness_mm"]})
    if gate_stackup.layer_dicts(laminate.layers()) != stack["layers"]:
        msg = (f"the fab's laminate is no longer the one the verdict was graded on "
               f"({stack['entry']}): run {est.GATE} again")
        raise est.EstimateRefused(msg)
    return gate_stackup.solved_board(pcb, laminate)[0]


def _gate_port(verdict: dict) -> tuple[dict, str | None]:
    """The port with the layers the gate drove it between, and what the record lacks.
    A verdict from before #86 does not say them, and an inner ground is then a guess."""
    layers = {k: verdict[k] for k in ("signal_layer", "ref_layer") if verdict.get(k)}
    port = {**layers, **verdict["port"]}
    if port.get("gap_mm") or {"signal_layer", "ref_layer"} <= port.keys():
        return port, None
    return port, ("the verdict does not say which layers its port joined: run "
                  f"{est.GATE} again")


def _model_on(pcb: Path, port: dict, f0_hz: float, unsaid: str | None) -> dict:
    """The board's model; a port that misses the copper is the record's fault if ``unsaid``."""
    try:
        return est.board_model(pcb, port, f0_hz=f0_hz)
    except est.EstimateRefused as exc:
        if unsaid is None:
            raise
        msg = f"{unsaid} ({exc})"
        raise est.EstimateRefused(msg) from exc


def _class_of(model: dict, f0_hz: float) -> str:
    try:
        est.closed_form_resonance(model, f0_hz)
        arm = True
    except est.NoOpenArm:
        arm = False
    return est.structure_class(f0_hz, model["port"], model["drawn"], routed=est._is_routed(model),
                               open_arm=arm, film=est._is_film(model))


def antenna_cross_check(pcb_path: str, antenna_ref: str = "AE1",
                        timeout_s: float = est.DEFAULT_TIMEOUT_S) -> dict:
    """Check a recorded openems_antenna_gate run with a second solver (EMerge, finite
    elements): is the gate's MODEL right, not only its run?

    Run it after openems_antenna_gate, on the same unedited board: it reads the sweep and
    the settings the gate wrote beside the board, solves the antenna again in 1 to 5 min,
    and compares the bare antenna (no match parts). It is advice: it never changes the
    recorded verdict and does not clear a board for fab.

    Read ``cross_check.agree``: true = every figure compared is within ``tolerance``
    (``not_compared`` names the others); false = the two solvers see different antennas, so
    check the gate's rig (port, air, boundary, dropped copper) before the board; null = the
    comparison says nothing, and ``why`` says for what reason (a routed board, a flex film,
    a slot, loop or patch: no measured comparison of such a board exists; a difference the
    board's solder mask explains, which EMerge's model does not have; a level or band edge
    that a few ohms moved; or a gate run that is itself void, see ``gate_rig_reasons``).
    ``agree`` is not ``gate_passed``, and ``ok`` only says that it ran. A MUR boundary at
    the gate's own air margin is not seen (LIMITATIONS.md).

    ``cross_check``: ``delta_f_pct`` (|S11| minimum), ``delta_band_pct`` (edges at the bar),
    ``s11_rms_db`` and ``gamma_rms`` (the reflection, in dB and complex), ``z_at_f0``,
    ``delta_z_at_f0``. Do not pick match parts from ``delta_z_at_f0``: sound boards have
    differed by up to 31 ohm.

    Needs EMerge (.github/provision_emerge.py). Refusals: {"ok": False, "error"}.
    """
    t0 = time.monotonic()
    try:
        pcb = est._board_file(pcb_path)
        sweep, verdict = _recorded(pcb, antenna_ref)
        ask = {"f0_hz": float(verdict["f0_hz"]), "band_hz": [float(x) for x in verdict["band_hz"]],
               "bar_db": float(verdict["thresholds"]["s11_max_db"]),
               "z0": float(sweep["z0_ohm"] or 50.0)}
        port, unsaid = _gate_port(verdict)
        req = est._request(pcb, antenna_ref, ask["f0_hz"], ask["band_hz"], ask["bar_db"],
                           port, timeout_s)
        model = _model_on(_solved_file(pcb, verdict.get("stackup") or {}), req["port"],
                          ask["f0_hz"], unsaid)
        kind = _class_of(model, ask["f0_hz"])
        apart = [f"EMerge's model lacks copper of the antenna: {r}"
                 for r in est._left_out_of_antenna(model, req, antenna_ref)]
        if kind not in est.BENCH["emerge"]:
            apart.append(f"the two solvers were never compared on a board of this kind ({kind})")
        if unsaid and len(model["layers"]) > 2:
            apart.append(unsaid)
        apart += [f"the gate's own run is not usable: {r}" for r in sweep["rig_reasons"]
                  or void_reasons(verdict.get("reasons") or [])]
        second = est.emerge_solve(model, f0_hz=ask["f0_hz"], timeout_s=req["timeout_s"])
    except (ValueError, RuntimeError, OSError, KeyError) as exc:
        return {"ok": False, "error": str(exc) or type(exc).__name__}
    if not second.get("ok"):
        return {**second, "wall_s": round(time.monotonic() - t0, 1)}
    z = np.asarray(second["re"], float) + 1j * np.asarray(second["im"], float)
    masked = bool((verdict.get("solder_mask") or {}).get("modelled"))
    block = judge((sweep["freq_hz"], sweep["z"]), (np.asarray(second["freq_hz"], float), z),
                  not_comparable=apart, masked=masked, **ask)
    return {
        "ok": True, "cross_check": {"engine": "emerge", **block},
        "tolerance": {**TOLERANCE, "gamma_rms": GAMMA_RMS},
        "is_verdict": False, "gate_passed": verdict.get("passed"),
        "gate_rig_reasons": sweep["rig_reasons"], "structure_class": kind,
        "antenna_ref": antenna_ref, "f0_hz": ask["f0_hz"], "band_hz": ask["band_hz"],
        # EMerge sweeps around the main band only (#924)
        **({"bands_not_compared": [b["band_hz"] for b in verdict["bands"][1:]]}
           if verdict.get("bands") else {}),
        "s11_max_db": ask["bar_db"], "engine_version": second["engine_version"],
        "size": second["size"], "copper": second["copper"], "left_out": second["left_out"],
        "warnings": list(dict.fromkeys(model["warnings"])),
        "wall_s": round(time.monotonic() - t0, 1),
    }
