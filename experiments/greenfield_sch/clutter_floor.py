"""LEGIBILITY / CLUTTER FLOOR — the ratchet for text-label crowding.

The convention oracle (oracle.py / oracle_floor.py) catches *semantic* defects; the
geometric lex catches *collisions*. Neither gates the TEXT-LABEL clutter a human eye flags
on a busy render — value strings colliding, a net label drawn over the IC's own pin name,
a label buried inside the body. Those ARE measured (the production scorer's eyeball-truth
detectors, run via ``corpus_render.diagnose``) but were never RATCHETED in the sandbox, so
a build could quietly get busier. This floor closes that gap, the same way oracle_floor
locked the convention rules.

Two aggregate metrics per fixture (the handoff's two named classes):

  * ``label_on_pin``  = label_over_pin_text + label_inside_body
        a net label / rail glyph drawn ON the IC's pin-name band or inside its body.
  * ``value_overlap`` = annotation_over_annotation + annotation_over_foreign_body
                        + label_over_annotation
        a value/reference string colliding with another annotation or a foreign body.

Each fixture carries a recorded DEBT that may only SHRINK — a build that adds clutter fails.
Reduce a source, then tighten the entry. Measured on the SHIPPED build (auto_build_best)
serialized exactly as the runners ship it (same SER_KW).

Run:  cd kicad_mcp && .venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/clutter_floor.py
"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.serialize import serialize
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose

import auto

SER_KW = dict(paper="A4", center_on_page=True, relocate_crossing_stubs=True,
              horizontal_fields=True)

# Split label-on-pin into its HARD and SOFT kinds — lumping them (the old `label_on_pin`)
# hid hard↔soft shifts (a port label moved off a pin name (soft) and INTO a body (hard) read
# as "unchanged"). `label_in_body` is HARD (a net label buried in a symbol body — the worst
# legibility defect); `label_over_pin` is SOFT (a label grazing a pin name).
_LABEL_IN_BODY = {"label_inside_body"}
_LABEL_OVER_PIN = {"label_over_pin_text"}
_VALUE_OVERLAP = {"annotation_over_annotation", "annotation_over_foreign_body",
                  "label_over_annotation"}
_METRICS = ("label_in_body", "label_over_pin", "value_overlap")

SYNTH = ["i2c_bidir_ports", "mcu_quad_decoupling", "crystal_load_caps",
         "regulator_with_fb_and_indicator", "mosfet_gate_drive", "opamp_inverter",
         "powertree"]
CLUSTERS = ["cluster_u2", "cluster_u3", "cluster_u4", "cluster_u5"]

# Recorded DEBT (label_in_body HARD, label_over_pin SOFT, value_overlap) per fixture — the
# text-label clutter the motifs still emit (2026-06-21). May only meet-or-beat; a NEW overlap
# fails. Shrink an entry when a source fix clears it.
#   * bare-port labels grow OUTWARD off the pin (justify by edge, body-aware slide-clear).
#   * the buck's at-pin rail glyphs sit on an outboard stub.
#   * u5 label_in_body 3→0 (E-B1a): the CC1/CC2 overlaps were on DANGLING degree-1 ports
#     (Net-(U5-Pad11/13)), auto-named in the lossy cut. A label on a single-node net names
#     nothing, so auto.py suppresses a degree-1 AUTO-named port label (user-named interface
#     stubs like TPS25810_CHG_EN are kept). Honest cost: those pins now read as unconnected in
#     ERC — the upstream net reconciliation the cut still owes (io_labels/EXPERIMENTS.md).
#   * u4 label_over_pin 2→0 (E-B1b): auto-named FULLY-LOCAL appendage nets (every endpoint a
#     placed-and-wired passive/anchor, no port/2nd-anchor — e.g. u4 RSEL `Net-(R12-Pad1)`, EN
#     `Net-(C23-Pad1)`) are expressed entirely by drawn copper, so auto.py drops the redundant
#     label. u4 netlist provably unchanged (elec gate: unconnected + shorts identical). Rail
#     glyphs are PowerSym, untouched.
#   * u3 (2,6,6)→(1,5,5) (E-B1a + E-B1b): the 9 dangling floater ports lose their spurious
#     labels (E-B1a) + a redundant local decap label is dropped (E-B1b), clearing one HARD
#     in_body, one soft graze, and one value overlap. Seed-stable. u3 is the data-blocked
#     cluster (broken netlist from the lossy cut), so its labels stay imperfect, but every
#     suppressed one was provably redundant (elec gate: unconnected/shorts unchanged).
#   * pull-DOWN orientation (Track A): a pull whose rail net is GND is now drawn rail-DOWN
#     (R hangs to its GND glyph below the pin — conventional GND-down), with the glyph on a
#     short stub so the R's horizontal value field clears it. U4 R12 (RSEL/NC→GND) now points
#     down, freeing the space above for the OUT decaps (u4 stays 0/0/1, netlist whole). u3 R1
#     (also GND) goes rail-down too, +1 value graze in the data-blocked floater region (5→6) —
#     correct orientation, incidental crowding on the broken cut. powertree GND pull rail-down,
#     elec clean. The polarity was always recorded ("rail": GND); only placement ignored it.
#   * REMAINING label_in_body = u3's last boxed decap label (Track A territory): outward grows
#     into the R, inward into the IC body, perpendicular crosses an adjacent pin (a SHORT —
#     measured + reverted). value_overlap is mostly serialize field placement + u3 floaters.
#   * E-A2 (2026-06-21): IO net labels (SDA/SCL/INT, nRESET/BOOT0, the pull-up io labels) are
#     relocated OFF the IC pin tip out along the existing IC→R signal leg (motifs.
#     _io_label_far_end), clamped to the leg so they always ride on-net copper. Named-RAIL
#     labels (+3V0, VBUS, ...) get pushed OUTBOARD on a same-net stub (motifs.
#     _rail_label_outboard_guarded; body/glyph/pin-guarded with at-pin fallback on a crowded
#     edge). Cleared: i2c over_pin 3→0, mcu 2→0, cluster_u2 2→0, cluster_u3 5→3, cluster_u5 2→1
#     (u5 VBUS-on-OUT keeps the at-pin label — the only outboard slot there buries it in a cap
#     body / pierces a glyph). The relocation flipped cluster_u2's measure-and-choose selection
#     to the spread variant (lower lex now), which on the data-blocked cut reads +1 raw
#     unconnected (1→2) — a selection effect on an already-broken extraction, not a wiring bug;
#     every SYNTHETIC fixture stays netlist-whole and the oracle floor is unchanged.
#   * u3 value_overlap 6->5 (E-3a): serialize.py occupancy-aware field placement now extends the
#     Value-side search past the first clearance ring (2 extra outward rings at PROP_SEPARATION
#     multiples) and PROMOTES a longer offset ONLY when the first-ring pick lands the Value on a
#     FOREIGN BODY (annotation_over_foreign_body, area >= 0.5 mm^2) and the longer offset clears
#     it. Narrowed to the foreign-BODY kind so the move can only remove a HARD, never manufacture
#     one. Byte-impact is u3-ONLY (all 7 synth + u2/u4/u5 byte-identical; every passing golden
#     byte-identical).
#   * MERGE (2026-06-21): E-A2 (labels) + E-3a (value placement) combined — u3 takes E-A2's
#     over_pin=3 AND E-3a's value_overlap=5; u2 takes E-A2's over_pin=0. Verified by re-running
#     the floor on the merged tree (the two changes are independent: labels vs value text).
DEBT = {
    "i2c_bidir_ports":                 {"label_in_body": 0, "label_over_pin": 0, "value_overlap": 0},
    "mcu_quad_decoupling":             {"label_in_body": 0, "label_over_pin": 1, "value_overlap": 0},
    "crystal_load_caps":               {"label_in_body": 0, "label_over_pin": 0, "value_overlap": 1},
    "regulator_with_fb_and_indicator": {"label_in_body": 0, "label_over_pin": 0, "value_overlap": 1},
    "mosfet_gate_drive":               {"label_in_body": 0, "label_over_pin": 0, "value_overlap": 0},
    "opamp_inverter":                  {"label_in_body": 0, "label_over_pin": 0, "value_overlap": 0},
    "powertree":                       {"label_in_body": 0, "label_over_pin": 1, "value_overlap": 0},
    "cluster_u2": {"label_in_body": 0, "label_over_pin": 0, "value_overlap": 0},
    # u3 reconciled (reconcile=ON default): over_pin 3→2 (the rail-anode placer drops each
    # indicator's +3V0 glyph on a stub below the LED). value_overlap 4→2 (placed indicators), then
    # 2→3: the exit-port labels (VBUS/PMID/SW/SCL/SDA/INT name the BQ's off-cluster pins so the
    # cluster reads with named exits instead of bare stubs — and unconn dropped 7→1) cost one
    # value graze on the now-named right edge.
    # region-reservation Slice 1: the cut-SW buck output decaps (C7/C8) leave the SYS-pin row for a
    # clean band below the IC, so they stop grazing the +VSYS/+BATT pin labels: over_pin 2→1,
    # value_overlap 3→2.
    # Slice 2: the is_free label guard orients the cut-SW SW-node label OUTWARD (away from the
    # inductor) instead of growing it back over the body: label_in_body 1→0, label_over_pin 1→0.
    # Slice 3c (saturated-edge fan): the dense left decaps/pulls/divider fan into ONE vertical
    # up-column, packed at VPITCH so the top three bodies' value text (R9 100K / C5 4.7uF / R1 1K)
    # graze by one — value_overlap 2→3. JUSTIFIED: this single extra cosmetic graze BUYS the
    # left-edge LETHAL drop 5→1 (2 wire_through_body + 2 wire_through_foreign_pin cleared) and
    # leg_through_sibling_body 3→0 — the staircase cram (piled bodies + legs through siblings) is
    # gone (see renders/schematic/2026-06-23/u3-slice3c-after vs -before). A clean-but-tight column
    # beats a crossing pile.
    # Buck topology fix (L1 at the SW pin, sw_stub draw): the switch node is renamed to the short
    # canonical "SW" (reconcile_switch_node_nets) and its label placed one step out along the SW->L
    # wire, so it clears both the IC SW pin text and the inductor body/pins — no label_in_body /
    # label_over_pin added by moving L1 onto the (denser) right edge. value_overlap 3→2 (the C7/C8
    # output stage moved to its own SYS rail stage, one fewer +VSYS graze).
    "cluster_u3": {"label_in_body": 0, "label_over_pin": 0, "value_overlap": 2},
    # value_overlap 1→0: the EN-filter C23 steps out past the adjacent OUT/RSEL pin leads
    # (_control_cap_gap), so its rail-side wire no longer grazes the 0.1uF value (and the cap
    # body clears U4.4/U4.5 — the body_over_foreign_pin HARDs, not floor-tracked, also cleared).
    "cluster_u4": {"label_in_body": 0, "label_over_pin": 0, "value_overlap": 0},
    # value_overlap 6→5: R6 leaves the free lane (pin_bridge claims it across REF/REF_RTN), so
    # its free-lane value glyph no longer grazes a neighbour. Then 5→6: D4 (the FAULT indicator,
    # newly in-cluster) is now PLACED as the R27→D4→+3V0 chain, bound by a TPS25810_FAULT_N label
    # at the FAULT pin — and that pin is buried (IC body on the inner sides, the 100K pull-bank
    # just outboard), so the drive-label's only stub direction grazes a 100K value (0.63 mm²).
    # An intentional tradeoff for the oracle floating 2→1 win (D4 no longer floats); the chain
    # itself is crossing-free (is_free leg-cross guard). The graze is the dense edge's, not the
    # placer's — clearing it needs the saturated-edge fan (Slice 3), not a label nudge.
    "cluster_u5": {"label_in_body": 0, "label_over_pin": 1, "value_overlap": 6},
}


def _spec(fx):
    if fx == "powertree":
        from build_powertree import make_spec
        return make_spec()
    if fx.startswith("cluster_"):
        from _validate_solar_clusters_2026_06_20 import build_subspec
        return build_subspec(fx)[0]
    return golden.load_spec(fx)


def _counts(fx, spec):
    cat = _catalog_for(parse_spec(spec, strict=False), spec.get("_lib_symbols", {}))
    geom, parts, _unh, _used = auto.auto_build_best(spec, cat)
    with tempfile.TemporaryDirectory() as td:
        sch = Path(td) / "p.kicad_sch"
        sch.write_text(serialize(geom, parts, cat, **SER_KW))
        diag = diagnose(sch, parse_spec(spec, strict=False))
    c = Counter(v["kind"] for v in diag["violations"])
    return {"label_in_body": sum(c[k] for k in _LABEL_IN_BODY),
            "label_over_pin": sum(c[k] for k in _LABEL_OVER_PIN),
            "value_overlap": sum(c[k] for k in _VALUE_OVERLAP)}


def main():
    # the validator module has dashes in its name; expose it under an importable alias
    p = Path(__file__).resolve().parent / "_validate_solar_clusters_2026-06-20.py"
    spec = importlib.util.spec_from_file_location("_validate_solar_clusters_2026_06_20", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    sys.modules["_validate_solar_clusters_2026_06_20"] = mod

    fails = []
    print("=== text-label CLUTTER floor (debt may only shrink) ===")
    for fx in SYNTH + CLUSTERS:
        c = _counts(fx, _spec(fx))
        debt = DEBT[fx]
        flags = [f"{k} {c[k]}>{debt[k]}" for k in c if c[k] > debt[k]]
        mark = "  <<< REGRESSION " + ", ".join(flags) if flags else ""
        print(f"  {fx:34s} in_body={c['label_in_body']:2d} over_pin={c['label_over_pin']:2d} "
              f"value={c['value_overlap']:2d}  (debt {debt}){mark}")
        if flags:
            fails.append(f"{fx}: {', '.join(flags)}")

    print()
    if fails:
        print("CLUTTER FLOOR FAILED:")
        for f in fails:
            print("  -", f)
        sys.exit(1)
    print("CLUTTER FLOOR OK")


if __name__ == "__main__":
    main()
