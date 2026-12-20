"""#370 — the placement plan, its rule checker and autoroute's placement preflight.

The numbers these tests pin come from the experiments in
``design/placement_plan_370.md``: the plan round-trips to a byte-identical board,
its collision pairs are the ones ``check_placement`` finds on the emitted board,
and a corner-sliver courtyard overlap (below the placer's area floor, a KiCad
error) is a collision.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest
from silkroute.layout.authoring.pcb.board_emit import build_pcb
from silkroute.layout.authoring.pcb.placement_plan import (
    PLAN_KIND,
    PlacementPlanError,
    apply_placement_plan,
    check_placement_plan,
    load_placement_plan,
    plan_path_for,
    plan_placement,
)
from silkroute.server import placement_preflight as pf

from kicad_mcp.authoring.pcb.placement_check import check_placement

REPO = Path(__file__).resolve().parents[2]
SPECS = REPO / "experiments" / "authoring_ab_1792" / "specs"


def _spec(name: str) -> dict:
    return json.loads((SPECS / f"{name}.spec.json").read_text(encoding="utf-8"))


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _two_caps(a, b) -> dict:
    """Two 0603 caps at poses ``a`` / ``b`` = ``(x, y, rot)``, sharing GND only."""
    parts = [{"ref": ref, "value": "100n", "symbol": "Device:C",
              "footprint": "Capacitor_SMD:C_0603_1608Metric",
              "pcb_at_mm": [x, y], "pcb_rotation_deg": rot}
             for ref, (x, y, rot) in (("C1", a), ("C2", b))]
    return {"parts": parts, "nets": [
        {"name": "N1", "nodes": [["C1", "1"]]},
        {"name": "N2", "nodes": [["C2", "1"]]},
        {"name": "GND", "nodes": [["C1", "2"], ["C2", "2"]]}]}


# ------------------------------------------------------------------ the plan
def test_plan_writes_only_the_plan_file(tmp_path):
    plan = plan_placement(_spec("afe4ch"), tmp_path / "afe4ch.kicad_pcb",
                          place_board=True, write=True)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["afe4ch.placement.json"]
    assert plan["path"] == str(plan_path_for(tmp_path / "afe4ch.kicad_pcb"))
    assert plan["kind"] == PLAN_KIND and plan["placed"] is True
    assert plan["ok"] is True and plan["errors"] == 0
    assert len(plan["parts"]) == 42 and plan["sources"] == {"placer": 42}
    on_disk = load_placement_plan(plan["path"])
    assert on_disk["parts"] == plan["parts"]


@pytest.mark.parametrize("name", ["afe4ch", "rs485_node"])
def test_plan_round_trips_to_the_same_board(tmp_path, name):
    """plan -> apply -> build(place_board=False) is the board a direct
    build(place_board=True) emits, byte for byte."""
    spec = _spec(name)
    direct, planned = tmp_path / "direct", tmp_path / "planned"
    direct.mkdir()
    planned.mkdir()
    build_pcb(copy.deepcopy(spec), direct / f"{name}.kicad_pcb", place_board=True)
    plan = plan_placement(copy.deepcopy(spec), planned / f"{name}.kicad_pcb", place_board=True)
    posed, applied = apply_placement_plan(spec, plan)
    assert applied["not_in_plan"] == [] and applied["not_in_spec"] == []
    build_pcb(posed, planned / f"{name}.kicad_pcb", place_board=False)
    assert _sha(direct / f"{name}.kicad_pcb") == _sha(planned / f"{name}.kicad_pcb")


def test_sources_name_who_decided_a_pose(tmp_path):
    spec = _spec("afe4ch")
    spec["parts"][0]["pcb_at_mm"] = [150.0, 100.0]
    first = spec["parts"][0]["ref"]
    second = spec["parts"][1]["ref"]
    (tmp_path / "afe4ch.constraints.json").write_text(json.dumps(
        {"version": 1, "fixed": [{"ref": second, "x_mm": 170.0, "y_mm": 100.0}]}))
    plan = plan_placement(spec, tmp_path / "afe4ch.kicad_pcb", place_board=True)
    assert plan["parts"][first]["source"] == "spec"
    assert (plan["parts"][first]["x_mm"], plan["parts"][first]["y_mm"]) == (150.0, 100.0)
    assert plan["parts"][second]["source"] == "constraints"
    assert (plan["parts"][second]["x_mm"], plan["parts"][second]["y_mm"]) == (170.0, 100.0)
    assert plan["sources"]["placer"] == 40


def test_a_plan_of_the_wrong_kind_is_refused(tmp_path):
    bad = tmp_path / "x.placement.json"
    bad.write_text(json.dumps({"version": 1, "fixed": []}))
    with pytest.raises(PlacementPlanError, match=r"not a silkroute\.placement_plan"):
        load_placement_plan(bad)
    bad.write_text(json.dumps({"kind": PLAN_KIND, "version": 99, "parts": {}}))
    with pytest.raises(PlacementPlanError, match="version 99"):
        load_placement_plan(bad)


# ----------------------------------------------------------------- the rules
def test_an_edited_plan_is_rechecked_without_a_board(tmp_path):
    spec = _spec("afe4ch")
    out = tmp_path / "afe4ch.kicad_pcb"
    plan = plan_placement(spec, out, place_board=True)
    assert plan["rules"]["collisions"]["count"] == 0
    refs = list(plan["parts"])
    a, b = refs[0], refs[1]
    plan["parts"][b]["x_mm"] = plan["parts"][a]["x_mm"] + 0.3
    plan["parts"][b]["y_mm"] = plan["parts"][a]["y_mm"]
    del plan["parts"][refs[-1]]
    again = check_placement_plan(spec, plan, out)
    assert again["ok"] is False
    pairs = [set(r["refs"]) for r in again["rules"]["collisions"]["rows"]]
    assert {a, b} in pairs
    assert again["applied"]["not_in_plan"] == [refs[-1]]
    assert not out.exists()


def test_plan_collisions_are_the_boards(tmp_path):
    """The pairs the plan calls collisions are the pairs check_placement finds
    on the board built from that plan."""
    spec = _spec("afe4ch")
    out = tmp_path / "afe4ch.kicad_pcb"
    plan = plan_placement(spec, out, place_board=True)
    refs = list(plan["parts"])
    for moved, onto in ((refs[5], refs[6]), (refs[9], refs[10])):
        plan["parts"][moved]["x_mm"] = plan["parts"][onto]["x_mm"] + 0.2
        plan["parts"][moved]["y_mm"] = plan["parts"][onto]["y_mm"] + 0.2
    checked = check_placement_plan(spec, plan, out)
    posed, _ = apply_placement_plan(spec, plan)
    build_pcb(posed, out, place_board=False)
    board = check_placement(out, run_drc=False)
    on_board = ({frozenset(r["refs"]) for r in board["courtyard_overlaps"]}
                | {frozenset(p.split(".")[0] for p in r["pads"]) for r in board["pad_conflicts"]})
    on_plan = {frozenset(r["refs"]) for r in checked["rules"]["collisions"]["rows"]}
    assert on_plan and on_plan == {s for s in on_board if len(s) == 2}


def test_a_corner_sliver_overlap_is_a_collision(tmp_path):
    """Two 0603 courtyards meeting at a corner by 0.01 mm: 1e-4 mm² of overlap,
    under the placer score's area floor, and a KiCad ``courtyards_overlap``
    (runs_r6/rp2040_min/E_sonnet shipped exactly this pair)."""
    spec = _two_caps((47.4, 23.4, 0.0), (45.2, 22.0, 90.0))
    plan = plan_placement(spec, tmp_path / "sliver.kicad_pcb", place_board=False)
    rows = plan["rules"]["collisions"]["rows"]
    assert [sorted(r["refs"]) for r in rows] == [["C1", "C2"]]
    assert rows[0]["kicad"] == "courtyards_overlap"
    assert rows[0]["envelope_overlap_mm2"] < 0.01
    build_pcb(spec, tmp_path / "sliver.kicad_pcb", place_board=False)
    board = check_placement(tmp_path / "sliver.kicad_pcb", run_drc=False)
    assert board["counts"]["courtyard_overlaps"] == 1


def test_stacked_parts_are_an_error(tmp_path):
    spec = _two_caps((50.0, 50.0, 0.0), (50.0, 50.0, 0.0))
    plan = plan_placement(spec, tmp_path / "stack.kicad_pcb", place_board=False)
    assert plan["rules"]["stacked"]["rows"][0]["refs"] == ["C1", "C2"]
    assert plan["ok"] is False


def test_a_crystal_behind_a_series_resistor_is_measured(tmp_path):
    """rp2040_min's XOUT reaches the MCU through a damping resistor: the rule
    follows it to the MCU pin. Since #376 the placer seats such a crystal, so
    its own placement is inside the bound; one posed 20 mm away is flagged."""
    from silkroute.layout.authoring.pcb.placement_plan import apply_placement_plan
    spec = _spec("rp2040_min")
    plan = plan_placement(spec, tmp_path / "rp.kicad_pcb", place_board=True)
    (row,) = plan["measured"]["crystals"]
    assert row["ref"] == "Y1" and row["to"].startswith("U1.") and row["legs"] == 2
    assert row["distance_mm"] < 12.0 and plan["rules"]["crystal_far"]["count"] == 0
    posed, _ = apply_placement_plan(spec, plan)
    y1 = next(p for p in posed["parts"] if p["ref"] == "Y1")
    y1["pcb_at_mm"] = [y1["pcb_at_mm"][0] + 20.0, y1["pcb_at_mm"][1]]
    far = plan_placement(posed, tmp_path / "far.kicad_pcb", place_board=False)
    (far_row,) = far["rules"]["crystal_far"]["rows"]
    assert far_row["ref"] == "Y1" and far_row["distance_mm"] > 12.0
    # undeclared bypass caps are measured as the placer infers them
    assert len(plan["measured"]["decouplers"]) >= 10
    assert all(r["inferred"] for r in plan["measured"]["decouplers"])
    # ... to the nearest IC pin on the rail, listed and not judged
    assert plan["rules"]["decoupler_far"]["count"] == 0
    assert any(r["distance_mm"] > 3.0 for r in plan["measured"]["decouplers"])


def test_a_declared_decoupler_past_the_bound_warns(tmp_path):
    spec = {"parts": [
        {"ref": "U1", "value": "LDO", "symbol": "Regulator_Linear:AP2112K-3.3",
         "footprint": "Package_TO_SOT_SMD:SOT-23-5", "pcb_at_mm": [50.0, 50.0]},
        {"ref": "C1", "value": "100n", "symbol": "Device:C", "decouples": "U1.1",
         "footprint": "Capacitor_SMD:C_0603_1608Metric", "pcb_at_mm": [62.0, 50.0]}],
        "nets": [{"name": "VIN", "nodes": [["U1", "1"], ["C1", "1"]]},
                 {"name": "GND", "nodes": [["U1", "2"], ["C1", "2"]]}]}
    plan = plan_placement(spec, tmp_path / "d.kicad_pcb", place_board=False)
    (row,) = plan["rules"]["decoupler_far"]["rows"]
    assert row["ref"] == "C1" and row["to"] == "U1.1" and row["inferred"] is False
    assert row["distance_mm"] > 3.0
    spec["parts"][1]["pcb_at_mm"] = [52.2, 49.05]
    assert plan_placement(spec, tmp_path / "d.kicad_pcb",
                          place_board=False)["rules"]["decoupler_far"]["count"] == 0


def test_declared_edges_and_keep_together_groups_are_checked(tmp_path):
    spec = _two_caps((50.0, 50.0, 0.0), (70.0, 50.0, 0.0))
    spec["parts"].append({"ref": "J1", "value": "conn", "symbol": "Connector:Conn_01x02_Pin",
                          "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",
                          "pcb_at_mm": [60.0, 60.0], "edge": "left"})
    spec["nets"][0]["nodes"].append(["J1", "1"])
    spec["nets"][2]["nodes"].append(["J1", "2"])
    spec["board"] = {"size_mm": [40.0, 30.0], "origin_mm": [40.0, 40.0]}
    spec["placement_prefs"] = {"keep_together": [["C1", "C2"]]}
    plan = plan_placement(spec, tmp_path / "e.kicad_pcb", place_board=False)
    (edge,) = plan["rules"]["edge_connector"]["rows"]
    assert edge["ref"] == "J1" and edge["edge"] == "left" and edge["gap_mm"] > 15.0
    assert {r["ref"] for r in plan["rules"]["keep_together"]["rows"]} == {"C1", "C2"}
    spec["parts"][2]["pcb_at_mm"] = [41.5, 50.0]
    spec["parts"][1]["pcb_at_mm"] = [53.0, 50.0]
    plan = plan_placement(spec, tmp_path / "e.kicad_pcb", place_board=False)
    assert plan["rules"]["edge_connector"]["count"] == 0
    assert plan["rules"]["keep_together"]["count"] == 0


def test_an_unkept_constraint_is_an_error(tmp_path):
    spec = _two_caps((50.0, 50.0, 0.0), (60.0, 50.0, 0.0))
    (tmp_path / "c.constraints.json").write_text(json.dumps(
        {"version": 1, "fixed": [{"ref": "C2", "x_mm": 70.0, "y_mm": 50.0}]}))
    plan = plan_placement(spec, tmp_path / "c.kicad_pcb", place_board=False)
    (row,) = plan["rules"]["constraints"]["rows"]
    assert row["ref"] == "C2" and row["finding"] == "pose_not_kept" and row["off_mm"] == 10.0


# ------------------------------------------------------------- the preflight
def _board(tmp_path, a, b) -> Path:
    out = tmp_path / "b.kicad_pcb"
    build_pcb(_two_caps(a, b), out, place_board=False)
    return out


def test_preflight_reports_and_refuses(tmp_path):
    bad = _board(tmp_path, (50.0, 50.0, 0.0), (50.4, 50.0, 0.0))
    warn = pf.placement_preflight(bad, "warn")
    assert warn["checked"] and warn["errors"] > 0 and warn["refused"] is False
    assert warn["counts"]["courtyard_overlaps"] == 1 and "findings" in warn
    refuse = pf.placement_preflight(bad, "refuse")
    assert refuse["refused"] is True
    res = pf.refusal(bad, refuse)
    assert res["ok"] is False and res["error"] == "illegal_placement"
    assert pf.placement_preflight(bad, "off") is None
    with pytest.raises(ValueError, match="placement_preflight must be one of"):
        pf.placement_preflight(bad, "maybe")


def test_auto_refuses_what_nobody_places_on_purpose(tmp_path):
    """#380: ``"auto"`` routes a courtyard overlap and refuses a pad short."""
    (tmp_path / "ov").mkdir()
    (tmp_path / "sh").mkdir()
    # courtyards overlap, pads 0.6 mm apart on the long axis: no pad conflict
    overlap = _board(tmp_path / "ov", (50.0, 50.0, 0.0), (50.0, 51.4, 0.0))
    pre = pf.placement_preflight(overlap, "auto")
    assert pre["errors"] > 0 and pre["blocking"] == 0 and pre["refused"] is False
    assert pre["counts"] == {"courtyard_overlaps": 1}
    assert pf.placement_preflight(overlap, "refuse")["refused"] is True
    # C2's pad 1 (net N2) on C1's pad 1 (net N1): a short
    short = _board(tmp_path / "sh", (50.0, 50.0, 0.0), (50.4, 50.0, 0.0))
    pre = pf.placement_preflight(short, "auto")
    assert pre["blocking"] >= 1 and pre["refused"] is True
    assert pre["counts"]["pad_conflicts"] >= 1
    res = pf.refusal(short, pre)
    assert res["error"] == "illegal_placement" and f"{pre['blocking']} error(s)" in res["reason"]


def test_preflight_passes_a_legal_board_and_survives_an_unreadable_one(tmp_path):
    good = _board(tmp_path, (50.0, 50.0, 0.0), (60.0, 50.0, 0.0))
    pre = pf.placement_preflight(good, "refuse")
    assert pre["checked"] and pre["errors"] == 0 and pre["refused"] is False
    assert "findings" not in pre
    junk = tmp_path / "junk.kicad_pcb"
    junk.write_text("not a board")
    pre = pf.placement_preflight(junk, "refuse")
    assert pre["checked"] is False and pre["refused"] is False


def test_autoroute_refuses_an_illegal_placement_before_routing(tmp_path, monkeypatch):
    """``placement_preflight="refuse"`` returns before any router is built."""
    from silkroute.server.tools import routing
    bad = _board(tmp_path, (50.0, 50.0, 0.0), (50.4, 50.0, 0.0))

    def _no_router(*a, **k):
        pytest.fail("the router was reached")
    monkeypatch.setattr(routing, "FreeroutingJarBackend", _no_router)
    res = routing.autoroute(str(bad), placement_preflight="refuse")
    assert res["ok"] is False and res["stage"] == "placement_preflight"
    assert res["error"] == "illegal_placement"
    assert res["placement_preflight"]["counts"]["courtyard_overlaps"] == 1
    assert not (tmp_path / "b.routed.kicad_pcb").exists()


def test_the_tools_are_registered_and_build_takes_a_plan(tmp_path):
    from silkroute.server.tools import authoring
    from silkroute.server.tools import placement_plan as tools
    spec = _spec("afe4ch")
    direct = tmp_path / "direct"
    direct.mkdir()
    authoring.build_pcb(copy.deepcopy(spec), str(direct / "afe4ch.kicad_pcb"), place_board=True)
    plan = tools.plan_placement(copy.deepcopy(spec), str(tmp_path / "afe4ch.kicad_pcb"))
    assert Path(plan["path"]).exists()
    checked = tools.check_placement_plan(copy.deepcopy(spec), plan["path"])
    assert checked["ok"] is True and checked["sources"] == {"placer": 42}
    authoring.build_pcb(copy.deepcopy(spec), str(tmp_path / "afe4ch.kicad_pcb"),
                        placement_plan=plan["path"])
    assert _sha(direct / "afe4ch.kicad_pcb") == _sha(tmp_path / "afe4ch.kicad_pcb")


def test_autoroute_refuses_a_pad_short_by_default_and_routes_an_overlap(tmp_path, monkeypatch):
    """#380: the default is ``"auto"``. A pad short stops before a router is
    built; a courtyard overlap (and a caller who says ``"warn"``) gets past the
    preflight."""
    import inspect

    from silkroute.server.tools import routing
    assert inspect.signature(routing.autoroute).parameters["placement_preflight"].default == "auto"
    (tmp_path / "sh").mkdir()
    (tmp_path / "ov").mkdir()
    short = _board(tmp_path / "sh", (50.0, 50.0, 0.0), (50.4, 50.0, 0.0))
    overlap = _board(tmp_path / "ov", (50.0, 50.0, 0.0), (50.0, 51.4, 0.0))

    class _Reached(Exception):
        pass

    def _router(*a, **k):
        raise _Reached
    monkeypatch.setattr(routing, "FreeroutingJarBackend", _router)
    res = routing.autoroute(str(short))
    assert res["ok"] is False and res["error"] == "illegal_placement"
    assert res["placement_preflight"]["mode"] == "auto"
    with pytest.raises(_Reached):
        routing.autoroute(str(overlap))
    with pytest.raises(_Reached):
        routing.autoroute(str(short), placement_preflight="warn")
