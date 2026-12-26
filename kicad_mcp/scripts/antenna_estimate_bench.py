#!/usr/bin/env python3
"""Measure the error and the speed of ``antenna_estimate``'s engines.

Every engine solves the same board from the same port, and each figure is
compared with a fine openEMS solve: the committed sweep, antenna-gate verdict or tuner
record where there is one, a finer-cell run made here (``--reference``)
where none exists. The rows go to a JSON-lines file; ``--report`` turns it into
the table of ``design/antenna_estimate_bench_2026-12-22.md`` and into the
``BENCH`` dict that :mod:`silkrein.em.openems.antenna_estimate` decides with.

    antenna_estimate_bench.py run  --rows R.jsonl --cases ble,lte_mid --engine emerge [--mesh fine]
    antenna_estimate_bench.py run  --rows R.jsonl --cases ble --engine openems_quick --cell-mm 0.8
    antenna_estimate_bench.py run  --rows R.jsonl --cases ble_housing --reference --cell-mm 0.4
    antenna_estimate_bench.py report --rows R.jsonl

One solve at a time on a machine: run it under the box's solve lock.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
from silkrein.em.openems import antenna_estimate as est

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
#: The bare Z(f) of the mesh ladders of #641.
SOLVES = Path(__file__).resolve().parents[2] / "design" / "antenna_reference_solves_641"
HOUSING = [{"name": "case", "shape": "housing", "material": {"eps_r": 3.0, "tan_delta": 0.01},
            "wall_mm": 2.0, "gap_xy_mm": 1.0, "gap_top_mm": 1.0, "gap_bottom_mm": 3.0}]
#: A pouch cell under the board's ground end, 1 mm below it, 2 mm short of the
#: ground's edge: the usual place, and it still loads the antenna.
BATTERY = [{"name": "cell", "shape": "box", "material": "battery", "z_ref": "bottom",
            "x_mm": [2.0, 33.0], "y_mm": [2.0, 18.0], "z_mm": [-5.0, -1.0]}]
#: The same cell inside a housing with the room for it.
PRODUCT = [{**HOUSING[0], "gap_bottom_mm": 6.0}, *BATTERY]

#: name -> board, f0, band, bar, what is around it, and where the fine record is.
CASES: dict[str, dict] = {
    "ble": {"pcb": "openems_2442/ble_ifa.kicad_pcb", "f0": 2.44175e9,
            "band": [2.4e9, 2.4835e9], "bar": -10.0,
            "tuner": "openems_2442/ble_ifa.ifa_result.json"},
    "wifi5": {"pcb": "openems_2759/wifi5_ifa.kicad_pcb", "f0": 5.5e9,
              "band": [5.15e9, 5.85e9], "bar": -10.0,
              "gate": "openems_2759/wifi5_ifa.antenna_verdict.json",
              "tuner": "openems_2759/wifi5_ifa.ifa_result.json"},
    "lte_mid": {"pcb": "openems_2762/lte_mid_ifa.kicad_pcb", "f0": 1.94e9,
                "band": [1.71e9, 2.17e9], "bar": -6.0,
                "gate": "openems_2762/lte_mid_ifa.antenna_verdict.json",
                "tuner": "openems_2762/lte_mid_ifa.ifa_result.json"},
    "lora": {"pcb": "openems_2624/lora_matched.kicad_pcb", "f0": 915e6,
             "band": [902e6, 928e6], "bar": -10.0,
             # The finest cell of six runs within 0.5 %. The tuner's own record of this
             # board is 5.7 % below them (#641).
             "solve": ("lora", "lora_c039", "im_z_series_crossing", 906e6)},
    # A routed product board (52 vias, 293 pads and tracks), for wall time only: its mesh
    # ladder has not converged (#641).
    "tag": {"pcb": "../../../experiments/asset_tag_ble_2026-07-25/boards/tag_pcb_antenna/"
                   "tag_pcb_antenna.kicad_pcb", "f0": 2.45e9, "band": [2.4e9, 2.4835e9],
            "bar": -10.0, "port": {"at": [23.5, 8.9], "width_mm": 0.9, "axis": "y"}},
    "ble_housing": {"pcb": "openems_2442/ble_ifa.kicad_pcb", "f0": 2.44175e9,
                    "band": [2.4e9, 2.4835e9], "bar": -10.0, "bodies": HOUSING},
    "ble_battery": {"pcb": "openems_2442/ble_ifa.kicad_pcb", "f0": 2.44175e9,
                    "band": [2.4e9, 2.4835e9], "bar": -10.0, "bodies": BATTERY},
    # Both at once, as a product has them.
    "ble_product": {"pcb": "openems_2442/ble_ifa.kicad_pcb", "f0": 2.44175e9,
                    "band": [2.4e9, 2.4835e9], "bar": -10.0, "bodies": PRODUCT},
    # In air, so that a moment-method wire dipole is its reference.
    "dipole": {"dipole": {"length": 60.0, "width": 1.0, "gap": 1.0, "h": 0.8, "eps_r": 1.001,
                          "tan_d": 0.0},
               "f0": 2.37e9, "band": [2.33e9, 2.41e9], "bar": -10.0},
}


def write_dipole(path: Path, *, length: float, width: float, gap: float, h: float,
                 eps_r: float, tan_d: float) -> dict:
    """A strip dipole on ``F.Cu`` of a bare laminate, fed across its gap; returns the port."""
    w, b = length + 10.0, 20.0
    cx, cy, half = w / 2, b / 2, width / 2

    def arm(x0: float, x1: float) -> str:
        pts = " ".join(f"(xy {x:g} {y:g})" for x, y in (
            (x0, cy - half), (x1, cy - half), (x1, cy + half), (x0, cy + half)))
        return (f'(gr_poly (pts {pts}) (stroke (width 0) (type solid)) (fill yes) '
                '(layer "F.Cu"))')

    corners = [(0, 0), (w, 0), (w, b), (0, b)]
    edge = "\n".join(
        f'(gr_line (start {p[0]:g} {p[1]:g}) (end {q[0]:g} {q[1]:g}) '
        '(stroke (width 0.1) (type solid)) (layer "Edge.Cuts"))'
        for p, q in zip(corners, [*corners[1:], corners[0]], strict=True))
    path.write_text(f"""(kicad_pcb (version 20241229) (generator "estimate_bench")
(general (thickness {h + 0.07:g})) (paper "A4")
(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
(setup (stackup (layer "F.Cu" (type "copper") (thickness 0.035))
(layer "dielectric 1" (type "core") (thickness {h:g}) (epsilon_r {eps_r:g}) (loss_tangent {tan_d:g}))
(layer "B.Cu" (type "copper") (thickness 0.035))))
(net 0 "")
{arm(cx - length / 2, cx - gap / 2)}
{arm(cx + gap / 2, cx + length / 2)}
{edge}
)
""")
    return {"at": [cx, cy], "gap_mm": gap, "width_mm": width, "direction": "x"}


def dipole_impedance(freq_hz: np.ndarray, length_mm: float, width_mm: float,
                     modes: int = 81) -> np.ndarray:
    """Zin of a thin centre-fed dipole by the moment method: Galerkin with piecewise
    sinusoidal modes (Richmond, 1974), a strip taken as the wire of a quarter of its
    width. The induced-EMF formula assumes one sine for the current and puts this
    dipole's |S11| minimum 1.3 % high."""
    from scipy.linalg import solve_toeplitz
    a, d = width_mm / 4, length_mm / (modes + 1)
    nodes, weights = np.polynomial.legendre.leggauss(24)
    drive = np.eye(modes)[modes // 2].astype(complex)
    out = []
    for f in np.asarray(freq_hz, float):
        k = 2 * np.pi * f / 299_792_458e3

        def field(z: np.ndarray, k: float = k) -> np.ndarray:
            r0, r1, r2 = (np.sqrt(a * a + (z + s) ** 2) for s in (0.0, -d, d))
            g = [np.exp(-1j * k * r) / r for r in (r0, r1, r2)]
            return -29.9792458j / np.sin(k * d) * (g[1] + g[2] - 2 * np.cos(k * d) * g[0])

        z_m = np.zeros(modes, complex)
        for m in range(modes):
            edges = np.linspace(0.0, d, (40 if m < 3 else 2) + 1)
            half = np.diff(edges)[:, None] / 2
            t = (half * nodes + edges[:-1, None] + half).ravel()
            w = (half * weights).ravel() * np.sin(k * (d - t)) / np.sin(k * d)
            z_m[m] = -np.sum(w * (field(m * d + t) + field(m * d - t)))
        out.append(1 / solve_toeplitz((z_m, z_m), drive)[modes // 2])
    return np.array(out)


def _request(case: dict, tmp: str) -> dict:
    port, pcb = case.get("port"), None
    if "dipole" in case:
        pcb = Path(tmp) / "dipole.kicad_pcb"
        port = write_dipole(pcb, **case["dipole"])
    else:
        pcb = FIXTURES / case["pcb"]
    return est._request(pcb, "AE1", case["f0"], case["band"], case["bar"], port, 900.0)


def _figures(sweep: dict, req: dict, near_hz: float | None = None, kind: str | None = None) -> dict:
    """The compared figures of a sweep: the tool's own, ``f_dip_hz`` with the
    board's match on it, and ``bare_hz`` of the antenna itself. With ``kind`` the
    latter is the feature of that kind nearest ``near_hz``: a dip and an Im Z
    crossing of one mode are different frequencies."""
    from silkrein.em.openems.antenna_gate import antenna_verdict
    r = est._reading({"efficiency": {}, **sweep}, req["elements"], req, None)
    out = {k: r[k] for k in ("f_dip_hz", "resonance_kind", "s11_at_f0_db", "worst_in_band_db",
                             "covered_frac", "z_at_f0_ohm", "efficiency")}
    own = r.get("bare", r)
    out.update(bare_hz=own["f_dip_hz"], bare_kind=own["resonance_kind"])
    if kind:
        v = antenna_verdict(sweep["freq_hz"], sweep["re"], sweep["im"], f0_hz=req["f0_hz"],
                            band_hz=req["band_hz"], z_ref_ohm=req["z0"])
        same = [c["f_hz"] for c in v["candidates"] if c["kind"] == kind]
        if same:
            out.update(bare_hz=min(same, key=lambda f: abs(f - near_hz)), bare_kind=kind)
    return out


def reference(name: str, rows: list) -> dict | None:
    """The fine figures of a case: a kept sweep, the gate's record, else the tuner's
    sweep, else the ``--reference`` row."""
    case = CASES[name]
    if "dipole" in case:
        with tempfile.TemporaryDirectory() as tmp:
            req = _request(case, tmp)
        f = np.linspace(0.8 * case["f0"], 1.2 * case["f0"], 201)
        z = dipole_impedance(f, case["dipole"]["length"], case["dipole"]["width"])
        return {**_figures({"freq_hz": f, "re": z.real, "im": z.imag, "efficiency": {
            "radiation_efficiency": 1.0, "total_efficiency": None}}, req),
            "source": "moment-method wire"}
    if "solve" in case:
        board, rung, kind, near = case["solve"]
        sweep = json.loads((SOLVES / f"{board}.zin.json").read_text())[rung]
        cells = json.loads((SOLVES / "figures.json").read_text())[rung]["engine_cells"]
        return {**_figures(sweep, _request(case, ""), near, kind),
                "source": f"mesh ladder {rung}", "cells": cells}
    if "tuner" not in case:
        return next((r for r in rows if r["case"] == name and r["engine"] == "reference"), None)
    rec = json.loads((FIXTURES / case["tuner"]).read_text())
    best = rec.get("result", rec)["best"]
    t, m = best["resonance"]["band_trace"], best["metrics"]
    req = _request(case, "")
    ref = {**_figures({"freq_hz": t["f_hz"], "re": t["re_z_ohm"], "im": t["im_z_ohm"],
                       "efficiency": {"radiation_efficiency": m["radiation_efficiency"],
                                      "total_efficiency": m["radiation_efficiency"]
                                      * m["mismatch_efficiency"]}}, req),
           "source": "tuner record", "cells": best["setup"]["cells"]}
    if "gate" in case:
        g = json.loads((FIXTURES / case["gate"]).read_text())["antennas"]["AE1"]
        ref.update(f_dip_hz=g["resonance"]["f_hz"], resonance_kind=g["resonance"]["kind"],
                   bare_hz=g["bare"]["resonance"]["f_hz"],
                   bare_kind=g["bare"]["resonance"]["kind"],
                   s11_at_f0_db=g["s11"]["at_f0_db"], worst_in_band_db=g["s11"]["in_band_max_db"],
                   covered_frac=g["coverage"]["covered_frac"], source="gate verdict",
                   cells=(g.get("mesh") or {}).get("estimated_cells"))
    return ref


def run_case(name: str, args: argparse.Namespace) -> dict:
    """One engine on one case, as a row."""
    case = CASES[name]
    with tempfile.TemporaryDirectory() as tmp:
        req, t0 = _request(case, tmp), time.monotonic()
        model = est.board_model(req["pcb"], req["port"], f0_hz=req["f0_hz"],
                                bodies=case.get("bodies"))
        kind = est.structure_class(req["f0_hz"], model["port"], model["drawn"],
                                   routed=est._is_routed(model), film=est._is_film(model))
        row = {"case": name, "class": kind,
               "engine": "reference" if args.reference else args.engine}
        if args.engine == "closed_form":
            form = est.closed_form_resonance(model, req["f0_hz"])
            return {**row, "level": "-", "f_dip_hz": form["f_res_hz"],
                    "copper_length_mm": form["length_mm"],
                    "wall_s": round(time.monotonic() - t0, 2)}
        if args.engine == "emerge":
            sweep = est.emerge_solve(model, f0_hz=req["f0_hz"], mesh=args.mesh, timeout_s=900)
            row["level"] = args.mesh
        else:
            req["quick"] = {k: v for k, v in (("resolution_mm", args.cell_mm),
                                              ("end_criteria", args.end_criteria)) if v}
            sweep = est._openems_quick({**req, "bodies": case.get("bodies")})
        wall = round(time.monotonic() - t0, 1)
        if not sweep.get("ok"):
            return {**row, "error": sweep["error"], "wall_s": wall}
        if args.engine != "emerge":
            row["level"] = f"{sweep['size']['cell_mm']} mm"
        row.update(_figures(sweep, req), wall_s=wall, size=sweep["size"])
        row["sweep"] = {a: np.round(sweep[a], 4).tolist() for a in ("freq_hz", "re", "im")}
        return row


def errors(row: dict, ref: dict) -> dict:
    """``row`` against ``ref``: ``f_pct`` of the dip the tool returns, ``bare_pct`` of
    the antenna without its match, worst in-band dB, efficiency points. The closed
    form has no match, so it is held to the antenna's own resonance."""
    if "sweep" not in row:
        return {"f_hz": row["f_dip_hz"], "f_pct": 100 * (row["f_dip_hz"] / ref["bare_hz"] - 1)}
    own = row["bare_hz"]
    if row["bare_kind"] != ref["bare_kind"]:      # another feature of the same mode
        req = _request(CASES[row["case"]], tempfile.gettempdir())
        own = _figures(row["sweep"], req, ref["bare_hz"], ref["bare_kind"])["bare_hz"]
    a, b = (x["efficiency"].get("radiation_efficiency") for x in (row, ref))
    return {"f_hz": row["f_dip_hz"], "f_pct": 100 * (row["f_dip_hz"] / ref["f_dip_hz"] - 1),
            "bare_pct": 100 * (own / ref["bare_hz"] - 1), "worst_db": row["worst_in_band_db"],
            "s11_db": row["worst_in_band_db"] - ref["worst_in_band_db"],
            "eff_pp": 100 * (a - b) if a and b else None}


def summarize(rows: list, levels: dict) -> dict:
    """``BENCH``: worst absolute error by engine and class, at the engine's own level.

    A class with a body around the board is never better than the same antenna
    bare: its reference is a 0.5 mm solve, itself 0.9 % off the fine record on
    the bare 2.44 GHz board. Nor is a trace antenna outside 1.2 to 7.2 GHz better than
    the ones inside: its one board can hit by luck, and 0.1 dB at -2 dB says little of
    the error at -10 dB."""
    out: dict = {}
    for row in rows:
        ref = reference(row["case"], rows)
        if row["engine"] == "reference" or "error" in row or ref is None:
            continue
        if levels.get(row["engine"], row["level"]) not in (row["level"], "default"):
            continue
        if row["engine"] == "openems_quick" and not row.get("default_cell"):
            continue
        e = errors(row, ref)
        cell = out.setdefault(row["engine"], {}).setdefault(
            row["class"], {"n": 0, "f_pct": 0.0, "s11_db": None, "eff_pp": None})
        cell["n"] += 1
        e["f_pct"] = max(abs(e["f_pct"]), abs(e.get("bare_pct", 0.0)))
        for k in ("f_pct", "s11_db", "eff_pp"):
            if e.get(k) is not None:
                cell[k] = round(max(cell[k] or 0.0, abs(e[k])), 1)
    for classes in out.values():
        for name, cell in classes.items():
            bare = classes.get("trace" if name.startswith("trace") else name.partition("+")[0], {})
            cell.update({k: max(cell[k], bare[k]) for k in ("f_pct", "s11_db", "eff_pp")
                         if cell[k] is not None and bare.get(k) is not None})
    return out


def report(rows: list) -> str:
    """The results table, then ``BENCH``."""
    lines = ["| case | engine | level | size | wall s | f_dip GHz | error % | bare error % "
             "| worst in band dB | error dB | radiation eff. | error points |", "|" + "---|" * 12]
    for row in sorted(rows, key=lambda r: (list(CASES).index(r["case"]), r["engine"], r["wall_s"])):
        ref = None if row["engine"] == "reference" else reference(row["case"], rows)
        size = row.get("size") or {}
        n = size.get("tets") or size.get("cells")
        if "error" in row or ref is None:
            why = ("refused: " + row["error"].partition(":")[0].partition(";")[0]
                   if "error" in row else f"{row['f_dip_hz'] / 1e9:.3f}")
            lines.append(f"| {row['case']} | {row['engine']} | {row.get('level', '-')} | "
                         f"{n or '-'} | {row['wall_s']} | {why} |" + " - |" * 6)
            continue
        e = errors(row, ref)
        eff = (row.get("efficiency") or {}).get("radiation_efficiency")

        def fmt(v: float | None, spec: str) -> str:
            return "-" if v is None else format(v, spec)
        lines.append(
            f"| {row['case']} | {row['engine']} | {row['level']} | {n or '-'} | {row['wall_s']} | "
            f"{e['f_hz'] / 1e9:.3f} | {fmt(e['f_pct'], '+.1f')} | "
            f"{fmt(e.get('bare_pct'), '+.1f')} | {fmt(e.get('worst_db'), '.1f')} | {fmt(e.get('s11_db'), '+.1f')} | "
            f"{fmt(eff, '.2f')} | {fmt(e.get('eff_pp'), '+.0f')} |")
    lines += ["", "References:", ""]
    for name in CASES:
        ref = reference(name, rows)
        if ref:
            lines.append(f"* {name}: {ref.get('source', 'fine openEMS run')} — "
                         f"{ref['f_dip_hz'] / 1e9:.3f} GHz, bare {ref['bare_hz'] / 1e9:.3f} GHz "
                         f"({ref['bare_kind']}), worst in "
                         f"band {ref['worst_in_band_db']} dB, efficiency {ref['efficiency']}")
    return "\n".join([*lines, "", "BENCH = " + json.dumps(
        summarize(rows, {"emerge": "fast"}), indent=4)])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=("run", "report"))
    ap.add_argument("--rows", type=Path, required=True)
    ap.add_argument("--cases", default=",".join(CASES))
    ap.add_argument("--engine", choices=sorted(est.ENGINES), default="openems_quick")
    ap.add_argument("--mesh", choices=sorted(est.EMERGE_MESH), default="fast")
    ap.add_argument("--cell-mm", type=float, default=None, help="default: the quick tier's own")
    ap.add_argument("--end-criteria", type=float, default=None)
    ap.add_argument("--reference", action="store_true", help="file the row as the fine reference")
    a = ap.parse_args()
    if a.action == "report":
        print(report([json.loads(ln) for ln in a.rows.read_text().splitlines()]))
        return 0
    failed = False
    for name in a.cases.split(","):
        if a.engine == "closed_form" and CASES[name].get("bodies"):
            continue                              # it refuses them
        row = run_case(name, a)
        row["default_cell"] = a.cell_mm is None
        failed |= "error" in row
        with a.rows.open("a") as fh:
            fh.write(json.dumps(row) + "\n")
        print(json.dumps({k: v for k, v in row.items() if k != "sweep"}), flush=True)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
