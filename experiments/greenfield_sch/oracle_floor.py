"""Semantic-oracle FLOOR — the ratchet that makes a convention defect un-shippable.

The geometric lex + ERC are blind to convention (a decap on a feedback/control pin, a
doubled wire); ``oracle.py`` encodes those as rules. This floor RUNS them on the whole
corpus and gates:

  * the 7 SYNTHETIC fixtures must score 0 on the high-confidence rule
    (``decap_on_sense_pin``) — proves no false positives AND locks them clean.
  * the solar CLUSTERS carry a recorded DEBT ledger (the known convention defects the
    motifs still emit). The ledger may only SHRINK — a build that adds a NEW violation
    fails. Driving a cluster's count to its target ratchets the ledger tighter.

Run:  cd kicad_mcp && .venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/oracle_floor.py
"""
from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for, _lib_id
from kicad_mcp.authoring.sch_gd.ir import Geometry
from kicad_mcp.authoring.sch_gd.verification import golden

import auto
import oracle
from motifs import snap_parts_to_grid, destack_pwr_flags

SYNTH = ["i2c_bidir_ports", "mcu_quad_decoupling", "crystal_load_caps",
         "regulator_with_fb_and_indicator", "mosfet_gate_drive", "opamp_inverter",
         "powertree"]
CLUSTERS = ["cluster_u2", "cluster_u3", "cluster_u4", "cluster_u5"]

# Recorded DEBT (decap_on_sense_pin, doubled_wire) per cluster — the convention defects
# the motifs still emit (2026-06-20 baseline). A build may only meet-or-beat these; a
# NEW violation fails the floor. Shrink an entry when a motif fix clears it.
# 2026-06-20: decap_on_sense_pin 0 corpus-wide (recogniser anchors decaps on POWER pins
# + control_cap). doubled_wire RATCHETED via dedupe_collinear_wires (drop a same-net
# segment contained in another): u2 1→0, u3 2→0, u4 0, u5 1 — u5's residual is a PARTIAL
# overlap (neither segment contains the other) in the no-spread build the lex picks; the
# next target is the place_decoupling co-pin bus (the merge variant broke T-junction
# nets, reverted). Measured on the SHIPPED build (auto_build_best).
# 2026-06-21: inductor_bridges_sw added — every switching stage (u2 boost / u4 buck /
# u3 BQ cut-SW) draws the inductor as a connected SW→L→rail bridge (0 corpus-wide).
# 2026-06-21: floating_unplaced_part added — a part no recogniser claims keeps its board
# position (floats over the cluster). Synthetics = 0 (full coverage); the clusters carry a
# debt = recogniser-coverage gap. u3=8 is the dominant visual gap (status LEDs D5/D6 +
# series-R R29/R30/R7/R8 + bootstrap C4 + DNP J7); u4=5 / u5=3 are mostly TestPoints + DNP;
# u2=1 is the DNP J3. May only shrink as recognisers land.
# 2026-06-23: reversed_indicator_diode added — a rail-anode indicator LED whose rail pad is the
# CATHODE (drawn reverse-biased). 0 corpus-wide AFTER the extractor pin-swap correction
# (correct_polarised_pin_nets in build_subspec, default-on): D4(u5)/D6(u3) were reverse-biased
# in the raw extraction (rot-90/270 swap), now corrected so the anode lands on +3V0. Pinned at 0
# so a reversed diode can never silently re-ship.
# 2026-06-23: leg_through_sibling_body added (Slice 3c) — a placement wire from an IC pin to its
# OWN appendage that crosses ANOTHER appendage's body, the precise u3 saturated-edge staircase
# cram (the generic lex logged it only as wire_through_body). Build-independent geometry measure.
# 2026-06-23 (Slice 3c INTEGRATED): the saturated-edge 2D fan is now wired into the build for u3's
# left edge (auto.py _place_anchor → place_edge_fan, gated on saturated_edges). Fanning the dense
# left decaps/pulls/fb-divider OFF the pin rows into a routed up-column drove u3 leg_through_sibling
# 3→0 (the J7 fb_divider tap no longer crosses R1/R11, the C5 decap leg no longer crosses R9) and
# the left-edge LETHALS 5→1 (the residual 1 wire_through_foreign_pin is the RIGHT-edge i2c/R8 pull
# bank — Slice 3d, independent of the fan). u2/u4/u5 have NO saturated edge so the fan is a no-op
# (byte-identical staircase). Pinned at the new count: u3=0, all others 0.
CLUSTER_DEBT = {
    "cluster_u2": {"decap_on_sense_pin": 0, "doubled_wire": 0, "inductor_bridges_sw": 0,
                   "floating_unplaced_part": 1, "reversed_indicator_diode": 0,
                   "leg_through_sibling_body": 0},
    # u3 floater 6 with STAT/CE reconciliation ON (build_subspec reconcile=True, now the
    # default — barrier landed 2026-06-21): R7/R8 become placed pulls so 2 fewer floaters than
    # the raw split-net cut (which was 8). floating 6→5 (bootstrap_cap claims C4), then 5→1:
    # the rail-anode indicator placer PLACES D5/D6/R29/R30 — both go to the open lane below the
    # cluster (bound by the BQ25622_PG / BQ25622_STAT labels), since the buck-topology fix put L1
    # on the SW pin and the indicators' local lanes land in the (reservation-aware) edge fans.
    # Only J7 (a DNP connector, genuinely just a labelled stub) is left floating.
    "cluster_u3": {"decap_on_sense_pin": 0, "doubled_wire": 0, "inductor_bridges_sw": 0,
                   "floating_unplaced_part": 1, "reversed_indicator_diode": 0,
                   "leg_through_sibling_body": 0},
    "cluster_u4": {"decap_on_sense_pin": 0, "doubled_wire": 0, "inductor_bridges_sw": 0,
                   "floating_unplaced_part": 5, "reversed_indicator_diode": 0,
                   "leg_through_sibling_body": 0},
    # floating 3→2: the pin_bridge recogniser claims R6 (the REF/REF_RTN trim resistor — a
    # cross-pin bridge, not a pull/decap) off the free lane onto its pin pair. Then 2→1: D4 (the
    # FAULT indicator LED) is now in the cluster (cluster_assignments fix — it was mis-assigned to
    # cluster_u6) and the rail-anode placer draws the R27→D4→+3V0 chain in the open lane, bound by
    # the TPS25810_FAULT_N label — so R27 leaves the floater set with it. Only TP2 (a bare
    # testpoint, no motif) remains. NB the FAULT drive-label grazes the dense 100K pull-bank value
    # (one small clutter value_overlap, see clutter_floor) — accepted: a PLACED indicator beats a
    # floating one, and the is_free leg-cross guard keeps the chain itself crossing-free.
    "cluster_u5": {"decap_on_sense_pin": 0, "doubled_wire": 1, "inductor_bridges_sw": 0,
                   "floating_unplaced_part": 1, "reversed_indicator_diode": 0,
                   "leg_through_sibling_body": 0},
}


def _spec(fx):
    if fx == "powertree":
        from build_powertree import make_spec
        return make_spec()
    if fx.startswith("cluster_"):
        from _validate_solar_clusters_2026_06_20 import build_subspec  # not importable (dash)
        return build_subspec(fx)[0]
    return golden.load_spec(fx)


def _counts(fx, spec):
    # Measure the SHIPPED build (auto_build_best = the spread/no-spread measure-and-choose
    # the runners use), not a one-off auto_build — else the floor can say "clean" while the
    # shipped artifact carries a defect (the proxy-vs-reality gap). The plan is build-
    # independent (net-graph), so analyze() once for the plan-level rules.
    cat = _catalog_for(parse_spec(spec, strict=False), spec.get("_lib_symbols", {}))
    geom, parts, unhandled, _used = auto.auto_build_best(spec, cat)
    plan = auto.analyze(spec, parts, cat)[0]
    # the floater rule uses the SHIPPED build's unhandled (auto_build_best may leave a
    # rail-anode LED floating if placing it loses the measure-and-choose); the plan-level
    # rules use analyze's plan (net-graph, build-independent).
    rep = oracle.semantic_check(plan, geom, parts, cat, unhandled=unhandled)
    out = {}
    for v in rep["violations"]:
        out[v["rule"]] = out.get(v["rule"], 0) + 1
    return out


def main():
    fails = []
    print("=== SYNTHETIC fixtures (must be 0 decap_on_sense_pin) ===")
    for fx in SYNTH:
        c = _counts(fx, _spec(fx))
        bad = c.get("decap_on_sense_pin", 0)
        print(f"  {fx:34s} {c or 'clean'}")
        if bad:
            fails.append(f"{fx}: {bad} decap_on_sense_pin (synthetics must be 0)")

    print("=== solar CLUSTERS (debt ledger — may only shrink) ===")
    from _validate_solar_clusters_2026_06_20 import build_subspec  # noqa
    for cl in CLUSTERS:
        c = _counts(cl, build_subspec(cl)[0])
        debt = CLUSTER_DEBT[cl]
        flags = []
        for rule, ceil in debt.items():
            if c.get(rule, 0) > ceil:
                flags.append(f"{rule} {c.get(rule,0)}>{ceil}")
        for rule in c:
            if rule not in debt:
                flags.append(f"NEW rule {rule}:{c[rule]}")
        mark = "  <<< REGRESSION " + ", ".join(flags) if flags else ""
        print(f"  {cl:12s} {c or 'clean'}  (debt {debt}){mark}")
        if flags:
            fails.append(f"{cl}: {', '.join(flags)}")

    print()
    if fails:
        print("FLOOR FAILED:")
        for f in fails:
            print("  -", f)
        sys.exit(1)
    print("SEMANTIC FLOOR OK")


if __name__ == "__main__":
    # the validator module has dashes in its name; expose it under an importable alias
    import importlib.util
    p = Path(__file__).resolve().parent / "_validate_solar_clusters_2026-06-20.py"
    spec = importlib.util.spec_from_file_location("_validate_solar_clusters_2026_06_20", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    sys.modules["_validate_solar_clusters_2026_06_20"] = mod
    main()
