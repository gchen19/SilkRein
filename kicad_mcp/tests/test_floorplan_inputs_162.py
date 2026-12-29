"""#162 — a ``placement`` block through every door it can come in by, and the circuits and
outlines on which its placer used to go wrong."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from silkrein.core.constraints import constraints_path_for
from silkrein.layout.authoring.pcb.floorplan.brief import (
    Brief,
    BriefError,
    corners,
    corners_at,
)
from silkrein.layout.authoring.pcb.floorplan.drawn import Shape, gap, rect
from silkrein.layout.authoring.pcb.floorplan.from_circuit import problem_from_circuit
from silkrein.layout.authoring.pcb.floorplan.intents import Netlist, all_links, switch_nodes
from silkrein.layout.authoring.pcb.placement_board import read_placed_board
from silkrein.parts.authoring.pcb.spec_parse import parse_spec

LM358, HEADER = (
    "Amplifier_Operational:LM358",
    "Connector_PinHeader_2.54mm:PinHeader_1x{:02}_P2.54mm_Vertical",
)


def part(ref, footprint, symbol=None, value="x", **more):
    return {"ref": ref, "value": value, "footprint": footprint, **more} | (
        {"symbol": symbol} if symbol else {}
    )


def cap(ref, value="100nF", **more):
    return part(ref, "0603", "Device:C", value, **more)


def res(ref, **more):
    return part(ref, "0603", "Device:R", "10k", **more)


def spec(parts, nets, block, size=(50, 40), **more):
    """``nets`` is ``{name: "U1.8 C1.1"}``."""
    rows = [{"name": n, "nodes": [at.split(".") for at in v.split()]} for n, v in nets.items()]
    return {
        "parts": parts,
        "nets": rows,
        "placement": block,
        "board": {"size_mm": list(size)} if size else {},
        **more,
    }


def amplifier(block, size=(50, 40), **more):
    parts = [part("U1", "SOIC-8", LM358), cap("C1"), res("R1"), res("R2")]
    nets = {
        "+5V": "U1.8 C1.1",
        "GND": "U1.4 C1.2 R2.2",
        "OUT": "U1.1 R1.1",
        "FB": "U1.2 R1.2 R2.1",
    }
    return spec(parts, nets, block, size, **more)


def build(raw, tmp_path, **more):
    from kicad_mcp.authoring.project_builder import build_project

    got = build_project(raw, tmp_path, project_name="b", schematic=False, **more)
    return got, read_placed_board(got["files"]["pcb"]).parts


def rows(got):
    return {r["constraint"]: r for r in got["placement"]["constraints"]}


def links(raw):
    """``{part: [(pin, kind)]}`` of a spec."""
    circuit = parse_spec(raw, strict=False)
    problem = problem_from_circuit(circuit)
    net, out = Netlist(problem), {}
    for ln in all_links(net, {p.ref: str(p.decouples) for p in circuit.parts if p.decouples}):
        out.setdefault(ln.a[0], []).append((f"{ln.b[0]}.{net.pad(ln.b).num}", ln.kind))
    return out


# ── the ways in ───────────────────────────────────────────────────────────────


def test_a_block_survives_the_sheet_planner(tmp_path):
    """Parts with subsystems are spread over sheets, and the circuit is made anew for that."""
    raw = amplifier({"fixed": {"U1": {"at_mm": [30, 25]}}})
    for p, name in zip(raw["parts"], ("amp", "amp", "gain", "gain"), strict=True):
        p["subsystem"] = name
    raw["placement_prefs"] = {"keep_together": [["R1", "R2"]]}
    got, parts = build(raw, tmp_path)
    assert got["placement"]["strategy"] == "floorplan" and parts["U1"].at == (30, 25)
    assert rows(got)["fixed: U1"]["met"] and rows(got)["group: R1, R2"]["met"]


def sidecar(tmp_path, fixed):
    path = constraints_path_for(tmp_path / "b.kicad_pcb")
    path.write_text(
        json.dumps({"version": 1, "fixed": [{"ref": r, **c} for r, c in fixed.items()]})
    )


def test_the_block_wins_over_the_sidecar_and_says_what_it_dropped(tmp_path):
    left, right = [0, 0, 24, 40], [26, 0, 50, 40]
    sidecar(
        tmp_path,
        {
            "U1": {"region": left},
            "R1": {"x_mm": 5, "y_mm": 5},
            "R2": {"relative_to": "U1", "relative_pin": "2", "max_dist_mm": 1},
        },
    )
    block = {
        "regions": [{"refs": ["U1", "R1"], "rect_mm": right}],
        "near": [{"a": "U1.2", "b": "R2", "max_mm": 12}],
    }
    got, parts = build(amplifier(block), tmp_path)
    assert all(r["met"] for r in rows(got).values()) and len(rows(got)) == 3
    assert parts["U1"].at[0] > 26 and parts["R1"].at[0] > 26
    said = "; ".join(got["placement"]["constraints_not_applied"])
    assert "U1: region (the block" in said and "R1: position" in said and "R2: distance" in said


def test_what_the_spec_says_and_the_block_does_not_contradict_is_kept(tmp_path):
    raw = amplifier(
        {
            "regions": [
                {"refs": ["R1"], "rect_mm": [0, 0, 20, 20]},
                {"refs": ["J1"], "rect_mm": [0, 0, 50, 20]},
            ]
        }
    )
    raw["parts"][2]["pcb_at_mm"] = [10, 10]
    raw["parts"].append(part("J1", HEADER.format(4), edge="left"))
    raw["nets"][2]["nodes"].append(["J1", "1"])
    got, parts = build(raw, tmp_path)
    assert parts["R1"].at == (10, 10) and parts["J1"].courtyard_rect[0] < 1.5
    assert all(r["met"] for r in rows(got).values())
    assert {"fixed: R1", "region: R1", "edge: J1 left", "region: J1"} <= set(rows(got))
    assert got["placement"]["constraints_not_applied"] == []


def test_a_plan_of_a_block_is_checked_against_the_block(tmp_path):
    from silkrein.server.tools.authoring import build_pcb
    from silkrein.server.tools.placement_plan import check_placement_plan, plan_placement

    sidecar(tmp_path, {"U1": {"x_mm": 10, "y_mm": 10}})
    raw = amplifier({"fixed": {"U1": {"at_mm": [25, 20], "rotation_deg": 90}}})
    out = str(tmp_path / "b.kicad_pcb")
    plan = plan_placement(raw, out)
    assert plan["ok"], plan["rules"]
    same = check_placement_plan(raw, plan["path"])
    assert same["ok"], same["rules"]
    assert [r["met"] for r in same["placement"]["constraints"]] == [True]
    assert not [w for w in same["build_warnings"] if "placement" in w]
    built = build_pcb(raw, out, placement_plan=plan["path"])
    assert not [w for w in built.get("warnings") or () if "placement block" in w]
    edited = json.loads(Path(plan["path"]).read_text())
    edited["parts"]["U1"]["x_mm"] = 42
    Path(plan["path"]).write_text(json.dumps(edited))
    (row,) = check_placement_plan(raw, plan["path"])["placement"]["constraints"]
    assert not row["met"] and row["broken_by_mm"] == 17
    assert any(
        "fixed: U1 (by 17 mm)" in w
        for w in check_placement_plan(raw, plan["path"])["build_warnings"]
    )


def regulator():
    path = Path(__file__).parent / "datasets/hand_authored_references/lmr33630/spec.json"
    raw = json.loads(path.read_text())
    raw["board"] = {**(raw.get("board") or {}), "size_mm": [40, 35]}
    return raw


def test_place_by_rules_tries_variants_and_says_what_is_not_met(tmp_path):
    from kicad_mcp import server

    raw = regulator() | {"placement": {"apart": [{"a": "L1", "b": "U1", "min_mm": 60}]}}
    got = server.place_by_rules(raw, str(tmp_path), "p", "lmr33630", n_seeds=2)
    assert got["ok"] and not got["constraints"][-1]["met"]
    assert any("apart: L1 - U1" in w for w in got["warnings"])
    boards = [read_placed_board(p).parts for p in sorted(tmp_path.glob("*/p.kicad_pcb"))]
    assert len(boards) == 2 and boards[0]["L1"].at != boards[1]["L1"].at
    refused = server.place_by_rules(raw, str(tmp_path), "p", "lmr33630", nuisance_k=2)
    assert not refused["ok"] and "nuisance_k" in refused["reason"]


def test_a_portfolio_does_not_move_what_a_block_places(tmp_path):
    from silkrein.authoring.authoring.recipes.place_best import place_best_by_rules

    with pytest.raises(ValueError, match="portfolio_k"):
        place_best_by_rules(
            regulator() | {"placement": {}},
            ["lmr33630"],
            None,
            out_dir=tmp_path,
            project_name="p",
            part="lmr33630",
            portfolio_k=1,
        )


def test_a_turn_of_minus_90_in_a_plan_is_a_turn_of_270(tmp_path):
    from silkrein.server.tools.placement_plan import check_placement_plan, plan_placement

    for side in ("left", "right", "top", "bottom"):
        raw = amplifier({"edges": {"J1": side}})
        raw["parts"].append(part("J1", HEADER.format(4)))
        plan = plan_placement(raw, str(tmp_path / "b.kicad_pcb"))
        edited = json.loads(Path(plan["path"]).read_text())
        edited["parts"]["J1"]["rotation_deg"] -= 360
        Path(plan["path"]).write_text(json.dumps(edited))
        (row,) = check_placement_plan(raw, plan["path"])["placement"]["constraints"]
        assert row["met"], row


def test_a_part_with_no_room_is_not_legal_and_is_named_by_build_and_tool(tmp_path):
    """Two arms 4 mm wide: no place for an SOIC-8, and all of it inside the bounding box."""
    from silkrein.server.tools.placement import place_board

    raw = amplifier({})
    raw["board"] = {"outline_polygon": [[0, 0], [40, 0], [40, 4], [4, 4], [4, 30], [0, 30]]}
    got, _ = build(raw, tmp_path)
    tool = place_board(raw, str(tmp_path / "t.kicad_pcb"))
    assert not got["placement"]["legal"] and not tool["legality"]["legal"]
    for said in (got["warnings"], tool["warnings"]):
        assert any(w.startswith("PLACEMENT IS NOT LEGAL - no room") and "U1" in w for w in said)


def test_a_layout_recipe_is_not_taken_for_a_constraints_file(tmp_path):
    got, _ = build(regulator() | {"placement": {}}, tmp_path, layout_recipes=["lmr33630"])
    (said,) = [w for w in got["warnings"] if "does not apply" in w]
    assert "constraints.json" not in said and said.count("layout recipe") == 1
    assert not [n for n in got["placement"]["options_not_used"] if "intent" in n or "refine" in n]
    assert not got["layout_recipes"].get("intent_objective")


# ── outlines and rectangles ───────────────────────────────────────────────────

ROUND = [
    [20 + 15 * math.cos(k * math.pi / 18), 20 + 15 * math.sin(k * math.pi / 18)] for k in range(36)
]
DIAMOND = [[20, 0], [40, 20], [20, 40], [0, 20]]
TRAPEZOID = [[0, 0], [40, 0], [30, 30], [10, 30]]


@pytest.mark.parametrize(
    "outline, block",
    [
        (ROUND, {}),
        (DIAMOND, {}),
        (DIAMOND, {"edges": {"J1": "left"}}),
        (TRAPEZOID, {"edges": {"J1": "left"}}),
    ],
)
def test_a_connector_stays_on_a_board_that_is_no_rectangle(tmp_path, outline, block):
    raw = amplifier(block, None)
    raw["board"] = {"outline_polygon": outline}
    raw["parts"].append(part("J1", HEADER.format(6)))
    raw["nets"][0]["nodes"].append(["J1", "1"])
    got, parts = build(raw, tmp_path)
    assert got["ok"] and got["placement"]["legal"] and not got["placement"]["off_board"]
    assert all(r["met"] for r in rows(got).values())
    if block:  # as far left as it goes: half a millimetre further it is off the board
        x0, y0, _, y1 = parts["J1"].courtyard_rect
        edge = max(_left_of(outline, y) for y in (y0, y1))
        assert 0 <= x0 - edge < 2.5


def _left_of(outline, y):
    xs = []
    for (x0, y0), (x1, y1) in zip(outline, [*outline[1:], outline[0]], strict=True):
        if min(y0, y1) <= y <= max(y0, y1) and y0 != y1:
            xs.append(x0 + (x1 - x0) * (y - y0) / (y1 - y0))
    return min(xs)


def test_an_edge_row_is_not_met_by_a_part_that_sticks_out():
    from silkrein.layout.authoring.pcb.floorplan.solve import Annealer

    raw = amplifier({"edges": {"J1": "left"}})
    raw["parts"].append(part("J1", HEADER.format(6)))
    problem = problem_from_circuit(parse_spec(raw, strict=False))
    run = Annealer(problem, Brief(edges={"J1": "left"}))
    i = run.s.index["J1"]
    run.s.try_move({i: (*run._edge_pose(i, "left", 0.5)[i][:1], -4, run.turns[i]["left"])})
    (row,) = [r for r in run.pinned_rows() if r["constraint"] == "edge: J1 left"]
    assert not row["met"] and row["broken_by_mm"] > 4


def test_parts_fixed_at_an_angle_are_judged_as_they_lie(tmp_path):
    """Two 0603 side by side at 45 degrees: apart, though the boxes round them are not."""
    step = 2.4 / math.sqrt(2)
    fixed = {
        "R1": {"at_mm": [20, 20], "rotation_deg": 45},
        "R2": {"at_mm": [20 + step, 20 + step], "rotation_deg": 45},
    }
    keep = {"rect_mm": [16.5, 16.5, 18.8, 18.8], "why": "finger"}
    got, _ = build(amplifier({"fixed": fixed, "keepouts": [keep]}), tmp_path)
    assert all(r["met"] for r in rows(got).values())
    closer = fixed | {"R2": {"at_mm": [20.5, 20.5], "rotation_deg": 45}}
    with pytest.raises(BriefError, match="R1 and R2 overlap"):
        build(amplifier({"fixed": closer}), tmp_path)


def test_how_far_shapes_are_apart_or_in_each_other():
    box = rect((0, 0, 10, 4))
    assert gap(box, rect((4.9, -5, 5.1, 9))) == pytest.approx(-5.1)
    assert gap(box, rect((10, 0, 12, 4))) == pytest.approx(0)
    assert gap(box, rect((8, 1, 9, 2))) == pytest.approx(-2)
    assert gap(box, rect((13, 8, 14, 9))) == pytest.approx(5)
    # a round pad, an oval one across another, two in line
    assert gap(box, Shape([(13, 8)], 1)) == pytest.approx(4)
    assert gap(Shape([(-3, 0), (3, 0)], 1), Shape([(0, -3), (0, 3)], 1)) == pytest.approx(-5)
    assert gap(Shape([(0, 0), (2, 0)], 1), Shape([(5, 0), (9, 0)], 1)) == pytest.approx(1)


def test_a_thin_keepout_is_kept_clear(tmp_path):
    block = {"keepouts": [{"rect_mm": [11.9, 0, 12.1, 20], "why": "score line"}]}
    got, parts = build(amplifier(block, (24, 20)), tmp_path)
    assert rows(got)["keepout score line"]["met"]
    for p in parts.values():
        assert not (p.courtyard_rect[0] < 11.95 and p.courtyard_rect[2] > 12.05), p.ref


def test_a_limit_met_exactly_is_met(tmp_path):
    fixed = {"R1": {"at_mm": [10.1, 5]}, "R2": {"at_mm": [14.4, 5]}}
    near = [{"a": "R1", "b": "R2", "max_mm": 4.3}]
    got, _ = build(amplifier({"fixed": fixed, "near": near}), tmp_path)
    assert all(r["met"] for r in rows(got).values())


@pytest.mark.parametrize(
    "block, size, said",
    [
        ({"regions": [{"refs": ["J1"], "rect_mm": [5, 5, 15, 15]}]}, (50, 40), "J1 does not fit"),
        ({"regions": [{"refs": ["R1"], "rect_mm": [60, 5, 70, 15]}]}, (50, 40), "R1 does not fit"),
        ({"edges": {"J1": "top"}}, (15, 40), "need 1[0-9.]+ mm of the top edge"),
        ({"edges": {"J1": "any"}}, (15, 15), "longer than every edge"),
    ],
)
def test_what_is_too_small_for_its_part_is_refused(tmp_path, block, size, said):
    raw = amplifier(block, size)
    raw["parts"].append(part("J1", HEADER.format(6)))
    with pytest.raises(BriefError, match=said):
        build(raw, tmp_path)


def test_a_group_beside_a_long_header_is_together(tmp_path):
    block = {
        "fixed": {"J1": {"at_mm": [5, 5]}},
        "near": [{"a": "R1", "b": "J1.12", "max_mm": 5}],
        "group": [{"refs": ["J1", "R1"]}],
    }
    raw = amplifier(block)
    raw["parts"].append(part("J1", HEADER.format(12)))
    got, _ = build(raw, tmp_path)
    assert all(r["met"] for r in rows(got).values()), rows(got)


def test_a_connector_leaves_the_edge_for_a_rule_but_not_for_a_capacitor(tmp_path):
    raw = amplifier(
        {
            "fixed": {"U1": {"at_mm": [30, 30]}},
            "near": [{"a": "J1.1", "b": "U1", "max_mm": 12}, {"a": "R2", "b": "J2.1", "max_mm": 5}],
        },
        (60, 60),
    )
    raw["parts"] += [part("J1", HEADER.format(4)), part("J2", HEADER.format(4))]
    got, parts = build(raw, tmp_path)
    assert got["placement"]["legal"] and all(r["met"] for r in rows(got).values()), rows(got)
    x0, y0, x1, y1 = parts["J2"].courtyard_rect
    assert min(x0, y0, 60 - x1, 60 - y1) < 1.5


def errors(pcb):
    """What KiCad's own checker calls an error of the placement."""
    import subprocess

    out = Path(pcb).with_suffix(".json")
    subprocess.run(
        ["kicad-cli", "pcb", "drc", "--format", "json", "--severity-error", "-o", out, pcb],
        check=True,
        capture_output=True,
    )
    kinds = {v["type"] for v in json.loads(out.read_text())["violations"]}
    return kinds & {
        "items_not_allowed",
        "copper_edge_clearance",
        "courtyards_overlap",
        "shorting_items",
        "clearance",
    }


def crowd(block, size, **board):
    raw = spec(
        [part("U1", "SOIC-8", LM358)] + [res(f"R{n}") for n in range(1, 13)], {}, block, size
    )
    raw["nets"] = [
        {"name": f"N{n}", "nodes": [["U1", str(n % 8 + 1)], [f"R{n}", "1"]]} for n in range(1, 9)
    ]
    raw["board"] |= board
    return raw


@pytest.mark.parametrize("variant", [0, 5])
def test_copper_keeps_its_clearance_to_a_cutout(tmp_path, variant):
    hole = {"polygon": [[13.4, 8.1], [16.4, 8.1], [16.4, 17.1], [13.4, 17.1]]}
    got, _ = build(crowd({"variant": variant}, (30, 25), cutouts=[hole]), tmp_path)
    assert got["placement"]["legal"] and not errors(got["files"]["pcb"])


@pytest.mark.parametrize("variant", [4, 6, 7])
def test_nothing_reaches_into_a_hole_or_a_keepout_off_the_grid(tmp_path, variant):
    keep = {"name": "ant", "rect_mm": [16.13, 9.13, 28, 25], "footprints": "not_allowed"}
    screw = {"at_mm": [3.73, 3.6], "diameter_mm": 3.2, "keepout_diameter_mm": 6.4}
    raw = crowd({"variant": variant}, (28, 25), keepouts=[keep], mounting_holes=[screw])
    got, _ = build(raw, tmp_path)
    assert got["placement"]["legal"] and not errors(got["files"]["pcb"])


@pytest.mark.parametrize(("wide", "pins"), [(28, 4), (27.6, 5)])
def test_a_header_goes_between_the_holes_or_else_inside(tmp_path, wide, pins):
    """13.2 mm of header in the 13.5 mm between two screws; 15.8 mm of it has to go elsewhere."""
    at = [[x, y] for x in (4, wide - 4) for y in (4, 18)]
    screws = [{"at_mm": a, "diameter_mm": 3.2, "keepout_diameter_mm": 6.4} for a in at]
    raw = crowd({}, (wide, 22), mounting_holes=screws)
    raw["parts"].append(part("J1", HEADER.format(pins)))
    got, parts = build(raw, tmp_path)
    assert got["placement"]["legal"] and not errors(got["files"]["pcb"])
    assert (min(parts["J1"].at[1], 22 - parts["J1"].at[1]) < 3) == (pins == 4)


def test_a_keepout_on_the_back_is_not_in_the_way_of_the_front(tmp_path):
    keep = {"name": "b", "rect_mm": [8, 0, 26, 20], "footprints": "not_allowed", "layers": "B.Cu"}
    got, parts = build(crowd({}, (26, 20), keepouts=[keep]), tmp_path)
    assert got["placement"]["legal"] and any(p.at[0] > 9 for p in parts.values())


@pytest.mark.parametrize("variant", [0, 1])
def test_the_area_a_module_keeps_clear_is_kept_clear(tmp_path, variant):
    raw = crowd({"variant": variant}, (60, 50))
    raw["parts"].append(part("U2", "RF_Module:DecaWave_DWM1001"))
    got, _ = build(raw, tmp_path)
    assert got["placement"]["legal"] and not errors(got["files"]["pcb"])


def test_two_fixed_parts_whose_courtyards_are_apart_are_taken(tmp_path):
    """Two headers at 3.81 mm: closer than the placer would put them, and no overlap."""
    raw = amplifier({"fixed": {"J1": {"at_mm": [10, 10]}, "J2": {"at_mm": [13.81, 10]}}})
    raw["parts"] += [part("J1", HEADER.format(4)), part("J2", HEADER.format(4))]
    got, parts = build(raw, tmp_path)
    assert got["placement"]["legal"] and parts["J2"].at == (13.81, 10)
    assert not errors(got["files"]["pcb"])


def test_a_pin_with_two_lands_is_as_near_as_the_nearer_one(tmp_path):
    """Pad 2 of a SOT-223 is its middle lead and its tab, 6.3 mm apart."""
    where = {"U3": {"at_mm": [20, 20]}, "R1": {"at_mm": [27.5, 20]}}
    raw = amplifier({"fixed": where, "apart": [{"a": "U3.2", "b": "R1.1", "min_mm": 7}]})
    raw["parts"].append(part("U3", "SOT-223"))
    raw["nets"][0]["nodes"].append(["U3", "2"])
    got, parts = build(raw, tmp_path)
    r1 = next(p.at for p in parts["R1"].pads if p.num == "1")
    real = min(math.dist(p.at, r1) for p in parts["U3"].pads if p.num == "2")
    row = rows(got)["apart: U3.2 - R1.1 7 mm"]
    assert real < 6 and row["broken_by_mm"] == pytest.approx(7 - real, abs=0.02)


def test_a_sidecar_may_name_what_is_no_part(tmp_path):
    sidecar(
        tmp_path,
        {
            "MH1": {"reason": "chassis screw"},
            "Q9": {"x_mm": 5, "y_mm": 5},
            "R1": {"relative_to": "U9", "max_dist_mm": 3},
        },
    )
    got, _ = build(amplifier({}), tmp_path)
    said = "; ".join(got["placement"]["constraints_not_applied"])
    assert "Q9: there is no such part" in said and "relative_to U9" in said and "MH1" not in said


def test_what_a_sidecar_says_is_listed_only_when_it_was_not_done(tmp_path):
    sidecar(tmp_path, {"J1": {"edge": "left", "lock": False}})
    raw = amplifier({"fixed": {"U1": {"at_mm": [25, 20]}}})
    raw["parts"][0]["pcb_rotation_deg"] = 90
    raw["parts"].append(part("J1", HEADER.format(4)))
    got, parts = build(raw, tmp_path)
    assert parts["U1"].rot % 360 == 90
    (said,) = got["placement"]["constraints_not_applied"]
    assert said.startswith("J1: lock false")


def test_a_sidecar_distance_is_to_the_nearest_pad_as_the_score_has_it(tmp_path):
    """And ``C1.*`` says the same in a block."""
    sidecar(tmp_path, {"C1": {"relative_to": "U1", "relative_pin": "8", "max_dist_mm": 2.5}})
    fixed = {"U1": {"at_mm": [20, 20]}, "C1": {"at_mm": [26.1, 18.1]}}
    raw = amplifier({"fixed": fixed, "near": [{"a": "C1.*", "b": "U1.7", "max_mm": 3}]})
    raw["parts"][1]["footprint"] = "1206"
    got, parts = build(raw, tmp_path)
    pin = next(p.at for p in parts["U1"].pads if p.num == "8")
    assert (
        min(math.dist(p.at, pin) for p in parts["C1"].pads) < 2.5 < math.dist(parts["C1"].at, pin)
    )
    assert rows(got)["near: C1.* - U1.8 2.5 mm"]["met"]


# ── what the netlist asks for ─────────────────────────────────────────────────


def test_a_crystal_called_x1_goes_to_its_chip_and_a_terminal_called_x2_to_the_edge(tmp_path):
    parts = [
        part("U1", "SOIC-8", LM358),
        part("X1", "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm"),
        part("X2", HEADER.format(4)),
    ]
    nets = {"XIN": "U1.2 X1.1", "XOUT": "U1.3 X1.3", "A": "U1.1 X2.1"}
    raw = spec(parts, nets, {"fixed": {"U1": {"at_mm": [30, 30]}}}, (60, 60))
    got, placed = build(raw, tmp_path)
    assert math.dist(placed["X1"].at, (30, 30)) < 10
    assert all(r["mm"] < 8 for r in got["placement"]["links"] if r["kind"] == "crystal")
    x0, y0, x1, y1 = placed["X2"].courtyard_rect
    assert min(x0, y0, 60 - x1, 60 - y1) < 1.5


def buck(cin="C1", fb="FB", sw="SW", **cin_more):
    """TPS54302: 1 GND, 2 SW, 3 VIN, 4 FB, 5 EN, 6 BOOT."""
    parts = [
        part("J1", HEADER.format(2)),
        part("J2", HEADER.format(4)),
        part("U1", "SOT-23-6", "Regulator_Switching:TPS54302"),
        cap(cin, "10uF", **cin_more),
        part("L1", "Inductor_SMD:L_Bourns-SRN4018", "Device:L", "10uH"),
        cap("C4", "22uF"),
        res("RFB1"),
        res("RFB2"),
    ]
    nets = {
        "+12V": f"J1.1 U1.3 {cin}.1",
        "GND": f"J1.2 U1.1 {cin}.2 C4.2 RFB2.2 J2.2",
        sw: "U1.2 L1.1",
        "+3V3": "L1.2 C4.1 RFB1.1 J2.1",
        fb: "U1.4 RFB1.2 RFB2.1",
    }
    return spec(parts, nets, {})


@pytest.mark.parametrize("cin", ["C1", "CIN1"])
def test_a_regulator_has_its_input_capacitor_and_its_inductor_the_output_one(cin):
    got = links(buck(cin))
    assert (("U1.3", "bulk")) in got[cin]
    assert ("L1.2", "bulk") in got["C4"]


@pytest.mark.parametrize("fb, sw", [("FB", "SW"), ("3V3_FB", "3V3_SW"), ("Net-(U1-FB)", "5V_SW")])
def test_feedback_and_switch_nets_are_known_by_the_pins_they_go_to(fb, sw):
    raw = buck(fb=fb, sw=sw)
    problem = problem_from_circuit(parse_spec(raw, strict=False))
    net = Netlist(problem)
    assert switch_nodes(net) == [sw] and net.supply == {"+12V", "+3V3"}
    got = links(raw)
    assert ("U1.2", "switching") in got["L1"]
    assert ("U1.4", "feedback") in got["RFB1"] and ("U1.4", "feedback") in got["RFB2"]


def test_a_fixed_regulator_senses_its_rail_and_the_rail_stays_one():
    raw = buck()
    raw["nets"] = [n for n in raw["nets"] if n["name"] != "FB"]
    raw["nets"][3]["nodes"].append(["U1", "4"])
    net = Netlist(problem_from_circuit(parse_spec(raw, strict=False)))
    assert "+3V3" in net.supply and not net.feedback


def test_a_capacitor_by_any_name_goes_where_it_is_declared():
    assert ("U1.3", "decoupling") in links(buck("CIN1", decouples="U1.3"))["CIN1"]


def test_a_declared_capacitor_keeps_its_pin_for_itself():
    parts = [
        part("U1", "SOIC-8", LM358),
        part("U2", "SOIC-8", LM358),
        cap("C1"),
        cap("C2", decouples="U1.8"),
    ]
    raw = spec(parts, {"+5V": "U1.8 U2.8 C1.1 C2.1", "GND": "U1.4 U2.4 C1.2 C2.2"}, {})
    got = links(raw)
    assert got["C2"][0] == ("U1.8", "decoupling") and got["C1"][0] == ("U2.8", "decoupling")


@pytest.mark.parametrize(
    "ref, kind",
    [("CIN1", "C"), ("R_FB", "R"), ("LOUT", "L"), ("CN1", "CN"), ("LED1", "LED"), ("RN1", "RN")],
)
def test_a_reference_says_what_a_part_is(ref, kind):
    raw = spec([part(ref, "0603")], {}, {})
    assert problem_from_circuit(parse_spec(raw, strict=False)).by_ref[ref].prefix == kind


def test_corners_turn_as_kicad_turns():
    raw = spec([part("J1", HEADER.format(4))], {}, {})
    p = problem_from_circuit(parse_spec(raw, strict=False)).by_ref["J1"]
    xs, ys = zip(*corners_at(p, (10, 10), 90), strict=True)
    assert max(xs) - min(xs) == pytest.approx(p.box[3] - p.box[1])
    assert max(xs) > 17 and max(ys) < 13  # pins 2 to 4 go right
