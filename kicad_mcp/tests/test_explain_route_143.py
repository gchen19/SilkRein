"""#143: why a routed board is not clean, and the bounded loop of intent patches."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.route import explain as ex
from silkrein.route import explain_board as eb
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
    """Serves a DRC report per board: ``reports[file name]``; anything else is clean, and
    ``None`` is a board KiCad could not read. ``rules``: the project and custom rules that lay
    beside each board it was given, which is what KiCad grades it under."""

    def __init__(self, **reports):
        self.reports, self.rules = reports, []

    def drc(self, pcb, **_kw):
        pcb = Path(pcb)
        dru = pcb.with_suffix(".kicad_dru")
        self.rules.append((pcb.with_suffix(".kicad_pro").read_text(),
                           dru.read_text() if dru.is_file() else None))
        rep = self.reports.get(pcb.name.removesuffix(".kicad_pcb").replace(".", "_"), {})
        if rep is None:
            return SimpleNamespace(report=None, stderr="cannot load the board")
        return SimpleNamespace(report={"violations": [], "unconnected_items": [], **rep})


def _files(tmp_path, *, outline=((0, 0), (40, 0), (40, 30), (0, 30)), routed_extra="",
           record=True, facts=None, intent=None, engine="krt", args=None) -> Path:
    src = tmp_path / "b.kicad_pcb"
    src.write_text(_board(outline))
    src.with_suffix(".kicad_pro").write_text(_pro())
    routed = tmp_path / "b.routed.kicad_pcb"
    routed.write_text(_board(outline, routed_extra))
    if record:
        run_record.write(routed, source=src, engine=engine, best_arms=None, intent=intent or {},
                         result={"ok": True, **(facts or {})}, route_kw=args or {"timeout_s": 60.0})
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
    assert set(cli.rules) == {(_pro(), None)}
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


@pytest.mark.parametrize(("kind", "facts", "said"), [
    ("copper_edge_clearance", {"edge_keepout": {"applied": True, "unwalled_loops": 2}},
     "no wall along 2 edge loop(s)"),
    ("hole_clearance", {"hole_clearance_not_told": {"pad_too_near": 1, "slots": 2}},
     "3 unplated hole(s) state a clearance"),
])
def test_what_the_router_was_not_told_is_in_the_evidence(tmp_path, kind, facts, said):
    rep = {"violations": [_error(kind, _item("Track [A] on F.Cu"), _item("Segment on Edge.Cuts"))]}
    out = ex.explain_route(str(_files(tmp_path, facts=facts, engine="freerouting")), probe=False,
                           cli=FakeCli(b_routed=rep))
    assert said in out["rows"][0]["evidence"]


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
    """``answers[(planes, ripup)] = (closed nets, {failed net: kind})``; ``"bare"``: on the
    unrouted board."""
    calls = []

    def fake(pcb, *, route_nets, max_ripup, allow_plane_layer_routing, **_kw):
        calls.append((allow_plane_layer_routing, max_ripup, tuple(route_nets),
                      Path(pcb).with_suffix(".kicad_pro").is_file()))
        bare = "bare" in answers and Path(pcb).name == "b.kicad_pcb"
        closed, failed = answers["bare" if bare else (allow_plane_layer_routing, max_ripup)]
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
     PLANES, "walled_pad", 4),
    ({(False, 0): ([], STUCK), (False, 8): ([], {"A": "placement"})}, {}, "walled_pad", 3),
    ({(False, 0): ([], STUCK), (False, 8): ([], {"A": "placement"}), "bare": (["A"], {})}, {},
     "order", 3),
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


def test_a_net_the_probe_is_silent_on_is_not_walled(tmp_path, monkeypatch):
    """KRT can answer for some of the nets it was asked about (``partial``)."""
    from silkrein.route.autorouter import routability_diagnose as rd
    shut = {"A": "placement", "B": "placement"}
    _diagnoser(monkeypatch, {(False, 0): ([], shut), (False, 8): ([], shut),
                             "bare": ([], {"A": "placement"})})
    whole = rd.diagnose_routability
    monkeypatch.setattr(rd, "diagnose_routability", lambda pcb, **kw: (
        lambda d: d | {"ok": len(d["failed"]) == 2, "partial": len(d["failed"]) < 2})(
            whole(pcb, **kw)))
    out = ex.explain_route(str(_files(tmp_path)), cli=FakeCli(b_routed={"unconnected_items": [
        _open("A", (1, 1), (4, 5)), _open("B", (2, 1), (5, 5))]}))
    assert {r["nets"][0]: r["cause"] for r in out["rows"]} == {"A": "walled_pad", "B": "unknown"}
    assert [p.get("no_verdict") for p in out["probes"]] == [None, None, ["B"]]


@pytest.mark.parametrize("also_failed", [True, False])
def test_a_net_krt_reaches_only_below_the_rules_is_not_walled(tmp_path, monkeypatch, also_failed):
    from silkrein.route.autorouter import routability_diagnose as rd
    shut = {"A": "placement"}
    _diagnoser(monkeypatch, {(False, 0): ([], shut), (False, 8): ([], shut), "bare": ([], shut)})
    whole, asked = rd.diagnose_routability, []

    def thin_on_the_bare_board(pcb, **kw):
        d = whole(pcb, **kw)
        asked.append(pcb)
        if len(asked) == 3:
            d = d | {"sub_rule_rescued": ["A"], "failed": d["failed"] if also_failed else []}
        return d
    monkeypatch.setattr(rd, "diagnose_routability", thin_on_the_bare_board)
    out = ex.explain_route(str(_files(tmp_path)), cli=FakeCli(
        b_routed={"unconnected_items": [_open("A", (1, 1), (4, 5))]}))
    (row,) = out["rows"]
    assert row["cause"] == "unknown" and "smaller than the rules allow" in row["evidence"]
    assert out["probes"][-1]["below_the_rules"] == ["A"]


def test_a_poured_net_needs_no_probe_and_a_zones_corner_is_not_the_gap(tmp_path, monkeypatch):
    calls = _diagnoser(monkeypatch, {})
    zone = (' (zone (net 3) (net_name "GND") (layer "F.Cu") (polygon (pts (xy 1 1) (xy 9 1) '
            '(xy 9 9))))').replace(" (polygon", "\n (polygon")
    routed = _files(tmp_path, routed_extra=zone)
    v = {"type": "unconnected_items", "items": [_item("Zone [GND] on F.Cu, priority 0", 0, 0),
                                                _item("Via [GND] on F.Cu - B.Cu", 8, 4)]}
    out = ex.explain_route(str(routed), cli=FakeCli(b_routed={"unconnected_items": [v]}))
    (row,) = out["rows"]
    assert (row["cause"], row["gap_mm"], row["at_mm"]) == ("pour_gap", None, [(8.0, 4.0)])
    assert row["evidence"] == "a pad, via or track of the net is cut off from the pour"
    assert calls == [] and out["treatments"][0]["patch"] == {
        "dials": {"confirm_pour": True, "pad_spokes": True}}


def test_without_a_probe_it_says_so(tmp_path):
    rep = {"unconnected_items": [_open("A", (1, 1), (4, 5))]}
    out = ex.explain_route(str(_files(tmp_path)), probe=False, cli=FakeCli(b_routed=rep))
    assert out["rows"][0]["cause"] == "unknown" and "not probed" in out["rows"][0]["evidence"]
    out = ex.explain_route(str(_files(tmp_path, facts={"timed_out": True, "budget_s": 210.0},
                                      args={"timeout_s": 600.0})), probe=False,
                           cli=FakeCli(b_routed=rep))
    assert out["rows"][0]["cause"] == "time" and out["stopped"]["timed_out"]
    assert out["stopped"]["budget_s"] == 210.0
    assert out["treatments"][0]["patch"] == {"dials": {"timeout_s": 1200.0}}, "of the whole route"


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
                                "gap_ends_to_it_mm": [0.0, 10.0], "track_mm": 14.0,
                                "track_inside_mm": 10.0, "farthest_track_mm": 10.0}]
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


def test_a_bus_net_and_an_escaped_net_are_named_as_the_board_names_them():
    table = eb.net_table(["D[0]", "A{slash}B", "PLAIN"])
    v = {"items": [_item("Track [D[0]] on F.Cu, length 1 mm"), _item("Pad 1 [A/B] of U1 on F.Cu"),
                   _item("Pad 2 [<no net>] of U1"), _item("Segment on Edge.Cuts")]}
    assert eb.nets_of(v, table) == ["A{slash}B", "D[0]"]


def test_a_gap_that_ends_at_a_track_is_measured_to_the_track(tmp_path):
    track = ('\n (segment (start 1 1) (end 2 2) (width 0.2) (layer "F.Cu") (net 1))'
             '\n (segment (start 2 2) (end 12 2) (width 0.2) (layer "F.Cu") (net 1))')
    v = {"items": [_item("Track [A] on F.Cu, length 10 mm", 2, 2), _item("Pad 1 [A] of U1", 11, 6)]}
    out = ex.explain_route(str(_files(tmp_path, routed_extra=track)), probe=False,
                           cli=FakeCli(b_routed={"unconnected_items": [v]}))
    assert (out["rows"][0]["gap_mm"], out["rows"][0]["at_mm"]) == (4.0, [(11.0, 2.0), (11.0, 6.0)])


def test_an_end_outside_the_pour_is_a_tracks_job(tmp_path, monkeypatch):
    """Two rows for one net: what its small pour should join, and what a track should. The
    zone is written as KiCad 6 indents it."""
    _diagnoser(monkeypatch, {(False, 0): (["A"], {})})
    zone = ('\n  (zone (net 1) (net_name "A") (layer "F.Cu")\n    (polygon\n      (pts\n'
            '        (xy 1 1) (xy 9 1) (xy 9 9) (xy 1 9)\n      )\n    )\n  )')
    zones = {"items": [_item("Zone [A] on F.Cu"), _item("Zone [A] on B.Cu")]}
    out = ex.explain_route(str(_files(tmp_path, routed_extra=zone)), cli=FakeCli(
        b_routed={"unconnected_items": [_open("A", (2, 2), (8, 8)), zones,
                                        _open("A", (2, 2), (30, 20))]}))
    rows = {r["cause"]: r for r in out["rows"]}
    assert (rows["pour_gap"]["count"], rows["unfinished"]["count"]) == (2, 1)
    assert "in pieces" in rows["pour_gap"]["evidence"]


def test_a_region_counts_what_lies_in_it(tmp_path):
    rep = {"violations": [_error("clearance", _item("Track [A] on F.Cu", x, 5, f"u{x}"))
                          for x in (5, 6, 30)]}
    out = ex.explain_route(str(_files(tmp_path)), probe=False, cli=FakeCli(b_routed=rep))
    assert [r["errors"] for r in out["regions"]] == [2, 1] and out["rows"][0]["count"] == 3


def test_max_rows_caps_both_lists_and_zero_means_all(tmp_path):
    routed = _files(tmp_path)
    cli = FakeCli(b_routed={"unconnected_items": [_open("A", (1, 1), (4, 5)),
                                                  _open("B", (30, 20), (33, 24))]})

    def sizes(n):
        o = ex.explain_route(str(routed), probe=False, cli=cli, max_rows=n)
        return [len(o["rows"]), o["rows_left_out"], len(o["regions"]), o["regions_left_out"]]
    assert sizes(0) == [2, 0, 2, 0] and sizes(1) == [1, 1, 1, 1]


def test_the_routed_boards_own_project_is_not_what_grades_it(tmp_path):
    routed = _files(tmp_path)
    (tmp_path / "b.kicad_dru").write_text("mine")
    routed.with_suffix(".kicad_pro").write_text("{}")
    ex.explain_route(str(routed), probe=False, cli=(cli := FakeCli()))
    assert set(cli.rules) == {(_pro(), "mine")}
    assert {p.name for p in tmp_path.iterdir()} == {
        "b.kicad_pcb", "b.kicad_pro", "b.kicad_dru", "b.routed.kicad_pcb", "b.routed.kicad_pro",
        "b.routed.kicad_mcp.route.json"}, "nothing is left behind"


# Two lines drawn on the mask, a pad of A beside the first, a pour of GND on the back under all.
DRAWN = """ (gr_line (start 10 10) (end 14 10) (stroke (width 0.2) (type solid))
  (layer "F.Mask") (uuid "open1"))
 (footprint "x:U" (layer "F.Cu") (at 20 20) (property "Reference" "U4")
  (pad "" smd rect (at 0 0) (size 2 2) (layers "F.Mask") (uuid "open2"))
  (pad "1" smd rect (at -10 -10) (size 1 1) (layers "F.Cu") (net 1 "A") (uuid "pad1")))
 (zone (net 3) (net_name "GND") (layer "B.Cu")
  (polygon (pts (xy 0 0) (xy 40 0) (xy 40 30) (xy 0 30))))"""


def _drawn(tmp_path, *laid: str, uuids=True):
    text = DRAWN if uuids else re.sub(r" \(uuid \"open\d\"\)", "", DRAWN)
    routed = _files(tmp_path, routed_extra=text + "\n" + "\n".join(laid))
    (tmp_path / "b.kicad_pcb").write_text(_board(extra=text))

    def nets(*copper: str, had=("Pad 1 [A] of U4 on F.Cu",), opening=1) -> list:
        line = ("Segment on F.Mask", 10, 10) if opening == 1 else (
            "Pad [<no net>] of U4 on F.Mask", 20, 20)

        def report(rows) -> dict:
            return {"violations": [_error("solder_mask_bridge", _item(
                *line, uuid=f"open{opening}" if uuids else ""), _item(c)) for c in rows]}
        out = ex.explain_route(str(routed), probe=False,
                               cli=FakeCli(b=report(had), b_routed=report(copper)))
        assert all(r["evidence"] == ee.DRAWN_MASK for r in out["rows"])
        assert out["errors_by_type"].get("solder_mask_bridge", 0) >= len(out["rows"])
        return [n for r in out["rows"] for n in r["nets"]]
    return nets


def _seg(net: int, y: float, layer="F.Cu", x=10.0) -> str:
    return (f' (segment (start {x} {y}) (end {x + 4} {y}) (width 0.2) (layer "{layer}")'
            f' (net {net}) (uuid "t{net}{y}{layer}"))')


@pytest.mark.parametrize("uuids", [True, False])
def test_a_net_the_route_brings_into_a_drawn_opening_is_new_whatever_kicad_names(
        tmp_path, uuids):
    """KiCad names some of the nets in an opening, and which ones changes from run to run."""
    a, b, gnd = "Pad 1 [A] of U4 on F.Cu", "Track [B] on F.Cu", "Track [GND] on F.Cu"
    nets = _drawn(tmp_path, _seg(1, 10), _seg(2, 10.05), uuids=uuids)
    assert nets(b) == nets(a) == nets(a, b) == nets(a, had=()) == ["B"]
    # the back's GND pour is not in an opening on the front, and the count alone would hide it
    nets = _drawn(tmp_path, _seg(3, 10), uuids=uuids)
    assert nets(gnd, had=(a,)) == ["GND"] == nets(a)
    assert nets() == [], "KiCad reports no bridge"


@pytest.mark.parametrize("y,found", [(10.25, ["B"]), (10.32, [])])
def test_copper_near_a_drawn_opening_counts_up_to_the_mask_clearance(tmp_path, y, found):
    # 0.1 + 0.1 mm of half widths, and the board's pad_to_mask_clearance is 0.1
    assert _drawn(tmp_path, _seg(2, y))("Pad 1 [A] of U4 on F.Cu") == found


def test_a_pad_with_no_copper_is_a_drawn_opening(tmp_path):
    via = "Via [B] on F.Cu - B.Cu"
    nets = _drawn(tmp_path, _seg(2, 20, x=19))
    assert nets(via, had=(), opening=2) == ["B"]
    # the same net was there: KiCad said so of the input
    assert nets(via, had=("Pad 8 [B] of U4 on F.Cu",), opening=2) == []


@pytest.mark.parametrize("name", ["b", "b_routed"])
def test_a_board_kicad_cannot_check_is_never_clean(tmp_path, name):
    out = ex.explain_route(str(_files(tmp_path)), cli=FakeCli(**{name: None}))
    assert (out["ok"], out["error"]) == (False, "drc_failed") and "cannot load" in out["reason"]
    assert ex.explain_route(str(tmp_path / "b.kicad_pro"))["error"] == "not_a_board"


@pytest.mark.parametrize("args,via,intent", [
    (None, 0.8, None), ({"derived_rules": False}, 0.6, None),
    (None, 0.9, {"net_classes": [{"name": "W", "nets": ["A"], "via_diameter_mm": 0.9,
                                  "via_drill_mm": 0.4}]})])
def test_the_probe_runs_under_the_routes_rules_and_a_lowered_rule_closes_nothing(
        tmp_path, monkeypatch, args, via, intent):
    routed = _files(tmp_path, args=args, intent=intent, facts={"partial": True, "plane_layers": {
        "layers": ["In1.Cu"], "allow_plane_layer_routing": True}})
    (tmp_path / "b.kicad_dru").write_text("mine")
    # the class via (0.6 / 0.3) has less ring than the board allows: autoroute routes with 0.8
    (tmp_path / "b.kicad_pro").write_text(_pro(min_via_annular_width=0.25))
    routed.with_suffix(".kicad_pro").write_text("{}")
    calls = []

    def fake(pcb, *, route_nets, max_ripup, allow_plane_layer_routing, **_kw):
        calls.append((allow_plane_layer_routing, Path(pcb).with_suffix(".kicad_dru").is_file(),
                      max(c["via_diameter"] for c in json.loads(Path(pcb).with_suffix(
                          ".kicad_pro").read_text())["net_settings"]["classes"])))
        return {"ok": True, "routed_nets": ["A"], "failed": [],
                "sub_rule_rescued": [] if max_ripup else ["A"]}
    where = "silkrein.route.autorouter.routability_diagnose.diagnose_routability"
    monkeypatch.setattr(where, fake)
    warning = {**_error("clearance", _item("Track [A] on F.Cu")), "severity": "warning"}
    cli = FakeCli(b_routed={"unconnected_items": [_open("A", (1, 1), (4, 5))],
                            "violations": [warning]})
    out = ex.explain_route(str(routed), cli=cli)
    assert calls == [(True, True, via)] * 2
    assert [r["cause"] for r in out["rows"]] == ["order"]
    assert out["new_errors"] == 0 and not out["clean"]
    monkeypatch.setattr(where, lambda *_a, **_k: {"ok": False, "reason": "no krt"})
    out = ex.explain_route(str(routed), cli=cli)
    assert out["rows"][0]["cause"] == "time" and len(out["probes"]) == 1, "as with probe=False"


def test_without_a_record_an_edge_error_blames_nobody(tmp_path):
    routed = _files(tmp_path, record=False)
    rep = {"violations": [_error("copper_edge_clearance", _item("Track [A] on F.Cu"))]}
    out = ex.explain_route(str(routed), str(tmp_path / "b.kicad_pcb"), probe=False,
                           cli=FakeCli(b_routed=rep))
    assert out["causes"] == {"unknown": 1} and "no route record" in out["notes"][0]


def test_a_bridge_over_a_drawn_mask_opening_gets_no_clearance_patch(tmp_path):
    rep = {"violations": [_error("solder_mask_bridge", _item("Track [A] on F.Cu"),
                                 _item("Segment of C1 on F.Mask"))]}
    out = ex.explain_route(str(_files(tmp_path)), probe=False, cli=FakeCli(b_routed=rep))
    assert "drawn on the board" in out["rows"][0]["evidence"]
    assert out["treatments"][0]["patch"] is None


@pytest.mark.parametrize("intent,args,facts", [
    ({"dials": {"pad_spokes": True}}, None, {}),
    (None, {"timeout_s": 1200.0}, {"timed_out": True, "budget_s": 600.0})])
def test_a_treatment_the_route_already_had_is_not_offered_again(
        tmp_path, monkeypatch, intent, args, facts):
    rep = {"violations": [_error("starved_thermal", _item("Pad 1 [GND] of U1"))]}
    if args:
        monkeypatch.setattr(ex, "_time_given", lambda _r: 600.0)
        rep = {"unconnected_items": [_open("A", (1, 1), (4, 5))]}
    out = ex.explain_route(str(_files(tmp_path, intent=intent, args=args, facts=facts)),
                           probe=False, cli=FakeCli(b_routed=rep))
    (t,) = out["treatments"]
    assert t["patch"] is None and "already ran with" in t["patch_note"]


def test_a_nets_own_class_is_the_one_it_is_assigned():
    classes = [{"name": n, "clearance": c, "via_diameter": 0.6, "via_drill": 0.3, "priority": p}
               for n, c, p in (("Default", 0.05, 9), ("Power", 0.3, 1), ("Slow", 0.05, 2))]
    rules = {"classes": classes, "assignments": {"A": ["Slow", "Power"]}, "nets": ["A", "B", "C"],
             "patterns": [{"pattern": "B", "netclass": "Slow"}], "mask_margin": 0.1,
             "mask_min_width": 0.0, "local_margins": [], "min_annular": 0.1, "min_hole": 0.0}
    fix = {c["name"]: c["nets"] for c in ee.rule_fix_intent(rules)["net_classes"]}
    assert fix == {"Default_fix": ["C"], "Slow_fix": ["B"]}, "0.3 mm needs nothing"


def _lines(ring) -> str:
    return "\n".join(f' (gr_line (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (layer "Edge.Cuts"))'
                     for a, b in zip(ring, [*ring[1:], ring[0]], strict=True))


def test_strips_stay_on_their_own_edge_and_inside_a_second_board(tmp_path):
    second = [(50, 0), (70, 0), (70, 10), (50, 10)]
    pad = ('\n (footprint "x:J" (layer "F.Cu") (at 20 30.2) (property "Reference" "J1")'
           ' (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 1 "A")))')
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(_board(L_OUTLINE, _lines(second) + pad))
    strips = ee.edge_strips(pcb, 0.4, 0.2)
    for s in strips:
        centre = [sum(c) / 4 for c in zip(*s["polygon_mm"], strict=True)]
        assert _inside(centre, L_OUTLINE) or _inside(centre, second), s
    sides = [math.dist(a, b) for ring in (L_OUTLINE, second)
             for a, b in zip(ring, [*ring[1:], ring[0]], strict=True)]
    assert len(strips) == 10
    assert sum(math.dist(*s["polygon_mm"][:2]) for s in strips) <= sum(sides)


def _rules(**kw) -> dict:
    classes = [{"name": n, "clearance": c, "via_diameter": 0.6, "via_drill": 0.3,
                "track_width": w, "priority": p}
               for n, c, w, p in (("Default", 0.05, 0.2, 9), ("Power", 0.3, 1.0, 1),
                                  ("Wide", None, 0.5, 0), ("Slow", 0.05, 0.4, 2))]
    return {"classes": classes, "assignments": {}, "patterns": [], "nets": ["A", "B", "C"],
            "mask_margin": 0.1, "mask_min_width": 0.0, "local_margins": [], "min_annular": 0.1,
            "min_hole": 0.0, **kw}


@pytest.mark.parametrize("pattern,net,yes", [
    ("D[0]", "D[0]", True), ("D[0]", "D0", True), ("D[*", "D[7]", True), ("D[0", "D0", False),
    ("/usb/D?", "/usb/DP", True), ("(VCC|VDD).*", "VDD_3V3", True), ("VCC", "VCC2", False)])
def test_a_class_pattern_matches_as_kicad_matches_it(pattern, net, yes):
    assert ee.holds_net(pattern, net) is yes


def test_a_clearance_patch_never_lowers_what_the_board_gives():
    """A class that leaves its clearance out gets it from the net's next class."""
    rules = _rules(assignments={"A": ["Wide", "Power"], "B": ["Wide"]})
    fix = {c.pop("name"): c for c in ee.rule_fix_intent(rules)["net_classes"]}
    assert fix == {"Default_fix": {"nets": ["C"], "clearance_mm": 0.11},
                   "Wide_fix": {"nets": ["B"], "clearance_mm": 0.11, "track_width_mm": 0.5,
                                "via_diameter_mm": 0.6, "via_drill_mm": 0.3}}, "A has 0.3 mm"


def test_a_rule_patch_builds_on_the_classes_the_intent_has():
    held = [{"name": "Default_fix", "nets": ["A"], "clearance_mm": 0.11},
            {"name": "mine", "nets": ["B", "P"], "track_width_mm": 0.3}]
    rules = _rules(nets=["A", "B", "C", "P"], assignments={"P": ["Power"]})
    assert ee.rule_fix_intent(rules, {"B", "C"}, held)["net_classes"] == [
        {"name": "mine", "clearance_mm": 0.3},          # P is in it, and has 0.3 mm
        {"name": "Default_fix", "nets": ["A", "C"], "clearance_mm": 0.11}]
    assert ee.rule_fix_intent(rules, {"A"}, held) == {"net_classes": []}, "it has it"


def _bridge(net: str, other: str = "Pad 1 [B] of U1") -> dict:
    return {"violations": [_error("solder_mask_bridge", _item(f"Track [{net}] on F.Cu"),
                                  _item(other))]}


def test_the_offered_patch_fits_the_intent_the_board_was_routed_with(tmp_path):
    mine = {"name": "mine", "nets": ["A"], "track_width_mm": 0.2}
    routed = _files(tmp_path, intent={"net_classes": [mine], "net_order": ["B"]})
    out = ex.explain_route(str(routed), probe=False, cli=FakeCli(b_routed=_bridge("A")))
    patch = out["treatments"][0]["patch"]
    after, errors = validate_intent(pl.patch_intent({"net_classes": [mine]}, patch))
    assert errors == [] and {c.name: c.clearance_mm for c in after.net_classes} == {
        "mine": 0.11, "Default_fix": 0.11}
    ctx = {"engine": "krt", "record": run_record.read(routed)[0]}
    assert ex._patch("order", [{"nets": ["A"]}], ctx)[0] == {"net_order": ["A", "B"]}


def test_a_patch_that_cannot_fit_is_not_offered_and_nothing_crashes(tmp_path, monkeypatch):
    monkeypatch.setattr(ex, "_patch", lambda *_a: ({"net_classes": [{"name": ""}]}, "x"))
    out = ex.explain_route(str(_files(tmp_path)), probe=False, cli=FakeCli(b_routed=_bridge("A")))
    (t,) = out["treatments"]
    assert t["patch"] is None and "no patch fits" in t["patch_note"]


@pytest.mark.parametrize("drawn", ["Segment of C1 on F.Mask", "Arc on F.Mask"])
def test_a_drawn_opening_stays_one_when_a_rule_was_not_held(tmp_path, drawn):
    facts = {"derived_rules": {"not_held": [{"reason": "it has no pad rule"}]}}
    out = ex.explain_route(str(_files(tmp_path, facts=facts)), probe=False,
                           cli=FakeCli(b_routed=_bridge("A", drawn)))
    assert out["rows"][0]["evidence"] == ee.DRAWN_MASK and out["treatments"][0]["patch"] is None
    out = ex.explain_route(str(_files(tmp_path, facts=facts)), probe=False,
                           cli=FakeCli(b_routed=_bridge("A", "Track (arc) [B] on F.Cu")))
    assert "it has no pad rule" in out["rows"][0]["evidence"] and out["treatments"][0]["patch"]


def test_an_edge_error_is_placed_where_the_track_is_nearest_to_the_edge(tmp_path):
    track = '\n (segment (start 20 15) (end 39.9 2) (width 0.2) (layer "F.Cu") (net 1))'
    rep = {"violations": [_error("copper_edge_clearance", _item("Line on Edge.Cuts", 0, 0),
                                 _item("Track [A] on Front, length 23.7699 mm", 20, 15))]}
    out = ex.explain_route(str(_files(tmp_path, routed_extra=track)), probe=False,
                           cli=FakeCli(b_routed=rep))
    assert out["rows"][0]["at_mm"] == [(39.9, 2.0)], "whatever the user calls the layer"


def test_a_board_from_a_later_route_is_graded_not_denied(tmp_path):
    loop = Loop(tmp_path, {"r": 2})
    loop.write = False
    loop.start()
    board = tmp_path / "r.kicad_pcb"
    board.write_text(_board())                           # what autoroute leaves
    out = ex.explain_route(str(board), str(loop.src), probe=False, cli=loop.cli)
    assert out["open"] == 2 and "something else" in out["notes"][0]
    assert loop.patch("r.kicad_pcb", {"net_order": ["A"]})["error"] == "no_route_record"
    out = ex.explain_route(str(board), str(tmp_path / "typo.kicad_pcb"), cli=loop.cli)
    assert out["error"] == "no_such_board" and "typo" in out["reason"]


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
        self.calls.append({"engine": engine, "out": Path(out_pcb).name, **kw,
                           **({"best_arms": best_arms} if best_arms else {})})
        if not self.write:
            return {"ok": False, "stage": "route", "reason": "boom"}
        Path(out_pcb).write_text(_board())
        return {"ok": True, "pcb_out": out_pcb, "engine": engine, "vias": 3, "track_mm": 9.0,
                **({"engines": {"krt": {"ok": True, "unconnected": 1, "drc_errors": 0}}}
                   if engine == "best" else {})}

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
    assert one["drc_clean"] is False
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
    assert set(loop.cli.rules) == {(_pro(), None)}, "every round graded under the original rules"
    # a round's own board carries the loop on: its intent is the one patched
    three = loop.patch("r.round2.kicad_pcb", {"net_order": ["A"]})
    assert three["round"] == 3 and loop.calls[3]["engine"] == "krt"
    assert three["stopped_because"] == "round_cap" and three["rounds_left"] == 0
    over = loop.patch("r.round2.kicad_pcb", {"net_order": ["B"]}, max_rounds=9)
    assert over["error"] == "loop_over" and len(loop.calls) == 4


def test_a_round_of_best_says_how_each_router_did(tmp_path):
    loop = Loop(tmp_path, {"r": 3, "r_round1": 1, "r_round2": 1})
    loop.start()
    one = loop.patch("r.kicad_pcb", {"dials": {"engine": "best"}})
    assert one["arms"] == [{"engine": "krt", "ok": True, "unconnected": 1, "drc_errors": 0}]
    assert loop.patch("r.kicad_pcb", {"net_order": ["A"]})["arms"] is None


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


def test_a_patch_can_take_a_dial_out_again(tmp_path):
    loop = Loop(tmp_path, {"r": 2, "r_round1": 2, "r_round2": 2})
    loop.start(engine="krt", timeout_s=60.0)
    loop.patch("r.kicad_pcb", {"dials": {
        "engine": "trouting", "timeout_s": 1200, "confirm_pour": 0.15, "fanout": "bga",
        "via_in_pad": True, "allow_plane_layer_routing": True}})
    assert loop.calls[1]["fanout_options"] == {"allow_via_in_pad": True}
    loop.patch("r.round1.kicad_pcb", {"dials": None, "net_order": ["A"]})
    assert {k: v for k, v in loop.calls[2].items() if k != "out"} == {
        k: v for k, v in loop.calls[0].items() if k != "out"}


def test_a_round_repeats_the_callers_own_arguments(tmp_path):
    loop = Loop(tmp_path, {"r": 2})
    loop.cli.reports["r_round1"] = {"violations": [_error("clearance", _item("Track [A] on F.Cu"))]}
    kw = {"timeout_s": 60.0, "allow_plane_layer_routing": True, "route_nets": ["A"],
          "cooperative": False, "placement_preflight": "warn", "derived_rules": False,
          "best_arms": ["krt"]}
    loop.start(engine="best", **kw)
    out = loop.patch("r.kicad_pcb", {"net_order": ["A"]}, max_rounds=99)
    assert loop.calls[1] == {"engine": "best", "out": "r.round1.kicad_pcb", **kw}
    assert not out["clean"] and out["stopped_because"] is None and out["rounds_left"] == 9


def test_a_fresh_route_starts_a_new_loop_and_keeps_the_old_boards(tmp_path):
    loop = Loop(tmp_path, {"r": 1})
    loop.start()
    first = loop.patch("r.kicad_pcb", {"net_order": ["A"]})
    assert loop.patch("r.kicad_pcb", {"net_order": ["B"]})["error"] == "loop_over"
    loop.start(engine="trouting")
    out = loop.patch("r.kicad_pcb", {"net_order": ["A"]}, max_rounds=1)
    assert out["round"] == 1 and out["before"]["engine"] == "trouting"
    assert Path(out["pcb_out"]).name == "r.loop2.round1.kicad_pcb"
    assert Path(first["pcb_out"]).is_file()
    old = json.loads((tmp_path / "r.kicad_mcp.rounds.1.json").read_text())
    assert [r["board"] for r in old["rounds"]] == ["r.kicad_pcb", "r.round1.kicad_pcb"]
    assert loop.patch("r.round1.kicad_pcb", {"net_order": ["B"]})["error"] == "other_loop"
    (tmp_path / "r.kicad_mcp.rounds.json").unlink()
    assert loop.patch("r.loop2.round1.kicad_pcb", {"net_order": ["B"]})["error"] == "other_loop"


def test_a_round_is_taken_before_the_route_and_a_crash_has_used_it(tmp_path):
    loop = Loop(tmp_path, {"r": 2, "r_round1": 2, "r_round2": 2})
    loop.start()
    good, seen = loop.route, []

    def second_call_meanwhile(pcb, **kw):
        loop.route = good
        seen.append(loop.patch("r.kicad_pcb", {"net_order": ["B"]}))
        return good(pcb, **kw)
    loop.route = second_call_meanwhile
    out = loop.patch("r.kicad_pcb", {"net_order": ["A"]}, max_rounds=3)
    assert (out["round"], seen[0]["round"]) == (1, 2)
    assert seen[0]["rounds"][1]["state"] == "running"
    assert [r.get("state") for r in out["rounds"]] == [None] * 3

    def crash(*_a, **_k):
        raise RuntimeError("boom")
    loop.route = crash
    with pytest.raises(RuntimeError, match="boom"):
        loop.patch("r.kicad_pcb", {"net_order": ["GND"]})
    doc = json.loads((tmp_path / "r.kicad_mcp.rounds.json").read_text())
    assert doc["rounds"][3]["reason"] == "RuntimeError: boom" and "state" not in doc["rounds"][3]
    assert loop.patch("r.kicad_pcb", {"net_order": ["A", "B"]})["stopped_because"] == "round_cap"


def test_a_round_that_ends_after_a_new_loop_began_goes_to_its_own_file(tmp_path):
    loop = Loop(tmp_path, {"r": 3, "r_round1": 2, "r_loop2_round1": 1})
    loop.start()
    good, inner = loop.route, []

    def new_loop_meanwhile(pcb, **kw):
        loop.route = good
        loop.start(engine="trouting")
        inner.append(loop.patch("r.kicad_pcb", {"net_order": ["B"]}))
        return good(pcb, **kw)
    loop.route = new_loop_meanwhile
    out = loop.patch("r.kicad_pcb", {"net_order": ["A"]})
    assert (out["open"], out["best"]["open"], inner[0]["open"]) == (2, 2, 1)
    now, old = (json.loads((tmp_path / f"r.kicad_mcp.rounds{n}.json").read_text())
                for n in ("", ".1"))
    assert [r["open"] for r in now["rounds"]] == [3, 1]
    assert [r["open"] for r in old["rounds"]] == [3, 2]

    def file_gone(pcb, **kw):
        (tmp_path / "r.kicad_mcp.rounds.json").unlink()
        return good(pcb, **kw)
    loop.route = file_gone
    assert loop.patch("r.kicad_pcb", {"net_order": ["GND"]})["round"] == 2


def test_rules_changed_during_a_round_never_make_it_clean(tmp_path):
    loop = Loop(tmp_path, {"r": 3})
    loop.start()
    good = loop.route

    def edited_meanwhile(pcb, **kw):
        loop.src.with_suffix(".kicad_pro").write_text(_pro(min_clearance=0.05))
        return good(pcb, **kw)
    loop.route = edited_meanwhile
    out = loop.patch("r.kicad_pcb", {"net_order": ["A"]})
    assert (out["ok"], out["clean"], out["stage"]) == (True, False, "input_changed")
    assert out["drc_clean"] is None and "changed during" in out["drc_unrun"]
    assert out["stopped_because"] is None and out["best"]["round"] == 0


def test_an_intent_whose_round_gave_no_verdict_can_be_tried_again(tmp_path):
    loop = Loop(tmp_path, {"r": 3, "r_round2": 2})
    loop.start()
    good, again = loop.route, []

    def crash(*_a, **_k):
        again.append(loop.patch("r.kicad_pcb", {"net_order": ["A"]}))
        raise RuntimeError("full")
    loop.route = crash
    with pytest.raises(RuntimeError):
        loop.patch("r.kicad_pcb", {"net_order": ["A"]})
    assert again[0]["error"] == "already_tried" and "still running" in again[0]["reason"]
    loop.route = good
    assert loop.patch("r.kicad_pcb", {"net_order": ["A"]})["round"] == 2


def test_the_answer_says_when_a_score_is_of_another_file(tmp_path):
    loop = Loop(tmp_path, {"r": 1, "r_round1": 2})
    loop.start()
    (tmp_path / "r.kicad_pcb").write_text(_board(extra="\n"))      # a plain autoroute
    out = loop.patch("r.kicad_pcb", {"net_order": ["A"]})
    (note,) = out["notes"]
    assert note.startswith("round 0: the routed board has changed")


def test_an_in_place_route_that_gave_no_board_left_the_input_as_it_was(tmp_path):
    loop = Loop(tmp_path, {"b": 0})
    loop.write = False
    route_with_intent(str(loop.src), {}, route_fn=loop.route, out_pcb=str(loop.src))
    record, notes = run_record.read(loop.src)
    assert record["input"] == loop.src.resolve() and not record["input_changed"] and not notes
    loop.write = True
    assert loop.patch("b.kicad_pcb", {"net_order": ["A"]})["clean"]


def test_a_round_kicad_cannot_check_is_kept_and_never_clean(tmp_path):
    loop = Loop(tmp_path, {})
    loop.cli.reports.update(r=None, r_round1=None)
    loop.start()
    assert loop.patch("r.kicad_pcb", {"net_order": ["A"]})["error"] == "drc_failed"
    assert len(loop.calls) == 1 and not list(tmp_path.glob("*.rounds.json"))
    loop.cli.reports["r"] = {"unconnected_items": [_open("A", (1, 1), (4, 5))]}
    out = loop.patch("r.kicad_pcb", {"net_order": ["A"]})
    assert (out["ok"], out["clean"], out["best"]["round"], out["stage"]) == (True, False, 0, "drc")
    assert out["drc_clean"] is None and out["drc_unrun"] == out["reason"]
    assert Path(out["pcb_out"]).is_file()


@pytest.mark.parametrize("stage", ["isolation_unchecked", "isolation_gate", None])
def test_a_round_keeps_what_the_isolation_check_said(tmp_path, stage):
    """The route's own DRC was lost and the round's was not. The isolation check, which ran on
    its own, still counts."""
    loop = Loop(tmp_path, {"r": 1})
    loop.start()
    good = loop.route
    refused = {"ok": False, "stage": stage, "reason": "the isolation reason"} if stage else {}
    loop.route = lambda pcb, **kw: good(pcb, **kw) | {"drc_unrun": "timed out", **refused}
    out = loop.patch("r.kicad_pcb", {"net_order": ["A"]})
    assert out["ok"] and out.get("stage") == stage
    assert out.get("reason") == refused.get("reason")
    assert (out["clean"], out["stopped_because"]) == ((False, None) if stage else (True, "clean"))
    said = ex.explain_route(out["pcb_out"], cli=FakeCli(), probe=False)
    assert said["clean"] is not bool(stage)
    assert any("the isolation reason" in n for n in said["notes"]) is bool(stage)


def test_a_first_board_the_isolation_check_refused_is_not_a_finished_loop(tmp_path):
    """Its broken row may have been on the input, so it is no NEW error."""
    loop, stopped = Loop(tmp_path, {}), {"ok": False, "stage": "isolation_gate", "reason": "x"}
    good = loop.route
    loop.route = lambda pcb, **kw: good(pcb, **kw) | stopped
    loop.start()
    loop.route = good
    out = loop.patch("r.kicad_pcb", {"net_order": ["A"]})
    assert out["round"] == 1 and out["better"] and out["best"]["round"] == 1


def test_a_record_file_cannot_set_what_a_route_never_kept(tmp_path):
    loop = Loop(tmp_path, {"r": 1})
    loop.start(timeout_s=60.0)
    file = run_record.record_path(tmp_path / "r.kicad_pcb")
    doc = json.loads(file.read_text())
    doc["route_args"] |= {"allow_builtin_rules": True, "rules_from": "/etc/x.kicad_pro"}
    file.write_text(json.dumps(doc))
    loop.patch("r.kicad_pcb", {"net_order": ["A"]})
    assert loop.calls[-1]["timeout_s"] == 60.0
    assert not {"allow_builtin_rules", "rules_from"} & set(loop.calls[-1])


POUR = (' (zone (net 3) (net_name "GND") (layer "F.Cu") (hatch edge 0.5) (fill yes) '
        '(polygon (pts (xy 1 1) (xy 9 1) (xy 9 9) (xy 1 9))))')


@pytest.mark.parametrize("case", ["graded", "not graded", "changed since", "no record"])
def test_pours_no_record_vouches_for_are_filled_before_the_board_is_judged(tmp_path, case):
    routed = _files(tmp_path, routed_extra=POUR, record=case != "no record",
                    facts={} if case == "not graded" else {"unconnected_after": 0})
    if case == "changed since":
        routed.write_text(routed.read_text() + "\n")
    cli, filled = FakeCli(), {}
    drc = cli.drc
    cli.drc = lambda pcb, *, refill_zones, **kw: (
        filled.setdefault(Path(pcb).name, refill_zones), drc(pcb, **kw))[1]
    out = ex.explain_route(str(routed), str(tmp_path / "b.kicad_pcb"), cli=cli)
    assert filled == {"b.kicad_pcb": True, "b.routed.kicad_pcb": case != "graded"}
    assert any("filled again" in n for n in out["notes"]) is (case != "graded")


@pytest.mark.parametrize("change", ["rules", "during", "in_place"])
def test_an_input_that_is_no_longer_the_one_routed_is_refused(tmp_path, change):
    loop = Loop(tmp_path, {"r": 2})
    good, pro, board = loop.route, loop.src.with_suffix(".kicad_pro"), "r.kicad_pcb"
    if change == "during":
        def route(pcb, **kw):
            loop.src.write_text(_board(L_OUTLINE))
            return good(pcb, **kw)
        loop.route = route
    loop.start()
    if change == "rules":
        doc = json.loads(pro.read_text())
        pro.write_text(json.dumps({**doc, "cvpcb": {"x": 1}}, indent=4))
        assert not run_record.read(tmp_path / board)[0]["input_changed"], "only the rules count"
        doc["board"]["design_settings"]["rule_severities"] = {"clearance": "error"}
        doc["board"]["design_settings"]["rules"]["min_hole_clearance"] = 0.25
        doc["net_settings"]["classes"][0] |= {"priority": 2147483647, "bus_width": 12}
        pro.write_text(json.dumps(doc))
        assert not run_record.read(tmp_path / board)[0]["input_changed"], "KiCad's own defaults"
        doc["board"]["design_settings"]["rules"]["min_hole_clearance"] = 0
        pro.write_text(json.dumps(doc))
    if change == "in_place":
        board = loop.src.name
        route_with_intent(str(loop.src), {}, route_fn=good, out_pcb=str(loop.src))
        assert ex.explain_route(str(loop.src), cli=loop.cli)["error"] == "no_input_board"
    n = len(loop.calls)
    assert loop.patch(board, {"net_order": ["A"]})["error"] == "input_changed"
    assert len(loop.calls) == n


def test_a_record_cannot_lead_out_of_the_workspace(tmp_path, monkeypatch):
    (tmp_path / "in").mkdir()
    loop = Loop(tmp_path, {})
    routed = str(tmp_path / "in" / "r.kicad_pcb")
    route_with_intent(str(loop.src), {}, route_fn=loop.route, out_pcb=routed)
    monkeypatch.setenv("KICAD_MCP_WORKSPACE_ROOT", str(tmp_path / "in"))
    with pytest.raises(ValueError, match="escapes"):
        ex.explain_route(routed, cli=loop.cli)
    with pytest.raises(ValueError, match="escapes"):
        pl.patch_route(routed, {"net_order": ["A"]}, route_fn=loop.route, cli=loop.cli)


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
            {"kind": "open", "cause": "order", "between": [["Pad Y6 [+5V] of U2 on F.Cu"]]},
            {"kind": "open", "cause": "unknown", "between": [["Pad Y6 [D[0]] of U2 on F.Cu"]]}]
    tool._room("x", rows)
    assert rows[0]["room"] == {"no_room_for_a_via": ["U2.Y6"], "tight_gaps": [
        {"part": "U2", "side": "top", "between": ["R1", "R2"], "at": [1, 2], "need": 4, "fit": 2}]}
    assert "room" not in rows[1] and rows[2]["room"] == rows[0]["room"], "a bus net too"


def test_the_distance_to_a_polygon_is_to_its_nearest_side():
    assert eb.to_polygon((10, 15), [(0, 0), (40, 0), (40, 5), (0, 5)]) == 10
    assert eb.to_polygon((10, 3), [(0, 0), (40, 0), (40, 5), (0, 5)]) == 0
    assert math.isclose(eb.to_polygon((43, 9), [(0, 0), (40, 0), (40, 5), (0, 5)]), 5)


def test_patch_route_records_a_route_that_goes_stale_with_the_placed_board(
        tmp_path, monkeypatch):
    from silkrein.analysis import design_records as dr
    from silkrein.server.tools import route_explain as tool
    loop = Loop(tmp_path, {})
    monkeypatch.setattr("silkrein.server.tools.routing.autoroute", loop.route)
    monkeypatch.setattr("silkrein.core.cli.KiCadCli", lambda: loop.cli)
    project = dr.Project(tmp_path, "b")
    project.index.mkdir(parents=True)
    loop.write = False                                  # the first route returns no board
    loop.start(engine="trouting")
    loop.write = True
    loop.cli.reports["r_round1"] = {"unconnected_items": [_open("A", (1, 1), (4, 5))]}
    out = tool.patch_route(str(tmp_path / "r.kicad_pcb"), {"net_order": ["A"]}, max_rounds=1)
    assert out["ok"] and out["rounds_left"] == 0, "max_rounds is passed on"
    entry = dr.read_index(project)[0]["route"]
    assert (entry["path"], entry["written_by"]) == ("r.round1.kicad_pcb", "patch_route")
    assert entry["outcome"]["engine"] == "trouting" and entry["outcome"]["unconnected"] == 1
    assert {f["path"] for f in entry["computed_from"]["design"]["files"]} == {
        "b.kicad_pcb", "b.kicad_pro"}


def test_explain_route_passes_its_arguments_on_and_adds_the_room(tmp_path, monkeypatch):
    from silkrein.server.tools import route_explain as tool
    routed = _files(tmp_path, record=False)
    other = tmp_path / "other.kicad_pcb"
    other.write_text(_board())
    other.with_suffix(".kicad_pro").write_text(_pro())
    monkeypatch.setattr("silkrein.core.cli.KiCadCli", lambda: FakeCli(
        b_routed={"unconnected_items": [_open("A", (1, 1), (4, 5))]}))
    seen = []
    monkeypatch.setattr(tool, "_room", lambda before, rows: seen.append((before, len(rows))))
    out = tool.explain_route(str(routed), str(other), probe=False, max_rows=5)
    assert out["before_pcb"] == str(other) and seen == [(str(other), 1)]
