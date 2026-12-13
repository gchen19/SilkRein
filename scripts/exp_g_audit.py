#!/usr/bin/env python3
"""EXP-G measurement: wire_over_pin_text + full lex, ours (wire_hygiene on/off)
vs hand-wired gold, across the 8-fixture corpus.

The pin-text-escape pass lives inside ``run_on_spec``'s wire_hygiene block, so
"before EXP-G" == ``wire_hygiene`` with the pass removed is not separable here;
instead we report ours (full pipeline, EXP-G ON) vs GOLD, and the per-kind
wire_over_pin_text count which is the term EXP-G moves.

Usage: .venv/bin/python scripts/exp_g_audit.py
"""
from __future__ import annotations

import collections
import json
import sys
import tempfile
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
_PKG = _REPO / "kicad_mcp"
if str(_PKG) not in sys.path:
    sys.path.insert(0, str(_PKG))

from kicad_mcp.authoring.sch_gd.glue import run_on_spec        # noqa: E402
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file  # noqa: E402
from kicad_mcp.authoring.sch.boundary_score import score_schematic  # noqa: E402

FX = _PKG / "tests" / "datasets" / "hand_authored_references"
NAMES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]


def _wopt(score) -> int:
    return sum(1 for v in score.all() if v.kind.value == "wire_over_pin_text")


def main() -> None:
    print(f"{'fixture':22s} {'ours_lex':>16s} {'gold_lex':>16s} "
          f"{'wopt_ours':>9s} {'wopt_gold':>9s} {'Δ':>4s}")
    tot = collections.Counter()
    for n in NAMES:
        spec = json.loads((FX / n / "spec.json").read_text())
        res = run_on_spec(spec, wire_hygiene=True)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "c.kicad_sch"
            serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4")
            ours = score_schematic(out, spec=spec, detect_net_merge=True)
        gold = score_schematic(FX / n / "hand_wired.kicad_sch", spec=spec,
                               detect_net_merge=True)
        wo, wg = _wopt(ours), _wopt(gold)
        tot["ours"] += wo
        tot["gold"] += wg
        print(f"{n:22s} {str(ours.lex_tuple()):>16s} {str(gold.lex_tuple()):>16s} "
              f"{wo:9d} {wg:9d} {wo - wg:+4d}")
    print(f"{'TOTAL':22s} {'':>16s} {'':>16s} "
          f"{tot['ours']:9d} {tot['gold']:9d} {tot['ours'] - tot['gold']:+4d}")


if __name__ == "__main__":
    main()
