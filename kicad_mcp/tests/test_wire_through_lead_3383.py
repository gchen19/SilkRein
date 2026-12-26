"""SR-3383 — the two defects the SR-3166 lane search refused with geometric guards
that no scorer lens priced.

1. **A foreign wire through a two-pin part's lead.** ``opamp_difference`` with
   Cvn seated at the op-amp's pin 4 (``open_lanes`` ``Cvn:7.62,1.27``): the OUT
   wire runs across Cvn's lower lead. ``sch.wire_through_lead`` now prices it
   HARD ``wire_through_lead`` in the ink / eyeball lens, with the geometry the
   step guard ``open_lanes.wires_through_leads`` counts with
   (``wire_through_lead.lead_hits``).
2. **A power glyph on a part under 3 mm2.** ``opamp_difference`` with Cvn one
   lane left (``Cvn:-2.54,0``): Cvn's GND glyph on Rf's end. On main this was
   ALREADY priced in the ink and production lenses, HARD
   ``power_symbol_inside_body`` at 2.44 mm2: the 3 mm2 floor (SR-1552) is the
   OWN-net pin-axis rule, and Rf is not on GND. The 2.64 mm2 in the issue is
   the guard's glyph box (``occupancy.power_symbol_bbox``), not the scorer's. The
   search still needed its guard because the step traded that HARD for the
   ``power_glyph_on_own_net_label`` HARD it cleared (tiers held). Pinned below.
"""
from __future__ import annotations

import inspect
import itertools
import json
import re
from pathlib import Path

import pytest
from silkrein.schematic.authoring.sch import wire_through_lead as wtl
from silkrein.schematic.authoring.sch.boundary_score import score_pool, score_schematic
from silkrein.schematic.authoring.sch.boundary_score_attach import _pin_nets_from_spec
from silkrein.schematic.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from silkrein.schematic.authoring.sch_gd import open_lanes as ol
from silkrein.schematic.schematic_inspect import EYEBALL_SCORE_KWARGS

_PKG = Path(__file__).resolve().parent.parent
_GOLDENS = _PKG / "tests" / "goldens" / "sch_gd_emit"
_HAND = _PKG / "tests" / "datasets" / "hand_authored_references"
_KIND = "wire_through_lead"

#: Goldens carrying the kind on main at SR-3383 (each eyeballed: a foreign wire
#: across a capacitor's lead, next to its plate). ``(fixture, location to 0.01
#: mm)``. Remove an entry when a fix takes it off its golden; add none without the owner's word.
_KNOWN: frozenset[tuple[str, tuple[float, float]]] = frozenset({
    ("bq25622", (184.15, 101.6)),          # SCL across C1's GND lead
    ("crystal_rotated", (139.7, 102.87)),  # XTAL1 across Cvcc's VCC lead
    # VIN_5V across C2's GND lead, accepted by the owner on 2026-12-24 (#366). The combo without it
    # (``align_decaps``) has a caption on C2, which the choice between the combos counts for more.
    ("dual_ldo_power_tree", (96.52, 105.41)),
    ("lt8640s", (128.27, 107.95)),         # INTVCC across C7's GND lead
    ("max38641", (129.54, 113.03)),        # SW across C1's GND lead
})

#: The ``good_placement`` sheets are generated scaffolds beside a hand-placed
#: BOARD, so their wiring is crude emitter output (each already carries LETHAL
#: wire kinds: wires through bodies, inter-net crossings). The kind fires on
#: these and only these (23 leads, ``note_3383`` in
#: ``good_placement_scaffold_scores.json``); the 18 hand-wired sheets and the
#: other good_placement sheets carry none. May shrink.
_HAND_SCAFFOLDS = frozenset({"lt8640", "lt8640s", "tps546c25", "tps59124", "tps65263"})


def _real_uuids(text: str, out: Path) -> Path:
    """A ``.canon.sch`` writes every uuid as ``<UUID>``; give each a distinct one."""
    n = itertools.count()
    out.write_text(re.sub("<UUID>", lambda _m: f"00000000-0000-4000-8000-{next(n):012d}",
                          text))
    return out


def _hits(sch: Path, spec) -> list[tuple[float, float]]:
    return [(round(v.location[0], 2), round(v.location[1], 2))
            for v in wtl.detect_wires_through_leads(build_pool_from_sch(sch),
                                                    _pin_nets_from_spec(spec))]


# --- the geometry ------------------------------------------------------------

_LEAD = ((10.0, 0.0), (10.0, 5.0), "A")     # tip at y=0, origin at y=5


def test_a_foreign_wire_across_the_lead_is_a_hit():
    across = ((5.0, 2.0), (15.0, 2.0), {"B"})
    assert wtl.lead_hits([_LEAD], [across]) == [(0, 0)]


def test_an_own_net_or_unnamed_wire_is_not_judged():
    assert wtl.lead_hits([_LEAD], [((5.0, 2.0), (15.0, 2.0), {"A", "B"})]) == []
    assert wtl.lead_hits([_LEAD], [((5.0, 2.0), (15.0, 2.0), ())]) == []


def test_a_wire_clear_of_the_lead_is_not_a_hit():
    assert wtl.lead_hits([_LEAD], [((5.0, -1.0), (15.0, -1.0), {"B"})]) == []
    assert wtl.lead_hits([_LEAD], [((11.0, 0.0), (11.0, 5.0), {"B"})]) == []


def test_a_diagonal_lead_is_judged_by_the_guard_only():
    """A connector stand-in's tip-to-origin is a diagonal; its box holds the
    neighbouring pin's own wire. The guard counts it, the scorer does not."""
    diag = ((0.0, 0.0), (5.0, 2.54), "A")
    neighbour = ((0.0, 2.54), (-5.0, 2.54), {"B"})
    assert wtl.lead_hits([diag], [neighbour]) == [(0, 0)]
    assert wtl.lead_hits([diag], [neighbour], straight_only=True) == []


# --- the two opamp_difference sheets -----------------------------------------

def _sheet(seed: str, tmp: Path):
    """``(sheet path, shipped build, circuit, spec)`` of opamp_difference with
    ``open_lanes`` = ``seed`` on its recorded combo."""
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec
    from silkrein.schematic.authoring.sch_gd import ship_guard as sg
    from silkrein.schematic.authoring.sch_gd.verification import golden
    spec = golden.load_spec("opamp_difference")
    combo = {**json.loads(golden._combo_path("opamp_difference").read_text())["combo"],
             "open_lanes": seed}
    assert sg.shipped_diag_lex(spec, combo) is not None
    out = tmp / f"opamp_difference_{len(list(tmp.iterdir()))}.kicad_sch"
    out.write_text(sg.SHIPPED_TEXT_CACHE[sg._key(spec, combo)])
    return out, ol.shipped(spec, combo), parse_spec(spec, strict=False), spec


def _kinds(sch: Path, spec, *, ink: bool = True) -> list[tuple[str, str]]:
    from silkrein.schematic.authoring.sch_gd.verification.corpus_render import diagnose
    return [(v["tier"], v["kind"]) for v in diagnose(sch, spec, ink_overlaps=ink)["violations"]]


def test_the_seat_across_the_out_wire_is_priced_and_the_guard_agrees(tmp_path):
    """Item 1: the sheet the guard refused reads one HARD ``wire_through_lead``
    in the ink lens; the recorded sheet reads none. On every seat the search
    refused for it, detector and guard count the same."""
    sch, _res, _c, spec = _sheet("Cvn:7.62,1.27", tmp_path)
    assert _kinds(sch, spec).count(("hard", _KIND)) == 1
    base, _res, _c, spec = _sheet("0", tmp_path)
    assert ("hard", _KIND) not in _kinds(base, spec)
    for seed in ("0", "Cvn:7.62,1.27", "Cvn:5.08,-3.81", "Cvn:7.62,-13.97"):
        sch, res, circuit, spec = _sheet(seed, tmp_path)
        assert ol.wires_through_leads(res, circuit) == len(_hits(sch, spec)), seed


def test_the_glyph_on_rf_was_already_priced_hard(tmp_path):
    """Item 2: Cvn's GND glyph on Rf's end is HARD ``power_symbol_inside_body``
    in the ink lens and the production scorer (not the selector's ink-off frame,
    which reads it as a structural pin label)."""
    sch, res, _c, spec = _sheet("Cvn:-2.54,0", tmp_path)
    assert ol.glyphs_on_parts(res)[0] > ol.glyphs_on_parts(_sheet("0", tmp_path)[1])[0]
    assert ("hard", "power_symbol_inside_body") in _kinds(sch, spec)
    prod = [v for v in score_schematic(sch, spec=spec).hard
            if v.kind.value == "power_symbol_inside_body"]
    assert len(prod) == 1 and "'GND'" in prod[0].description
    assert prod[0].overlap_area_mm2 < 3.0


# --- the frames ----------------------------------------------------------------

def test_reporter_flag_shape():
    """``score_schematic``'s default follows the OFF switch, the eyeball lens asks
    for it, ``score_pool`` cannot, it is in neither the floor's nor the rescue's
    kind set, and ``one_global_label`` keeps it out of its label pick."""
    from silkrein.schematic.authoring.sch.one_global_label import REPORT_ONLY_KWARGS
    from silkrein.schematic.authoring.sch_gd.verification.legibility_floor import (
        LEGIBILITY_KINDS,
        RESCUE_KINDS,
    )
    assert wtl.IN_SHIP_FRAMES is False
    flag = inspect.signature(score_schematic).parameters["detect_wire_through_lead"]
    assert flag.default is None
    assert EYEBALL_SCORE_KWARGS["detect_wire_through_lead"] is True
    assert "detect_wire_through_lead" not in inspect.signature(score_pool).parameters
    assert _KIND not in LEGIBILITY_KINDS | RESCUE_KINDS
    assert REPORT_ONLY_KWARGS["detect_wire_through_lead"] is False


def test_the_switch_puts_it_in_the_ship_frames(tmp_path, monkeypatch):
    from silkrein.schematic.authoring.sch_gd.verification import golden
    sch = _real_uuids((_GOLDENS / "max38641.canon.sch").read_text(), tmp_path / "m.kicad_sch")
    spec = golden.load_spec("max38641")
    count = lambda sc: [v.kind.value for v in sc.hard].count(_KIND)  # noqa: E731
    assert count(score_schematic(sch, spec=spec)) == 0
    assert ("hard", _KIND) in _kinds(sch, spec)
    assert ("hard", _KIND) not in _kinds(sch, spec, ink=False)
    monkeypatch.setattr(wtl, "IN_SHIP_FRAMES", True)
    assert count(score_schematic(sch, spec=spec)) == 1
    assert ("hard", _KIND) in _kinds(sch, spec, ink=False)


# --- the corpus gate -------------------------------------------------------------

@pytest.fixture(scope="module")
def golden_hits(tmp_path_factory):
    from silkrein.schematic.authoring.sch_gd.verification import golden
    tmp = tmp_path_factory.mktemp("canon")
    out = set()
    for canon in sorted(_GOLDENS.glob("*.canon.sch")):
        name = canon.name[: -len(".canon.sch")]
        try:
            spec = golden.load_spec(name)
        except Exception:
            continue
        sch = _real_uuids(canon.read_text(), tmp / f"{name}.kicad_sch")
        out.update((name, at) for at in _hits(sch, spec))
    return out


def test_no_golden_draws_a_new_wire_through_a_lead(golden_hits):
    new = sorted(golden_hits - _KNOWN)
    assert not new, f"SR-3383 — a wire across a small part's lead in a new place: {new}"


def test_the_ledger_carries_no_cleared_site(golden_hits):
    gone = sorted(_KNOWN - golden_hits)
    assert not gone, f"cleared, remove from _KNOWN: {gone}"


def test_a_wire_through_the_body_or_the_tip_is_not_this_kind():
    """Only the stretch between tip and body counts: a meet at the tip is
    ``wire_through_foreign_pin``'s, one inside the body box the body kinds'."""
    body = (9.0, 4.0, 11.0, 6.0)
    assert wtl.on_pin_line((10.0, 2.0), (10.0, 0.0), body)
    assert not wtl.on_pin_line((10.0, 0.0), (10.0, 0.0), body)
    assert not wtl.on_pin_line((10.0, 5.0), (10.0, 0.0), body)
    assert wtl.on_pin_line((10.0, 4.0), (10.0, 0.0), body)      # at the body edge


def test_hand_references_fire_only_on_the_placement_scaffolds():
    sheets = sorted(p for p in _HAND.glob("*/*.kicad_sch")
                    if p.stem in ("hand_wired", "good_placement")
                    and (p.parent / "spec.json").exists())
    assert len(sheets) >= 55
    hits = {f"{s.parent.name}/{s.stem}" for s in sheets
            if _hits(s, json.loads((s.parent / "spec.json").read_text()))}
    assert not [h for h in hits if h.endswith("/hand_wired")], sorted(hits)
    firing = {h.split("/")[0] for h in hits}
    assert firing <= _HAND_SCAFFOLDS, sorted(firing - _HAND_SCAFFOLDS)
