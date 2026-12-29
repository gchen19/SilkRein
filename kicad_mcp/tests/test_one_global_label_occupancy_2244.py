"""SR-2244 — ``one_global_label`` offered a NEW flag a handful of guesses (pin tips, wire
vertices) and scored each with two full-sheet passes, so a bus drawn as one straight wire
had nowhere along its run to try and the flag shipped across a neighbour's wire (round 6:
daq_node 3–18 ``across_wires`` per build). Now the net's own runs offer grid points and the
sheet's obstacle pool orders every candidate before the scorings."""
from __future__ import annotations

import json
from pathlib import Path

from kicad_mcp.authoring.sch import one_global_label as ogl
from kicad_mcp.authoring.sch.emit import emit_wire_segment
from kicad_mcp.authoring.sch.one_global_label import _DOWN, _LEFT, _RIGHT, _UP

REF = Path(__file__).parent / "datasets" / "hand_authored_references"


def _wires(*segs):
    return [emit_wire_segment(a, b, f"00000000-0000-4000-8000-{i:012d}")
            for i, (a, b) in enumerate(segs, 1)]


def _sheet(tmp_path, *blocks, name="s.kicad_sch"):
    sch = tmp_path / name
    sch.write_text("(kicad_sch\n" + "".join(b + "\n" for b in blocks) + ")\n")
    return sch


OWN = ((10.16, 20.32), (30.48, 20.32))          # one straight horizontal run, 8 pitches
CROSS = ((20.32, 10.16), (20.32, 30.48))        # a foreign wire crossing it (a bare cross)


def test_run_points_sit_on_the_grid_strictly_inside_the_run_and_off_foreign_wires():
    pts = ogl._run_points([OWN], [CROSS], skip=list(OWN))
    assert pts == [(12.7, 20.32), (15.24, 20.32), (17.78, 20.32),
                   (22.86, 20.32), (25.4, 20.32), (27.94, 20.32)]


def test_a_diagonal_run_offers_nothing():
    assert ogl._run_points([((0.0, 0.0), (10.16, 10.16))], [], skip=[]) == []


def test_run_candidates_stand_off_the_run_and_never_point_along_it():
    horiz = ogl._run_candidates([OWN], [], skip=list(OWN))
    assert {c[2:] for c in horiz} == {_UP, _DOWN}
    vert = ogl._run_candidates([((20.32, 10.16), (20.32, 30.48))], [], skip=[])
    assert {c[2:] for c in vert} == {_RIGHT, _LEFT}
    assert len(horiz) == 2 * 7 and len(vert) == 2 * 7


def test_occupancy_puts_the_clear_place_first_and_counts_it(tmp_path):
    """A foreign wire runs above the net's run: a flag standing UP crosses it, one
    standing DOWN touches nothing. DOWN comes first whatever order it was offered in."""
    above = ((10.16, 15.24), (30.48, 15.24))
    text = _sheet(tmp_path, *_wires(OWN, above)).read_text()
    cands = [(20.32, 20.32, *_UP), (20.32, 20.32, *_DOWN)]
    ordered, clear = ogl._order_by_occupancy(
        text, "BUS0", cands, own=[OWN], seeds=[OWN[0]], scratch=tmp_path / "scratch.kicad_sch")
    assert ordered == [cands[1], cands[0]] and clear == 1


def test_the_nets_own_wire_is_not_foreign(tmp_path):
    """A flag along its own run lies on its own wire the whole way; that is not a touch."""
    text = _sheet(tmp_path, *_wires(OWN)).read_text()
    ordered, clear = ogl._order_by_occupancy(
        text, "BUS0", [(10.16, 20.32, *_LEFT)], own=[OWN], seeds=[OWN[0]],
        scratch=tmp_path / "scratch.kicad_sch")
    assert clear == 1 and ordered == [(10.16, 20.32, *_LEFT)]


def test_ties_keep_the_offered_order_and_a_cut_applies_only_when_set(tmp_path, monkeypatch):
    text = _sheet(tmp_path, *_wires(OWN)).read_text()
    cands = ogl._run_candidates([OWN], [], skip=list(OWN))          # 14, all clear
    ordered, clear = ogl._order_by_occupancy(
        text, "BUS0", cands, own=[OWN], seeds=[OWN[0]], scratch=tmp_path / "scratch.kicad_sch")
    assert clear == 14 and ordered == cands
    monkeypatch.setattr(ogl, "_PREFILTER_KEEP", 8)
    ordered, _ = ogl._order_by_occupancy(
        text, "BUS0", cands, own=[OWN], seeds=[OWN[0]], scratch=tmp_path / "scratch.kicad_sch")
    assert ordered == cands[:8]


class _Net:
    name = "BUS0"
    nodes = (("U1", "1"), ("U2", "1"))


def _fake_pins(monkeypatch):
    from kicad_mcp.authoring.sch import geometry
    tips = {("U1", "1"): (10.16, 20.32), ("U2", "1"): (30.48, 20.32)}
    outs = {("U1", "1"): (1.0, 0.0), ("U2", "1"): (-1.0, 0.0)}
    monkeypatch.setattr(geometry, "pin_world_position", lambda part, pad, cat: tips[(part, pad)])
    monkeypatch.setattr(geometry, "pin_outward_unit", lambda part, pad, cat: outs[(part, pad)])
    return {"U1": "U1", "U2": "U2"}


def test_the_lever_off_reproduces_the_old_candidate_list_exactly(tmp_path, monkeypatch):
    parts = _fake_pins(monkeypatch)
    text = _sheet(tmp_path, *_wires(OWN)).read_text()
    scratch = tmp_path / "scratch.kicad_sch"
    old = ogl._net_candidates(text, _Net(), parts, None, (0.0, 0.0))
    monkeypatch.setattr(ogl, "OCCUPANCY_CANDIDATES", False)
    assert ogl._net_candidates(text, _Net(), parts, None, (0.0, 0.0), scratch=scratch) == old
    # the old list: 2 tips outward, 2 × 2 tips to the side, no vertices beyond the tips
    assert len(old) == 6 and old[0] == (10.16, 20.32, *_RIGHT) and old[1] == (30.48, 20.32, *_LEFT)


def test_the_lever_on_offers_the_run(tmp_path, monkeypatch):
    """Shipped: the run points are appended after the old guesses, in the old order."""
    parts = _fake_pins(monkeypatch)
    text = _sheet(tmp_path, *_wires(OWN)).read_text()
    stats: dict = {}
    got = ogl._net_candidates(text, _Net(), parts, None, (0.0, 0.0),
                              scratch=tmp_path / "scratch.kicad_sch", stats=stats)
    old = ogl._net_candidates(text, _Net(), parts, None, (0.0, 0.0))
    assert got[:6] == old and len(got) == 6 + 2 * 7
    assert stats == {"offered": 20, "clear": None, "scored": 20}


def test_pool_order_when_turned_on_orders_by_the_pool(tmp_path, monkeypatch):
    monkeypatch.setattr(ogl, "POOL_ORDER", True)
    monkeypatch.setattr(ogl, "_PREFILTER_KEEP", 8)
    parts = _fake_pins(monkeypatch)
    above = ((5.08, 15.24), (35.56, 15.24))
    text = _sheet(tmp_path, *_wires(OWN, above)).read_text()
    stats: dict = {}
    got = ogl._net_candidates(text, _Net(), parts, None, (0.0, 0.0),
                              scratch=tmp_path / "scratch.kicad_sch", stats=stats)
    assert stats["offered"] == 6 + 2 * 7 and stats["scored"] == len(got) <= ogl._PREFILTER_KEEP
    assert stats["clear"] >= 7 and all(c[2:] != _UP for c in got[:stats["clear"]])


def test_what_ships():
    """Run points ON; pool ordering OFF and no cut — measured (see the module docstring
    on the knobs): the pool changed nothing alone and the cut lost 23 HARDs on daq_node."""
    assert ogl.OCCUPANCY_CANDIDATES is True and ogl.RUN_CANDIDATES is True
    assert ogl.POOL_ORDER is False and ogl._PREFILTER_KEEP is None


def test_the_report_counts_every_added_nets_candidates(tmp_path):
    from kicad_mcp.tools.authoring import build_project
    spec = json.loads((REF / "flasher_astable" / "spec.json").read_text())
    res = build_project(spec, str(tmp_path), project_name="flasher_astable", place_board=False,
                        sheet_layout="search")                      # #366: the flag pass is its
    rep = res["one_global_label"]
    assert {c["net"] for c in rep["candidates"]} == set(rep["added"])
    assert all(c["scored"] == c["offered"] for c in rep["candidates"])
