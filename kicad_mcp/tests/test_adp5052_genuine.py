"""Phase 19 (datasheet-intent) — ADP5052 quad sync buck + LDO, COLD NO-GOLD test.

A **generalisation test** of the datasheet-intent pipeline (datasheet → recipe →
``score_datasheet_intent`` rubric → placement) on a part that has **NO
hand-authored gold reference board**. The rubric was validated on bq25622 (which
HAS a hand gold); the question here is whether the *same* pipeline transfers to a
cold part graded purely by **compliance with the datasheet's written layout
guidelines** (no example-figure match, no HPWL).

The part: **ADP5052** — Analog Devices quad sync buck (CH1/CH2 programmable 4 A,
CH3/CH4 1.2 A) + a 200 mA LDO (CH5), 48-lead 7×7 mm LFCSP-WD, exposed pad = GND.
Pinout transcribed from the datasheet Figure 3 (TOP VIEW). The IC is emitted on
the synthetic **QFN-48** catalog footprint (49 pads incl. the exposed pad #49)
with the REAL pin NUMBERS — a stand-in land pattern, real numbers — and the
generic ``Conn_01x49`` symbol the catalog already pairs with QFN-48 (no vendored
UltraLibrarian symbol needed for this synthetic-footprint cold test).

Scope: the FULL quad-buck + LDO — CH1-CH4 (each: PVINx input caps, SWx inductor,
VOUTx output cap, BSTx boot cap, FBx divider) + the CH5 LDO (PVIN5 input cap,
VOUT5 output cap, FB5 divider) + the shared VREG / VDD decouplers + the RT
frequency-set resistor.

⚠ NO GOLD BOARD is authored here (the whole point is a cold no-gold transfer
test) and NO other part's gold/recipe is borrowed. Every recipe field traces to
the ADP5052 datasheet TEXT (see ``library/adp5052.json`` ``text_source`` /
``_*_note`` provenance fields).
"""
from __future__ import annotations

from pathlib import Path

from kicad_mcp.authoring import build_project, pcb_writer
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import bind_recipe, library_recipe

_FP = "QFN-48"                       # synthetic 49-pad catalog land pattern (incl. EP SR-49)
_IC_VALUE = "ADP5052"


def _register():
    """The ADP5052 rides the synthetic QFN-48 catalog footprint (already in
    ``FOOTPRINT_CATALOG`` with its ``Conn_01x49`` default symbol). Nothing to
    register — kept as a no-op hook to mirror the genuine-part test shape and to
    fail loudly if QFN-48 ever leaves the catalog."""
    assert _FP in pcb_writer.FOOTPRINT_CATALOG, "QFN-48 not in FOOTPRINT_CATALOG"


def _spec() -> dict:
    """The full ADP5052 quad-buck + LDO sub-circuit on the synthetic QFN-48.

    Pin numbers (datasheet Figure 3, TOP VIEW): per-channel —
      CH1 PVIN1=35/36 SW1=33/34 BST1=32 FB1=40 COMP1=39 EN1=37
      CH2 PVIN2=24/25 SW2=26/27 BST2=28 FB2=21 COMP2=22 EN2=23
      CH3 PVIN3=4 SW3=3 BST3=1 PGND3=2 FB3=45 COMP3=46 EN3=48
      CH4 PVIN4=9 SW4=10 BST4=12 PGND4=11 FB4=16 COMP4=15 EN4=14
      CH5 LDO PVIN5=8 VOUT5=7 FB5=6 EN5=5
      shared RT=41 VDD=42 SYNC/MODE=43 VREG=44 PWRGD=20 SS12=38 SS34=47
      GND pins 13/17/18/19, dedicated PGND pins 2/11/30, exposed pad #49.

    Net names match the recipe roles so the binder resolves by name where there is
    no pin_map entry (the inductor-output VOUTx nodes). 4-layer board (the
    datasheet's multi-plane PGND return needs inner copper)."""
    parts = [
        {"ref": "U1", "value": _IC_VALUE, "footprint": _FP},
    ]
    nets = []
    gnd_caps: list[str] = []         # refs whose pad "2" returns to the GND net
    # channel bucks ---------------------------------------------------------
    # (ch, pvin_pin, sw_pin, bst_pin, fb_pin, l_val, cin0, cin1, cout, vreg_div)
    bucks = [
        # CH1 / CH2 — 4 A: 4.7uH, 47uF x2 out, 10uF in x2
        {"ch": 1, "pvin": "35", "sw": "33", "bst": "32", "fb": "40",
         "L": "4.7uH", "cin": ["10uF", "10uF"], "cout": "47uF"},
        {"ch": 2, "pvin": "24", "sw": "26", "bst": "28", "fb": "21",
         "L": "4.7uH", "cin": ["10uF", "10uF"], "cout": "47uF"},
        # CH3 / CH4 — 1.2 A: 1uH, 47uF out, 10uF in
        {"ch": 3, "pvin": "4", "sw": "3", "bst": "1", "fb": "45",
         "L": "1uH", "cin": ["10uF"], "cout": "47uF"},
        {"ch": 4, "pvin": "9", "sw": "10", "bst": "12", "fb": "16",
         "L": "1uH", "cin": ["10uF"], "cout": "47uF"},
    ]
    refn = {"C": 1, "L": 1, "R": 1}

    def cref():
        r = f"C{refn['C']}"; refn["C"] += 1; return r

    def lref():
        r = f"L{refn['L']}"; refn["L"] += 1; return r

    def rref():
        r = f"R{refn['R']}"; refn["R"] += 1; return r

    for b in bucks:
        ch = b["ch"]
        pvin, sw, bst, fb = f"PVIN{ch}", f"SW{ch}", f"BST{ch}", f"FB{ch}"
        vout = f"VOUT{ch}"
        # input caps on PVINx (10uF) — decouple (order 0) + bulk (order 1)
        cin_nodes = [["U1", b["pvin"]]]
        for v in b["cin"]:
            c = cref(); parts.append({"ref": c, "value": v, "footprint": "0402"})
            cin_nodes.append([c, "1"]); gnd_caps.append(c)
        nets.append({"name": pvin, "nodes": cin_nodes})
        # inductor SWx -> VOUTx
        ll = lref(); parts.append({"ref": ll, "value": b["L"], "footprint": "1206"})
        nets.append({"name": sw, "nodes": [["U1", b["sw"]], [ll, "1"]]})
        # boot cap BSTx <-> SWx (100nF 0402)
        cb = cref(); parts.append({"ref": cb, "value": "100nF", "footprint": "0402"})
        nets.append({"name": bst, "nodes": [["U1", b["bst"]], [cb, "1"]]})
        nets[-2]["nodes"].append([cb, "2"])      # boot cap low side on SWx
        # output cap on VOUTx (47uF) + FB divider top tap reads VOUTx
        co = cref(); parts.append({"ref": co, "value": b["cout"], "footprint": "0805"})
        rt = rref(); parts.append({"ref": rt, "value": "100k", "footprint": "0402"})
        nets.append({"name": vout, "nodes": [[ll, "2"], [co, "1"], [rt, "1"]]})
        gnd_caps.append(co)
        # FB divider: top R (VOUTx->FBx) + bottom R (FBx->GND)
        rb = rref(); parts.append({"ref": rb, "value": "10k", "footprint": "0402"})
        nets.append({"name": fb, "nodes": [["U1", b["fb"]], [rt, "2"], [rb, "1"]]})
        gnd_caps.append(rb)                 # bottom FB resistor returns to GND

    # CH5 LDO ---------------------------------------------------------------
    # PVIN5=8 input cap (10uF), VOUT5=7 output cap (10uF), FB5=6 divider
    c_in5 = cref(); parts.append({"ref": c_in5, "value": "10uF", "footprint": "0402"})
    nets.append({"name": "PVIN5", "nodes": [["U1", "8"], [c_in5, "1"]]})
    gnd_caps.append(c_in5)
    c_out5 = cref(); parts.append({"ref": c_out5, "value": "10uF", "footprint": "0402"})
    r_top5 = rref(); parts.append({"ref": r_top5, "value": "100k", "footprint": "0402"})
    nets.append({"name": "VOUT5", "nodes": [["U1", "7"], [c_out5, "1"], [r_top5, "1"]]})
    gnd_caps.append(c_out5)
    r_bot5 = rref(); parts.append({"ref": r_bot5, "value": "10k", "footprint": "0402"})
    nets.append({"name": "FB5", "nodes": [["U1", "6"], [r_top5, "2"], [r_bot5, "1"]]})
    gnd_caps.append(r_bot5)

    # shared: VREG decouple (1uF), VDD decouple (1uF), RT resistor ----------
    c_vreg = cref(); parts.append({"ref": c_vreg, "value": "1uF", "footprint": "0402"})
    nets.append({"name": "VREG", "nodes": [["U1", "44"], [c_vreg, "1"]]})
    gnd_caps.append(c_vreg)
    c_vdd = cref(); parts.append({"ref": c_vdd, "value": "1uF", "footprint": "0402"})
    nets.append({"name": "VDD", "nodes": [["U1", "42"], [c_vdd, "1"]]})
    gnd_caps.append(c_vdd)
    r_rt = rref(); parts.append({"ref": r_rt, "value": "100k", "footprint": "0402"})
    nets.append({"name": "RT", "nodes": [["U1", "41"], [r_rt, "1"]]})
    gnd_caps.append(r_rt)                    # RT resistor other end to GND

    # PGND (dedicated power-ground pins 2/11/30) -> the GND net -------------
    # GND: exposed pad #49 + GND pins 13/17/18/19 + the PGNDx pins 2/11/30 +
    # every cap/resistor ground terminal. One physical ground (datasheet's
    # 'dedicated power ground' is a routing intent, not a separate device net).
    gnd_nodes = [["U1", p] for p in ("49", "13", "17", "18", "19", "2", "11", "30")]
    for ref in gnd_caps:
        gnd_nodes.append([ref, "2"])
    nets.append({"name": "GND", "nodes": gnd_nodes})

    return {"board": {"layers": 4, "fab_profile": "jlcpcb_4layer"},
            "parts": parts, "nets": nets}


def _bound():
    spec = _spec()
    return bind_recipe(parse_spec(spec, strict=True), library_recipe("adp5052"))[0]


def _build(tmp_path, recipes=("adp5052",), **flags) -> Path:
    _register()
    res = build_project(_spec(), tmp_path / "p", project_name="adp5052",
                        place_board=True, layout_recipes=list(recipes),
                        schematic=False, **flags)
    return Path(res["files"]["pcb"])


def test_corpus_spec_json_matches_fixture():
    """The first-class corpus spec (``datasets/hand_authored_references/adp5052/
    spec.json``, loaded by the gallery/corpus tooling via ``module=None``) must
    stay equal to this fixture's :func:`_spec` — the published JSON and the
    authoring construction can't silently drift. If this fails on a deliberate
    edit, regenerate the spec.json from ``_spec()`` (board/parts/nets only)."""
    import json
    corpus = (Path(__file__).parent
              / "datasets/hand_authored_references/adp5052/spec.json")
    doc = json.loads(corpus.read_text())
    assert {k: doc[k] for k in ("board", "parts", "nets")} == _spec()


def test_spec_parses_strict():
    circ = parse_spec(_spec(), strict=True)
    assert any(p.ref == "U1" and p.value == _IC_VALUE for p in circ.parts)


def test_real_part_binds_recipe_zero_unresolved():
    _register()
    bound = _bound()
    assert bound.ic_ref == "U1" and bound.ic_value == _IC_VALUE
    assert not bound.unresolved, [(u.role, u.reason) for u in bound.unresolved]


def test_genuine_build_drc_clean(tmp_path):
    from kicad_mcp.cli import KiCadCli
    pcb = _build(tmp_path, inner_links=True, wide_net_vias=True)
    report = KiCadCli().drc(pcb, report_path=tmp_path / "drc.json",
                            schematic_parity=False)
    errors = [v for v in report.report["violations"] if v.get("severity") == "error"]
    assert errors == [], errors


def test_wide_net_escapes_noop_on_inner_link_rails(tmp_path):
    """``wide_net_escapes`` generalizes to the whole corpus as a clean no-op.

    ADP5052's wide nets are inner-link / current-derived power rails
    (``width_mm=None`` — PVINx/SWx routed DOWN to inner copper via
    ``generate_inner_links`` / ``generate_wide_net_vias``), NOT top-side F.Cu
    rails like tps25810/tps61235. The F.Cu escape generator must skip them: an
    F.Cu dogleg would lay unwanted top-side copper, and a width-less escape
    crashed the stamp (``float(None)``) — which blocked turning the mode-B
    escape on for recipe builds. Here the build with the flag on must succeed and
    stamp **zero** escapes (the inner-link path carries these nets)."""
    _register()
    res = build_project(_spec(), tmp_path / "esc", project_name="adp5052",
                        place_board=True, layout_recipes=["adp5052"],
                        wide_net_escapes=True, schematic=False)
    assert res["layout_recipes"]["wide_net_escapes_stamped"] == 0
