"""An antenna where it will be used, and two antennas beside each other.

:func:`openems_antenna_in_product` solves one board bare and in each surrounding a
product puts it in; :func:`openems_antenna_isolation` solves one board once per
antenna. Both run the quick tier (:mod:`.quick_solve`): they answer "what does
the housing do to it" and "do these two hear each other", and the fab verdict
stays :func:`~.antenna_gate.antenna_gate`'s.
"""
from __future__ import annotations

import math
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

__all__ = ["openems_antenna_in_product", "openems_antenna_isolation"]

_CASE_KEYS = {"name", "bodies", "enclosure", "material", "wall_mm", "keepout_materials"}
_ANT_KEYS = {"name", "ref", "port", "band_hz"}
_PORT_KEYS = {"at", "width_mm", "axis", "gap_mm", "direction", "signal_layer", "ref_layer",
              "z0", "z_mm"}
#: What a frequency in Hz can be here: below, it is in MHz or GHz.
_F_RANGE_HZ = (1e7, 1e11)
#: More solves than this in one call is a mistake or a study, not a question.
MAX_SOLVES = 8
_KEEP = ("f_dip_hz", "s11_min_db", "s11_at_f0_db", "z_at_f0_ohm", "worst_in_band_db",
         "covered_frac", "dip_at_sweep_edge", "healthy", "wall_s", "cells")


def _check_hz(what: str, *values: Any) -> None:
    lo, hi = _F_RANGE_HZ
    if not all(lo <= float(v) <= hi for v in values):
        msg = f"{what} must be in Hz, {lo:g} to {hi:g}, got {list(values)}"
        raise ValueError(msg)


def _check_cell(cell_mm: float | None) -> None:
    if cell_mm is not None and not 0 < float(cell_mm) < math.inf:
        msg = f"cell_mm must be > 0, got {cell_mm!r}"
        raise ValueError(msg)


def _check_port(port: dict | None, what: str) -> None:
    if port is not None and (not isinstance(port, dict) or set(port) - _PORT_KEYS):
        msg = f"{what} is a dict of {sorted(_PORT_KEYS)}, got {port!r}"
        raise ValueError(msg)


def _check_goal(f0_hz: float, band_hz: list | None, bar_db: float) -> None:
    """The sweep is 0.55 to 1.45 of f0: a band outside it has no covered fraction,
    and any curve is under a bar of 0 dB or more."""
    _check_hz("f0_hz", f0_hz)
    if band_hz is not None:
        if len(band_hz) != 2:
            msg = f"band_hz must be [lo, hi], got {band_hz!r}"
            raise ValueError(msg)
        _check_hz("band_hz", *band_hz)
        if not (0.55 * f0_hz <= min(band_hz) < max(band_hz) <= 1.45 * f0_hz):
            msg = f"band_hz {list(band_hz)} must be [lo, hi] around f0_hz {f0_hz:g}"
            raise ValueError(msg)
    if not float(bar_db) < 0:
        msg = f"s11_max_db must be below 0 dB, got {bar_db!r}"
        raise ValueError(msg)


def _board_frame(pcb_path: str) -> tuple:
    """``(bbox, (z_bottom, z_top))`` of the board as the solver will draw it."""
    from .export import export_to_csxcad
    from .run_ports import _board_extent
    model = export_to_csxcad(pcb_path, draw_pads=True)
    return tuple(model.board_bbox_mm), _board_extent(model)["z"]


def _case_bodies(case: dict, i: int, frame: tuple, f0_hz: float) -> list[dict]:
    from .bodies import add_bodies, bodies_from_enclosure
    unknown = set(case) - _CASE_KEYS
    if unknown:
        msg = f"cases[{i}]: unknown {sorted(unknown)}; a case is {sorted(_CASE_KEYS)}"
        raise ValueError(msg)
    out = list(case.get("bodies") or [])
    if case.get("enclosure"):
        kw = {k: case[k] for k in ("material", "wall_mm", "keepout_materials") if k in case}
        out = bodies_from_enclosure(case["enclosure"], board_bbox_mm=frame[0],
                                    z_board_mm=frame[1], **kw) + out
    elif set(case) & {"material", "wall_mm", "keepout_materials"}:
        msg = f"cases[{i}]: material, wall_mm and keepout_materials go with 'enclosure'"
        raise ValueError(msg)
    if not out:
        msg = f"cases[{i}] has no bodies: the bare board is solved anyway"
        raise ValueError(msg)
    # The solves before this case hold its bodies as ghosts, which may cross the board.
    add_bodies(None, out, board_bbox_mm=frame[0], z_board_mm=frame[1], f_hz=f0_hz)
    return out


def _on_one_mesh(cases: list[list[dict]], active: int | None) -> list[dict]:
    """Every case's bodies, all but ``active``'s as ghosts."""
    return [b if i == active else {**b, "ghost": True}
            for i, bodies in enumerate(cases) for b in bodies]


def _figures(r: dict) -> dict:
    ff = (r.get("farfield") or [{}])[0]
    return {**{k: r.get(k) for k in _KEEP},
            "radiation_efficiency": ff.get("radiation_efficiency"),
            "total_efficiency": ff.get("total_efficiency"),
            "peak_gain_dbi": ff.get("realized_gain_dbi"),
            **_run_state(r)}


def _run_state(r: dict) -> dict:
    """What a row adds for a run whose figures are not to be used, and why."""
    return {k: r[k] for k in ("dropped", "health", "health_reasons")
            if r.get(k) and not r["healthy"]}


def _run_warnings(rows: list[dict], said: list[str]) -> list[str]:
    """The unusable runs by name, then what the solves ``said`` (copper left out), once."""
    bad = [f"{r['name']}: the run is not usable: "
           + ("; ".join(r.get("health_reasons") or []) or "see healthy, dropped")
           for r in rows if not r["healthy"]]
    return bad + list(dict.fromkeys(said))


def _with_board_match(net: dict, r: dict, *, f0_hz: float, band_hz, bar_db: float) -> dict:
    """The same sweep behind the match network the board carries, ideal parts."""
    from .chip_matching import cascade_input_impedance
    from .quick_solve import read_sweep
    zf = r["sim"]["z_in_freq_ohm"]
    f = np.asarray(zf["freq_hz"])
    z = cascade_input_impedance(f, np.asarray(zf["re"]) + 1j * np.asarray(zf["im"]),
                                net["elements"])
    out = read_sweep(f, z.real, z.imag, f0_hz=f0_hz, band_hz=band_hz, bar_db=bar_db)
    eta = _figures(r)["radiation_efficiency"]
    if eta is not None:                        # the raw port's figure holds its own mismatch
        out["total_efficiency"] = round(eta * (1 - 10 ** (out["s11_at_f0_db"] / 10)), 5)
    return out


def _reading(bare: dict, r: dict, f0_hz: float) -> dict:
    """What a case did to the antenna, against the bare board on the same mesh.
    No shift is read off a run that is not usable (#636)."""
    if not r.get("healthy", True):
        return {"note": "no shift is given: this case's run is not usable"}
    if not bare.get("healthy", True):
        return {"note": "no shift is given: the bare board's run is not usable"}
    out = {"delta_f_hz": r["f_dip_hz"] - bare["f_dip_hz"],
           "delta_f_pct": round(100 * (r["f_dip_hz"] / bare["f_dip_hz"] - 1), 2)}
    e0, e1 = bare.get("total_efficiency"), r.get("total_efficiency")
    if e0 and e1 and e0 > 0 and e1 > 0:
        out["delta_efficiency_db"] = round(10 * math.log10(e1 / e0), 2)
    if bare["dip_at_sweep_edge"]:
        out["note"] = "no resonance inside the sweep on the bare board: this is not a shift"
    elif r["dip_at_sweep_edge"]:
        out["note"] = ("no resonance inside the sweep in this case: the shift is at "
                       "least this large")
    if not r["dip_at_sweep_edge"]:
        # f is inversely proportional to the resonant length at a fixed surrounding.
        out["length_scale_to_retune"] = round(r["f_dip_hz"] / f0_hz, 4)
    return out


def _checked_port(pcb_path: str, antenna_ref: str, cases: list, port: dict | None) -> dict:
    """The feed port, once ``cases`` has the right shape and size."""
    from .ifa_result_view import port_from_board
    if not cases or not all(isinstance(c, dict) for c in cases):
        msg = "cases must be a non-empty list of {name, bodies | enclosure}"
        raise ValueError(msg)
    if len(cases) + 1 > MAX_SOLVES:
        msg = f"{len(cases)} cases is over the {MAX_SOLVES - 1} one call solves"
        raise ValueError(msg)
    _check_port(port, "port")
    carried = port or (port_from_board(pcb_path, antenna_ref) or {}).get("port")
    if not carried:
        msg = (f"{antenna_ref!r} carries no port on this board: pass port="
               "{'at': [x, y], 'width_mm', 'axis'} on its feed")
        raise ValueError(msg)
    return carried


def openems_antenna_in_product(
    pcb_path: str, f0_hz: float, cases: list, antenna_ref: str = "AE1",
    band_hz: list | None = None, s11_max_db: float = -10.0, port: dict | None = None,
    cell_mm: float | None = None,
) -> dict:
    """Simulate what the housing, battery, screen or hand do to an antenna: the board solved bare
    and in each case, with the shift in frequency, band and efficiency.

    ``cases``: ``[{"name", "bodies": [...]}]`` and/or ``[{"name", "enclosure":
    <check_enclosure_fit spec>, "material": "pc_abs", "wall_mm": 2,
    "keepout_materials": {"cell": "battery"}, "bodies": [...]}]``. A body, mm in
    the board file's x/y: ``{"shape": "housing", "material": "abs", "wall_mm":
    1.5, "gap_xy_mm": 0.5, "gap_top_mm": 3, "gap_bottom_mm": 1}``, ``{"shape":
    "box", "x_mm": [a, b], "y_mm": [..], "z_mm": [..], "material": "battery"}`` or
    a ``cylinder`` (``center_mm``, ``diameter_mm``, ``z_mm``). ``z_mm`` is up from
    the board's top; with ``"z_ref": "bottom"`` from its underside, so a cell
    below is ``[-5, -1]``. Materials: abs, pc, pc_abs, nylon_gf30, silicone,
    glass, tissue, metal, battery, or ``{"eps_r", "tan_delta"}``.

    ``port`` is only needed when the board does not carry one (boards from
    ``openems_synthesize_ifa`` do). A match network on the board is applied to
    each sweep (``with_board_match``).

    Every case is solved on one mesh, so a shift is the material's and not the
    mesher's. Read ``total_efficiency`` beside S11: loss makes S11 look better
    and the antenna worse. ``length_scale_to_retune`` is the factor on the
    antenna's length that brings it back to ``f0_hz`` in that case.

    One quick solve per case plus one (about 1 to 3 min each at 2.4 GHz).
    Comparative: it writes no verdict; grade the final board with
    ``openems_antenna_gate(bodies=...)``. Other parts on the board are not drawn.
    """
    from .ifa_lumped_match import board_match_findings
    from .quick_solve import solve_case
    try:
        _check_goal(f0_hz, band_hz, s11_max_db)
        _check_cell(cell_mm)
        carried = _checked_port(pcb_path, antenna_ref, cases, port)
        frame = _board_frame(pcb_path)
        drawn = [_case_bodies(c, i, frame, f0_hz) for i, c in enumerate(cases)]
        match = board_match_findings(pcb_path, antenna_ref)
        rows, said, noted = [], [], []
        kw = {"f0_hz": f0_hz, "band_hz": band_hz, "bar_db": s11_max_db}
        for i in (None, *range(len(cases))):
            r = solve_case(pcb_path, [carried], bodies=_on_one_mesh(drawn, i),
                           resolution_mm=cell_mm, **kw)
            name = "bare" if i is None else str(cases[i].get("name") or f"case{i}")
            if not r["ok"]:
                return {"ok": False, "error": f"{name}: {r['error']}", "solved": rows}
            row = {"name": name, **_figures(r)}
            if match["network"]:
                row["with_board_match"] = _with_board_match(match["network"], r, **kw)
            if i is not None:
                row.update(_reading(rows[0], row, f0_hz))
                row["bodies"] = r["sim"].get("bodies")
            rows.append(row)
            said += r.get("warnings") or []
            noted += r.get("caveats") or []
    except (ValueError, RuntimeError, OSError, KeyError, TypeError) as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    has_match = bool(match["network"] or match["problems"])
    return {"ok": True, "f0_hz": f0_hz, "band_hz": band_hz, "s11_max_db": s11_max_db,
            "bare": rows[0], "cases": rows[1:], "reading": _say(rows, s11_max_db, has_match),
            "warnings": [*_run_warnings(rows, said), *match["warnings"],
                         *(f"the board's match is in no figure here: {p}"
                           for p in match["problems"])],
            "caveats": [("quick tier, simple shapes, typical materials: read the shifts, "
                         "not the absolute figures"),
                        "the parts on the board are not drawn", *dict.fromkeys(noted),
                        *([("only with_board_match has the board's match: every other figure, "
                            "length_scale_to_retune included, is the antenna without it")]
                          if match["network"] else [])]}


def _say(rows: list, bar_db: float, has_match: bool = False) -> list[str]:
    out = []
    for r in rows[1:]:
        if "delta_f_pct" not in r:                          # a run that is not usable
            out.append(f"{r['name']}: {r['note']}")
            continue
        cov, eff = r.get("covered_frac"), r.get("delta_efficiency_db")
        text = f"{r['name']}: {'without the match ' if has_match else ''}"
        text += f"{r['delta_f_pct']:+.1f} % in frequency"
        if eff is not None:
            text += f", {eff:+.1f} dB in efficiency"
        if cov is not None:
            text += f", {100 * cov:.0f} % of the band at {bar_db:g} dB"
        matched = (r.get("with_board_match") or {}).get("covered_frac")
        if matched is not None:
            text += f"; with the match {100 * matched:.0f} % of the band"
        if eff is not None and eff < -1 and r["s11_min_db"] < rows[0]["s11_min_db"]:
            text += "; S11 improved because power is absorbed, not radiated"
        if r.get("note"):
            text += f"; {r['note']}"
        out.append(text)
    return out


def openems_antenna_isolation(
    pcb_path: str, antennas: list, bodies: list | None = None,
    cell_mm: float | None = None,
) -> dict:
    """Simulate how much two or more antennas on one board hear each other: isolation, envelope
    correlation (ECC) and each one's efficiency with the others present.

    ``antennas``: ``[{"name", "ref": "AE1" or "port": {...}, "band_hz": [lo,
    hi]}, ...]``, 2 to 4. ``ref`` finds the port the board carries; ``port`` is
    ``{"at": [x, y], "width_mm", "axis"}`` on a feed over ground, or ``{"at",
    "gap_mm", "width_mm", "direction"}`` across a gap. ``bodies`` as in
    ``openems_antenna_in_product``.

    One quick solve per antenna, the others terminated in 50 ohm, so the power
    they absorb counts against an antenna's efficiency. Per pair and
    per band: the worst (highest) coupling in that band, as
    ``isolation_db`` = -|S21|; ``ecc`` from the full complex far fields at each
    band centre (exact with loss; 0.5 is the usual ceiling for MIMO, 0.1 is good).
    ``reciprocity_error_db`` = the largest |S12| - |S21| difference in the bands,
    the solve's own error bar. Coupling below about -45 dB is at the rig's floor
    and is reported as "at least".

    Pass ``isolation_db`` to ``check_rf_coexistence`` to see what it means for
    the receivers."""
    from .board_farfield import FIELDS_FILE, ecc_from_fields
    from .ifa_result_view import port_from_board
    from .quick_solve import read_sweep, solve_case
    try:
        _check_cell(cell_mm)
        ants = _antennas(pcb_path, antennas, port_from_board)
        lo, hi = (min(a["f0"] for a in ants), max(a["f0"] for a in ants))
        centres = sorted({a["f0"] for a in ants})
        ports = [a["port"] for a in ants]
        # One window over every band; the cell from the highest, the air from the lowest.
        knobs = {**_window(ants), "resolution_mm": cell_mm, **_air(lo)}
        cols, fields, rows, said, noted = [], [], [], [], []
        with tempfile.TemporaryDirectory(prefix="silkrein_isolation_") as tmp:
            for i, a in enumerate(ants):
                path = Path(tmp) / f"port{i + 1}"
                path.mkdir()
                r = solve_case(pcb_path, ports, driven_port=i, f0_hz=hi, bodies=bodies,
                               farfield=centres, sim_dir=str(path), **knobs)
                if not r["ok"]:
                    return {"ok": False, "error": f"{a['name']}: {r['error']}"}
                sim = r["sim"]
                f = np.asarray(sim["freq_hz"])
                cols.append(_column(sim, i, len(ants)))
                fields.append(dict(np.load(path / FIELDS_FILE.format(port=i + 1))))
                zf, own = sim["z_in_freq_ohm"], sim["farfield"][centres.index(a["f0"])]
                rows.append({
                    "name": a["name"], "band_hz": a["band_hz"],
                    **{k: r[k] for k in ("healthy", "wall_s", "cells")}, **_run_state(r),
                    **{k: v for k, v in read_sweep(
                        zf["freq_hz"], zf["re"], zf["im"], f0_hz=a["f0"],
                        band_hz=a["band_hz"], z0=a["z0"]).items() if k != "dip_at_sweep_edge"},
                    "radiation_efficiency": own["radiation_efficiency"],
                    "total_efficiency": own["total_efficiency"]})
                said += r.get("warnings") or []
                noted += r.get("caveats") or []
    except (ValueError, RuntimeError, OSError, KeyError, TypeError) as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    s = np.stack(cols, axis=1)                                    # s[to, from, f]
    pairs = [_pair(ants, i, j, f, s, fields, centres, ecc_from_fields)
             for i in range(len(ants)) for j in range(i + 1, len(ants))]
    bad = {r["name"] for r in rows if not r["healthy"]}
    for p in pairs:
        if bad & set(p["between"]):
            p["note"] = "not usable: read from a run that is not (see warnings)"
    return {"ok": True, "antennas": rows, "pairs": pairs, "bodies": bodies or None,
            "warnings": _run_warnings(rows, said),
            "caveats": ["quick tier: isolation within a few dB, not a measured value",
                        *dict.fromkeys(noted)]}


def _window(ants: list) -> dict:
    """One sweep holding every band whole, with ten points in the narrowest (701,
    the recipe's, to 5001)."""
    lo = min(min(0.6 * a["f0"], 0.95 * a["band_hz"][0]) for a in ants)
    hi = max(max(1.4 * a["f0"], 1.05 * a["band_hz"][1]) for a in ants)
    narrowest = min(a["band_hz"][1] - a["band_hz"][0] for a in ants)
    return {"f_min_hz": lo, "f_max_hz": hi,
            "n_freq": min(5001, max(701, math.ceil(10 * (hi - lo) / narrowest) + 1))}


def _air(f_low_hz: float) -> dict:
    from .antenna_gate import recipe_for
    k = recipe_for(f_low_hz)
    return {n: k[n] for n in ("air_margin_mm", "z_air_above_mm", "z_air_below_mm")}


def _antennas(pcb_path: str, antennas: Any, find_port) -> list[dict]:
    if not isinstance(antennas, list) or not 2 <= len(antennas) <= 4:
        msg = "antennas must be a list of 2 to 4 {name, ref | port, band_hz}"
        raise ValueError(msg)
    out = []
    for i, a in enumerate(antennas):
        unknown = set(a) - _ANT_KEYS
        if unknown:
            msg = f"antennas[{i}]: unknown {sorted(unknown)}; keys are {sorted(_ANT_KEYS)}"
            raise ValueError(msg)
        band = [float(v) for v in a.get("band_hz") or ()]
        if len(band) != 2 or not 0 < band[0] < band[1]:
            msg = f"antennas[{i}] needs band_hz [lo, hi] in Hz"
            raise ValueError(msg)
        _check_hz(f"antennas[{i}].band_hz", *band)
        _check_port(a.get("port"), f"antennas[{i}].port")
        port = a.get("port") or (find_port(pcb_path, a["ref"]) or {}).get("port") \
            if a.get("ref") or a.get("port") else None
        if not port:
            msg = f"antennas[{i}]: no port: pass 'port', or a 'ref' that carries one"
            raise ValueError(msg)
        out.append({"name": str(a.get("name") or a.get("ref") or f"antenna{i}"), "port": port,
                    "z0": float(port.get("z0", 50.0)),
                    "band_hz": band, "f0": 0.5 * (band[0] + band[1])})
    if len({a["z0"] for a in out}) > 1:
        msg = "the antennas' ports have different z0: one coupling figure needs one reference"
        raise ValueError(msg)
    if len({tuple(map(float, a["port"]["at"])) for a in out}) < len(out):
        msg = "two of the antennas are fed at the same point: name each antenna's own port"
        raise ValueError(msg)
    return out


def _column(sim: dict, driven: int, n: int) -> np.ndarray:
    return np.stack([10 ** (np.asarray(sim["s_db"][f"S{k + 1}{driven + 1}"]) / 20)
                     * np.exp(1j * np.radians(sim["s_deg"][f"S{k + 1}{driven + 1}"]))
                     for k in range(n)])


#: The lumped-port rig couples about this much between ports with nothing between them.
ISOLATION_FLOOR_DB = 45.0


def _pair(ants: list, i: int, j: int, f: np.ndarray, s: np.ndarray, fields: list,
          centres: list, ecc) -> dict:
    out: dict = {"between": [ants[i]["name"], ants[j]["name"]], "bands": []}
    worst_err = 0.0
    for band in {tuple(ants[i]["band_hz"]), tuple(ants[j]["band_hz"])}:
        fb = np.r_[band[0], f[(f > band[0]) & (f < band[1])], band[1]]
        both = np.array([np.interp(fb, f, 20 * np.log10(np.abs(v) + 1e-12))
                         for v in (s[i, j], s[j, i])])
        worst_err = max(worst_err, float(np.max(np.abs(both[0] - both[1]))))
        iso = -float(np.max(both))
        k = centres.index(0.5 * (band[0] + band[1]))
        row = {"band_hz": list(band), "isolation_db": round(min(iso, ISOLATION_FLOOR_DB), 1),
               "ecc": round(ecc(fields[i], fields[j], freq_index=k), 4)}
        if iso > ISOLATION_FLOOR_DB:
            row["note"] = "at least: the coupling is at this rig's floor"
        out["bands"].append(row)
    out["bands"].sort(key=lambda r: r["band_hz"])
    out["reciprocity_error_db"] = round(worst_err, 2)
    return out
