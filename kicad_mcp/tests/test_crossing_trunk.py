"""Fast unit tests for the L3 crossing-trunk detector ``pierced_trunk_nets`` — the
pure-geometry half of the wire-trunk → net-label conversion actor (glue, the genuine
last geometry pass). No fixture build, so NOT slow-marked.

The actor itself (glue block, gated on the faithful inter_net_wire_crossing count +
netlist-safety + tier-no-rise) is exercised by the corpus floor / netlist-equivalence
suites; here we lock the detector's contract: a net whose segments make >= K interior
crossings against foreign-net segments is a pierced trunk."""
from __future__ import annotations

from kicad_mcp.authoring.sch_gd.ir import Geometry, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_cleanup import pierced_trunk_nets


def _g(*segs: WireSeg) -> Geometry:
    return Geometry(wires=list(segs))


def test_vertical_trunk_pierced_by_two_horizontals_is_flagged():
    # Trunk T runs vertically; A and B cross it. T makes 2 crossings; A,B make 1 each.
    g = _g(
        WireSeg((5.0, 0.0), (5.0, 10.0), "T"),
        WireSeg((0.0, 3.0), (10.0, 3.0), "A"),
        WireSeg((0.0, 7.0), (10.0, 7.0), "B"),
    )
    p = pierced_trunk_nets(g, eligible={"T", "A", "B"}, min_crossings=2)
    assert p == {"T": 2}                       # only T clears K=2


def test_min_crossings_threshold_excludes_single_crossing():
    g = _g(
        WireSeg((5.0, 0.0), (5.0, 10.0), "T"),
        WireSeg((0.0, 3.0), (10.0, 3.0), "A"),  # one crossing only
    )
    assert pierced_trunk_nets(g, eligible={"T", "A"}, min_crossings=2) == {}
    assert pierced_trunk_nets(g, eligible={"T", "A"}, min_crossings=1) == {"T": 1, "A": 1}


def test_eligibility_restricts_candidates():
    g = _g(
        WireSeg((5.0, 0.0), (5.0, 10.0), "T"),
        WireSeg((0.0, 3.0), (10.0, 3.0), "A"),
        WireSeg((0.0, 7.0), (10.0, 7.0), "B"),
    )
    # T not eligible → never reported even though it is the pierced trunk.
    assert pierced_trunk_nets(g, eligible={"A", "B"}, min_crossings=2) == {}


def test_shared_endpoint_is_not_a_crossing():
    # Two wires meeting end-to-end (a corner) is a junction, not a crossing.
    g = _g(
        WireSeg((5.0, 0.0), (5.0, 5.0), "T"),
        WireSeg((5.0, 5.0), (10.0, 5.0), "A"),
    )
    assert pierced_trunk_nets(g, eligible={"T", "A"}, min_crossings=1) == {}
