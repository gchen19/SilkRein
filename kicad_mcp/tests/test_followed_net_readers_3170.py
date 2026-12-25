"""SR-3170 — tools that take the spec AND the built board find a net SR-2943 renamed.

Since SR-2943 a spec net with a KiCad auto-name (``Net-(U1-Pad2)``) can carry KiCad's
own name on the emitted board (``Net-(U1-SW)``); ``build_project`` names each one in
``netlist_partition.auto_names_followed``. A reader that looked the net up on the
board by the spec's name missed it: the route grade called it unrouted, the
strategic-copper grade found no copper, the pour grade found no island, the
route-feedback loop found no parts to move. They now go through
``board_net_names.followed_names`` — the build result's list when the caller has
it, else the same map read back off the board — and a caller-supplied net list
that names a net the board does not have says so by name.

The followed board is made the way the build makes it: the build's own rename
(``board_schematic_sync._apply_whole_net_moves``, which ``auto_net_follow`` runs)
applied to a board built from the spec's names. The oracle is the grade of the
same board with no rename — a followed net is the same copper under another name.
"""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest
from silkrein.layout.authoring.pcb import auto_net_follow as anf
from silkrein.layout.authoring.pcb import board_net_names as bnn
from silkrein.layout.authoring.pcb.board_schematic_sync import _apply_whole_net_moves

from kicad_mcp.authoring.pcb_writer import parse_spec
from tests.conftest import seeded_footprints

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")

# spec name (an auto-name, as a spec imported from KiCad carries) -> KiCad's name
# for the same pins on the emitted board.
SW = ("Net-(U1-Pad2)", "Net-(U1-SW)")
VOUT = ("Net-(U1-Pad9)", "Net-(U1-VOUT)")
CC = ("Net-(R1-Pad1)", "Net-(R1-Pin_1)")


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("RWL0009A"):
        yield


def _renamed(spec: dict, pairs, plain=("SW", "VOUT", "CC")) -> dict:
    """``spec`` with each plain net name in ``plain`` swapped for its spec auto-name."""
    names = dict(zip(plain, (p[0] for p in pairs), strict=False))
    out = copy.deepcopy(spec)
    for net in out["nets"]:
        net["name"] = names.get(net["name"], net["name"])
    return out


def _follow(src: Path, dst: Path, pairs, plain=("SW", "VOUT", "CC")) -> Path:
    """Copy ``src`` (+ its project file) to ``dst`` with the plain names renamed to
    the board names, by the build's own rename."""
    moves = dict(zip(plain, (p[1] for p in pairs), strict=False))
    dst.write_text(_apply_whole_net_moves(src.read_text(), moves))
    for ext in (".kicad_pro", ".kicad_dru"):
        side = src.with_suffix(ext)
        if side.exists():
            dst.with_suffix(ext).write_text(side.read_text())
    return dst


# --- the map -------------------------------------------------------------------------


def _two_pin_board(tmp_path, names: dict) -> Path:
    """A minimal KiCad-10 board: R1 and R2, pad 1 of each on ``names[(ref, '1')]``."""
    fps = []
    for ref in ("R1", "R2"):
        pads = "".join(
            f'\t\t(pad "{p}" smd rect (at {i} 0) (size 1 1) (layers "F.Cu") '
            f'(net "{names.get((ref, p), "")}"))\n' for i, p in enumerate(("1", "2")))
        fps.append(f'\t(footprint "R"\n\t\t(property "Reference" "{ref}")\n{pads}\t)\n')
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb\n" + "".join(fps) + ")\n")
    return pcb


def _circuit(nets: dict):
    return {"nets": [{"name": n, "nodes": [list(x) for x in nodes]} for n, nodes in nets.items()]}


def test_the_map_reads_a_followed_net_off_the_board(tmp_path):
    pcb = _two_pin_board(tmp_path, {("R1", "1"): "Net-(R1-Pin_1)", ("R2", "1"): "Net-(R1-Pin_1)",
                                    ("R1", "2"): "VCC", ("R2", "2"): "VCC"})
    circ = _circuit({"Net-(R1-Pad1)": [("R1", "1"), ("R2", "1")],
                     "VCC": [("R1", "2"), ("R2", "2")]})
    assert bnn.followed_names(circ, pcb) == {"Net-(R1-Pad1)": "Net-(R1-Pin_1)"}
    # the build result's own list wins when the caller has it
    listed = [{"spec_net": "Net-(R1-Pad1)", "board_net": "X", "schematic_net": "X", "pads": 2}]
    assert bnn.followed_names(circ, pcb, followed=listed) == {"Net-(R1-Pad1)": "X"}


@pytest.mark.parametrize("why, pads, nets", [
    ("an author's name is never followed",
     {("R1", "1"): "Net-(R1-Pin_1)", ("R2", "1"): "Net-(R1-Pin_1)"},
     {"SENSE": [("R1", "1"), ("R2", "1")]}),
    ("a board name that is no auto-name is a rename, not a follow",
     {("R1", "1"): "SENSE", ("R2", "1"): "SENSE"},
     {"Net-(R1-Pad1)": [("R1", "1"), ("R2", "1")]}),
    ("a split is SR-1868's finding",
     {("R1", "1"): "Net-(R1-Pin_1)", ("R2", "1"): "Net-(R2-Pin_1)"},
     {"Net-(R1-Pad1)": [("R1", "1"), ("R2", "1")]}),
    ("a board name another spec net holds is that net",
     {("R1", "1"): "Net-(R2-Pad1)", ("R2", "1"): "Net-(R2-Pad1)"},
     {"Net-(R1-Pad1)": [("R1", "1"), ("R2", "1")], "Net-(R2-Pad1)": [("R1", "2")]}),
    ("a spec net still on the board under its own name needs no map",
     {("R1", "1"): "Net-(R1-Pad1)", ("R2", "1"): "Net-(R1-Pad1)"},
     {"Net-(R1-Pad1)": [("R1", "1"), ("R2", "1")]}),
])
def test_the_map_follows_nothing_else(tmp_path, why, pads, nets):
    assert bnn.followed_names(_circuit(nets), _two_pin_board(tmp_path, pads)) == {}, why


def test_absent_net_names_names_each_literal_the_board_lacks(tmp_path):
    pcb = _two_pin_board(tmp_path, {("R1", "1"): "VCC", ("R2", "1"): "GND"})
    assert bnn.absent_net_names(pcb, ["*", "!GND", "VCC", "Net-(R1-Pad1)", "!NOPE", "U*"]) \
        == ["Net-(R1-Pad1)", "NOPE"]


# --- the route grade (grade_route_layout) --------------------------------------------


def test_the_route_grade_finds_a_followed_aggressor_and_victim(tmp_path):
    """Before: SW and CC 'not routed', no clearance, continuity only for VOUT."""
    from kicad_mcp import server

    from .test_route_grader import _DATASET, _SPEC, _register_footprint
    _register_footprint()
    src = _DATASET / "recipe.routed.kicad_pcb"
    base = server.grade_route_layout(str(src), _SPEC, "tps61235")["grades"][0]
    pairs = (SW, VOUT, CC)
    pcb = _follow(src, tmp_path / "followed.kicad_pcb", pairs)
    got = server.grade_route_layout(str(pcb), _renamed(_SPEC, pairs), "tps61235")["grades"][0]

    spec_of = {"SW": SW[0], "VOUT": VOUT[0], "CC": CC[0]}
    assert [(spec_of.get(c["net"], c["net"]), c["coverage"]) for c in base["continuity"]] == \
        [(c["net"], c["coverage"]) for c in got["continuity"]]
    assert [(c["min_clearance_mm"], c["both_routed"]) for c in got["clearances"]] == \
        [(c["min_clearance_mm"], c["both_routed"]) for c in base["clearances"]]
    assert got["clearances"][0]["aggressor"] == SW[0] and got["clearances"][0]["victim"] == CC[0]
    assert got["summary"] == base["summary"]
    assert got["board_names"] == {SW[0]: SW[1], VOUT[0]: VOUT[1], CC[0]: CC[1]}
    assert got["absent_nets"] == []


def test_the_route_grade_names_a_spec_net_the_board_lacks(tmp_path):
    from kicad_mcp import server

    from .test_route_grader import _DATASET, _SPEC, _register_footprint
    _register_footprint()
    src = _DATASET / "recipe.routed.kicad_pcb"
    # CC renamed on the board to an author's name: no follow, so no map — and the
    # grade must say CC is absent rather than call it unrouted.
    pcb = tmp_path / "renamed.kicad_pcb"
    pcb.write_text(_apply_whole_net_moves(src.read_text(), {"CC": "ISET"}))
    got = server.grade_route_layout(str(pcb), _SPEC, "tps61235")["grades"][0]
    assert got["absent_nets"] == ["CC"]


# --- the pour grade (grade_layout_recipe) --------------------------------------------


@pytest.fixture(scope="module")
def _island_board(tmp_path_factory):
    from kicad_mcp.authoring import build_project

    from . import test_pour_island as tpi
    tpi._register()
    out = tmp_path_factory.mktemp("island")
    res = build_project(tpi._SPEC, out / "p", project_name="tps61235",
                        place_board=True, layout_recipes=["tps61235"],
                        sheet_layout="search")    # #366: a board with the spec's names
    return tpi._SPEC, Path(res["files"]["pcb"])


def test_the_pour_grade_finds_a_followed_island(_island_board, tmp_path):
    """Before: the VOUT island 'unreachable' with no spreading figure."""
    from kicad_mcp.authoring.recipes import bind_recipe, grade_pour_compliance, library_recipe

    from . import test_pour_island as tpi
    tpi._register()
    spec, src = _island_board
    circ = parse_spec(spec, strict=True)
    base = grade_pour_compliance(src, bind_recipe(circ, library_recipe("tps61235"))[0], circ)

    pairs = (SW, VOUT)
    pcb = _follow(src, tmp_path / "followed.kicad_pcb", pairs, plain=("SW", "VOUT"))
    rcirc = parse_spec(_renamed(spec, pairs, plain=("SW", "VOUT")), strict=True)
    got = grade_pour_compliance(pcb, bind_recipe(rcirc, library_recipe("tps61235"))[0], rcirc)

    spec_of = {"SW": SW[0], "VOUT": VOUT[0]}
    strip = ("net",)
    assert [spec_of.get(i.net, i.net) for i in base.islands] == [i.net for i in got.islands]
    for b, g in zip(base.islands, got.islands, strict=True):
        bd, gd = b.__dict__, g.__dict__
        assert {k: v for k, v in gd.items() if k not in strip} == \
            {k: v for k, v in bd.items() if k not in strip}, g.net
    assert got.beats_unconstrained == base.beats_unconstrained
    assert next(i for i in got.islands if i.net == VOUT[0]).reachable


def test_the_placement_grade_finds_a_followed_pour(_island_board, tmp_path):
    """``grade_layout_recipe``'s pour check (``grade_recipe_compliance``). Before:
    the VOUT island 'absent' on the followed board."""
    from kicad_mcp import server

    from . import test_pour_island as tpi
    tpi._register()
    spec, src = _island_board
    base = server.grade_layout_recipe(str(src), spec, "tps61235")["grades"][0]
    pairs = (SW, VOUT)
    pcb = _follow(src, tmp_path / "followed.kicad_pcb", pairs, plain=("SW", "VOUT"))
    got = server.grade_layout_recipe(str(pcb), _renamed(spec, pairs, plain=("SW", "VOUT")),
                                     "tps61235")["grades"][0]
    present, total = base["summary"]["pours_present"].split("/")
    assert present == total and int(total) > 0
    assert got["summary"]["pours_present"] == base["summary"]["pours_present"]
    assert got["summary"] == base["summary"]


# --- the strategic-copper grade ------------------------------------------------------


@pytest.fixture(scope="module")
def _strategic_board(tmp_path_factory):
    from . import test_strategic_copper_generalizes as tsc
    from . import test_sw_inner_layer as tps61235
    pcb, _res = tsc._build_strategic(tps61235, "tps61235", tmp_path_factory.mktemp("strat"))
    return tps61235, pcb


def test_the_strategic_grade_finds_followed_copper(_strategic_board, tmp_path):
    """Before: hot-loop traces 0 and the SW inner pour 'missing' — copper that is there."""
    from kicad_mcp.authoring.recipes import (
        bind_recipe,
        grade_strategic_completeness,
        library_recipe,
    )
    mod, src = _strategic_board
    mod._register()
    circ = parse_spec(mod._spec(), strict=True)
    kw = {"expected_layers": 4, "via_field_floor": 0}
    base = grade_strategic_completeness(
        src, bind_recipe(circ, library_recipe("tps61235"))[0], circ, **kw)
    assert base.complete, base.summary()

    pairs = (SW, VOUT)
    pcb = _follow(src, tmp_path / "followed.kicad_pcb", pairs, plain=("SW", "VOUT"))
    rcirc = parse_spec(_renamed(mod._spec(), pairs, plain=("SW", "VOUT")), strict=True)
    got = grade_strategic_completeness(
        pcb, bind_recipe(rcirc, library_recipe("tps61235"))[0], rcirc, **kw)
    assert got.complete, got.summary()
    assert got.hot_loop_traces == base.hot_loop_traces
    assert got.sw_drop_vias == base.sw_drop_vias
    assert got.sw_inner_pour_missing == []
    assert got.return_vias_per_cap == base.return_vias_per_cap


# --- route feedback ------------------------------------------------------------------


def test_route_feedback_perturbs_the_members_of_a_followed_net():
    """KRT names the net as the board does; the members are the spec's."""
    from silkrein.layout.authoring.pcb.route_feedback import offending_refs

    from .test_route_grader import _SPEC, _register_footprint
    _register_footprint()
    circ = parse_spec(_renamed(_SPEC, (SW, VOUT, CC)), strict=True)
    by_ref = {p.ref: p for p in circ.parts}
    diag = {"placement_bound": [CC[1]], "failed": [{"net": CC[1], "failed_pads": []}]}
    plain = offending_refs(diag, circ, by_ref)
    assert plain == [], "no map: the board's name matches no spec net"
    got = offending_refs(diag, circ, by_ref, board_names={CC[0]: CC[1]})
    assert set(got) == {"R1", "C5"}


# --- caller-supplied net lists -------------------------------------------------------


def test_dft_names_a_must_cover_net_the_board_lacks(tmp_path):
    from silkrein.layout.authoring.pcb.dft import dft_coverage

    from .test_route_grader import _DATASET
    src = _DATASET / "recipe.routed.kicad_pcb"
    pcb = _follow(src, tmp_path / "followed.kicad_pcb", (CC,), plain=("CC",))
    rep = dft_coverage(pcb, must_cover_nets=[CC[0], "VIN"])
    absent = [w for w in rep["warnings"] if w["rule"] == "must_cover_net_absent"]
    assert [w["net"] for w in absent] == [CC[0]]
    assert CC[0] in absent[0]["message"]


def test_autoroute_names_a_route_net_the_board_lacks(tmp_path, monkeypatch):
    from kicad_mcp.tools import routing

    from .test_route_grader import _DATASET
    src = _DATASET / "recipe.routed.kicad_pcb"
    pcb = _follow(src, tmp_path / "b.kicad_pcb", (CC,), plain=("CC",))
    monkeypatch.setattr(routing, "_autoroute", lambda *a, **k: {"ok": True, "pcb_out": str(pcb)})
    out = routing.autoroute(str(pcb), route_nets=["*", "!GND", CC[0]], allow_builtin_rules=True)
    assert out.get("route_nets_absent") == [CC[0]], out


# --- the project-file carry ----------------------------------------------------------


def test_a_followed_name_stored_escaped_in_the_project_file_is_carried(tmp_path):
    odd = 'Net-(J1-"A"\\Ω)'
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)\n")
    pro = pcb.with_suffix(".kicad_pro")
    for ascii_only in (True, False):
        pro.write_text(json.dumps({"net_settings": {"netclass_assignments": {odd: "HV"}}},
                                  ensure_ascii=ascii_only))
        anf.follow_in_sidecars(pcb, [{"spec_net": odd, "board_net": "Net-(J1-Pin_1)"}])
        assert json.loads(pro.read_text())["net_settings"]["netclass_assignments"] == \
            {"Net-(J1-Pin_1)": "HV"}, ascii_only


# --- a real followed net -------------------------------------------------------------


@needs_cli
def test_the_map_matches_what_the_build_followed(tmp_path, monkeypatch):
    from kicad_mcp.authoring.project_builder import build_project

    from .test_auto_named_net_unflagged_2943 import _flasher, _no_place_for
    spec = _flasher({"B1": "Net-(Q1-Pad2)"})
    _no_place_for(monkeypatch, "Net-(Q1-Pad2)")
    res = build_project(spec, str(tmp_path), project_name="f", place_board=True,
                        sheet_layout="search")    # #366: the flag pass is the search engine's
    followed = res["netlist_partition"]["auto_names_followed"]
    assert followed, "the fixture must follow a net"
    want = {f["spec_net"]: f["board_net"] for f in followed}
    assert bnn.followed_names(parse_spec(spec, strict=False), res["files"]["pcb"]) == want
    from silkrein.layout.authoring.pcb.dft import dft_coverage
    rep = dft_coverage(res["files"]["pcb"], must_cover_nets=list(want))
    assert [w["net"] for w in rep["warnings"] if w["rule"] == "must_cover_net_absent"] == \
        list(want)
