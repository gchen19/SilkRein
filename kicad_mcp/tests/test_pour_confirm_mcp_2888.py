"""SR-2888 — SR-2802's pour confirming trace on the MCP tools and every engine.

SR-2802 shipped the thin confirming trace library-only: ``diagnose_routability(
confirm_pour=...)`` and ``route_krt(krt_options={"confirm_pour_traces": ...})``.
This pins the follow-up:

* the MCP seams — ``diagnose_routability(confirm_pour=, confirm_width_mm=)``
  and ``autoroute(confirm_pour=, confirm_width_mm=)`` reach the library option
  for every engine, and are OFF by default;
* the Freerouting path (``orchestrator.autoroute``), the ``krt_then_fr`` finish
  and every ``best`` arm lay the trace on their routed board BEFORE its grade,
  so the verdict (and ``best``'s selection) covers the copper that ships.

Hermetic tests stub the router and :func:`pour_confirm.confirm_pour_nets`; the
live tests (KRT + kicad-cli, no Freerouting) use SR-2802's toy, whose only P
connection is an F.Cu pour.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from kicad_mcp.autorouter import engines, residual_route
from kicad_mcp.autorouter import orchestrator as orch
from kicad_mcp.autorouter import pour_confirm as pc
from kicad_mcp.autorouter import pour_confirm_stage as pcs
from kicad_mcp.tools import routing as routing_tools
from tests.test_pour_confirm_2802 import BOARD, _live, _toy


def _project(tmp_path: Path) -> Path:
    """A board + project file: enough for the tool's pre-route checks."""
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(BOARD)
    pcb.with_suffix(".kicad_pro").write_text("{}")
    return pcb


# --- the option ---------------------------------------------------------------------

@pytest.mark.parametrize(("opt", "want"), [(None, None), (False, None), (True, True),
                                           (0.15, 0.15), (1, 1.0)])
def test_confirm_option_normalises(opt, want):
    assert pcs.confirm_option(opt) == want


@pytest.mark.parametrize("bad", [0, -0.1, "yes", [0.2]])
def test_confirm_option_refuses_nonsense(bad):
    with pytest.raises(ValueError, match="confirm_pour_traces"):
        pcs.confirm_option(bad)


def test_orchestrator_refuses_a_bad_option_before_routing(tmp_path):
    with pytest.raises(ValueError, match="confirm_pour_traces"):
        orch.autoroute(_project(tmp_path), backend=None, confirm_pour_traces=-1)


# --- MCP seams ---------------------------------------------------------------------

def test_mcp_diagnose_passes_confirm_through(monkeypatch, tmp_path):
    seen: list[dict] = []
    monkeypatch.setattr(routing_tools, "_diagnose_routability",
                        lambda pcb, **kw: seen.append(kw) or {"ok": True})
    routing_tools.diagnose_routability(str(tmp_path / "b.kicad_pcb"))
    routing_tools.diagnose_routability(str(tmp_path / "b.kicad_pcb"), confirm_pour="require",
                                       confirm_width_mm=0.2)
    assert (seen[0]["confirm_pour"], seen[0]["confirm_width_mm"]) == (None, None)
    assert (seen[1]["confirm_pour"], seen[1]["confirm_width_mm"]) == ("require", 0.2)


def test_mcp_autoroute_freerouting_reaches_the_orchestrator(monkeypatch, tmp_path):
    pcb = _project(tmp_path)
    seen: list[dict] = []
    monkeypatch.setattr(routing_tools, "_autoroute",
                        lambda pcb_in, backend, **kw: seen.append(kw) or {"ok": True,
                                                                          "pcb_out": None})
    routing_tools.autoroute(str(pcb), cooperative=False, verify=False)
    routing_tools.autoroute(str(pcb), cooperative=False, verify=False, confirm_pour=True)
    routing_tools.autoroute(str(pcb), cooperative=False, verify=False, confirm_pour=True,
                            confirm_width_mm=0.2)
    routing_tools.autoroute(str(pcb), cooperative=False, verify=False, confirm_width_mm=0.2)
    assert [s["confirm_pour_traces"] for s in seen] == [None, True, 0.2, None]


@pytest.mark.parametrize("engine", ["krt", "krt_then_fr", "best"])
def test_mcp_autoroute_other_engines_reach_route_with_engine(monkeypatch, tmp_path, engine):
    """Non-FR engines get the option on ``route_with_engine``; the FR closure it
    is handed does NOT confirm again (the engine layer owns it there)."""
    pcb = _project(tmp_path)
    seen: dict = {}
    fr_kw: dict = {}

    def fake_rwe(pcb_in, eng, *, fr_route, **kw):
        seen.update(kw, engine=eng)
        fr_route(pcb_in, tmp_path / "fr.kicad_pcb", 1.0)
        return {"ok": True, "pcb_out": None}
    monkeypatch.setattr(engines, "route_with_engine", fake_rwe)
    monkeypatch.setattr(routing_tools, "_autoroute",
                        lambda pcb_in, backend, **kw: fr_kw.update(kw) or {"ok": True})
    routing_tools.autoroute(str(pcb), engine=engine, cooperative=False, verify=False,
                            confirm_pour=True, confirm_width_mm=0.18)
    assert seen["engine"] == engine and seen["confirm_pour"] == 0.18
    assert fr_kw["confirm_pour_traces"] is None
    routing_tools.autoroute(str(pcb), engine=engine, cooperative=False, verify=False)
    assert seen["confirm_pour"] is None


# --- engine layer: FR arm, krt arms, krt_then_fr, best ---------------------------------

def _fake_confirm(monkeypatch, confirmed=("P",), unconfirmed=()):
    calls: list[dict] = []

    def fake(pcb, nets, **kw):
        calls.append({"pcb": Path(pcb), **kw})
        return {"checked": True, "confirmed": list(confirmed),
                "unconfirmed": list(unconfirmed), "track_complete": []}
    monkeypatch.setattr(pc, "confirm_pour_nets", fake)
    return calls


def _fake_grade(monkeypatch, order: list | None = None):
    grades: list[Path] = []

    def fake(pcb_in, pcb_out, cli, *, workdir):
        grades.append(Path(pcb_out))
        if order is not None:
            order.append("grade")
        return {"drc_after": {"regraded": True}, "unconnected_after": 0,
                "drc_errors_by_type": {}, "drc_clean": True}
    monkeypatch.setattr(engines, "grade_routed", fake)
    return grades


def _fr_route(tmp_path):
    def fr(pcb_in, out, timeout_s):
        shutil.copy(pcb_in, out)
        return {"ok": True, "pcb_out": str(out), "drc_after": {"graded_by": "fr"},
                "unconnected_after": 0, "drc_errors_by_type": {}}
    return fr


def test_fr_arm_confirms_then_regrades(monkeypatch, tmp_path):
    pcb = _project(tmp_path)
    calls = _fake_confirm(monkeypatch)
    grades = _fake_grade(monkeypatch)
    out = tmp_path / "out.kicad_pcb"
    res = engines.route_with_engine(pcb, "freerouting", out_pcb=out,
                                    fr_route=_fr_route(tmp_path), cli=object(),
                                    confirm_pour=0.2)
    assert res["pour_confirm"]["confirmed"] == ["P"]
    assert calls[0]["pcb"] == out and calls[0]["out_pcb"] == str(out)
    assert calls[0]["width_mm"] == 0.2 and calls[0]["rules_from"] == pcb.resolve()
    assert grades == [out] and res["drc_after"] == {"regraded": True}


def test_fr_arm_off_by_default_and_unconfirmed_warns(monkeypatch, tmp_path):
    pcb = _project(tmp_path)
    calls = _fake_confirm(monkeypatch, confirmed=(), unconfirmed=("P",))
    grades = _fake_grade(monkeypatch)
    plain = engines.route_with_engine(pcb, "freerouting", out_pcb=tmp_path / "a_out.kicad_pcb",
                                      fr_route=_fr_route(tmp_path), cli=object())
    assert "pour_confirm" not in plain and calls == []
    res = engines.route_with_engine(pcb, "freerouting", out_pcb=tmp_path / "b_out.kicad_pcb",
                                    fr_route=_fr_route(tmp_path), cli=object(),
                                    confirm_pour=True)
    assert res["pour_confirm"]["unconfirmed"] == ["P"]
    assert any("rely on the zone fill alone" in w for w in res["warnings"])
    assert grades == []                      # nothing kept, nothing to re-grade


@pytest.mark.parametrize("engine", ["krt", "krt_guarded"])
def test_krt_arms_get_the_option_as_krt_options(monkeypatch, tmp_path, engine):
    seen: dict = {}

    def fake_krt(pcb, *, krt_options=None, **kw):
        seen.update(krt_options or {})
        return {"ok": True}
    monkeypatch.setattr(engines, "route_krt", fake_krt)
    engines.route_with_engine(_project(tmp_path), engine, out_pcb=tmp_path / "o.kicad_pcb",
                              fr_route=_fr_route(tmp_path), cli=object(), confirm_pour=0.2)
    assert seen["confirm_pour_traces"] == 0.2


def _fake_krt_stage(monkeypatch, unconnected: int, seen: dict):
    def fake_krt(pcb, *, out_pcb, krt_options=None, **kw):
        seen["krt_options"] = dict(krt_options or {})
        shutil.copy(pcb, out_pcb)
        return {"ok": True, "unconnected_after": unconnected, "pcb_out": str(out_pcb),
                "drc_after": {"graded_by": "krt"}}
    monkeypatch.setattr(engines, "route_krt", fake_krt)


def test_krt_then_fr_confirms_the_krt_board_when_fr_is_skipped(monkeypatch, tmp_path):
    seen: dict = {}
    _fake_krt_stage(monkeypatch, 0, seen)
    calls = _fake_confirm(monkeypatch)
    grades = _fake_grade(monkeypatch)
    out = tmp_path / "o.kicad_pcb"
    res = engines.route_with_engine(_project(tmp_path), "krt_then_fr", out_pcb=out,
                                    fr_route=_fr_route(tmp_path), cli=object(),
                                    fr_version="2.3.0", confirm_pour=True)
    assert res["stage"] == "krt_complete_fr_skipped"
    assert "confirm_pour_traces" not in seen["krt_options"]    # once, on the final board
    assert [c["pcb"] for c in calls] == [out] and grades == [out]
    assert res["pour_confirm"]["confirmed"] == ["P"]


def test_krt_then_fr_confirms_after_the_fr_finish_before_its_grade(monkeypatch, tmp_path):
    seen: dict = {}
    order: list[str] = []
    _fake_krt_stage(monkeypatch, 2, seen)
    monkeypatch.setattr(residual_route, "lock_for_router", lambda p: [])
    monkeypatch.setattr(residual_route, "unlock_copper", lambda p, locks: 0)

    def fake(pcb, nets, **kw):
        order.append("confirm")
        return {"checked": True, "confirmed": ["P"], "unconfirmed": [], "track_complete": []}
    monkeypatch.setattr(pc, "confirm_pour_nets", fake)
    _fake_grade(monkeypatch, order)
    out = tmp_path / "o.kicad_pcb"
    res = engines.route_with_engine(_project(tmp_path), "krt_then_fr", out_pcb=out,
                                    fr_route=_fr_route(tmp_path), cli=object(),
                                    fr_version="2.3.0", confirm_pour=True)
    assert res["stage"] == "fr_finished_around_locked_krt"
    assert order == ["confirm", "grade"]                    # one grade, after the trace
    assert res["pour_confirm"]["confirmed"] == ["P"]


def test_best_confirms_every_arm_before_selection(monkeypatch, tmp_path):
    """Each arm is confirmed and graded on its own board; the winner's result
    carries its ``pour_confirm``."""
    seen: dict = {}
    _fake_krt_stage(monkeypatch, 0, seen)
    calls = _fake_confirm(monkeypatch)
    _fake_grade(monkeypatch)
    out = tmp_path / "o.kicad_pcb"
    res = engines.route_with_engine(_project(tmp_path), "best", out_pcb=out,
                                    fr_route=_fr_route(tmp_path), cli=object(),
                                    best_arms=("freerouting", "krt"), confirm_pour=True)
    assert res["engine"] == "best" and res["engine_chosen"] in ("freerouting", "krt")
    assert seen["krt_options"]["confirm_pour_traces"] is True        # the krt arm
    assert len(calls) == 1                                           # the FR arm (krt faked)
    assert res["engine_chosen"] != "freerouting" or res["pour_confirm"]["confirmed"] == ["P"]


def test_flag_self_short_confirms_first(monkeypatch, tmp_path):
    """The orchestrator's every shipping return goes through this: with the
    option the trace is laid (and graded) before the SR-2071 flag reads it."""
    calls = _fake_confirm(monkeypatch)
    grades = _fake_grade(monkeypatch)
    out = tmp_path / "o.kicad_pcb"
    out.write_text(BOARD)
    res = orch._flag_self_short({"ok": True, "pcb_out": str(out), "drc_after": {}},
                                tmp_path / "in.kicad_pcb", True, True)
    assert res["pour_confirm"]["confirmed"] == ["P"] and grades == [out]
    assert calls[0]["rules_from"] == tmp_path / "in.kicad_pcb"
    res = orch._flag_self_short({"ok": True, "pcb_out": str(out)})
    assert "pour_confirm" not in res and len(calls) == 1


def test_a_failed_route_is_not_confirmed(monkeypatch, tmp_path):
    calls = _fake_confirm(monkeypatch)
    res = pcs.confirm_routed({"ok": False}, tmp_path / "in.kicad_pcb", True)
    assert "pour_confirm" not in res and calls == []
    res = pcs.confirm_routed({"ok": True, "pcb_out": str(tmp_path / "gone")},
                             tmp_path / "in.kicad_pcb", True)
    assert res["pour_confirm"]["checked"] is False and calls == []


# --- live: KRT + kicad-cli (no Freerouting) -------------------------------------------

@pytest.mark.krt
def test_live_fr_arm_post_step_lays_and_grades_the_trace(tmp_path):
    """The FR arm's post-step on a real board: a stand-in "router" ships SR-2802's
    toy as routed (P joined by the pour alone) and grades it; the step lays a
    0.15 mm trace through P on the shipped board and re-grades it."""
    _live()
    from kicad_mcp.cli import KiCadCli
    cli = KiCadCli()
    board = _toy(tmp_path / "toy")

    def fr(pcb_in, out, timeout_s):
        shutil.copy(pcb_in, out)
        res = {"ok": True, "pcb_out": str(out)}
        res.update(engines.grade_routed(Path(pcb_in), Path(out), cli, workdir=tmp_path))
        return res
    out = tmp_path / "routed" / "toy.routed.kicad_pcb"
    out.parent.mkdir()
    res = engines.route_with_engine(board, "freerouting", out_pcb=out, fr_route=fr, cli=cli,
                                    confirm_pour=True)
    assert res["pour_confirm"]["confirmed"] == ["P"], res["pour_confirm"]
    assert out.read_text().count("(segment") >= 1
    assert board.read_text().count("(segment") == 0
    assert "P" not in str(res["drc_errors_added_by_type"])


@pytest.mark.krt
def test_live_mcp_diagnose_reports_pour_confirm(tmp_path):
    """Through the MCP tool with real KRT: the block rides on the result when
    asked, and is absent by default."""
    _live()
    board = _toy(tmp_path / "toy")
    asked = routing_tools.diagnose_routability(str(board), confirm_pour="report",
                                               timeout_s=120)
    assert asked.get("pour_confirm", {}).get("mode") == "report", asked.get("pour_confirm")
    plain = routing_tools.diagnose_routability(str(board), timeout_s=120)
    assert "pour_confirm" not in plain


@pytest.mark.krt
def test_live_mcp_autoroute_krt_confirms_the_pour_net(tmp_path):
    """``autoroute(engine="krt", confirm_pour=True)`` end to end: P is either
    joined by KRT's own track or confirmed by the thin trace — never left on
    the fill alone — and the graded board is clean."""
    _live()
    board = _toy(tmp_path / "toy")
    res = routing_tools.autoroute(str(board), engine="krt", confirm_pour=True,
                                  cooperative=False, timeout_s=120)
    block = res["pour_confirm"]
    assert block["checked"] is True, block
    assert "P" in block["confirmed"] + block["track_complete"], block
    assert res["drc_clean"] is True, res.get("not_clean_reasons")


@pytest.mark.freerouting
def test_live_mcp_autoroute_freerouting_confirms_the_pour_net(tmp_path):
    """The Freerouting path (``orchestrator.autoroute``) through the MCP tool."""
    _live()
    board = _toy(tmp_path / "toy")
    res = routing_tools.autoroute(str(board), confirm_pour=True, cooperative=False,
                                  timeout_s=180)
    assert res["ok"] is True, res.get("reason")
    block = res["pour_confirm"]
    assert block["checked"] is True, block
    assert "P" in block["confirmed"] + block["track_complete"], block
    assert res["unconnected_after"] == 0
