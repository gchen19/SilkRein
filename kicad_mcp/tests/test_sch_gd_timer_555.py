"""SR-467 timer_555 — the 555 timing core: the ASTABLE ladder is posed by
default, the PWM diamond stays recognizer-only (measured-declined on its
carrier; the module docstring records the numbers and the blocker).
These tests pin: the pin-NAME anchor (DISCH/THRES/TRIG), both live chain
forms (plain Rb astable, diode-steered-pot PWM), the mandated negatives
(monostable split, no timing cap, direct DISCH tie, chain broken by a
foreign IC), the posed ladder's geometry, and the two no-op contracts —
the gated-off PWM form and the ``use_timer_555`` kill switch.
"""
from __future__ import annotations

import copy

from kicad_mcp.authoring.sch_gd.verification import golden

FX = "timer_555_pwm"


def _ctx(spec: dict, **ctx_kw):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.geometry import pin_world_position
    from kicad_mcp.authoring.sch_gd._util import _assign_extra_units, _catalog_for
    from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import TemplateContext

    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    parts = {p.ref: p for p in circuit.parts}
    try:
        _assign_extra_units(parts, circuit, catalog)
    except Exception:
        pass

    def pin_world(ref, pad):
        p = parts.get(ref)
        if p is None:
            return None
        try:
            return pin_world_position(p, pad, catalog)
        except Exception:
            return None

    return TemplateContext(
        circuit=circuit, catalog=catalog, part_at=parts, pin_world=pin_world,
        symbol_of=lambda r: parts[r].symbol if r in parts else None, **ctx_kw)


def _detect(spec):
    from kicad_mcp.authoring.sch_gd.layer2_templates.timer_555 import (
        Timer555Primitive,
    )
    return Timer555Primitive().detect(_ctx(spec))


def _template(name: str) -> dict:
    from kicad_mcp.authoring.templates import synthesize_from_template
    return synthesize_from_template(name, {})["spec"]


def test_fixture_present():
    assert (golden.CORPUS / FX / "spec.json").exists()


# ---------------------------------------------------------------------------
# detection — both live chain forms
# ---------------------------------------------------------------------------

def test_detect_pwm_fixture():
    """The corpus fixture (= the ne555_pwm template): diode-steered pot
    chain, timing cap, Ra and the CV cap all named in meta."""
    (m,) = _detect(golden.load_spec(FX))
    assert m.meta["anchor_ref"] == "U1"
    assert m.meta["timing_net"] == "TIMING" and m.meta["dis_net"] == "DISCH"
    assert m.meta["cap_ref"] == "C1"
    assert set(m.meta["chain"]) == {"D1", "D2", "RV1"}
    assert m.meta["ra_ref"] == "R1" and m.meta["rail"] == "VCC"
    assert m.meta["cv_cap_ref"] == "C2"


def test_detect_astable_template():
    """The plain-Rb astable form fires with a single-part chain."""
    (m,) = _detect(_template("ne555_astable"))
    assert m.meta["chain"] == ("R2",)
    assert m.meta["cap_ref"] == "C1"
    assert m.meta["ra_ref"] == "R1"


# ---------------------------------------------------------------------------
# containment — the SR-467-mandated negatives
# ---------------------------------------------------------------------------

def test_monostable_declines():
    """THRES and TRIG on separate nets (the one-shot) is out of v1 scope."""
    assert _detect(_template("ne555_monostable")) == []


def test_declines_without_timing_cap():
    spec = copy.deepcopy(golden.load_spec(FX))
    spec["parts"] = [p for p in spec["parts"] if p["ref"] != "C1"]
    for n in spec["nets"]:
        n["nodes"] = [x for x in n["nodes"] if x[0] != "C1"]
    assert _detect(spec) == []


def test_declines_direct_disch_tie():
    """DISCH shorted to TIMING (no chain) leaves no loop to draw."""
    spec = copy.deepcopy(golden.load_spec(FX))
    spec["parts"] = [p for p in spec["parts"]
                     if p["ref"] not in ("D1", "D2", "RV1")]
    nets = []
    for n in spec["nets"]:
        n["nodes"] = [x for x in n["nodes"]
                      if x[0] not in ("D1", "D2", "RV1")]
        if n["name"] in ("CHG_A", "DIS_B"):
            continue
        if n["name"] == "DISCH":
            continue
        if n["name"] == "TIMING":
            n["nodes"].append(["U1", "7"])
            n["nodes"].append(["R1", "2"])
        nets.append(n)
    spec["nets"] = nets
    assert _detect(spec) == []


def test_declines_foreign_ic_on_chain_net():
    """A second IC pin on an intermediate chain net breaks the loop."""
    spec = copy.deepcopy(golden.load_spec(FX))
    spec["parts"].append({
        "ref": "U2", "value": "NE555", "symbol": "Timer:NE555P",
        "footprint": "Package_DIP:DIP-8_W7.62mm", "at_mm": [160.0, 90.0]})
    for n in spec["nets"]:
        if n["name"] == "CHG_A":            # intermediate net of the chain
            n["nodes"].append(["U2", "3"])
    assert _detect(spec) == []


def test_declines_without_pin_names():
    """A nameless anchor (generic connector symbol) can't anchor — the
    SR-385 pin-name vocabulary is the only anchor evidence."""
    spec = copy.deepcopy(golden.load_spec(FX))
    for p in spec["parts"]:
        if p["ref"] == "U1":
            p["symbol"] = "Connector_Generic:Conn_01x08"
    assert _detect(spec) == []


# ---------------------------------------------------------------------------
# the recognizer-only contract
# ---------------------------------------------------------------------------

def test_pwm_form_emit_is_a_noop():
    """The PWM diamond is measured-NEGATIVE on its carrier and therefore not
    in ``_POSED_FORMS`` — so the sole 555 fixture in the corpus stays
    byte-identical even though the pose is default ON."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.timer_555 import (
        Timer555Primitive,
    )
    prim = Timer555Primitive()
    ctx = _ctx(golden.load_spec(FX))
    matches = prim.detect(ctx)
    assert matches
    for m in matches:
        local = prim.emit(m, ctx)
        assert not local.placed_parts and not local.wires \
            and not local.labels and not local.handled_nets


def test_kill_switch_makes_every_form_a_noop():
    """``use_timer_555=False`` restores the pre-SR-467 emission on every form,
    including the one the pose normally draws."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.timer_555 import (
        Timer555Primitive,
    )
    prim = Timer555Primitive()
    for spec in (golden.load_spec(FX), _template("ne555_astable")):
        ctx = _ctx(spec, use_timer_555=False)
        matches = prim.detect(ctx)
        assert matches
        for m in matches:
            local = prim.emit(m, ctx)
            assert not local.placed_parts and not local.wires \
                and not local.labels and not local.handled_nets


# ---------------------------------------------------------------------------
# the pose — DEFAULT ON, drawing only the forms it measured-wins
# ---------------------------------------------------------------------------
# Measured 2026-07-24 (diagnose() lex, controlled interleaved same-process A/B):
#
#   astable ladder   (0,1,3,8) -> (0,1,1,3)    WIN     => posed
#   timer_555_pwm    (0,0,8,9) -> (0,0,12,12)  regress => recognizer-only
#     (bare combo)   (0,0,8,11) -> (1,1,9,12)  regress
#
# The PWM regression is the CARRIER, not the drawing: NE555P's
# DISCH/THRES/TRIG/CONT share one edge and J1 + the CV/VCC decaps already own
# it, so every corridor candidate costs ~100. A placement-only variant is worse
# still (+2 lethal wire_through_body — the relocated bodies land on J1).
# Unblocking needs carrier-level block relocation. The diamond planner stays
# live and covered below via _POSED_FORMS, so re-enabling is a one-token change.


def _emit_on(spec, *, forms=None):
    from kicad_mcp.authoring.sch_gd.layer2_templates import timer_555 as t5
    ctx = _ctx(spec, use_timer_555=True)
    prim = t5.Timer555Primitive()
    matches = prim.detect(ctx)
    assert matches
    (m,) = matches
    if forms is None:
        return prim.emit(m, ctx)
    # Exercise a planner that _POSED_FORMS currently gates off, so the
    # geometry stays covered while it waits on its carrier blocker.
    orig = t5._POSED_FORMS
    t5._POSED_FORMS = forms
    try:
        return prim.emit(m, ctx)
    finally:
        t5._POSED_FORMS = orig


def test_pose_pwm_places_the_diamond():
    """With the diamond re-enabled, the PWM carrier poses ALL loop members: Ra above the DISCH
    row, the two diodes below it on distinct columns, the pot horizontal
    under them, the timing cap under the wiper — wires all orthogonal."""
    local = _emit_on(golden.load_spec(FX), forms=("astable", "pwm"))
    placed = {r: xy for r, (xy, _rot) in local.placed_parts.items()}
    assert set(placed) == {"R1", "D1", "D2", "RV1", "C1"}
    for w in local.wires:                    # orthogonal L-jogs only
        assert abs(w.a[0] - w.b[0]) < 1e-6 or abs(w.a[1] - w.b[1]) < 1e-6
    # Ra above the diode row; diodes on two distinct columns; pot below
    # them; cap below the pot (KiCad +y is down).
    assert placed["R1"][1] < placed["D1"][1] == placed["D2"][1]
    assert placed["D1"][0] != placed["D2"][0]
    assert placed["RV1"][1] > placed["D1"][1]
    assert placed["C1"][1] > placed["RV1"][1]
    # Owns exactly the loop nets whose pins are all inside the pose; never
    # TIMING (U1's THRES/TRIG), never GND, never the rail.
    assert local.handled_nets == frozenset({"DISCH", "CHG_A", "DIS_B"})


def test_pose_astable_places_the_ladder():
    """The plain-Rb astable form: one column, Rb between the DISCH row and
    the cap; DISCH and TIMING are owned (#197: every TIMING pin is Rb, the
    cap, or U1's THRES/TRIG, which the pose wires)."""
    local = _emit_on(_template("ne555_astable"))
    placed = {r: xy for r, (xy, _rot) in local.placed_parts.items()}
    assert set(placed) == {"R1", "R2", "C1"}
    assert placed["R1"][1] < placed["R2"][1] < placed["C1"][1]
    assert placed["R1"][0] == placed["R2"][0] == placed["C1"][0]
    for w in local.wires:
        assert abs(w.a[0] - w.b[0]) < 1e-6 or abs(w.a[1] - w.b[1]) < 1e-6
    assert local.handled_nets == frozenset({"DISCH", "TIMING"})


def _components(wires):
    """Connected groups of wire endpoints (exact-coordinate union-find)."""
    parent: dict = {}

    def find(p):
        parent.setdefault(p, p)
        while parent[p] != p:
            parent[p] = parent[parent[p]]
            p = parent[p]
        return p

    def key(xy):
        return (round(xy[0], 3), round(xy[1], 3))

    pts = set()
    for w in wires:
        a, b = key(w.a), key(w.b)
        pts |= {a, b}
        parent[find(a)] = find(b)
    # A point lying mid-span on a wire joins it too (a T onto the spine).
    for p in pts:
        for w in wires:
            a, b = key(w.a), key(w.b)
            if (min(a[0], b[0]) <= p[0] <= max(a[0], b[0])
                    and min(a[1], b[1]) <= p[1] <= max(a[1], b[1])):
                parent[find(p)] = find(a)
    return find, key


def test_pose_astable_wires_thres_trig_to_the_timing_node():
    """#197: THRES (pin 6) and TRIG (pin 2) reach the Rb/cap junction by
    WIRE — one connected TIMING drawing touching both pin tips and Rb's
    TIMING pad — so Layer 1 has nothing left to label-route."""
    from kicad_mcp.authoring.sch_gd.layer2_templates import timer_555 as t5

    spec = _template("ne555_astable")
    ctx = _ctx(spec, use_timer_555=True)
    prim = t5.Timer555Primitive()
    (m,) = prim.detect(ctx)
    local = prim.emit(m, ctx)
    tw = [w for w in local.wires if w.net == "TIMING"]
    assert tw, "the astable pose drew no TIMING leg"
    for w in tw:
        assert abs(w.a[0] - w.b[0]) < 1e-6 or abs(w.a[1] - w.b[1]) < 1e-6

    # Ends resolved against the POSED placement (R2 moves).
    import dataclasses

    from kicad_mcp.authoring.sch.geometry import pin_world_position
    rb_xy, rb_rot = local.placed_parts["R2"]
    rb = dataclasses.replace(ctx.part_at["R2"], at_mm=rb_xy,
                             rotation_deg=rb_rot)
    rb_pad = prim._pad_on(ctx, "R2", "TIMING")
    ends = [ctx.pin_world("U1", m.meta["thr_pad"]),
            ctx.pin_world("U1", m.meta["tr_pad"]),
            pin_world_position(rb, rb_pad, ctx.catalog)]
    find, key = _components(tw)
    endpoints = {key(w.a) for w in tw} | {key(w.b) for w in tw}
    for e in ends:
        assert key(e) in endpoints, f"no TIMING wire ends on {e}"
    assert len({find(key(e)) for e in ends}) == 1, \
        "THRES, TRIG and the Rb/cap node are not one wired net"
    # The leg never touches DISCH's tip (a short to the discharge net).
    dis = key(ctx.pin_world("U1", m.meta["dis_pad"]))
    assert dis not in endpoints


def test_timing_leg_may_not_meet_the_poses_own_disch_tap():
    """#336: the spine stands one stub out from the pins, past DISCH's tip and
    across the TAP the pose draws from it. The pool holds no wire the pose drew,
    so only the ``drawn`` test sees a crossing, or an end that would short."""
    from types import SimpleNamespace

    from silkroute.schematic.authoring.sch_gd.ir import WireSeg
    from silkroute.schematic.authoring.sch_gd.layer2_templates import timer_555 as t5

    pins = {"6": (0.0, 0.0), "7": (0.0, 2.54), "2": (0.0, 5.08)}
    ctx = SimpleNamespace(
        catalog=SimpleNamespace(pin_numbers=lambda _s: list(pins)),
        symbol_of=lambda _r: "Timer:NE555", pin_world=lambda _r, p: pins[p])
    m = {"anchor_ref": "U1", "timing_net": "TIMING", "thr_pad": "6", "tr_pad": "2"}
    pool = SimpleNamespace(segment_count=lambda *_a, **_k: 0)

    def clear(leg, drawn):
        return t5.Timer555Primitive._leg_clear(ctx, m, leg, [], pool, drawn)

    spine = [WireSeg(a=(2.54, 0.0), b=(2.54, 5.08), net="TIMING")]
    tap = WireSeg(a=(0.0, 2.54), b=(10.16, 2.54), net="DISCH")
    assert clear(spine, [])                                   # the pin tips alone pass it
    assert not clear(spine, [tap])                            # a crossing
    assert not clear([WireSeg(a=(2.54, 0.0), b=(2.54, 2.54), net="TIMING")], [tap])  # a short
    assert clear(spine, [WireSeg(a=(5.08, 0.0), b=(5.08, 9.0), net="DISCH")])        # beside it
    assert clear(spine, [WireSeg(a=(0.0, 2.54), b=(9.0, 2.54), net="TIMING")])       # its own net


def test_pose_astable_leaves_timing_to_layer1_with_a_foreign_pin():
    """#197's ownership test is per net: a part the pose does not place on
    TIMING (a test point here) keeps TIMING Layer 1's — no leg is drawn,
    the net is not claimed, the ladder still poses."""
    spec = copy.deepcopy(_template("ne555_astable"))
    spec["parts"].append({
        "ref": "TP1", "value": "TP", "symbol": "Connector:TestPoint",
        "footprint": "TestPoint:TestPoint_Pad_D1.0mm",
        "at_mm": [60.0, 40.0]})
    for n in spec["nets"]:
        if n["name"] == "TIMING":
            n["nodes"].append(["TP1", "1"])
    local = _emit_on(spec)
    assert set(local.placed_parts) == {"R1", "R2", "C1"}
    assert local.handled_nets == frozenset({"DISCH"})
    assert all(w.net != "TIMING" for w in local.wires)


def test_astable_sheet_has_no_timing_labels():
    """#197 end to end: the shipped astable sheet joins THRES/TRIG to the
    timing node with wires — no TIMING net label is emitted, and no label
    lands inside a part body (the defect drew one across R2) or anywhere a
    TIMING label used to stack."""
    import tempfile
    from pathlib import Path

    from silkroute.schematic.authoring.sch.boundary_score import score_schematic

    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize

    spec = _template_args("ne555_astable",
                          {"vcc": 9.0, "freq": 2.0, "duty": 0.6})
    res = run_on_spec(spec)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "blinker.kicad_sch"
        text = serialize(res.geometry, res.parts, res.catalog,
                         **golden.SERIALIZE_KW)
        p.write_text(text)
        score = score_schematic(p, detect_wire_over_pin_stub=True)
    assert '(label "TIMING"' not in text
    assert score.lethal == []
    assert [v.description for v in score.hard + score.soft
            if v.kind.value == "label_inside_body"
            or "TIMING" in v.description] == []


def _template_args(name: str, args: dict) -> dict:
    from kicad_mcp.authoring.templates import synthesize_from_template
    return synthesize_from_template(name, args)["spec"]


def test_pose_disowns_net_with_foreign_pin():
    """The per-net ownership check is TESTED, not assumed: a foreign pin on
    a diode-bottom chain net drops that net's ownership + wires (the part
    is still posed; Layer-1 routes the net)."""
    spec = copy.deepcopy(golden.load_spec(FX))
    # A cap hanging off CHG_A survives the recognizer's chain walk ("caps
    # hang off nodes; not the chain") but is NOT posed — so the pose must
    # not claim CHG_A's copper.
    spec["parts"].append({
        "ref": "C9", "value": "1nF", "symbol": "Device:C",
        "footprint": "Capacitor_THT:C_Disc_D5.0mm_W2.5mm_P5.00mm",
        "at_mm": [150.0, 90.0]})
    for n in spec["nets"]:
        if n["name"] == "CHG_A":
            n["nodes"].append(["C9", "1"])
        if n["name"] == "GND":
            n["nodes"].append(["C9", "2"])
    local = _emit_on(spec, forms=("astable", "pwm"))
    assert "CHG_A" not in local.handled_nets
    assert local.handled_nets == frozenset({"DISCH", "DIS_B"})
    assert all(w.net != "CHG_A" for w in local.wires)


def test_pose_noops_when_disch_has_foreign_pin():
    """A foreign pin on DISCH itself means the row-A wire would double-draw
    — the whole pose declines to a byte-identical no-op."""
    spec = copy.deepcopy(golden.load_spec(FX))
    # SR-582: J1.3 is OUT's pad (a pad is on exactly ONE net) — widen the
    # header by one pin so the foreign pin landing on DISCH is a real,
    # otherwise-unused pin.
    for p in spec["parts"]:
        if p["ref"] == "J1":
            p["value"] = "Conn_01x05"
            p["symbol"] = "Connector_Generic:Conn_01x05"
            p["footprint"] = (
                "Connector_PinHeader_2.54mm:PinHeader_1x05_P2.54mm_Vertical")
    for n in spec["nets"]:
        if n["name"] == "DISCH":
            n["nodes"].append(["J1", "5"])
    local = _emit_on(spec, forms=("astable", "pwm"))
    assert not local.placed_parts and not local.wires \
        and not local.handled_nets


def test_fixture_is_clean():
    import tempfile
    from pathlib import Path

    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose

    spec = golden.load_spec(FX)
    res = run_on_spec(spec)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "c.kicad_sch"
        p.write_text(serialize(res.geometry, res.parts, res.catalog,
                               **golden.SERIALIZE_KW))
        diag = diagnose(p, parse_spec(spec, strict=False))
    lex = tuple(diag["lex"])
    # SR-1547 (2026-09-12) priced POWER_SYMBOL x LABEL; SR-1622 re-baselines this
    # test on it. The emit is byte-identical, and it carries exactly ONE real
    # LETHAL the old ruler could not see: the VCC power glyph (the flag diamond
    # at the foot of the VCC wire) drawn over the letters of the pin-6 TIMING
    # label (5.54 mm² of text, 47 % of the label, @(116.8,120.0) — rendered and
    # eyeballed: it reads as VCC tied to TIMING).
    # ``KNOWN_LETHAL_CARRIERS["timer_555_pwm"]`` records the same pair (judge:
    # lethal); clearing it is the refine-pass adoption lane (SR-1548),
    # not the timing-core pose this file pins. So the carve-out is by KIND and
    # COUNT: any other LETHAL, a second glyph-on-label, or any HARD is a
    # regression.
    # SR-1596 (2026-09-20) re-baselines this, and TIGHTENS the lethal half.
    # The VCC-glyph-on-TIMING LETHAL described above is GONE: it was
    # manufactured by the rescue ladder's ``label_outward_justify`` rung, which
    # the ship-frame LETHAL floor now declines (the registry pick
    # {connection_aware_orient, port_labels, decap_power_hop} is lethal-free and
    # the rung re-drew the VCC flag onto the pin-6 label). So the carve-out that
    # allowed ONE ``power_glyph_on_label`` is removed — any lethal is now a
    # regression.
    #
    # The cost, accepted deliberately and recorded by KIND + COUNT rather than
    # by relaxing the assert: the declined rung is what used to justify the
    # left-pin labels outward, so three of them now crowd the NE555 body.
    # Shipped diagnose lex (0, 3, 6, 8), rendered and eyeballed
    # (renders/schematic/2026-09-20/1596-ci-red-adjudication/):
    #   HARD label_inside_body  'DISCH'  5.23 mm² @(123.3,115.0)
    #   HARD label_inside_body  'TIMING' 7.20 mm² @(123.9,120.0)
    #   HARD label_over_pin_text 'TIMING' eclipses 'THRES' 5.97 mm² @(122.7,120.5)
    # The lex takes that trade lethal-first: a rail glyph drawn on a foreign
    # net's label is an electrical misread; a label crowding a body is not.
    # Clearing these three without re-manufacturing the misread is SR-1548's lane.
    # A FOURTH HARD, a different kind, or any lethal is a regression.
    lethal = [v for v in diag["violations"] if v["tier"] == "lethal"]
    assert [v["kind"] for v in lethal] == [], (
        f"{FX} carries lethal: {lex} {[v['description'] for v in lethal]}")
    # SR-2177 (2026-10-22) adds three, by the same KIND + COUNT rule: the eyeball
    # lens now prices a label drawn along its own wire or pin line, and this sheet
    # carries three, each confirmed against the kicad-cli SVG ink — 'TIMING' along
    # its own wire @(109.2,123.2), and 'DISCH' / 'TIMING' along the NE555 pin lines
    # they sit on (the same left-pin labels the declined outward rung used to turn
    # away). Clearing them is SR-2209.
    # SR-2209 (2026-10-23) takes three HARDs away, (0, 3+3, ...) -> (0, 3, 6, 8): the
    # shipped build turns struck labels to read away from their conductor. 'DISCH'
    # leaves the NE555 body and its pin line, and the wire-end 'TIMING' leaves its
    # wire. The pin-6 'TIMING' keeps its pose — the flip pass refused it (its flip
    # added a finding or bought no strict gain) — so its three HARDs remain.
    # SR-2326/SR-2352 (2026-11-01) take the last three away, (0, 3, 6, 8) ->
    # (0, 0, 5, 4): with the jack J1 demoted as a decap consumer (SR-2326) and the
    # rail-up decap pose (SR-2352), C2 and C3 sit above the NE555's top edge and
    # the pin-6 'TIMING' label no longer lands on THRES. Rendered and eyeballed
    # against main (renders/schematic/2026-11-01/2352-timer555-head vs -main):
    # head reads cleanly, main overprints 'TIMING' on 'THRES'. Any HARD is now a
    # regression.
    hard = [v for v in diag["violations"] if v["tier"] == "hard"]
    assert sorted(v["kind"] for v in hard) == [], (
        f"{FX} HARD set changed: {lex} {[v['description'] for v in hard]}")
