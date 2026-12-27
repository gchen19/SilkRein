"""The MCP tools for matching an antenna: read the board's slots, pick the
parts, write them back.

``find_match_network`` → ``tune_antenna_match`` → ``apply_antenna_match`` is
the bench loop for a u.FL (or any) antenna: measure S11 at the slots, pick,
fit, measure again with ``installed`` saying what is now on the board. The
arithmetic is :mod:`.match_tuner`'s and the board reading :mod:`.match_board`'s;
this module checks what the caller passed and words the answer.
"""
from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path
from typing import NamedTuple

import numpy as np
from silkrein.analysis.authoring.touchstone import (
    read_touchstone,
    s_to_z,
    write_touchstone,
    z_to_s,
)

from . import match_tuner as mt
from .ifa_real_part import SRF_MARGIN

__all__ = ["antenna_to_touchstone", "apply_antenna_match", "find_match_network",
           "tune_antenna_match"]

_C_MM_PER_PS = 0.299792458
#: The stack :mod:`.ifa_real_part`'s parasitics were fitted on.
_REFERENCE_STACK = {"h_mm": 1.0, "eps_r": 4.4}
#: Murata B / J and Coilcraft J: ±0.1 pF or 5 %, ±0.1 nH or 5 %, the larger.
_TOLERANCE = {"c_pct": 5.0, "c_pf": 0.1, "l_pct": 5.0, "l_nh": 0.1}
#: Networks this close in delivered power are chosen between on tolerance.
_TIE_DB = 0.1
_N_SCREEN, _N_FINAL = 400, 4000
_DETUNE_PCT = 2.0
#: Sample spacing as a share of frequency: refused above, warned about above.
_STEP_MAX, _STEP_WARN = 0.05, 0.01
_LOSS_WARN_DB = 1.0
#: Half as much again as the largest inductor :mod:`.ifa_real_part` tabulates.
_L_MODELLED_H = 33e-9
#: Smallest and largest value a kit or a stack may state: outside them the
#: number is in the wrong unit (farads for pF, metres for mm).
_KIT_RANGE = {"C_pf": (0.01, 1e5), "L_nh": (0.05, 1e5)}
_H_RANGE_MM = (0.03, 10.0)
#: First comment of every ``.s1p`` written here; any other file is not replaced.
_S1P_MARK = "written by SilkRein"
_BODY_SIZE = re.compile(r"(?<!\d)(01005|0201|0402|0603|0805|1206)(?!\d)")


# ---------------------------------------------------------------------------
# reading the arguments
# ---------------------------------------------------------------------------

def _known(d: object, allowed: tuple | set | dict, what: str) -> dict:
    if not isinstance(d, dict):
        msg = f"{what} must be a dict, got {type(d).__name__}"
        raise TypeError(msg)
    unknown = sorted(str(k) for k in d if k not in allowed)
    if unknown:
        msg = (f"{what} has unknown key(s) {', '.join(unknown)}; "
               f"it takes {', '.join(sorted(allowed))}")
        raise ValueError(msg)
    return d


def _number(v: object, what: str, *, low: float = 0.0, strict: bool = True) -> float:
    ok = isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    if not ok or v < low or (strict and v == low):
        msg = f"{what} must be a number {'above' if strict else 'of at least'} {low:g}, got {v!r}"
        raise ValueError(msg)
    return float(v)


def _bands(bands_hz: object) -> list[tuple[float, float]]:
    rows = bands_hz
    if isinstance(rows, (list, tuple)) and rows and not isinstance(rows[0], (list, tuple)):
        rows = [rows]
    if not isinstance(rows, (list, tuple)) or not rows:
        msg = "bands_hz is [[low, high], ...] in Hz"
        raise ValueError(msg)
    out = []
    for r in rows:
        if not isinstance(r, (list, tuple)) or len(r) != 2:
            msg = f"a band is [low, high] in Hz, got {r!r}"
            raise ValueError(msg)
        lo, hi = (_number(v, "a band edge") for v in r)
        if hi <= lo or lo < 1e6:
            msg = f"band {r!r} must ascend and be in Hz (2.4 GHz is 2.4e9)"
            raise ValueError(msg)
        out.append((lo, hi))
    return sorted(out)


def _sweep_from_dict(d: dict) -> tuple:
    if "r" in d or "x" in d:
        _known(d, ("f0_hz", "r", "x"), "antenna")
        return ([_number(d.get("f0_hz"), "antenna.f0_hz")],
                [complex(_number(d.get("r"), "antenna.r"),
                         _number(d.get("x"), "antenna.x", low=-math.inf))])
    _known(d, ("freq_hz", "re", "im"), "antenna")
    cols = [np.atleast_1d(np.asarray(d.get(k), dtype=float)) for k in ("freq_hz", "re", "im")]
    if len({c.shape for c in cols}) != 1 or cols[0].ndim != 1 or not np.isfinite(cols).all():
        msg = "antenna needs freq_hz, re and im (ohms) as number lists of one length"
        raise ValueError(msg)
    return cols[0], cols[1] + 1j * cols[2]


def _sweep_from_file(path: Path, port: int | None) -> tuple:
    """``(freq_hz, z, warnings)``. A simulator's DC row and points that read as
    an exact open (a short antenna far below its band) have no impedance and
    are left out: a gap that matters is caught where the band is sampled."""
    if port is not None and (isinstance(port, bool) or not isinstance(port, int)):
        msg = f"antenna.port is a port number (1 or 2), got {port!r}"
        raise ValueError(msg)
    ts = read_touchstone(path)
    if ts["n_ports"] == 2 and port is None:
        msg = (f"{path.name} is a 2-port file: pass antenna={{'path': ..., 'port': 1}} to use "
               "that port's reflection, which is the antenna's only if the other port was "
               "not connected to it")
        raise ValueError(msg)
    k = 0 if port is None else port - 1
    if k not in range(ts["n_ports"]):
        msg = f"{path.name} has no port {port}"
        raise ValueError(msg)
    f, s = ts["freq_hz"], ts["s"][:, k, k]
    use = (f > 0) & (s != 1.0)
    if not use.any():
        msg = f"{path.name} reads as an open circuit (S11 = 1) at every frequency"
        raise ValueError(msg)
    n_open = int(((f > 0) & ~use).sum())
    note = f"{n_open} point(s) of {path.name} read S11 = 1 exactly, an open circuit: left out"
    return f[use], s_to_z(s[use], ts["z0_ohm"]), [note] if n_open else []


def _sweep_from_board(path: Path, antenna_ref: str | None) -> tuple:
    from .antenna_gate import load_zin_sweep
    if not path.is_file():
        msg = f"no board at {path.name}"
        raise ValueError(msg)
    if not antenna_ref:
        msg = "antenna_ref is needed to read an antenna's recorded sweep from a board"
        raise ValueError(msg)
    rec = load_zin_sweep(path, antenna_ref)
    if rec is None:
        msg = (f"{path.name} has no recorded impedance sweep of {antenna_ref!r}; solve it with "
               "openems_antenna_gate first, or pass a measured .s1p")
        raise ValueError(msg)
    notes = [(f"the board changed after {antenna_ref}'s sweep was recorded: this tunes the "
              "antenna as it was then")] if rec["stale"] else []
    return rec["freq_hz"], rec["z"], notes + _rig_notes(path, antenna_ref, rec)


def _rig_notes(path: Path, antenna_ref: str, rec: dict) -> list[str]:
    """Refuse a sweep of a run the gate refused as a bad rig (#636). A record made
    before it held the reasons goes by the verdict beside it."""
    from .antenna_gate import _recorded_health_misses, verdict_path_for, void_reasons
    reasons = rec.get("rig_reasons")
    if reasons is None:
        try:
            old = json.loads(verdict_path_for(path).read_text())["antennas"][antenna_ref]
        except (OSError, ValueError, KeyError, TypeError):
            old = {}
        # ``refused_on`` is 'antenna' as soon as one reason is, so the reasons are read too.
        reasons = void_reasons(old.get("reasons") or [])
        if not reasons and old.get("refused_on") != "rig":
            if ((old.get("passed") or old.get("refused_on") == "antenna")
                    and old.get("pcb_sha256") == (rec.get("pcb_sha256") or "")
                    and not _recorded_health_misses(old)):
                return []                              # graded on this board, and usable
            return [("the recorded sweep does not say whether its run was usable: rerun "
                     "openems_antenna_gate to know")]
        reasons = reasons or ["refused as a bad rig"]
    if reasons:
        msg = (f"the recorded sweep of {antenna_ref!r} is of a run the gate refused: "
               f"{'; '.join(reasons)}. Rerun openems_antenna_gate before tuning on it")
        raise ValueError(msg)
    return []


def _load_antenna(antenna: object, antenna_ref: str | None) -> tuple:
    """``(freq_hz, z_ohm, source, warnings)``, sorted and checked."""
    warnings: list = []
    if isinstance(antenna, dict) and "path" in antenna:
        _known(antenna, ("path", "port"), "antenna")
        path = Path(str(antenna["path"]))
        f, z, warnings = _sweep_from_file(path, antenna.get("port"))
        source = path.name
    elif isinstance(antenna, dict):
        f, z = _sweep_from_dict(antenna)
        source = "given impedance"
    elif isinstance(antenna, str) and antenna.lower().endswith(".kicad_pcb"):
        f, z, warnings = _sweep_from_board(Path(antenna), antenna_ref)
        source = f"{Path(antenna).name} sweep of {antenna_ref}"
    elif isinstance(antenna, str):
        f, z, warnings = _sweep_from_file(Path(antenna), None)
        source = Path(antenna).name
    else:
        msg = "antenna is a .s1p path, a .kicad_pcb path, or a dict of impedances"
        raise ValueError(msg)
    f, z = np.asarray(f, dtype=float), np.asarray(z, dtype=complex)
    if not f.size or (np.diff(f) <= 0).any() or not f[0] > 0:
        msg = "the antenna's frequencies must be a list that ascends from above zero"
        raise ValueError(msg)
    return f, z, source, warnings


def _extension(f, z, ext: dict | None, z0: float) -> tuple:
    """Move the reference plane towards the antenna: ``Γ·e^{+j2ωτ}``."""
    if ext is None:
        return z, None
    _known(ext, ("ps", "mm", "eps_eff", "loss_db"), "port_extension")
    if ("ps" in ext) == ("mm" in ext):
        msg = "port_extension takes the one-way delay as ps, or as mm with eps_eff"
        raise ValueError(msg)
    if "mm" in ext:
        if "eps_eff" not in ext:
            msg = "port_extension in mm needs eps_eff (2.1 for solid PTFE coax, about 3 for FR4)"
            raise ValueError(msg)
        eps = _number(ext["eps_eff"], "port_extension.eps_eff", low=1.0, strict=False)
        ps = _number(ext["mm"], "port_extension.mm", strict=False) * math.sqrt(eps) / _C_MM_PER_PS
    else:
        if "eps_eff" in ext:
            msg = "port_extension.eps_eff goes with mm, not with ps"
            raise ValueError(msg)
        ps = _number(ext["ps"], "port_extension.ps", strict=False)
    loss = _number(ext.get("loss_db", 0.0), "port_extension.loss_db", strict=False)
    g = z_to_s(z, z0) * np.exp(2j * 2 * np.pi * f * ps * 1e-12) * 10.0 ** (2.0 * loss / 20.0)
    return s_to_z(g, z0), {"one_way_ps": round(ps, 3), "one_way_loss_db": loss}


def _network_of(installed: object, slots: tuple) -> tuple:
    """Parts per slot from ``{slot: value}``; every slot must be stated."""
    given = _known(installed, slots, "installed")
    missing = [s for s in slots if given.get(s) is None]
    if missing:
        msg = (f"installed must state every slot of the footprint; missing {', '.join(missing)} "
               "('DNP' for an empty one)")
        raise ValueError(msg)
    parts = tuple(mt.parse_part(given[s]) for s in slots)
    _check_states(dict(zip(slots, parts, strict=True)))
    return parts


def _check_states(by_slot: dict, ref: str | None = None) -> None:
    for slot, p in by_slot.items():
        if mt.slot_role(slot) == "series" and p.kind == "DNP":
            msg = (f"{ref or slot} is in series with the antenna: empty, it disconnects it "
                   "(use '0R')")
            raise ValueError(msg)
        if mt.slot_role(slot) == "shunt" and p.kind == "0R":
            msg = f"{ref or slot} goes to ground: a 0R there shorts the feed (use 'DNP')"
            raise ValueError(msg)


def _check_sampling(f, z, bands: list, warnings: list) -> None:
    for lo, hi in bands:
        if lo < f[0] * (1 - 1e-9) or hi > f[-1] * (1 + 1e-9):
            msg = (f"the antenna's sweep covers {f[0] / 1e6:g}-{f[-1] / 1e6:g} MHz and not the "
                   f"whole band {lo / 1e6:g}-{hi / 1e6:g} MHz")
            raise ValueError(msg)
        a, b = np.searchsorted(f, lo, "right") - 1, np.searchsorted(f, hi, "left")
        step = float(np.max(np.diff(f[max(a, 0):b + 1]))) / lo
        text = (f"the sweep is {step * 100:.1f} % of frequency between samples in "
                f"{lo / 1e6:g}-{hi / 1e6:g} MHz")
        if step > _STEP_MAX:
            msg = f"{text}: too coarse to interpolate an antenna (at most {_STEP_MAX * 100:g} %)"
            raise ValueError(msg)
        if step > _STEP_WARN:
            warnings.append(f"{text}; a narrow resonance between two samples would not be seen")
        near = (f >= lo * 0.999) & (f <= hi * 1.001)
        near[max(a, 0):b + 1] = True
        if not (z[near].real > 0).all():
            msg = (f"the antenna's resistance is not positive in {lo / 1e6:g}-{hi / 1e6:g} MHz "
                   "(|S11| of 0 dB or more): check the calibration, the port extension and "
                   "`installed`")
            raise ValueError(msg)


# ---------------------------------------------------------------------------
# wording the answer
# ---------------------------------------------------------------------------

def _interp(f, z, at) -> np.ndarray:
    return np.interp(at, f, z.real) + 1j * np.interp(at, f, z.imag)


def _r(v, n: int = 2) -> float:
    return round(float(v), n)


class _Problem:
    """The antenna on the search grid, and how a network reads on it."""

    def __init__(self, f, z, bands: list, rig: mt.Rig, bar_db: float) -> None:
        self.f, self.z, self.bands, self.rig, self.bar_db = f, z, bands, rig, bar_db
        self.point = f.size == 1
        self.grid = f if self.point else mt.band_grid(bands)
        self.z_grid = z if self.point else _interp(f, z, self.grid)

    def _rows(self) -> list[slice]:
        if self.point:
            return [slice(0, 1)]
        n = self.grid.size // len(self.bands)
        return [slice(k * n, (k + 1) * n) for k in range(len(self.bands))]

    def grade(self, slots: tuple, parts: tuple) -> dict:
        e = mt.evaluate(self.grid, self.z_grid, slots, parts, self.rig)
        bands = []
        for band, s in zip(self.bands, self._rows(), strict=True):
            k = int(np.argmax(e["s11_db"][s]))
            bands.append({
                "band_hz": list(band), "s11_worst_db": _r(e["s11_db"][s][k]),
                "s11_worst_f_hz": round(float(self.grid[s][k])),
                "delivered_worst_db": _r(e["delivered_db"][s].min(), 3),
                "network_loss_max_db": _r(e["loss_db"][s].max(), 3),
                "meets_bar": bool(e["s11_db"][s].max() <= self.bar_db)})
        return {"delivered_worst_db": min(b["delivered_worst_db"] for b in bands),
                "s11_worst_db": max(b["s11_worst_db"] for b in bands),
                "meets_bar": all(b["meets_bar"] for b in bands), "bands": bands}

    def detuned(self, slots: tuple, parts: tuple) -> float | None:
        """Worst delivered power with the antenna ±``_DETUNE_PCT`` off, or
        ``None`` where the sweep does not reach that far past a band."""
        lo, hi = self.grid.min(), self.grid.max()
        d = _DETUNE_PCT / 100.0
        if self.point or lo / (1 + d) < self.f[0] or hi / (1 - d) > self.f[-1]:
            return None
        return min(_r(mt.evaluate(self.grid, _interp(self.f, self.z, self.grid / (1 + s)),
                                  slots, parts, self.rig)["delivered_db"].min(), 3)
                   for s in (-d, d))


def _limits(pb: _Problem) -> list[dict]:
    """Per band, the antenna's Q and the best |S11| a lossless network of any
    order could hold (Bode-Fano, one resonance)."""
    if pb.point:
        return []
    out = []
    for lo, hi in pb.bands:
        fc = math.sqrt(lo * hi)
        q = mt.antenna_q(pb.f, pb.z, fc, (hi - lo) / 2.0)
        if not q:
            continue
        s11 = mt.bode_fano_s11_db(q, (hi - lo) / fc)
        out.append({"band_hz": [lo, hi], "antenna_q": _r(q, 1),
                    "best_possible_s11_db": _r(max(s11, -99.0), 1),
                    "best_possible_delivered_db": _r(
                        10.0 * math.log10(max(1.0 - 10.0 ** (s11 / 10.0), 1e-9)), 2)})
    return out


_WHERE = {"shunt_source": "to ground, radio side", "series": "in line",
          "shunt_antenna": "to ground, antenna side", "series_source": "in line, radio side",
          "shunt": "to ground", "series_antenna": "in line, antenna side"}


def _values(net: dict) -> dict:
    return {s: p.label for s, p in zip(net["slots"], net["parts"], strict=True)}


def _present(pb: _Problem, net: dict, tol: dict, bar_db: float, seed: int) -> dict:
    return {"values": _values(net), "n_parts": net["n_parts"],
            **pb.grade(net["slots"], net["parts"]),
            "tolerance": mt.tolerance_run(pb.grid, pb.z_grid, net["slots"], net["parts"], pb.rig,
                                          tol, bar_db=bar_db, n=_N_FINAL, seed=seed)}


def _pick(pb: _Problem, nets: list[dict], penalty: float, tol: dict, bar_db: float,
          seed: int) -> dict:
    """The best score (delivered power less ``penalty`` a part); among networks
    within ``_TIE_DB`` of it, the one that holds up best on part tolerance.

    Where that score picks a network short of the bar, one that meets it is
    preferred if it also delivers at least as much: the bar outranks the part
    penalty, never the delivered power."""
    def meets(n: dict) -> bool:
        s11 = mt.evaluate(pb.grid, pb.z_grid, n["slots"], n["parts"], pb.rig)["s11_db"]
        return bool(s11.max() <= bar_db)

    for n in nets:
        n["score"] = n["delivered_worst_db"] - penalty * n["n_parts"]
    lead = max(nets, key=lambda n: n["score"])
    if not meets(lead):
        nets = [n for n in nets if n["delivered_worst_db"] >= lead["delivered_worst_db"]
                and meets(n)] or nets
    top = max(n["score"] for n in nets)
    pool = sorted((n for n in nets if n["score"] >= top - _TIE_DB), key=lambda n: -n["score"])
    pool = pool[:40]
    pool = [n for n in pool if meets(n)] or pool       # the tie is not broken against the bar

    def held(n: dict) -> float:
        run = mt.tolerance_run(pb.grid, pb.z_grid, n["slots"], n["parts"], pb.rig, tol,
                               bar_db=bar_db, n=_N_SCREEN, seed=seed)
        return run["delivered_worst_db_p5"] - penalty * n["n_parts"]

    return max(pool, key=held)


def _by_count(nets: list[dict]) -> list[dict]:
    """The best delivered power each number of parts reaches."""
    rows = []
    for k in range(4):
        best = max((n for n in nets if n["n_parts"] == k),
                   key=lambda n: n["delivered_worst_db"], default=None)
        if best:
            rows.append({"n_parts": k, "delivered_worst_db": _r(best["delivered_worst_db"], 3),
                         "values": _values(best)})
    return rows


def _alternatives(nets: list[dict], best: dict, n: int) -> list[dict]:
    """The next networks, one per arrangement of L, C and bypass."""
    seen = {tuple(p.kind for p in best["parts"]) + best["slots"]}
    out = []
    for net in sorted(nets, key=lambda c: -c["score"]):
        shape = tuple(p.kind for p in net["parts"]) + net["slots"]
        if shape in seen:
            continue
        seen.add(shape)
        out.append(net)
        if len(out) == n:
            break
    return out


def _verdict(best: dict, bypass: dict, limits: list[dict], bar_db: float,
             n_parts: int) -> tuple[str, list[str]]:
    """One word for the outcome and the warnings that go with it."""
    if best["meets_bar"]:
        return ("bypass_meets_bar" if n_parts == 0 else "match_meets_bar"), []
    hopeless = [r for r in limits if r["best_possible_s11_db"] > bar_db]
    reached = {tuple(b["band_hz"]): b["s11_worst_db"] for b in best["bands"]}
    beaten = [r for r in limits
              if reached[tuple(r["band_hz"])] < r["best_possible_s11_db"] - 0.5]
    if hopeless and not beaten:
        r = hopeless[0]
        note = (f"TUNE THE ANTENNA, NOT THE MATCH: its Q of about {r['antenna_q']:g} at "
                f"{r['band_hz'][0] / 1e6:g}-{r['band_hz'][1] / 1e6:g} MHz lets no network, "
                f"however many parts, hold better than about {r['best_possible_s11_db']:g} dB "
                f"across the band (bar {bar_db:g} dB). Give it more room, move its resonance, or "
                "accept less band")
        return "tune_the_antenna", [note]
    if n_parts == 0:
        note = (f"no part earns its place: the bypassed footprint delivers "
                f"{bypass['delivered_worst_db']:g} dB and nothing tried beats it by "
                "part_penalty_db a part. Move the antenna's resonance into the band")
        return "tune_the_antenna", [note]
    note = (f"the best network reaches {best['s11_worst_db']:g} dB in its worst band against a "
            f"bar of {bar_db:g} dB; retune the antenna towards the band if the bar is firm")
    return "match_short_of_bar", [note]


def _layouts(topology: str | None, board: dict | None) -> tuple[str, tuple]:
    if topology is None and board is not None:
        if board["topology"] is None:
            msg = (f"the board's slots could not be named ({'; '.join(board['warnings'])}); "
                   "pass topology to tune slots it does not have yet")
            raise ValueError(msg)
        return board["topology"], (tuple(board["slots"]),)
    topology = "pi" if topology is None else str(topology).lower()
    if topology == "any":
        return topology, mt.LAYOUTS["pi"] + mt.LAYOUTS["t"]
    if topology not in mt.LAYOUTS:
        msg = f"topology must be pi, l, t or any, got {topology!r}"
        raise ValueError(msg)
    return topology, mt.LAYOUTS[topology]


def _bar(bar_db: object) -> float:
    if isinstance(bar_db, bool) or not isinstance(bar_db, (int, float)) or not -60 <= bar_db < 0:
        msg = f"bar_db is an |S11| in dB between -60 and 0, got {bar_db!r}"
        raise ValueError(msg)
    return float(bar_db)


def _check_point(f, z, bands: list, warnings: list) -> None:
    """One impedance and not a sweep: it grades itself, and says so."""
    if not z[0].real > 0:
        msg = f"the antenna's resistance is not positive ({z[0].real:.3g} ohm)"
        raise ValueError(msg)
    if len(bands) != 1 or not bands[0][0] <= f[0] <= bands[0][1]:
        msg = "one impedance point grades one band, and f0 must lie in it; give a sweep"
        raise ValueError(msg)
    warnings.append(f"ONE POINT ({f[0] / 1e6:g} MHz): every figure is at that frequency "
                    "and none covers the band. Give a sweep to grade the band")


def _stack_of(stack: dict | None, pcb: str | None, board: dict | None, warnings: list) -> dict:
    if stack is not None:
        _known(stack, ("h_mm", "eps_r"), "stack")
        h_mm = _number(stack.get("h_mm"), "stack.h_mm")
        if not _H_RANGE_MM[0] <= h_mm <= _H_RANGE_MM[1]:
            msg = (f"stack.h_mm is the dielectric under the pads in mm, {_H_RANGE_MM[0]:g} to "
                   f"{_H_RANGE_MM[1]:g}; got {h_mm:g}")
            raise ValueError(msg)
        return {"h_mm": h_mm,
                "eps_r": _number(stack.get("eps_r"), "stack.eps_r", low=1.0, strict=False),
                "from": "stack"}
    if pcb is None:
        return {**_REFERENCE_STACK, "from": "assumed: 1.0 mm FR4 under the pads"}
    from .run_board import _dielectric_gap, _stackup_source
    if not Path(pcb).is_file():
        msg = f"no board at {pcb}"
        raise ValueError(msg)
    layer = next((s["layer"] for s in (board or {}).get("slots", {}).values()), "F.Cu")
    eps_r, h_mm = _dielectric_gap(pcb, layer)
    declared = _stackup_source(pcb) == "board"
    if not declared:
        warnings.append("the board declares no stackup: pad capacitance and via inductance "
                        "are computed on KiCad's default")
    return {"h_mm": h_mm, "eps_r": eps_r, "from": "board" if declared else "assumed default"}


def _rig(model: str, inductor_q: float | None, z0: float, stack: dict) -> mt.Rig:
    from .ifa_real_part import check_parts_model, parasitics_for_stack
    if check_parts_model(model) == "ideal":
        if inductor_q is not None:
            msg = "inductor_q goes with parts_model='typical_0402'; ideal parts have no loss"
            raise ValueError(msg)
        return mt.Rig(model="ideal", z0_ohm=z0)
    par = parasitics_for_stack(stack["h_mm"], stack["eps_r"])
    pad_pf = mt.pad_capacitance_pf(stack["h_mm"], stack["eps_r"])
    return mt.Rig(model=model, pad_pf=pad_pf, via_nh=max(par["via_nh"], 0.0), z0_ohm=z0,
                  inductor_q=None if inductor_q is None else _number(inductor_q, "inductor_q"))


def _kit(kit: dict | None) -> dict | None:
    if kit is None:
        return None
    _known(kit, _KIT_RANGE, "kit")
    out = {}
    for k, (low, high) in _KIT_RANGE.items():
        rows = kit.get(k) or []
        if not isinstance(rows, (list, tuple)):
            msg = f"kit.{k} is a list of values, got {rows!r}"
            raise TypeError(msg)
        out[k] = [_number(v, f"kit.{k}") for v in rows]
        off = [v for v in out[k] if not low <= v <= high]
        if off:
            msg = f"kit.{k} is in {'pF' if k == 'C_pf' else 'nH'}: {off[0]:g} is not a part"
            raise ValueError(msg)
    if not (out["C_pf"] or out["L_nh"]):
        msg = "kit has no values: give C_pf and / or L_nh"
        raise ValueError(msg)
    if len(out["C_pf"]) + len(out["L_nh"]) > 200:
        msg = "kit holds more than 200 values"
        raise ValueError(msg)
    return out


def _board_of(pcb: str | None, antenna_ref: str | None) -> dict | None:
    if pcb is None:
        return None
    from .match_board import find_chain
    return find_chain(pcb, antenna_ref=antenna_ref)


def _board_path(antenna: object, pcb: str | None, antenna_ref: str | None) -> str | None:
    """The board to read slots and stackup from: ``pcb``, else the antenna's own."""
    if pcb is None and isinstance(antenna, str) and antenna.lower().endswith(".kicad_pcb"):
        return antenna
    if pcb is None and antenna_ref is not None:
        msg = "antenna_ref names a footprint on a board: pass pcb_path with it"
        raise ValueError(msg)
    return pcb


def _deembedded(f, z, installed, board: dict | None, layouts: tuple, rig: mt.Rig) -> tuple:
    """The antenna behind whatever was fitted during the measurement."""
    if installed is None:
        return z, None
    if isinstance(installed, str):
        if installed != "board" or board is None:
            msg = "installed is a {slot: value} dict, or 'board' together with pcb_path"
            raise ValueError(msg)
        unread = [s for s, v in board["installed"].items() if v is None]
        if unread:
            msg = f"the board's value in {', '.join(unread)} cannot be read; state installed"
            raise ValueError(msg)
        installed = board["installed"]
    if not isinstance(installed, dict):
        msg = "installed is a {slot: value} dict"
        raise TypeError(msg)
    slots = next((s for s in layouts if set(installed) <= set(s)), layouts[0])
    parts = _network_of(installed, slots)
    return mt.remove_network(f, z, slots, parts, rig), dict(
        zip(slots, (p.label for p in parts), strict=True))


def _tolerance(tolerance: dict | None) -> dict:
    out = {**_TOLERANCE, **{k: _number(v, f"tolerance.{k}", strict=False)
                            for k, v in _known({} if tolerance is None else tolerance,
                                               _TOLERANCE, "tolerance").items()}}
    if max(out["c_pct"], out["l_pct"]) > 50.0:
        msg = "tolerance c_pct and l_pct are percentages of at most 50"
        raise ValueError(msg)
    return out


def _maybe_fitted(antenna: object, installed: object, board: dict | None) -> list[str]:
    """A measurement taken through the parts on the board, and not said so,
    tunes a network on top of a network."""
    recorded = isinstance(antenna, str) and antenna.lower().endswith(".kicad_pcb")
    held = {s: v for s, v in (board or {}).get("installed", {}).items() if v not in ("0R", "DNP")}
    if recorded or installed is not None or not held:
        return []
    note = (f"the board's slots hold {', '.join(f'{s} {v}' for s, v in held.items())}: the antenna "
            "was read as measured WITHOUT them. If they were fitted, pass installed='board'")
    return [note]


def _off_size(board: dict | None) -> list[str]:
    """The part models and the pad are 0402: say so for slots that are not."""
    sizes = {}
    for row in (board or {}).get("slots", {}).values():
        m = _BODY_SIZE.search(str(row["footprint"] or "").rsplit(":", 1)[-1])
        if m and m[1] != "0402":
            sizes[row["ref"]] = m[1]
    if not sizes:
        return []
    named = ", ".join(f"{ref} is {size}" for ref, size in sizes.items())
    note = (f"{named}: the part and pad models are 0402, so losses, self-resonance and pad "
            "capacitance are off for these")
    return [note]


def _save_s1p(out: str, f, z, z0: float, comments: list[str]) -> str:
    """Write ``z`` as a ``.s1p``, never over a file from somewhere else: the
    measurement is a ``.s1p`` too, and it cannot be made again from here."""
    if not isinstance(out, str):
        msg = f"out_s1p is a .s1p path, got {out!r}"
        raise TypeError(msg)
    path = Path(out)
    if path.exists():
        with path.open(encoding="utf-8", errors="replace") as fh:
            ours = _S1P_MARK in fh.readline()
        if not ours:
            msg = f"{path.name} exists and was not written by this tool; give out_s1p another name"
            raise ValueError(msg)
    return str(write_touchstone(path, f, z_to_s(z, z0), z0_ohm=z0,
                                comments=[_S1P_MARK, *comments]))


class MatchingCase(NamedTuple):
    """An antenna, the slots in front of it and what they sit on, checked."""
    pb: _Problem
    layouts: tuple
    topology: str
    board: dict | None
    stack: dict
    antenna: dict


def matching_case(antenna: object, bands_hz: object, *, topology: str | None,
                  pcb_path: str | None, antenna_ref: str | None, port_extension: dict | None,
                  installed: object, stack: dict | None, bar_db: object, z0_ohm: object,
                  warnings: list, parts_model: str = "typical_0402",
                  inductor_q: float | None = None) -> MatchingCase:
    """What the arguments of a matching tool say; ``ValueError``, ``TypeError`` or
    ``OSError`` for what they get wrong. Appends to ``warnings``."""
    bands = _bands(bands_hz)
    z0 = _number(z0_ohm, "z0_ohm")
    bar = _bar(bar_db)
    f, z, source, notes = _load_antenna(antenna, antenna_ref)
    warnings += notes
    pcb_path = _board_path(antenna, pcb_path, antenna_ref)
    board = (_board_of(pcb_path, antenna_ref) if topology is None or installed == "board"
             else None)
    name, layouts = _layouts(topology, board)
    used_stack = _stack_of(stack, pcb_path, board, warnings)
    rig = _rig(parts_model, inductor_q, z0, used_stack)
    z, moved = _extension(f, z, port_extension, z0)
    z, removed = _deembedded(f, z, installed, board, layouts, rig)
    if f.size == 1:
        _check_point(f, z, bands, warnings)
    else:
        _check_sampling(f, z, bands, warnings)
    centres = np.atleast_1d(_interp(f, z, [math.sqrt(lo * hi) for lo, hi in bands])
                            if f.size > 1 else z)
    return MatchingCase(
        _Problem(f, z, bands, rig, bar), layouts, name, board, used_stack,
        {"source": source, "port_extension": moved, "installed_removed": removed,
         "z_at_band_centres_ohm": [[_r(v.real), _r(v.imag)] for v in centres]})


# ---------------------------------------------------------------------------
# the tools
# ---------------------------------------------------------------------------

def tune_antenna_match(
    antenna: str | dict,
    bands_hz: list,
    topology: str | None = None,
    pcb_path: str | None = None,
    antenna_ref: str | None = None,
    port_extension: dict | None = None,
    installed: dict | str | None = None,
    kit: dict | None = None,
    parts_model: str = "typical_0402",
    inductor_q: float | None = None,
    tolerance: dict | None = None,
    stack: dict | None = None,
    bar_db: float = -10.0,
    part_penalty_db: float = 0.15,
    z0_ohm: float = 50.0,
    seed: int = 1,
    out_s1p: str | None = None,
) -> dict:
    """Which L / C values go in the pi (T, L) footprint of a u.FL or other antenna.

    No solver, about a second. Tries every stock 0402 value in every slot, ranks
    on power DELIVERED to the antenna (mismatch and part loss) at the worst point
    of ``bands_hz`` ``[[lo, hi], ...]``. A part must earn ``part_penalty_db``;
    unused slots read 0R or DNP.

    ``antenna``: a ``.s1p`` path; ``{path, port}`` for one port of a ``.s2p``;
    ``{freq_hz, re, im}`` lists in ohms; ``{f0_hz, r, x}`` (one point: no band is
    graded); or a ``.kicad_pcb`` with a sweep recorded by the antenna gate
    (needs ``antenna_ref``). It is the impedance at the antenna side of the
    slots. If measured elsewhere: ``port_extension`` ``{ps}`` or ``{mm,
    eps_eff}``, one way, ``loss_db`` optional; ``installed`` ``{slot: value}``
    removes parts fitted while measuring (``"board"``: those on ``pcb_path``).
    ``pcb_path`` + ``antenna_ref`` read the footprint and stackup; else ``topology``
    ``pi`` (default) | ``l`` | ``t`` | ``any`` and ``stack`` ``{h_mm, eps_r}``.
    ``kit`` ``{C_pf, L_nh}`` limits the values (200 at most, some seconds). The
    inductor model is wire-wound; ``inductor_q`` about 30 for multilayer.

    Returns ``verdict`` (``match_meets_bar`` | ``bypass_meets_bar`` |
    ``match_short_of_bar`` | ``tune_the_antenna``), ``best`` (``values`` per slot
    from the radio to the antenna, S11 and delivered power per band, tolerance
    yield), ``bare``, ``bypass``, ``by_part_count``, ``alternatives``,
    ``limits`` (antenna Q, best S11 any network could hold), ``warnings``.
    ``out_s1p`` writes the predicted input to compare on the bench; a file this
    tool did not write is never replaced. The antenna's radiation efficiency is
    NOT in any figure. Next: ``apply_antenna_match``. ``{ok: False, error}`` on
    bad input."""
    t0 = time.monotonic()
    warnings: list[str] = []
    try:
        penalty = _number(part_penalty_db, "part_penalty_db", strict=False)
        tol = _tolerance(tolerance)
        case = matching_case(
            antenna, bands_hz, topology=topology, pcb_path=pcb_path, antenna_ref=antenna_ref,
            port_extension=port_extension, installed=installed, stack=stack, bar_db=bar_db,
            z0_ohm=z0_ohm, parts_model=parts_model, inductor_q=inductor_q, warnings=warnings)
        pb, rig, board = case.pb, case.pb.rig, case.board
        tops = [pb.f[0]] if pb.point else [hi for _lo, hi in pb.bands]
        parts, notes = mt.catalog_parts(tops, rig, _kit(kit))
        warnings += notes
        if topology is None:
            warnings += [*(board["warnings"] if board else []), *_off_size(board),
                         *_maybe_fitted(antenna, installed, board)]
        out = _tune(pb, case.layouts, parts, penalty, tol, int(seed), warnings)
        if out_s1p is not None:
            out["predicted_s1p"] = _write_prediction(out_s1p, pb, out["best"]["values"],
                                                     case.antenna["source"])
    except (ValueError, OSError, TypeError) as exc:
        return {"ok": False, "error": str(exc)}
    if board is not None and tuple(out["best"]["values"]) == tuple(board["slots"]):
        out["best"]["refs"] = {s: row["ref"] for s, row in board["slots"].items()}
    return {"ok": True, **out, "topology": case.topology, "antenna": case.antenna,
            "parts_model": {"model": parts_model, "inductor_q": inductor_q, "stack": case.stack,
                            "pad_pf": rig.pad_pf, "via_nh": rig.via_nh, "tolerance": tol,
                            "values_tried": len(parts)},
            "not_included": "the antenna's radiation efficiency, the radio's own output "
                            "impedance (taken as z0_ohm), the tracks between the slots, and "
                            "coupling between the parts",
            "wall_s": round(time.monotonic() - t0, 2)}


def _write_prediction(out_s1p: str, pb: _Problem, best: dict, source: str) -> str:
    """The S11 the bench should read with ``best`` fitted, over the whole sweep."""
    with np.errstate(invalid="ignore", divide="ignore"):       # Re Z <= 0 out of band
        zin = mt.evaluate(pb.f, pb.z, tuple(best), [mt.parse_part(v) for v in best.values()],
                          pb.rig)["z_in_ohm"]
    fitted = ", ".join(f"{k} {v}" for k, v in best.items())
    z0 = pb.rig.z0_ohm
    return _save_s1p(out_s1p, pb.f, zin, z0, [f"PREDICTED input with {fitted}",
                                              f"antenna: {source}"])


def _cautions(pb: _Problem, slots: tuple, parts: tuple, row: dict) -> list[str]:
    """What to know about one network besides its figures; adds ``detuned`` to its
    ``row`` where the sweep reaches far enough."""
    out: list[str] = []
    fitted = [p for p in parts if p.counts]
    bypass = tuple(mt.JUMPER if mt.slot_role(s) == "series" else mt.DNP for s in slots)
    detuned = (pb.detuned(slots, parts), pb.detuned(slots, bypass))
    if detuned[0] is not None:
        row["detuned"] = {"antenna_shift_pct": _DETUNE_PCT, "delivered_worst_db": detuned[0],
                          "bypass_delivered_worst_db": detuned[1]}
        if fitted and detuned[0] < detuned[1]:
            out.append(f"with the antenna {_DETUNE_PCT:g} % off (a hand, a case, another "
                       "batch) this match delivers less than no match at all")
    known = [p for p in fitted if p.data and p.data.basis == "measured"]
    low = mt.low_srf(parts, SRF_MARGIN * float(pb.grid.max()), pb.rig)
    guessed = [p.label for p in low if p not in known]
    if guessed:
        out.append(f"{', '.join(guessed)}: self-resonance under "
                   f"{SRF_MARGIN:g} x the top frequency, so its behaviour there rests on "
                   "the part model; confirm with the vendor's S-parameters")
    if len(guessed) < len(low):
        out.append(f"{', '.join(p.label for p in low if p in known)}: self-resonance under "
                   f"{SRF_MARGIN:g} x the top frequency, as measured: the printed value does "
                   "not describe it there")
    far = [p.label for p in fitted if p.kind == "L" and p.value_si > _L_MODELLED_H
           and (p.data is None or p.data.basis == "typical")]
    if far and pb.rig.model != "ideal":
        out.append(f"{', '.join(far)}: the inductor model is fitted up to 22 nH and "
                   "extrapolated here, self-resonance most of all")
    loss = max(b["network_loss_max_db"] for b in row["bands"])
    if fitted and loss > _LOSS_WARN_DB:
        out.append(f"the parts burn {loss:g} dB: the antenna's resistance is too far from "
                   f"{pb.rig.z0_ohm:g} ohm for these inductors")
    return out


def _tune(pb: _Problem, layouts: tuple, parts: list, penalty: float, tol: dict, seed: int,
          warnings: list) -> dict:
    nets, evaluated = mt.search(pb.grid, pb.z_grid, layouts, parts, pb.rig)
    pick = _pick(pb, nets, penalty, tol, pb.bar_db, seed)
    best = _present(pb, pick, tol, pb.bar_db, seed)
    best["where"] = {s: _WHERE[s] for s in pick["slots"]}
    bypass_parts = tuple(mt.JUMPER if mt.slot_role(s) == "series" else mt.DNP
                         for s in pick["slots"])
    bypass = pb.grade(pick["slots"], bypass_parts)
    warnings += _cautions(pb, pick["slots"], pick["parts"], best)
    limits = _limits(pb)
    verdict, notes = _verdict(best, bypass, limits, pb.bar_db, pick["n_parts"])
    warnings += notes
    if pick["n_parts"] and best["meets_bar"] and best["tolerance"]["yield_at_bar"] < 0.9:
        warnings.append(f"only {best['tolerance']['yield_at_bar'] * 100:.0f} % of boards hold "
                        f"{pb.bar_db:g} dB with these part tolerances")
    return {"verdict": verdict, "best": best,
            "improvement_db": _r(best["delivered_worst_db"] - bypass["delivered_worst_db"], 3),
            "bare": pb.grade((), ()), "bypass": bypass, "by_part_count": _by_count(nets),
            "alternatives": [
                {k: v for k, v in _present(pb, n, tol, pb.bar_db, seed).items() if k != "bands"}
                for n in _alternatives(nets, pick, 4)],
            "limits": limits, "bar_db": pb.bar_db, "networks_tried": evaluated,
            "warnings": warnings}


def find_match_network(pcb_path: str, antenna_ref: str | None = None, net: str | None = None,
                       reference_nets: list | None = None) -> dict:
    """Which parts on this board are the antenna's matching slots, and what is in them.

    Walks the nets on the pads from the antenna to the radio. Give
    ``antenna_ref`` (the antenna's footprint, or the u.FL connector it plugs
    into), or ``net`` (the feed net at the antenna). Two-pad L / C / R / Z parts
    become slots: in line between two signal nets (series) or to a reference net
    (shunt). ``reference_nets`` defaults to the board's GND-like nets.

    Returns ``topology`` (``pi`` | ``t`` | ``l`` | ``series`` | ``shunt``, or
    ``None`` with the reason in ``warnings``), ``slots`` (slot → ref, value,
    dnp, footprint) in order from the radio to the antenna, ``installed`` (slot
    → value, ready for ``tune_antenna_match(installed=...)``), the whole
    ``chain``, and ``source`` (the radio's net and the parts on it). When more
    than three parts sit in line, the slots are the three nearest the antenna.
    A TVS, connector or test point on the way is named in ``warnings``, never
    taken for a slot. Next: ``tune_antenna_match(..., pcb_path=, antenna_ref=)``.
    ``{ok: False, error}`` when the feed cannot be followed."""
    from .match_board import find_chain
    try:
        return {"ok": True, "pcb": str(pcb_path),
                **find_chain(pcb_path, antenna_ref=antenna_ref, net=net,
                             reference_nets=reference_nets)}
    except (ValueError, OSError, TypeError) as exc:
        return {"ok": False, "error": str(exc)}


_ORDER_KEYS = {"mpn": "MPN", "lcsc": "LCSC"}


def _assignment(key: str, given: object) -> tuple[object, dict]:
    """``(value text, {board field: order number})`` of one assignment."""
    if not isinstance(given, dict):
        return given, {}
    d = _known(given, ("value", *_ORDER_KEYS), f"the assignment of {key}")
    if "value" not in d:
        msg = f"the assignment of {key} has no value"
        raise ValueError(msg)
    orders = {field: d[k] for k, field in _ORDER_KEYS.items() if d.get(k) is not None}
    if not all(isinstance(v, str) and v.strip() and v.isprintable() for v in orders.values()):
        msg = f"the assignment of {key}: mpn and lcsc are texts"
        raise TypeError(msg)
    return d["value"], {f: v.strip() for f, v in orders.items()}


def _targets(pcb: str, assignments: dict, antenna_ref: str | None,
             net: str | None) -> tuple[dict, dict]:
    """``ref → (part, text)`` and ``ref → {field: order number}`` from slot names or
    reference designators."""
    if not isinstance(assignments, dict) or not assignments:
        msg = "assignments is {slot or reference: value}, e.g. tune_antenna_match's best.values"
        raise ValueError(msg)
    slot_names = {s for group in mt.LAYOUTS.values() for slots in group for s in slots}
    by_slot = [k for k in assignments if k in slot_names]
    from .match_board import find_chain, roles_of
    slots: dict = {}
    if antenna_ref is not None or net is not None:
        chain = find_chain(pcb, antenna_ref=antenna_ref, net=net)
        slots = {s: row["ref"] for s, row in chain["slots"].items()}
        missing = [k for k in by_slot if k not in slots]
        if missing:
            msg = (f"the board's network has no slot {', '.join(missing)}; it has "
                   f"{', '.join(slots) or 'none'}")
            raise ValueError(msg)
    elif by_slot:
        msg = f"slot names ({', '.join(by_slot)}) need antenna_ref or net to find the parts"
        raise ValueError(msg)
    out: dict = {}
    orders: dict = {}
    roles = roles_of(pcb, {slots.get(k, k) for k in assignments})
    for key, given in assignments.items():
        text, order = _assignment(key, given)
        ref = slots.get(key, key)
        if ref in out:
            msg = f"{ref} is assigned twice"
            raise ValueError(msg)
        part = mt.parse_part(text)
        if ref in roles:
            _check_states({roles[ref]: part}, ref)
        if order and not part.counts:
            msg = f"{key} is {part.label}: it takes no order number"
            raise ValueError(msg)
        out[ref] = (part, part.label if part.kind == "DNP" else str(text).strip())
        orders[ref] = order
    return out, orders


def _output_path(src: Path, out_pcb: str | None, in_place: bool, overwrite: bool) -> Path:
    if in_place:
        if out_pcb is not None and Path(out_pcb) != src:
            msg = "in_place writes the board itself; drop out_pcb"
            raise ValueError(msg)
        return src
    out = Path(out_pcb or src.with_name(f"{src.stem}_match.kicad_pcb"))
    if out.suffix != ".kicad_pcb":
        msg = f"out_pcb needs a .kicad_pcb extension, got {out.name!r}"
        raise ValueError(msg)
    if out.exists() and out.resolve() == src.resolve():
        msg = "out_pcb is the board itself; pass in_place=True to change it"
        raise ValueError(msg)
    if out.exists() and not overwrite:
        msg = f"{out.name} exists; pass overwrite=True to replace it"
        raise ValueError(msg)
    return out


def apply_antenna_match(pcb_path: str, assignments: dict, out_pcb: str | None = None,
                        antenna_ref: str | None = None, net: str | None = None,
                        in_place: bool = False, overwrite: bool = False) -> dict:
    """Write matching-network values (and DNP) onto a board: a copy unless ``in_place``.

    ``assignments`` is ``{slot: value}`` as ``tune_antenna_match`` returns in
    ``best.values`` (with ``antenna_ref`` or ``net`` to find the parts), or
    ``{reference: value}``. A value is ``"2.7nH"``, ``"1.2pF"``, ``"0R"`` or
    ``"DNP"``, or ``{value, mpn, lcsc}`` (an ``assignments`` of
    ``compare_antenna_match``) to write the order numbers too. An empty series slot
    and a 0R to ground are refused: one disconnects the antenna, the other shorts it.

    Only the ``Value`` text, the do-not-populate attribute and the order numbers
    given of those footprints change (and, on a match this server emitted, the
    value fields the antenna gate reads); where no order number was written,
    writing the old values back restores the file byte for byte. The default
    output is ``<board>_match.kicad_pcb`` beside the board; an existing file is
    kept unless ``overwrite``. THE SCHEMATIC IS NOT
    CHANGED: set the same values there, or the next *Update PCB from Schematic*
    undoes this. Returns ``changes`` (old → new per part),
    ``stale_order_fields`` in it for an MPN or stock number that still orders
    the old part, and ``warnings``."""
    from .match_board import write_values
    try:
        src = Path(pcb_path)
        out = _output_path(src, out_pcb, in_place, overwrite)
        targets, orders = _targets(pcb_path, assignments, antenna_ref, net)
        text, changes = write_values(src.read_bytes().decode("utf-8"), targets, orders)
        out.write_bytes(text.encode("utf-8"))
    except (ValueError, OSError, TypeError) as exc:
        return {"ok": False, "error": str(exc)}
    refs = ", ".join(c["ref"] for c in changes)
    unsynced = (f"the schematic still has the old values for {refs}: set them there too, or "
                "Update PCB from Schematic puts them back")
    if any(orders.values()):
        unsynced += ". The BOM is made from the schematic: set the MPN and LCSC fields there too"
    warnings = [unsynced]
    stale = [c["ref"] for c in changes if c["stale_order_fields"]]
    if stale:
        warnings.append(f"{', '.join(stale)} still carry the old part's order number: a BOM "
                        "would buy the old value")
    swapped = [f"{ref} now holds {part.label}" for ref, (part, _text) in targets.items()
               if part.counts and ref[:1].upper() in "LC" and ref[0].upper() != part.kind]
    if swapped:
        warnings.append(f"{', '.join(swapped)}: the reference letter says the other kind of "
                        "part, so change the symbol in the schematic too")
    return {"ok": True, "path": str(out), "in_place": bool(in_place), "changes": changes,
            "schematic_synced": False, "warnings": warnings,
            "next": ([] if in_place else
                     [f"ensure_project_file({out.name!r}, rules_from=<the board>) before DRC"])}


def antenna_to_touchstone(antenna: str | dict, out_s1p: str, antenna_ref: str | None = None,
                          z0_ohm: float = 50.0) -> dict:
    """Write an antenna's solved or given impedance as a ``.s1p`` for other software.

    ``antenna``: a ``.kicad_pcb`` whose ``antenna_ref`` has a sweep recorded by
    the antenna gate, ``{freq_hz, re, im}`` in ohms, or ``{path, port}`` for one
    port of a ``.s2p``. The file is Touchstone 1.1, Hz, real / imaginary,
    referenced to ``z0_ohm``; VNA, EM and matching software read it. An existing
    file this tool did not write is never replaced. Returns
    ``{ok, path, n_points, freq_range_hz, z0_ohm, warnings}``."""
    try:
        z0 = _number(z0_ohm, "z0_ohm")
        f, z, source, warnings = _load_antenna(antenna, antenna_ref)
        path = _save_s1p(out_s1p, f, z, z0, [f"antenna: {source}", *warnings])
    except (ValueError, OSError, TypeError) as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "path": path, "n_points": int(f.size),
            "freq_range_hz": [float(f[0]), float(f[-1])], "z0_ohm": z0, "warnings": warnings}
