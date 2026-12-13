"""SR-1903 — the SR-1824 plane-layer rule and the SR-1864 finish gate reach the
STANDALONE routing tools, and a route result says whether the board is done.

Route-free: fake backends, a scripted DRC (the SR-1896 harness), and the real MCP
tool functions at the seam.

1. ``cooperative_route`` adopts the KRT finish on the fab-legal verdict.
2. ``route_diff_pairs`` carries the plane-layer flag + block; standalone
   ``diagnose_routability`` SAYS its plane layers were left routable.
4. ``ok`` is "a board was produced"; ``drc_clean`` + ``not_clean_reasons`` is
   the verdict, on every arm and both MCP tools.
5. A net class below the project's own minimums is named before routing.
6. ``rules_files_restored`` no longer lists our own staging of the input's file.
"""
from __future__ import annotations

import inspect
import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest

from kicad_mcp.autorouter import cooperative as coop
from kicad_mcp.autorouter import diff_pair as dp
from kicad_mcp.autorouter import dsn as dsn_mod
from kicad_mcp.autorouter import engines, orchestrator, routability_diagnose, route_verdict
from kicad_mcp.autorouter.base import AutorouterResult
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend
from kicad_mcp.tools import routing as tool
from tests.test_plane_layers_1824 import PLANES, _four_layer

BOARD = Path(__file__).resolve().parents[1] / "examples/phase_4a/voltage_divider.kicad_pcb"
OWN_PRO = '{"rules": "the board\'s own"}'
OWN_DRU = "(version 1)\n"
SUBFAB_VIA = ('\t(via\n\t\t(at 100 52)\n\t\t(size 0.45)\n\t\t(drill 0.2)\n'
              '\t\t(layers "F.Cu" "B.Cu")\n\t\t(net "VOUT")\n\t\t(uuid "krt-subfab")\n\t)\n')
GOOD_SEG = ('\t(segment\n\t\t(start 99 50)\n\t\t(end 101 50)\n\t\t(width 0.2)\n'
            '\t\t(layer "F.Cu")\n\t\t(net "VIN")\n\t\t(uuid "krt-good")\n\t)\n')


def _rep(errors: dict | None = None, unconnected: int = 0, items: dict | None = None) -> dict:
    violations = [{"type": t, "severity": "error",
                   "items": [{"description": d} for d in (items or {}).get(t, [])[i:i + 1]]}
                  for t, n in (errors or {}).items() for i in range(n)]
    return {"violations": violations, "unconnected_items": [{"n": i} for i in range(unconnected)]}


class ScriptedCli:
    """DRC by board-name suffix; records ``(board, rules_from)`` per call."""
    reports: ClassVar[dict] = {}
    seen: ClassVar[list] = []

    def drc(self, board, report_path=None, schematic_parity=False, rules_from=None):
        name = Path(board).name
        ScriptedCli.seen.append((name, rules_from))
        for suffix, rep in self.reports.items():
            if name.endswith(suffix):
                return SimpleNamespace(report=rep, returncode=0, stderr="")
        return SimpleNamespace(report=_rep({}, 0), returncode=0, stderr="")

    def refill_zones(self, board, rules_from=None):
        ScriptedCli.seen.append(("refill:" + Path(board).name, rules_from))


class FakeFr:
    name, version = "fr", "x"

    def available(self):
        return True, ""

    def route_pcb(self, pcb_in, pcb_out, **kw):
        shutil.copy(pcb_in, pcb_out)
        return AutorouterResult(ok=True, backend=self.name, pcb_out=Path(pcb_out))


class FakeKrt:
    """A KRT finish that appends ``added`` copper and — like the real one can —
    writes its own project/rules beside BOTH boards it touched."""
    name, version = "krt", "y"

    def __init__(self, added: str):
        self.added = added

    def available(self):
        return True, ""

    def route_pcb(self, pcb_in, pcb_out, **kw):
        text = Path(pcb_in).read_text()
        end = text.rstrip().rfind(")")
        Path(pcb_out).write_text(text[:end] + self.added + ")\n")
        for b in (Path(pcb_in), Path(pcb_out)):
            b.with_suffix(".kicad_pro").write_text('{"min_hole_clearance": "KRT WRITEBACK"}')
            b.with_suffix(".kicad_dru").write_text("(version 1) (rule krt_relaxed)\n")
        return AutorouterResult(ok=True, backend=self.name, pcb_out=Path(pcb_out), stats={})


@pytest.fixture
def board(tmp_path, monkeypatch):
    b = tmp_path / "vd.kicad_pcb"
    shutil.copy(BOARD, b)
    b.with_suffix(".kicad_pro").write_text(OWN_PRO)
    b.with_suffix(".kicad_dru").write_text(OWN_DRU)
    ScriptedCli.reports, ScriptedCli.seen = {}, []
    monkeypatch.setattr(coop, "diagnose_routability", lambda *a, **k: {
        "ok": True, "placement_bound": [], "failed": []})
    return b


def _residuals(monkeypatch, *seq):
    it = iter(seq)
    monkeypatch.setattr(coop, "list_unrouted_nets",
                        lambda pcb, cli=None: {"nets": [{"name": n} for n in next(it)]})


def _coop(board, tmp_path, added, **kw):
    return coop.cooperative_route(
        board, out_pcb=tmp_path / "ship" / "o.kicad_pcb", fr_backend=FakeFr(),
        krt_backend=FakeKrt(added), cli=ScriptedCli(), **kw)


# --------------------------------------------------------------------------
# 1. the standalone cooperative_route adoption gate
# --------------------------------------------------------------------------

def test_a_sub_fab_finish_is_refused_and_pcb_out_is_the_freerouting_board(
        board, monkeypatch, tmp_path):
    _residuals(monkeypatch, ["VIN", "VOUT"])
    ScriptedCli.reports = {"o.coopcount.kicad_pcb": _rep({}, 4),
                           "o.finished.coopcount.kicad_pcb": _rep({"drill_out_of_range": 1}, 1)}
    r = _coop(board, tmp_path, SUBFAB_VIA)
    assert r["stage"] == "krt_finish_rejected" and r["ok"] is True
    a = r["adoption"]
    assert a["adopted"] is False and a["errors_added_by_type"] == {"drill_out_of_range": 1}
    assert "ADDS DRC errors" in a["rejected_reason"]
    assert r["pcb_out"].endswith("o.kicad_pcb")
    assert "krt-subfab" not in Path(r["pcb_out"]).read_text()
    assert r["closed"] == [] and r["final_residual"] == ["VIN", "VOUT"]
    # the verdict is the SHIPPED (Freerouting) board's
    assert r["drc_clean"] is False and r["unconnected_after"] == 4
    assert r["drc_errors_by_type"] == {} and r["not_clean_reasons"] == ["4 unconnected item(s)"]
    assert any("NOT adopted" in w for w in r["warnings"])


def test_the_offending_net_is_rolled_back_and_the_rest_of_the_finish_ships(
        board, monkeypatch, tmp_path):
    _residuals(monkeypatch, ["VIN", "VOUT"], ["VOUT"])
    ScriptedCli.reports = {
        "o.coopcount.kicad_pcb": _rep({}, 4),
        "o.finished.coopcount.kicad_pcb": _rep(
            {"drill_out_of_range": 1}, 1,
            items={"drill_out_of_range": ["Via [VOUT] on F.Cu - B.Cu"]}),
        "o.finished.rb1.coopcount.kicad_pcb": _rep({}, 2)}
    r = _coop(board, tmp_path, GOOD_SEG + SUBFAB_VIA)
    assert r["stage"] == "krt_finished"
    a = r["adoption"]
    assert a["adopted"] is True and a["rolled_back_nets"] == ["VOUT"]
    assert (a["fr_unrouted"], a["finish_unrouted"], a["finished_unrouted"]) == (4, 1, 2)
    shipped = Path(r["pcb_out"]).read_text()
    assert r["pcb_out"].endswith("o.finished.kicad_pcb")
    assert "krt-good" in shipped and "krt-subfab" not in shipped and "(drill 0.2)" not in shipped
    assert r["closed"] == ["VIN"]
    assert r["unconnected_after"] == 2 and r["drc_clean"] is False


def test_a_clean_finish_is_adopted_and_reads_drc_clean(board, monkeypatch, tmp_path):
    _residuals(monkeypatch, ["VIN"], [])
    ScriptedCli.reports = {"o.coopcount.kicad_pcb": _rep({}, 1),
                           "o.finished.coopcount.kicad_pcb": _rep({}, 0)}
    r = _coop(board, tmp_path, GOOD_SEG)
    assert r["stage"] == "krt_finished" and r["adoption"]["adopted"] is True
    assert r["drc_clean"] is True and r["not_clean_reasons"] == []
    assert "krt-good" in Path(r["pcb_out"]).read_text()


def test_candidates_are_graded_against_the_input_and_its_rules_files_ship(
        board, monkeypatch, tmp_path):
    _residuals(monkeypatch, ["VIN"], [])
    ScriptedCli.reports = {"o.coopcount.kicad_pcb": _rep({}, 1),
                           "o.finished.coopcount.kicad_pcb": _rep({}, 0)}
    r = _coop(board, tmp_path, GOOD_SEG)
    graded = [(n, rf) for n, rf in ScriptedCli.seen if n.endswith(".coopcount.kicad_pcb")]
    assert [n for n, _ in graded] == ["o.coopcount.kicad_pcb", "o.finished.coopcount.kicad_pcb"]
    assert {rf for _, rf in graded} == {board.resolve()}
    for shipped in (Path(r["pcb_out"]), tmp_path / "ship" / "o.kicad_pcb"):   # KRT wrote both
        assert shipped.with_suffix(".kicad_pro").read_text() == OWN_PRO
        assert shipped.with_suffix(".kicad_dru").read_text() == OWN_DRU
    assert board.with_suffix(".kicad_pro").read_text() == OWN_PRO


def test_a_board_freerouting_completes_still_carries_the_verdict(board, monkeypatch, tmp_path):
    _residuals(monkeypatch, [])
    ScriptedCli.reports = {"o.coopcount.kicad_pcb": _rep({"clearance": 2}, 0)}
    r = _coop(board, tmp_path, "")
    assert r["stage"] == "fr_complete" and r["ok"] is True
    assert r["drc_clean"] is False and r["drc_errors_added_by_type"] == {"clearance": 2}
    assert r["not_clean_reasons"] == ["2 DRC error(s): clearance x2"]


def test_the_mcp_cooperative_route_tool_reaches_the_gate(board, monkeypatch, tmp_path):
    _residuals(monkeypatch, ["VIN", "VOUT"])
    ScriptedCli.reports = {"o.coopcount.kicad_pcb": _rep({}, 4),
                           "o.finished.coopcount.kicad_pcb": _rep({"annular_width": 1}, 0)}
    monkeypatch.setattr(coop, "FreeroutingJarBackend", FakeFr)
    monkeypatch.setattr(coop, "KiCadRoutingToolsBackend", lambda: FakeKrt(SUBFAB_VIA))
    monkeypatch.setattr(coop, "KiCadCli", ScriptedCli)
    r = tool.cooperative_route(str(board), out_pcb=str(tmp_path / "ship" / "o.kicad_pcb"))
    assert r["stage"] == "krt_finish_rejected" and r["adoption"]["adopted"] is False
    assert "krt-subfab" not in Path(r["pcb_out"]).read_text()
    assert r["drc_clean"] is False and r["not_clean_reasons"] == ["4 unconnected item(s)"]


def test_the_mcp_cooperative_route_tool_stamps_a_failed_route(monkeypatch):
    monkeypatch.setattr(tool, "_cooperative_route", lambda *a, **k: {
        "ok": False, "stage": "freerouting_unavailable", "reason": "no jar"})
    r = tool.cooperative_route("x.kicad_pcb")
    assert r["drc_clean"] is False
    assert r["not_clean_reasons"] == ["no routed board (stage freerouting_unavailable): no jar"]


# --------------------------------------------------------------------------
# 2. route_diff_pairs and diagnose_routability: the plane-layer rule
# --------------------------------------------------------------------------

class FakeDiffBackend:
    name = "fake-krt"

    def __init__(self, followup_copper: str = ""):
        self.followup_options: list[dict] = []
        self.followup_copper = followup_copper

    def available(self):
        return True, ""

    def route_diff_pairs(self, pcb_in, pcb_out, *, nets=None, options=None, timeout_s=600.0):
        shutil.copy(pcb_in, pcb_out)
        return AutorouterResult(ok=True, backend=self.name, pcb_out=Path(pcb_out), stats={
            "routed_diff_pairs": ["USB_D"], "single_ended_followup_nets": ["VOUT"]})

    def route_pcb(self, pcb_in, pcb_out, *, nets=None, options=None, timeout_s=600.0, **kw):
        self.followup_options.append(dict(options or {}))
        text = Path(pcb_in).read_text()
        end = text.rstrip().rfind(")")
        Path(pcb_out).write_text(text[:end] + self.followup_copper + ")\n")
        return AutorouterResult(ok=True, backend=self.name, pcb_out=Path(pcb_out),
                                stats={"routed_single": list(nets or [])})


class QuietCli:
    def drc(self, pcb, **kw):
        return SimpleNamespace(report=_rep({}, 0))

    def refill_zones(self, pcb, **kw):
        pass


def test_route_diff_pairs_keeps_the_followup_off_plane_layers_and_reports_them(tmp_path):
    board = _four_layer(tmp_path / "b.kicad_pcb", zones=PLANES)
    b = FakeDiffBackend()
    r = dp.route_diff_pairs(board, backend=b, cli=QuietCli(), out_pcb=tmp_path / "o.kicad_pcb")
    assert b.followup_options[0]["allow_plane_layer_routing"] is False
    rep = r["plane_layers"]
    assert rep["layers"] == ["In1.Cu", "In2.Cu"] and rep["restricted"] is True
    assert rep["allow_plane_layer_routing"] is False
    assert rep["signal_segments_on_plane_layers"] == 0
    assert rep["coupled_pass_layers"] == ["F.Cu", "B.Cu"]
    assert "warnings" not in r


def test_route_diff_pairs_opt_in_reaches_the_followup_and_a_cut_pour_is_warned(tmp_path):
    board = _four_layer(tmp_path / "b.kicad_pcb", zones=PLANES)
    on_plane = GOOD_SEG.replace('"F.Cu"', '"In1.Cu"').replace('"VIN"', '"VOUT"')
    b = FakeDiffBackend(followup_copper=on_plane)
    r = dp.route_diff_pairs(board, backend=b, cli=QuietCli(), out_pcb=tmp_path / "o.kicad_pcb",
                            allow_plane_layer_routing=True)
    assert b.followup_options[0]["allow_plane_layer_routing"] is True
    rep = r["plane_layers"]
    assert rep["restricted"] is False and rep["allow_plane_layer_routing"] is True
    assert rep["signal_segments_by_plane_layer"] == {"In1.Cu": 1, "In2.Cu": 0}
    assert any("signal tracks on plane layer" in w for w in r["warnings"])


def test_a_two_layer_diff_route_reports_no_plane_layers(tmp_path):
    two = tmp_path / "two.kicad_pcb"
    shutil.copy(BOARD, two)
    r = dp.route_diff_pairs(two, backend=FakeDiffBackend(), cli=QuietCli(),
                            out_pcb=tmp_path / "o.kicad_pcb")
    assert r["plane_layers"]["layers"] == [] and r["plane_layers"]["restricted"] is False


def test_the_mcp_route_diff_pairs_tool_forwards_the_flag(monkeypatch):
    assert inspect.signature(tool.route_diff_pairs).parameters[
        "allow_plane_layer_routing"].default is False
    seen: list[bool] = []
    monkeypatch.setattr(tool, "_route_diff_pairs",
                        lambda pcb, **kw: seen.append(kw["allow_plane_layer_routing"]) or {})
    tool.route_diff_pairs("x.kicad_pcb")
    tool.route_diff_pairs("x.kicad_pcb", allow_plane_layer_routing=True)
    assert seen == [False, True]


@pytest.fixture
def probe(monkeypatch):
    """A KRT whose ``route.py`` is never run; ``cmds`` gets each probe argv."""
    cmds: list[list[str]] = []
    krt = KiCadRoutingToolsBackend()
    monkeypatch.setattr(krt, "available", lambda: (True, ""))
    monkeypatch.setattr(krt, "script", lambda name: Path("/krt") / name)
    monkeypatch.setattr(krt, "_script_speaks", lambda script, token: True)
    monkeypatch.setattr(krt, "python", "python-stub", raising=False)
    monkeypatch.setattr(krt, "dir", Path("/"), raising=False)

    def fake_run(cmd, **kw):
        cmds.append([str(c) for c in cmd])
        return SimpleNamespace(returncode=0, stderr="", stdout=(
            # SR-2572: name the board's one multi-pad net, or the census
            # (rightly) reports the probe's read as partial.
            'JSON_SUMMARY: {"routed_single": ["VOUT"], "failed_single": []}\n'))

    monkeypatch.setattr(routability_diagnose.subprocess, "run", fake_run)
    return krt, cmds


def test_standalone_diagnose_says_the_plane_layers_were_left_routable(tmp_path, probe):
    krt, cmds = probe
    board = _four_layer(tmp_path / "b.kicad_pcb", zones=PLANES)
    d = routability_diagnose.diagnose_routability(board, backend=krt)
    assert d["ok"] is True and "--layer-costs" not in cmds[0]        # behaviour unchanged
    rep = d["plane_layers"]
    assert rep["layers"] == ["In1.Cu", "In2.Cu"]
    assert rep["detail"]["In1.Cu"]["nets"] == ["GND"]
    assert rep["restricted"] is False and rep["allow_plane_layer_routing"] is True
    assert "left ROUTABLE" in rep["note"] and "In1.Cu" in rep["note"]


def test_a_restricted_probe_and_a_plane_less_board_carry_no_note(tmp_path, probe):
    krt, cmds = probe
    board = _four_layer(tmp_path / "b.kicad_pcb", zones=PLANES)
    d = routability_diagnose.diagnose_routability(board, backend=krt,
                                                  allow_plane_layer_routing=False)
    assert "--layer-costs" in cmds[0]
    assert d["plane_layers"]["restricted"] is True and "note" not in d["plane_layers"]
    two = tmp_path / "two.kicad_pcb"
    shutil.copy(BOARD, two)
    d2 = routability_diagnose.diagnose_routability(two, backend=krt)
    assert d2["plane_layers"]["layers"] == [] and "note" not in d2["plane_layers"]


def test_the_mcp_diagnose_tool_carries_the_block(monkeypatch):
    monkeypatch.setattr(tool, "_diagnose_routability", lambda pcb, **kw: {
        "ok": True, "plane_layers": {"layers": ["In1.Cu"], "restricted": False, "note": "n"}})
    monkeypatch.setattr(tool, "krt_pin_warning", lambda *a: None)
    assert tool.diagnose_routability("x.kicad_pcb")["plane_layers"]["note"] == "n"
    assert "left routable" in tool.diagnose_routability.__doc__.lower().replace("\n", " ") \
        or "ROUTABLE" in tool.diagnose_routability.__doc__


# --------------------------------------------------------------------------
# 4. ok vs drc_clean
# --------------------------------------------------------------------------

def test_not_clean_reasons_is_empty_exactly_when_clean():
    assert route_verdict.not_clean_reasons({}, 0) == []
    assert route_verdict.not_clean_reasons({"clearance": 9, "hole_clearance": 5}, 18) == [
        "18 unconnected item(s)", "14 DRC error(s): clearance x9, hole_clearance x5"]


def test_stamp_covers_graded_failed_and_ungraded_results():
    graded = route_verdict.stamp_clean_verdict(
        {"ok": True, "drc_errors_by_type": {"clearance": 1}, "unconnected_after": 0})
    assert graded["drc_clean"] is False and graded["not_clean_reasons"] == [
        "1 DRC error(s): clearance x1"]
    failed = route_verdict.stamp_clean_verdict(
        {"ok": False, "stage": "route", "backend_result": {"reason": "timeout"}})
    assert failed["drc_clean"] is False
    assert failed["not_clean_reasons"] == ["no routed board (stage route): timeout"]
    ungraded = route_verdict.stamp_clean_verdict({"ok": True, "pcb_out": "x"})
    assert ungraded["drc_clean"] is None and "not graded" in ungraded["not_clean_reasons"][0]
    assert route_verdict.stamp_clean_verdict(None) is None


class StubBackend:
    name = "stub"
    version = "0"

    def available(self):
        return True, None

    def route(self, dsn_path, out_dir, options=None, timeout_s=600.0):
        ses = Path(out_dir) / (Path(dsn_path).stem + ".ses")
        ses.write_text("(session stub)\n")
        return AutorouterResult(ok=True, backend=self.name, ses_path=ses, log="", stats={})


@pytest.fixture
def fr_stub(board, monkeypatch):
    monkeypatch.setattr(orchestrator, "KiCadCli", ScriptedCli)
    monkeypatch.setattr(dsn_mod, "import_ses", lambda pcb_in, ses, pcb_out=None: {"ok": True})
    monkeypatch.setattr(tool, "FreeroutingJarBackend", StubBackend)
    return board


def test_autoroute_ok_true_on_a_dirty_board_says_so_in_drc_clean(fr_stub, tmp_path):
    """SR-1898: ``ok: true`` with 18 unconnected and 14 DRC errors."""
    ScriptedCli.reports = {"vd.routed.kicad_pcb": _rep({"clearance": 9, "hole_clearance": 5}, 18)}
    r = tool.autoroute(str(fr_stub), out_pcb=str(tmp_path / "s" / "vd.routed.kicad_pcb"),
                       cooperative=False)
    assert r["ok"] is True and r["drc_clean"] is False
    assert r["not_clean_reasons"] == ["18 unconnected item(s)",
                                      "14 DRC error(s): clearance x9, hole_clearance x5"]


def test_autoroute_clean_unverified_and_failed_results_all_carry_the_field(fr_stub, tmp_path,
                                                                           monkeypatch):
    out = str(tmp_path / "s" / "vd.routed.kicad_pcb")
    clean = tool.autoroute(str(fr_stub), out_pcb=out, cooperative=False)
    assert clean["drc_clean"] is True and clean["not_clean_reasons"] == []
    lib = orchestrator.autoroute(fr_stub, StubBackend(), out_pcb=out)      # the library arm too
    assert lib["drc_clean"] is True and lib["not_clean_reasons"] == []
    unverified = tool.autoroute(str(fr_stub), out_pcb=out, cooperative=False, verify=False)
    assert unverified["ok"] is True and unverified["drc_clean"] is None
    monkeypatch.setattr(StubBackend, "available", lambda self: (False, "no jar"))
    failed = tool.autoroute(str(fr_stub), out_pcb=out, cooperative=False)
    assert failed["ok"] is False and failed["drc_clean"] is False
    assert failed["not_clean_reasons"] == ["no routed board: no jar"]


def test_every_engine_arm_and_the_best_census_carry_the_verdict(fr_stub, tmp_path, monkeypatch):
    graded = engines.grade_routed(fr_stub, fr_stub, ScriptedCli(), workdir=tmp_path)
    assert graded["drc_clean"] is True and graded["not_clean_reasons"] == []
    dirty = {"ok": True, "unconnected_after": 3, "drc_errors_by_type": {}, "vias": 1,
             "track_mm": 1.0}
    _, census = engines.select_best({"krt": dirty, "freerouting": {"ok": False, "reason": "x"}})
    assert census["krt"]["drc_clean"] is False and census["krt"]["ok"] is True
    assert census["freerouting"]["drc_clean"] is False
    # the KRT arms through the MCP tool: a refused arm still answers the question
    monkeypatch.setattr(engines, "route_with_engine", lambda *a, **k: {
        "ok": False, "engine": "krt", "reason": "KRT not provisioned"})
    monkeypatch.setattr(tool, "krt_pin_warning", lambda *a: None)
    r = tool.autoroute(str(fr_stub), engine="krt", cooperative=False)
    assert r["drc_clean"] is False and "KRT not provisioned" in r["not_clean_reasons"][0]


def test_the_tool_docstrings_point_at_drc_clean():
    for fn in (tool.autoroute, tool.cooperative_route):
        doc = " ".join(fn.__doc__.split())
        assert "``drc_clean``, not ``ok``" in doc and "not_clean_reasons" in doc


# --------------------------------------------------------------------------
# 5. a net class below the project's own minimums
# --------------------------------------------------------------------------

def _pro(classes: list[dict], rules: dict | None = None) -> str:
    return json.dumps({
        "board": {"design_settings": {"rules": rules if rules is not None else {
            "min_track_width": 0.15, "min_clearance": 0.15, "min_via_diameter": 0.6,
            "min_through_hole_diameter": 0.3, "min_via_annular_width": 0.15}}},
        "net_settings": {"classes": classes}})


DEFAULT_CLS = {"name": "Default", "track_width": 0.2, "clearance": 0.2,
               "via_diameter": 0.6, "via_drill": 0.3}
USB_CLS = {"name": "DiffPair_USB", "track_width": 0.2, "clearance": 0.2,
           "via_diameter": 0.45, "via_drill": 0.2}


def test_a_sub_fab_class_is_named_with_its_values_and_the_file_is_not_written(tmp_path):
    b = tmp_path / "b.kicad_pcb"
    pro = b.with_suffix(".kicad_pro")
    pro.write_text(_pro([DEFAULT_CLS, USB_CLS]))
    before = (pro.read_bytes(), pro.stat().st_mtime_ns)
    chk = route_verdict.netclass_floor_check(b)
    assert chk["checked"] is True
    assert {(r["netclass"], r["field"], r["value"], r["floor"]) for r in chk["below_floor"]} == {
        ("DiffPair_USB", "via_drill", 0.2, 0.3), ("DiffPair_USB", "via_diameter", 0.45, 0.6)}
    (w,) = chk["warnings"]
    assert "'DiffPair_USB'" in w and "via_drill 0.2 mm < 0.3 mm" in w
    assert "via_diameter 0.45 mm < 0.6 mm" in w and "NOT changed" in w
    assert (pro.read_bytes(), pro.stat().st_mtime_ns) == before


def test_legal_classes_no_rules_and_no_project_file_are_silent(tmp_path):
    b = tmp_path / "b.kicad_pcb"
    assert route_verdict.netclass_floor_check(b) == {
        "checked": False, "below_floor": [], "warnings": []}
    b.with_suffix(".kicad_pro").write_text(_pro([DEFAULT_CLS]))
    assert route_verdict.netclass_floor_check(b)["warnings"] == []
    b.with_suffix(".kicad_pro").write_text(_pro([USB_CLS], rules={}))
    assert route_verdict.netclass_floor_check(b)["below_floor"] == []
    b.with_suffix(".kicad_pro").write_text("not json")
    assert route_verdict.netclass_floor_check(b)["checked"] is False


def test_autoroute_warns_about_a_sub_fab_class_on_every_outcome(fr_stub, tmp_path, monkeypatch):
    pro = fr_stub.with_suffix(".kicad_pro")
    pro.write_text(_pro([DEFAULT_CLS, USB_CLS]))
    raw = pro.read_bytes()
    out = str(tmp_path / "s" / "vd.routed.kicad_pcb")
    r = tool.autoroute(str(fr_stub), out_pcb=out, cooperative=False)
    assert [w for w in r["warnings"] if "DiffPair_USB" in w and "via_drill 0.2 mm" in w]
    assert len([w for w in r["warnings"] if "DiffPair_USB" in w]) == 1      # named once
    assert len(r["netclass_floor_check"]["below_floor"]) == 2
    lib = orchestrator.autoroute(fr_stub, StubBackend(), out_pcb=out, verify=False)
    assert any("DiffPair_USB" in w for w in lib["warnings"])
    monkeypatch.setattr(StubBackend, "available", lambda self: (False, "no jar"))
    failed = tool.autoroute(str(fr_stub), out_pcb=out, cooperative=False)
    assert failed["ok"] is False and any("DiffPair_USB" in w for w in failed["warnings"])
    assert pro.read_bytes() == raw and Path(r["pro_out"]).read_bytes() == raw


def test_a_legal_project_adds_no_warning_and_cooperative_route_warns_too(
        fr_stub, monkeypatch, tmp_path):
    fr_stub.with_suffix(".kicad_pro").write_text(_pro([DEFAULT_CLS]))
    r = tool.autoroute(str(fr_stub), out_pcb=str(tmp_path / "s" / "vd.routed.kicad_pcb"),
                       cooperative=False)
    assert r["netclass_floor_check"] == {"below_floor": []} and "warnings" not in r
    fr_stub.with_suffix(".kicad_pro").write_text(_pro([USB_CLS]))
    _residuals(monkeypatch, [])
    c = _coop(fr_stub, tmp_path, "")
    assert any("DiffPair_USB" in w for w in c["warnings"])


# --------------------------------------------------------------------------
# 6. rules_files_restored names what the FINISH wrote, not our own staging
# --------------------------------------------------------------------------

def test_restore_does_not_report_the_input_file_we_staged_ourselves(tmp_path):
    src = tmp_path / "in.kicad_pcb"
    src.with_suffix(".kicad_pro").write_text(OWN_PRO)
    routed = tmp_path / "w" / "in.routed.kicad_pcb"
    routed.parent.mkdir()
    pro = routed.with_suffix(".kicad_pro")
    pro.write_text('{"pcbnew": "re-saved on SES import"}')
    before = orchestrator._snapshot_rules(routed)
    # krt_finish_residual stages the INPUT's project file beside the routed copy
    pro.write_text(OWN_PRO)
    assert orchestrator._restore_rules(routed, before, staged_from=src) == []
    assert pro.read_text() == '{"pcbnew": "re-saved on SES import"}'       # still put back
    # a real writeback is still reported
    pro.write_text('{"min_hole_clearance": "KRT WRITEBACK"}')
    assert orchestrator._restore_rules(routed, before, staged_from=src) == [".kicad_pro"]
    assert pro.read_text() == '{"pcbnew": "re-saved on SES import"}'
