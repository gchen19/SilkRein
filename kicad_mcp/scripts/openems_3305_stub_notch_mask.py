#!/usr/bin/env python3
"""SR-3305 — the stub-notch fixture's stackup under JLCPCB's solder mask, through
the product path: ``synthesize_distributed_element`` -> ``emit_microstrip_board``
-> ``export_to_csxcad`` -> ``simulate_ports``.

**The rig is the gate's with 6 mm of air above and below the board**, not the
gate's own 2 mm / 0.5 mm. The gate's ``PML_8`` is eight cells deep and its box
has one cell under the ground plane, so the absorber reaches through the
board; that rig is known to tip on a mesh change (SR-3352), and the two z lines
a mask on both faces adds are such a change — MEASURED here: the BARE fixture
with only those two lines forced (no mask drawn) ends at 0 dB of its peak
energy with S21 up to +6.5 dB, and with the mask drawn the tail rises 55.8 dB.
With the absorber clear of the board the same boards decay to -40 dB in under
20000 steps. ``--gate-rig`` runs the gate's box anyway. Since #103 that is
``simulate_ports``' default, at least 6 mm each side, so the two are the same
box; the old 2 mm / 0.5 mm box is refused (``absorber_exceeds_air``).

Three boards, one rig, one after the other:

* ``bare``           — no mask declared: the fixture as it is gated;
* ``bare_under_mask``— the SAME copper on a board that declares the mask: what
  a bare-copper design does once the fab coats it;
* ``masked``         — the copper solved under the declared mask, on the board
  that declares it: what SR-3305 emits.

Prints each notch (parabolic fit through the |S21| minimum, so it is not
quantised to the sweep's bins) beside the closed-form expectation.

    PYTHONPATH=kicad_mcp kicad_mcp/.venv/bin/python \
        kicad_mcp/scripts/openems_3305_stub_notch_mask.py --out <dir>

One solve at a time on this box: run ``ci_solver_job.py --wait`` first.
"""
from __future__ import annotations

import argparse
import copy
import json
import time
from pathlib import Path

import kicad_mcp  # noqa: F401  (puts packages/*/src on sys.path)
import numpy as np

EXPECTED = (Path(__file__).resolve().parents[1]
            / "examples/phase_7c_openems/expected_stub_notch.json")
MASK = {"mask_thickness_mm": 0.01524, "mask_epsilon_r": 3.8,
        "mask_over_laminate_mm": 0.03048}
N_FREQ = 4001
AIR_MM = 6.0


def _notch(result: dict) -> dict:
    f = np.asarray(result["freq_hz"])
    s21 = np.asarray(result["s_db"]["S21"])
    band = (f >= 1.2e9) & (f <= 3.5e9)
    i = int(np.where(band)[0][int(np.argmin(s21[band]))])
    # the minimum of |S21| (linear) is a V; fit the parabola to |S21|^2
    p = (10.0 ** (s21[i - 2:i + 3] / 10.0))
    a, b, _c = np.polyfit(f[i - 2:i + 3] - f[i], p, 2)
    passband = float(np.median(s21[(f >= 0.5e9) & (f <= 1.0e9)]))
    return {"notch_bin_hz": float(f[i]), "notch_hz": float(f[i] - b / (2.0 * a)),
            "depth_db": passband - float(s21[i])}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--only", action="append",
                    choices=("bare", "bare_under_mask", "masked"))
    ap.add_argument("--gate-rig", action="store_true",
                    help="the gate's own air box (since #103 the default, 6 mm)")
    args = ap.parse_args()
    from silkroute.authoring.authoring.distributed_elements import (
        emit_microstrip_board,
        synthesize_distributed_element,
    )
    from silkroute.em.openems.run import simulate_ports

    expected = json.loads(EXPECTED.read_text())
    req = {"kind": "open_stub_notch", **expected["inputs"]}
    f0 = req["frequency_hz"]
    bare = synthesize_distributed_element(req)
    masked = synthesize_distributed_element(
        {**req, "stackup": {**req["stackup"], **MASK}})
    # the bare copper on a board that declares the mask: the bare plan, emitted
    # with the masked request's stackup record
    coated = copy.deepcopy(bare)
    coated["stackup"] = {**bare["stackup"], "solder_mask": masked["solder_mask"]}
    cases = {"bare": bare, "bare_under_mask": coated, "masked": masked}
    args.out.mkdir(parents=True, exist_ok=True)
    rig = {**expected["rig"], "n_freq": N_FREQ}
    if not args.gate_rig:
        rig.update(z_air_above_mm=AIR_MM, z_air_below_mm=AIR_MM)
    report = {"f0_hz": f0, "kicad_mcp": kicad_mcp.__path__[0], "rig": rig, "cases": {}}
    ee_bare, ee_masked = bare["stub"]["eps_eff"], masked["stub"]["eps_eff"]
    print(f"closed form: eps_eff {ee_bare} bare, {ee_masked} under the mask -> the bare "
          f"stub under the mask should notch {100 * ((ee_bare / ee_masked) ** 0.5 - 1):+.2f} % "
          f"from where it does bare", flush=True)
    for name in args.only or list(cases):
        plan = cases[name]
        emitted = emit_microstrip_board(plan, args.out / f"{name}.kicad_pcb")
        board = Path(emitted["path"])
        p1, p2 = (p["at"] for p in emitted["ports"])      # board coordinates
        t0 = time.time()
        w = plan["through_line"]["width_mm"]
        r = simulate_ports(board, [{"at": list(p), "width_mm": w, "axis": "y"}
                                   for p in (p1, p2)], driven_port=0, **rig)
        if not r.get("ok"):
            raise SystemExit(f"{name}: {r.get('error')}")
        health = r.get("engine_health") or {}
        row = {**_notch(r), "wall_s": round(time.time() - t0, 1),
               "health": {k: health.get(k) for k in (
                   "verdict", "final_energy_db", "tail_slope_db", "last_timestep")},
               "stub": plan["stub"], "impedance_basis": plan["impedance_basis"],
               "mesh": {k: r.get("mesh", {}).get(k) for k in ("lines", "estimated_cells")},
               "solder_mask": r.get("solder_mask")}
        row["notch_err_pct"] = 100.0 * (row["notch_hz"] - f0) / f0
        report["cases"][name] = row
        print(f"{name:16s} width {plan['stub']['width_mm']} mm, stub {plan['stub']['length_mm']} mm"
              f" -> notch {row['notch_hz'] / 1e9:.4f} GHz ({row['notch_err_pct']:+.2f} % of f0), "
              f"{row['depth_db']:.1f} dB deep, {row['wall_s']:.0f} s, run {row['health']}",
              flush=True)
        (args.out / "stub_notch_mask.json").write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
