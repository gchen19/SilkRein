"""SR-2071 — the routed copper that sits inside the board-edge clearance is moved
out of it, instead of the whole board being routed again.

rp2040 ``tools_3``: the unwalled route leaves one GND via and its 0.22 mm stub
0.015 mm inside the 0.5 mm rule; the SR-1981 walled re-route trades those 2 edge
errors for 2 open USB nets, a tie, and the board shipped with its edge errors.
Moving that via 0.14 mm inward clears both with nothing else changed.
"""
from __future__ import annotations

from typing import ClassVar

import pytest

from kicad_mcp.autorouter.edge_nudge import (
    added_shorts,
    edge_offender_uuids,
    nudge_is_better,
    nudge_off_edge,
    self_short_report,
)

OUTLINE = (0.0, 0.0, 64.0, 36.0)

# tools_3's own offending copper (the via and its stub), a neighbour that
# shares the via's point, a far track, a locked track on the edge, and a
# one-line-dialect track — in the shapes KiCad 10 and our emitter write.
BOARD = """(kicad_pcb
\t(gr_rect
\t\t(start 0 0)
\t\t(end 64 36)
\t\t(layer "Edge.Cuts")
\t\t(uuid "edge-0001")
\t)
\t(segment
\t\t(start 63.3148 2.2581)
\t\t(end 63.1567 2.1)
\t\t(width 0.4)
\t\t(layer "F.Cu")
\t\t(net "GND")
\t\t(uuid "aaaa0001")
\t)
\t(segment
\t\t(start 60 5)
\t\t(end 63.3148 2.2581)
\t\t(width 0.2)
\t\t(layer "B.Cu")
\t\t(net "GND")
\t\t(uuid "aaaa0002")
\t)
\t(segment
\t\t(start 10 10)
\t\t(end 20 10)
\t\t(width 0.2)
\t\t(layer "F.Cu")
\t\t(net "SIG")
\t\t(uuid "aaaa0003")
\t)
\t(segment
\t\t(start 5 0.3)
\t\t(end 9 0.3)
\t\t(width 0.2)
\t\t(locked yes)
\t\t(layer "F.Cu")
\t\t(net "SIG")
\t\t(uuid "aaaa0004")
\t)
\t(segment (start 30 35.8) (end 32 35.8) (width 0.2) (layer "F.Cu") (net 3) (uuid "aaaa0005"))
\t(via
\t\t(at 63.3148 2.2581)
\t\t(size 0.645)
\t\t(drill 0.3)
\t\t(layers "F.Cu" "B.Cu")
\t\t(net "GND")
\t\t(uuid "bbbb0001")
\t)
)
"""


def _report(*uuids, kind="copper_edge_clearance", severity="error"):
    return {"violations": [
        {"type": kind, "severity": severity,
         "items": [{"uuid": "edge-0001", "description": "Rectangle on Edge.Cuts"},
                   {"uuid": u, "description": "Track"}]} for u in uuids]}


def test_offender_uuids_are_the_edge_errors_only():
    rep = _report("aaaa0001", "bbbb0001")
    rep["violations"] += _report("aaaa0003", kind="clearance")["violations"]
    rep["violations"] += _report("aaaa0005", severity="warning")["violations"]
    assert edge_offender_uuids(rep) == ["edge-0001", "aaaa0001", "bbbb0001"]
    assert edge_offender_uuids(None) == [] and edge_offender_uuids({}) == []


def test_the_via_and_everything_at_its_point_move_together():
    """The measured case: the via centre goes to rule + via radius (+ safety)
    from the right edge, and the stub and the B.Cu track that end there go
    with it — nothing is left pointing at where the via was."""
    text, info = nudge_off_edge(BOARD, ["edge-0001", "aaaa0001", "bbbb0001"], OUTLINE, 0.5)
    x = 64.0 - 0.5 - 0.645 / 2 - 0.002
    assert len(info["moved"]) == 1 and info["n_items"] == 3
    mv = info["moved"][0]
    assert mv["from"] == (63.3148, 2.2581) and mv["to"] == pytest.approx((x, 2.2581))
    assert mv["shift_mm"] == pytest.approx(63.3148 - x, abs=1e-6)
    assert mv["items"] == ["aaaa0001", "aaaa0002", "bbbb0001"]
    assert info["not_copper"] == ["edge-0001"] and info["skipped"] == []
    assert "63.3148" not in text
    assert text.count("63.1755 2.2581") == 3              # stub start, B.Cu end, via
    assert "(end 63.1567 2.1)" in text                    # the stub's far end is clear: untouched
    assert "(start 60 5)" in text and "(start 10 10)" in text
    # the result is itself clear: a second pass moves nothing
    again, info2 = nudge_off_edge(text, ["aaaa0001", "bbbb0001"], OUTLINE, 0.5)
    assert again == text and info2["moved"] == []


def test_a_track_end_alone_is_clamped_by_its_own_half_width():
    text, info = nudge_off_edge(BOARD, ["aaaa0005"], OUTLINE, 0.5)
    y = 36.0 - 0.5 - 0.1 - 0.002
    assert [m["to"] for m in info["moved"]] == [pytest.approx((30, y)), pytest.approx((32, y))]
    assert f"(segment (start 30 {y:.3f}) (end 32 {y:.3f}) (width 0.2)" in text


def test_locked_copper_and_long_moves_are_left_alone():
    text, info = nudge_off_edge(BOARD, ["aaaa0004"], OUTLINE, 0.5)
    assert text == BOARD and info["moved"] == []
    assert info["skipped"] == [{"uuid": "aaaa0004", "why": "locked"}]
    # a 3 mm rule would drag the via 2.6 mm across the board: not a nudge
    text, info = nudge_off_edge(BOARD, ["bbbb0001"], OUTLINE, 3.0)
    assert text == BOARD and info["moved"] == []
    assert "mm from clear" in info["skipped"][0]["why"]
    # copper that is not named does not move, however close to the edge
    text, info = nudge_off_edge(BOARD, ["aaaa0003"], OUTLINE, 0.5)
    assert text == BOARD and info["moved"] == [] and info["skipped"] == []


def _graded(unconnected, by_type, *, added=None, ok=True):
    return {"ok": ok, "unconnected_after": unconnected, "drc_errors_by_type": dict(by_type),
            "drc_errors_added_by_type": dict(by_type if added is None else added)}


def test_a_nudge_is_kept_only_when_it_costs_nothing():
    edge2 = _graded(0, {"copper_edge_clearance": 2})
    assert nudge_is_better(edge2, _graded(0, {}))[0]
    assert nudge_is_better(edge2, _graded(0, {"copper_edge_clearance": 1}))[0]
    assert nudge_is_better(_graded(3, {"copper_edge_clearance": 2, "clearance": 1}),
                           _graded(3, {"clearance": 1}))[0]
    keep, why = nudge_is_better(edge2, _graded(0, {"clearance": 1}))
    assert not keep and "clearance" in why                 # bought with another error
    assert not nudge_is_better(edge2, _graded(1, {}))[0]   # opened a connection
    assert not nudge_is_better(edge2, _graded(0, {"copper_edge_clearance": 2}))[0]
    assert not nudge_is_better(edge2, {"ok": True})[0]     # ungraded


def test_added_shorts_reads_what_the_route_added():
    assert added_shorts(_graded(0, {"shorting_items": 6, "tracks_crossing": 1,
                                    "clearance": 1})) == {"shorting_items": 6,
                                                          "tracks_crossing": 1}
    assert added_shorts(_graded(0, {"shorting_items": 2}, added={})) == {}
    assert added_shorts({}) == {}


# --- the flow, against a stand-in pass ---------------------------------------

_DSN = ('(pcb t\n (parser (string_quote "))\n (resolution um 10)\n (unit um)\n'
        " (structure\n  (boundary (path pcb 0 64000 -36000 0 -36000 0 0 64000 0 64000 -36000))\n"
        "  (rule (width 200) (clearance 155))\n )\n)\n")


class _Pass:
    """Stands in for ``_AutoroutePass``. The unwalled pass writes BOARD as its
    routed board; grading reads the board back, so a nudge changes the grade:
    the edge errors go when the via has moved, and ``nudge_cost`` is added."""
    built: ClassVar[list] = []
    shipped: ClassVar[list] = []
    graded: ClassVar[list] = []
    cfg: ClassVar[dict] = {}

    def __init__(self, pcb, backend, options, out_pcb, timeout_s, verify, xt, ko, edge_mm,
                 *rest, **kw):
        self.pcb, self.edge_mm, self.workdir, self.result = pcb, edge_mm, None, None
        self.dsn_path = self.pcb_out_tmp = None
        _Pass.built.append(edge_mm)

    def prepare(self):
        return None

    def route(self):
        self.dsn_path = self.workdir / "b.dsn"
        self.dsn_path.write_text(_DSN)
        self.pcb_out_tmp = self.workdir / "routed.kicad_pcb"
        self.pcb_out_tmp.write_text(BOARD)
        return None

    import_routed = prepare

    def cooperative_finish(self):
        pass

    isolation_gate = cooperative_finish
    neck_repair = cooperative_finish      # SR-2332

    def assemble(self):
        self.result = {"ok": True, "edge_keepout": {"clearance_mm": self.edge_mm or None,
                                                    "applied": bool(self.edge_mm)}}

    def verify_drc(self):
        cfg = _Pass.cfg
        if self.edge_mm:
            self.result.update(cfg["walled"])
            _Pass.graded.append("walled")
            return
        nudged = "63.3148 2.2581" not in self.pcb_out_tmp.read_text()
        _Pass.graded.append("nudged" if nudged else "unwalled")
        self.result.update(cfg["nudged"] if nudged else cfg["unwalled"])
        self.result["drc_after"] = {} if nudged else _report("aaaa0001", "bbbb0001")

    def ship(self):
        _Pass.shipped.append((self.edge_mm, self.pcb_out_tmp.read_text()))


@pytest.fixture
def route(monkeypatch, tmp_path):
    from kicad_mcp.autorouter import orchestrator

    _Pass.built, _Pass.shipped, _Pass.graded = [], [], []
    monkeypatch.setattr(orchestrator, "_AutoroutePass", _Pass)
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)\n")                  # no .kicad_pro: KiCad's 0.5 mm

    def run(unwalled, nudged, walled=None, **kw):
        _Pass.cfg = {"unwalled": unwalled, "nudged": nudged, "walled": walled}
        return orchestrator.autoroute(pcb, backend=None, **kw)
    return run


def test_tools_3_the_nudge_clears_the_board_and_there_is_one_route(route):
    """0 open + 2 edge errors → nudged 0 + 0. Clean: no second route, and the
    board that ships is the nudged one."""
    out = route(_graded(0, {"copper_edge_clearance": 2}), _graded(0, {}), _graded(2, {}))
    assert _Pass.built == [0] and _Pass.graded == ["unwalled", "nudged"]
    assert len(_Pass.shipped) == 1 and "63.1755 2.2581" in _Pass.shipped[0][1]
    ek = out["edge_keepout"]
    assert ek["path"] == "unwalled+nudged" and ek["walled_score"] is None
    assert ek["unwalled_score"]["total"] == 2 and ek["nudged_score"]["total"] == 0
    assert ek["nudge"]["adopted"] and len(ek["nudge"]["moved"]) == 1
    assert "no second route" in ek["reason"]
    assert out["drc_errors_by_type"] == {} and out["unconnected_after"] == 0


@pytest.mark.parametrize(("nudged", "built", "path"), [
    ({}, [0], "unwalled+nudged"),
    ({"clearance": 1}, [0, 0.5], "walled"),
])
def test_a_board_that_is_not_a_rectangle_is_repaired_the_same_way(
        route, monkeypatch, nudged, built, path):
    """#491: a corner cut off the outline used to switch both repairs off, and the
    board shipped with its edge errors after one route."""
    cut = _DSN.replace("0 -36000 0 0 64000 0 64000", "0 -36000 0 -4000 4000 0 64000 0 64000")
    assert cut != _DSN
    monkeypatch.setitem(globals(), "_DSN", cut)
    out = route(_graded(0, {"copper_edge_clearance": 2}), _graded(0, nudged), _graded(0, {}))
    assert _Pass.built == built and out["edge_keepout"]["path"] == path
    assert out["drc_errors_by_type"] == {}


def test_a_nudge_that_costs_an_error_is_undone_and_the_wall_is_tried(route):
    """The nudge ran the via into a neighbour: the routed board goes back byte
    for byte, and the SR-1981 walled re-route is judged against it as before."""
    out = route(_graded(0, {"copper_edge_clearance": 2}), _graded(0, {"clearance": 1}),
                _graded(2, {}))
    assert _Pass.built == [0, 0.5] and _Pass.graded == ["unwalled", "nudged", "walled"]
    assert _Pass.shipped == [(0, BOARD)]
    ek = out["edge_keepout"]
    assert ek["path"] == "unwalled (walled re-route not better)"
    assert not ek["nudge"]["adopted"] and "not kept" in ek["nudge"]["reason"]
    assert "nudged_score" not in ek and ek["walled_score"]["total"] == 2
    assert out["drc_errors_by_type"] == {"copper_edge_clearance": 2}


def test_a_nudged_board_that_is_not_clean_still_gets_the_walled_reroute(route):
    """blind_6's shape: 1 open + 1 edge error. The nudge takes the edge error;
    the walled re-route then closes the net and is strictly better than the
    nudged board, so it ships."""
    out = route(_graded(1, {"copper_edge_clearance": 2}), _graded(1, {}), _graded(0, {}))
    assert _Pass.built == [0, 0.5] and [s[0] for s in _Pass.shipped] == [0.5]
    ek = out["edge_keepout"]
    assert ek["path"] == "walled" and ek["nudge"]["adopted"]
    assert ek["nudged_score"]["total"] == 1 and ek["walled_score"]["total"] == 0
    # … and a walled route that only TIES the nudged board does not replace it
    out = route(_graded(1, {"copper_edge_clearance": 2}), _graded(1, {}), _graded(1, {}))
    assert [s[0] for s in _Pass.shipped][-1] == 0 and "63.1755 2.2581" in _Pass.shipped[-1][1]
    assert out["edge_keepout"]["path"] == "unwalled+nudged (walled re-route not better)"
    assert out["drc_errors_by_type"] == {}


# --- a short the router wrote -------------------------------------------------

# tools_3 behind a 0.5 mm band (board_edge_clearance_mm=0.655), as DRC reports it.
_SHORT_DRC = {"violations": [
    {"type": "shorting_items", "severity": "error", "items": [
        {"description": "Track [USB_CONN_DM] on F.Cu, length 2.7068 mm", "uuid": "s1"},
        {"description": "Via [CC1] on F.Cu - B.Cu", "uuid": "s2"}]},
    {"type": "tracks_crossing", "severity": "error", "items": [
        {"description": "Track [USB_CONN_DM] on F.Cu, length 0.2956 mm", "uuid": "s3"},
        {"description": "Track [CC1] on F.Cu, length 0.2954 mm", "uuid": "s4"}]},
    {"type": "clearance", "severity": "error", "items": [
        {"description": "Track [CC1] on F.Cu", "uuid": "s5"},
        {"description": "Track [OTHER] on F.Cu", "uuid": "s6"}]},
]}
_SHORTED = {**_graded(0, {"clearance": 1, "shorting_items": 6, "tracks_crossing": 1}),
            "drc_after": _SHORT_DRC}


def test_self_short_report_names_the_nets():
    rep = self_short_report(_SHORTED)
    assert rep["added"] == {"shorting_items": 6, "tracks_crossing": 1}
    assert rep["nets"] == ["CC1", "USB_CONN_DM"] and rep["pairs"] == [["CC1", "USB_CONN_DM"]]
    assert rep["warning"].startswith("ROUTER SELF-SHORT") and "CC1 x USB_CONN_DM" in rep["warning"]
    assert self_short_report(_graded(3, {"clearance": 2})) is None
    # a short that was on the board before routing is not the route's
    assert self_short_report({**_SHORTED, "drc_errors_added_by_type": {}}) is None


def test_a_forced_route_that_ships_a_short_says_so_first(route):
    """``board_edge_clearance_mm=<n>`` is one route and ships what it gets. With
    no KRT asked for (``cooperative`` off) the short cannot be repaired — so it
    is the first warning and a key of its own, not a count inside ``drc_*``."""
    out = route(None, None, {**_SHORTED, "warnings": ["route added DRC errors"]},
                board_edge_clearance_mm=0.655)
    assert _Pass.built == [0.655] and out["edge_keepout"]["path"] == "forced"
    assert out["router_self_short"] == {
        "added": {"shorting_items": 6, "tracks_crossing": 1},
        "nets": ["CC1", "USB_CONN_DM"], "pairs": [["CC1", "USB_CONN_DM"]]}
    assert out["warnings"][0].startswith("ROUTER SELF-SHORT") and len(out["warnings"]) == 2
    assert not out["short_repair"]["tried"] and "cooperative=False" in out["short_repair"]["reason"]


class _KrtPass(_Pass):
    """A pass with the KRT finish allowed; grading reads the board back, so the
    repaired board (the stand-in KRT writes ``REPAIRED`` into it) grades as
    ``cfg["nudged"]`` and the shorted one as ``cfg["walled"]``."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.cooperative, self.route_nets, self.cli, self.timeout_s = True, None, None, 60
        self.allow_plane_layer_routing = False

    def verify_drc(self):
        fixed = "REPAIRED" in self.pcb_out_tmp.read_text()
        _Pass.graded.append("repaired" if fixed else "shorted")
        self.result.update(_Pass.cfg["nudged"] if fixed else _Pass.cfg["walled"])


@pytest.fixture
def krt_route(monkeypatch, route):
    from kicad_mcp.autorouter import cooperative, orchestrator, tools

    calls = {"rip": [], "finish": []}

    def fake_delete(src, dst, *, nets, verify):
        calls["rip"].append(list(nets))
        dst.write_text(src.read_text() + "RIPPED\n")
        return {"ok": True, "total_removed": 37, "removed_uuids": ["s1", "s2"],
                "removed_by_net": {"USB_CONN_DM": 21, "CC1": 16}}

    def fake_finish(ripped, *, out_pcb, **kw):
        calls["finish"].append(kw.get("route_nets"))
        out_pcb.write_text(ripped.read_text() + "REPAIRED\n")
        return {"ok": True, "stage": "krt_finished", "finished": True, "pcb_out": str(out_pcb),
                "closed": ["CC1", "USB_CONN_DM"], "final_residual": []}

    monkeypatch.setattr(orchestrator, "_AutoroutePass", _KrtPass)
    monkeypatch.setattr(tools, "delete_tracks", fake_delete)
    monkeypatch.setattr(cooperative, "krt_finish_residual", fake_finish)
    monkeypatch.setattr(cooperative, "poured_plane_nets", lambda b: ["GND"])
    return route, calls


def test_a_shorted_route_has_its_nets_ripped_up_and_rerouted_by_krt(krt_route):
    """Measured on tools_3: 0 open + 8 errors (6 shorts, 1 crossing, 1
    clearance) → CC1 and USB_CONN_DM ripped up, KRT re-routes them → 0 + 0."""
    route, calls = krt_route
    out = route(None, _graded(0, {}), _SHORTED, board_edge_clearance_mm=0.655)
    assert _Pass.built == [0.655] and _Pass.graded == ["shorted", "repaired"]
    assert calls == {"rip": [["CC1", "USB_CONN_DM"]], "finish": [["*", "!GND"]]}
    assert "REPAIRED" in _Pass.shipped[0][1]
    sr = out["short_repair"]
    assert sr["tried"] and sr["adopted"] and sr["nets"] == ["CC1", "USB_CONN_DM"]
    assert sr["ripped_up"] == {"USB_CONN_DM": 21, "CC1": 16}
    assert "router_self_short" not in out and out["drc_errors_by_type"] == {}
    assert any("short repair" in w for w in out["warnings"])


@pytest.mark.parametrize("repaired", [
    _graded(0, {"shorting_items": 1}),      # KRT's own route still shorts
    _graded(8, {}),                         # no short, but not strictly better (8 vs 8)
    {"drc_unrun": "not graded", "unconnected_after": None, "drc_errors_by_type": None},
])
def test_a_repair_that_does_not_pay_is_undone_and_the_short_is_reported(krt_route, repaired):
    route, _ = krt_route
    out = route(None, repaired, _SHORTED, board_edge_clearance_mm=0.655)
    assert _Pass.graded == ["shorted", "repaired"]
    assert _Pass.shipped[0][1] == BOARD                    # byte for byte
    assert out["short_repair"]["tried"] and not out["short_repair"]["adopted"]
    assert out["router_self_short"]["nets"] == ["CC1", "USB_CONN_DM"]
    assert out["warnings"][0].startswith("ROUTER SELF-SHORT")
    assert out["drc_errors_by_type"]["shorting_items"] == 6


def test_a_net_with_copper_from_before_the_route_is_not_ripped_up(krt_route, tmp_path):
    """Ripping a net up removes all of its copper. If any of it was on the
    board the caller handed in, the repair is not attempted."""
    route, calls = krt_route
    (tmp_path / "b.kicad_pcb").write_text("(kicad_pcb)\n")
    out = route(None, _graded(0, {}), _SHORTED, board_edge_clearance_mm=0.655)
    assert out["short_repair"]["adopted"]
    import kicad_mcp.autorouter.orchestrator as orch
    real = orch.autoroute

    def with_fixed(pcb, **kw):
        pcb.write_text('(kicad_pcb (segment (uuid "s1")))\n')
        return real(pcb, **kw)
    _Pass.graded.clear()
    _Pass.shipped.clear()
    _Pass.cfg = {"unwalled": None, "nudged": _graded(0, {}), "walled": _SHORTED}
    out = with_fixed(tmp_path / "b.kicad_pcb", backend=None, board_edge_clearance_mm=0.655)
    assert not out["short_repair"]["tried"] and "before routing" in out["short_repair"]["reason"]
    assert _Pass.graded == ["shorted"] and len(calls["finish"]) == 1
    assert out["router_self_short"]


# --- SR-2092: the input board's copper, after the SES import renamed it ---------

# The board the caller handed in already carried tools_3's via and its stub —
# unlocked, under the uuids it had THEN. KiCad's SES import deletes every
# unlocked track and via and lays the session's wires back with fresh uuids
# (measured on blind_6: 604 of 604 unlocked items renamed, the locked one
# kept), so on the routed board (BOARD) the same copper is aaaa0001/bbbb0001.
_GIVEN = """(kicad_pcb
\t(net 1 "GND")
\t(net 7 "CC1")
\t(segment (start 63.3148 2.2581) (end 63.1567 2.1) (width 0.4) (layer "F.Cu") (net 1)
\t\t(uuid "was-0001"))
\t(via
\t\t(at 63.3148 2.2581)
\t\t(size 0.645)
\t\t(drill 0.3)
\t\t(layers "F.Cu" "B.Cu")
\t\t(net 1)
\t\t(uuid "was-0002")
\t)
\t(segment (start 40 20) (end 41 20) (width 0.2) (layer "F.Cu") (net 7) (uuid "was-0003"))
)
"""


def test_the_input_boards_copper_is_found_by_shape_when_its_uuid_is_new():
    from kicad_mcp.autorouter.edge_nudge import input_copper_uuids
    assert input_copper_uuids(BOARD, _GIVEN) == {"aaaa0001", "bbbb0001"}
    # the uuid still counts (locked copper keeps it); nothing matches nothing
    assert input_copper_uuids(BOARD, '(kicad_pcb (segment (uuid "aaaa0003")))') == set()
    assert input_copper_uuids(BOARD, BOARD) == {
        "aaaa0001", "aaaa0002", "aaaa0003", "aaaa0004", "aaaa0005", "bbbb0001"}
    # same points on another layer, or another width, is not the same copper
    other = _GIVEN.replace('(layer "F.Cu") (net 1)', '(layer "B.Cu") (net 1)')
    other = other.replace("(size 0.645)", "(size 0.8)")
    assert input_copper_uuids(BOARD, other) == set()


def test_input_copper_is_held_like_locked_copper():
    text, info = nudge_off_edge(BOARD, ["aaaa0001", "bbbb0001"], OUTLINE, 0.5,
                                protected={"aaaa0001", "bbbb0001"})
    assert text == BOARD and info["moved"] == []
    assert {s["why"] for s in info["skipped"]} == {"on the input board"}
    # a routed track that only MEETS input copper does not drag it along
    text, info = nudge_off_edge(BOARD, ["aaaa0002"], OUTLINE, 0.5, protected={"bbbb0001"})
    assert text == BOARD and info["skipped"] == [
        {"uuid": "aaaa0002", "why": "meets copper from the input board"}]


def test_a_via_that_was_on_the_input_board_is_not_nudged(route, tmp_path):
    """The routed board names the via and stub under fresh uuids; the input
    board had them already. Before SR-2092 the uuid guard missed them and the
    via was moved; now the nudge is not tried and the walled re-route is."""
    (tmp_path / "b.kicad_pcb").write_text(_GIVEN)
    out = route(_graded(0, {"copper_edge_clearance": 2}), _graded(0, {}), _graded(2, {}))
    assert _Pass.graded == ["unwalled", "walled"]
    nudge = out["edge_keepout"]["nudge"]
    assert not nudge["tried"] and nudge["moved"] == []
    assert {s["why"] for s in nudge["skipped"]} == {"on the input board"}
    assert _Pass.shipped == [(0, BOARD)]


def test_a_net_the_input_board_had_copper_on_is_not_ripped_up(krt_route, tmp_path):
    """The rip-up removes every track of the shorted nets. The input board had
    a CC1 track whose uuid the SES import replaced — it is still CC1's."""
    route, calls = krt_route
    (tmp_path / "b.kicad_pcb").write_text(_GIVEN)
    out = route(None, _graded(0, {}), _SHORTED, board_edge_clearance_mm=0.655)
    sr = out["short_repair"]
    assert not sr["tried"] and "before routing" in sr["reason"] and "CC1" in sr["reason"]
    assert calls["finish"] == [] and _Pass.graded == ["shorted"]
    assert out["router_self_short"]["nets"] == ["CC1", "USB_CONN_DM"]
