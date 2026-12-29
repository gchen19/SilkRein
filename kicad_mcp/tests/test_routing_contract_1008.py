"""#1008: what each routing tool promises, checked with the real routers.

A tool tested with a stubbed router, or with Freerouting alone, can break its promise in the
KiCadRoutingTools (KRT) finish that ``autoroute`` runs by default. So these call the MCP
tools themselves on ``buck_5v_2a``, a real 2-layer board, stripped of its tracks:

* copper past a hard keep-out is held back, or the keep-out is named in ``intent_ignored``;
* ``engine="krt"`` lays copper on the requested nets only. The default engine makes no such
  promise: Freerouting always routes the whole board, and there ``route_nets`` picks what the
  KRT finish diagnoses;
* each tool that routes returns a new board and leaves its input alone.

``test_every_routing_tool_has_a_live_test`` runs without a router, on every pull request. The
rest run in the ``routing-pr`` job of a pull request that touches routing, and nightly.
"""
from __future__ import annotations

import ast
import re
import shutil
from pathlib import Path

import pytest
from silkrein.core.analysis.pdn_parse import _parse_pcb
from silkrein.server.tools import routing
from silkrein.server.tools.placement import route_feedback
from silkrein.server.tools.route_explain import patch_route

from kicad_mcp.authoring.pcb_writer import build_pcb

from ._component_hole_board_896 import pin_board
from .conftest import requires_krt
from .util.product_tree import product_files

ROOT = Path(__file__).resolve().parents[2]
BUCK = ROOT / "evals/fixtures/planted_defects/buck_5v_2a/project/buck_5v.kicad_pcb"
BUDGET_S = 180.0

def routes_live(fn):
    """A test that needs Freerouting and KRT."""
    return pytest.mark.freerouting(requires_krt(fn))


@pytest.fixture
def board(tmp_path) -> Path:
    """The buck with its placement, rules and pours, and no tracks."""
    pcb = tmp_path / "buck.kicad_pcb"
    routing.strip_tracks_and_vias(str(BUCK), str(pcb))
    for suffix in (".kicad_pro", ".kicad_dru"):
        shutil.copy(BUCK.with_suffix(suffix), pcb.with_suffix(suffix))
    return pcb


def _copper(pcb: Path | str) -> dict[str, list]:
    """``{net: tracks and vias}`` of a board."""
    parsed = _parse_pcb(Path(pcb))
    out: dict[str, list] = {}
    for item in (*parsed["tracks"], *parsed["vias"]):
        out.setdefault(parsed["net_names"][item.net_id], []).append(item)
    return out


def _new_board(res: dict, source: Path, before: bytes) -> Path:
    """The board a tool returned: a new file, and the input as it was."""
    assert res["ok"] is True, res.get("reason") or res.get("error")
    out = Path(res["pcb_out"])
    assert out.is_file() and out != source
    assert source.read_bytes() == before, "the tool changed its input"
    return out


# --- hard walls -------------------------------------------------------------------------

#: The board is 40 x 40 mm. BOOT's two pads are at (22.7, 16.4) and (24.6, 16.6).
AWAY = (4.0, 4.0, 16.0, 6.0)            # a free strip that reaches neither pad
AROUND = (20.0, 14.0, 27.0, 19.0)       # one with room for the whole net


def _walls(free: tuple[float, float, float, float]) -> dict:
    """An intent with hard keep-outs on every layer, all over the board but ``free``."""
    x0, y0, x1, y1 = free
    boxes = {"left": (0, 0, x0, 40), "right": (x1, 0, 40, 40),
             "above": (x0, 0, x1, y0), "below": (x0, y1, x1, 40)}
    return {"keepouts": [
        {"name": n, "layer": "*", "hard": True, "polygon_mm": [[a, b], [c, b], [c, d], [a, d]]}
        for n, (a, b, c, d) in boxes.items()]}


def _crossed(pcb: Path, free: tuple[float, float, float, float]) -> set[str]:
    """The nets with copper outside ``free``. It is convex, so end points decide."""
    x0, y0, x1, y1 = free

    def inside(p) -> bool:
        return x0 <= p[0] <= x1 and y0 <= p[1] <= y1
    out = set()
    for net, items in _copper(pcb).items():
        for i in items:
            ends = (i.start, i.end) if hasattr(i, "start") else (i.at,)
            if not all(map(inside, ends)):
                out.add(net)
    return out


@routes_live
@pytest.mark.parametrize(("free", "routed"), [(AWAY, False), (AROUND, True)])
def test_freerouting_holds_a_hard_wall(board, tmp_path, free, routed):
    """The second case is the control: the same walls with a gap at the pads let BOOT through."""
    before = board.read_bytes()
    res = routing.route_with_intent(str(board), _walls(free), out_pcb=str(tmp_path / "r.kicad_pcb"),
                                    cooperative=False, timeout_s=BUDGET_S)
    out = _new_board(res, board, before)
    assert ("BOOT" in _copper(out)) is routed
    assert _crossed(out, free) == set()
    assert not [e for e in res["intent_ignored"] if e["field"].startswith("keepouts")]


@routes_live
@pytest.mark.parametrize("engine", ["freerouting", "krt"])
def test_copper_past_a_hard_wall_is_reported(board, tmp_path, engine):
    """KRT has no hard keep-out. Where it lays copper past one, alone or as the finish after
    Freerouting, the result says which walls it did not hold."""
    before = board.read_bytes()
    res = routing.route_with_intent(str(board), _walls(AWAY), engine=engine,
                                    out_pcb=str(tmp_path / "r.kicad_pcb"), timeout_s=BUDGET_S)
    out = _new_board(res, board, before)
    if engine == "freerouting":
        assert res["cooperative"]["stage"] != "krt_unavailable"
    # Freerouting holds the walls, so there it is the finish that must cross (#1105).
    assert _crossed(out, AWAY), (
        f"no copper past the walls with {engine}: this case no longer tests the report")
    ignored = {e["field"] for e in res["intent_ignored"] if e["target"] == "krt"}
    assert ignored >= {f"keepouts[{i}]" for i in range(4)}, res["intent_ignored"]


# --- the requested nets -----------------------------------------------------------------

@routes_live
@pytest.mark.parametrize("with_intent", [False, True])
def test_krt_routes_the_requested_nets_only(board, tmp_path, with_intent):
    before = board.read_bytes()
    kw = {"engine": "krt", "route_nets": ["BOOT"], "timeout_s": BUDGET_S,
          "out_pcb": str(tmp_path / "r.kicad_pcb")}
    res = (routing.route_with_intent(str(board), {}, **kw) if with_intent
           else routing.autoroute(str(board), **kw))
    assert set(_copper(_new_board(res, board, before))) == {"BOOT"}


# --- one real call of each other tool ---------------------------------------------------

@routes_live
def test_cooperative_route_closes_the_board(board, tmp_path):
    before = board.read_bytes()
    res = routing.cooperative_route(str(board), out_pcb=str(tmp_path / "r.kicad_pcb"),
                                    timeout_s=BUDGET_S)
    _new_board(res, board, before)
    assert res["unconnected_after"] == 0 and res["drc_errors_added_by_type"] == {}


@routes_live
def test_patch_route_routes_again_without_the_walls(board, tmp_path):
    first = routing.route_with_intent(str(board), _walls(AWAY), cooperative=False,
                                      out_pcb=str(tmp_path / "r.kicad_pcb"), timeout_s=BUDGET_S)
    before = board.read_bytes()
    res = patch_route(first["pcb_out"], {"keepouts": dict.fromkeys(
        ("left", "right", "above", "below"))})
    assert res["ok"] is True and res["better"] is True, res
    assert res["open"] < first["unconnected_after"]
    assert board.read_bytes() == before


@routes_live
def test_route_planes_pours_the_net(board, tmp_path):
    before = board.read_bytes()
    res = routing.route_planes(str(board), nets=["GND"], plane_layers=["B.Cu"],
                               out_pcb=str(tmp_path / "r.kicad_pcb"), timeout_s=BUDGET_S)
    out = _new_board(res, board, before)
    assert set(_copper(out)) <= {"GND"}
    assert _parse_pcb(out)["zones"]


@routes_live
@pytest.mark.parametrize("tool", ["repair_planes", "stitch_planes"])
def test_a_plane_pass_leaves_the_signals_alone(tmp_path, tool):
    """On the routed buck: only GND, the poured net, may gain copper."""
    pcb = tmp_path / "buck.kicad_pcb"
    for suffix in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):
        shutil.copy(BUCK.with_suffix(suffix), pcb.with_suffix(suffix))
    before, out_pcb = pcb.read_bytes(), str(tmp_path / "r.kicad_pcb")
    res = (routing.repair_planes(str(pcb), out_pcb=out_pcb, timeout_s=BUDGET_S)
           if tool == "repair_planes"
           else routing.stitch_planes(str(pcb), out_pcb=out_pcb, timeout_s=BUDGET_S))
    was, now = _copper(pcb), _copper(_new_board(res, pcb, before))
    assert {n: len(c) for n, c in now.items() if n != "GND"} == {
        n: len(c) for n, c in was.items() if n != "GND"}


@routes_live
def test_fanout_escapes_a_ball_field(tmp_path):
    pcb = pin_board(tmp_path / "b.kicad_pcb", "jlcpcb_4layer")
    before = pcb.read_bytes()
    res = routing.fanout(str(pcb), out_pcb=str(tmp_path / "f" / "b.kicad_pcb"),
                         fab_profile="jlcpcb_4layer", timeout_s=BUDGET_S)
    assert _copper(_new_board(res, pcb, before))
    assert res["drc_errors_added_by_type"] == {}


def _two_nets(tmp_path: Path, a: str, b: str) -> Path:
    """A board with two nets, each between two resistors."""
    pcb = tmp_path / "two.kicad_pcb"
    parts = [{"ref": f"R{i}", "value": "1k", "footprint": "0603"} for i in range(1, 5)]
    nets = [{"name": a, "nodes": [["R1", "1"], ["R3", "1"]]},
            {"name": b, "nodes": [["R2", "1"], ["R4", "1"]]}]
    assert build_pcb({"parts": parts, "nets": nets}, pcb, place_board=True)["ok"]
    return pcb


@routes_live
def test_route_diff_pairs_routes_the_pair(tmp_path):
    pcb = _two_nets(tmp_path, "D_P", "D_N")
    before = pcb.read_bytes()
    res = routing.route_diff_pairs(str(pcb), nets=["D_*"], timeout_s=BUDGET_S,
                                   out_pcb=str(tmp_path / "r.kicad_pcb"))
    assert set(_copper(_new_board(res, pcb, before))) == {"D_P", "D_N"}
    assert res["diff_pairs"]["failed"] == []


@routes_live
def test_route_length_matched_matches_the_group(tmp_path):
    """0.2 mm, as in ``test_route_length_matched_live``: at the default width no meander fits."""
    pcb = _two_nets(tmp_path, "DQ0", "DQ1")
    before = pcb.read_bytes()
    res = routing.route_length_matched(
        str(pcb), nets=["DQ*"], length_match_groups=[["DQ0", "DQ1"]], track_width_mm=0.2,
        length_match_tolerance_mm=0.2, out_pcb=str(tmp_path / "r.kicad_pcb"), timeout_s=BUDGET_S)
    assert set(_copper(_new_board(res, pcb, before))) == {"DQ0", "DQ1"}
    [group] = res["match_report"]["groups"]
    assert group["matched"] is True, group


@routes_live
def test_route_through_waypoints_steers_the_named_net_only(tmp_path):
    from .test_waypoint_scope_3259 import WP, _board
    pcb = _board(tmp_path, gnd_routed=True)
    before, was = pcb.read_bytes(), _copper(pcb)
    res = routing.route_through_waypoints(
        str(pcb), [{"net": "SIG", "x": WP[0], "y": WP[1]}],
        out_pcb=str(tmp_path / "r.kicad_pcb"), timeout_s=BUDGET_S)
    now = _copper(_new_board(res, pcb, before))
    assert "SIG" not in was and now["SIG"] and len(now["GND"]) == len(was["GND"])
    assert res["other_nets_touched"] == {} and res["waypoints"][0]["steered"], res["waypoints"]


@routes_live
def test_route_feedback_probes_a_real_board(tmp_path):
    from .test_route_feedback_dead_probe_1584 import _boxed_spec
    spec, pcb = _boxed_spec(), tmp_path / "p.kicad_pcb"
    assert build_pcb(spec, pcb)["ok"]
    before = pcb.read_bytes()
    res = route_feedback(str(pcb), spec, out_pcb=str(tmp_path / "r.kicad_pcb"),
                         max_probes=2, time_budget_s=60.0)
    assert "error" not in res and res["before"], res
    assert pcb.read_bytes() == before


# --- no tool without a live test --------------------------------------------------------

#: Tools under ``@records.routes`` that change copper without a router, so there is no real
#: one to run them with. Their own tests call them in the default lane.
NO_ROUTER = {"strip_tracks_and_vias", "delete_tracks", "add_teardrops"}


_LIVE_MARK = re.compile(r"\b(mark\.(freerouting|krt)|requires_krt|routes_live)\b")


def _is_mark(node: ast.AST) -> bool:
    return bool(_LIVE_MARK.search(ast.unparse(node)))


_SERVER = re.compile(r"(silkrein\.server|kicad_mcp)\.tools(\.|$)")


def _server_names(tree: ast.AST) -> set[str]:
    """What a test file calls the server's tool modules, and the tools it imports from them.
    The library has functions of the same names, and a call of one is not a call of the tool."""
    return {a.asname or a.name for n in ast.walk(tree)
            if isinstance(n, ast.ImportFrom) and _SERVER.match(n.module or "") for a in n.names}


def _calls(node: ast.AST, server: set[str]) -> set[str]:
    """The server tools called in ``node``: ``routing.fanout(...)`` or ``patch_route(...)``."""
    called = [c.func for c in ast.walk(node) if isinstance(c, ast.Call)]
    return ({f.attr for f in called if isinstance(f, ast.Attribute)
             and isinstance(f.value, ast.Name) and f.value.id in server}
            | {f.id for f in called if isinstance(f, ast.Name) and f.id in server})


def routing_tools() -> set[str]:
    """The tools that hand back a routed board: those under ``@records.routes``."""
    return {fn.name for path in product_files("tools").values()
            for fn in ast.parse(path.read_text(encoding="utf-8")).body
            if isinstance(fn, ast.FunctionDef)
            and any("records.routes" in ast.unparse(d) for d in fn.decorator_list)}


def called_live(tools: set[str]) -> set[str]:
    """Those of ``tools`` that a test with a routing-lane mark calls by name."""
    found: set[str] = set()
    for path in Path(__file__).parent.glob("test_*.py"):
        text = path.read_text(encoding="utf-8")
        if not any(f"{t}(" in text for t in tools - found):
            continue
        tree = ast.parse(text)
        body, server = tree.body, _server_names(tree)
        whole_file = any(isinstance(n, ast.Assign) and "pytestmark" in ast.unparse(n.targets[0])
                         and _is_mark(n.value) for n in body)
        for fn in body:
            if (isinstance(fn, ast.FunctionDef) and fn.name.startswith("test_")
                    and (whole_file or any(map(_is_mark, fn.decorator_list)))):
                found |= tools & _calls(fn, server)
    return found


@pytest.mark.parametrize(("source", "found"), [
    ("from silkrein.server.tools import routing\nrouting.fanout()", {"fanout"}),
    ("from kicad_mcp.tools import routing as rt\nrt.fanout()", {"fanout"}),
    ("from silkrein.server.tools.routing import fanout\nfanout()", {"fanout"}),
    ("from kicad_mcp.autorouter import fanout as fo\nfo.fanout()", set()),
    ("from kicad_mcp.autorouter.fanout import fanout\nfanout()", set()),
])
def test_a_library_call_is_not_a_call_of_the_tool(source, found):
    tree = ast.parse(source)
    assert _calls(tree, _server_names(tree)) == found


def test_every_routing_tool_has_a_live_test():
    tools = routing_tools()
    assert {"autoroute", "route_with_intent", "route_feedback"} <= tools
    assert tools >= NO_ROUTER, f"no longer routing tools: {sorted(NO_ROUTER - tools)}"
    missing = tools - NO_ROUTER - called_live(tools)
    assert not missing, (
        f"{sorted(missing)}: no test calls it with a real router. Add one here, with "
        "@routes_live, that checks what the tool promises")
