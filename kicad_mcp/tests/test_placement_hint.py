"""Phase 4c-text-1 R22 — placement_hint regex parser + force-directed wiring.

Tests the closed-loop text → layout pipeline:

* ``_parse_placement_hint`` extracts ``PlacementConstraint``s from a small
  grammar (near, within, top/bottom edge, avoid left/right side,
  adjacent to).
* ``_place_parts`` honors soft constraints as extra force-directed edges
  and hard constraints as post-K11/K13/K15 clamps. Hard placement_hint
  cues override role placement and the K-series staged passes — Decision
  #6 conflict policy.
* The parser runs on BOTH ``placement_hint`` (full weight) and
  ``purpose`` (half weight) per Decision #6 — agents get an explicit
  channel for precision and natural prose as fallback.
* ``placement_hint`` round-trips as ``(property "MCP_PlacementHint" …)``;
  the field is stripped from BOM via the ``MCP_*`` prefix convention
  (Decision #5).
* ``parse_spec`` enforces the soft cap on prose fields (warn > 200 chars,
  reject > 500 chars) on both ``purpose`` and ``placement_hint``
  (Decision #1).
* The R21 net-purpose ``(text …)`` block emits ``(hide yes)`` by default;
  ``NetSpec.show_purpose=True`` drops the clause (Decision #4).
"""
from __future__ import annotations

import warnings
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project, parse_spec
from kicad_mcp.authoring.pcb_writer import (
    PartSpec,
    PURPOSE_TEXT_HARD_LIMIT, PURPOSE_TEXT_SOFT_LIMIT,
)
from kicad_mcp.authoring.sch_extractor import extract_spec
from kicad_mcp.authoring.sch.placement_hint import (
    parse_placement_hint as _parse_placement_hint,
)
from kicad_mcp.authoring.sch.symbol_catalog import (
    SymbolCatalog as _SymbolCatalog,
)
from kicad_mcp.authoring.sch_writer import _place_parts


# --- 1. Pure-function parser tests ------------------------------------------


def test_parser_extracts_each_documented_pattern():
    """All 7 patterns from the strategy-doc grammar table fire correctly."""
    refs = {"U7", "U3", "C5"}
    pads = {"U7": {"1", "2", "3", "4", "5"},
            "U3": {"1", "2", "3"},
            "C5": {"1", "2"}}

    def kinds(text: str) -> list[str]:
        return [c.kind for c in _parse_placement_hint(text, refs, pads)]

    assert kinds("near U7") == ["near"]
    assert kinds("within 2 mm of U3") == ["within"]
    assert kinds("within 2 mm of U3 pad 1") == ["within"]
    assert kinds("top edge") == ["top_edge"]
    assert kinds("bottom edge") == ["bottom_edge"]
    assert kinds("avoid right side") == ["avoid_right"]
    assert kinds("avoid left side") == ["avoid_left"]
    assert kinds("adjacent to U7") == ["adjacent_to"]
    assert kinds("adjacent to U7 pad 5") == ["adjacent_to"]


def test_parser_drops_unknown_refs_and_pads():
    """A cue referencing a ref not in the universe (typo, stale spec) is
    silently dropped — better to miss a hint than misplace a part."""
    refs = {"U7"}
    pads = {"U7": {"1", "2"}}
    assert _parse_placement_hint("near U99", refs, pads) == []
    # Pad 99 doesn't exist on U7 → drop.
    assert _parse_placement_hint(
        "adjacent to U7 pad 99", refs, pads) == []
    # Pad 1 exists → keep.
    cs = _parse_placement_hint(
        "adjacent to U7 pad 1", refs, pads)
    assert len(cs) == 1
    assert cs[0].pad_num == "1"


def test_parser_weight_scale_halves_soft_cues():
    """Decision #6 parser-on-both: ``purpose`` invocation passes
    ``weight_scale=0.5``; soft-constraint weights drop accordingly. Hard
    constraints aren't touched (they're applied as clamps, not as forces).
    """
    refs = {"U7"}
    pads = {"U7": set()}
    full = _parse_placement_hint("near U7", refs, pads, weight_scale=1.0)
    half = _parse_placement_hint("near U7", refs, pads, weight_scale=0.5)
    assert full[0].weight == 0.8
    assert half[0].weight == pytest.approx(0.4)


def test_parser_handles_multiple_cues_in_one_string():
    """Realistic agent prose mixes cues — parser should extract all."""
    refs = {"U7", "U3"}
    pads = {"U7": {"5"}, "U3": {"1"}}
    cs = _parse_placement_hint(
        "this part is adjacent to U7 pad 5 and near U3", refs, pads,
    )
    kinds = sorted(c.kind for c in cs)
    assert kinds == ["adjacent_to", "near"]


# --- 2. Placer integration tests --------------------------------------------


def _catalog() -> _SymbolCatalog:
    """Fresh _SymbolCatalog for placer tests. Stock library lookup hits
    the system KiCad install — Device:R / Connector_Generic:* are baseline
    primitives that always resolve."""
    return _SymbolCatalog()


def _4part_canary(*, r1_hint: str = None, r1_purpose: str = None) -> tuple[
    list[PartSpec], list, _SymbolCatalog,
]:
    """Minimal fixture: R1 (the cue subject) + U7 (anchor IC) + 2 spacer
    refs to keep the placer engaged. No nets — placer's only forces are
    repulsive + the hint-derived edges. Lets us isolate hint behavior
    from net-graph attraction."""
    parts = [
        PartSpec(ref="R1", value="10k", footprint="0603",
                 placement_hint=r1_hint, purpose=r1_purpose),
        PartSpec(ref="U7", value="MCU", footprint="SOIC-8"),
        PartSpec(ref="C1", value="100n", footprint="0603"),
        PartSpec(ref="C2", value="10u", footprint="0603"),
    ]
    return parts, [], _catalog()


def test_near_pulls_part_toward_target():
    """``near U7`` on R1 produces an attractive edge in the FR pass.
    With a 4-part fixture and no competing net edges, R1 settles within
    ~20 mm of U7 (force-directed equilibrium of a 0.8-weight edge against
    repulsive forces from 3 other parts)."""
    parts, nets, cat = _4part_canary(r1_hint="near U7")
    placed = _place_parts(parts, nets, cat)
    r1 = placed["R1"].at_mm
    u7 = placed["U7"].at_mm
    dist = ((r1[0] - u7[0]) ** 2 + (r1[1] - u7[1]) ** 2) ** 0.5
    # Baseline (no hint): the placer seeds R1 and U7 in the same column,
    # then FR pushes them ~25 mm apart with no attractive edge. The hint
    # should bring them measurably closer.
    parts_baseline, _, cat_baseline = _4part_canary()
    placed_baseline = _place_parts(parts_baseline, [], cat_baseline)
    r1b, u7b = placed_baseline["R1"].at_mm, placed_baseline["U7"].at_mm
    dist_baseline = (
        (r1b[0] - u7b[0]) ** 2 + (r1b[1] - u7b[1]) ** 2
    ) ** 0.5
    assert dist < dist_baseline, (
        f"near hint should pull R1 toward U7: hinted={dist:.1f} mm, "
        f"baseline={dist_baseline:.1f} mm"
    )


def test_top_edge_clamps_y_to_top_band():
    """``top edge`` is a hard constraint — y lands in the top 10 % of
    the active sheet (≤25 parts → A4 landscape, sheet_origin=(15,15),
    sheet_size=(270,180)).  Top 10 % band = y ∈ [15, 33] mm."""
    parts, _, cat = _4part_canary(r1_hint="top edge")
    placed = _place_parts(parts, [], cat)
    y = placed["R1"].at_mm[1]
    # Sheet origin y=15, top 10 % → y ≤ 15 + 18 = 33 (with grid snap).
    assert 14.0 <= y <= 34.0, (
        f"R1 should land in top 10 % band [15..33] mm; got y={y:.2f}"
    )


def test_bottom_edge_clamps_y_to_bottom_band():
    """Symmetric to top_edge but for the bottom band (y ≥ ~180 mm on A4)."""
    parts, _, cat = _4part_canary(r1_hint="bottom edge")
    placed = _place_parts(parts, [], cat)
    y = placed["R1"].at_mm[1]
    # Sheet origin y=15, sheet_size y=180; bottom 10 % → y ≥ 15 + 162 = 177.
    assert 176.0 <= y <= 196.0, (
        f"R1 should land in bottom 10 % band [177..195] mm; got y={y:.2f}"
    )


def test_avoid_right_keeps_part_out_of_right_third():
    """``avoid right side`` clamps x out of the right 30 % of the sheet.
    Forbidden region: x > sheet_origin[0] + sheet_size[0] * 0.7.
    With A4 landscape (origin=15, size=270) → forbidden x > 204 mm."""
    parts, _, cat = _4part_canary(r1_hint="avoid right side")
    placed = _place_parts(parts, [], cat)
    x = placed["R1"].at_mm[0]
    assert x <= 205.0, (
        f"R1 should stay out of right 30 % band (x ≤ 204); got x={x:.2f}"
    )


def test_avoid_left_keeps_part_out_of_left_third():
    parts, _, cat = _4part_canary(r1_hint="avoid left side")
    placed = _place_parts(parts, [], cat)
    x = placed["R1"].at_mm[0]
    # Forbidden region: x < 15 + 270 * 0.3 = 96 mm.
    assert x >= 95.0, (
        f"R1 should stay out of left 30 % band (x ≥ 96); got x={x:.2f}"
    )


def test_within_pad_anchors_to_target_pad_world_coord():
    """``within 2 mm of U3 pad 1`` is the hard anchor form (pad-aware).
    R1 snaps to U3 pad 1 + 2 mm along the pad's outward direction."""
    parts = [
        PartSpec(ref="R1", value="10k", footprint="0603",
                 placement_hint="within 2 mm of U3 pad 1"),
        # U3 pinned so we can predict pad 1's world coord deterministically.
        PartSpec(ref="U3", value="MCU", footprint="SOIC-8",
                 at_mm=(150.0, 100.0)),
        PartSpec(ref="C1", value="100n", footprint="0603"),
    ]
    cat = _catalog()
    placed = _place_parts(
        parts, [], cat,
        pinned_positions={"U3": ((150.0, 100.0), 0.0)},
    )
    r1 = placed["R1"].at_mm
    # Compute expected: pad 1's world coord on a pinned U3 + 2 mm along
    # outward direction. Use the same helpers the placer uses.
    from kicad_mcp.authoring.sch.geometry import (
        pin_outward_unit as _pin_outward_unit,
        pin_world_position as _pin_world_position,
    )
    u3 = parts[1]
    pad_x, pad_y = _pin_world_position(u3, "1", cat)
    ux, uy = _pin_outward_unit(u3, "1", cat)
    expected = (pad_x + ux * 2.0, pad_y + uy * 2.0)
    # Grid snap (2.54 mm) introduces ≤2.54/2 ≈ 1.3 mm of slop; allow 3 mm.
    assert abs(r1[0] - expected[0]) <= 3.0
    assert abs(r1[1] - expected[1]) <= 3.0


def test_adjacent_to_pad_lands_within_2mm_of_pad():
    """``adjacent to U7 pad 5`` lands within ±2 mm of U7 pad 5 (offset
    along pad outward)."""
    parts = [
        PartSpec(ref="R1", value="10k", footprint="0603",
                 placement_hint="adjacent to U7 pad 5"),
        PartSpec(ref="U7", value="MCU", footprint="SOIC-8",
                 at_mm=(150.0, 100.0)),
        PartSpec(ref="C1", value="100n", footprint="0603"),
    ]
    cat = _catalog()
    placed = _place_parts(
        parts, [], cat,
        pinned_positions={"U7": ((150.0, 100.0), 0.0)},
    )
    r1 = placed["R1"].at_mm
    from kicad_mcp.authoring.sch.geometry import (
        pin_world_position as _pin_world_position,
    )
    pad_x, pad_y = _pin_world_position(parts[1], "5", cat)
    dist = ((r1[0] - pad_x) ** 2 + (r1[1] - pad_y) ** 2) ** 0.5
    # Grid snap + 2 mm offset → expect dist ≤ ~5 mm.
    assert dist <= 5.0, (
        f"R1 should sit within 5 mm of U7 pad 5; got dist={dist:.2f} mm"
    )


def test_purpose_string_extracts_cue_at_half_weight():
    """Decision #6 parser-on-both: a ``purpose`` string with embedded
    cues still steers placement, just at half weight. The 4-part canary
    is sparse enough that even a 0.4-weight edge measurably pulls R1
    toward U7."""
    parts, nets, cat = _4part_canary(
        r1_purpose="decoupling near U7 to keep loop area small",
    )
    placed = _place_parts(parts, nets, cat)
    r1, u7 = placed["R1"].at_mm, placed["U7"].at_mm
    dist = ((r1[0] - u7[0]) ** 2 + (r1[1] - u7[1]) ** 2) ** 0.5

    parts_baseline, _, cat_baseline = _4part_canary()
    placed_baseline = _place_parts(parts_baseline, [], cat_baseline)
    r1b, u7b = placed_baseline["R1"].at_mm, placed_baseline["U7"].at_mm
    dist_baseline = (
        (r1b[0] - u7b[0]) ** 2 + (r1b[1] - u7b[1]) ** 2
    ) ** 0.5
    assert dist < dist_baseline, (
        f"purpose-derived cue (half weight) should still pull R1 toward "
        f"U7: hinted={dist:.1f} mm, baseline={dist_baseline:.1f} mm"
    )


# --- 3. Spec-validation tests -----------------------------------------------


def test_cap_violation_rejects_overlong_placement_hint():
    """Decision #1: > 500 chars on placement_hint raises ValueError."""
    spec = {
        "parts": [{
            "ref": "R1", "value": "10k", "footprint": "0603",
            "placement_hint": "x" * 600,
        }],
        "nets": [],
    }
    with pytest.raises(ValueError, match="placement_hint.*hard limit"):
        parse_spec(spec)


def test_cap_violation_warns_on_long_placement_hint():
    """Decision #1: > 200 chars on placement_hint warns but parses."""
    spec = {
        "parts": [{
            "ref": "R1", "value": "10k", "footprint": "0603",
            "placement_hint": "x" * 250,
        }],
        "nets": [],
    }
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        circuit = parse_spec(spec)
    assert len(circuit.parts) == 1
    assert any(
        "placement_hint" in str(w.message) and "soft limit" in str(w.message)
        for w in caught
    )


def test_cap_violation_also_applies_to_purpose():
    """Decision #1 applies to BOTH purpose and placement_hint, same
    limits.  Sanity check that purpose isn't silently exempt."""
    spec = {
        "parts": [{
            "ref": "R1", "value": "10k", "footprint": "0603",
            "purpose": "x" * 600,
        }],
        "nets": [],
    }
    with pytest.raises(ValueError, match="purpose.*hard limit"):
        parse_spec(spec)


def test_short_text_passes_silently():
    """Sanity check: 100-char strings stay below the soft limit."""
    spec = {
        "parts": [{
            "ref": "R1", "value": "10k", "footprint": "0603",
            "purpose": "x" * 100, "placement_hint": "near U2",
        }, {
            "ref": "U2", "value": "MCU", "footprint": "SOIC-8",
        }],
        "nets": [],
    }
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        parse_spec(spec)
    assert not any(
        "soft limit" in str(w.message) for w in caught
    )


def test_cap_constants_match_decision_1():
    """Catch accidental drift of the soft/hard limits from Decision #1."""
    assert PURPOSE_TEXT_SOFT_LIMIT == 200
    assert PURPOSE_TEXT_HARD_LIMIT == 500


# --- 4. Round-trip tests ----------------------------------------------------


_ROUND_TRIP_SPEC = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603",
         "at_mm": [100, 50],
         "placement_hint": "near U7"},
        {"ref": "U7", "value": "MCU", "footprint": "SOIC-8",
         "at_mm": [120, 60]},
    ],
    "nets": [
        {"name": "VDD", "nodes": [["R1", "1"], ["U7", "1"]]},
        {"name": "GND", "nodes": [["R1", "2"], ["U7", "8"]]},
    ],
}


def test_placement_hint_round_trips_through_emit_extract(tmp_path: Path):
    """``placement_hint`` survives a full build → extract cycle as
    ``MCP_PlacementHint`` property, verbatim text."""
    build_project(_ROUND_TRIP_SPEC, tmp_path, project_name="ph_round_trip")
    sch = (tmp_path / "ph_round_trip.kicad_sch").read_text()
    assert '(property "MCP_PlacementHint" "near U7"' in sch
    extracted = extract_spec(tmp_path / "ph_round_trip.kicad_sch")
    by_ref = {p["ref"]: p for p in extracted["parts"]}
    assert by_ref["R1"]["placement_hint"] == "near U7"
    # U7 has no hint → no key emitted.
    assert "placement_hint" not in by_ref["U7"]


def test_placement_hint_property_is_hidden(tmp_path: Path):
    """Decision #4 + #5: MCP_PlacementHint emits ``(hide yes)`` so it
    doesn't clutter the rendered schematic."""
    build_project(_ROUND_TRIP_SPEC, tmp_path, project_name="ph_hidden")
    sch = (tmp_path / "ph_hidden.kicad_sch").read_text()
    # Find the MCP_PlacementHint property block and confirm (hide yes)
    # appears within its (effects …) clause.
    marker = '(property "MCP_PlacementHint" "near U7"'
    assert marker in sch
    block_start = sch.index(marker)
    # Walk forward to the closing of this property's effects.
    block = sch[block_start:block_start + 400]
    assert "(hide yes)" in block, (
        f"MCP_PlacementHint should be hidden; saw block:\n{block}"
    )


# --- 5. Net-purpose hide round-trip (Decision #4) ---------------------------


_PURPOSE_HIDE_SPEC = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603",
         "at_mm": [100, 50]},
        {"ref": "R2", "value": "10k", "footprint": "0603",
         "at_mm": [100, 70]},
    ],
    "nets": [
        {"name": "NRST", "nodes": [["R1", "1"], ["R2", "1"]],
         "purpose": "MCU reset, active-low"},
        {"name": "GND", "nodes": [["R1", "2"], ["R2", "2"]]},
    ],
}


def test_net_purpose_emits_hide_yes_by_default(tmp_path: Path):
    """Decision #4: net purpose is hidden by default. SR-1102/SR-1411: the carrier
    that ACHIEVES that is a symbol property — ``(hide yes)`` on the free text
    this used to emit was ignored by KiCad, so no text is emitted at all."""
    build_project(_PURPOSE_HIDE_SPEC, tmp_path, project_name="purpose_hidden")
    sch = (tmp_path / "purpose_hidden.kicad_sch").read_text()
    assert '(text "Purpose:' not in sch
    idx = sch.index('(property "MCP_NetPurpose:NRST" "MCU reset')
    block = sch[idx:idx + 300]
    assert "(hide yes)" in block, (
        f"NRST purpose property should be hidden; saw block:\n{block}"
    )


# --- 6. Conflict-priority sanity (Decision #6) ------------------------------


def test_hard_hint_overrides_role_placement():
    """A part with role: decoupling (K11 normally snaps it next to its
    consumer IC) AND placement_hint: ``top edge`` lands at the top edge —
    explicit author intent wins per the conflict policy."""
    parts = [
        PartSpec(ref="C1", value="100n", footprint="0603",
                 role="decoupling",
                 placement_hint="top edge"),
        PartSpec(ref="U1", value="MCU", footprint="SOIC-8",
                 role="mcu",
                 at_mm=(150.0, 100.0)),
    ]
    cat = _catalog()
    placed = _place_parts(
        parts, [], cat,
        pinned_positions={"U1": ((150.0, 100.0), 0.0)},
    )
    c1_y = placed["C1"].at_mm[1]
    # Top band should win over K11 (which would have placed C1 next to U1
    # at y≈100).  Top 10 % of A4 landscape ≈ y ≤ 33.
    assert c1_y <= 34.0, (
        f"placement_hint 'top edge' should override K11 decoupler "
        f"snap; got C1 at y={c1_y:.1f}"
    )
