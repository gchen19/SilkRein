"""Four-sided fanout toy — validates the two-phase MotifBlock architecture (motif_blocks.py) in
isolation: a QFN with a DECAP and a PULL on EVERY side, fanned out on all four edges.

Phase 1 synthesizes each block clean + gravity-locked (decap GND-down, pull rail-up); phase 2
(``fanout_place``) packs them around the IC, one wire each, never rotating a block. The gate:
netlist == spec, 0-lethal, and EVERY decap GND glyph points DOWN.

    cd kicad_mcp && .venv/bin/python ../experiments/greenfield_sch/build_blocks_toy.py [label]
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.serialize import serialize
from kicad_mcp.authoring.sch_gd.ir import Geometry

from harness import measure, electrical
from motifs import ic_power_glyphs
from motif_blocks import fanout_place

RENDERS = HERE / "renders"
SER_KW = dict(paper="A4", center_on_page=True, relocate_crossing_stubs=True, horizontal_fields=True)

# Reuse the corpus QFN16 symbol (16 pins, 4 sides).
QFN_SPEC = (Path(__file__).resolve().parents[2]
            / "kicad_mcp/tests/datasets/hand_authored_references/four_sided_chip/spec.json")


def make_spec():
    lib = json.loads(QFN_SPEC.read_text()).get("_lib_symbols", {})
    # one VCC power pin per side (decap) + one IO pin per side (pull to VCC) + one GND pin per side.
    # QFN16 sides + tangent order: BOTTOM 1-4, RIGHT 5(low)-8(high), TOP 9-12, LEFT 13(high)-16(low).
    # Put the decap (grows DOWN) on the LOWER pin of each L/R side and the pull (grows UP) on the
    # UPPER pin, so each block fans AWAY from the other toward its corner (the corner-drain).
    vcc_pins = {"1": "C1", "5": "C2", "9": "C3"}               # decaps: B/R/T sides
    io = {"4": ("R1", "IO1"), "12": ("R3", "IO3")}            # pulls (B + T sides)
    # an fb_divider OWNS the LEFT edge: its stack runs top_net(top)-Rtop-mid-Rbot-GND, so the TOP
    # tap connects to the UPPER IC pin (14) and the MID tap to the one below it (15) — stack order
    # matches pin order, legs stay short.
    div = {"mid_pin": "15", "top_pin": "14", "rtop": "R5", "rbot": "R6",
           "mid_net": "DIV_MID", "top_net": "DIV_TOP"}
    # a rail-ANODE status LED on the RIGHT edge (active-low, the u3 BQ PG/STAT motif):
    # pin 7 ── R7 ── (mid) ── D1 ── VCC. Grows UP toward the rail.
    ind = {"pin": "7", "r": "R7", "led": "D1", "ic_net": "STAT", "mid_net": "STAT_MID"}
    gnd_pins = ["2", "6", "8", "10", "13", "16"]

    def part(ref, val, sym, at, fp=""):
        return {"ref": ref, "value": val, "symbol": sym, "footprint": fp,
                "subsystem": "main", "sheet": "main", "at_mm": at}

    # IC center on the 1.27 mm grid so the QFN16's pins land on-grid (its pin offsets are all
    # 1.27-multiples) — off-grid pins don't bind power glyphs/wires in the netlist extractor.
    parts = [part("U1", "QFN16", "QFN16_SYM:QFN16", [109.22, 95.25])]
    for i, (pin, cref) in enumerate(vcc_pins.items()):
        parts.append(part(cref, "100nF", "Device:C", [60.0 + i * 6, 60.0], "0402"))
    for i, (pin, (rref, _net)) in enumerate(io.items()):
        parts.append(part(rref, "10K", "Device:R", [60.0 + i * 6, 70.0], "0402"))
    parts.append(part(div["rtop"], "100K", "Device:R", [50.0, 80.0], "0402"))
    parts.append(part(div["rbot"], "33K", "Device:R", [50.0, 86.0], "0402"))
    parts.append(part(ind["r"], "470", "Device:R", [50.0, 92.0], "0402"))
    parts.append(part(ind["led"], "GRN", "Device:LED", [50.0, 98.0], "0603"))

    vcc_nodes = [["U1", p] for p in vcc_pins] + [[c, "1"] for c in vcc_pins.values()] \
        + [[r, "1"] for r, _ in io.values()] + [[ind["led"], "1"]]   # LED far pad (anode) on VCC
    gnd_nodes = [["U1", p] for p in gnd_pins] + [[c, "2"] for c in vcc_pins.values()] \
        + [[div["rbot"], "2"]]
    nets = [{"name": "VCC", "nodes": vcc_nodes}, {"name": "GND", "nodes": gnd_nodes}]
    for pin, (rref, net) in io.items():
        nets.append({"name": net, "nodes": [["U1", pin], [rref, "2"]]})
    # divider nets: top_net = {U1.top, Rtop.1}; mid_net = {U1.mid, Rtop.2, Rbot.1}
    nets.append({"name": div["top_net"], "nodes": [["U1", div["top_pin"]], [div["rtop"], "1"]]})
    nets.append({"name": div["mid_net"],
                 "nodes": [["U1", div["mid_pin"]], [div["rtop"], "2"], [div["rbot"], "1"]]})
    # indicator nets: ic_net = {U1.pin, R7.2}; mid = {R7.1, D1.2}  (D1.1 = anode on VCC, above)
    nets.append({"name": ind["ic_net"], "nodes": [["U1", ind["pin"]], [ind["r"], "2"]]})
    nets.append({"name": ind["mid_net"], "nodes": [[ind["r"], "1"], [ind["led"], "2"]]})
    return {"_comment": "four-sided block-fanout toy + divider + rail-anode indicator",
            "_lib_symbols": lib, "parts": parts, "nets": nets}, vcc_pins, io, gnd_pins, div, ind


def run(label):
    spec, vcc_pins, io, gnd_pins, div, ind = make_spec()
    circ = parse_spec(spec, strict=False)
    cat = _catalog_for(circ, spec.get("_lib_symbols", {}))
    parts = {p.ref: p for p in circ.parts}
    geom = Geometry(sheet="/")
    geom.part_poses["U1"] = (tuple(parts["U1"].at_mm), parts["U1"].rotation_deg)

    items = [{"pin": pin, "kind": "decap", "ref": c, "power_net": "VCC", "gnd_net": "GND"}
             for pin, c in vcc_pins.items()]
    items += [{"pin": pin, "kind": "pull", "ref": r, "rail_net": "VCC", "sig_net": net}
              for pin, (r, net) in io.items()]
    items.append({"pin": div["mid_pin"], "kind": "fb_divider", "rtop": div["rtop"],
                  "rbot": div["rbot"], "top_net": div["top_net"], "mid_net": div["mid_net"],
                  "gnd_net": "GND", "top_pin": div["top_pin"]})
    items.append({"pin": ind["pin"], "kind": "indicator", "led_ref": ind["led"], "r_ref": ind["r"],
                  "ic_net": ind["ic_net"], "mid_net": ind["mid_net"], "far_net": "VCC",
                  "rail_anode": True})
    # route_legs ON: the fb_divider's top tap (R5.1) sits BEYOND its own R body, so the plain-L
    # default leg climbs straight up through R5's body to reach it — a wire_through_body the scorer
    # now (correctly) flags. The 2-D leg router's graze approach (``_port_blocking_own_boxes`` +
    # graze tail) reaches that offset pad along its own row from the open side instead. Clears both
    # R5 cuts; netlist-whole and GND-down preserved.
    blocks = fanout_place(geom, parts, cat, "U1", items, strategy={"route_legs": True})
    ic_power_glyphs(geom, parts, cat, "U1", {p: "GND" for p in gnd_pins})

    out = RENDERS / label
    out.mkdir(parents=True, exist_ok=True)
    sch = out / "p.kicad_sch"
    sch.write_text(serialize(geom, parts, cat, **SER_KW))
    m = measure(sch, parse_spec(spec, strict=False), out, "p")
    e = electrical(sch, spec, out, "p")

    # GND-down invariant: every block's OWN GND glyph points down (IC-pin glyphs are exempt — a
    # GND pin on the top edge legitimately points up).
    gnd_down = all(g.outward == (0.0, 1.0) for b in blocks for g in (b.gnd_glyphs or []))
    lethal = sum(n for k, n in m["defects"].items() if k.startswith("lethal"))
    print(f"\n=== four-sided block-fanout toy -> {label}")
    print(f"  AUTO lex={m['lex']}  n_defects={m['n_defects']}")
    for k, n in sorted(m["defects"].items()):
        mark = " <<<" if k.split(":")[0] in ("lethal", "hard") else ""
        print(f"        {k} x{n}{mark}")
    print(f"  ELEC ok={e['ok']} shorts={e['shorts']} unconnected={e['unconnected']} "
          f"netlist_ok={e['netlist_ok']}")
    if not e["netlist_ok"]:
        print(f"        netlist_diff={e['netlist_diff']}")
    print(f"  GND-down (all decap GND glyphs point down): {gnd_down}")
    print(f"  PNG:  {m['png']}")
    ok = e["netlist_ok"] and lethal == 0 and gnd_down
    print(f"  VALIDATION: {'PASS' if ok else 'FAIL'}  (netlist==spec, 0 lethal, GND-down)")
    if not ok:
        sys.exit(1)
    return m, e


if __name__ == "__main__":
    lbl = sys.argv[1] if len(sys.argv) > 1 else datetime.now().strftime("%Y%m%d-%H%M%S")
    run(f"{lbl}-blocks_toy")
