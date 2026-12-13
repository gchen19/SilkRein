#!/usr/bin/env python3
"""EXP-B: are the 'cascade-prone' levers actually wins that the BLIND gate hid?

Each lever (decap_anchor, align_decaps, power_avoid_wires, joint_power_annotation)
is default-OFF because, judged by the light-pool gate (which is blind to
label/pin-text/power geometry), turning it on looked neutral-or-worse. Here we
judge every lever combo by the HONEST production score (score_schematic on the
serialized .kicad_sch, WITH driven_power_nets — the artifact that actually ships)
and report the best-per-fixture vs the shipped default vs the hand gold.

If honest-scored best beats default on several fixtures, the blindness has cost
real wins, and an honest-cost-gated outer loop closes part of the gap with ZERO
new placement/routing code.
"""
from __future__ import annotations

import itertools
import json
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from kicad_mcp.authoring.pcb_writer import parse_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd.glue import run_on_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file  # noqa: E402
from kicad_mcp.authoring.sch.boundary_score import score_schematic  # noqa: E402

FX = REPO / "tests" / "datasets" / "hand_authored_references"
FIXTURES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]
GOLD = {
    "bq25622_charger": (0, 0, 10, 3), "crystal_load_caps": (0, 2, 7, 1),
    "crystal_rotated": (0, 2, 6, 0), "dual_ldo_power_tree": (0, 0, 7, 3),
    "four_sided_chip": (0, 0, 10, 1), "mcu_quad_decoupling": (0, 2, 11, 1),
    "opamp_inverter": (0, 0, 5, 0), "signal_bus_crossing": (0, 0, 6, 1),
}

# The four "cascade-prone" levers, plus refine on/off.
LEVERS = ["decap_anchor", "align_decaps", "power_avoid_wires", "joint_power_annotation"]


def honest_lex(res, circuit):
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "c.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                          driven_power_nets=res.driven_power_nets)
        return score_schematic(out, spec=circuit, detect_net_merge=True).lex_tuple()


def softcos(lex):
    return lex[2] + lex[3]


def main():
    # Build the combo set: default + each single lever + all-on. (Keep it tractable.)
    combos = [()]
    combos += [(l,) for l in LEVERS]
    combos += [tuple(LEVERS)]  # all four on
    # a couple of promising pairs
    combos += [("decap_anchor", "align_decaps"),
               ("power_avoid_wires", "joint_power_annotation")]

    tot_default = tot_best = tot_gold = 0
    print(f"{'fixture':<22} {'default(S+C)':>12} {'best(S+C)':>10} {'gold(S+C)':>10} "
          f"{'best combo':<45}")
    print("-" * 105)
    for name in FIXTURES:
        spec = json.loads((FX / name / "spec.json").read_text())
        circuit = parse_spec(spec, strict=False)
        results = []
        for combo in combos:
            kwargs = {l: (l in combo) for l in LEVERS}
            try:
                res = run_on_spec(spec, **kwargs)
                lex = honest_lex(res, circuit)
            except Exception as e:  # noqa: BLE001
                lex = None
                results.append((combo, None, f"ERR {type(e).__name__}"))
                continue
            results.append((combo, lex, ""))
        default_lex = next(lex for c, lex, _ in results if c == ())
        # best = lowest lethal/hard first, then soft+cos
        valid = [(c, lex) for c, lex, _ in results if lex is not None]
        best_combo, best_lex = min(valid, key=lambda cl: (cl[1][0], cl[1][1], softcos(cl[1])))
        gold = GOLD[name]
        tot_default += softcos(default_lex)
        tot_best += softcos(best_lex)
        tot_gold += softcos(gold)
        flag = "  <-- WIN" if softcos(best_lex) < softcos(default_lex) else ""
        print(f"{name:<22} {softcos(default_lex):>12} {softcos(best_lex):>10} "
              f"{softcos(gold):>10} {str(best_combo or '(default)'):<45}{flag}")
        # show the full lex for default and best
        print(f"    default={default_lex}  best={best_lex}  gold={gold}")
    print("-" * 105)
    print(f"{'TOTAL soft+cos':<22} {tot_default:>12} {tot_best:>10} {tot_gold:>10}")
    print(f"\nGap to gold: default={tot_default - tot_gold:+d}  "
          f"honest-best={tot_best - tot_gold:+d}  "
          f"(closed {tot_default - tot_best} of {tot_default - tot_gold} gap pts)")


if __name__ == "__main__":
    main()
