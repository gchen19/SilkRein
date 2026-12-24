"""#143 — a tool that reads a KiCad report says so when there was none.

``test_no_drc_report_143`` covers the routers and their judges. Here: the sign-off tools, the
copper generators that ask KiCad whether their copper is legal, and the tools that ship a delta.
"""
from __future__ import annotations

import re
import shutil
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from silkrein.core import covered_pads
from silkrein.core.drc import DetachedBoardError
from silkrein.fab import manufacturing
from silkrein.layout.authoring.pcb import board_schematic_sync, placement_portfolio
from silkrein.layout.authoring.recipes import (
    hot_loop_drc,
    hot_loop_inner_link,
    hot_loop_stubs,
    hot_loop_wiring,
)
from silkrein.route.autorouter import diff_pair, engines
from silkrein.route.autorouter.dsn_si import FixedVia
from silkrein.route.autorouter.route_verdict import stamp_clean_verdict
from silkrein.server import design_review
from silkrein.server.tools import core

from tests.util.product_tree import product_files

REPO = Path(__file__).resolve().parents[2]
LATE = SimpleNamespace(report=None, stdout="", returncode=124, artifacts=[], ok=False,
                       stderr="kicad-cli timed out after 600s: kicad-cli pcb drc x",
                       to_dict=lambda: {"ok": False, "report": None})


def _cli(*answers):
    """A kicad-cli that gives ``answers`` in turn, whatever is asked, then the last again."""
    left = list(answers)

    def ask(*_a, **_k):
        return left.pop(0) if len(left) > 1 else left[0]
    return SimpleNamespace(drc=ask, erc=ask, refill_zones=ask)


def _ok(**report):
    return SimpleNamespace(report={"violations": [], "unconnected_items": [], **report}, stderr="",
                           stdout="", returncode=0, parity_skipped=None)


# --- the sign-off tools ----------------------------------------------------------------------

def test_a_design_review_does_not_pass_what_was_not_checked(tmp_path):
    r = design_review.Review(sch=tmp_path / "x.kicad_sch", pcb=tmp_path / "x.kicad_pcb",
                             cli=_cli(LATE))
    for row in (design_review._erc(r), design_review._drc(r)):
        assert row["status"] == design_review.NOT_ASSESSED and "timed out" in row["reason"]


def test_verify_does_not_call_an_unread_schematic_clean(tmp_path, monkeypatch):
    sch = tmp_path / "x.kicad_sch"
    sch.write_text('(kicad_sch (version 20250114) (generator "t") (uuid "u") (paper "A4"))')
    monkeypatch.setattr(core, "_cli", _cli(LATE))
    monkeypatch.setattr(core.verify_summary, "bring_up", lambda *_a, **_k: {})
    monkeypatch.setattr(core.verify_summary, "legibility", lambda *_a, **_k: {})
    tool = getattr(core.verify, "fn", core.verify)
    got = tool(str(sch))["erc_completeness"]
    assert got["clean"] is False and got["trustworthy"] is False and got["errors"] is None
    assert "timed out" in got["reason"]


# --- copper that KiCad is asked about --------------------------------------------------------

def test_no_copper_is_laid_that_nobody_checked(tmp_path):
    from kicad_mcp.authoring import build_project, pcb_writer
    from kicad_mcp.authoring.recipes import bind_recipe, library_recipe
    from tests import test_hot_loop_escape as h
    from tests.conftest import seeded_footprints
    with seeded_footprints("RWL0009A"):
        h._register_footprint()
        pcb = Path(build_project(h._SPEC, tmp_path / "b", project_name="t", place_board=True,
                                 layout_recipes=["tps61235"], schematic=False)["files"]["pcb"])
        circuit = pcb_writer.parse_spec(h._SPEC, strict=True)
        bound = bind_recipe(circuit, library_recipe("tps61235"))[0]
        for make, none in ((hot_loop_wiring.generate_hot_loop_escape_wiring, ([], [])),
                           (hot_loop_stubs.generate_pin_escape_stubs, []),
                           (hot_loop_stubs.generate_island_spines, []),
                           (hot_loop_inner_link.generate_inner_links, ([], []))):
            assert make(bound, circuit, pcb, cli=_cli(LATE)) == none, make.__name__
        # the bare board was checked, the candidates were not
        assert hot_loop_inner_link.generate_inner_links(
            bound, circuit, pcb, cli=_cli(_ok(unconnected_items=[{}] * 9), LATE)) == ([], [])
        # a clean answer lays copper, so the empty results above are not empty by nature
        assert hot_loop_wiring.generate_hot_loop_escape_wiring(bound, circuit, pcb,
                                                               cli=_cli(_ok()))[0]
        assert hot_loop_stubs.generate_pin_escape_stubs(bound, circuit, pcb, cli=_cli(_ok()))
        via, declined = FixedVia(net="GND", at_mm=(1.0, 1.0)), []
        assert hot_loop_drc._drc_filter_return_vias(
            pcb, [via], _cli(LATE), via_size_mm=0.6, via_drill_mm=0.3, declined=declined) == []
        assert declined[0]["drc_types"] == ["no_drc_report"]


# --- placements, syncs, pairs, packages ------------------------------------------------------

def test_a_placement_nobody_checked_is_not_legal(tmp_path):
    pcb = tmp_path / "x.kicad_pcb"
    legal, why = placement_portfolio.legality(_cli(LATE), pcb, pcb, {})
    assert legal is False and why["added"] == {"no_drc_report": 1}
    assert placement_portfolio.legality(_cli(_ok()), pcb, pcb, {})[0] is True


def test_a_portfolio_without_a_baseline_says_so(tmp_path):
    src = REPO / "kicad_mcp/tests/fixtures/autoroute_2105/decap_ladder.kicad_pcb"
    pcb = Path(shutil.copy(src, tmp_path))
    got = placement_portfolio.build_portfolio(pcb, {}, None, cli=_cli(LATE))
    assert got.ok is False and "could not check" in got.reason


@pytest.mark.parametrize("answers,side", [((LATE,), "before"), ((_ok(), LATE), "after")])
def test_a_sync_whose_effect_was_not_measured_is_refused(tmp_path, monkeypatch, answers, side):
    import silkrein.core.cli as cli_mod
    monkeypatch.setattr(cli_mod, "KiCadCli", lambda: _cli(*answers))
    monkeypatch.setattr(board_schematic_sync, "_stage", lambda *_a: tmp_path / "b.kicad_pcb")
    with pytest.raises(board_schematic_sync.SyncRefused, match=f"{side} the sync"):
        board_schematic_sync._verify("a", "b", tmp_path / "b.kicad_pcb", tmp_path / "b.kicad_sch")


@pytest.mark.parametrize("lost", [0, 1])
def test_a_pair_route_gives_no_erc_delta_it_did_not_measure(tmp_path, lost):
    from tests import test_route_diff_pairs as h
    pcb = h._board(tmp_path)
    sch = tmp_path / "sch"
    sch.mkdir()
    (sch / "board.kicad_sch").write_text("(kicad_sch)")
    cli, asked = h._FakeCli(erc_counts=(1, 3)), []
    good = cli.erc

    def erc(*a, **k):
        asked.append(1)
        return LATE if len(asked) == lost + 1 else good(*a, **k)
    cli.erc = erc
    got = diff_pair.route_diff_pairs(pcb, backend=h._FakeBackend(), cli=cli,
                                     schematic_dir=str(sch))["erc_delta"]
    assert "timed out" in got["error"] and "net" not in got


def test_a_package_does_not_ship_the_last_ones_drc(tmp_path):
    (tmp_path / "drc.json").write_text("{}")

    def refused(*_a, **_k):
        raise DetachedBoardError(tmp_path / "x.kicad_pcb")
    pkg = manufacturing.FabPackage.__new__(manufacturing.FabPackage)
    pkg.errors, pkg.warnings, pkg.files = [], [], []
    manufacturing._export_drc_record(pkg, SimpleNamespace(drc=refused), tmp_path / "x.kicad_pcb",
                                     tmp_path / "x.kicad_sch", tmp_path, strict=False)
    assert not pkg.drc["checked"] and "report" not in pkg.drc
    assert not (tmp_path / "drc.json").exists()


def test_vias_nobody_checked_are_not_blamed_on_other_copper(tmp_path, monkeypatch):
    from silkrein.authoring.authoring.recipe_stamps import declined_via_warnings
    from silkrein.layout.authoring.recipes import thermal_own_net
    rec = {"net": "VIN", "at_mm": [1, 1], "reason": "drc"}
    lost, hit = declined_via_warnings({"return_vias_declined": [
        {**rec, "drc_types": ["no_drc_report"]}, {**rec, "drc_types": ["clearance"]}]})
    assert "return vias: 1 via(s)" in lost and "KiCad gave no DRC report" in lost
    assert "return vias: 1 via(s)" in hit and "another net's copper" in hit

    monkeypatch.setattr(thermal_own_net, "far_side_layer", lambda *_a: ("B.Cu", None))
    monkeypatch.setattr(thermal_own_net, "exposed_pad_extent", lambda *_a: None)
    monkeypatch.setattr(hot_loop_drc, "_pad_short_filter", lambda _p, vias, **_k: vias)
    src = REPO / "kicad_mcp/tests/fixtures/autoroute_2105/decap_ladder.kicad_pcb"
    pcb = Path(shutil.copy(src, tmp_path))
    vias, pour, got = thermal_own_net.own_net_via_field(
        {"ic": "U1", "pad": "9", "net": "VIN", "reason": "off ground"}, None, pcb, [], None,
        cli=_cli(LATE), floor=1, grid=lambda *_a: [FixedVia(net="VIN", at_mm=(1.0, 1.0))],
        via_size_mm=0.6, via_drill_mm=0.3)
    assert (vias, pour) == ([], None) and "no DRC report" in got["reason"]


# --- the live board --------------------------------------------------------------------------

@pytest.mark.parametrize("answer,count", [(LATE, None), (_ok(), 0)])
def test_the_live_board_has_no_count_it_was_not_given(monkeypatch, answer, count):
    from silkrein.core import ipc, queries

    class Board:
        def __getattr__(self, name):
            return lambda *_a: "(kicad_pcb)" if name == "get_as_string" else []
    monkeypatch.setattr(ipc, "_connect_board", lambda: (Board(), None))
    monkeypatch.setattr(ipc, "_project_path", lambda _b: None)
    for mod in (ipc, queries):
        monkeypatch.setattr(mod, "KiCadCli", lambda: _cli(answer))
    for name in ("_enabled_copper_layers", "_board_outline_bbox_mm", "_stackup_summary"):
        monkeypatch.setattr(queries, name, lambda _b: None)
    got = queries.board_summary()["drc_summary"]
    assert got["violation_count"] == got["unconnected_net_count"] == count
    assert got["checked"] is (count is not None) and ("timed out" in got.get("reason", "")) is (
        count is None)
    try:
        got = ipc.begin_batch("x")
        assert got["ok"] and got["drc_before_count"] == count
        assert ("timed out" in got.get("drc_before_error", "")) is (count is None)
    finally:
        ipc.rollback_batch()


# --- what a router's answer says -------------------------------------------------------------

@pytest.mark.parametrize("stage,said", [
    ("drc", "no DRC verdict"), ("isolation_unchecked", "no isolation verdict"),
    ("isolation_gate", "isolation violations"), ("backend", "no routed board")])
def test_a_route_that_has_a_board_does_not_say_there_is_none(stage, said):
    (why,) = stamp_clean_verdict({"ok": False, "stage": stage})["not_clean_reasons"]
    assert why.startswith(said)


@pytest.mark.parametrize("inner,stage", [
    ("drc", "drc"), ("isolation_unchecked", "isolation_unchecked"),
    ("backend", "fr_around_locked_krt")])
def test_krt_then_fr_tells_an_unchecked_board_from_a_failed_route(tmp_path, monkeypatch, inner,
                                                                  stage):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)")

    def krt(_pcb, *, out_pcb, **_kw):
        out_pcb.write_text("(kicad_pcb)")
        return {"ok": True, "unconnected_after": 1}
    monkeypatch.setattr(engines, "route_krt", krt)
    got = engines.route_krt_then_fr(
        pcb, out_pcb=tmp_path / "o.kicad_pcb", cli=_cli(LATE), krt_backend=None,
        fr_version="2.6.0", timeout_s=9,
        fr_route=lambda *_a: {"ok": False, "stage": inner, "reason": "r"})
    assert got["ok"] is False and got["stage"] == stage


# --- the guard -------------------------------------------------------------------------------

#: ``.report or {}`` where an empty report is no false pass, and why.
READ_AS_EMPTY = {
    "authoring/design_orchestrator.py": "ok also asks the exit code",
    "authoring/antenna_keepout.py": "ungraded() was asked first",
    "authoring/spacing_evidence.py": "a problem is recorded; a probe without one is unproven",
    "autorouter/isolation_dsn.py": "a probe without a report is unproven",
    "autorouter/cooperative.py": "the baseline: every error then counts as new",
    "autorouter/engines.py": "ungraded() was asked first",
    "autorouter/_verify.py": "ungraded() was asked first",
    "autorouter/orchestrator.py": "ungraded() was asked first",
    "server/design_record_hooks.py": "a run without a report is not recorded",
}


def test_no_new_place_reads_a_missing_report_as_an_empty_one():
    """``res.report or {}`` is 0 errors for a board KiCad never opened. Use
    ``silkrein.core.drc_report``; add a file here only with the reason it is harmless."""
    found = {"/".join(p.parts[-2:]) for p in product_files().values()
             for line in p.read_text().splitlines()
             if re.search(r"(?<!placement)(?<!self)\.report(\)| if \w+ else None\))? or \{\}", line)
             and not line.lstrip().startswith("#") and "``" not in line}
    assert found == set(READ_AS_EMPTY)


# --- the pad outline -------------------------------------------------------------------------

def test_a_many_cornered_pad_is_not_sampled_64_times_a_corner():
    a = np.linspace(0, 2 * np.pi, 1000, endpoint=False)
    core = np.stack([np.cos(a), np.sin(a)], axis=1)
    assert len(covered_pads._outline(core, 0.0)) < 4000        # was 68000 points: 3 GB
    begun = time.process_time()
    covered_pads._gaps(covered_pads._outline(core, 0.0), [(core, 0.0)])
    assert time.process_time() - begun < 2
