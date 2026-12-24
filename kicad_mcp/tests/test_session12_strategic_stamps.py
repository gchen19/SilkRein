"""Phase 17 session 12 — FR-closure strategic stamps (route-free units).

The session's measured story (design/phase17_freerouting_closure_plan_2026-06-10.md):

* the BULK of the routed capstones' "Freerouting refusal set" was the
  ``stamp_fixed_wiring`` silent no-op (regression-tested in
  ``test_hot_loop_fixed_wiring.py::test_stamp_fixed_wiring_name_only_net_form``);
* ``pin_escape_stubs`` (the build flag) stamps clean but measured NEGATIVE for
  refusal-closure — it ships default-off with the warning in its docstring;
* ``generate_island_spines`` joins an island pour's pads with DRC-vetted
  same-net legs (the fill-fragmentation antidote), dropping any leg a recipe
  keep-out bars.

These tests pin the route-free contracts; the routed counts live in the
floored capstones.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe, generate_island_spines, library_recipe,
)
from kicad_mcp.cli import KiCadCli
from tests.conftest import seeded_footprints

sys.path.insert(0, str(Path(__file__).parent))
import test_sw_inner_layer as tps61235     # noqa: E402
import test_tps25810_genuine as tps25810   # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("RWL0009A", "RVC0020A"):
        yield


def _locked_segments(pcb_text: str) -> int:
    """Locked ``(segment …)`` items — what a pin-escape stub is. SR-1902: the
    recipe's ``gnd_stitch`` now also lands on this single-GND-pour board as
    locked return VIAS by default, so "every locked item" no longer means
    "every stub"; count the stubs' own item type."""
    return sum("(locked yes)" in blk.split("\n\t(", 1)[0]
               for blk in pcb_text.split("\n\t(segment")[1:])


def test_pin_escape_stubs_flag_stamps_and_reports(tmp_path):
    tps25810._register()
    res = build_project(tps25810._spec(), tmp_path / "p", project_name="t",
                        place_board=True, layout_recipes=["tps25810"],
                        extra_lib_symbols=tps25810.LIB_SYMBOLS,
                        pin_escape_stubs=True)
    n = res["layout_recipes"]["pin_escape_stubs_stamped"]
    assert n >= 1
    text = Path(res["files"]["pcb"]).read_text()
    assert _locked_segments(text) == n              # one locked segment per stub


def test_pin_escape_stubs_default_off(tmp_path):
    tps25810._register()
    res = build_project(tps25810._spec(), tmp_path / "p", project_name="t",
                        place_board=True, layout_recipes=["tps25810"],
                        extra_lib_symbols=tps25810.LIB_SYMBOLS)
    assert "pin_escape_stubs_stamped" not in res["layout_recipes"]
    text = Path(res["files"]["pcb"]).read_text()
    assert _locked_segments(text) == 0
    # SR-1902: what IS locked on the default board is the recipe's gnd_stitch,
    # laid as one return via per companion (C1, C2, C3) — and nothing else.
    assert text.count("(locked yes)") == res["layout_recipes"]["return_vias_stamped"] == 3


def test_pin_escape_stubs_default_off_with_no_return_vias(tmp_path):
    """The pre-SR-1902 statement, still true with ``return_vias=False``: a board
    that asked for no stubs carries no locked copper at all."""
    tps25810._register()
    res = build_project(tps25810._spec(), tmp_path / "p", project_name="t",
                        place_board=True, layout_recipes=["tps25810"],
                        extra_lib_symbols=tps25810.LIB_SYMBOLS, return_vias=False)
    assert "(locked yes)" not in Path(res["files"]["pcb"]).read_text()


def test_island_spines_chain_the_vout_island(tmp_path):
    """The t6 VOUT F.Cu island: foreign pads pinch the fill into fragments and
    Freerouting never routes plane nets. The spine chains the net's pads with
    straight same-net legs — each leg terminating at two pads of the net (the
    fixed-copper rule) — and the DRC oracle drops the leg the ``ko_L1_VOUT``
    keep-out bars (the measured boundary: a keep-out-guarded pinch persists)."""
    tps61235._register()
    spec = tps61235._spec()
    circ = parse_spec(spec, strict=True)
    bound = bind_recipe(circ, library_recipe("tps61235"))[0]
    res = build_project(spec, tmp_path / "p", project_name="t", place_board=True,
                        layout_recipes=["tps61235"],
                        extra_lib_symbols=tps61235.LIB_SYMBOLS)
    pcb = Path(res["files"]["pcb"])
    cli = KiCadCli()
    spines = generate_island_spines(bound, circ, pcb, cli=cli)
    assert spines, "no spine legs survived on the VOUT island"
    assert {w.net for w in spines} == {"VOUT"}
    # every surviving leg terminates at two VOUT pads
    from kicad_mcp import sexpr
    from kicad_mcp.analysis.pdn import _parse_pads
    pads = _parse_pads(sexpr.load(pcb))
    vout_pads = []
    for n in circ.nets:
        if n.name == "VOUT":
            vout_pads = [pads[(r, str(p))].world_at for (r, p) in n.nodes
                         if (r, str(p)) in pads]
    def _on_pad(pt):
        return any(abs(pt[0] - x) < 0.2 and abs(pt[1] - y) < 0.2
                   for (x, y) in vout_pads)
    for w in spines:
        assert _on_pad(w.points[0]) and _on_pad(w.points[-1]), w.points


def test_island_spines_noop_without_island_pours(tmp_path):
    """tps25810's only pour is a board-wide B.Cu GND plane — no island, no
    spine (a plane doesn't fragment the island way)."""
    tps25810._register()
    circ = parse_spec(tps25810._spec(), strict=True)
    bound = bind_recipe(circ, library_recipe("tps25810"))[0]
    res = build_project(tps25810._spec(), tmp_path / "p", project_name="t",
                        place_board=True, layout_recipes=["tps25810"],
                        extra_lib_symbols=tps25810.LIB_SYMBOLS)
    assert generate_island_spines(bound, circ, Path(res["files"]["pcb"]),
                                  cli=KiCadCli()) == []
