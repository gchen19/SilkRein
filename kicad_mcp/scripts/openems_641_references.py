#!/usr/bin/env python3
"""Fine reference solves of three antennas, with a mesh ladder each (#641).

Each rung is one ``antenna_gate`` run on a copy of a committed board, in its own
directory. The compared quantity is the bare Z(f) at the feed port; the match is
applied by the gate as arithmetic.

    openems_641_references.py plan  --out DIR [RUNG ...]   # mesh only, no engine
    openems_641_references.py run   --out DIR RUNG         # one solve
    openems_641_references.py table --out DIR              # figures of the finished rungs
    openems_641_references.py keep  --out DIR              # write them to design/, no paths

One solve at a time on a machine: take the box's solve lock around ``run``.

What a rung changes, and why the cell alone is no ladder:

* The mesher puts 3 cells through a thin laminate at any cell. ``z`` adds the
  planes halfway between; repeating a plane the mesher already placed, rounded,
  makes a nanometre cell and a time step 10,000 times shorter.
* The finest x/y cell follows ``min_gap_mm``.
* The absorber is 8 background cells deep and the background is 5 cells, so the
  air margin is changed with the cell to keep the clear air constant.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
from silkrein.em.openems import antenna_gate as gate
from silkrein.em.openems import run_ports

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / "kicad_mcp" / "tests" / "fixtures"
KEPT = REPO / "design" / "antenna_reference_solves_641"
TAG = REPO / "experiments/asset_tag_ble_2026-07-25/boards/tag_pcb_antenna/tag_pcb_antenna.kicad_pcb"

#: board -> file and the gate arguments every rung shares.
BOARDS: dict[str, tuple[Path, dict]] = {
    "lora": (FIXTURES / "openems_2624/lora_matched.kicad_pcb",
             {"antenna_ref": "AE1", "f0_hz": 915e6, "band_hz": [902e6, 928e6]}),
    "wifi5": (FIXTURES / "openems_2759/wifi5_ifa.kicad_pcb",
              {"antenna_ref": "AE1", "f0_hz": 5.5e9, "band_hz": [5.15e9, 5.85e9]}),
    # No footprint is called AE1 here, and the board carries no port.
    "tag": (TAG, {"antenna_ref": "E1", "f0_hz": 2.45e9, "band_hz": [2.4e9, 2.4835e9],
                  "port": {"at": [23.5, 8.9], "width_mm": 0.9, "axis": "y"},
                  "nr_timesteps": 300_000}),
}


def _air(mm: float) -> dict:
    return dict.fromkeys(("air_margin_mm", "z_air_above_mm", "z_air_below_mm"), mm)


LORA_Z = {"mesh_override": {"z": [0.16833, 0.435, 0.70167]}}
#: rung -> (board, what differs from the gate's own recipe)
RUNGS: dict[str, tuple[str, dict[str, Any]]] = {
    "lora_base": ("lora", {}),
    "lora_z6": ("lora", LORA_Z),
    "lora_c055": ("lora", {**LORA_Z, "resolution_mm": 0.55, **_air(73.4)}),
    "lora_c039": ("lora", {**LORA_Z, "resolution_mm": 0.39, **_air(67.2)}),
    "lora_gap05": ("lora", {**LORA_Z, "min_gap_mm": 0.05}),
    "lora_air": ("lora", {**LORA_Z, **_air(107.4)}),
    "wifi5_base": ("wifi5", {}),
    "wifi5_c021": ("wifi5", {"resolution_mm": 0.21, **_air(26.5)}),
    "wifi5_c015": ("wifi5", {"resolution_mm": 0.15, **_air(24.2), "max_cells": 20_000_000}),
    "wifi5_gap05": ("wifi5", {"min_gap_mm": 0.05}),
    "wifi5_air": ("wifi5", _air(39.2)),
    "tag_base": ("tag", {}),
    # Coarser than the 0.3 mm default: a finer cell on this board is days of solving.
    "tag_c042": ("tag", {"resolution_mm": 0.42, **_air(35.3)}),
    # The smaller cell shortens the time step by a quarter, so the budget grows too.
    "tag_gap05": ("tag", {"min_gap_mm": 0.05, "max_cells": 25_000_000,
                          "nr_timesteps": 450_000}),
}
#: A finer smallest cell than this is a doubled mesh line, not a refinement.
MIN_CELL_MM = 0.01


class _Planned(Exception):
    """Carries the prepared solve out of the gate, before the engine."""


def _copy(name: str, out: Path) -> tuple[Path, dict]:
    board, knobs = RUNGS[name]
    src, shared = BOARDS[board]
    work = out / name
    work.mkdir(parents=True, exist_ok=True)
    pcb = work / src.name
    shutil.copy(src, pcb)
    if src.with_suffix(".kicad_pro").exists():
        shutil.copy(src.with_suffix(".kicad_pro"), work)
    return pcb, {**shared, "s11_max_db": -10.0, **knobs}


def plan(name: str, out: Path) -> dict:
    """The mesh the rung would solve on."""
    real = run_ports._prepare_sim

    def stop(*args, **kwargs):
        raise _Planned(real(*args, **kwargs))

    pcb, call = _copy(name, out / "plan")
    run_ports._prepare_sim = stop
    try:
        report = gate.antenna_gate(pcb, sim_dir=str(pcb.parent / "sim"), **call)
        return {"rung": name, "ok": False, "error": report.get("error") or report.get("reasons")}
    except _Planned as got:
        prep = got.args[0]
    finally:
        run_ports._prepare_sim = real
    if not prep.get("ok"):
        return {"rung": name, "ok": False, "error": prep.get("error")}
    grid = prep["fdtd"].GetCSX().GetGrid()
    lines = [np.unique(np.asarray(grid.GetLines(axis), float)) for axis in "xyz"]
    least = [float(np.diff(v).min()) for v in lines]
    return {"rung": name, "ok": min(least) >= MIN_CELL_MM,
            "cells": int(np.prod([len(v) for v in lines])), "lines": [len(v) for v in lines],
            "min_cell_mm": [round(v, 6) for v in least]}


def run(name: str, out: Path) -> dict:
    """Solve one rung and keep its report, which names local paths: do not commit it."""
    pcb, call = _copy(name, out)
    began = time.monotonic()
    report = gate.antenna_gate(pcb, sim_dir=str(pcb.parent / "sim"), **call)
    report["wall_s"] = round(time.monotonic() - began, 1)
    (pcb.parent / "report.json").write_text(json.dumps(report, indent=1, default=str))
    return figures(name, out)


def crossings(freq_hz: np.ndarray, z: np.ndarray) -> list[dict]:
    """Where Im Z changes sign: ``series`` if rising, ``anti`` if falling."""
    x = z.imag
    out = []
    for i in np.flatnonzero(np.sign(x[:-1]) != np.sign(x[1:])):
        t = x[i] / (x[i] - x[i + 1])
        out.append({"kind": "series" if x[i + 1] > x[i] else "anti",
                    "f_mhz": round(float(freq_hz[i] + t * (freq_hz[i + 1] - freq_hz[i])) / 1e6, 2),
                    "r_ohm": round(float(z.real[i] + t * (z.real[i + 1] - z.real[i])), 2)})
    return out


def figures(name: str, out: Path) -> dict:
    """The compared figures of a finished rung."""
    rep = json.loads((out / name / "report.json").read_text())
    row = {"rung": name, "wall_s": rep.get("wall_s"), "stage": rep.get("stage"),
           "refused_on": rep.get("refused_on"), "reasons": rep.get("reasons"),
           "error": rep.get("error")}
    health = rep.get("engine_health") or {}
    row.update({k: health.get(k) for k in ("verdict", "healthy", "final_energy_db",
                                           "run_timesteps", "engine_cells", "dropped_primitives")})
    for key, part in (("matched", rep), ("bare", rep.get("bare") or rep)):
        s11 = part.get("s11") or {}
        row[key] = {**{k: (part.get("resonance") or {}).get(k) for k in ("f_hz", "r_ohm", "kind")},
                    "s11_min_hz": s11.get("f_min_hz"), "s11_min_db": s11.get("min_db"),
                    "worst_db": s11.get("in_band_max_db"), "at_f0_db": s11.get("at_f0_db")}
    board = BOARDS[RUNGS[name][0]]
    zin = gate.load_zin_sweep(out / name / board[0].name, board[1]["antenna_ref"])
    if zin is not None:
        z = np.interp(board[1]["f0_hz"], zin["freq_hz"], zin["z"].real) \
            + 1j * np.interp(board[1]["f0_hz"], zin["freq_hz"], zin["z"].imag)
        row["im_z_zero"] = crossings(np.asarray(zin["freq_hz"], float), zin["z"])
        row["z_f0_ohm"] = [round(float(z.real), 2), round(float(z.imag), 2)]
    return row


def _pathless(value):
    """``value`` with every absolute path cut to its file name."""
    if isinstance(value, dict):
        return {k: _pathless(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_pathless(v) for v in value]
    if isinstance(value, str) and value.startswith("/"):
        return Path(value).name
    return value


def keep(out: Path) -> dict:
    """Write what the record cites: figures, each board's baseline verdict, every Z(f)."""
    KEPT.mkdir(exist_ok=True)
    rows = {}
    for board, (src, shared) in BOARDS.items():
        sweeps = {}
        for name in (n for n, rung in RUNGS.items() if rung[0] == board):
            rows[name] = _pathless(figures(name, out))
            zin = gate.load_zin_sweep(out / name / src.name, shared["antenna_ref"])
            sweeps[name] = {"freq_hz": [round(float(f), 1) for f in zin["freq_hz"]],
                            "re": [round(float(v), 4) for v in zin["z"].real],
                            "im": [round(float(v), 4) for v in zin["z"].imag]}
        (KEPT / f"{board}.zin.json").write_text(json.dumps(sweeps) + "\n")
        side = out / f"{board}_base" / f"{src.stem}.antenna_verdict.json"
        (KEPT / f"{board}_base.verdict.json").write_text(
            json.dumps(_pathless(json.loads(side.read_text())), indent=1) + "\n")
    (KEPT / "figures.json").write_text(json.dumps(rows, indent=1) + "\n")
    return {"kept": KEPT.name, "rungs": len(rows)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("what", choices=("plan", "run", "table", "keep"))
    ap.add_argument("rungs", nargs="*", metavar="RUNG")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_intermixed_args()
    if unknown := sorted(set(args.rungs) - set(RUNGS)):
        ap.error(f"no such rung: {unknown}; the rungs are {list(RUNGS)}")
    if args.what == "run" and len(args.rungs) != 1:
        ap.error("run takes one rung, so that the solve lock is held for one solve")
    if args.what == "keep":
        print(json.dumps(keep(args.out)))
        return 0
    names = args.rungs or [n for n in RUNGS if args.what == "plan"
                           or (args.out / n / "report.json").exists()]
    rows = [{"plan": plan, "run": run, "table": figures}[args.what](n, args.out) for n in names]
    for row in rows:
        print(json.dumps(row), flush=True)
    return 0 if all(r.get("ok", True) for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
