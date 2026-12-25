"""#143 — a tool that reads a KiCad report says so when there was none.

``test_unrun_report_683`` covers the readers and the sign-off tools, ``test_no_drc_report_143``
the routers and their judges. Here: the copper generators that ask KiCad whether their copper is
legal, the tools that ship a delta, and the live board.
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from silkrein.core import covered_pads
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


# --- placements, syncs, pairs ------------------------------------------------------

def test_a_placement_nobody_checked_is_not_legal(tmp_path):
    pcb = tmp_path / "x.kicad_pcb"
    legal, why = placement_portfolio.legality(_cli(LATE), pcb, pcb, {})
    assert legal is False and "timed out" in why["reason"]
    assert placement_portfolio.legality(_cli(_ok()), pcb, pcb, {})[0] is True


def test_a_portfolio_without_a_baseline_says_so(tmp_path):
    src = REPO / "kicad_mcp/tests/fixtures/autoroute_2105/decap_ladder.kicad_pcb"
    pcb = Path(shutil.copy(src, tmp_path))
    got = placement_portfolio.build_portfolio(pcb, {}, None, cli=_cli(LATE))
    assert got.ok is False and "timed out" in got.reason


@pytest.mark.parametrize("answers,side", [((LATE,), "before"), ((_ok(), LATE), "after")])
def test_a_sync_whose_effect_was_not_measured_is_refused(tmp_path, monkeypatch, answers, side):
    import silkrein.core.cli as cli_mod
    monkeypatch.setattr(cli_mod, "KiCadCli", lambda: _cli(*answers))
    monkeypatch.setattr(board_schematic_sync, "_stage", lambda *_a: tmp_path / "b.kicad_pcb")
    with pytest.raises(board_schematic_sync.SyncRefused, match=f"the {side} DRC") as got:
        board_schematic_sync._verify("a", "b", tmp_path / "b.kicad_pcb", tmp_path / "b.kicad_sch")
    assert got.value.kind == "unverifiable"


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
    assert "timed out" in got["reason"] and got["checked"] is False and "net" not in got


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
    ("isolation_unchecked", "no isolation verdict"),
    ("isolation_gate", "isolation violations"), ("backend", "no routed board")])
def test_a_route_that_has_a_board_does_not_say_there_is_none(stage, said):
    (why,) = stamp_clean_verdict({"ok": False, "stage": stage})["not_clean_reasons"]
    assert why.startswith(said)


@pytest.mark.parametrize("inner,board,stage", [
    ("isolation_unchecked", True, "isolation_unchecked"),
    ("isolation_gate", True, "isolation_gate"),
    ("isolation_gate", False, "fr_around_locked_krt"),
    ("backend", False, "fr_around_locked_krt")])
def test_krt_then_fr_tells_a_refused_board_from_a_failed_route(tmp_path, monkeypatch, inner,
                                                               board, stage):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)")

    def krt(_pcb, *, out_pcb, **_kw):
        out_pcb.write_text("(kicad_pcb)")
        return {"ok": True, "unconnected_after": 1}

    def fr(_pcb, out, _s):
        if board:
            Path(out).write_text("(kicad_pcb)")
        return {"ok": False, "stage": inner, "reason": "r"}
    monkeypatch.setattr(engines, "route_krt", krt)
    got = engines.route_krt_then_fr(
        pcb, out_pcb=tmp_path / "o.kicad_pcb", cli=_cli(LATE), krt_backend=None,
        fr_version="2.6.0", timeout_s=9,
        fr_route=fr)
    assert got["ok"] is False and got["stage"] == stage


# --- the pad outline -------------------------------------------------------------------------

def test_a_many_cornered_pad_is_not_sampled_64_times_a_corner():
    a = np.linspace(0, 2 * np.pi, 1000, endpoint=False)
    core = np.stack([np.cos(a), np.sin(a)], axis=1)
    assert len(covered_pads._outline(core, 0.0)) < 4000        # was 68000 points: 3 GB
    begun = time.process_time()
    covered_pads._gaps(covered_pads._outline(core, 0.0), [(core, 0.0)])
    assert time.process_time() - begun < 2
