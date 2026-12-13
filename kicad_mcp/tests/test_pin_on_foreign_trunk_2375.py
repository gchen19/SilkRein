"""SR-2375 — tps59124 under ``{pin_anchor, port_labels, power_glyph_avoid_pierce}``
shorted TRIP1 into V5FILT, and only kicad-cli saw it.

The carrier: ``resolve_wire_crossings`` (the hygiene uncross pass) re-routed the
V5FILT run through the MIDPOINT channel ``routing._candidates`` offers,
y = (123.19 + 127.0) / 2 = 125.095 — half a grid step off R1's pin row
(125.73). The pass vetted that channel where it was and found it clear; then
``serialize`` snapped it onto the grid in the page-centred frame, which put it
ON R1's pin row: through R1.1's tip and along R1's TRIP1 stub. KiCad bonds a
pin tip that also carries a wire end to a wire whose interior it lies on, so
the netlist merged the two nets.

Two blind spots, one fix each:

* the in-process netlist read the PRE-snap geometry and joined only wire
  ENDPOINTS, so it saw neither the snap nor the interior join
  (``verification.netlist._written_wires`` / ``_interior_joins``);
* the uncross pass vetted a run that does not ship — ``wire_cleanup.
  _polyline_clean`` now vets every grid position the serializer may snap a
  free corner to (``ship_grid._ship_variants``), and refuses the pose if any is
  foul.

The KiCad rule ``_interior_joins`` models was measured on kicad-cli 10.0.0 on
variants of this sheet; its docstring lists the cases.
"""
from __future__ import annotations

import os
import shutil

import pytest

from kicad_mcp.authoring.sch_gd.layer1_geometry import ship_grid as SG
from kicad_mcp.authoring.sch_gd.serialize_grid import _on_grid
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.sch_gd.verification import netlist as NL

FX = "tps59124"
COMBO = {"pin_anchor": True, "port_labels": True, "power_glyph_avoid_pierce": True}
_SHORTED = {("R1", "1"), ("U1", "17"), ("C7", "1"), ("R7", "2"), ("U1", "15")}

_needs_cli = pytest.mark.skipif(
    shutil.which(NL.KICAD_CLI) is None and not os.path.exists(NL.KICAD_CLI),
    reason="kicad-cli not installed")


@pytest.fixture(scope="module")
def shorted_build():
    """The carrier as it was before the fix: the hygiene passes vetted each run
    only where it lies, not where the serializer will snap it."""
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    spec = golden.load_spec(FX)
    mp = pytest.MonkeyPatch()
    mp.setattr(SG, "_ship_variants", lambda pts: [pts])
    try:
        res = _run_once(spec, **COMBO)
    finally:
        mp.undo()
    return spec, res


def _cli_merged(spec, sch_text, tmp_path):
    from kicad_mcp.authoring.netlist_partition import check_netlist_partition
    p = tmp_path / f"{FX}.kicad_sch"
    p.write_text(sch_text)
    rep = check_netlist_partition(p, [(n["name"], n["nodes"]) for n in spec["nets"]])
    assert rep.get("checked"), rep
    return [sorted(m["spec_nets"]) for m in rep.get("merged") or []]


def test_premise_the_shorted_build_carries_a_half_grid_v5filt_channel(shorted_build):
    """If this stops holding, the rows below no longer exercise the carrier."""
    _, res = shorted_build
    half = [w for w in res.geometry.wires if w.net == "V5FILT"
            and abs(w.a[1] - w.b[1]) < 1e-9 and not _on_grid(w.a)]
    assert half, "the pre-fix build no longer routes V5FILT off-grid"


def test_inprocess_netlist_sees_the_short(shorted_build):
    """Red on main @87bf13a9: ``compare`` returned (True, {})."""
    spec, res = shorted_build
    ok, diff = NL.compare(NL.emitted_netlist_inprocess(res, spec), NL.spec_netlist(spec))
    assert not ok
    assert any(set(map(tuple, g)) == _SHORTED for g in diff["emit_only"]), diff


@_needs_cli
def test_kicad_cli_agrees_on_the_shorted_build(shorted_build, tmp_path):
    """The oracle the in-process row is held to."""
    spec, res = shorted_build
    assert _cli_merged(spec, golden._serialize(res), tmp_path) == [["TRIP1", "V5FILT"]]


@_needs_cli
def test_combo_no_longer_shorts(tmp_path):
    """The fix at the source: the hygiene passes vet the run that ships."""
    spec = golden.load_spec(FX)
    assert _cli_merged(spec, golden.emit_fixed(FX, COMBO), tmp_path) == []


def test_ship_variants_cover_both_roundings_of_a_half_grid_corner():
    a, b = (123.19, 123.19), (151.13, 127.0)       # the carrier's run ends
    run = [a, (a[0], 125.095), (b[0], 125.095), b]  # the midpoint channel
    vs = SG._ship_variants(run)
    assert vs[0] == run
    ys = {v[1][1] for v in vs[1:]}
    assert ys == {124.46, 125.73}
    assert all(v[0] == a and v[-1] == b for v in vs)


def test_ship_variants_leave_an_on_grid_run_alone():
    run = [(10.16, 20.32), (10.16, 22.86), (30.48, 22.86), (30.48, 25.4)]
    assert SG._ship_variants(run) == [run]


def test_ship_variants_snap_a_non_half_offset_to_the_nearest_node():
    run = [(10.16, 20.32), (10.16, 20.6), (30.48, 20.6), (30.48, 25.4)]
    assert [v[1][1] for v in SG._ship_variants(run)[1:]] == [20.32]


def test_interior_join_rule():
    """The measured kicad-cli rule (see ``_interior_joins``): a pin tip on a
    wire's interior joins it only when a wire END also lands there."""
    trunk = ((0.0, 0.0), (10.0, 0.0))
    pin = (5.0, 0.0)
    pt_pins = {pin: [("pin", "R1", "1")]}
    # pin alone on the interior: no join (SR-1793)
    assert NL._interior_joins([trunk], pt_pins) == []
    # pin + a perpendicular wire end: join
    stub = ((5.0, 0.0), (5.0, 5.0))
    assert NL._interior_joins([trunk, stub], pt_pins) == [(trunk[0], pin)]
    # pin + a collinear wire end lying along the trunk: join
    coll = ((5.0, 0.0), (7.0, 0.0))
    assert (trunk[0], pin) in NL._interior_joins([trunk, coll], pt_pins)
    # a dotless T with no pin at the point: no join
    assert NL._interior_joins([trunk, stub], {}) == []
    # the pin at the trunk's END is an ordinary endpoint join, not an interior one
    assert NL._interior_joins([trunk, stub], {(0.0, 0.0): [("pin", "R1", "1")]}) == []
