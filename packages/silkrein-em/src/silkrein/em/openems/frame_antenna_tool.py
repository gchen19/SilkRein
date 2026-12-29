"""The metal-frame antenna as two questions an agent can ask.

:func:`openems_frame_antenna` solves the metalwork once per port and grades
every tuner state; :func:`frame_antenna_states` re-grades other states, switches
or bands on the saved N-port in milliseconds, with no solver. The geometry and
the arithmetic are :mod:`.frame_antenna`'s; this module runs the engine, keeps
the files and shapes the answer.
"""
from __future__ import annotations

import json
import math
import shutil
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

import numpy as np

from . import frame_antenna as fa

__all__ = ["frame_antenna_states", "openems_frame_antenna", "solve_nport"]

NPORT_FILE = "frame_antenna_nport.npz"
STATES_FILE = "frame_antenna_states.json"
#: Cell as a fraction of the shortest wavelength, and its limits in mm. Measured
#: on a 150 x 72 mm phone: 2.5 mm against 1.4 mm moves resonances by up to 5 %,
#: either way, and on the 2-port case loses 13 % of the radiated power against 2 %.
#: At 1.4 mm that phone with its glass and battery is 1.2 M cells, 150-190 s a run.
CELL_LAMBDA_FRAC, CELL_MIN_MM, CELL_MAX_MM = 70, 0.8, 2.0
_BG = 5.0                                   # build_general_mesh's air pitch / cell
END_CRITERIA = 1e-4
N_FREQ = 401
F_LIMITS_HZ = (0.4e9, 7.2e9)
#: Samples of the Z(f) handed back: across the sweep, and across each band.
Z_SWEEP_POINTS, Z_BAND_POINTS = 41, 31
#: Beyond this many state combinations only the best few per band are returned.
MAX_INLINE_STATES, BEST_PER_BAND = 12, 3
#: An N-port off this reciprocity or gain is reported as not to be trusted.
RECIPROCITY_MAX, SINGULAR_MAX, EXCESS_MAX = 0.05, 1.03, 0.06

SCOPE = ("concept tool for slot position, feed point and tuner values: square "
         "corners, one solid chassis, lossless metal, no hand or head, no camera "
         "or speaker cut-outs, one coarse mesh. Not a handset sign-off")


def _check_bands(bands: Any) -> dict[str, tuple[float, float]]:
    if not isinstance(bands, dict) or not bands:
        msg = "bands must be {name: [f_low_hz, f_high_hz]}"
        raise ValueError(msg)
    out = {}
    for name, b in bands.items():
        ok = isinstance(b, (list, tuple)) and len(b) == 2 and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in b)
        if not ok or not F_LIMITS_HZ[0] <= b[0] < b[1] <= F_LIMITS_HZ[1]:
            msg = (f"bands[{name!r}] = {b!r}: need [low, high] in Hz within "
                   f"{F_LIMITS_HZ[0]:g} .. {F_LIMITS_HZ[1]:g}")
            raise ValueError(msg)
        out[str(name)] = (float(b[0]), float(b[1]))
    return out


def _check_bar(bar_db: Any) -> float:
    if isinstance(bar_db, bool) or not isinstance(bar_db, (int, float)) or not -30 <= bar_db < 0:
        msg = f"bar_db must be between -30 and 0, got {bar_db!r}"
        raise ValueError(msg)
    return float(bar_db)


def solve_knobs(bands: dict, cell_mm: float | None = None) -> dict:
    """The :func:`~.run_ports.simulate_ports` knobs for these bands: the cell
    from the shortest wavelength, the air from the longest."""
    lo, hi = min(b[0] for b in bands.values()), max(b[1] for b in bands.values())
    f_min, f_max = 0.85 * lo, 1.1 * hi
    if cell_mm is None:
        cell_mm = min(max(fa.C_MM / f_max / CELL_LAMBDA_FRAC, CELL_MIN_MM), CELL_MAX_MM)
    elif (isinstance(cell_mm, bool) or not isinstance(cell_mm, (int, float))
          or not 0.3 <= cell_mm <= 5.0):
        msg = f"cell_mm must be a number from 0.3 to 5, got {cell_mm!r}"
        raise ValueError(msg)
    # PML_8 on the air pitch, one cell clear, then a tenth of the longest wave
    air = 9.0 * _BG * cell_mm + 0.1 * fa.C_MM / lo
    return {"f_min_hz": f_min, "f_max_hz": f_max, "resolution_mm": round(cell_mm, 3),
            "air_margin_mm": air, "z_air_above_mm": air, "z_air_below_mm": air,
            "boundary": "PML_8", "min_gap_mm": 0.3, "n_freq": N_FREQ,
            "end_criteria": END_CRITERIA, "nr_timesteps": 120_000,
            "excitation_multiple": 4.0, "df_f0_hz": math.sqrt(lo * hi)}


def _incident_wave(sim_dir: Path, port: int, freq_hz: np.ndarray, z0: float) -> np.ndarray:
    """The complex wave into the driven port, from the engine's own probe files:
    the phase is what lets two runs' far fields be added."""
    from openEMS.ports import UI_data
    u = UI_data(f"port_ut_{port}", str(sim_dir), freq_hz).ui_f_val[0]
    i = UI_data(f"port_it_{port}", str(sim_dir), freq_hz).ui_f_val[0]
    return 0.5 * (np.asarray(u) + z0 * np.asarray(i))


def _column(sim: dict, k: int, n: int, z0: float) -> np.ndarray:
    """``S[:, k]`` of the run that drove port ``k``; the diagonal term off the
    unrounded Z(f)."""
    col = [10 ** (np.asarray(sim["s_db"][f"S{i + 1}{k + 1}"]) / 20)
           * np.exp(1j * np.radians(sim["s_deg"][f"S{i + 1}{k + 1}"])) for i in range(n)]
    zf = sim["z_in_freq_ohm"]
    z = np.asarray(zf["re"]) + 1j * np.asarray(zf["im"])
    col[k] = (z - z0) / (z + z0)
    return np.stack(col, axis=1)


def _loss_scale(exact_hz: float | None, bands: dict) -> dict:
    """How many times its real loss each band's plastic carries at band centre."""
    return {} if exact_hz is None else {"plastic_loss_scale": {
        name: round(exact_hz / (0.5 * (lo + hi)), 2) for name, (lo, hi) in bands.items()}}


def _has_loss_tangent(layout: fa.Layout) -> bool:
    mats = [b["material"] for b in layout.bodies]
    return any(m.get("tan_delta") if isinstance(m, dict) else m not in ("metal", "tissue")
               for m in mats)


def _misses(sim: dict) -> list[str]:
    """Why this run is not one to grade: the shared rule, and any body or port
    the mesh did not hold."""
    from .run_health import run_misses
    dropped = (sim.get("engine_health") or {}).get("dropped_primitives") or []
    return run_misses(sim) + [f"the mesh dropped {d}" for d in dropped]


def solve_nport(pcb: Path | str, layout: fa.Layout, *, bands: dict, workdir: Path | str,
                cell_mm: float | None = None, farfield: bool = True,
                simulate: Any = None) -> dict:
    """One engine run per port, assembled: ``{ok, freq_hz, s, fields, runs}``.

    ``s`` is made reciprocal (the mean of S and its transpose) after its error
    is recorded in ``quality``. ``fields`` is per volt of incident wave, at each
    band's centre. ``quality.plastic_loss_scale`` is how many times its real loss
    each band's plastic carries: the engine's conductivity is constant, exact at
    one frequency (the geometric middle of the bands), and errs as 1/f from it.
    ``simulate`` stands in for ``simulate_ports`` in a test."""
    from .board_farfield import FIELDS_FILE
    if simulate is None:
        from .run_ports import simulate_ports as simulate
    n, z0 = len(layout.ports), layout.ports[0]["z0"]
    centres = [0.5 * (lo + hi) for lo, hi in bands.values()]
    knobs = solve_knobs(bands, cell_mm)
    cols, e_th, e_ph, runs, angles = [], [], [], [], None
    for k in range(n):
        t0, sim_dir = time.monotonic(), Path(workdir) / f"port{k + 1}"
        sim_dir.mkdir(parents=True)
        sim = simulate(pcb, layout.ports, driven_port=k, bodies=layout.bodies,
                       mesh_keep=layout.keep, sim_dir=str(sim_dir),
                       farfield_hz=centres if farfield else None,
                       **knobs)
        if not sim.get("ok"):
            return {"ok": False, "error": f"the run driving port {k + 1} failed: "
                                          f"{sim.get('error')}", "runs": runs}
        cols.append(_column(sim, k, n, z0))
        if farfield:
            d = np.load(sim_dir / FIELDS_FILE.format(port=k + 1))
            inc = _incident_wave(sim_dir, k + 1, np.asarray(centres), z0)[:, None, None]
            e_th.append(d["e_theta"] / inc)
            e_ph.append(d["e_phi"] / inc)
            angles = (d["theta"], d["phi"])
        runs.append({"port": k + 1, "wall_s": round(time.monotonic() - t0, 1),
                     "cells": sim["mesh"].get("estimated_cells"),
                     "misses": _misses(sim)})
        shutil.rmtree(sim_dir, ignore_errors=True)
    s = np.stack(cols, axis=2)
    fields = None if not farfield else {
        "bands": list(bands), "freq_hz": np.asarray(centres), "theta": angles[0],
        "phi": angles[1], "e_theta": np.stack(e_th), "e_phi": np.stack(e_ph)}
    quality = fa.matrix_health(s)
    f = np.asarray(sim["freq_hz"], float)
    if fields is not None:
        quality["radiated_excess"] = fa.radiated_excess(
            fields, fa.interp_matrix(f, s, centres), z0)
    exact = knobs["df_f0_hz"] if _has_loss_tangent(layout) else None
    quality.update(_loss_scale(exact, bands))
    quality["trusted"] = (quality["reciprocity_error"] <= RECIPROCITY_MAX
                          and quality["max_singular_value"] <= SINGULAR_MAX
                          and quality.get("radiated_excess", 0.0) <= EXCESS_MAX
                          and not any(r["misses"] for r in runs))
    return {"ok": True, "freq_hz": f,
            "s": 0.5 * (s + np.swapaxes(s, 1, 2)), "z0": z0, "fields": fields,
            "quality": quality, "loss_exact_hz": exact, "runs": runs}


# --- the answer --------------------------------------------------------------

def _z_block(freq_hz: np.ndarray, gamma: np.ndarray, z0: float,
             bands: dict | None = None) -> dict:
    """Z(f) of the feed as ``{freq_hz, re, im}``: every solved point, or with
    ``bands`` a thinned sweep that keeps each band well sampled. Solved points
    only: a line drawn between 61 even ones was 0.1 off in gamma over a low band."""
    pick = np.arange(len(freq_hz))
    if bands is not None:
        last = len(freq_hz) - 1
        spans = [(0, last, Z_SWEEP_POINTS)] + [
            (max(0, int(np.searchsorted(freq_hz, lo, "right")) - 1),
             min(last, int(np.searchsorted(freq_hz, hi))), Z_BAND_POINTS)
            for lo, hi in bands.values()]
        pick = np.unique(np.concatenate(
            [np.linspace(a, b, min(n, b - a + 1)).round().astype(int) for a, b, n in spans]))
    g = gamma[pick]
    z = z0 * (1 + g) / (1 - g)
    return {"freq_hz": [round(float(v)) for v in freq_hz[pick]],
            "re": [round(float(v), 3) for v in z.real],
            "im": [round(float(v), 3) for v in z.imag]}


def _choose(rows: list[dict], bands: dict) -> dict:
    """The state that gets the most of the offered power into the antenna over
    each band, net of mismatch and of what the tuner burns, before any matching
    network at the feed."""
    out = {}
    for name in bands:
        best = max(rows, key=lambda r: r["bands"][name]["mean_to_antenna"])
        out[name] = {"state": best["state"], **best["bands"][name]}
    return out


def _shown(rows: list[dict], bands: dict) -> list[dict]:
    """All the rows when they are few, else the best of each band."""
    if len(rows) <= MAX_INLINE_STATES:
        return rows
    keep = {id(r) for name in bands for r in sorted(
        rows, key=lambda r: -r["bands"][name]["mean_to_antenna"])[:BEST_PER_BAND]}
    return [r for r in rows if id(r) in keep]


def _grade(nport: dict, tuners: list[dict], bands: dict, bar_db: float) -> tuple[dict, list[dict]]:
    freq_hz, z0, quality = nport["freq_hz"], nport["z0"], nport["quality"]
    rows = fa.state_table(freq_hz, nport["s"], tuners, bands, bar_db=bar_db,
                          fields=nport["fields"], z0=z0)
    chosen = _choose(rows, bands)
    picked, shown = {c["state"] for c in chosen.values()}, _shown(rows, bands)
    verdict = {
        "bar_db": bar_db, "chosen": chosen,
        # never a yes off a solve that failed its own checks
        "all_bands_covered": bool(quality["trusted"]
                                  and all(c["covered"] for c in chosen.values())),
        "states": [{k: v for k, v in r.items() if k != "gamma"} for r in shown],
        "z_in_freq_ohm": {r["state"]: _z_block(freq_hz, r["gamma"], z0, bands)
                          for r in rows if r["state"] in picked}}
    if len(shown) < len(rows):
        verdict["states_omitted"] = len(rows) - len(shown)
    if len(bands) > len(set(picked)) == 1 and len(rows) > 1:
        verdict["note"] = "one state wins every band: the tuner is not earning its place here"
    return verdict, rows


def _tuner_dicts(spec: fa.FrameSpec) -> list[dict]:
    return [{"label": f"t{i + 1}", "states": list(t.states), "switch": t.switch}
            for i, t in enumerate(spec.tuners)]


def _quality_warnings(quality: dict) -> list[str]:
    out = []
    if not quality["trusted"]:
        out.append("the N-port fails its own checks (see quality): re-run with a smaller "
                   "cell_mm before using any figure")
    out += [f"band {name!r} was solved with {k:g} x its plastics' real loss: its efficiency "
            f"is {'under' if k > 1 else 'over'}stated; solve that band on its own for the figure"
            for name, k in quality.get("plastic_loss_scale", {}).items()
            if not 0.8 <= k <= 1.25]
    return out


def _save(out_dir: Path, nport: dict, rows: list[dict], request: dict) -> dict:
    arrays = {"freq_hz": nport["freq_hz"], "s": nport["s"], "z0": np.array(nport["z0"]),
              "request": np.array(json.dumps(request)),
              "quality": np.array(json.dumps({**nport["quality"],
                                              "loss_exact_hz": nport["loss_exact_hz"]}))}
    for k, v in (nport["fields"] or {}).items():
        arrays[f"ff_{k}"] = np.asarray(v)
    np.savez_compressed(out_dir / NPORT_FILE, **arrays)
    ts = fa.write_touchstone(out_dir / f"frame_antenna.s{nport['s'].shape[1]}p",
                             nport["freq_hz"], nport["s"], nport["z0"])
    states = {r["state"]: _z_block(nport["freq_hz"], r["gamma"], nport["z0"])
              for r in rows}
    (out_dir / STATES_FILE).write_text(json.dumps(states), encoding="utf-8")
    return {"nport_npz": str(out_dir / NPORT_FILE), "touchstone": str(ts),
            "z_of_every_state": str(out_dir / STATES_FILE)}


def openems_frame_antenna(
    device: dict, frame: dict, feed: dict, bands: dict, cuts: list | None = None,
    tuners: list | None = None, grounds: list | None = None, extras: dict | None = None,
    bar_db: float = -6.0, cell_mm: float | None = None, efficiency: bool = True,
    out_dir: str | None = None, preview: bool = False,
) -> dict:
    """Simulate whether a phone-style metal-frame antenna covers these bands, and with which tuner
    state.

    The rim segment between two cuts radiates against the whole chassis. One
    FDTD run per port (feed + each tuner, at most 3; 1-4 min each to 2.7 GHz,
    more above), then every tuner state is circuit arithmetic. ``preview=True``
    checks and describes the geometry without solving: run it first.

    mm, seen from the screen. A place is ``{"side": "top"|"right"|"bottom"|"left",
    "at_mm": from the left end, or from the top end of a left/right side}``.
    - ``device`` ``{length_mm, width_mm, thickness_mm}``
    - ``frame`` ``{height_mm, width_mm, clearance_mm (rim to chassis; one number
      or per side), fill ("nylon_gf30", {eps_r, tan_delta}, null for air)}``
    - ``cuts`` ``[{side, at_mm, gap_mm=1.5}]``; ``grounds`` (rim-to-chassis straps)
      ``[{side, at_mm, width_mm=3}]``; ``feed`` ``{side, at_mm, width_mm=2}``.
      A segment with nothing on it is bonded to the chassis.
    - ``tuners`` ``[{side, at_mm, states: ["open", "short", "8.2nH", "1.5pF",
      {l_nh: 8.2, q: 30}], switch: {r_on_ohm, c_off_pf, q_l, q_c}}]``; named t1, t2
    - ``bands`` ``{name: [low_hz, high_hz]}``
    - ``extras`` ``{battery: {size_mm, center_mm, thickness_mm}, screen: {glass_mm,
      metal_inset_mm}, back_glass: {thickness_mm, material}}``, or true for each

    Returns per state the resonances and, per band, worst |S11|, covered fraction
    at ``bar_db``, efficiency at band centre and ``mean_to_antenna`` (power past
    mismatch and tuner loss, plastic loss still in it; it picks ``chosen``); the
    feed's ``z_in_freq_ohm`` in the chosen states, for a matching tool; ``quality``
    (``trusted``; ``radiated_excess`` is the error on an efficiency). ``out_dir``
    keeps the N-port for ``frame_antenna_states``. Concept level: see ``scope``.
    ``{ok: False, error}`` on bad input.
    """
    try:
        bar = _check_bar(bar_db)
        wanted = _check_bands(bands)
        spec = fa.parse_spec(device, frame, cuts, feed, tuners, grounds, extras)
        layout = fa.build_layout(spec)
        knobs = solve_knobs(wanted, cell_mm)
    except (ValueError, TypeError) as exc:
        return {"ok": False, "error": str(exc)}
    head = {"antenna": layout.antenna, "segments": layout.segments,
            "ports": ["feed", *(f"t{i + 1}" for i in range(len(spec.tuners)))],
            "warnings": list(layout.warnings), "scope": SCOPE}
    if spec.tuners:
        head["switches"] = {
            f"t{i + 1}": {**t.switch, **({} if raw.get("switch") else {"basis": fa.SWITCH_BASIS})}
            for i, (t, raw) in enumerate(zip(spec.tuners, tuners, strict=True))}
    if preview:
        return {"ok": True, "preview": True, **head, "runs_needed": len(layout.ports),
                "cell_mm": knobs["resolution_mm"],
                "bodies": [{k: b[k] for k in ("name", "x_mm", "y_mm", "z_mm", "material")}
                           for b in layout.bodies]}
    request = {"device": device, "frame": frame, "feed": feed, "cuts": cuts,
               "tuners": tuners, "grounds": grounds, "extras": extras,
               "bands": {k: list(v) for k, v in wanted.items()}}
    with tempfile.TemporaryDirectory(prefix="silkrein_frame_") as tmp:
        try:
            pcb = fa.write_coupon(spec, Path(tmp) / "coupon.kicad_pcb")
            if out_dir is not None:
                Path(out_dir).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return {"ok": False, "error": f"cannot write: {exc}"}
        nport = solve_nport(pcb, layout, bands=wanted, workdir=tmp, cell_mm=cell_mm,
                            farfield=efficiency)
    if not nport["ok"]:
        return {**nport, **head}
    verdict, rows = _grade(nport, _tuner_dicts(spec), wanted, bar)
    head["warnings"] += _quality_warnings(nport["quality"])
    out = {"ok": True, **verdict, **head, "quality": nport["quality"],
           "runs": nport["runs"], "cell_mm": knobs["resolution_mm"]}
    if out_dir is not None:
        try:
            out["files"] = _save(Path(out_dir), nport, rows, request)
        except OSError as exc:              # the solve is paid for: answer anyway
            out["warnings"].append(f"nothing was kept in out_dir: {exc}")
    return out


def _load(path: str) -> dict:
    with np.load(path, allow_pickle=False) as d:
        if not {"freq_hz", "s", "z0", "request", "quality"} <= set(d.files):
            msg = f"{path} is not a frame antenna N-port"
            raise ValueError(msg)
        fields = {k[3:]: d[k] for k in d.files if k.startswith("ff_")}
        if fields:
            fields["bands"] = [str(b) for b in fields["bands"]]
        return {"freq_hz": d["freq_hz"], "s": d["s"], "z0": float(d["z0"]),
                "fields": fields or None, "request": json.loads(str(d["request"])),
                "quality": json.loads(str(d["quality"]))}


def _check_swept(bands: dict, freq_hz: np.ndarray) -> None:
    f_lo, f_hi = float(freq_hz[0]), float(freq_hz[-1])
    for name, (lo, hi) in bands.items():
        if lo < f_lo or hi > f_hi:
            msg = (f"bands[{name!r}] is outside the solved sweep "
                   f"{f_lo / 1e9:.3f} .. {f_hi / 1e9:.3f} GHz")
            raise ValueError(msg)


def _states_override(saved: list | None, given: list | None) -> list[dict]:
    saved = saved or []
    if given is not None and (not isinstance(given, (list, tuple)) or len(given) != len(saved)):
        msg = f"tuners must be a list of {len(saved)}, one per tuner port that was solved"
        raise ValueError(msg)
    out = []
    for i, old in enumerate(saved):
        new, what = (given[i] if given is not None else {}) or {}, f"tuners[{i}]"
        if not isinstance(new, dict) or set(new) - {"states", "switch"}:
            msg = f"{what}: only 'states' and 'switch' can change without a new solve"
            raise ValueError(msg)
        out.append({"label": f"t{i + 1}",
                    "states": list(fa.parse_states(new.get("states", old["states"]), what)),
                    "switch": fa.parse_switch(new.get("switch", old.get("switch")),
                                              f"{what}.switch")})
    if math.prod(len(t["states"]) for t in out) > fa.MAX_COMBINATIONS:
        msg = f"more than {fa.MAX_COMBINATIONS} tuner state combinations"
        raise ValueError(msg)
    return out


def frame_antenna_states(nport_npz: str, tuners: list | None = None,
                         bands: dict | None = None, bar_db: float = -6.0) -> dict:
    """Find which tuner states cover the bands of a frame antenna already solved. No solver,
    instant.

    ``nport_npz`` is ``files.nport_npz`` of an ``openems_frame_antenna`` run
    with ``out_dir``. ``tuners`` is one entry per solved tuner port, in order:
    ``[{"states": ["open", "3.3nH", "0.8pF"], "switch": {"r_on_ohm": 1.2,
    "c_off_pf": 0.1, "q_l": 35, "q_c": 200}}]``; leave it, or either key, out to
    keep what was asked for in the solve. ``bands`` ``{name: [low_hz, high_hz]}``
    must lie inside the solved sweep. Moving the feed, a tuner, a cut or a strap
    needs a new solve.

    Returns ``chosen``, ``states``, ``z_in_freq_ohm`` as the solving tool does,
    with the ``quality`` and ``warnings`` of the solve they rest on.
    Efficiency is only known at the centres of the bands that were solved: a
    band with another name or other edges carries none. ``{ok: False, error}``
    on bad input.
    """
    try:
        bar, d = _check_bar(bar_db), _load(nport_npz)
        solved = {k: tuple(v) for k, v in d["request"]["bands"].items()}
        wanted = solved if bands is None else _check_bands(bands)
        _check_swept(wanted, d["freq_hz"])
        table = _states_override(d["request"]["tuners"], tuners)
    except (ValueError, TypeError, OSError, EOFError, zipfile.BadZipFile) as exc:
        return {"ok": False, "error": f"{exc}" or type(exc).__name__}
    quality, fields = d["quality"], d["fields"]
    quality.pop("plastic_loss_scale", None)
    quality.update(_loss_scale(quality.pop("loss_exact_hz"), wanted))
    if fields:                      # a band re-using a name with new edges has no centre
        fields["bands"] = [b if wanted.get(b) == solved.get(b) else None
                           for b in fields["bands"]]
    verdict, _rows = _grade(d, table, wanted, bar)
    return {"ok": True, **verdict, "switches": {t["label"]: t["switch"] for t in table},
            "quality": quality, "warnings": _quality_warnings(quality), "scope": SCOPE}
