"""SR-1025 — the annotation de-stack must never leave a part's Value on its own
Reference while an outward ring is clear.

Mechanism (measured on bq25622_charger at its shipped combo, C3): every
first-ring side of the cap is a no-fly glyph except "above", which IS the
Reference's slot, and the canonical stack-below slot sits on the GND glyph. The
fallback ranking priced the self-stack THIRD (``ref_overlap`` only reaches
``tot_hits``), so the "above" side won on (body=0, fat=0); the R4/R5 de-stack
ladder then re-searched the four first-ring sides, tried stack-below, and fell
through to "keep" — while ring-2-right was fully clear (0 hits, 0 area) and only
ever consulted for a ≥0.5 mm² foreign-BODY overlap. The Value landed 0.300 mm
under the Reference (a 3.44 mm² ``annotation_over_annotation``).

This synthetic reproduces exactly that: a cap whose four sides and stack slot
are blocked by FOREIGN BODIES (the one obstacle kind the placer models
faithfully), with the outward rings clear. A ``destack=False`` control proves
the fixture genuinely forces the self-stack, so the assertion is not vacuous.
"""

from __future__ import annotations

import dataclasses
import math

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.geometry import bbox_overlap, body_world_bbox
from kicad_mcp.authoring.sch.text_layout import (
    PROP_CLEARANCE,
    PROP_SEPARATION,
    annotation_text_bbox,
)
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.ir import Geometry
from kicad_mcp.authoring.sch_gd.serialize import _annotation_overrides

# Subject cap C1 at (100, 100); Device:C body is ±2.032 × ±0.762 about ``at_mm``.
# Blockers are more Device:C bodies (each 4.06 × 1.52 mm):
#   C2 right  (107.5, 100): covers the ring-1 right slot (x 105.0..109.5), clears
#                          ring-2 right (x ≥ 110.1).
#   C3 left   ( 92.5, 100): covers the ring-1 left slot.
#   C4 below  (100, 102.0): covers the stack-below slot (Reference + 5.08 → y≈101.3).
#   C5 below  (100, 104.0): covers the ring-1 below slot AND the default Value slot.
# "Above" (100, 96.24) is the Reference's own slot — the self-stack candidate.
_SUBJECT = (100.0, 100.0)
_BLOCKERS = {"C2": (107.5, 100.0), "C3": (92.5, 100.0), "C4": (100.0, 102.0), "C5": (100.0, 104.0)}


def _build(blockers: dict[str, tuple[float, float]]):
    refs = ["C1", *sorted(blockers)]
    spec = {
        "parts": [
            {"ref": r, "value": "10uF", "symbol": "Device:C", "footprint": "0603"} for r in refs
        ],
        "nets": [{"name": "N1", "nodes": [[r, "1"] for r in refs]}],
    }
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, {})
    parts = {}
    for p in circuit.parts:
        at = _SUBJECT if p.ref == "C1" else blockers[p.ref]
        parts[p.ref] = dataclasses.replace(p, at_mm=at, rotation_deg=0.0)
    return parts, catalog


def _anchors(overrides, ref="C1"):
    (rx, ry, rj), (vx, vy, vj) = overrides[ref]
    return (rx, ry, rj), (vx, vy, vj)


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def test_control_the_fixture_forces_a_self_stack_without_the_destack():
    """Non-vacuity: with the de-stack ladder OFF the ranked fallback lands the
    Value on the Reference's slot — the exact bq C3 outcome. If this ever stops
    holding, the blockers no longer reach the fallback and the test below proves
    nothing."""
    parts, catalog = _build(_BLOCKERS)
    ov = _annotation_overrides(parts, catalog, Geometry(), [], destack=False)
    assert "C1" in ov, "C1's default anchors read as clear — the blockers are not blocking"
    r, v = _anchors(ov)
    assert _dist(r, v) < 1.0, (
        f"the fallback no longer self-stacks C1 (Reference {r}, Value {v}); "
        f"the fixture has stopped exercising SR-1025"
    )
    assert bbox_overlap(
        annotation_text_bbox("C1", r[:2], font_size_mm=1.27, justify=r[2]),
        annotation_text_bbox("10uF", v[:2], font_size_mm=1.27, justify=v[2]),
    )


def test_value_escapes_to_a_clear_outward_ring_instead_of_its_own_reference():
    """The fix: four sides + stack slot blocked, ring 2 clear ⇒ the Value takes
    a clear ring-2 slot — at least PROP_SEPARATION from the Reference, box-clear
    of it, and (the HARD-safety the ladder promises) clear of every foreign body.

    SR-2353: the ladder's first ring-2 slot in canonical order (right, x 110.112)
    is 0.58 mm from C2's body and 8.08 mm from C1's — it reads as C2's value,
    and by construction always will (C2 must cover ring-1 right). The field
    attribution pass therefore moves it to the nearest ring-2 slot that reads
    as C1's: ABOVE, one PROP_SEPARATION row over the Reference."""
    parts, catalog = _build(_BLOCKERS)
    ov = _annotation_overrides(parts, catalog, Geometry(), [], escape_rings=True)
    assert "C1" in ov
    r, v = _anchors(ov)
    assert _dist(r, v) >= PROP_SEPARATION - 1e-6, (
        f"Value {v} is {_dist(r, v):.3f} mm from Reference {r} "
        f"(< PROP_SEPARATION {PROP_SEPARATION}): the self-stack survived the ladder"
    )
    rbox = annotation_text_bbox("C1", r[:2], font_size_mm=1.27, justify=r[2])
    vbox = annotation_text_bbox("10uF", v[:2], font_size_mm=1.27, justify=v[2])
    assert not bbox_overlap(rbox, vbox)
    for ref in _BLOCKERS:
        fb = body_world_bbox(parts[ref], "Device:C", catalog)
        assert not bbox_overlap(vbox, fb), f"Value escaped ONTO {ref}'s body {fb}: {vbox}"
    # It reads as C1's: its glyph box is strictly nearer C1's body than any
    # blocker's (SR-2353).
    def _gap(a, b):
        dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
        dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
        return math.hypot(dx, dy)

    own = _gap(vbox, body_world_bbox(parts["C1"], "Device:C", catalog))
    for ref in _BLOCKERS:
        fb = body_world_bbox(parts[ref], "Device:C", catalog)
        assert own < _gap(vbox, fb), (
            f"Value {v} is {own:.3f} mm from C1 but {_gap(vbox, fb):.3f} mm from "
            f"{ref}: it reads as {ref}'s")
    # It is the nearest attributable outward ring: ABOVE (ring-2 right reads as
    # C2's), body top edge - PROP_CLEARANCE - one PROP_SEPARATION row, which is
    # also one PROP_SEPARATION over the Reference's first-ring slot.
    by0 = _SUBJECT[1] - 0.762
    assert v[0] == pytest.approx(_SUBJECT[0], abs=1e-6)
    assert v[1] == pytest.approx(by0 - PROP_CLEARANCE - PROP_SEPARATION, abs=1e-6)
    assert v[1] == pytest.approx(r[1] - PROP_SEPARATION, abs=1e-6)


def test_a_clear_first_ring_side_still_beats_the_outward_ring():
    """Ladder ORDER is preserved: the outward ring is the rung between
    stack-below and "keep", never a preference. Free the left side and the
    pre-SR-1025 first-ring behaviour holds byte-for-byte: ``pick`` hands the
    Reference the first clear side in canonical order (left), the Value the
    next (above) — both first-ring, neither stacked, no outward ring used."""
    blockers = {k: v for k, v in _BLOCKERS.items() if k != "C3"}
    parts, catalog = _build(blockers)
    ov = _annotation_overrides(parts, catalog, Geometry(), [], escape_rings=True)
    assert "C1" in ov
    r, v = _anchors(ov)
    bx0, by0 = _SUBJECT[0] - 2.032, _SUBJECT[1] - 0.762
    assert r[:2] == pytest.approx((bx0 - PROP_CLEARANCE, _SUBJECT[1]), abs=1e-6), (
        f"Reference {r} should take the clear first-ring LEFT slot"
    )
    assert v[:2] == pytest.approx((_SUBJECT[0], by0 - PROP_CLEARANCE), abs=1e-6), (
        f"Value {v} should take the first-ring ABOVE slot, not an outward ring"
    )
    assert _dist(r, v) >= PROP_SEPARATION
    assert not bbox_overlap(
        annotation_text_bbox("C1", r[:2], font_size_mm=1.27, justify=r[2]),
        annotation_text_bbox("10uF", v[:2], font_size_mm=1.27, justify=v[2]),
    )


def test_the_rung_is_ship_frame_only_and_off_by_default():
    """``escape_rings`` defaults OFF so the three internal score-gated emits that
    run the ladder with the de-stack ON stay byte-for-byte (measured: with the
    rung visible to them lmr33630 re-sat its GND glyph onto U1's body,
    wire_through_own_power_body 0 -> 1). A default call therefore yields the
    pre-SR-1025 outcome — the harmless self-stack."""
    parts, catalog = _build(_BLOCKERS)
    ov = _annotation_overrides(parts, catalog, Geometry(), [])
    r, v = _anchors(ov)
    assert _dist(r, v) < 1.0, (
        f"the outward-ring rung fired on a DEFAULT call (Reference {r}, Value {v}); "
        f"it must be opt-in — the placement-time gates would see it"
    )
