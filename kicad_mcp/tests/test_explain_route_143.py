"""#143: why a routed board is not clean, and the bounded loop of intent patches."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.route import explain as ex
from silkrein.route import explain_errors as ee
from silkrein.route import patch_loop as pl
from silkrein.route import run_record
from silkrein.route.dials import CAUSES
from silkrein.route.intent import validate_intent
from silkrein.route.intent_route import route_with_intent

L_OUTLINE = [(0, 0), (40, 0), (40, 10), (20, 10), (20, 30), (0, 30)]


def _board(outline=((0, 0), (40, 0), (40, 30), (0, 30)), extra="") -> str:
    edges = "\n".join(
        f' (gr_line (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (stroke (width 0.1) (type solid)) '
        f'(layer "Edge.Cuts"))' for a, b in zip(outline, [*outline[1:], outline[0]], strict=True))
    return ('(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6))\n'
            ' (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))\n'
            ' (setup (pad_to_mask_clearance 0.1))\n'
            ' (net 0 "") (net 1 "A") (net 2 "B") (net 3 "GND")\n'
            f'{edges}\n{extra}\n)\n')


def _pro(**rules) -> str:
    return json.dumps({
        "board": {"design_settings": {"rules": {"min_via_annular_width": 0.1, **rules}}},
        "net_settings": {"classes": [{"name": "Default", "clearance": 0.1, "track_width": 0.2,
                                      "via_diameter": 0.6, "via_drill": 0.3}]}})


def _item(text: str, x: float = 1.0, y: float = 1.0, uuid: str = "") -> dict:
    return {"description": text, "pos": {"x": x, "y": y}, "uuid": uuid or f"{text}{x}{y}"}


def _error(kind: str, *items: dict, text: str = "") -> dict:
    return {"type": kind, "severity": "error", "description": text, "items": list(items)}


class FakeCli:
    """Serves a DRC report per board: ``reports[file name]``; anything else is clean."""

    def __init__(self, **reports):
        self.reports, self.rules = reports, []

    def drc(self, pcb, *, rules_from=None, **_kw):
        self.rules.append(Path(rules_from).name)
        rep = self.reports.get(Path(pcb).name.removesuffix(".kicad_pcb").replace(".", "_"), {})
        return SimpleNamespace(report={"violations": [], "unconnected_items": [], **rep})


def _files(tmp_path, *, outline=((0, 0), (40, 0), (40, 30), (0, 30)), routed_extra="",
           record=True, facts=None, intent=None, engine="krt") -> Path:
    src = tmp_path / "b.kicad_pcb"
    src.write_text(_board(outline))
    src.with_suffix(".kicad_pro").write_text(_pro())
    routed = tmp_path / "b.routed.kicad_pcb"
    routed.write_text(_board(outline, routed_extra))
    if record:
        run_record.write(routed, source=src, engine=engine, best_arms=None, intent=intent or {},
                         result={"ok": True, **(facts or {})}, route_kw={"timeout_s": 60.0})
    return routed


# --- the record -------------------------------------------------------------------

def test_the_record_names_no_machine_path_and_says_what_changed(tmp_path):
    routed = _files(tmp_path)
    text = run_record.record_path(routed).read_text()
    assert str(tmp_path) not in text
    doc, notes = run_record.read(routed)
    assert doc["input"] == (tmp_path / "b.kicad_pcb").resolve() and notes == []
    assert doc["route_args"] == {"timeout_s": 60.0}
    routed.write_text(routed.read_text() + "\n")
    (tmp_path / "b.kicad_pcb").write_text(_board(L_OUTLINE))
    assert len(run_record.read(routed)[1]) == 2


@pytest.mark.parametrize("result,cause,patch", [
    ({"stage": "timed_out", "reason": "killed at 600 s", "budget_s": 600.0}, "time",
     {"dials": {"timeout_s": 1200.0}}),
    ({"stage": "route_failed", "reason": "it crashed"}, "unknown", None),
])
def test_a_route_that_returned_no_board_is_explained_and_can_be_patched(
        tmp_path, result, cause, patch):
    src, gone = tmp_path / "b.kicad_pcb", tmp_path / "r.kicad_pcb"
    src.write_text(_board())
    assert ex.explain_route(str(gone))["error"] == "no_such_board"
    run_record.write(gone, source=src, engine="trouting", best_arms=None, intent={},
                     result={"ok": False, **result}, route_kw={})
    out = ex.explain_route(str(gone))
    assert (out["ok"], out["clean"], out["open"], out["causes"]) == (True, False, None, {cause: 1})
    assert result["reason"] in out["notes"][0] and out["treatments"][0]["patch"] == patch
    loop = Loop(tmp_path, {})
    run_record.write(gone, source=loop.src, engine="trouting", best_arms=None, intent={},
                     result={"ok": False, **result}, route_kw={})
    done = loop.patch("r.kicad_pcb", {"dials": {"engine": "krt"}})
    assert done["clean"] and done["better"] and done["before"]["open"] is None


# --- causes of errors ---------------------------------------------------------------

def test_errors_are_grouped_by_net_and_kind_with_the_worst_measure(tmp_path):
    routed = _files(tmp_path, facts={"sub_rule_rescued": ["B"]})
    text = "Clearance violation (netclass 'Default' clearance 0.2000 mm; actual {} mm)"
    rep = {"violations": [
        _error("clearance", _item("Track [A] on F.Cu", 5, 5), _item("Track [B] on F.Cu", 5, 6),
               text=text.format("0.1500")),
        _error("clearance", _item("Track [A] on F.Cu", 25, 5), _item("Track [B] on F.Cu", 25, 6),
               text=text.format("0.1100"))]}
    out = ex.explain_route(str(routed), probe=False, cli=(cli := FakeCli(b_routed=rep)))
    (row,) = out["rows"]
    assert (row["nets"], row["count"], row["cause"]) == (["A", "B"], 2, "router_defect")
    assert (row["required_mm"], row["actual_mm"]) == (0.2, 0.11)
    assert "lowered its own rule to close B" in row["evidence"]
    assert len(out["regions"]) == 2 and row["regions"] == ["r1", "r2"]
    assert set(cli.rules) == {"b.kicad_pcb"}, "graded under the original board's rules"
    assert out["causes"] == {"router_defect": 2} and not out["clean"]


def test_an_error_the_input_already_had_is_not_the_routes(tmp_path):
    routed = _files(tmp_path)
    old = {"violations": [_error("clearance", _item("Pad 1 [A] of U1"), _item("Pad 2 [B] of U1"))]}
    out = ex.explain_route(str(routed), probe=False, cli=FakeCli(b=old, b_routed=old))
    assert out["clean"] and out["rows"] == [] and out["errors_by_type"] == {"clearance": 1}


@pytest.mark.parametrize("kind,text,items,facts,cause", [
    ("solder_mask_bridge", "", ("Track [A] on F.Cu", "Pad 1 [B] of U1"), {}, "rule_gap"),
    ("annular_width", "min 0.2 mm; actual 0.1500 mm", ("Via [A] on F.Cu - B.Cu",), {}, "rule_gap"),
    ("annular_width", "min 0.2 mm; actual 0.0750 mm", ("Via [A] on F.Cu - B.Cu",), {},
     "router_defect"),
    ("copper_edge_clearance", "", ("Track [A] on F.Cu", "Segment on Edge.Cuts"),
     {"edge_keepout": {"applied": False, "reason": "not a rectangle"}}, "rule_gap"),
    ("copper_edge_clearance", "", ("Track [A] on F.Cu", "Segment on Edge.Cuts"),
     {"edge_keepout": {"applied": True}}, "router_defect"),
    ("copper_edge_clearance", "", ("Track [A] on F.Cu", "Segment on Edge.Cuts"), {},
     "router_defect"),
    ("starved_thermal", "", ("Zone [GND] on F.Cu", "Pad 1 [GND] of U1"), {}, "pour_gap"),
    ("clearance", "", ("Zone [GND] on F.Cu", "Pad 1 [B] of U1"), {}, "unknown"),
])
def test_the_cause_of_each_kind_of_error(tmp_path, kind, text, items, facts, cause):
    rep = {"violations": [_error(kind, *(_item(i) for i in items), text=text)]}
    routed = _files(tmp_path, facts=facts, engine="freerouting")
    out = ex.explain_route(str(routed), probe=False, cli=FakeCli(b_routed=rep))
    assert [r["cause"] for r in out["rows"]] == [cause]
    assert cause in CAUSES and out["treatments"][0]["means"] == CAUSES[cause]


def test_a_mask_bridge_on_copper_that_breaks_clearance_is_the_routers():
    pair = [_item("Track [A] on F.Cu"), _item("Pad 1 [B] of U1")]
    keys = {ee.item_key(_error("clearance", *pair))}
    assert ee.classify(_error("solder_mask_bridge", *pair), {"classes": []}, keys)[0] \
        == "router_defect"


# --- edge strips ------------------------------------------------------------------------

def _inside(p, ring) -> bool:
    hit = False
    for a, b in zip(ring, [*ring[1:], ring[0]], strict=True):
        if (a[1] > p[1]) != (b[1] > p[1]) and \
                p[0] < (b[0] - a[0]) * (p[1] - a[1]) / (b[1] - a[1]) + a[0]:
            hit = not hit
    return hit


@pytest.mark.parametrize("ring", [L_OUTLINE, L_OUTLINE[::-1]])
def test_strips_lie_inside_every_edge_whichever_way_the_outline_runs(tmp_path, ring):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(_board(ring))
    strips = ee.edge_strips(pcb, 0.4, 0.2)
    assert len(strips) == 6
    for s in strips:
        centre = [sum(c) / 4 for c in zip(*s["polygon_mm"], strict=True)]
        assert _inside(centre, L_OUTLINE), s
    assert validate_intent({"keepouts": strips})[1] == []


def test_strips_line_a_cut_out_on_the_board_side_and_leave_a_pad_reachable(tmp_path):
    hole = [(10, 10), (14, 10), (14, 14), (10, 14)]
    extra = "\n".join(
        f' (gr_line (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (stroke (width 0.1) (type solid)) '
        f'(layer "Edge.Cuts"))' for a, b in zip(hole, [*hole[1:], hole[0]], strict=True))
    extra += ('\n (footprint "x:J" (layer "F.Cu") (at 20 0.6) (property "Reference" "J1")'
              ' (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 1 "A")))')
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(_board(extra=extra))
    strips = ee.edge_strips(pcb, 0.4, 0.2)
    centres = [[sum(c) / 4 for c in zip(*s["polygon_mm"], strict=True)] for s in strips]
    assert not any(_inside(c, hole) for c in centres)
    assert sum(9 < c[0] < 15 and 9 < c[1] < 15 for c in centres) == 4
    top = [s["polygon_mm"] for s, c in zip(strips, centres, strict=True) if c[1] < 0.5]
    assert len(top) == 2, "the pad opens a window"
    assert not any(min(p[0] for p in t) < 20 < max(p[0] for p in t) for t in top)


# --- causes of opens ---------------------------------------------------------------------

def _open(net: str, *at) -> dict:
    return {"type": "unconnected_items", "severity": "error", "items": [
        _item(f"Pad 1 [{net}] of U1", *at[0]), _item(f"Pad 2 [{net}] of J1", *at[1])]}


def _diagnoser(monkeypatch, answers: dict) -> list:
    """``answers[(planes, ripup)] = (closed nets, {failed net: kind})``."""
    calls = []

    def fake(pcb, *, route_nets, max_ripup, allow_plane_layer_routing, **_kw):
        calls.append((allow_plane_layer_routing, max_ripup, tuple(route_nets),
                      Path(pcb).with_suffix(".kicad_pro").is_file()))
        closed, failed = answers[(allow_plane_layer_routing, max_ripup)]
        return {"ok": True, "routed_nets": list(closed), "elapsed_s": 1.0,
                "failed": [{"net": n, "blocker_kind": k, "stuck_at": [], "blocking_objects": [
                    {"kind": "track", "net": "B", "pos_mm": [2, 2], "layer": "F.Cu"}]}
                    for n, k in failed.items()]}
    monkeypatch.setattr(
        "silkrein.route.autorouter.routability_diagnose.diagnose_routability", fake)
    return calls


PLANES = {"plane_layers": {"layers": ["In1.Cu"], "allow_plane_layer_routing": False}}
STUCK = {"A": "congestion"}


@pytest.mark.parametrize("answers,facts,cause,n_probes", [
    ({(False, 0): (["A"], {})}, {}, "unfinished", 1),
    ({(False, 0): (["A"], {})}, {"timed_out": True}, "time", 1),
    ({(False, 0): ([], STUCK), (False, 8): (["A"], {})}, {}, "order", 2),
    ({(False, 0): ([], STUCK), (False, 8): (["A"], {"B": "congestion"})}, {}, "full_channel", 2),
    ({(False, 0): ([], STUCK), (False, 8): ([], STUCK), (True, 8): (["A"], {})}, PLANES,
     "plane_layer", 3),
    ({(False, 0): ([], STUCK), (False, 8): ([], {"A": "placement"}), (True, 8): ([], STUCK)},
     PLANES, "walled_pad", 3),
    ({(False, 0): ([], STUCK), (False, 8): ([], {"A": "placement"})}, {}, "walled_pad", 2),
    ({(False, 0): ([], STUCK), (False, 8): ([], STUCK)}, {}, "unknown", 2),
])
def test_the_cause_of_an_open_net(tmp_path, monkeypatch, answers, facts, cause, n_probes):
    calls = _diagnoser(monkeypatch, answers)
    routed = _files(tmp_path, facts=facts)
    out = ex.explain_route(str(routed), cli=FakeCli(
        b_routed={"unconnected_items": [_open("A", (1, 1), (4, 5))]}))
    (row,) = out["rows"]
    assert (row["cause"], len(calls), len(out["probes"])) == (cause, n_probes, n_probes)
    assert row["gap_mm"] == 5.0 and all(c[3] for c in calls), "probed under a project"
    if cause not in ("unfinished", "time"):
        assert row["blockers"][0]["net"] == "B"


def test_a_poured_net_needs_no_probe_and_a_zones_corner_is_not_the_gap(tmp_path, monkeypatch):
    calls = _diagnoser(monkeypatch, {})
    zone = (' (zone (net 3) (net_name "GND") (layer "F.Cu") (polygon (pts (xy 1 1) (xy 9 1) '
            '(xy 9 9))))').replace(" (polygon", "\n (polygon")
    routed = _files(tmp_path, routed_extra=zone)
    v = {"type": "unconnected_items", "items": [_item("Zone [GND] on F.Cu, priority 0", 0, 0),
                                                _item("Via [GND] on F.Cu - B.Cu", 30, 20)]}
    out = ex.explain_route(str(routed), cli=FakeCli(b_routed={"unconnected_items": [v]}))
    (row,) = out["rows"]
    assert (row["cause"], row["gap_mm"], row["at_mm"]) == ("pour_gap", None, [(30.0, 20.0)])
    assert calls == [] and out["treatments"][0]["patch"] == {"dials": {"confirm_pour": True}}


def test_without_a_probe_it_says_so(tmp_path):
    rep = {"unconnected_items": [_open("A", (1, 1), (4, 5))]}
    out = ex.explain_route(str(_files(tmp_path)), probe=False, cli=FakeCli(b_routed=rep))
    assert out["rows"][0]["cause"] == "unknown" and "not probed" in out["rows"][0]["evidence"]
    out = ex.explain_route(str(_files(tmp_path, facts={"timed_out": True, "budget_s": 600.0})),
                           probe=False, cli=FakeCli(b_routed=rep))
    assert out["rows"][0]["cause"] == "time" and out["stopped"]["timed_out"]
    assert out["treatments"][0]["patch"] == {"dials": {"timeout_s": 1200.0}}


def test_the_distance_to_the_corridor(tmp_path):
    corridor = {"name": "top", "layer": "F.Cu", "nets": ["A"],
                "polygon_mm": [[0, 0], [40, 0], [40, 5], [0, 5]]}
    tracks = ('\n (segment (start 2 2) (end 12 2) (width 0.2) (layer "F.Cu") (net 1))'
              '\n (segment (start 2 15) (end 6 15) (width 0.2) (layer "F.Cu") (net 1))')
    routed = _files(tmp_path, routed_extra=tracks, intent={"corridors": [corridor]})
    out = ex.explain_route(str(routed), probe=False, cli=FakeCli(
        b_routed={"unconnected_items": [_open("A", (12, 2), (2, 15))]}))
    (row,) = out["rows"]
    assert row["corridor"] == [{"corridor": "top", "layer": "F.Cu",
                                "gap_ends_to_it_mm": [0.0, 10.0], "track_mm": 14.0, "track_inside_mm": 10.0,
                                "farthest_track_mm": 10.0}]
    assert row["laid"] == {"track_mm": 14.0, "vias": 0}


def test_a_probe_pattern_matches_only_its_own_net():
    import fnmatch
    for net in ("/D[0]", "A*", "Net-(U1-Pad?)"):
        assert fnmatch.fnmatchcase(net, ex._literal(net))
        assert not fnmatch.fnmatchcase(re.sub(r"[*?\[]", "x", net), ex._literal(net))


def test_without_the_input_board_it_refuses(tmp_path):
    routed = _files(tmp_path, record=False)
    lone = tmp_path / "lone.kicad_pcb"
    lone.write_text(routed.read_text())
    assert ex.explain_route(str(lone))["error"] == "no_input_board"
    assert ex.explain_route(str(tmp_path / "x.kicad_pcb"))["error"] == "no_such_board"
    out = ex.explain_route(str(routed), probe=False, cli=FakeCli())
    assert out["ok"] and "no route record" in out["notes"][0]


def test_every_patch_it_offers_is_a_valid_intent(tmp_path, monkeypatch):
    _diagnoser(monkeypatch, {(False, 0): ([], STUCK), (False, 8): (["A"], {})})
    rep = {"unconnected_items": [_open("A", (1, 1), (4, 5))], "violations": [
        _error("copper_edge_clearance", _item("Track [A] on F.Cu"), _item("Segment on Edge.Cuts"),
               text="edge clearance 0.5000 mm; actual 0.2 mm"),
        _error("solder_mask_bridge", _item("Track [B] on F.Cu"), _item("Pad 1 [A] of U1")),
        _error("clearance", _item("Track [B] on F.Cu", 9), _item("Pad 1 [A] of U1", 9))]}
    for engine in ("krt", "freerouting", "trouting", "gridless", "best", "topola"):
        routed = _files(tmp_path, engine=engine, outline=L_OUTLINE,
                        facts={"edge_keepout": {"applied": False, "reason": "x"}})
        out = ex.explain_route(str(routed), cli=FakeCli(b_routed=rep))
        patches = {t["cause"]: t["patch"] for t in out["treatments"]}
        assert set(patches) == {"order", "rule_gap", "router_defect"}
        assert len(patches["rule_gap"]["keepouts"]) == 6 and patches["rule_gap"]["net_classes"]
        for patch in filter(None, patches.values()):
            assert validate_intent(pl.patch_intent({}, patch))[1] == [], (engine, patch)


# --- the patch -------------------------------------------------------------------------------

def test_a_patch_changes_named_items_by_name():
    intent = {"net_classes": [{"name": "a", "nets": ["A"], "clearance_mm": 0.2},
                              {"name": "b", "nets": ["B"]}],
              "objective": {"vias": 2.0}, "net_order": ["A"], "dials": {"tries": 2}}
    kept = json.dumps(intent)
    out = pl.patch_intent(intent, {
        "net_classes": {"a": {"clearance_mm": 0.3}, "b": None, "c": {"nets": ["GND"]}},
        "objective": {"vias": None, "bends": 3}, "net_order": ["B"], "dials": None})
    assert out == {"net_classes": [{"name": "a", "nets": ["A"], "clearance_mm": 0.3},
                                   {"name": "c", "nets": ["GND"]}],
                   "objective": {"bends": 3}, "net_order": ["B"]}
    out = pl.patch_intent(intent, {"net_classes": [{"name": "b", "priority": 3}, {"name": "d"}]})
    assert [c["name"] for c in out["net_classes"]] == ["a", "b", "d"], "a list adds, not replaces"
    assert json.dumps(intent) == kept
    assert "net_classes" not in pl.patch_intent(intent, {"net_classes": None})


class Loop:
    """``route_with_intent`` + ``patch_route`` over a router that writes scripted results."""

    def __init__(self, tmp_path, opens):
        self.src = tmp_path / "b.kicad_pcb"
        self.src.write_text(_board())
        self.src.with_suffix(".kicad_pro").write_text(_pro())
        self.calls, self.opens = [], opens
        self.cli = FakeCli(**{name: {"unconnected_items": [
            _open("A", (1, 1 + i), (4, 5 + i)) for i in range(n)]} for name, n in opens.items()})
        self.write = True

    def route(self, pcb, *, out_pcb, engine, best_arms, **kw):
        self.calls.append({"engine": engine, "out": Path(out_pcb).name, **kw})
        if not self.write:
            return {"ok": False, "stage": "route", "reason": "boom"}
        Path(out_pcb).write_text(_board())
        return {"ok": True, "pcb_out": out_pcb, "engine": engine, "vias": 3, "track_mm": 9.0}

    def start(self, intent=None, **kw):
        return route_with_intent(str(self.src), intent or {}, route_fn=self.route,
                                 out_pcb=str(self.src.with_name("r.kicad_pcb")), **kw)

    def patch(self, board, patch, **kw):
        return pl.patch_route(str(self.src.with_name(board)), patch, route_fn=self.route,
                              cli=self.cli, **kw)


def test_the_loop_routes_the_original_board_and_keeps_every_round(tmp_path):
    loop = Loop(tmp_path, {"r": 3, "r_round1": 5, "r_round2": 1, "r_round3": 2})
    loop.start({"objective": {"vias": 2}}, engine="trouting", timeout_s=77.0)
    one = loop.patch("r.kicad_pcb", {"dials": {"tries": 6}})
    assert (one["ok"], one["round"], one["open"], one["better"]) == (True, 1, 5, False)
    assert one["best"]["round"] == 0 and one["rounds_left"] == 2 and not one["clean"]
    two = loop.patch("r.kicad_pcb", {"dials": {"engine": "krt"}})
    assert two["better"] and two["before"]["round"] == 0
    assert Path(two["best"]["pcb"]).name == "r.round2.kicad_pcb"
    assert loop.calls[1]["timeout_s"] == 77.0 and loop.calls[1]["engine"] == "trouting"
    assert loop.calls[2]["engine"] == "krt"
    doc = json.loads((tmp_path / "r.kicad_mcp.rounds.json").read_text())
    assert [r["round"] for r in doc["rounds"]] == [0, 1, 2]
    assert doc["rounds"][2]["patch"] == {"dials": {"engine": "krt"}}
    assert doc["rounds"][2]["intent"]["objective"]["vias"] == 2
    assert str(tmp_path) not in (tmp_path / "r.kicad_mcp.rounds.json").read_text()
    assert set(loop.cli.rules) == {"b.kicad_pcb"}, "every round graded under the original rules"
    # a round's own board carries the loop on: its intent is the one patched
    three = loop.patch("r.round2.kicad_pcb", {"net_order": ["A"]})
    assert three["round"] == 3 and loop.calls[3]["engine"] == "krt"
    assert three["stopped_because"] == "round_cap" and three["rounds_left"] == 0
    over = loop.patch("r.round2.kicad_pcb", {"net_order": ["B"]}, max_rounds=9)
    assert over["error"] == "loop_over" and len(loop.calls) == 4


def test_a_clean_round_ends_the_loop(tmp_path):
    loop = Loop(tmp_path, {"r": 1})
    loop.start()
    out = loop.patch("r.kicad_pcb", {"net_order": ["A"]})
    assert out["clean"] and out["stopped_because"] == "clean" and out["rounds_left"] == 0
    assert loop.patch("r.kicad_pcb", {"net_order": ["B"]})["error"] == "loop_over"


def test_a_patch_that_changes_nothing_or_is_wrong_uses_no_round(tmp_path):
    loop = Loop(tmp_path, {"r": 2, "r_round1": 2})
    loop.start({"net_order": ["A"]})
    assert loop.patch("r.kicad_pcb", {"net_order": ["A"]})["error"] == "already_tried"
    assert loop.patch("r.kicad_pcb", {})["error"] == "already_tried"
    bad = loop.patch("r.kicad_pcb", {"dials": {"via_cost": 9}})
    assert bad["error"] == "invalid_intent" and bad["errors"][0]["path"] == "dials.via_cost"
    assert loop.patch("r.kicad_pcb", ["x"])["error"] == "invalid_patch"
    assert len(loop.calls) == 1
    assert loop.patch("r.kicad_pcb", {"net_order": ["B"]})["round"] == 1
    assert loop.patch("r.round1.kicad_pcb", {"net_order": ["A"]})["error"] == "already_tried"


def test_a_round_with_no_board_counts_and_is_never_best(tmp_path):
    loop = Loop(tmp_path, {"r": 2})
    loop.start()
    loop.write = False
    out = loop.patch("r.kicad_pcb", {"net_order": ["A"]})
    assert (out["ok"], out["pcb_out"], out["reason"]) == (False, None, "boom")
    assert out["best"]["round"] == 0 and out["rounds_left"] == 2


def test_a_board_an_earlier_route_left_is_not_this_routes(tmp_path):
    loop = Loop(tmp_path, {})
    loop.start()
    loop.write = False
    loop.start({"net_order": ["A"]})
    out = ex.explain_route(str(tmp_path / "r.kicad_pcb"), cli=loop.cli)
    assert out["open"] is None and "boom" in out["notes"][0]


def test_the_loop_needs_a_record_and_the_same_input(tmp_path):
    loop = Loop(tmp_path, {"r": 2})
    assert loop.patch("b.kicad_pcb", {"net_order": ["A"]})["error"] == "no_route_record"
    loop.start()
    loop.src.write_text(_board(L_OUTLINE))
    assert loop.patch("r.kicad_pcb", {"net_order": ["A"]})["error"] == "input_changed"
    assert len(loop.calls) == 1


def test_the_best_round_is_chosen_as_engine_best_chooses():
    rows = [{"open": 0, "new_errors": 2}, {"open": 3, "new_errors": 0}, {"open": None},
            {"open": 1, "new_errors": 0, "vias": 9}, {"open": 1, "new_errors": 0, "vias": 4}]
    assert min(rows, key=pl._rank) is rows[4]
    assert max(rows, key=pl._rank) is rows[2]


# --- the tools ----------------------------------------------------------------------------------

def test_the_tools_name_the_room_beside_a_walled_pad(monkeypatch):
    from silkrein.server.tools import route_explain as tool
    report = {"ok": True, "via_room": {"blocked": [{"pad": "U2.Y6"}]}, "sides": [
        {"part": "U2", "side": "top", "gaps": [
            {"between": ["R1", "R2"], "at": [1, 2], "need": 4, "fit": 2, "pins": ["Y6"],
             "fits": False},
            {"between": ["R2", "R3"], "at": [1, 2], "need": 1, "fit": 2, "pins": ["Y6"],
             "fits": True}]}]}
    monkeypatch.setattr("silkrein.layout.authoring.pcb.placement_channels."
                        "report_placement_channels", lambda _p: report)
    rows = [{"kind": "open", "cause": "walled_pad",
             "between": [["Pad Y6 [+5V] of U2 on F.Cu", "PTH pad 10 [+5V] of J3"]]},
            {"kind": "open", "cause": "order", "between": [["Pad Y6 [+5V] of U2 on F.Cu"]]}]
    tool._room("x", rows)
    assert rows[0]["room"] == {"no_room_for_a_via": ["U2.Y6"], "tight_gaps": [
        {"part": "U2", "side": "top", "between": ["R1", "R2"], "at": [1, 2], "need": 4, "fit": 2}]}
    assert "room" not in rows[1]


def test_edge_distance_is_to_the_nearest_side():
    assert ex._to_polygon((10, 15), [(0, 0), (40, 0), (40, 5), (0, 5)]) == 10
    assert ex._to_polygon((10, 3), [(0, 0), (40, 0), (40, 5), (0, 5)]) == 0
    assert math.isclose(ex._to_polygon((43, 9), [(0, 0), (40, 0), (40, 5), (0, 5)]), 5)
