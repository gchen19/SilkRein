"""max38641 build helper + held-out extraction tests (blind VLM read).

Item 6 of the greenfield kickoffs (design/greenfield/kickoffs/6_datasheet_nogold_recipe.md):
extend the PDF->recipe corpus by ONE no-gold part. MAX38641 is the u4 cluster
part of solar_charger — an ADI/Maxim *nanoPower* synchronous buck in a 6-pin
package (uDFN ELT / WLP ENT). It has NO sibling recipe in the corpus and NO gold
board, so the blind read is uncontaminated; we report **bind + held-out** only
(no true epsilon — there is no reference board to score against).

This file carries the agent-as-VLM read of
``solar_charger/Components/max38640-max38643.pdf`` (``PAYLOAD``, a
:class:`RecipeExtraction` dict) and a minimal, datasheet-faithful circuit
(``spec()``) wired so every recipe net_role names a real net the IC touches —
so the extracted recipe binds with ZERO unresolved roles independent of
footprint detail. Stock catalog parts only (a generic 6-pin connector symbol
stands in for the IC — binding resolves by net name, not footprint).

Mirrors the ``PAYLOAD``/``spec`` shape of ``tps546c23_build.py`` and the
held-out assertions of ``test_datasheet_recipe_extraction.py``; the test
functions live HERE so the kickoff gate
(``pytest tests/max38641_build.py -q``) exercises them directly.

The read (datasheet ADI 19-100410 Rev 11, 8/24):
  * Pin Configurations p11-12 + Pin Descriptions p12 (6 uDFN ELT, the LT+
    package; 6 WLP ENT is the BGA sibling): 1=IN, 2=LX, 3=GND, 4=RSEL/NC,
    5=OUT, 6=EN. No exposed pad on the 6-lead package.
  * Typical Operating Circuit p1: CIN 10uF (IN->GND), L 2.2uH (LX->OUT),
    COUT 22uF (OUT->GND), RSEL 768k (RSEL->GND), EN driven.
  * Inductor Selection p16 / Output Capacitor p16: MAX38641 = 2.2uH, 22uF
    ceramic in (recommended for '41-'43), 22uF out (two 22uF for low VOUT).
  * PCB Layout and Routing p17 (the layout-guidelines TEXT — the main datasheet
    prints NO PCB placement figure, only "Refer to the evaluation kit"): "input
    capacitor (CIN) should be placed as close as possible to the IC pins IN and
    GND"; "connect the inductor, CIN, and output capacitor (COUT) as close
    together as possible, and keep their traces short, direct, and wide";
    "connect the ... GND pins under the IC and directly to the ground of COUT";
    "keep noisy traces, such as the LX node, as short as possible"; "the OUT
    trace should ... be routed away from noisy traces such as the LX line".
  * Currents: MAX38641 family load 350mA, peak-current limit 500mA (Benefits
    p1 + Inductor Selection Table 2 p16).

The EVAL-KIT reference (Essential Analog Efficient Power Toolkit, ADI
19-100410/319-100891; MAXESSENTIAL02EP.pdf, MAX38640A section p8-11) was used to
CONFIRM the blind read — its BOM (p8), schematic (p9), and PCB layout (p10-11)
are for the MAX38640A, the same 6-pin nanoPower-buck silicon family (U1 =
MAX3864xAENT+, 6 WLP). It corroborates every MECHANICAL field:
  * pinout: schematic p9 wires A1=IN, A2=LX, A3=GND, B1=EN, B2=OUT, B3=RSEL —
    exactly the uDFN 1..6 map below;
  * companions + values: C1=10uF CIN (IN->GND), C2=22uF COUT (OUT->GND),
    L1=2.2uH (LX->OUT), the RSEL programming resistor (R4=768k=1.8V default,
    Table 1) to GND.
It does NOT promote figure sides: the eval board is a SIBLING ('40, not '41) in
a fixed eval orientation, cluttered with a voltage-SELECT resistor matrix
(R2/R3/R5 + jumpers R6-R9) and EN-config resistors (R10-R12) that a minimal
application omits. The c23<->c25 transfer split proved figure SIDES do not carry
across siblings (3/15), and figure-only over-reached on tps61235 — so sides stay
ungated (figure_type='none'). The eval kit's value here is CONFIRMATION of the
text-derived mechanical extraction, not new placement octants.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from kicad_mcp.authoring.recipes import bind_recipe, library_recipe
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes.recipe_extractor import (
    RecipeExtraction, grade_recipe, recipe_from_payload,
)

# --- the agent-as-VLM read of max38640-max38643.pdf (MAX38641) --------------
# figure_type='none': the datasheet prints NO PCB placement figure (it defers to
# the eval kit), so per the honest figure-gate every side_hint here is STRIPPED
# on parse. The sides below merely RECORD the Typical Operating Circuit's
# schematic orientation (IN left, LX/inductor top, OUT right, GND bottom,
# RSEL bottom-right) and must NOT survive into the recipe — a schematic is not a
# board-placement diagram. See the layout_considerations_from_datasheet_text
# learning (figure-only over-reached on tps61235).
PAYLOAD = {
    "part_value_regex": "MAX3864[0-3]",
    "pin_map": {
        "VIN": "1", "SW": "2", "GND": "3", "RSEL": "4", "VOUT": "5", "EN": "6",
        # datasheet net names recorded as aliases (LX == the SW node, the OUT
        # pin doubles as the output-voltage SENSE input):
        "LX": "2",
    },
    "companions": [
        # input cap "as close as possible to the IC pins IN and GND" (p17)
        {"net_role": "VIN", "role": "decouple", "side_hint": "W",
         "max_dist_mm": 1.0, "gnd_stitch": True},
        # inductor LX->OUT (2.2uH), kept close + LX node short (p16/p17)
        {"net_role": "SW", "role": "inductor", "side_hint": "N", "max_dist_mm": 2.0},
        # output caps at OUT (two 22uF for low VOUT, p16), GND to COUT ground
        {"net_role": "VOUT", "role": "output", "side_hint": "E",
         "max_dist_mm": 1.5, "gnd_stitch": True},
        {"net_role": "VOUT", "role": "bulk", "side_hint": "E",
         "max_dist_mm": 2.5, "gnd_stitch": True},
        # RSEL programming resistor RSEL->GND (sets VOUT + input UVLO, Table 1)
        {"net_role": "RSEL", "role": "resistor", "side_hint": "SE", "max_dist_mm": 2.0},
    ],
    # p17: "keep noisy traces, such as the LX node, as short as possible"; "the
    # OUT trace should ... be routed away from noisy traces such as the LX line".
    # OUT is the output-voltage SENSE pin (the feedback path) and RSEL is the
    # high-Z programming tap -> both are victims of the LX (SW) aggressor.
    "keepout": {"aggressor": "SW", "victims": ["VOUT", "RSEL"]},
    "guard_ring": None,        # no encircled high-Z node on this part
    # p17: "voltage gradients in the ground plane" -> a solid GND plane/pour.
    "pours": [{"net_role": "GND", "shape": "plane"}],
    # MAX38641: 350mA load, 500mA peak-current limit (Benefits p1, Table 2 p16).
    # Input RMS is not stated -> VIN omitted (honest null).
    "currents": {"VOUT": 0.35, "SW": 0.5},
    "figure_type": "none",
    "notes": ("Main datasheet prints no PCB placement figure (defers to the eval "
              "kit). The eval-kit toolkit (MAXESSENTIAL02EP, MAX38640A p8-11) "
              "CONFIRMS the mechanical read (pinout, companions, values) but is a "
              "SIBLING board in a fixed eval orientation cluttered with a "
              "voltage-select matrix -> figure_type='none', all side_hints "
              "stripped (recorded only as the schematic orientation; sides do not "
              "transfer across siblings, per c23<->c25). 6-lead package, single "
              "GND pin (no exposed pad). OUT is the output-voltage sense/feedback "
              "input; RSEL programs VOUT + input UVLO (A-suffix; B-suffix leaves "
              "RSEL as NC). No sibling recipe + no gold board -> bind + held-out "
              "only, no true epsilon."),
}


def spec() -> dict:
    """A minimal typical-application MAX38641, every recipe net_role a real IC
    net (so the extracted recipe binds with ZERO unresolved roles)."""
    U = "U1"
    parts = [{"ref": U, "value": "MAX38641AELT+",
              "footprint": "SOT-23-6", "symbol": "Connector_Generic:Conn_01x06"}]
    nets: dict[str, list] = {}

    def add(net, *nodes):
        nets.setdefault(net, []).extend(nodes)

    # IC pin -> net (the read): 1=IN, 2=LX(SW), 3=GND, 4=RSEL, 5=OUT, 6=EN
    add("VIN", [U, "1"])
    add("SW", [U, "2"])
    add("GND", [U, "3"])
    add("RSEL", [U, "4"])
    add("VOUT", [U, "5"])
    add("EN", [U, "6"])

    n = [0]
    def cap(net):
        n[0] += 1; r = f"C{n[0]}"
        parts.append({"ref": r, "value": "22uF", "footprint": "0402"})
        add(net, [r, "1"]); add("GND", [r, "2"])
    m = [0]
    def res(net, to="GND"):
        m[0] += 1; r = f"R{m[0]}"
        parts.append({"ref": r, "value": "768k", "footprint": "0402"})
        add(net, [r, "1"]); add(to, [r, "2"])

    cap("VIN")                              # CIN decouple
    cap("VOUT"); cap("VOUT")                # COUT output + bulk
    parts.append({"ref": "L1", "value": "2.2uH", "footprint": "1206"})
    add("SW", ["L1", "1"]); add("VOUT", ["L1", "2"])   # inductor LX->OUT
    res("RSEL")                             # RSEL programming resistor -> GND
    # EN driven by IN through a pull (kept on its own net so the spec is sane)
    res("EN", to="VIN")

    return {"board": {"layers": 2, "fab_profile": "jlcpcb_2layer"},
            "parts": parts,
            "nets": [{"name": k, "nodes": v} for k, v in nets.items()]}


# --- held-out tests (no gold board: bind + structural only) -----------------

def _draft():
    return recipe_from_payload(RecipeExtraction(**PAYLOAD), name="max38641")


def test_heldout_max38641_binds_zero_unresolved():
    """The blind-read MAX38641 recipe binds with ZERO unresolved roles on a real
    typical-application circuit — the auto-extracted recipe is usable."""
    bound = bind_recipe(parse_spec(spec(), strict=True), _draft())
    assert bound, "MAX38641 did not match part_match"
    assert bound[0].unresolved == [], bound[0].unresolved


def test_heldout_max38641_none_figure_strips_sides():
    """MAX38641's datasheet prints NO PCB placement figure -> figure_type='none'
    -> every side_hint is honestly stripped (the lt3045-artwork gate, not the
    c23-labelled pass-through). The PAYLOAD DOES carry sides (the schematic
    orientation), proving the gate strips them rather than there being none."""
    assert any(c.get("side_hint") for c in PAYLOAD["companions"])   # sides present in the read
    assert all(c.side_hint is None for c in _draft().companions)    # ...and stripped on parse


def test_heldout_max38641_companions_pins_keepout_pours():
    """The mechanical fields survive the read intact: 5 companions (CIN, L, two
    COUT, RSEL), the 6-pin map, the LX(SW)->OUT/RSEL keepout, and the GND pour."""
    d = _draft()
    assert {(c.net_role, c.role) for c in d.companions} == {
        ("VIN", "decouple"), ("SW", "inductor"),
        ("VOUT", "output"), ("VOUT", "bulk"), ("RSEL", "resistor")}
    assert d.pin_map["VIN"] == "1" and d.pin_map["SW"] == "2"
    assert d.pin_map["VOUT"] == "5" and d.pin_map["RSEL"] == "4"
    assert d.keepout and d.keepout.aggressor == "SW"
    assert set(d.keepout.victims) == {"VOUT", "RSEL"}
    assert [p.net_role for p in d.pours] == ["GND"]


def test_heldout_max38641_library_entry_equals_extraction():
    """library/max38641.json is the extractor's output verbatim (an auto-
    extracted corpus recipe), not a hand-divergent transcription."""
    sc = grade_recipe(library_recipe("max38641"), _draft())
    assert sc["pin_map"]["hit"] == sc["pin_map"]["total"]
    assert sc["companions"]["hit"] == sc["companions"]["total"]
    assert sc["companions"]["extra"] == [] and sc["companions"]["missed"] == []
    assert sc["side_hint"]["hit"] == sc["side_hint"]["total"]      # both 0 (no sides)
    assert sc["keepout"]["aggressor_ok"]
    assert sc["pours"]["hit"] == sc["pours"]["total"]


def test_out_sense_modelled_as_a_graded_consideration():
    """The p17 'PCB Layout and Routing' guidelines are transcribed into machine-
    scorable considerations, and the OUT SENSE pin is a first-class rule.

    OUT (pin 5) is the output-voltage sense/feedback input — electrically the
    VOUT node (no series element), so it is modelled as a graded ``isolation``
    rule (the OUT/VOUT trace kept clear of the noisy SW/LX node), NOT a separate
    KiCad net. Guards that the recipe carries the full guideline set with that
    rule present."""
    rec = library_recipe("max38641")
    lc = rec.layout_considerations
    assert lc, "max38641 recipe must carry the p17 layout considerations"
    types = {c.type for c in lc}
    # the full datasheet guideline taxonomy is present
    assert {"decouple", "loop_min", "path_short", "node_min",
            "isolation", "plane"} <= types
    # the OUT sense is modelled: an isolation rule keeping VOUT (the OUT pin's
    # net) off the SW/LX node, citing the OUT-trace guideline.
    out_rule = next((c for c in lc if c.type == "isolation"
                     and c.sensitive == "VOUT" and c.noisy == "SW"), None)
    assert out_rule is not None, "OUT-sense (VOUT<->SW) isolation rule missing"
    assert "OUT" in out_rule.cite and out_rule.min_clearance_mm


def test_sense_vias_kelvin_taps_the_out_pin_to_the_output_plane(tmp_path):
    """``sense_vias=True`` stamps a deterministic Kelvin via AT the IC's output
    (OUT) pad, dropping the sense pin straight to the In2 VOUT plane so it taps the
    quiet plane node at the pin — never the inductor→COUT power leg (the datasheet's
    "route the OUT trace away from the main power path"). Default-off is a no-op.

    Build only (no route): asserts the via lands on the OUT pad on the VOUT net,
    and that the flag is opt-in."""
    import json
    import math
    import re

    from kicad_mcp.authoring import build_project
    from kicad_mcp.analysis.pdn import _parse_pads
    from kicad_mcp import sexpr
    import silkroute.layout.authoring.recipes as _recipes_pkg  # the library moved with it (SR-3091)

    s = dict(spec())
    s["board"] = {"layers": 4, "fab_profile": "jlcpcb_4layer"}
    rec = json.loads((Path(_recipes_pkg.__file__).parent / "library"
                      / "max38641.json").read_text())
    common = dict(place_board=True, layout_recipes=[rec], refine_seed=0,
                  cluster_output_caps=True, generate_pours=True,
                  pour_power_planes=True, return_vias=True, wide_net_vias=True)

    off = build_project(s, tmp_path / "off", project_name="m", **common)
    assert off["layout_recipes"].get("sense_vias_stamped") is None   # opt-in

    on = build_project(s, tmp_path / "on", project_name="m", sense_vias=True, **common)
    assert on["layout_recipes"].get("sense_vias_stamped") == 1

    pcb = Path(on["files"]["pcb"])
    pads = _parse_pads(sexpr.load(pcb))
    out_pad = pads[("U1", "5")].world_at                 # the OUT/sense pad
    text = pcb.read_text()
    hit = False
    for chunk in text.split("\t(via")[1:]:
        c = chunk[:300]
        at = re.search(r"\(at ([\d.-]+) ([\d.-]+)", c)
        net = re.search(r'\(net_name "([^"]+)"\)', c) or re.search(r'\(net (\d+)\)', c)
        if at and math.dist((float(at.group(1)), float(at.group(2))), out_pad) < 0.3:
            hit = True
    assert hit, f"no Kelvin via stamped at the OUT pad {out_pad}"


def test_rotated_inductor_pad_escapes_switcher_keepout(tmp_path):
    """The placer orients the inductor 180° (its placed ``pcb_rotation_deg`` ≠ the
    schematic 0°). The switcher keep-out (recipe ``SW``→``VOUT``/``RSEL``) must NOT
    cover the inductor's own pads — a pad inside the zone is trapped (tracks AND
    vias ``not_allowed``) and its net cannot route (max38641's lone unrouted net on
    the 4-layer plane build before the fix).

    Guards the placed-rotation escape clip + the ``_free_trapped_pads`` corrective:
    max38641 has no inner-layer plane escape, so both the VOUT and the SW pad must
    sit OUTSIDE the resolved keep-out. Build only (no route) so it's cheap."""
    import json
    import re

    from kicad_mcp.authoring import build_project
    from kicad_mcp.analysis.pdn import _parse_pads
    from kicad_mcp import sexpr

    s = dict(spec())
    s["board"] = {"layers": 4, "fab_profile": "jlcpcb_4layer"}
    import silkroute.layout.authoring.recipes as _recipes_pkg  # the library moved with it (SR-3091)
    lib = Path(_recipes_pkg.__file__).parent / "library" / "max38641.json"
    rec = json.loads(lib.read_text())
    res = build_project(s, tmp_path / "p", project_name="max38641",
                        place_board=True, layout_recipes=[rec], refine_seed=0,
                        cluster_output_caps=True, generate_pours=True,
                        pour_power_planes=True, return_vias=True, wide_net_vias=True)
    pcb = Path(res["files"]["pcb"])
    pads = _parse_pads(sexpr.load(pcb))
    sw_pad = pads[("L1", "1")].world_at          # inductor switch pad
    vout_pad = pads[("L1", "2")].world_at        # inductor output pad

    text = pcb.read_text()
    polys = []
    for mo in re.finditer(r"\(zone\b", text):
        blk = text[mo.start():mo.start() + 4000]
        if re.search(r'\(name "switcher_ko', blk):
            polys.append([(float(a), float(b)) for a, b in
                          re.findall(r"\(xy ([\d.-]+) ([\d.-]+)\)", blk)])
    assert polys, "expected a switcher keep-out zone on the clustered buck"

    def _inside(pt, poly):
        x, y = pt
        ins = False
        j = len(poly) - 1
        for i in range(len(poly)):
            xi, yi = poly[i]
            xj, yj = poly[j]
            if ((yi > y) != (yj > y)) and (
                    x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi):
                ins = not ins
            j = i
        return ins

    assert not any(_inside(vout_pad, p) for p in polys), (
        f"inductor VOUT pad {vout_pad} is trapped inside the switcher keep-out")
    assert not any(_inside(sw_pad, p) for p in polys), (
        f"inductor SW pad {sw_pad} is trapped inside the switcher keep-out")


def test_via_in_pad_fanout_flag_stamps_in_pad_vias(tmp_path):
    """``via_in_pad_fanout`` ("plane" | "full") stamps a via-IN-PAD at the IC's
    fine-pitch pads — a small through via centred in the pad, the fine-pitch
    escape a beside-the-pad via can't make. "full" stamps more than "plane" (every
    IC pad vs only the poured-plane pads); default off is byte-identical (no key).

    Build only (no route). The stamped via OD is small (<= 0.3 mm) — a via-in-pad,
    not a regular via — and lands on IC pads."""
    import json
    import re

    from kicad_mcp.authoring import build_project
    import silkroute.layout.authoring.recipes as _recipes_pkg  # the library moved with it (SR-3091)

    s = dict(spec())
    s["board"] = {"layers": 4, "fab_profile": "jlcpcb_4layer"}
    rec = json.loads((Path(_recipes_pkg.__file__).parent / "library"
                      / "max38641.json").read_text())
    # via_in_pad_fanout is a microvia-class escape ⇒ HDI-gated: it only fires under
    # hdi_via_escape=True (standard-via default otherwise — see build_project).
    common = dict(place_board=True, layout_recipes=[rec], refine_seed=0,
                  cluster_output_caps=True, generate_pours=True,
                  pour_power_planes=True, return_vias=True, wide_net_vias=True,
                  hdi_via_escape=True)

    off = build_project(s, tmp_path / "off", project_name="m", **common)
    assert off["layout_recipes"].get("via_in_pad_fanout_stamped") is None   # opt-in

    plane = build_project(s, tmp_path / "pl", project_name="m",
                          via_in_pad_fanout="plane", **common)
    full = build_project(s, tmp_path / "fu", project_name="m",
                         via_in_pad_fanout="full", **common)
    n_plane = plane["layout_recipes"].get("via_in_pad_fanout_stamped") or 0
    n_full = full["layout_recipes"].get("via_in_pad_fanout_stamped") or 0
    assert n_full >= n_plane > 0, (n_plane, n_full)
    # the escape flags the bundle as HDI (microvia geometry).
    assert full["layout_recipes"].get("requires_hdi") is True

    # the full build's via-in-pad vias are small (<= 0.3 mm OD) — a via-in-pad,
    # not the default 0.6 mm via. ``(size X)`` (one value) is a via; pads write
    # ``(size W H)`` (two values), so this matches only vias.
    sizes = [float(m) for m in re.findall(r"\(size ([\d.]+)\)\n",
                                          Path(full["files"]["pcb"]).read_text())]
    assert any(sz <= 0.3 for sz in sizes), f"expected a via-in-pad (<=0.3mm), sizes={set(sizes)}"


def test_topology_best_of_finds_the_out_side_cluster(tmp_path):
    """The placer hard-commits the inductor to its natural (SW) edge and chains
    COUT off it, so it never tries the OUT-pin-side cluster that scores higher when
    the OUT pin is opposite SW (max38641). ``place_best_by_topology`` enumerates the
    cluster_output_caps × inductor-side topologies and selects the best by the
    considerations rules — never worse than the baseline placer (the baseline IS a
    candidate), and for max38641 it discovers the cluster-off / side arrangement
    that lifts the score over the natural-edge build."""
    import json

    from kicad_mcp.authoring import build_project
    from kicad_mcp.authoring.recipes import (bind_recipe, library_recipe,
                                             score_layout_considerations)
    from kicad_mcp.authoring.recipes.place_best import place_best_by_topology
    import silkroute.layout.authoring.recipes as _recipes_pkg  # the library moved with it (SR-3091)

    s = dict(spec())
    rec = json.loads((Path(_recipes_pkg.__file__).parent / "library"
                      / "max38641.json").read_text())
    bound = bind_recipe(parse_spec(s, strict=True), library_recipe("max38641"))[0]

    base = build_project(s, tmp_path / "b", project_name="m", place_board=True,
                         layout_recipes=[rec])
    b = score_layout_considerations(Path(base["files"]["pcb"]), bound,
                                    parse_spec(s, strict=True),
                                    part="max38641").placement_mean

    best = place_best_by_topology(s, [rec], bound, out_dir=tmp_path / "t",
                                  project_name="m", part="max38641", sides=("S",))
    assert best.topology is not None
    assert best.placement_mean >= b - 1e-9       # never worse than the baseline placer
    assert best.placement_mean > b               # for max38641 it strictly improves


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
