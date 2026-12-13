"""SR-2094 — ``boxed_by`` said ``other_parts`` ("move a part") when what boxed a
fine-pitch pad was its OWN part's neighbouring pins and the tracks already laid
on them.

``_static_verdict`` returned ``own_footprint_pins`` only when every static
blocker was a same-footprint *pad*; a pre-existing track was never
``same_footprint``, so on any partly routed board — the cooperative finish's
input — a sibling pin's escape made the verdict ``other_parts``. On SR-2072's
four routed rp2040_min boards that was 11 of 11 placement-bound verdicts, 10 of
which named no pad of any other part.

The board here is synthetic and hermetic: three 0.4 mm-pitch pins of U1, the
middle one stuck, each neighbour with a pre-existing escape; R1 is another
part. The KRT text is in v0.22.1's format (see test_diagnose_located_2041).
"""
from __future__ import annotations

from kicad_mcp.autorouter import routability_summary as rs
from kicad_mcp.autorouter.routability_locate import BoardGeometry


def _pad(ref, num, net, x, y):
    return {"ref": ref, "pad": num, "net": net, "pos": (x, y),
            "layers": ["F.Cu", "F.Paste", "F.Mask"],
            "half": (0.1, 0.4), "rot": 0.0}     # a 0.2 x 0.8 mm QFN-style pad


def _trk(net, a, b, origin="pre_existing"):
    return {"net": net, "layer": "F.Cu", "a": a, "b": b, "width": 0.2, "origin": origin}


_PADS = [
    _pad("U1", "1", "A", 0.0, 0.0),
    _pad("U1", "2", "STUCK", 0.4, 0.0),
    _pad("U1", "3", "B", 0.8, 0.0),
    _pad("R1", "1", "C", 3.0, -2.0),
    _pad("R1", "2", "STUCK", 6.0, 0.0),
]
# A: a straight escape off U1.1. B: a two-segment escape off U1.3 whose SECOND
# segment — the one that does not touch the pad — passes nearest the stuck
# cell, so only tracing the chain shows whose it is. C: R1's own track,
# nothing to do with U1.
_TRACKS = [
    _trk("A", (0.0, 0.0), (0.0, -1.0)),
    _trk("B", (0.8, 0.0), (1.0, -0.2)),
    _trk("B", (1.0, -0.2), (0.3, -0.3)),
    _trk("C", (3.0, -2.0), (0.4, -0.45)),
]


def _geom(tracks=_TRACKS):
    return BoardGeometry(_PADS, tracks, [], ["F.Cu", "B.Cu"], has_probe_output=False)


def _block(static_tracks: str, extra_pads: str = "") -> str:
    # Cell (4, 0) on the 0.1 mm grid is U1.2 at (0.4, 0).
    return f"""\
[3/3] Routing STUCK (id=2)
forward stuck (12 < 5000), backward=5000
  forward cell (4, 0, layer=0): ok, 7/8 neighbors blocked
    Blocking obstacles: A(1 pad), B(1 pad)
No route found after 5012 iterations (both directions)
  FAILED: Could not find route (0.05s)
  Static blockers: pads: A (U1){extra_pads}; pre-existing tracks: {static_tracks}
  ROUTE FAILED - no rippable blockers found
  Hint: search exhausted after only 5012 iterations with no rippable blockers - the \
start/target pads are boxed in by static obstacles (neighboring pads + clearance), \
not by congestion.
"""


def _failed(block: str, *, committed=None, tracks=_TRACKS) -> dict:
    summary = {"failed_single": ["STUCK"], "failed_multipoint": [],
               "blockers": [{"net": "STUCK", "stage": "preexisting",
                             "blocked_by": [{"net": n, "preexisting": True}
                                            for n in committed or []]}]}
    (f,) = rs._merge_failures(summary, {"STUCK": block}, geom=_geom(tracks),
                              grid_step=0.1, layers=["F.Cu", "B.Cu"])
    return f.to_dict()


def test_a_pin_hemmed_by_its_own_siblings_escapes_is_not_other_parts():
    """RED before SR-2094: U1.2 is boxed by U1.1 / U1.3 and the escapes already
    on them — no other part is named, yet the verdict said ``other_parts``."""
    f = _failed(_block("A, B"))
    assert f["placement_bound"] is True            # the SR-2041 decision stands
    assert f["boxed_by"] == "own_footprint_pins", f["placement_bound_reason"]
    tracks = {o["net"]: o for o in f["blocking_objects"] if o["kind"] == "track"}
    assert tracks["A"]["same_footprint"] and tracks["A"]["of_pin"] == {"ref": "U1", "pad": "1"}
    # B's located segment is the one that does NOT touch U1.3: traced, not guessed.
    assert tracks["B"]["segment_mm"] == [[1.0, -0.2], [0.3, -0.3]]
    assert tracks["B"]["of_pin"] == {"ref": "U1", "pad": "3"}
    assert "escape" in f["placement_bound_reason"]
    assert "pin-pitch" in f["placement_bound_reason"]


def test_foreign_copper_with_no_other_part_is_pre_existing_copper():
    """A pre-existing track that reaches no pin of the stuck part is copper to
    re-route, not a part to move."""
    f = _failed(_block("A, B, C"))
    assert f["placement_bound"] is True
    assert f["boxed_by"] == "pre_existing_copper", f["placement_bound_reason"]
    c = next(o for o in f["blocking_objects"] if o["net"] == "C")
    assert c["same_footprint"] is False and "of_pin" not in c
    assert "C" in f["placement_bound_reason"]


def test_another_parts_pad_still_says_other_parts():
    """The case the value exists for is unchanged: R1's pad is named."""
    f = _failed(_block("A, B", extra_pads=", C (R1)"))
    assert f["boxed_by"] == "other_parts"
    assert f["placement_bound"] is True


def test_a_far_committed_candidate_does_not_outvote_the_named_blockers():
    """KRT's committed-copper list is candidates; C is only there. On SR-2072's
    boards it was a dangling via at 9.9 mm, a rail trunk at 4.0 mm."""
    f = _failed(_block("A, B"), committed=["C"])
    assert any(o["net"] == "C" and o["evidence"] == "committed_copper"
               for o in f["blocking_objects"])
    assert f["boxed_by"] == "own_footprint_pins"
    # ...but with nothing NAMED, the candidates are all there is to go on.
    assert rs._verdict("placement", [
        {"kind": "track", "net": "C", "origin": "pre_existing",
         "evidence": "committed_copper", "same_footprint": False},
    ])[:3] == ("placement", True, "pre_existing_copper")


def test_an_untraced_escape_is_not_claimed_for_the_part():
    """Break B's chain (the segment touching U1.3 is gone): its far segment
    no longer reaches a pin of U1, so it is not counted as U1's."""
    f = _failed(_block("A, B"), tracks=[t for t in _TRACKS if t["b"] != (1.0, -0.2)])
    b = next(o for o in f["blocking_objects"] if o["net"] == "B" and o["kind"] == "track")
    assert b["same_footprint"] is False
    assert f["boxed_by"] == "pre_existing_copper"
