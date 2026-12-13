"""SR-3391 — redrawing a dirty wire run must not drop a pin the run passes through.

``wire_cleanup.reroute_dirty_hops`` redraws a run (a chain of one net's wires
joined end to end) between its two ends when it crosses a body or grazes a
foreign pin. A run does not end on a pin its wire goes in AND out of — the
vertex has degree 2 — so the redraw went from end to end and left that pin off
the net.

Found on the NE555 rebuild of ``test_rebuild_spec_pose_3278``: R2 moved by
hand, U1 rotated in the spec. DIS was drawn U1.7 -> R1.2 -> R2.1 through R1.2;
the lock re-pose dragged the R2.1 end, the run went dirty, the bridge's repair
(``gd_bridge._gd_repair_reposed_wires``) redrew U1.7 -> R2.1 and R1.2 shipped
alone on a global label: ``split: [{DIS: [[R2.1, U1.7], [R1.2]]}]``.

The repair now asks for ``keep_own_pins``. It runs for any lock-pinned part a
re-pose moved, hand edit or not. Wire hygiene calls the same function without
it (end to end, as before): ``_repair_floating_pins`` wires the pin back at the
end of the stage, and SR-3416 measured that drawing as the better one
(``test_hygiene_keeps_own_pins_3416``).
"""
from __future__ import annotations

import copy
import shutil

import pytest

from kicad_mcp.authoring.sch_gd.ir import Geometry, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_cleanup import (
    reroute_dirty_hops,
    split_at_own_pins,
)

_EPS = 1e-3


def test_split_at_a_pin_on_a_vertex():
    run = [(0.0, 0.0), (20.0, 0.0), (20.0, 20.0)]
    assert split_at_own_pins(run, [(20.0, 0.0)]) == [
        [(0.0, 0.0), (20.0, 0.0)], [(20.0, 0.0), (20.0, 20.0)]]


def test_split_at_a_pin_on_a_segment_adds_the_vertex():
    run = [(0.0, 0.0), (20.0, 0.0), (20.0, 20.0)]
    assert split_at_own_pins(run, [(20.0, 5.0), (8.0, 0.0)]) == [
        [(0.0, 0.0), (8.0, 0.0)], [(8.0, 0.0), (20.0, 0.0), (20.0, 5.0)],
        [(20.0, 5.0), (20.0, 20.0)]]


def test_no_split_without_a_pin_inside_the_run():
    run = [(0.0, 0.0), (20.0, 0.0), (20.0, 20.0)]
    # the run's own ends and a pin off the run do not cut it
    assert split_at_own_pins(run, [(0.0, 0.0), (20.0, 20.0), (5.0, 5.0)]) == [run]


def _on_seg(p, a, b) -> bool:
    if abs(a[1] - b[1]) <= _EPS and abs(p[1] - a[1]) <= _EPS:
        return min(a[0], b[0]) - _EPS <= p[0] <= max(a[0], b[0]) + _EPS
    if abs(a[0] - b[0]) <= _EPS and abs(p[0] - a[0]) <= _EPS:
        return min(a[1], b[1]) - _EPS <= p[1] <= max(a[1], b[1]) + _EPS
    return False


def _connected_pins(wires, tips: dict) -> list[set]:
    """Groups of ``tips`` the wires join (a tip joins a wire it lies on)."""
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            x = parent[x]
        return x

    def union(x, y):
        parent[find(x)] = find(y)

    for i, w in enumerate(wires):
        union(("w", i), ("p", round(w.a[0], 3), round(w.a[1], 3)))
        union(("w", i), ("p", round(w.b[0], 3), round(w.b[1], 3)))
        for key, xy in tips.items():
            if _on_seg(xy, w.a, w.b):
                union(("w", i), ("t", key))
    groups: dict = {}
    for key in tips:
        groups.setdefault(find(("t", key)), set()).add(key)
    return sorted(groups.values(), key=sorted)


def _pass_through_case():
    """Net N: A.1 -> B.1 -> C.1, the wire going in and out of B.1, and the
    B.1 -> C.1 leg through the body of an unrelated part D."""
    tips = {("A", "1"): (0.0, 0.0), ("B", "1"): (20.0, 0.0), ("C", "1"): (20.0, 20.0)}
    geo = Geometry(wires=[WireSeg(a=(0.0, 0.0), b=(20.0, 0.0), net="N"),
                          WireSeg(a=(20.0, 0.0), b=(20.0, 20.0), net="N")])
    kw = {"ref_bboxes": {"D": (18.0, 8.0, 22.0, 12.0)},
          "net_members": {"N": {"A", "B", "C"}},
          "pin_tips": tips,
          "net_pins": {"N": set(tips)},
          "keep_own_pins": True}
    return geo, tips, kw


def test_a_dirty_run_keeps_the_pin_it_passes_through():
    geo, tips, kw = _pass_through_case()
    assert _connected_pins(geo.wires, tips) == [set(tips)]
    assert reroute_dirty_hops(geo, **kw) == 1                 # the dirty leg is redrawn
    assert _connected_pins(geo.wires, tips) == [set(tips)]    # and B.1 is still on N
    for w in geo.wires:                                       # off D's body
        assert not (w.a[0] == w.b[0] == 20.0 and min(w.a[1], w.b[1]) < 12.0
                    and max(w.a[1], w.b[1]) > 8.0), w


def test_the_clean_stretch_is_kept_verbatim():
    geo, _tips, kw = _pass_through_case()
    reroute_dirty_hops(geo, **kw)
    assert WireSeg(a=(0.0, 0.0), b=(20.0, 0.0), net="N") in geo.wires


def test_a_run_through_no_own_pin_is_redrawn_end_to_end_as_before():
    """Byte-identity guard: without a pass-through pin the call is unchanged."""
    geo, tips, kw = _pass_through_case()
    del tips[("B", "1")]
    kw["net_pins"] = {"N": set(tips)}
    kw["net_members"] = {"N": {"A", "C"}}
    before = copy.deepcopy(geo.wires)
    assert reroute_dirty_hops(geo, **kw) == 1
    assert geo.wires != before
    assert _connected_pins(geo.wires, tips) == [set(tips)]


def test_without_keep_own_pins_the_redraw_is_end_to_end_as_before():
    """The default (wire hygiene's call) is unchanged: it still drops B.1."""
    geo, tips, kw = _pass_through_case()
    kw["keep_own_pins"] = False
    assert reroute_dirty_hops(geo, **kw) == 1
    assert len(_connected_pins(geo.wires, tips)) == 2


def test_the_lock_repose_repair_keeps_own_pins(monkeypatch):
    from kicad_mcp.authoring.sch import gd_bridge
    from kicad_mcp.authoring.sch_gd.layer1_geometry import wire_cleanup
    seen = []
    monkeypatch.setattr(wire_cleanup, "reroute_dirty_hops",
                        lambda *a, **k: seen.append(k.get("keep_own_pins")) or 0)

    class _Res:
        parts, catalog, geometry = {}, None, Geometry()

    class _Circuit:
        nets = ()
    gd_bridge._gd_repair_reposed_wires(_Res(), _Circuit(), ["R2"])
    assert seen == [True]


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
def test_the_ne555_rebuild_with_the_combo_that_opened_dis(tmp_path):
    """The issue's build with the combo pinned (selection bypassed), so the test
    does not depend on which combo the selector happens to take: the minimal
    pair that opened DIS on main was ``{decap_anchor, lane_arbiter}``."""
    from kicad_mcp.authoring import build_project
    from tests.test_rebuild_spec_pose_3278 import _NE555, _move_in_file, _with

    build_project(_NE555, tmp_path, project_name="p")
    _move_in_file(tmp_path / "p.kicad_sch", "R2", -25.4, 0.0)
    second = build_project(_with(U1={"rotation_deg": 90}), tmp_path, project_name="p",
                           sch_gd_levers={"decap_anchor": True, "lane_arbiter": True})
    assert second["preserved_refs"] == ["R2"]
    assert second["netlist_partition"]["ok"] is True, second["netlist_partition"]
