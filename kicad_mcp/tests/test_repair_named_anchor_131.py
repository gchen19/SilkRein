"""#131 — the stray-pin repair joins strays to the net's NAME, not to an island.

Group C of #96 (hosted CI, KiCad 10.0.9) was not KiCad drift. The SR-319 fixture
(``test_pwr_flag_completeness_319``) emitted the same open on 10.0.0 and 10.0.9 —
kicad-cli's netlist of one sheet is identical on both: ``+3V3 = [FB1.1]`` and
``Net-(U1-VOUT) = [C2.1, U1.5]``. SR-3656 made that split refuse the build.

How it was drawn: ``ferrite_bead_pi`` hung C2 off FB1.1 (wired) and put the +3V3
glyph on FB1.1; the decap eviction then moved C2 23 mm away, leaving the motif's
leg behind; ``_repair_floating_pins`` skipped FB1.1 (connected by name), found U1.5
and C2.1 floating, and wired them to EACH OTHER. A name joins only what touches it,
so that pair was an island with KiCad's auto-name.

The fixes, guarded here without kicad-cli:

* the π's caps are held out of the decap spread/eviction, like every other motif
  that seats its caps (``glue_stages_place``);
* the repair anchors on a component that carries the net's name whenever the old
  rule would anchor on one that does not (``repair_route.pick_anchor``);
* with +3V3 whole, U1.VOUT drives its glyph, so a drawn net with a power_out pin
  counts as driven and gets no PWR_FLAG (``glue_stages_labels``) — the SR-319
  ERC assertions guard that one (two power outputs are ``pin_to_pin``).
"""
from __future__ import annotations

import copy

from silkroute.schematic.authoring.sch_gd.layer1_geometry import repair_route
from silkroute.schematic.authoring.sch_gd.verification.emit_cache import cached_run_once
from silkroute.schematic.authoring.sch_gd.verification.netlist import (
    compare,
    emitted_netlist_inprocess,
    spec_netlist,
)

from tests.test_pwr_flag_completeness_319 import _SPEC


def test_the_sr319_fixture_draws_one_3v3_net():
    """The in-process netlist (no kicad-cli) of the default build is the spec's."""
    spec = copy.deepcopy(_SPEC)
    run = cached_run_once(spec, {})
    ok, diff = compare(emitted_netlist_inprocess(run, spec), spec_netlist(spec))
    assert ok, diff


def test_the_pi_caps_stay_on_the_bead_pins():
    """C2 / C3 hang off FB1's two pins, where ferrite_bead_pi seated them."""
    from silkroute.schematic.authoring.sch.geometry import pin_world_position
    run = cached_run_once(copy.deepcopy(_SPEC), {})
    parts = {p.ref: p for p in run.parts} if isinstance(run.parts, list) else run.parts
    cat = run.catalog
    fb = {pad: pin_world_position(parts["FB1"], pad, cat) for pad in ("1", "2")}
    for cap, bead_pad in (("C2", "1"), ("C3", "2")):
        assert abs(parts[cap].at_mm[0] - fb[bead_pad][0]) < 0.01, (
            f"{cap} left the column of FB1.{bead_pad}: {parts[cap].at_mm} vs {fb[bead_pad]}")


# --- pick_anchor ----------------------------------------------------------------

def test_no_name_keeps_the_original_rule():
    groups = {"a": [1, 2], "b": [3], None: [4]}
    assert repair_route.pick_anchor(groups, []) == ("a", ["b"], False)
    assert repair_route.pick_anchor({"a": [1]}, []) == (None, [], False)
    assert repair_route.pick_anchor({None: [1, 2]}, []) == (None, [], False)


def test_an_anchor_that_carries_the_name_keeps_the_original_rule():
    groups = {"a": [1, 2], "b": [3]}
    assert repair_route.pick_anchor(groups, ["a"]) == ("a", ["b"], False)
    assert repair_route.pick_anchor({"a": [1]}, ["a"]) == (None, [], False)


def test_strays_are_joined_to_the_name_not_to_each_other():
    # the SR-319 case: the glyph's component holds no un-named member, and the
    # two strays float — the old rule anchored on the first stray.
    assert repair_route.pick_anchor({None: ["u1.5", "c2.1"]}, ["glyph"]) \
        == ("glyph", [], True)
    # a larger un-named island is a stray, not the anchor
    groups = {"island": [1, 2], "named": [3]}
    assert repair_route.pick_anchor(groups, ["named"]) == ("named", ["island"], True)
    # a lone un-named island beside a name is an open too
    assert repair_route.pick_anchor({"island": [1, 2]}, ["glyph"]) \
        == ("glyph", ["island"], True)


def test_a_rescued_repair_does_not_end_on_a_pin_that_has_a_wire():
    from types import SimpleNamespace as NS
    wires = [NS(a=(0.0, 0.0), b=(10.0, 0.0)), NS(a=(10.0, 0.0), b=(10.0, 5.0))]
    pins = {("FB1", "1"): (0.0, 0.0)}
    pts = [(0.0, 0.0), (10.0, 0.0), (10.0, 5.0)]
    # (0,0) is a pin with a wire on it, (10,0) a corner: both stay open but the pin
    assert repair_route.open_nodes(pts, wires, [], pins) == [(10.0, 0.0), (10.0, 5.0)]
    # nothing open: every point stays a candidate
    assert repair_route.open_nodes([(0.0, 0.0)], wires, [], pins) == [(0.0, 0.0)]


def test_the_repair_joins_two_floating_pins_to_the_rail_glyph():
    """The SR-319 shape on a bare geometry: the +3V3 glyph on FB1.1, U1.5 and C2.1
    floating. Every member must end up in the glyph's component (the old rule wired
    U1.5 to C2.1 alone)."""
    from types import SimpleNamespace as NS

    from silkroute.schematic.authoring.sch_gd.ir import Geometry, PowerSym
    from silkroute.schematic.authoring.sch_gd.layer1_geometry.routing import (
        _repair_floating_pins,
    )
    xy = {("FB1", "1"): (100.33, 100.33), ("U1", "5"): (130.81, 80.01),
          ("C2", "1"): (130.81, 110.49)}
    circuit = NS(nets=[NS(name="+3V3", nodes=list(xy))])
    geometry = Geometry(power_symbols=[
        PowerSym(at=xy[("FB1", "1")], net="+3V3", sym_at=(97.79, 100.33),
                 stub=[xy[("FB1", "1")], (97.79, 100.33)])])
    _repair_floating_pins(circuit, geometry, lambda r, p: xy.get((r, p)), None,
                          ref_bboxes={}, pin_tips=dict(xy), avoid_foreign_pins=False,
                          net_render={"+3V3": "template"})
    parent: dict = {}

    def find(k):
        while parent.setdefault(k, k) != k:
            k = parent[k]
        return k

    def key(p):
        return (round(p[0], 2), round(p[1], 2))
    for w in geometry.wires:
        parent[find(key(w.a))] = find(key(w.b))
    ps = geometry.power_symbols[0]
    parent[find(key(ps.at))] = find(key(ps.sym_at))
    glyph = find(key(ps.at))
    assert all(find(key(p)) == glyph for p in xy.values()), geometry.wires
