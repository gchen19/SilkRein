"""The placed-board DRC triage splits short/clearance violations into
PLACEMENT-actionable (a component mis-seated — the GOODHART class the no-gold gallery
must surface) vs intra-IC FOOTPRINT (adjacent pads on a synthetic land pattern). It's
the guardrail behind the input-cap clearance guard: a clustering lever that seats a
cap on a pad must not hide behind the short-blind routing metric."""
from kicad_mcp.authoring.pcb.drc_triage import (
    triage_placement_drc, describe_violation, _is_intra_ic_footprint)


def _viol(vtype, *descs):
    return {"type": vtype, "items": [{"description": d} for d in descs]}


def test_cap_on_exposed_pad_is_placement_actionable():
    """C1 shorting U1's exposed pad — two distinct components → placement bug."""
    v = _viol("clearance",
              "Pad 1 [VIN] of C1 on F.Cu", "Pad 41 [<no net>] of U1 on F.Cu")
    placement, footprint = triage_placement_drc({"violations": [v]})
    assert placement == [v] and footprint == []


def test_cap_to_cap_short_is_placement_actionable():
    v = _viol("shorting_items",
              "Pad 1 [BP3] of C7 on F.Cu", "Pad 2 [GND] of C2 on F.Cu")
    placement, footprint = triage_placement_drc({"violations": [v]})
    assert placement == [v] and not footprint


def test_intra_ic_adjacent_pads_are_footprint_only():
    """U1.12 ↔ U1.13 — both pads of the SAME IC → synthetic footprint, not placement."""
    v = _viol("shorting_items",
              "Pad 12 [SW] of U1 on F.Cu", "Pad 13 [GND] of U1 on F.Cu")
    placement, footprint = triage_placement_drc({"violations": [v]})
    assert footprint == [v] and placement == []


def test_via_on_passive_pad_is_placement_actionable():
    """A GND via landing on a cap pad names only one component (the via has no ref),
    so it is NOT an intra-IC pad pair — flag it (a stitch via the cap dragged)."""
    v = _viol("shorting_items",
              "Via [GND] on F.Cu - B.Cu", "Pad 1 [BP3] of C7 on F.Cu")
    placement, footprint = triage_placement_drc({"violations": [v]})
    assert placement == [v] and not footprint


def test_unrelated_types_ignored():
    v = _viol("silk_over_copper", "Text 'C1'", "Pad 1 of C1")
    placement, footprint = triage_placement_drc({"violations": [v]})
    assert not placement and not footprint


def test_empty_and_missing_report():
    assert triage_placement_drc(None) == ([], [])
    assert triage_placement_drc({}) == ([], [])


def test_describe_is_one_line():
    v = _viol("clearance", "Pad 1 of C1", "Pad 41 of U1")
    s = describe_violation(v)
    assert s.startswith("clearance:") and "C1" in s and "U1" in s and "\n" not in s


def test_single_ic_pad_alone_not_footprint():
    """A lone IC pad (the other item nameless) is not a 2-pad intra-IC pair → flag."""
    assert not _is_intra_ic_footprint(
        [{"description": "Via [GND] on F.Cu - B.Cu"},
         {"description": "Pad 41 of U1 on F.Cu"}])
