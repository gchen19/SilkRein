"""#162 — the constraint-driven floorplan: what the user asks for holds or is refused, the same
input gives the same board, and each decoupling capacitor goes to a supply pin."""

from __future__ import annotations

import math
from dataclasses import replace

import pytest
from silkrein.layout.authoring.pcb.floorplan import (
    Brief,
    BriefError,
    problem_from_board,
    solve,
)
from silkrein.layout.authoring.pcb.floorplan.brief import EDGES
from silkrein.layout.authoring.pcb.floorplan.cost import State
from silkrein.layout.authoring.pcb.floorplan.intents import Netlist, all_links, switch_nodes
from silkrein.layout.authoring.pcb.floorplan.loop import Verdict, place_and_route
from silkrein.layout.authoring.pcb.floorplan.problem import Pad, Part, Problem, is_ground, rail_name

MOVES = 2500


def two_pad(ref, a, b, value="", pitch=1.6):
    return Part(
        ref,
        "R_0603",
        [Pad("1", a, -pitch / 2, 0, 0.8, 0.9, False), Pad("2", b, pitch / 2, 0, 0.8, 0.9, False)],
        (-1.5, -0.75, 1.5, 0.75),
        (0, 0),
        0.0,
        value=value,
    )


def chip(ref, nets, kinds=(), footprint="SOIC-8"):
    half = len(nets) // 2
    pads = []
    for i, net in enumerate(nets):
        left = i < half
        y = (i if left else 2 * half - 1 - i) * 1.27 - (half - 1) * 1.27 / 2
        pads.append(
            Pad(
                str(i + 1),
                net,
                -2.7 if left else 2.7,
                y,
                1.5,
                0.6,
                False,
                dict(kinds).get(i + 1, ""),
            )
        )
    return Part(ref, footprint, pads, (-3.7, -2.7, 3.7, 2.7), (0, 0), 0.0)


def header(ref, nets):
    n = len(nets)
    return Part(
        ref,
        "PinHeader",
        [Pad(str(i + 1), net, 0, i * 2.54, 1.7, 1.7, True) for i, net in enumerate(nets)],
        (-1.8, -1.8, 1.8, (n - 1) * 2.54 + 1.8),
        (0, 0),
        0.0,
    )


@pytest.fixture
def board():
    """Two chips, their capacitors, a few resistors and two headers on 40 x 30 mm."""
    parts = [
        chip(
            "U1",
            ["A", "B", "C", "GND", "D", "E", "SCL", "+3V3"],
            {4: "power_in", 8: "power_in"}.items(),
        ),
        chip(
            "U2",
            ["A", "B", "SDA", "GND", "F", "G", "SCL", "+3V3"],
            {4: "power_in", 8: "power_in"}.items(),
        ),
        two_pad("C1", "+3V3", "GND", "100n"),
        two_pad("C2", "+3V3", "GND", "100n"),
        two_pad("R1", "D", "H1"),
        two_pad("R2", "F", "H2"),
        header("J1", ["+3V3", "GND", "H1", "E"]),
        header("J2", ["H2", "G", "SDA", "GND"]),
    ]
    return Problem(parts, [(100, 50), (140, 50), (140, 80), (100, 80)], poured=frozenset({"GND"}))


def boxes(problem, sol):
    out = {}
    for p in problem.parts:
        (ax, ay), t = sol.positions[p.ref], math.radians(sol.rotations[p.ref])
        c, s = math.cos(t), math.sin(t)
        x0, y0, x1, y1 = p.box
        pts = [
            (ax + x * c + y * s, ay - x * s + y * c)
            for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
        ]
        xs, ys = zip(*pts, strict=True)
        out[p.ref] = (min(xs), min(ys), max(xs), max(ys))
    return out


def test_the_same_input_gives_the_same_board(board):
    a, b = (solve(board, moves=MOVES) for _ in range(2))
    assert a.positions == b.positions and a.rotations == b.rotations and a.cost == b.cost
    assert solve(board, moves=MOVES, variant=1).positions != a.positions


def test_the_result_is_legal_by_an_independent_check(board):
    sol = solve(board, moves=MOVES)
    assert sol.legal, sol.report
    got = boxes(board, sol)
    for ref, r in got.items():
        assert r[0] >= 99.8 and r[1] >= 49.8 and r[2] <= 140.2 and r[3] <= 80.2, ref
    refs = sorted(got)
    for i, a in enumerate(refs):
        for b in refs[i + 1 :]:
            A, B = got[a], got[b]
            assert (
                min(A[2], B[2]) - max(A[0], B[0]) < 1e-3 or min(A[3], B[3]) - max(A[1], B[1]) < 1e-3
            ), (a, b)


def test_each_capacitor_serves_its_own_supply_pin_and_sits_there(board):
    sol = solve(board, moves=MOVES)
    rows = [r for r in sol.report["links"] if r["kind"] == "decoupling"]
    assert {r["pin"] for r in rows} == {"U1.8", "U2.8"}
    assert all(r["mm"] <= r["limit_mm"] for r in rows), rows


def test_a_declared_pin_wins_over_the_guess(board):
    links = all_links(Netlist(board), {"C1": "U2.8"})
    at = {ln.a[0]: ln.b for ln in links if ln.kind == "decoupling"}
    assert at == {"C1": ("U2", 7), "C2": ("U1", 7)}


def test_the_brief_holds(board):
    brief = {
        "fixed": {"U2": {"at_mm": [20, 15], "rotation_deg": 90}},
        "edges": {"J1": "right", "J2": "top"},
        "regions": [{"refs": ["U1", "R1"], "rect_mm": [0, 0, 14, 30], "why": "quiet side"}],
        "keepouts": [{"rect_mm": [26, 20, 34, 30], "why": "antenna"}],
        "near": [{"a": "C2", "b": "U2.8", "max_mm": 3.0}],
        "apart": [{"a": "U1", "b": "J1", "min_mm": 20}],
    }
    sol = solve(board, brief, moves=MOVES)
    assert sol.legal, sol.report
    assert sol.positions["U2"] == (120, 65) and sol.rotations["U2"] == 90
    got = boxes(board, sol)
    assert 140 - got["J1"][2] < 1 and got["J2"][1] - 50 < 1
    assert got["U1"][2] <= 114.01 and got["R1"][2] <= 114.01
    for ref, r in got.items():
        assert not (r[2] > 126.3 and r[0] < 133.7 and r[3] > 70.3), f"{ref} is in the keepout"
    assert (
        all(row["met"] for row in sol.report["constraints"]) and len(sol.report["constraints"]) == 8
    )


@pytest.mark.parametrize(
    "raw, said",
    [
        ({"fixed": {"U9": {"at_mm": [1, 1]}}}, "no part 'U9'"),
        ({"boardsize": [1, 2]}, "unknown key 'boardsize'"),
        ({"edges": {"J1": "north"}}, "use left, right, top, bottom or any"),
        ({"near": [{"a": "C1", "b": "U1.99", "max_mm": 1}]}, "U1 has no pad '99'"),
        ({"fixed": {"U1": {"at_mm": [10, 10]}, "U2": {"at_mm": [12, 10]}}}, "U1 and U2 overlap"),
        ({"regions": [{"refs": ["U1", "U2"], "rect_mm": [0, 0, 8, 6]}]}, "its parts need"),
        (
            {
                "fixed": {"U1": {"at_mm": [30, 20]}},
                "keepouts": [{"rect_mm": [20, 10, 40, 30], "why": "antenna"}],
            },
            "mm inside the keepout antenna",
        ),
        (
            {
                "fixed": {"U1": {"at_mm": [5, 5]}, "U2": {"at_mm": [30, 20]}},
                "near": [{"a": "U1.8", "b": "U2.8", "max_mm": 5}],
            },
            "both fixed",
        ),
        ({"fixed": {"J1": {"at_mm": [5, 5]}}, "edges": {"J1": "left"}}, "give one"),
    ],
)
def test_what_cannot_hold_is_refused_before_any_search(board, raw, said):
    with pytest.raises(BriefError, match=None) as e:
        solve(board, raw)
    assert said in str(e.value)


def test_an_edge_too_short_for_its_parts_is_refused(board):
    low = Problem(board.parts, [(0, 0), (60, 0), (60, 14), (0, 14)])
    with pytest.raises(
        BriefError, match=r"U1, U2, J1 need .* mm of the left edge, which is 14 mm long"
    ):
        Brief.from_dict({"edges": {"U1": "left", "U2": "left", "J1": "left"}}).check(low)


def test_a_fixed_part_may_hang_over_the_edge_and_costs_only_what_is_on_the_board(board):
    tight = Problem([board.by_ref["U1"], board.by_ref["J1"]], [(0, 0), (12, 0), (12, 8), (0, 8)])
    Brief.from_dict({"fixed": {"J1": {"at_mm": [0, 0], "rotation_deg": 90}}}).check(tight)


def test_a_board_too_small_for_its_parts_is_refused(board):
    small = Problem(board.parts, [(0, 0), (12, 0), (12, 10), (0, 10)])
    with pytest.raises(BriefError, match=r"need .* mm2 and the board has 120 mm2"):
        solve(small)


def test_connectors_go_to_an_edge_without_being_told(board):
    sol = solve(board, moves=MOVES)
    got = boxes(board, sol)
    for ref in ("J1", "J2"):
        r = got[ref]
        assert min(r[0] - 100, r[1] - 50, 140 - r[2], 80 - r[3]) < 1.0, ref


def test_a_move_costs_what_a_full_recount_says(board):
    s = State(board, Brief())
    total = s.total()
    for n in range(60):
        i = n % s.n
        delta, token = s.try_move({i: (100 + (n * 7) % 40, 50 + (n * 11) % 30, 90.0 * (n % 4))})
        if n % 3 == 0:
            s.undo(token)
        else:
            total += delta
        assert s.total() == pytest.approx(total)


def test_a_part_far_off_the_board_is_not_on_free_ground(board):
    s = State(board, Brief())
    s.try_move({2: (400, 65, 0.0)})
    assert (
        s.forbidden[2].area(s.rects[2]) == pytest.approx(3.0 * 1.5, abs=1.2)
        and "C1" in s.off_board()
    )


def test_a_part_goes_behind_a_chip_but_not_behind_copper_that_comes_out_there():
    slug = [Pad("9", "GND", 0, 0, 3, 3, False), Pad("9", "GND", 0.5, 0.5, 0.4, 0.4, True)]
    chip = Part("U1", "QFN", slug, (-4, -4, 4, 4), (6, 5), 0.0)
    pins = Part(
        "J1", "PinHeader", [Pad("1", "A", 0, 0, 1.7, 1.7, True)], (-2, -2, 2, 2), (15, 5), 0.0
    )
    back = [
        Part(f"C{n}", "0603", [Pad("1", "A", 0, 0, 1, 1, False)], (-1, -1, 1, 1), at, 0.0, "B")
        for n, at in ((1, (6.5, 5.5)), (2, (3.5, 5)), (3, (15, 5)), (4, (17.5, 5)))
    ]
    s = State(Problem([chip, pins, *back], [(0, 0), (20, 0), (20, 10), (0, 10)]), Brief())
    assert [row[:2] for row in s.overlaps()] == [("U1", "C1"), ("J1", "C3")]


def spec(**more):
    parts = [
        {
            "ref": "U1",
            "value": "LM358",
            "footprint": "SOIC-8",
            "symbol": "Amplifier_Operational:LM358",
        },
        {"ref": "C1", "value": "100nF", "footprint": "0603", "symbol": "Device:C"},
        {"ref": "R1", "value": "10k", "footprint": "0603", "symbol": "Device:R"},
        {"ref": "R2", "value": "10k", "footprint": "0603", "symbol": "Device:R"},
        {
            "ref": "J1",
            "value": "IO",
            "footprint": "PinHeader_1x4",
            "symbol": "Connector_Generic:Conn_01x04",
        },
    ]
    nets = [
        {"name": "+5V", "nodes": [["U1", "8"], ["C1", "1"], ["J1", "1"]]},
        {"name": "GND", "nodes": [["U1", "4"], ["C1", "2"], ["J1", "2"], ["R2", "2"]]},
        {"name": "IN", "nodes": [["U1", "3"], ["J1", "3"]]},
        {"name": "OUT", "nodes": [["U1", "1"], ["J1", "4"], ["R1", "1"]]},
        {"name": "FB", "nodes": [["U1", "2"], ["R1", "2"], ["R2", "1"]]},
    ]
    return {"parts": parts, "nets": nets, "board": {"size_mm": [30, 25]}, **more}


def test_a_spec_with_a_placement_block_is_built_by_it(tmp_path):
    from kicad_mcp.authoring.project_builder import build_project

    brief = {"fixed": {"U1": {"at_mm": [15, 12], "rotation_deg": 90}}, "edges": {"J1": "left"}}
    got = build_project(
        spec(placement=brief), tmp_path, project_name="b", schematic=False, place_board=True
    )
    assert got["ok"] and got["placement"]["legal"], got.get("reason")
    assert got["placement"]["strategy"] == "floorplan"
    from silkrein.layout.authoring.pcb.placement_board import read_placed_board

    parts = read_placed_board(got["files"]["pcb"]).parts
    assert parts["U1"].at == (15, 12) and parts["U1"].rot % 360 == 90
    assert parts["J1"].courtyard_rect[0] < 1
    pins = {p.num: p.at for p in parts["U1"].pads}
    assert min(math.dist(p.at, pins["8"]) for p in parts["C1"].pads if p.net == "+5V") < 3


@pytest.mark.parametrize(
    "change, said",
    [
        ({"placement": {"fixed": {"U7": {"at_mm": [1, 1]}}}}, "no part 'U7'"),
        ({"placement": {"near": [{"a": "C1"}]}}, "near\\[0\\]: needs"),
        ({"placement": {}, "board": {}}, "needs board.size_mm"),
        ({"placement": []}, "must be an object"),
    ],
)
def test_a_spec_brief_that_cannot_hold_is_refused(tmp_path, change, said):
    from kicad_mcp.authoring.project_builder import build_project

    with pytest.raises(ValueError, match=said):
        build_project(spec(**change), tmp_path, project_name="b", schematic=False, place_board=True)


@pytest.mark.parametrize("given", ["nothing", "at_mm"])
def test_the_block_places_the_board_without_being_asked_to(tmp_path, given):
    """``place_board`` left out: parts with no position, or only a schematic ``at_mm``."""
    from kicad_mcp.authoring.project_builder import build_project

    raw = spec(placement={"fixed": {"U1": {"at_mm": [15, 12], "rotation_deg": 90}}})
    if given == "at_mm":
        for n, part in enumerate(raw["parts"]):
            part["at_mm"] = [40 + 25 * n, 60]
    got = build_project(raw, tmp_path, project_name="b", schematic=False)
    assert got["placement"]["strategy"] == "floorplan" and got["placement"]["legal"]
    assert got["placement"]["constraints"] == [
        {"constraint": "fixed: U1", "met": True, "broken_by_mm": 0.0}
    ]


def test_an_impossible_brief_is_refused_without_place_board_too(tmp_path):
    from kicad_mcp.authoring.project_builder import build_project

    raw = spec(placement={"fixed": {"U7": {"at_mm": [1, 1]}}})
    with pytest.raises(ValueError, match="no part 'U7'"):
        build_project(raw, tmp_path, project_name="b", schematic=False)


def test_a_block_switched_off_is_said(tmp_path):
    from kicad_mcp.authoring.project_builder import build_project

    raw = spec(placement={"edges": {"J1": "left"}})
    for n, part in enumerate(raw["parts"]):
        part["pcb_at_mm"] = [5 + 5 * n, 10]
    got = build_project(raw, tmp_path, project_name="b", schematic=False, place_board=False)
    assert any("placement block was not used" in w for w in got["warnings"])


def test_a_constraint_that_is_not_met_is_a_warning(tmp_path):
    """U1 and J1 cannot be 60 mm apart on a 30 mm board."""
    from kicad_mcp.authoring.project_builder import build_project

    raw = spec(placement={"apart": [{"a": "U1", "b": "J1", "min_mm": 60}]})
    got = build_project(raw, tmp_path, project_name="b", schematic=False)
    (row,) = got["placement"]["constraints"]
    assert not row["met"]
    said = [w for w in got["warnings"] if w.startswith("placement constraints not met")]
    assert len(said) == 1 and "apart: U1 - J1" in said[0]


def test_what_the_sidecar_says_and_the_brief_cannot_hold_is_named():
    from pathlib import Path

    from silkrein.core.constraints import Constraint, Constraints
    from silkrein.layout.authoring.pcb.board_placer import place_board
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec

    rows = [
        Constraint(ref="J1", edge="left", edge_pos=0.2),
        Constraint(ref="C1", relative_to="U1", relative_pin="8"),
        Constraint(ref="R1", rotation_deg=90),
        Constraint(ref="R2", relative_to="U1", relative_pin="2", max_dist_mm=6, side="opposite"),
        Constraint(ref="U1", x_mm=15, y_mm=12, lock=False, layer="F.Cu"),
    ]
    side = Constraints(version=1, path=Path("x"), fixed={c.ref: c for c in rows})
    report = place_board(parse_spec(spec(placement={})), constraints=side).report
    said = report["constraints_not_applied"]
    assert [m.split(":")[0] for m in said] == ["C1", "J1", "R1", "R2", "U1"]
    assert "side opposite" in said[3] and "lock false" in said[4]
    assert "edge_pos" in said[1] and "max_dist_mm" in said[0] and "rotation" in said[2]


def _tool(raw, tmp_path, **options):
    from silkrein.layout.authoring.pcb.placement_board import read_placed_board
    from silkrein.server.tools.placement import place_board

    out = tmp_path / "b.kicad_pcb"
    got = place_board(raw, str(out), **options)
    return got, read_placed_board(str(out)).parts


def test_the_tool_writes_the_board_it_reports(tmp_path, monkeypatch):
    """The ``place_board`` tool places once: the saved poses are the ones its report is about."""
    from silkrein.layout.authoring.pcb.floorplan import from_circuit

    solved = []
    real = from_circuit.solve
    monkeypatch.setattr(
        from_circuit, "solve", lambda *a, **k: solved.append(real(*a, **k)) or solved[-1]
    )
    raw = spec(placement={"edges": {"J1": "left"}, "near": [{"a": "U1", "b": "J1", "max_mm": 1}]})
    got, parts = _tool(raw, tmp_path)
    assert len(solved) == 1 and got["report"]["strategy"] == "floorplan"
    for ref, at in solved[0].positions.items():
        assert parts[ref].at == pytest.approx(at, abs=1e-3)
    assert any(w.startswith("placement constraints not met") for w in got["warnings"])
    assert not any("placement block was not used" in w for w in got["warnings"])


def test_the_tool_holds_a_board_pose_given_on_the_part(tmp_path):
    raw = spec(placement={})
    raw["parts"][0].update(pcb_at_mm=[15.875, 12.0625], pcb_rotation_deg=90)
    got, parts = _tool(raw, tmp_path)
    assert parts["U1"].at == pytest.approx((15.875, 12.0625), abs=1e-4)
    assert parts["U1"].rot % 360 == 90
    assert [r["constraint"] for r in got["report"]["constraints"]] == ["fixed: U1"]


def test_a_fixed_part_is_exactly_where_it_was_put(board):
    brief = Brief(fixed={"U1": {"at_mm": [20.3175, 15.0625]}})
    assert solve(board, brief, moves=300).positions["U1"] == (120.3175, 65.0625)


@pytest.mark.parametrize("key", ["keepouts", "regions"])
def test_a_rectangle_may_be_given_by_any_two_corners(board, key):
    row = {"rect_mm": [30, 20, 10, 5], **({"refs": ["U1"]} if key == "regions" else {})}
    assert getattr(Brief.from_dict({key: [row]}), key)[0]["rect_mm"] == [10, 5, 30, 20]
    with pytest.raises(BriefError, match="rect_mm"):
        Brief.from_dict({key: [{**row, "rect_mm": [30, 20, 30, 5]}]})
    if key == "keepouts":
        with pytest.raises(BriefError, match="inside the keepout"):
            Brief(keepouts=[row], fixed={"U1": {"at_mm": [20, 12]}}).check(board)


def test_a_bare_name_is_measured_from_the_origin_before_and_after(board):
    """The nearest pads of U1 and J1 are closer than 10 mm; their origins are not."""
    near = [{"a": "U1", "b": "J1", "max_mm": 10}]
    fixed = {"U1": {"at_mm": [20, 15]}, "J1": {"at_mm": [9, 15]}}
    with pytest.raises(BriefError, match="mm apart"):
        Brief(fixed=fixed, near=near).check(board)


def test_the_pad_of_a_plated_mounting_hole_is_kept_clear():
    from silkrein.layout.authoring.pcb.floorplan.from_circuit import problem_from_circuit
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec

    hole = {"at_mm": [10, 10], "diameter_mm": 3.2, "plated": True, "pad_diameter_mm": 6.4}
    raw = spec(placement={}, board={"size_mm": [30, 25], "mounting_holes": [hole]})
    (keep,) = problem_from_circuit(parse_spec(raw)).keepouts
    assert max(x for x, _ in keep) - min(x for x, _ in keep) == pytest.approx(6.4)


def test_placer_options_a_block_has_no_use_for_are_named(tmp_path):
    from kicad_mcp.authoring.project_builder import build_project

    prefs = {"density": "spaced", "silk_room": True, "group_by": "function"}
    raw = spec(placement={}, placement_prefs={**prefs, "reseat_decouplers": True})
    raw["board"]["backside_decouplers"] = True
    got, _ = _tool(raw, tmp_path, refine=True)
    (said,) = [w for w in got["warnings"] if "placer options" in w]
    for name in ("refine", *prefs, "reseat_decouplers", "backside_decouplers"):
        assert name in said
    got = build_project(spec(placement={}), tmp_path, project_name="c", schematic=False)
    assert not [w for w in got["warnings"] if "density" in w or "placer options" in w]


@pytest.mark.parametrize(
    "raw, said",
    [
        ({"fixed": {"J1": {"at_mm": [5, 18], "rotation": 90}}}, "fixed.J1: unknown key 'rotation'"),
        ({"near": [{"a": "C1", "b": "U1", "max_mm": 2, "min_mm": 1}]}, "unknown key 'min_mm'"),
        ({"keepouts": [{"rect_mm": [0, 0, 5, 5], "layers": ["F.Cu"]}]}, "unknown key 'layers'"),
        ({"regions": [{"refs": "U1", "rect_mm": [0, 0, 5, 5]}]}, "refs must be a list"),
        ({"fixed": {"J1": {"at_mm": 5}}}, "at_mm must be 2 numbers"),
        ({"apart": [{"a": "C1", "b": "U1", "min_mm": "3"}]}, "min_mm must be a number"),
        ({"fixed": [{"ref": "J1", "at_mm": [1, 2]}]}, "fixed must be an object"),
        ({"near": {"a": "C1"}}, "near must be a list"),
        ({"keepouts": [{"rect_mm": None}]}, "not a rectangle"),
        ({"near": [{"a": 5, "b": "U1", "max_mm": 2}]}, "a must be a part or a pad"),
        ({"apart": [{"a": "U1", "b": None, "min_mm": 2}]}, "b must be a part or a pad"),
        ({"group": [{"refs": []}]}, "refs must be a list of part names"),
        ({"group": [{"refs": [["R1"]]}]}, "refs must be a list of part names"),
        ({"variant": "1"}, "variant must be a whole number"),
    ],
)
def test_a_row_that_says_something_else_is_refused(raw, said):
    with pytest.raises(BriefError) as error:
        Brief.from_dict(raw)
    assert said in str(error.value)


def test_a_row_may_carry_a_reason_and_a_note():
    row = {"rect_mm": [0, 0, 5, 5], "why": "antenna", "_note": "from the module's datasheet"}
    assert Brief.from_dict({"keepouts": [row]}).keepouts[0]["why"] == "antenna"


@pytest.mark.parametrize("how", ["listed", "role"])
def test_an_edge_connector_named_the_old_way_goes_to_its_edge(how):
    """R2 is no connector by its name, so nothing but the spec sends it to the edge."""
    from silkrein.layout.authoring.pcb.board_placer import place_board
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec

    raw = spec(placement={})
    if how == "listed":
        raw["placement_prefs"] = {"edge_connectors": ["R2"]}
    else:
        raw["parts"][3]["role"] = "edge_connector"
    rows = place_board(parse_spec(raw)).report["constraints"]
    assert rows == [{"constraint": "edge: R2 left", "met": True, "broken_by_mm": 0.0}]


def test_a_part_of_two_units_is_one_body(tmp_path):
    raw = spec(placement={})
    raw["parts"][0]["unit"] = 1
    raw["parts"].insert(1, {**raw["parts"][0], "unit": 2})
    got, parts = _tool(raw, tmp_path)
    assert got["ok"] and got["legality"]["legal"]
    assert sorted(parts) == ["C1", "J1", "R1", "R2", "U1"]


def test_names_that_look_alike_are_told_apart():
    assert is_ground("GNDPWR") and is_ground("/A/AGND") and not is_ground("/SIGNAL")
    assert rail_name("+3V3") and rail_name("VBUS") and rail_name("VDD_IO") and not rail_name("CC1")
    # SW1 on a push button is not a switch node; an inductor's net is
    parts = [
        chip("U1", ["SW1", "PH", "FB", "GND"], footprint="SOT"),
        two_pad("SW1", "SW1", "GND"),
        two_pad("L1", "PH", "+5V"),
        two_pad("D1", "GND", "PH"),
    ]
    assert switch_nodes(Netlist(Problem(parts, [(0, 0), (9, 0), (9, 9), (0, 9)]))) == ["PH"]
    assert set(EDGES) == {"left", "right", "top", "bottom"}


def test_the_loop_raises_the_nets_that_failed_and_keeps_the_best(board):
    seen = []

    def judge(sol, name):
        seen.append((name, sol))
        ends = [sol.positions[r] for r in ("U1", "U2")]
        apart = round(math.dist(*ends), 2)
        return Verdict((1, 0, apart), ("A", "B"))

    best, log = place_and_route(board, None, judge, variants=2, rounds=2, moves=MOVES)
    assert [n for n, _ in seen] == ["variant 0", "variant 1", "round 1", "round 2"]
    assert min(row["score"] for row in log) == [row["score"] for row in log if row["kept"]][-1]
    assert best.legal
    again = place_and_route(board, None, judge, variants=2, rounds=2, moves=MOVES)
    assert again[0].positions == best.positions and again[1] == log


def test_the_loop_stops_at_the_first_clean_board(board):
    _, log = place_and_route(board, None, lambda sol, name: Verdict((0, 0, 9)), moves=MOVES)
    assert [row["try"] for row in log] == ["variant 0"]


def _square(ref, half, at):
    pads = [Pad("1", "A", 0, 0, half, half, False)]
    return Part(ref, "0603", pads, (-half, -half, half, half), at, 0.0)


def test_the_last_resort_finds_the_one_gap_and_never_leaves_the_board():
    outline = [(0, 0), (40, 0), (40, 10), (0, 10)]
    walls = [_square("U1", 5, (5, 5)), _square("U2", 5, (15, 5)), _square("U3", 5, (35, 5))]
    hold = [p.ref for p in walls]
    state = State(Problem([*walls, _square("C1", 1, (5, 5))], outline), Brief(), hold=hold)
    spots = state.gaps(state.index["C1"])
    assert spots
    assert all(21 <= x <= 29 and 1 <= y <= 9 for x, y, _ in spots)
    # no gap at all: the part stays on the board, and the result says that it overlaps
    full = Problem([*walls, _square("U4", 5, (25, 5)), _square("C1", 1, (5, 5))], outline)
    made = solve(full, hold=[*hold, "U4"], moves=200)
    x, y = made.positions["C1"]
    assert 0 <= x <= 40
    assert 0 <= y <= 10
    assert not made.legal


def test_a_printed_antenna_takes_the_room_of_its_drawn_copper(tmp_path):
    board = tmp_path / "ant.kicad_pcb"
    board.write_text("""(kicad_pcb (version 20241229) (generator "t")
      (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user)) (net 0 "") (net 1 "RF")
      (gr_rect (start 0 0) (end 30 20) (layer "Edge.Cuts"))
      (footprint "ANT" (layer "F.Cu") (at 10 10) (property "Reference" "AE1")
        (fp_poly (pts (xy 0 0) (xy 8 0) (xy 8 -3) (xy 0 -3)) (layer "F.Cu"))
        (pad "1" smd rect (at 0 0) (size 0.5 0.5) (layers "F.Cu") (net 1 "RF"))))""")
    x0, y0, x1, y1 = problem_from_board(str(board)).by_ref["AE1"].box
    assert x0 <= 0
    assert y0 <= -3
    assert x1 >= 8
    assert y1 >= 0


def timer(cap, **more):
    """A 555 with its reset tied to the supply, as most are, and one capacitor."""
    parts = [
        {"ref": "U1", "value": "NE555", "footprint": "SOIC-8", "symbol": "Timer:NE555D"},
        {"ref": "R1", "value": "10k", "footprint": "0603", "symbol": "Device:R"},
        {"ref": "C1", "value": "100nF", "footprint": "0603", "symbol": "Device:C", **cap},
    ]
    nets = [
        {"name": "+5V", "nodes": [["U1", "4"], ["U1", "8"], ["C1", "1"], ["R1", "1"]]},
        {"name": "GND", "nodes": [["U1", "1"], ["C1", "2"]]},
        {"name": "OUT", "nodes": [["U1", "3"], ["R1", "2"]]},
    ]
    return {"parts": parts, "nets": nets, "board": {"size_mm": [40, 30]}, "placement": more}


def built(raw, tmp_path):
    from silkrein.layout.authoring.pcb.placement_board import read_placed_board

    from kicad_mcp.authoring.project_builder import build_project

    got = build_project(raw, tmp_path, project_name="b", schematic=False)
    assert got["ok"], got.get("reason")
    return got, read_placed_board(got["files"]["pcb"]).parts


def test_a_capacitor_declared_for_a_chip_goes_to_its_supply_pin_not_its_reset(tmp_path):
    got, parts = built(timer({"decouples": "U1"}), tmp_path)
    pins = {p.num: p.at for p in parts["U1"].pads}
    hot = next(p.at for p in parts["C1"].pads if p.net == "+5V")
    assert math.dist(hot, pins["8"]) < 3 < math.dist(hot, pins["4"])
    assert got["placement"]["decouplers_snapped"] == ["C1"]
    assert got["placement"]["decoupler_distances"]["C1"]["to"] == "U1.8"


def test_a_capacitor_far_from_its_pin_is_a_warning_here_too(tmp_path):
    far = {"fixed": {"U1": {"at_mm": [6, 6]}, "C1": {"at_mm": [35, 25]}}}
    got, _ = built(timer({"decouples": "U1.8"}, **far), tmp_path)
    assert got["placement"]["decouplers_far"]["C1"]["distance_mm"] > 25
    assert any("decouplers_far" in w for w in got["warnings"])


def test_a_capacitor_that_shares_only_ground_with_its_chip_is_a_warning_here_too(tmp_path):
    raw = timer({"decouples": "U1"})
    raw["nets"][0]["nodes"].remove(["C1", "1"])
    raw["nets"].append({"name": "+3V3", "nodes": [["C1", "1"]]})
    got, _ = built(raw, tmp_path)
    assert got["placement"]["decouples_unresolved"] == {"C1": "U1"}
    assert any("decouples_unresolved" in w for w in got["warnings"])


def test_a_declared_capacitor_between_two_signals_goes_to_its_pin(board):
    """A bootstrap capacitor: neither end is a supply or ground."""
    parts = [*board.parts, two_pad("C9", "D", "E", "100n")]
    board = Problem(parts, board.outline, poured=board.poured)
    link = next(ln for ln in all_links(Netlist(board), {"C9": "U1.5"}) if ln.a[0] == "C9")
    assert link.b == ("U1", 4) and link.a == ("C9", 0)
    sol = solve(board, {}, declared={"C9": "U1.5"}, moves=MOVES)
    assert next(r for r in sol.report["links"] if r["part"] == "C9")["mm"] < 5


MOUTHS = [
    # the footprint's own frame: where its mouth is
    ("Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12", (0, 1)),
    ("Connector_JST:JST_PH_S2B-PH-K_1x02_P2.00mm_Horizontal", (0, 1)),
    ("Connector_BarrelJack:BarrelJack_Horizontal", (-1, 0)),
]


@pytest.mark.parametrize("edge, out", [("left", (-1, 0)), ("bottom", (0, 1)), ("top", (0, -1))])
@pytest.mark.parametrize("footprint, mouth", MOUTHS)
def test_a_connector_faces_off_the_board_even_when_it_is_deeper_than_wide(
    tmp_path, footprint, mouth, edge, out
):
    raw = timer({}, edges={"J1": edge})
    raw["parts"].append({"ref": "J1", "value": "IN", "footprint": footprint})
    raw["nets"][0]["nodes"].append(["J1", "A4" if "USB" in footprint else "1"])
    _, parts = built(raw, tmp_path)
    turn = math.radians(parts["J1"].rot)
    # KiCad turns counter-clockwise on a y-down page
    x = mouth[0] * math.cos(turn) + mouth[1] * math.sin(turn)
    y = -mouth[0] * math.sin(turn) + mouth[1] * math.cos(turn)
    assert (round(x), round(y)) == out


def test_the_room_for_a_name_does_not_give_a_header_a_mating_side():
    from silkrein.layout.authoring.pcb.floorplan.from_circuit import problem_from_circuit
    from silkrein.layout.authoring.pcb.floorplan.problem import edge_turns
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec

    raw = spec(placement={})
    raw["parts"][-1]["footprint"] = "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"
    part = problem_from_circuit(parse_spec(raw)).by_ref["J1"]
    turns = edge_turns(part)
    assert {turns["top"], turns["bottom"]} <= {90.0, 270.0} and turns["left"] in (0.0, 180.0)


# ── a header stands either way round ──────────────────────────────────────


def fan(n=10):
    """A chip in the middle with a header for each of its two rows, wired pin by pin. A chip counts
    down one side and up the other, so one of the headers has to stand the other way round."""
    parts = [
        chip("U1", [f"N{i}" for i in range(2 * n)]),
        header("J1", [f"N{i}" for i in range(n)]),
        header("J2", [f"N{i}" for i in range(n, 2 * n)]),
    ]
    parts[0].box = parts[0].solids[0] = (-3.7, -6.5, 3.7, 6.5)
    return Problem(parts, [(0, 0), (50, 0), (50, 32), (0, 32)])


def test_a_header_is_turned_over_when_that_uncrosses_its_fan():
    got = solve(fan(), {"edges": {"J1": "left", "J2": "right"}}, moves=MOVES)
    assert got.legal
    assert got.report["edge_parts"] == {"J1": "left", "J2": "right"}
    assert (got.rotations["J1"] - got.rotations["J2"]) % 360 == 180
    assert got.report["crossings"] == 0


def test_a_connector_with_a_mouth_is_never_turned_over():
    from silkrein.layout.authoring.pcb.floorplan.from_circuit import problem_from_circuit
    from silkrein.layout.authoring.pcb.floorplan.problem import turns_over
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec

    raw = spec(placement={})
    header_1x4 = "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"
    for footprint, either in ((header_1x4, True), *((name, False) for name, _ in MOUTHS)):
        raw["parts"][-1]["footprint"] = footprint
        part = problem_from_circuit(parse_spec(raw, strict=False)).by_ref["J1"]
        assert turns_over(part) is either, footprint


@pytest.mark.parametrize(
    "footprint",
    [
        "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-2-5.08_1x02_P5.08mm_Horizontal",
        "TerminalBlock_Dinkle:TerminalBlock_Dinkle_DT-55-B01X-02_P10.00mm",
        "Button_Switch_THT:SW_Tactile_SPST_Angled_PTS645Vx39-2LFS",
        "Connector_BarrelJack:BarrelJack_CUI_PJ-036AH-SMT_Horizontal",
        "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Horizontal",
    ],
)
def test_what_has_a_front_is_never_turned_over(footprint):
    """A terminal's wires go in at one side, known (the first) or not (#1234)."""
    from silkrein.layout.authoring.pcb.floorplan.problem import turns_over

    part = replace(header("J1", ["A", "B"]), footprint=footprint)
    assert turns_over(replace(part, footprint="PinHeader"))
    assert not turns_over(part)


def test_the_headers_of_equal_channels_turn_over_together():
    from silkrein.layout.authoring.pcb.floorplan.solve import Annealer

    parts = []
    for n in range(3):
        nets = [f"{x}{n}" for x in "ABC"]
        parts += [header(f"J{n}", nets), two_pad(f"R{n}", nets[0], nets[1])]
    run = Annealer(Problem(parts, [(0, 0), (60, 0), (60, 40), (0, 40)]), Brief.from_dict({}))
    assert len(run.groups) == 1
    run._spread()
    group, seen = run.groups[0], set()
    for _ in range(400):
        run.s.try_move(run._move_group(group, 3.0))
        rows = [ch[0] for ch in group.channels]
        assert len({run.s.rot[i] for i in rows}) == 1
        assert all(run._where(i)[0] in EDGES and not run.s._off(i) for i in rows)
        seen.add(run.s.rot[rows[0]])
    assert len(seen) == 4


# ── room for a fine-pitched chip's tracks ─────────────────────────────────


def fine_pitched(pitch, n=14):
    """A chip with a row of ``n`` signals down its left side and its supply across from them."""
    span = (n - 1) * pitch / 2
    rows = [Pad(str(i + 1), f"N{i}", -3.4, i * pitch - span, 0.8, 0.2, False) for i in range(n)]
    rows += [Pad("V", "+3V3", 3.4, 0, 0.8, 0.2, False), Pad("G", "GND", 3.4, 1, 0.8, 0.2, False)]
    return Part("U1", "QFN", rows, (-4, -4, 4, 4), (0, 0), 0.0)


@pytest.mark.parametrize("pitch, deep", [(0.4, True), (0.65, True), (1.27, False)])
def test_only_pins_closer_than_vias_ask_for_escape_room(pitch, deep):
    from silkrein.layout.authoring.pcb.floorplan.cost import MAX_ESCAPE_MM, VIA_PITCH_MM, escape_mm

    part = fine_pitched(pitch)
    nl = Netlist(Problem([part], [(0, 0), (20, 0), (20, 20), (0, 20)]))
    want = min(MAX_ESCAPE_MM, 14 * (VIA_PITCH_MM - pitch) / 2) if deep else 0.0
    assert escape_mm(part, nl) == pytest.approx(want)


def test_a_switching_regulator_keeps_its_capacitors_close():
    from silkrein.layout.authoring.pcb.floorplan.cost import escape_mm

    part = fine_pitched(0.4)
    part.pads[0] = replace(part.pads[0], net="SW")
    coil = two_pad("L1", "SW", "+5V", "4u7")
    nl = Netlist(Problem([part, coil], [(0, 0), (20, 0), (20, 20), (0, 20)]))
    assert "SW" in switch_nodes(nl)
    assert escape_mm(part, nl) == 0.0


def test_a_capacitor_leaves_escape_room_on_a_board_that_has_it():
    """And none on a full one, where there is none to give."""

    def between(size):
        parts = [fine_pitched(0.4), two_pad("C1", "+3V3", "GND", "100n")]
        state = State(Problem(parts, [(0, 0), (size, 0), (size, size), (0, size)]), Brief())
        return state.room[0, 1], state.room_w[0, 1]

    assert between(30) == (2.0, 5.0)
    assert between(9)[0] < 0.5
