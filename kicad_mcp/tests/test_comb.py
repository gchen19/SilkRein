"""Channel-aware comb tests. S1: lane-ordered (planar) pin↔decap pairing.
S3-core: ``comb_planner`` — the deterministic single-column lane planner that
re-places a decap-bank IC's caps into pin-adjacent lanes and emits co-planned
2-rail teeth + outboard glyphs (gold's mcu mechanism).

See design/sch_gd_channel_aware_rail_router_scope_2026-06-06.md.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd.glue import (
    _comb_replace_decaps, _decap_anchored_groups, _run_once)
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file

_FX = (Path(__file__).resolve().parent / "datasets" / "hand_authored_references")


def _serialized(res) -> str:
    out = Path(tempfile.mkdtemp()) / "s.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    return out.read_text()


def _pin(ref, pad, x, y):
    return (ref, pad, (float(x), float(y)))


def test_decap_anchored_groups_pairs_in_axis_rank_order():
    """S1: a decap-bank IC's power pins pair with bank decaps by AXIS RANK (planar),
    not by greedy nearest distance — so adjacent rails never cross. Here U1's 3 power
    pins are a vertical column (y = 0/10/20); the 3 decaps are given OUT OF ORDER
    (y = 20/0/10). Lane-ordering must pair them by sorted-Y rank: pin@0↔cap@0,
    pin@10↔cap@10, pin@20↔cap@20."""
    power_pins = [
        _pin("U1", "1", 0, 0), _pin("U1", "2", 0, 10), _pin("U1", "3", 0, 20),
        _pin("C3", "1", 5, 20), _pin("C1", "1", 5, 0), _pin("C2", "1", 5, 10),
    ]
    pin_count = {"U1": 3, "C1": 2, "C2": 2, "C3": 2}
    decap_refs = {"C1", "C2", "C3"}
    groups = _decap_anchored_groups(power_pins, pin_count, decap_refs)
    # Each 2-pin group is [ic_pin, decap] paired at the SAME y (planar rank), never a
    # cross (e.g. pin@0 ↔ cap@20).
    pairs = {tuple(sorted(g[0] for g in grp)): grp for grp in groups if len(grp) == 2}
    by_y = {}
    for grp in groups:
        if len(grp) == 2:
            ic = next(g for g in grp if g[0] == "U1")
            cap = next(g for g in grp if g[0] != "U1")
            by_y[ic[2][1]] = cap[2][1]
    assert by_y == {0.0: 0.0, 10.0: 10.0, 20.0: 20.0}, by_y
    assert len(pairs) == 3


def test_decap_anchored_groups_no_bank_falls_back():
    """No multi-pin IC or no decaps → fall back to distance clustering (no pairing)."""
    power_pins = [_pin("C1", "1", 0, 0), _pin("C2", "1", 0, 50)]
    groups = _decap_anchored_groups(power_pins, {"C1": 2, "C2": 2}, {"C1", "C2"})
    # No IC power pin (pin_count>=3) → fallback clusters; the two far caps don't pair.
    assert all(not (len(g) == 2 and g[0][0].startswith("C") and g[1][0].startswith("C")
                    and abs(g[0][2][1] - g[1][2][1]) > 20) for g in groups)


# --- S3-core: comb_planner (deterministic single-column lane planner) ---------

def test_comb_planner_replaces_mcu_caps_into_one_lane():
    """On mcu (a single LEFT-facing pin column), comb_planner re-places the bank
    decaps into pin-adjacent lanes: every primary cap lands at ONE outboard x (the
    reach lane), spread along the column at the IC's VDD-pin rows. Confirms the
    planner fires and produces the comb arrangement."""
    spec = json.loads((_FX / "mcu_quad_decoupling" / "spec.json").read_text())
    res = _run_once(spec, comb_planner=True)
    caps = {r: p for r, p in res.parts.items() if r.startswith("C")}
    # The primary cap of each tooth sits at the same outboard x (the reach lane);
    # an extra cap sharing a tooth stacks one X-pitch further out. So the set of
    # distinct cap x's is small (≤2) — they're laned, not scattered.
    xs = sorted({round(p.at_mm[0], 1) for p in caps.values()})
    assert len(xs) <= 2, xs
    # All caps are oriented the same way (vertical, flipped to face their pins).
    assert {round(p.rotation_deg) for p in caps.values()} == {180}


def test_comb_planner_radial_four_sided():
    """four_sided's QFN is a RADIAL (4-side) IC: the comb runs PER SIDE — one tooth
    per side, cap oriented along that side's edge (vertical L/R, horizontal U/D),
    placed OUTBOARD in the side's direction with rails routed AROUND the cap bodies
    (gold's radial comb). comb_planner ALONE reaches a fully clean (0, 0) — zero
    lethal/HARD, scaffold-faithful — so the lever selector AUTO-SELECTS it (the
    four_sided floors in test_sch_gd_scorecard are ratcheted to it).

    The QFN16 resize (02ee75e2, body 5.08→7.62 mm) made base four_sided visual-short
    clean (overlay 0), so the comb's payoff is no longer the old overlay 4→0 — it is
    reaching a fully clean (0, 0) with zero lethal/HARD where base still carries a
    power-glyph LETHAL (a ±x tooth's VDD arrow stacked on its GND triangle, cleared by
    the co-planned-glyph stagger in comb._emit_comb_teeth)."""
    from kicad_mcp.authoring.sch.boundary_score import (
        score_schematic, visual_short_counts)
    spec = json.loads((_FX / "four_sided_chip" / "spec.json").read_text())
    circuit = parse_spec(spec, strict=False)

    def _score(combo):
        out = Path(tempfile.mkdtemp()) / "f.kicad_sch"
        res = _run_once(spec, **combo)
        serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                          driven_power_nets=res.driven_power_nets)
        sc = score_schematic(out, spec=circuit, detect_net_merge=True,
                             detect_overlay_short=True)
        return visual_short_counts(sc), sc.lex_tuple()

    base_vs, _ = _score({})
    comb_vs, comb_lex = _score({"comb_planner": True})
    assert comb_vs == (0, 0), comb_vs                      # fully clean radial comb
    assert comb_vs[0] <= base_vs[0], (base_vs, comb_vs)    # never regresses overlay
    assert comb_lex[0] == 0 and comb_lex[1] == 0, comb_lex  # zero lethal/HARD


def test_comb_planner_score_neutral_off_target():
    """The comb fires only where it helps: on the rest of the corpus it must not
    REGRESS the visual-short score. opamp_inverter has a supply-pin pair + bypass
    caps so the planner may re-place them, but it must stay score-neutral (the
    measured corpus result — only mcu's score moves under the lever)."""
    from kicad_mcp.authoring.sch.boundary_score import (
        score_schematic, visual_short_counts)
    spec = json.loads((_FX / "opamp_inverter" / "spec.json").read_text())
    circuit = parse_spec(spec, strict=False)

    def _vs(combo):
        out = Path(tempfile.mkdtemp()) / "o.kicad_sch"
        res = _run_once(spec, **combo)
        serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                          driven_power_nets=res.driven_power_nets)
        return visual_short_counts(score_schematic(
            out, spec=circuit, detect_net_merge=True, detect_overlay_short=True))

    base_o, base_c = _vs({})
    comb_o, comb_c = _vs({"comb_planner": True})
    assert comb_o <= base_o and comb_c <= base_c, (base_o, base_c, comb_o, comb_c)


def test_comb_planner_clears_mcu_overlay_shorts():
    """The comb's payoff: re-spacing the decaps into lanes dissolves the chip-edge
    per-pin glyph cluster the decap wires were crossing. With pin_anchor (which
    clears the pull-up resistors out of the cap column), mcu reaches gold's comb:
    overlay drops from the (6) floor to ZERO, crossing to 0, and — critically — NO
    electrical short (the gnd rails are co-planned to clear the nRESET row).

    A1 top-band re-layout closes the last gap: the top tooth gnd-ANCHORS to the gnd
    pin ADJACENT to its supply pin (the supply rail jogs), the straddled nRESET
    pull-up lifts OUTBOARD-above the tooth, and the stranded top GND pin gets its own
    short standalone glyph — so the old pin3 residual overlay AND the pull-up
    wire_on_body are both gone (the comb is fully clean → it now AUTO-SELECTS).

    Slice 3 (the shared-tooth caption tuck, generalised to the conflict tooth) keeps
    HARD at 0 — the cap captions are co-planned into the body↔rail gaps so no rail
    crosses a caption — so the comb still BEATS gold's own HARD 2."""
    from kicad_mcp.authoring.sch.boundary_score import (
        score_schematic, visual_short_counts)
    spec = json.loads((_FX / "mcu_quad_decoupling" / "spec.json").read_text())
    circuit = parse_spec(spec, strict=False)
    out = Path(tempfile.mkdtemp()) / "m.kicad_sch"
    res = _run_once(spec, comb_planner=True, pin_anchor=True)
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    sc = score_schematic(out, spec=circuit, detect_net_merge=True,
                         detect_overlay_short=True)
    overlay, crossing = visual_short_counts(sc)
    assert overlay == 0, overlay      # 6 floor → 0 (A1 top-band re-layout)
    assert crossing == 0, crossing    # co-planned teeth + straightest gnd rail
    # HARD stays 0 (conflict-tooth caption tuck); beats gold's 2.
    assert sc.lex_tuple()[1] == 0, ("HARD should be 0", sc.lex_tuple())
    # No real electrical short: the gnd rail co-planning keeps a VDD rail off every
    # GND pin (the wire_through_foreign_pin that the prettier overlay-0 layout hid).
    kinds = {v.kind.value for v in sc.all()}
    assert "wire_through_foreign_pin" not in kinds
    assert "net_merge" not in kinds


# --- Slice D: generalization to a real dense IC (bq25622 QFN) ------------------

def test_comb_generalizes_to_real_domain_rail_ic():
    """Slice D — the lane planner identifies supply pins from the DECOUPLING TOPOLOGY
    (each bank cap's non-GND net), not the net NAME, so it generalizes to a real IC
    whose rails are domain-specific labels (bq25622's VBUS / PMID / SYS / REGN), not
    only generic power-glyph nets (mcu VDD / four_sided VCC). Called directly (the
    bq25622 PIPELINE hands its caps to the BypassCapRail motif, which owns them, so
    the comb is a no-op there — see ``cap_refs`` excluding ``bypass_owned``); this
    exercises the planner on the real QFN geometry it would otherwise never see.

    Asserts the comb fires AND every tooth is NET-CORRECT (each cap's supply pad sits
    on the tooth's vdd_net — the net-aware assignment guard that prevents a multi-rail
    bank from wiring a cap to a foreign-net pin).

    P3 centralized-GND tooth model (2026-06-08) CLOSES the former per-side-GND limit:
    bq25622's single GND pin (pad 15) sits on the RIGHT, so the LEFT-side rails
    (SYS, REGN) have no same-side GND. They now form GND-via-GLYPH teeth (the cap's
    GND pad gets a standalone GND symbol instead of a cross-body rail), so ALL four
    supply rails comb. See design/sch_gd_comb_centralized_gnd_findings_2026-06-08.md."""
    spec = json.loads((_FX / "bq25622_charger" / "spec.json").read_text())
    circuit = parse_spec(spec, strict=False)
    pad_net = {(r, str(p)): n.name for n in circuit.nets for (r, p) in n.nodes}
    res = _run_once(spec)   # default placement (no comb in the pipeline)
    cap_refs = {r for r in res.parts if r.startswith("C")}
    _moved, plan = _comb_replace_decaps(res.parts, circuit, res.catalog, cap_refs)

    assert len(plan) >= 1, "comb did not fire on the real domain-rail QFN"
    for t in plan:
        # net-correct: every cap's supply pad is on the tooth's supply net (no
        # cross-net short from a net-blind nearest-pin assignment).
        for c in t["caps"]:
            assert pad_net.get((c["cap"], c["vdd_pad"])) == t["vdd_net"], (
                f"tooth {t['vdd_pin']}/{t['vdd_net']} mis-assigned {c['cap']}")
        # the tooth's supply net is a non-glyph domain rail (the generalization point).
        assert t["vdd_net"] in {"VBUS", "PMID", "SYS", "REGN"}, t["vdd_net"]


def test_comb_centralized_gnd_combs_all_supply_rails():
    """P3 — the centralized-GND tooth model lets a single-GND multi-side QFN comb EVERY
    supply rail, not just the GND-pin's side. bq25622's lone GND (pad 15) is on the
    right; the left-side SYS/REGN rails form GND-via-GLYPH teeth (gnd_pin=None, the cap
    GND pad gets a standalone GND symbol — electrically GND, no cross-body rail), while
    the right-side VBUS/PMID keep a same-side gnd-pin rail."""
    spec = json.loads((_FX / "bq25622_charger" / "spec.json").read_text())
    circuit = parse_spec(spec, strict=False)
    res = _run_once(spec)
    cap_refs = {r for r in res.parts if r.startswith("C")}
    _moved, plan = _comb_replace_decaps(res.parts, circuit, res.catalog, cap_refs)

    by_net = {t["vdd_net"]: t for t in plan}
    # ALL four supply rails now comb (was VBUS/PMID only before centralized-GND).
    assert set(by_net) == {"VBUS", "PMID", "SYS", "REGN"}, set(by_net)
    # The GND-less-side rails are glyph-gnd; the GND-pin side keeps a rail.
    for rail in ("SYS", "REGN"):
        t = by_net[rail]
        assert t.get("gnd_via_glyph") is True and t["gnd_pin"] is None, rail
        assert t["gnd_net"].upper() in {"GND", "GNDA", "AGND", "PGND", "DGND", "VSS"}
    for rail in ("VBUS", "PMID"):
        assert by_net[rail].get("gnd_via_glyph") is not True
        assert by_net[rail]["gnd_pin"] is not None


def test_comb_centralized_gnd_glyph_teeth_add_no_new_shorts():
    """The GND-via-glyph teeth EMIT clean: forcing the comb onto bq25622 (bypass off, so
    the comb owns all caps), the centralized-GND comb's serialized overlay-short count is
    NO WORSE than the right-side-only comb's. The residual overlay shorts are pre-existing
    comb-on-dense-QFN dirt (right-side VBUS/PMID teeth) — which is why bypass_rail owns
    bq in the real pipeline — NOT from the new left-side glyph teeth."""
    import tempfile
    from kicad_mcp.authoring.sch.boundary_score import (
        score_schematic, visual_short_counts)
    spec = json.loads((_FX / "bq25622_charger" / "spec.json").read_text())
    circuit = parse_spec(spec, strict=False)
    res = _run_once(spec, comb_planner=True, use_bypass_rail=False)
    out = Path(tempfile.mkdtemp()) / "bq.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    sc = score_schematic(out, spec=circuit, detect_net_merge=True,
                         detect_overlay_short=True)
    overlay, crossing = visual_short_counts(sc)
    # The glyph teeth themselves are clean; the residual is the pre-existing right-side
    # comb dirt on the dense QFN (== 3, measured; bypass_rail owns bq for this reason).
    assert overlay <= 3, (overlay, sc.lex_tuple())
    assert crossing == 0, crossing
    # Every left cap (SYS=C4, REGN=C5) got a GND power symbol (its glyph-gnd connection).
    gnd_syms = [ps for ps in res.geometry.power_symbols if ps.net.upper() == "GND"]
    assert len(gnd_syms) >= 2, len(gnd_syms)
