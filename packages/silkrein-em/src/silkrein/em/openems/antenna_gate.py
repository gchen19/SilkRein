"""Issue SR-767 — the end-to-end antenna gate: a REFUSAL, not a study file.

Every piece of the antenna loop existed before this module — keepout rules
(SR-583 slice C), the reference-substrate rule (SR-745), the far-field oracle
(SR-583 slice A), the IFA synthesizer (SR-583 slice B / SR-836), the fill-faithful
exporter (SR-712) — and the SR-651 study showed a shipped PCB antenna resonating
**14 % high** with every one of those tools reporting nothing, because none
of them was a *verdict*. This is the verdict:

    static rules (C1-C3, D1)  →  openEMS one-port sweep (the SR-651 recipe)
    →  in-band |S11| against a DECLARED threshold  →  PASS / REFUSED,
    recorded beside the board with the board's hash so fab can check it.

Three design decisions, each measured:

* **The verdict is the in-band match, not the resonance.** "Resonance" on a
  one-port is a feature of the feed as much as of the radiator — the same IFA
  fundamental is a dip at X ≈ −20 Ω from one tap and a series crossing with no
  dip from another (SR-1056), and the SR-651 antenna's only feature in its window
  was a *parallel* crossing (Re Z = 99 Ω) 14 % above band. Whether the
  antenna accepts power across the declared band is the thing a radio cares
  about and the thing every feed reads the same way. The resonance is reported
  as the nearest candidate of ANY kind (dip, series or anti crossing) and
  graded against a tolerance, because "where it went" is the diagnostic the
  fix needs.
* **Thresholds come from the caller, never from here.** ``s11_max_db`` and
  ``resonance_tol_pct`` default to the usual small-antenna bar (−6 dB ≈ 3:1
  VSWR, ±5 %) but the spec's RF section is the authority.
* **An untrusted run cannot pass.** A rig failure (``|S11| > 0 dB`` on a
  passive port), an unhealthy engine verdict, or a failed static rule is a
  REFUSAL with that reason — a gate that passes when its oracle is broken is
  the failure SR-767 exists to stop.

The sidecar ``<board>.antenna_verdict.json`` carries the board's SHA-256, so
:func:`check_antenna_verdicts` can tell fab "no verdict", "verdict is for a
different board", "refused" or "passed" — and
:func:`~kicad_mcp.manufacturing.export_fab_package` turns those into warnings
and errors the way SR-752's spacing evidence does.
"""
from __future__ import annotations

import hashlib
import json
import math
import time
from pathlib import Path
from typing import Any

import numpy as np
from silkrein.analysis.analysis.antenna_rules import antenna_keepout_report
from silkrein.core.authoring.mask_default import board_bare_warnings

from . import gate_bands, gate_corners, gate_stackup, gate_vias
from .farfield import (
    REAL_DIP_DB,
    _im_z_crossings,
    _resonance_candidates,
)
from .gate_bands import band_text as _band_text
from .gate_run import GateRun, refused_on
from .ifa_coverage import SWEEP_GAP_MARK, band_coverage, sweep_gap
from .ifa_real_part import check_parts_model
from .omitted_copper import recorded_warnings
from .run_health import ONE_PORT_PASSIVITY_MAX_DB, engine_misses

#: The usual pass bar for a small PCB antenna: |S11| ≤ −6 dB (VSWR 3:1, 75 %
#: of power accepted) across the band. A spec may ask for −10 dB.
DEFAULT_S11_MAX_DB = -6.0
#: How far the resonance feature nearest f0 (of any kind) may sit from f0.
DEFAULT_RESONANCE_TOL_PCT = 5.0
#: A dip is reported as THE resonance only when the reflected power at least
#: doubles (3 dB) on both sides of it inside the sweep (#359).
DIP_PROMINENCE_DB = 3.0
VERDICT_SUFFIX = ".antenna_verdict.json"
VERDICT_SCHEMA = 1
#: SR-2951: the driven port's Z(f) the verdict was graded on, kept beside the
#: board so a match can be re-graded on the GATE's sweep after the solve
#: directory is gone. A file of its own: neither the tool result nor the
#: verdict sidecar should carry n_freq x 3 floats.
ZIN_SUFFIX = ".antenna_zin.json"
ZIN_SCHEMA = 1
#: Annealed copper, S/m (IACS). What the SR-767 gate grades its conductors as
#: since SR-1345; ``None`` is PEC.
DEFAULT_COPPER_CONDUCTIVITY_S_PER_M = 5.8e7

#: The SR-651 recipe (``design/pcb_antenna_verification_2026-07-28.md``): every
#: ``simulate_ports`` default is tuned for a guided net and wrong for a
#: radiator. Overridable per call; the band scales with f0.
RECIPE_DEFAULTS: dict[str, Any] = {
    "boundary": "PML_8",            # MUR does not absorb a radiator
    "air_margin_mm": 30.0,          # ≥ λ0/4 at 2.45 GHz
    "z_air_above_mm": 30.0,
    "z_air_below_mm": 30.0,
    "resolution_mm": 0.30,
    "min_gap_mm": 0.10,             # under the finest antenna gap, else blob
    "n_freq": 701,
    "end_criteria": 1e-5,           # resonators ring down slowly
    "nr_timesteps": 90_000,
    "max_cells": 12_000_000,       # simulate_ports' own default; 9.1 M on the asset tag
    "honor_copper_keepouts": True,  # SR-662 — inert on a fill-exported board (SR-712)
    # SR-2195: an antenna footprint's pads ARE radiator copper — the emitted
    # IFA's feed and short each begin as a pad (the net-tie footprint KiCad
    # needs to not call the antenna a short), and SWRA117D's radiator meets
    # its feed on a 0.5 mm pad. simulate_ports' own default leaves SMD pads
    # undrawn; a gate that did would solve a disconnected arm.
    "draw_pads": True,
    # A short or stitching via no mesh line crosses is not in the solve; the 0.78 mm
    # cell of a sub-GHz verdict is wide enough to miss a 0.3 mm drill.
    "pin_via_lines": True,
    # SR-1095: the run length is measured, not assumed. The engine's own rule
    # is ≥3× the excitation; 4× leaves a resonator room to ring down after
    # the source stops. `nr_timesteps` is the floor, this is what raises it.
    "excitation_multiple": 4.0,
    # SR-1182: grade the board the FILE describes. KiCad writes `(loss_tangent …)`
    # in the stackup and the gate used to ignore it, so a board that says FR4
    # was verdicted on a board-shaped vacuum. `"stackup"` uses what the board
    # declares and falls back to lossless when it declares nothing; pass
    # `loss_tangent=0` for a deliberate lossless run.
    #
    # `constant_kappa` is the model, measured (SR-1183): over an antenna's window
    # all three coincide at f0 — which is where the verdict is graded — and it
    # gets the LEVEL right to ~1 %, where the dispersive fits carry a ~10 %
    # realized-loss bias. It also costs nothing next to a pole stack.
    "loss_tangent": "stackup",
    "dielectric_model": "constant_kappa",
    # SR-1345: grade real copper. A `.kicad_pcb` stackup declares copper
    # THICKNESS, not conductivity, so unlike tan δ there is no `"stackup"`
    # sentinel here — the default is a constant, annealed copper. Measured on
    # SR-744's 915 MHz fold (design/openems_1181_conductor_loss_2026-08-30.md):
    # PEC → σ moves the graded in-band |S11| 0.08 dB in the SAME direction as
    # the substrate (R walks toward the port) and η_rad 3.85 points, for no
    # solve-time cost. Pass `copper_conductivity_s_per_m=None` for a deliberate
    # PEC run; either way the sidecar's `loss_model` records which, and
    # `check_antenna_verdicts` reads a verdict measured on the other conductor
    # model as stale.
    "copper_conductivity_s_per_m": DEFAULT_COPPER_CONDUCTIVITY_S_PER_M,
}

#: Reasons that indict the RUN, not the antenna — a gate that refuses on
#: these is saying "measure again", and fab must not read it as "detuned".
VOID_RUN_MARKS = ("rig failure", "engine health")
#: #636: the board's match could not be read, so the antenna behind it was not graded.
_MATCH_GAP_MARK = "the board's match cannot be graded"
#: The two after them are of a good run that did not measure what was asked: a sweep that
#: stops short of the band, and a match that cannot be read (#636).
_RIG_REASON_MARKS = (*VOID_RUN_MARKS, SWEEP_GAP_MARK, _MATCH_GAP_MARK)


_C_MM_PER_S = 299_792_458e3
_AIR_KEYS = ("air_margin_mm", "z_air_above_mm", "z_air_below_mm")


def recipe_for(f0_hz: float, **overrides) -> dict[str, Any]:
    """The SR-651 recipe at ``f0_hz``: defaults, with the air margins scaled.

    The recipe's 30 mm of air is λ0/4 **at 2.45 GHz** — the frequency it was
    measured at. At 868 MHz λ0/4 is 86 mm, and an absorbing boundary a third
    of that from the radiator is the MUR-on-a-resonator failure the recipe
    exists to avoid (SR-744). Every air margin not given explicitly becomes
    ``max(recipe default, λ0/4)``; an explicit override is honoured as given.
    """
    knobs = {**RECIPE_DEFAULTS, **overrides}
    quarter = 0.25 * _C_MM_PER_S / float(f0_hz)
    for key in _AIR_KEYS:
        if key not in overrides or overrides[key] is None:
            knobs[key] = max(RECIPE_DEFAULTS[key], quarter)
    # SR-2274: the CELL scales with f0 the way the air does (see
    # :func:`verdict_cell_mm`); an explicit cell is honoured as given.
    if overrides.get("resolution_mm") is None:
        knobs["resolution_mm"] = verdict_cell_mm(f0_hz)
    return knobs


#: SR-2274 — the verdict CELL scales with the verdict wavelength, like the air.
#: The recipe's 0.30 mm is λ0/408 at 2.45 GHz, where it was measured; at
#: 915 MHz the same millimetres are λ0/1092 on a board three times the size
#: inside three times the air, and the budget refuses before solving
#: (22.45 M and 26.1 M cells against 12 M on the SR-2184 sub-GHz boards, so
#: brief E got no verdict in two attempts and brief D's agent re-meshed by
#: hand). The SR-2189 mesh bias is ``k × (cell − 0.30) / (L + H)`` with the
#: resonant length ``L + H ∝ λ0``: a cell fixed in mm is a bias that grows as
#: 1/f, a cell at a fixed fraction of λ0 holds it constant across bands.
#: N = 420 keeps every verdict at and above 2.38 GHz bit-identical — λ0/420
#: at 2.400 GHz is 0.297 mm, under the 0.30 mm floor — and gives 0.78 mm at
#: 915 MHz, 0.86 mm at 829 MHz. Metal edges stay resolved at any cell: the
#: mesher puts a line ON every edge plus thirds-rule straddles; the cell is
#: the pitch between them.
CELL_LAMBDA_FRAC = 420
#: Re-meshes the budget clamp may spend before giving up. Each is the
#: exporter plus the mesher's estimate — seconds, before any timestepping.
CELL_BUDGET_RETRIES = 3


def verdict_cell_mm(f0_hz: float, *, floor_mm: float | None = None) -> float:
    """The gate's cell at ``f0_hz``: ``max(floor, λ0 / CELL_LAMBDA_FRAC)``.

    ``floor_mm`` defaults to the recipe's 0.30 mm, so nothing above 2.38 GHz
    changes; below it the cell grows with the wavelength (SR-2274).
    """
    floor = RECIPE_DEFAULTS["resolution_mm"] if floor_mm is None else floor_mm
    return max(float(floor), _C_MM_PER_S / float(f0_hz) / CELL_LAMBDA_FRAC)


def mesh_cell_report(f0_hz: float, cell_mm: float, *, explicit: bool = False,
                     attempts: list | None = None) -> dict:
    """The ``mesh_cell`` block: the cell a verdict was read on, its λ0/cell
    ratio, the rule's cell, and whether the budget clamp coarsened past the
    rule — a CONTROL that fails when it did, so a reader sees at the top
    level that the mesh is coarser than the recipe meant (SR-2274)."""
    lam = _C_MM_PER_S / float(f0_hz)
    rule = verdict_cell_mm(f0_hz)
    cell = float(cell_mm)
    coarsened = cell > rule * (1.0 + 1e-9)
    return {
        "cell_mm": round(cell, 4),
        "lambda0_mm": round(lam, 3),
        "lambda_over_cell": round(lam / cell, 1),
        "rule": f"max({RECIPE_DEFAULTS['resolution_mm']:g} mm, λ0/{CELL_LAMBDA_FRAC})",
        "rule_cell_mm": round(rule, 4),
        "explicit": bool(explicit),
        "coarsened_past_rule": coarsened,
        "attempts": list(attempts or []),
        "control": {
            "name": "cell_at_rule",
            "passed": not coarsened,
            "note": (f"cell {cell:.4g} mm is the rule's (λ0/{lam / cell:.0f})"
                     if not coarsened else
                     f"cell {cell:.4g} mm (λ0/{lam / cell:.0f}) is coarser than "
                     f"the rule's {rule:.4g} mm (λ0/{CELL_LAMBDA_FRAC}): "
                     + ("set by the caller" if explicit else
                        "coarsened to fit the cell budget") +
                     " — the verdict is read on a coarser mesh than the "
                     "recipe was measured on"),
        },
    }


def _solve_within_budget(pcb_path: Path, port: dict, knobs: dict, *,
                         f0_hz: float, explicit_cell: bool,
                         signal_layer: str, ref_layer: str,
                         sim_dir: str | None) -> tuple[dict, dict]:
    """Run the one-port sweep; when the RULE's cell busts ``max_cells``,
    coarsen by the cube-root ratio and re-mesh, up to
    :data:`CELL_BUDGET_RETRIES` times (SR-2274). An explicit cell is never
    moved — the refusal names the automatic one instead. Returns
    ``(sim, mesh_cell)``; ``knobs['resolution_mm']`` is updated in place.
    """
    from .run import simulate_ports
    attempts: list[dict] = []
    for _ in range(CELL_BUDGET_RETRIES + 1):
        sim = simulate_ports(pcb_path, [port], signal_layer=signal_layer,
                             ref_layer=ref_layer, driven_port=0,
                             sim_dir=sim_dir, **knobs)
        est = sim.get("estimated_cells") if not sim.get("ok") else None
        attempts.append({"cell_mm": round(float(knobs["resolution_mm"]), 4),
                         "estimated_cells": est if est is not None
                         else (sim.get("mesh") or {}).get("estimated_cells"),
                         "fit": bool(sim.get("ok") or est is None)})
        if est is None or explicit_cell:
            break
        # Cells scale ~1/cell³ (air background is 5× the cell, so it scales
        # too); 5 % headroom so a borderline estimate does not need a third.
        ratio = max(1.0, (float(est) / float(knobs["max_cells"])) ** (1.0 / 3.0))
        knobs["resolution_mm"] = round(
            float(knobs["resolution_mm"]) * ratio * 1.05 + 0.005, 2)
    cell_report = mesh_cell_report(f0_hz, knobs["resolution_mm"],
                                   explicit=explicit_cell, attempts=attempts)
    if not sim.get("ok") and sim.get("estimated_cells") is not None:
        sim = {**sim, "error": (
            f"{sim.get('error')} — the gate's cell rule gives "
            f"{cell_report['rule_cell_mm']} mm at {f0_hz / 1e6:.0f} MHz "
            f"; " + ("pass resolution_mm=None to let the gate pick "
                            "and clamp it" if explicit_cell else
                            f"{len(attempts)} re-meshes did not fit "
                            f"max_cells={knobs['max_cells']:,}"))}
    return sim, cell_report


def pcb_sha256(pcb_path: Path | str) -> str:
    return hashlib.sha256(Path(pcb_path).read_bytes()).hexdigest()


def verdict_path_for(pcb_path: Path | str) -> Path:
    p = Path(pcb_path)
    return p.with_name(p.stem + VERDICT_SUFFIX)


def zin_path_for(pcb_path: Path | str) -> Path:
    p = Path(pcb_path)
    return p.with_name(p.stem + ZIN_SUFFIX)


def write_zin_sidecar(pcb_path: Path | str, antenna_ref: str, zf: dict, *,
                      z0: float, sha: str | None = None,
                      rig_reasons: list | None = None) -> Path:
    """Record the driven port's ``Z(f)`` (``{freq_hz, re, im}``) for
    ``antenna_ref`` beside the board (SR-2951), keyed like the verdict sidecar
    and stamped with the board's sha so a sweep of an edited board reads as
    stale. Rounded to 0.1 Hz / 0.1 mΩ: far below any grid or solver error.

    #636: ``sha`` is the board's hash from BEFORE the solve (``None`` hashes it
    now), so a board saved meanwhile reads as stale. ``rig_reasons`` is why the
    run cannot be trusted, empty when it can."""
    path = zin_path_for(pcb_path)
    doc: dict = {"schema": ZIN_SCHEMA, "antennas": {}}
    if path.exists():
        try:
            old = json.loads(path.read_text())
            if isinstance(old, dict) and isinstance(old.get("antennas"), dict):
                doc = old
        except (OSError, ValueError):
            pass
    doc["antennas"][antenna_ref] = {
        "pcb_sha256": sha or pcb_sha256(pcb_path),
        "z0_ohm": float(z0),
        **({} if rig_reasons is None else {"rig_reasons": list(rig_reasons)}),
        "recorded_at": time.time(),
        "freq_hz": [round(float(x), 1) for x in zf["freq_hz"]],
        "re": [round(float(x), 4) for x in zf["re"]],
        "im": [round(float(x), 4) for x in zf["im"]],
    }
    path.write_text(json.dumps(doc, separators=(",", ":")))
    return path


def load_zin_sweep(pcb_path: Path | str, antenna_ref: str) -> dict | None:
    """The gate's recorded ``Z(f)`` for ``antenna_ref`` (SR-2951) as
    ``{freq_hz, z, z0_ohm, rig_reasons, pcb_sha256, stale}`` (numpy arrays,
    ``z`` complex), or ``None`` when the board has no record of it. ``stale`` is
    True when the board is not the one that was solved. ``rig_reasons`` (#636)
    is empty for a usable run and ``None`` on a record that does not say."""
    path = zin_path_for(pcb_path)
    try:
        rec = json.loads(path.read_text())["antennas"][antenna_ref]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return {"freq_hz": np.asarray(rec["freq_hz"], dtype=float),
            "z": np.asarray(rec["re"], dtype=float)
                 + 1j * np.asarray(rec["im"], dtype=float),
            "z0_ohm": rec.get("z0_ohm"),
            "rig_reasons": rec.get("rig_reasons"),
            "pcb_sha256": rec.get("pcb_sha256"),
            "stale": rec.get("pcb_sha256") != pcb_sha256(pcb_path)}


def default_band_hz(f0_hz: float, *, half_width_pct: float = 2.0) -> list:
    """A ±2 % band when the spec declares none — narrower than any real
    radio band, so a caller that wants the gate to mean something should
    declare one (2.400-2.4835 GHz for BLE is ±1.7 %)."""
    return [f0_hz * (1.0 - half_width_pct / 100.0),
            f0_hz * (1.0 + half_width_pct / 100.0)]


def _feature_text(c: dict) -> str:
    return (f"({c['kind']}, R = {c.get('r_ohm', float('nan')):.1f} Ω) sits at "
            f"{c['f_hz']/1e9:.4f} GHz — {c['detuning_pct']:+.1f} %")


def _pick_resonance(candidates: list, f0_hz: float) -> tuple:
    """``(resonance, nearest_feature)`` of a cold sweep (#359).

    ``nearest_feature`` is the candidate of any kind closest to f0: what the
    tolerance grades. ``resonance`` is where the antenna radiates, by the
    tuner's cold rule (:func:`~.farfield._port_resonance`): a genuine |S11|
    dip (``REAL_DIP_DB`` or deeper) outranks any Im(Z) crossing, however close
    to f0 the crossing is. MEASURED: a 12.5 Ω crossing at −4.6 % was reported
    over the sweep's only dip at +12.6 %, the wrong sign for a retune.

    Two refinements on that rule, for a sweep read without the tuner's
    tracking. The dip must stand ``DIP_PROMINENCE_DB`` clear on both sides
    inside the sweep: on the LoRa fixtures |S11| slides to −14 dB at +37 %
    against the end of the window, while the mode the tuner followed over five
    arms is the 3 Ω crossing at −6.5 %. And of several genuine dips the one
    nearest f0 is taken: the deepest can be the counterpoise's. With no
    genuine dip the nearest feature stands, as the gate is not told the
    feed's mode.
    """
    if not candidates:
        return None, None
    rows = [{**c, "detuning_pct": round(100.0 * (c["f_hz"] - f0_hz) / f0_hz, 2)}
            for c in candidates]
    dips = [c for c in rows if c["kind"] == "s11_minimum"
            and c["s11_db"] <= REAL_DIP_DB
            and c["prominence_db"] >= DIP_PROMINENCE_DB]

    def off(c: dict) -> float:
        return abs(c["f_hz"] - f0_hz)

    return min(dips or rows, key=off), min(rows, key=off)


def antenna_verdict(
    freq_hz, re_z_ohm, im_z_ohm, *,
    f0_hz: float,
    band_hz: list | None = None,
    z_ref_ohm: float = 50.0,
    s11_max_db: float = DEFAULT_S11_MAX_DB,
    resonance_tol_pct: float = DEFAULT_RESONANCE_TOL_PCT,
    feature_band_hz: list | None = None,
) -> dict:
    """Grade a one-port sweep — pure arithmetic, no solver.

    Returns ``{passed, reasons, s11, coverage, resonance, nearest_feature,
    candidates, band_hz, f0_hz, thresholds}``. ``reasons`` is empty exactly
    when it passed; ``coverage`` (SR-2192) is the band's covered / uncovered
    spans at the bar. ``resonance`` is the |S11| dip when there is a genuine
    one, and its ``detuning_pct`` is what a retune corrects; the tolerance
    grades ``nearest_feature``, the feature of any kind closest to f0 (#359),
    so a wide match whose dip is further off than the tolerance still passes.
    A feature inside ``feature_band_hz`` is on target whatever the tolerance (#924).
    """
    f = np.asarray(freq_hz, dtype=float)
    z = np.asarray(re_z_ohm, dtype=float) + 1j * np.asarray(im_z_ohm,
                                                              dtype=float)
    if f.size < 3 or f.size != z.size:
        msg = "a sweep needs ≥ 3 matching frequency / impedance samples"
        raise ValueError(msg)
    band = list(band_hz) if band_hz else default_band_hz(f0_hz)
    lo, hi = float(min(band)), float(max(band))
    s11 = (z - z_ref_ohm) / (z + z_ref_ohm)
    with np.errstate(divide="ignore"):
        s11_db = 20.0 * np.log10(np.maximum(np.abs(s11), 1e-12))
    re_z, im_z = np.real(z), np.imag(z)

    reasons: list[str] = []
    # The run grade first (SR-583's order): a passive port returning more than
    # it was offered voids every number below.
    s11_max_all = float(np.max(s11_db))
    passive_ok = bool(s11_max_all <= ONE_PORT_PASSIVITY_MAX_DB)
    if not passive_ok:
        reasons.append(
            f"rig failure: |S11| reaches {s11_max_all:+.2f} dB on a passive "
            f"port — the run is not trustworthy (port, mesh or convergence)")

    # #636: a band swept in part is graded on that part and not passed.
    if gap := sweep_gap([f[0], f[-1]], [lo, hi]):
        reasons.append(gap)
    in_band = (f >= lo) & (f <= hi)
    if not np.any(in_band):
        if not gap:
            reasons.append(f"the sweep {SWEEP_GAP_MARK} {_band_text([lo, hi])}: its step leaves "
                           "no point in it, so narrow f_min_hz / f_max_hz or widen the band")
        s11_band_max = s11_at_f0 = None
    else:
        s11_band_max = float(np.max(s11_db[in_band]))
        k0 = int(np.argmin(np.abs(f - f0_hz)))
        s11_at_f0 = float(s11_db[k0])
        if s11_band_max > s11_max_db:
            worst = float(f[in_band][int(np.argmax(s11_db[in_band]))])
            reasons.append(
                f"in-band |S11| reaches {s11_band_max:+.2f} dB at "
                f"{worst/1e9:.4f} GHz — above the declared "
                f"{s11_max_db:+.1f} dB bar across "
                f"{lo/1e9:.4f}-{hi/1e9:.4f} GHz")

    # Every feature in the window, of every kind: the gate is a cold
    # measurement and the feed decides which kind the fundamental shows as.
    crossings = _im_z_crossings(f, re_z, im_z)
    candidates = _resonance_candidates(f, s11_db, re_z, im_z, crossings,
                                       "series")
    candidates += [{**c, "kind": "im_z_anti_crossing"}
                   for c in crossings if c["kind"] == "anti"]
    candidates.sort(key=lambda c: c["f_hz"])
    resonance, nearest = _pick_resonance(candidates, f0_hz)
    if nearest:
        on_target = feature_band_hz and any(
            feature_band_hz[0] <= c["f_hz"] <= feature_band_hz[1] for c in candidates)
        if (100.0 * abs(nearest["f_hz"] - f0_hz) / f0_hz > resonance_tol_pct
                and not on_target):
            other = ("" if nearest["f_hz"] == resonance["f_hz"] else
                     f"; the nearest feature of any kind {_feature_text(nearest)}")
            reasons.append(
                f"resonance {_feature_text(resonance)} from "
                f"{f0_hz/1e9:.4f} GHz{other}, outside ±{resonance_tol_pct:g} %")
    else:
        reasons.append(
            f"no resonance feature anywhere in {f[0]/1e9:.4g}-"
            f"{f[-1]/1e9:.4g} GHz — the structure is not resonating (a "
            f"shorted or missing radiator reads exactly like this)")

    # SR-2192: the band graded as a brief reads it — covered / uncovered spans
    # at the bar with interpolated edges — shared with the IFA tuner.
    # `bandwidth_at_bar_hz` is the contiguous span around the in-band
    # minimum with its edges beside it, over the whole sweep: the margin past
    # the band is in it (#287).
    coverage = band_coverage(f, s11_db, bar_db=s11_max_db, band_hz=[lo, hi])
    bw_hz = coverage["bandwidth_at_bar_hz"]

    return {
        "passed": not reasons,
        "reasons": reasons,
        "f0_hz": f0_hz,
        "band_hz": [lo, hi],
        "thresholds": {"s11_max_db": s11_max_db,
                       "resonance_tol_pct": resonance_tol_pct,
                       "z_ref_ohm": z_ref_ohm},
        "s11": {
            "in_band_max_db": (round(s11_band_max, 2)
                               if s11_band_max is not None else None),
            "at_f0_db": round(s11_at_f0, 2) if s11_at_f0 is not None else None,
            "min_db": round(float(np.min(s11_db)), 2),
            "f_min_hz": float(f[int(np.argmin(s11_db))]),
            "bandwidth_at_bar_hz": bw_hz,
            "bandwidth_clipped_by_sweep": coverage["bandwidth_clipped_by_sweep"],
            "passive_ok": passive_ok,
            "max_db": round(s11_max_all, 3),
            # WHERE the sweep peaks: a passive-check excursion at a window
            # edge is under-integration or excitation roll-off, one at f0 is
            # the antenna (SR-744 — +0.79 dB at 868 MHz, at the edge).
            "f_max_db_hz": float(f[int(np.argmax(s11_db))]),
        },
        "coverage": coverage,
        "resonance": resonance,
        "nearest_feature": nearest,
        "candidates": candidates,
    }


def _loss_caveat(loss_model: dict | None,
                 stackup: str = "the board's declared stackup") -> str:
    """The substrate-loss caveat, told from what the solve DID (SR-593).

    The string used to say "lossless substrate unless the run declared loss"
    on every verdict — true, and useless: it left the reader to work out which
    case they were in, on the one axis where the answer is an upper bound.
    Now the lossless case says so flatly, and a lossy one names the model and
    the tan δ it actually held across the window.
    """
    lm = loss_model or {}
    if not (lm.get("loss_tangent") and lm["loss_tangent"] > 0):
        declared = lm.get("declared_loss_tangent")
        # SR-1182: name the direction BOTH ways. "Efficiency is an upper bound"
        # is the half that happens to be conservative; the half that is not is
        # that loss adds series resistance, so on an under-matched antenna —
        # the common sub-GHz case — it walks R TOWARD the port and a lossless
        # solve grades |S11| HARDER than reality. Measured on the SR-744 fold:
        # η_rad 0.999 vs 0.870, but |S11| at f0 0.67 dB deeper WITH loss and
        # 19 % more bandwidth. And |S11| is what this gate grades.
        tail = ("efficiency and bandwidth are UPPER BOUNDS, and the |S11| this "
                "gate GRADES is biased the other way: loss walks R toward the "
                "port, so an under-matched antenna is graded harder than "
                "reality (a wrong REFUSE) and an over-matched one easier (a "
                "wrong PASS)")
        if declared:
            return (f"LOSSLESS substrate although the board DECLARES tan δ "
                    f"{declared:g} — {tail}")
        return (f"LOSSLESS substrate (the board declares no loss tangent) "
                f"— {tail}")
    profile = lm.get("tan_delta_profile") or {}
    src = (stackup
           if lm.get("declared_loss_tangent") == lm["loss_tangent"]
           else "the recipe")
    caveat = profile.get("caveat")
    if caveat:
        return f"substrate loss from {src}: {caveat}"
    return (f"substrate loss from {src}: tan δ {lm['loss_tangent']:g} via "
            f"{lm.get('dielectric_model')}")


def _conductor_sigma(loss_model: dict | None) -> float | None:
    """The conductivity a solve's ``loss_model`` says its copper had, or
    ``None`` for PEC (SR-1345).

    Reads both sidecar shapes: ``simulate_ports`` (via ``export_to_csxcad``)
    records ``copper: "PEC" | "ConductingSheet"`` beside the σ, ``simulate_ifa``
    records ``pec_conductor``. A block with neither — every verdict recorded
    before SR-1345 — was PEC, because that is all the gate could ask for.
    """
    lm = loss_model or {}
    # SR-1613: "PEC (engine fell back …)" is PEC too — the run's model, not the ask.
    if lm.get("pec_conductor") is True or str(lm.get("copper", "")).startswith("PEC"):
        return None
    sigma = lm.get("copper_conductivity_s_per_m")
    return float(sigma) if (sigma is not None and sigma > 0) else None


def _with_conductor_model(loss_model: dict | None, knobs: dict) -> dict:
    """The solve's ``loss_model`` with the conductor half made explicit (SR-1345).

    ``simulate_ports`` reports the σ the export actually drew (``copper`` +
    ``copper_conductivity_s_per_m``) — read off the solve, not asserted. The
    recipe is the fallback only for a solver that reported no conductor key
    at all. ``pec_conductor`` is added so the ports and IFA sidecars carry the
    same two conductor keys and one reader serves both.
    """
    lm = dict(loss_model or {})
    if not any(k in lm for k in
               ("copper_conductivity_s_per_m", "copper", "pec_conductor")):
        lm["copper_conductivity_s_per_m"] = knobs.get(
            "copper_conductivity_s_per_m")
    sigma = _conductor_sigma(lm)
    lm["copper_conductivity_s_per_m"] = sigma
    lm["pec_conductor"] = sigma is None
    return lm


def _conductor_caveat(loss_model: dict | None) -> str:
    """The conductor-loss caveat, told from what the solve DID (SR-1345), and —
    since SR-1613 — from what the ENGINE did, which is not always what the
    export asked for."""
    sigma = _conductor_sigma(loss_model)
    fell_back = _fallback_caveat(loss_model)
    if fell_back:
        return fell_back
    if sigma is None:
        return ("PEC copper (copper_conductivity_s_per_m=None) — "
                "efficiency is an UPPER BOUND for a second reason, and the "
                "|S11| this gate GRADES is biased the same way as on a "
                "lossless substrate (measured 0.08 dB on a folded IFA): an "
                "under-matched antenna is graded harder than reality")
    return (f"conductor loss: copper sigma {sigma:g} S/m as a skin-effect "
            f"ConductingSheet at the stackup's copper thickness"
            + ("; vias are PEC by policy"
               if str((loss_model or {}).get("vias", "")).startswith("PEC") else "")
            + ("; magnitude: the export-path sheet read 0.61-0.88x the "
               "strip+ground reference on the coupon and is not "
               "mesh-converged - the loss effect may be under-stated "
               "~1.1-1.6x"
               if (loss_model or {}).get("conductor_caveat") else ""))


#: SR-1822, measured on the SR-744/SR-1345 915 MHz fold at 0.6 mm
#: (design/openems_1822_sheet_vs_slab_2026-11-28.md): the in-band max |S11|
#: of the 2-D sheet and the 3-D slab drawings, both PEC, at the gate's z mesh
#: and with z refined (copper split in two, core in six), and how far each
#: moved under that refinement. The two models CROSS — neither is z-converged.
GEOMETRY_SPREAD_DB = 0.26
GEOMETRY_Z_SHIFT_DB = 0.23


def _geometry_caveat(loss_model: dict | None) -> list[str]:
    """Which copper geometry the verdict was drawn with (SR-1822), or nothing
    for a record that does not say (the IFA rig, pre-SR-1822 sidecars).

    Lossy copper is a 2-D sheet on each layer's dielectric-facing plane
    (SR-1613); PEC copper is a 3-D slab one 35 µm z cell thick. At 0.6 mm the
    two read 0.16 dB apart, and refining z moves each by ~0.2 dB in OPPOSITE
    directions until they sit 0.26 dB apart the other way — so a verdict
    within ~0.3 dB of the bar is decided by the mesh, not by the copper.
    """
    geom = str((loss_model or {}).get("copper_geometry") or "")
    if geom.startswith("2-D sheet"):
        drawn = "2-D sheets on each layer's dielectric-facing plane, vias 3-D PEC"
    elif geom.startswith("3-D slab"):
        drawn = "3-D slabs, one z cell per copper layer"
    else:
        return []
    return [(f"copper geometry: {drawn}. Sheet and slab bracket each "
             f"other under z refinement (spread {GEOMETRY_SPREAD_DB:g} dB, "
             f"each moved ~{GEOMETRY_Z_SHIFT_DB:g} dB on a folded IFA at "
             f"0.6 mm): an in-band max within ~0.3 dB of the bar is a mesh "
             f"call, not a verdict")]


def _fallback_caveat(loss_model: dict | None) -> str | None:
    """The caveat when declared lossy copper fell back to PEC in the engine
    (SR-1613), or ``None`` when it did not."""
    fb = (loss_model or {}).get("copper_engine_fallback") or {}
    if not fb.get("primitives") and not fb.get("lines"):
        return None
    if fb.get("full"):
        req = (loss_model or {}).get("copper_conductivity_requested_s_per_m")
        return (f"PEC copper IN EFFECT: the run requested copper sigma "
                f"{req:g} S/m but openEMS graded every ConductingSheet primitive "
                f"as PEC — efficiency is an UPPER BOUND and the |S11| "
                f"this gate grades carries the PEC bias (0.08 dB on a folded "
                f"IFA)" if req else
                "PEC copper IN EFFECT: openEMS graded every ConductingSheet "
                "primitive as PEC")
    return (f"conductor loss only PARTLY applied: openEMS graded "
            f"{fb.get('primitives')} of {fb.get('of')} ConductingSheet "
            f"primitive(s) as PEC — efficiency is optimistic by the "
            f"loss those primitives would have carried")


def _surroundings_caveat(bodies: dict | None) -> str:
    """What the solve had around the board, and what a simulation is worth."""
    if not bodies:
        return ("FDTD in free space: not the enclosure, not a hand, not a coin "
                "cell - a simulated resonance is a design aid, not a VNA")
    names = ", ".join(sorted({b["name"].partition(".")[0] for b in bodies["drawn"]}))
    return (f"FDTD with these bodies around the board: {names} - simple shapes and "
            "typical materials, and the parts on the board are not drawn - a "
            "simulated resonance is a design aid, not a VNA")


def _dropped_copper(health: dict, pcb_path, antenna_ref: str, *,
                    matched: bool) -> tuple[list[str], list[str]]:
    """``(reasons, warnings)`` for the primitives openEMS discarded (SR-2624).

    The engine drops a primitive that owns no cell and exits clean; the
    synthesizer has led its control checks with that since SR-991, and the gate
    read it into ``engine_health`` and never looked. A dropped primitive is a
    piece of the board the solve did not contain, so it voids the verdict
    (an ``engine health`` reason, so ``refused_on`` is ``rig``) — except on
    nets behind a matched board's reference plane, which the gate cascades
    rather than solves (:func:`~.ifa_lumped_match.behind_plane_nets`): those
    are recorded, not refused. The exporter no longer draws a pad (SR-2624)
    or a via's annular pad (SR-3029) that lies wholly inside other copper, the
    two benign sources measured: no drop is excused here by its name."""
    dropped = list(health.get("dropped_primitives") or [])
    mask_notes = ([(f"openEMS found no cell for {', '.join(health['dropped_mask'])}: a strip or "
                    f"an opening of the solder mask narrower than the mesh, so the mask is not "
                    f"in the solve there; the copper under it is")]
                  if health.get("dropped_mask") else [])
    if not dropped:
        return [], mask_notes
    behind: set = set()
    if matched:
        from .export_geometry import _sanitize
        from .ifa_lumped_match import behind_plane_nets
        behind = {f"metal_{_sanitize(n)}" for n in behind_plane_nets(pcb_path, antenna_ref)}
    voids = [d for d in dropped if d.split(" ", 1)[0] not in behind]
    kept = [d for d in dropped if d not in voids]
    reasons = ([(f"engine health: openEMS dropped {', '.join(voids)} — copper on the board "
                 f"that owned no cell, so the solve was not of this board and its "
                 f"S-parameters are not trusted")] if voids else [])
    notes = ([(f"openEMS dropped {', '.join(kept)} behind the match's reference plane; "
               f"the parts are cascaded on the port's sweep, so this copper is not part "
               f"of the graded one-port")] if kept else [])
    return reasons, notes + mask_notes


def _set_window(knobs: dict, band: list, f0_hz: float, f_min_hz: float | None,
                f_max_hz: float | None) -> str | None:
    """Put the sweep window in ``knobs``: the caller's ends, else the recipe's. Returns
    why it cannot answer for ``band`` (#636), before a solve is spent on it."""
    # The sweep window is the tuner's (band_span 0.45): 0.55–1.45 × f0. Wider
    # reaches past the excitation's support, where |S11| = |ref|/|inc| is a
    # ratio of two nothings — MEASURED (SR-744, 915 MHz gate at 0.4 × f0):
    # +2.24 dB at the low edge on a passive port, refusing a −15.5 dB match.
    knobs["f_min_hz"] = f_min_hz if f_min_hz is not None else 0.55 * f0_hz
    knobs["f_max_hz"] = f_max_hz if f_max_hz is not None else 1.45 * f0_hz
    gap = sweep_gap([knobs["f_min_hz"], knobs["f_max_hz"]], band)
    if gap is None:
        return None
    return (f"{gap}. Put f0_hz near the middle of the band "
            f"({sum(band) / 2e9:.4g} GHz) or widen f_min_hz / f_max_hz")


def _board_match(pcb_path, antenna_ref: str, matching: Any) -> dict:
    """What the board says about the match it carries (#636): the ``problems`` that leave
    it ungradable and the ``warnings`` that do not. Of a board whose match was not asked
    for, only the parts on the feed that no tag names."""
    from .ifa_lumped_match import board_match_findings
    found = board_match_findings(pcb_path, antenna_ref)
    if isinstance(matching, str) and matching.strip().lower() == "board":
        return found
    return {"problems": [], "warnings": found["untagged"]["warnings"]}


def _board_changed(pcb_path, sha: str) -> list[str]:
    """#636: a reason when the file is not the one the solve started from."""
    if pcb_sha256(pcb_path) == sha:
        return []
    return [("rig failure: the board file changed during the solve, so the sweep and the "
             "match read after it are not of one board — run the gate again")]


def void_reasons(reasons: list) -> list[str]:
    """The reasons that say the run itself cannot be trusted."""
    return [r for r in reasons if any(mark in r for mark in VOID_RUN_MARKS)]


def _graded_reasons(verdict: dict, problems: list) -> list[str]:
    """The sweep's reasons. With ``problems`` in the board's match (#636) the sweep is
    the port's without it, so what it says of the antenna is not said of the board."""
    if not problems:
        return verdict["reasons"]
    return [f"{_MATCH_GAP_MARK}: {p} (the figures are the port's without it)"
            for p in problems] + [
        r for r in verdict["reasons"] if any(mark in r for mark in _RIG_REASON_MARKS)]


def _rule_reasons(rules: dict) -> list[str]:
    out = []
    for name, r in (rules.get("rules") or {}).items():
        if r.get("status") == "fail":
            out.append(f"static rule {name} FAILED — {r.get('note') or r.get('cite', name)}")
    return out


def _pad_stack(pcb_path, signal_layer: str, parts_model: str) -> tuple | None:
    """``(eps_r, h_mm)`` under the match's pads (#82), read only when used."""
    if parts_model == "ideal":
        return None
    from .run_board import _dielectric_gap
    return _dielectric_gap(pcb_path, signal_layer)


def _real_part_warning(lumped: dict | None) -> list:
    """#82: one warning naming a REAL-PART SENSITIVE match, else none."""
    rp = ((lumped or {}).get("block") or {}).get("real_part") or {}
    if not rp.get("sensitive"):
        return []
    return [(f"REAL-PART SENSITIVE ({rp['parts_model']}, report-only — the verdict "
             f"is the ideal grade): {'; '.join(rp['triggers'])}")]


def antenna_gate(
    pcb_path: Path | str,
    *,
    antenna_ref: str,
    f0_hz: float,
    port: dict | None = None,
    band_hz: list | None = None,
    s11_max_db: float = DEFAULT_S11_MAX_DB,
    resonance_tol_pct: float = DEFAULT_RESONANCE_TOL_PCT,
    signal_layer: str = "F.Cu",
    ref_layer: str = "B.Cu",
    f_min_hz: float | None = None,
    f_max_hz: float | None = None,
    rules_only: bool = False,
    write_verdict: bool = True,
    sim_dir: str | None = None,
    matching: Any = "board",
    parts_model: str = "ideal",
    stackup: Any = gate_stackup.BOARD,
    corners: bool = False,
    also_bands: list | None = None,
    enforce_corners: bool = False,
    **recipe,
) -> dict:
    """Run the whole loop on one antenna and return the verdict.

    ``port`` is the one-port feed site (``{"at": [x, y], "width_mm", "axis"}``)
    on the feed line where a reference plane still exists — the SR-651 recipe's
    placement note. ``rules_only=True`` runs the static rules and stops (no
    solver, ~1 s); the verdict is then ``passed=None`` with
    ``stage="rules"``. Recipe knobs default to :data:`RECIPE_DEFAULTS`; pass
    any ``simulate_ports`` keyword to override one.

    ``matching`` (SR-2415): ``"board"`` (default) applies the L network the
    board carries for this antenna (footprints tagged ``Antenna_Match_Of``,
    as ``emit_ifa_board(lumped_match=…)`` writes them) as ideal lumped
    elements at the port and grades the MATCHED sweep — ``match`` says
    ``"lumped"``, ``passed`` / ``s11`` / ``coverage`` are the matched
    figures and ``bare`` keeps the raw port's; a string like
    ``"1.5 nH series, 0.33 pF shunt"`` (source → antenna) applies that;
    ``None`` grades the bare feed. A bare board reports ``match: "none"``.
    ``parts_model="typical_0402"`` (#82) grades that match again with real
    0402 parts and the board's pads beside it (``lumped_match.real_part``,
    report-only: ``passed`` stays the ideal grade; a warning names a
    ``REAL-PART SENSITIVE`` match).

    ``stackup`` (#717) is the laminate graded: ``"board"``, the file's, or a fab
    profile's published one (:func:`.gate_stackup.fab_laminate`), solved on a copy of
    the board. ``corners=True`` grades that at the fab's tolerances too
    (:mod:`.gate_corners`); one that fails is a warning, ``passed`` the nominal verdict (#893).
    ``enforce_corners`` (#968), or the project's own: it refuses, and so does one not run.
    A project file that cannot be read is an error, before any solve (#981).

    ``also_bands`` (#924) grades more bands on the same solve (:mod:`.gate_bands`).
    """
    pcb_path = Path(pcb_path)
    band = list(band_hz) if band_hz else default_band_hz(f0_hz)
    ask = {"f0_hz": f0_hz, "band_hz": band, "s11_max_db": s11_max_db,
           "resonance_tol_pct": resonance_tol_pct}
    more = gate_bands.asks(also_bands, ask)
    required, unread = gate_corners.asked(pcb_path, enforce_corners)
    laminate = gate_stackup.fab_laminate(pcb_path, stackup)
    at_corners = gate_corners.models(pcb_path, laminate) if corners else None
    # `solved` is the file the rules and the solver read the laminate from
    solved, stack = gate_stackup.solved_board(pcb_path, laminate)
    rules = antenna_keepout_report(solved, antenna_ref=antenna_ref)
    rules_skipped = [name for name, r in (rules.get("rules") or {}).items()
                     if r.get("status") == "skipped"]
    geometry = rules.get("geometry") or {}
    subject_found = geometry.get("radiator_bbox") is not None
    report: dict = {
        "ok": True,
        "pcb": str(pcb_path),
        "pcb_sha256": pcb_sha256(pcb_path),
        "antenna_ref": antenna_ref,
        "f0_hz": f0_hz,
        "band_hz": band,
        # #717: which laminate this is a verdict on, and at which corners of it.
        "stackup": stack,
        "corners": at_corners,
        **({gate_corners.REQUIRED: True} if required else {}),
        # #82: refused here, before any solve, when it names no model.
        "parts_model": check_parts_model(parts_model),
        "thresholds": {"s11_max_db": s11_max_db,
                       "resonance_tol_pct": resonance_tol_pct},
        "rules": {name: {k: r.get(k) for k in ("status", "cite")}
                  for name, r in (rules.get("rules") or {}).items()},
        # SR-2195: a rule that could not find its subject is not a pass, and a
        # reader of the top level must not have to open every rule to learn
        # that three of four never ran.
        "rules_skipped": rules_skipped,
        "subject": {"antenna_ref": antenna_ref, "found": subject_found,
                    "radiator_bbox": geometry.get("radiator_bbox"),
                    "radiator_graphics": geometry.get("radiator_graphics")},
        "rule_findings": rules.get("findings", []),
        # SR-3500: a board that declares no mask (KiCad's default thickness with
        # no epsilon_r included) is graded on bare copper, and says so.
        "warnings": [*rules.get("warnings", []), *board_bare_warnings(pcb_path),
                     *([unread] if unread else [])],
        **gate_bands.pending(ask, more),
    }
    reasons = _rule_reasons(rules)
    # SR-2442: the port the board was solved at — the synthesizer writes it on
    # the radiator footprint (or, before that, in the sidecar beside the
    # board) — so a caller never has to guess it, and a guessed one shows.
    from .ifa_result_view import port_from_board
    board_port = port_from_board(pcb_path, antenna_ref)
    report["board_port"] = board_port
    if not subject_found:
        # The designator owns no copper on this board: a typo, or a radiator
        # drawn as board-level graphics (the IFA emitter's boards before
        # SR-2195). The |S11| half can still be graded — a hand-drawn trace
        # antenna has no footprint to name — but the rule half did not run,
        # and the eval learned that only by opening every rule. Say it at
        # the top, where `passed` is read.
        n_rules = len(report["rules"])
        report["warnings"].insert(0, (
            f"antenna_ref {antenna_ref!r} matches no copper on the board: no "
            f"footprint with that designator owns copper graphics or pads, so "
            f"{len(rules_skipped)} of {n_rules} static rules had no subject "
            f"and were skipped ({', '.join(rules_skipped) or 'none'}) — any "
            f"PASS below is the |S11| half only. Pass the antenna footprint's "
            f"designator; a radiator drawn as board-level graphics must be "
            f"wrapped in a footprint (the boards openems_synthesize_ifa emits "
            f"carry it as 'AE1')"))
    if rules_only:
        gate_corners.summarised(at_corners, "rules_only: no solve was asked for")
        report["warnings"] += gate_corners.notes(report)
        report.update({"stage": "rules", "passed": None, "reasons": reasons,
                       "note": "static rules only — no openEMS verdict"})
        return report
    if unread:                  # #981: said before the solve, not after it
        return gate_corners.unread_stop(report, reasons, unread)
    port, no_port = _resolve_port(report, port, board_port)
    if no_port:
        return {**report, "ok": False, "stage": "rules", "passed": None,
                "reasons": reasons, "error": no_port}

    knobs = gate_bands.knobs_for(f0_hz, more, recipe)
    explicit_cell = recipe.get("resolution_mm") is not None
    report["mesh_floor"] = mesh_floor_check(
        knobs["min_gap_mm"], geometry.get("radiator_min_feature_mm"))
    if report["mesh_floor"]["warning"]:
        report["warnings"].append(report["mesh_floor"]["warning"])
    if short := gate_bands.set_window(knobs, ask, more, recipe, f_min_hz, f_max_hz):
        return {**report, "ok": False, "stage": "rules", "passed": None,
                "reasons": reasons, "error": short}
    board_match = _board_match(pcb_path, antenna_ref, matching)
    report["warnings"] += board_match["warnings"]

    rig = GateRun(
        pcb_path=pcb_path, sha=report["pcb_sha256"], antenna_ref=antenna_ref, port=port,
        signal_layer=signal_layer, ref_layer=ref_layer, explicit_cell=explicit_cell,
        matching=matching, parts_model=parts_model, problems=board_match["problems"],
        radiator_bbox=geometry.get("radiator_bbox"), knobs=knobs, sim_dir=sim_dir,
        ask=ask, more=more)
    sim, mesh_cell = rig.solve(solved, knobs, sim_dir)
    if not mesh_cell["control"]["passed"]:
        report["warnings"].append(mesh_cell["control"]["note"])
    if not sim.get("ok"):
        gate_corners.summarised(at_corners, "the nominal laminate was not solved")
        report["warnings"] += gate_corners.notes(report) if required else []
        return {**report, "ok": False, "stage": "solve", "passed": None,
                "reasons": reasons, "error": sim.get("error"),
                "recipe": knobs, "mesh_cell": mesh_cell}
    graded = rig.grade(solved, sim, knobs)
    verdict, lumped, omitted = graded["verdict"], graded["lumped"], graded["omitted"]
    reasons += graded["reasons"]
    report["warnings"] += graded["warnings"]
    # What loss the verdict was actually measured on (SR-593) — read off the
    # solve, not asserted. `simulate_ports` reports the substrate model and
    # the tan δ it presented across this sweep, and (SR-1345) the copper it
    # drew; the conductor half is normalised so both sidecar shapes agree.
    loss_model = _with_conductor_model(sim.get("loss_model"), knobs)
    report.update({
        "stage": "verdict",
        "passed": not reasons,
        "reasons": reasons,
        "refused_on": refused_on(reasons),
        "signal_layer": signal_layer, "ref_layer": ref_layer,
        "timestep_budget": sim.get("timestep_budget"),
        "s11": verdict["s11"],
        "coverage": verdict["coverage"],
        "resonance": verdict["resonance"],
        "nearest_feature": verdict["nearest_feature"],
        "candidates": verdict["candidates"],
        **({"bands": graded["bands"]} if more else {}),
        # SR-2415: which figure this verdict IS. `bare` is the raw port's
        # grade on a matched board, so a reader can tell the two apart.
        "match": "lumped" if lumped else "none",
        "lumped_match": lumped["block"] if lumped else None,
        "bare": lumped["bare"] if lumped else None,
        "match_warnings": board_match["warnings"],
        "passed_on": ("lumped" if lumped else "bare") if not reasons else None,
        "recipe": knobs,
        "port": port,
        "mesh": sim.get("mesh"),
        "mesh_cell": mesh_cell,
        "engine_health": sim.get("engine_health") or {},
        "sim_warnings": sim.get("warnings", []),
        # #636: the board's copper the export did not draw, by kind.
        "omitted_copper": omitted["record"],
        "sim_path": sim.get("sim_path"),
        "loss_model": loss_model,
        # SR-3305: the solder mask the solve drew over the board (the stackup's
        # declared one, as an effective-medium coat) or why it drew none.
        "solder_mask": sim.get("solder_mask"),
        "bodies": sim.get("bodies"),              # None = free space
        **({"farfield": sim["farfield"]} if sim.get("farfield") else {}),
        # Caveats a reader must carry with the number (SR-767 acceptance).
        "caveats": [
            _surroundings_caveat(sim.get("bodies")),
            _loss_caveat(loss_model, *([laminate.entry.name] if laminate else [])),
            *gate_bands.loss_caveat(loss_model, ask, more, knobs),
            _conductor_caveat(loss_model),
            *_geometry_caveat(loss_model),
            (f"mesh {knobs['resolution_mm']} mm (λ0/{mesh_cell['lambda_over_cell']:g}"
             f"{', coarser than the rule' if mesh_cell['coarsened_past_rule'] else ''})"
             f" / floor {knobs['min_gap_mm']} mm: features under the floor "
             f"are rasterized, not resolved"),
            *([] if at_corners else [gate_corners.NO_CORNERS]),
        ],
        "recorded_at": time.time(),
    })
    _corners_and_record(report, rig, at_corners, sim["z_in_freq_ohm"], write=write_verdict)
    return report


def _corners_and_record(report: dict, rig: GateRun, corners: dict | None, zf: dict, *,
                        write: bool) -> None:
    """Solve the corners of a laminate that passed, and write the sidecars. A corner takes
    as long as the nominal did, so the verdict so far is written before the first and
    after each."""
    reasons, required = report["reasons"], gate_corners.REQUIRED in report

    def record(verdict: dict) -> None:
        if write:
            _record_verdict(verdict, rig.pcb_path, rig.antenna_ref, zf,
                            float(rig.port.get("z0", 50.0)), void_reasons(reasons))

    def so_far() -> None:
        if not report["bodies"]:
            record(gate_corners.held(report, required))

    if corners and not reasons:
        so_far()
    gate_corners.solve(corners, rig.corner, done=so_far,
                       skip="the nominal laminate did not pass" if reasons else None)
    report.update(gate_corners.held(report, required))
    report["warnings"] += [*gate_corners.notes(report), *gate_vias.notes(report, rig.pcb_path)]
    record(report)


def _record_verdict(report: dict, pcb_path, antenna_ref: str, zf: dict, z0: float,
                    rig_reasons: list) -> None:
    """Write the sidecars fab reads, unless something surrounded the board: they
    are keyed on the board alone, so a housed result must not stand in for it."""
    if report["bodies"]:
        report["warnings"].append(
            "solved with bodies around the board: not recorded as the board's verdict")
        return
    report["zin_path"] = str(write_zin_sidecar(
        pcb_path, antenna_ref, zf, z0=z0, sha=report["pcb_sha256"], rig_reasons=rig_reasons))
    report["verdict_path"] = str(write_verdict_sidecar(pcb_path, report))


#: SR-2304: the largest CFL floor, as a fraction of the radiator's narrowest
#: trace, that leaves the meander drawn as it is. MEASURED on brief D's
#: 14-limb fold (0.5 mm trace): at 0.10 (ratio 0.2) every limb edge stays
#: within 0.07 mm and the verdict reproduces (33 %); at 0.25 (ratio 0.5) the
#: limbs mesh 17 % narrow to 42 % wide, the dip moves −33 MHz at the rule
#: cell, and at a 0.5 mm cell the band coverage goes from 40 % to 0 %.
MESH_FLOOR_MAX_FRACTION = 0.25


def mesh_floor_check(min_gap_mm: float, min_feature_mm: float | None) -> dict:
    """Is the mesh's CFL floor fine enough for the radiator it grades (SR-2304)?

    The floor merges mesh lines closer than ``min_gap_mm``, so it can move a
    copper edge by up to that much. Against a trace a few floors wide that
    redraws the antenna. A warning, not a refusal: the board is not wrong, the
    rig may be. ``min_feature_mm`` None (no rectangular radiator graphics) is
    reported as unchecked."""
    if not min_feature_mm:
        return {"min_gap_mm": min_gap_mm, "min_feature_mm": None,
                "fraction": None, "max_fraction": MESH_FLOOR_MAX_FRACTION,
                "checked": False, "warning": None}
    frac = min_gap_mm / min_feature_mm
    warn = None
    if frac > MESH_FLOOR_MAX_FRACTION + 1e-9:
        warn = (f"mesh floor min_gap_mm={min_gap_mm:g} is {frac:.0%} of the "
                f"radiator's narrowest trace ({min_feature_mm:g} mm); above "
                f"{MESH_FLOOR_MAX_FRACTION:.0%} the floor can move trace edges "
                f"by a large share of their width, so the solve grades a "
                f"redrawn antenna. On a 0.5 mm meander a 0.25 floor moved the "
                f"dip 4 % and, at a 0.5 mm cell, took coverage from 40 % to "
                f"0 %. Use min_gap_mm <= "
                f"{MESH_FLOOR_MAX_FRACTION * min_feature_mm:.3g}")
    return {"min_gap_mm": min_gap_mm, "min_feature_mm": min_feature_mm,
            "fraction": round(frac, 3), "max_fraction": MESH_FLOOR_MAX_FRACTION,
            "checked": True, "warning": warn}


def _resolve_port(report: dict, port: dict | None,
                  board_port: dict | None) -> tuple[dict | None, str | None]:
    """The port the verdict solves at (SR-2442): the caller's, else the one
    the board carries. Records ``port_source`` and, for a caller's port on a
    board that knows its own, ``port_offset_mm`` — a warning past one feed
    width. Returns ``(port, error)``; ``error`` is set when there is none.
    """
    from .ifa_result_view import port_offset_mm
    known = (board_port or {}).get("port")
    if port is None and known:
        report["port_source"] = board_port["source"]
        return dict(known), None
    if port is None:
        note = (board_port or {}).get("note")
        return None, (
            "a one-port feed site is required for the openEMS verdict "
            "(port={'at': [x, y], 'width_mm': w, 'axis': 'x'|'y'}) — or pass "
            "rules_only=True. The board openems_synthesize_ifa emits carries "
            "its port (Antenna_Port_* on the radiator footprint; "
            "its result's board.port is the same site); this board does not"
            + (f" — {note}" if note else ""))
    report["port_source"] = "caller"
    if known:
        off = port_offset_mm(port, known)
        report["port_offset_mm"] = off
        if off > float(known.get("width_mm") or 0.0):
            report["warnings"].append(
                f"port {list(port['at'])} is {off} mm from the port the board "
                f"was solved at {list(known['at'])} (from the "
                f"{board_port['source']}; one feed width is "
                f"{known.get('width_mm')} mm) — a port moved along the feed "
                f"leaves a stub between it and the solved plane and grades a "
                f"different network (round 3 A, 5 mm up the feed, read "
                f"-9.94 dB where the board's port read -14.68 dB); pass "
                f"port=None to use the board's")
    return port, None


def write_verdict_sidecar(pcb_path: Path | str, report: dict) -> Path:
    """Record ``report`` for ``report['antenna_ref']`` beside the board.

    One sidecar per board, keyed by antenna reference, so a two-antenna board
    keeps both verdicts. Everything but the bulky sweep data is kept.
    """
    path = verdict_path_for(pcb_path)
    doc: dict = {"schema": VERDICT_SCHEMA, "antennas": {}}
    if path.exists():
        try:
            old = json.loads(path.read_text())
            if isinstance(old, dict) and isinstance(old.get("antennas"), dict):
                doc = old
        except (OSError, ValueError):
            pass
    keep = {k: v for k, v in report.items()
            if k not in ("candidates", "rule_findings", "sim_warnings")}
    doc["antennas"][report["antenna_ref"]] = keep
    path.write_text(json.dumps(doc, indent=1, default=str))
    return path


def _declared_tan_delta(pcb_path: Path) -> float | None:
    """The tan δ the board's stackup declares, or ``None`` (issue SR-1182)."""
    if not pcb_path.exists():
        return None
    try:
        from silkrein.analysis.analysis.impedance import parse_stackup
        vals = [sl.loss_tangent for sl in parse_stackup(pcb_path)
                if sl.kind == "dielectric" and sl.loss_tangent
                and sl.loss_tangent > 0]
    except (OSError, ValueError):
        return None
    return max(vals) if vals else None


#: "Use the gate's current default" — resolved at CALL time, so a test that
#: patches :data:`RECIPE_DEFAULTS` is seen, and so the stale rule and the
#: recipe cannot drift apart.
_GATE_DEFAULT = object()


def _loss_model_stale(recorded: dict, declared: float | None, *,
                      copper_conductivity_s_per_m: Any = _GATE_DEFAULT,
                      ) -> str | None:
    """Is a recorded verdict's loss model still what the gate would use?
    (issues SR-1182 substrate, SR-1345 conductor)

    Returns the staleness reason, or ``None`` when the verdict is current.

    The sidecar is keyed by board SHA-256 and f0, so before this a **recipe**
    change left every stored verdict looking current — including the change
    from "lossless" to "the laminate the board declares", which moves the very
    |S11| the gate grades. A verdict recorded before `loss_model` existed at
    all carries no key and is treated as lossless, because that is what it was.

    The conductor side (SR-1345) compares the σ the verdict was measured on
    against ``copper_conductivity_s_per_m`` — the gate's own
    :data:`RECIPE_DEFAULTS` unless given — so a PEC verdict is not silently
    comparable to a lossy-copper one. A block with no conductor key was PEC.
    The substrate reason wins when both are stale: it is the larger term
    (0.61 dB vs 0.08 dB on the SR-744 fold).
    """
    lm = recorded.get("loss_model") or {}
    used = lm.get("loss_tangent")
    used = used if (used and used > 0) else None
    if used == declared or (used is None and declared is None):
        return _conductor_model_stale(lm, copper_conductivity_s_per_m)
    if used is None:
        return (f"the recorded verdict was measured on a LOSSLESS substrate "
                f"but the board declares tan δ {declared:g} — the "
                f"|S11| it graded is biased, re-run the gate")
    if declared is None:
        return (f"the recorded verdict used tan δ {used:g} but the board now "
                f"declares no loss tangent — re-run the gate")
    return (f"the recorded verdict used tan δ {used:g}, the board declares "
            f"{declared:g} — re-run the gate")


def _conductor_model_stale(loss_model: dict, sigma_now: Any) -> str | None:
    """The conductor half of :func:`_loss_model_stale` (SR-1345)."""
    if sigma_now is _GATE_DEFAULT:
        sigma_now = RECIPE_DEFAULTS["copper_conductivity_s_per_m"]
    now = (float(sigma_now) if (sigma_now is not None and sigma_now > 0)
           else None)
    used = _conductor_sigma(loss_model)
    unapplied = _conductor_unapplied(loss_model) if now is not None else None
    if unapplied:
        return unapplied
    if used is None and now is None:
        return None
    # Floats through a JSON round trip: compare with a tolerance, not `==`.
    if used is not None and now is not None and math.isclose(
            used, now, rel_tol=1e-6):
        return None
    if used is None:
        return (f"the recorded verdict was measured on PEC copper but the "
                f"gate now grades copper sigma = {now:g} S/m — the |S11| "
                f"it graded is biased, re-run the gate")
    if now is None:
        return (f"the recorded verdict used copper sigma = {used:g} S/m but the "
                f"gate now grades PEC copper — re-run the gate")
    return (f"the recorded verdict used copper sigma = {used:g} S/m, the gate "
            f"grades {now:g} S/m — re-run the gate")


def _conductor_unapplied(loss_model: dict) -> str | None:
    """SR-1613: a lossy-copper record whose σ did not (fully) reach the solver —
    written before the engine log was read, or read and found to have fallen
    back. Against a σ gate either is stale: the |S11| was graded on PEC copper
    wherever the fallback hit, whatever the record's σ says."""
    from .conductor_model import predates_engine_check
    if predates_engine_check(loss_model):
        return ("the recorded verdict predates the engine-fallback check: its copper was drawn "
                "extruded, openEMS fell back to PEC on every sheet, so it was "
                "graded on PEC copper although it records a sigma — re-run "
                "the gate")
    fb = loss_model.get("copper_engine_fallback") or {}
    if fb.get("primitives") and not fb.get("full"):
        return (f"the recorded verdict's copper loss only partly reached the "
                f"solver: openEMS graded {fb['primitives']} of {fb.get('of')} "
                f"ConductingSheet primitive(s) as PEC — re-run the gate")
    return None


def _match_row(row: dict, v: dict) -> None:
    """SR-2415: say which figure a recorded verdict is — the bare port's or the
    port behind the L match the board carries — so fab and the eval grader
    can tell a lumped-matched PASS from a bare one."""
    lm = v.get("lumped_match") or {}
    row["match"] = v.get("match") or ("lumped" if lm.get("applied") else "none")
    if row["match"] != "lumped":
        return
    bare = v.get("bare") or {}
    row["bare_passed"] = bare.get("passed")
    nominal = v.get(gate_corners.REQUIRED)      # no corner grades the bare port: no pass
    row["passed_on"] = ("lumped" if v.get("passed")
                        else ("bare" if bare.get("passed") and not nominal else None))
    row["lumped_match"] = {"elements": lm.get("elements"), "parts": lm.get("parts"),
                           "source": lm.get("source")}
    parts = ", ".join(f"{e.get('label')} {e.get('role')}" for e in lm.get("elements") or [])
    whose = "the caller's match" if lm.get("source") == "caller" else "the board's L match"
    row["detail"] = (f"{row.get('detail')} — graded behind {whose} "
                     f"({parts}); bare port "
                     f"{'passed' if bare.get('passed') else 'refused'}"
                     f"{' on the nominal laminate' if nominal else ''}")


def _recorded_health_misses(v: dict) -> list[str]:
    """Why a recorded verdict's ``engine_health`` fails the run-health rule
    the gate applies today (#257, #284) — empty when it passes. A ``rising``
    tail recorded without ``tail_slope_db`` (a compact record from before
    #283) cannot be checked against the 18 dB line, so it is a reason too.
    A record with no ``engine_health`` at all (hand-built — the report
    :func:`antenna_gate` writes always carries one) has nothing to re-grade
    and keeps its status."""
    health = v.get("engine_health")
    if not health:
        return []
    misses = engine_misses(health, refuse_no_evidence=True)
    if (not misses and health.get("verdict") == "rising"
            and health.get("tail_slope_db") is None):
        misses = [("a rising tail recorded without its slope (tail_slope_db) "
                   "— the 18 dB line cannot be checked")]
    return misses


def _same_match(was: list, now: list) -> bool:
    from .ifa_lumped_match import VALUE_TOL_FRAC
    return len(was) == len(now) and all(
        a.get("role") == b.get("role") and a.get("kind") == b.get("kind")
        and math.isclose(a.get("value_si") or 0.0, b.get("value_si") or 0.0,
                         rel_tol=VALUE_TOL_FRAC)
        for a, b in zip(was, now, strict=True))


def _recorded_match_stale(v: dict, pcb_path: Path) -> str | None:
    """#636: a PASS graded behind a match — the board's, a caller's or none — that is not
    the one the board carries as it is read today, or when that cannot be graded. A match
    graded value for value as the board's untagged parts make it stands. So does a record
    that does not say which match it graded."""
    if v.get("match") is None:
        return None
    now = _board_match(pcb_path, v.get("antenna_ref"), "board")
    if now["problems"]:
        return f"{_MATCH_GAP_MARK}: " + "; ".join(now["problems"])
    was = (v.get("lumped_match") or {}).get("elements") or []
    is_now = (now["network"] or {}).get("elements") or []
    if _same_match(was, is_now) or (
            not is_now and _same_match(was, now["untagged"]["elements"])):
        return None

    from .ifa_lumped_match import label_of

    def text(els):
        return ", ".join(f"{label_of(e['kind'], e['value_si'])} {e['role']}"
                         for e in els) or "no match"
    return (f"the recorded PASS graded {text(was)}, the board carries {text(is_now)}"
            + "".join(f" ({w})" for w in now["warnings"]))


def _band_fault(band: Any) -> str | None:
    """#636: why a declared ``band_hz`` is not a band, ``None`` for a good or absent one."""
    good = band is None or (
        isinstance(band, (list, tuple)) and len(band) == 2 and band[0] != band[1]
        and all(isinstance(f, (int, float)) and not isinstance(f, bool)
                and 0 < f < math.inf for f in band))
    return None if good else (f"the spec's band_hz {band!r} is not a [low, high] pair in Hz, "
                              "so the recorded PASS cannot be held to it: correct the spec")


def _recorded_pass_stale(v: dict, declared_band, pcb_path: Path) -> str | None:
    """#636: why a recorded PASS does not answer for the antenna the spec declares:
    another band, a band swept in part, or another match. A record without the key
    in question keeps its status."""
    if fault := _band_fault(declared_band):
        return fault
    band = v.get("band_hz")
    if declared_band and band and (
            min(band) > min(declared_band) * (1 + 1e-6)
            or max(band) < max(declared_band) * (1 - 1e-6)):
        why = (f"the recorded PASS graded {_band_text(band)}, the spec declares "
               f"{_band_text(declared_band)}")
    elif (v.get("coverage") or {}).get("band_clipped_by_sweep"):
        why = "the recorded PASS is on a sweep that stops short of its band"
    else:
        why = _recorded_match_stale(v, pcb_path)
    return f"{why} — re-run the gate" if why else None


def _recorded_notes(v: dict, pcb_path: Path) -> list[str]:
    """What a current record asks a reader to know beside its status (#636)."""
    bar = (v.get("thresholds") or {}).get("s11_max_db")
    easy = v.get("passed") and bar is not None and bar > DEFAULT_S11_MAX_DB + 1e-9
    match = (v["match_warnings"] if "match_warnings" in v
             else _board_match(pcb_path, v.get("antenna_ref"), None)["warnings"])
    return [*gate_corners.notes(v), *gate_vias.notes(v, pcb_path),
            *([(f"passed at a bar of {bar:g} dB, easier than the gate's default "
                f"{DEFAULT_S11_MAX_DB:g} dB")] if easy else []),
            *gate_bands.easy_bars(v, DEFAULT_S11_MAX_DB), *gate_bands.loss_notes(v),
            *recorded_warnings(v.get("omitted_copper")), *match]


def check_antenna_verdicts(pcb_path: Path | str, antennas: list) -> dict:
    """What fab may assume about each declared antenna (SR-767).

    ``antennas`` is the spec's ``rf.antennas`` list — dicts with at least
    ``ref`` and ``f0_hz``. Per antenna: ``status`` is one of ``missing`` (no
    recorded verdict), ``stale`` (recorded for a different board file or a
    different target), ``rules_only`` (static rules ran, no solve),
    ``refused`` or ``passed``. ``ok`` is True only when every declared antenna
    has a current PASS.

    #636: a PASS is ``stale`` as well when its band does not hold the ``band_hz``
    the spec declares (or that is no band), when its sweep did not span its band, or
    when the match it graded, or none, is not what the board carries. A current
    record's ``warnings`` (an easy bar, copper the solve left out, the match's own,
    a tolerance corner that failed, vias solved as thin wires) do not change ``ok``. A
    record that such a corner refused, as the gate did for a day, stays ``refused`` until
    the gate is run again.

    #924: an entry may carry ``also_bands``, as the gate takes it; a PASS that did not
    grade one, or at an easier bar, is ``stale``. An antenna listed once for each of its
    bands is answered band by band.

    #968: a project that requires the tolerance corners has a recorded PASS without them
    ``refused``, and one with no current verdict in ``errors``; the recorded ones
    are checked whether or not ``antennas`` names them. A chip (``mpn``) never graded is exempt.
    A project file that cannot be read (#981) is held to the same, and named.
    """
    pcb_path = Path(pcb_path)
    sha = pcb_sha256(pcb_path) if pcb_path.exists() else None
    declared_tan_d = _declared_tan_delta(pcb_path)
    path = verdict_path_for(pcb_path)
    recorded = gate_corners.recorded_verdicts(path)
    asked, unread = gate_corners.asked(pcb_path)
    required = asked or unread is not None
    antennas = gate_corners.to_check(antennas, recorded, required)
    rows = []
    for a in antennas:
        ref = a.get("ref")
        f0 = a.get("f0_hz")
        must = required and (ref in recorded or not a.get("mpn"))
        row: dict = {"ref": ref, "f0_hz": f0, **({gate_corners.REQUIRED: True} if must else {})}
        v = gate_corners.held(gate_bands.answer_for(recorded.get(ref), a, antennas), must)
        if not v:
            row["status"] = "missing"
            row["detail"] = ("no recorded verdict — run openems_antenna_gate "
                             "on this board")
        elif v.get("pcb_sha256") != sha:
            row["status"] = "stale"
            row["detail"] = ("the recorded verdict is for a different board "
                             "file (SHA-256 mismatch) — re-run the gate")
        elif f0 and v.get("f0_hz") and abs(v["f0_hz"] - f0) > 1e-6 * f0:
            row["status"] = "stale"
            row["detail"] = (f"the recorded verdict targets "
                             f"{v['f0_hz']/1e9:.4f} GHz, the spec declares "
                             f"{f0/1e9:.4f} GHz — re-run the gate")
        elif v.get("passed") is None:
            # Before the loss-model comparison: a rules-only record was never
            # solved, so it has no loss model to be stale — "no verdict" is
            # the truthful label, and it warns just the same.
            row["status"] = "rules_only"
            row["detail"] = "static rules only — no openEMS verdict recorded"
        elif _loss_model_stale(v, tan_d := gate_stackup.graded_tan_delta(v, declared_tan_d)):
            # SR-1182: the sidecar is keyed by board SHA-256 and f0, so a change
            # to WHAT WAS SIMULATED was invisible — a verdict measured on a
            # lossless substrate and one measured on the board's declared
            # laminate are not comparable, and the older one is the flattering
            # direction on efficiency and the harsh one on |S11|. SR-1345: the
            # same for the copper — a PEC verdict against today's σ default.
            row["status"] = "stale"
            row["detail"] = _loss_model_stale(v, tan_d)
        elif v.get("passed") and _recorded_health_misses(v):
            # #284: a PASS recorded before the run-health rule (#257) was
            # graded on less of the engine's trace; re-grade it as recorded.
            row["status"] = "stale"
            row["detail"] = ("the recorded PASS does not meet today's run-health "
                             "rule: " + "; ".join(_recorded_health_misses(v))
                             + " — re-run the gate")
        elif v.get("passed") and (outdated := _recorded_pass_stale(
                v, a.get("band_hz"), pcb_path) or gate_bands.pass_stale(v, a)):
            row["status"] = "stale"
            row["detail"] = outdated
        elif v.get("passed"):
            row["status"] = "passed"
            bar = (v.get("thresholds") or {}).get("s11_max_db")
            row["detail"] = (f"in-band |S11| max {v.get('s11', {}).get('in_band_max_db')} dB"
                             f"{'' if bar is None else f' (bar {bar:g} dB)'}, "
                             f"resonance {((v.get('resonance') or {}).get('detuning_pct'))} %"
                             f"{gate_bands.passed_detail(v)}")
        else:
            row["status"] = "refused"
            row["detail"] = "; ".join(v.get("reasons") or ["refused"])
        if v:
            row["recorded"] = {k: v.get(k) for k in
                               ("passed", "s11", "resonance", "rules",
                                "recorded_at", "verdict_path", "match")
                               + (("bands",) if v.get("bands") else ())}
            _match_row(row, v)
        if row["status"] in ("passed", "refused") and (notes := _recorded_notes(v, pcb_path)):
            row["warnings"] = notes
        rows.append(row)
    unread_errors, unread_warnings = gate_corners.unread_says(rows, unread)
    return {
        "ok": bool(rows) and all(r["status"] == "passed" for r in rows),
        "verdict_path": str(path),
        "antennas": rows,
        "warnings": list(dict.fromkeys(
            unread_warnings + [f"antenna {r['ref']}: {r['status']} — {r['detail']}" for r in rows
             if r["status"] in ("missing", "stale", "rules_only")
             and not r.get(gate_corners.REQUIRED)]
            + [f"antenna {r['ref']}: {w}" for r in rows for w in r.get("warnings", [])])),
        "errors": unread_errors + [f"antenna {r['ref']}: REFUSED — {r['detail']}"
                                   for r in rows if r["status"] == "refused"]
                  + gate_corners.unanswered(rows, required, unread),
    }
