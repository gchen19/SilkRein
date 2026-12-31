"""SR-3389 — two-stage router pipelines (``autorouter/hybrid.py``).

Hermetic: the routers are fakes that write board text, and KiCad's DRC is
faked through ``engines.grade_routed``. What the real pipelines do on the
router bench is ``design/router_bench/2026-12-08-3389-hybrid-pipelines.md``.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from silkrein.route.autorouter import engines, external, external_arm, hybrid

BOARD = """(kicad_pcb
\t(version 20241229)
\t(net 0 "")
\t(net 1 "A")
\t(net 2 "B")
\t(segment
\t\t(start 0 0)
\t\t(end 1 0)
\t\t(width 0.2)
\t\t(layer "F.Cu")
\t\t(net 1)
\t\t(uuid "pre-1")
\t)
)
"""


def _seg(uuid: str, net: int, x: float) -> str:
    return (f'\t(segment\n\t\t(start {x} 5)\n\t\t(end {x + 1} 5)\n\t\t(width 0.2)\n'
            f'\t\t(layer "F.Cu")\n\t\t(net {net})\n\t\t(uuid "{uuid}")\n\t)\n')


def _with(text: str, *blocks: str) -> str:
    return text.rstrip()[:-1] + "".join(blocks) + ")\n"


def _report(*, unconnected=(), errors=()) -> dict:
    """A DRC report naming ``unconnected`` nets and ``(type, net)`` errors."""
    return {"unconnected_items": [{"items": [{"description": f"Pad 1 [{n}] of U1"}]}
                                  for n in unconnected],
            "violations": [{"type": t, "severity": "error",
                            "items": [{"description": f"Track [{n}] on F.Cu"}]}
                           for t, n in errors]}


@pytest.fixture
def board(tmp_path):
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text(BOARD)
    pcb.with_suffix(".kicad_pro").write_text("{}")
    return pcb


@pytest.fixture
def grader(monkeypatch):
    """``engines.grade_routed`` faked: the grade of a board is whatever the
    test queued for it, keyed by a path suffix; unqueued boards grade clean."""
    queued: dict[str, dict] = {}
    seen: list[str] = []

    def fake(pcb_in, pcb_out, cli, *, workdir):
        seen.append(Path(pcb_out).name)
        g = next((v for k, v in queued.items() if str(pcb_out).endswith(k)), {})
        after = g.get("after", _report())
        return {"drc_before": _report(), "drc_after": after,
                "unconnected_after": len(after["unconnected_items"]),
                "drc_errors_by_type": {v["type"]: 1 for v in after["violations"]},
                "vias": 0, "track_mm": 1.0}

    monkeypatch.setattr(engines, "grade_routed", fake)
    monkeypatch.setattr(hybrid, "_unavailable", lambda engine, routers: None)
    fake.queued, fake.seen = queued, seen
    return fake


def _external(monkeypatch, writes: dict[str, str], calls: list):
    """``route_external`` faked: router ``name`` writes ``writes[name]``
    (a function of the input board's text) to ``out_pcb``."""
    def fake(pcb_in, engine, *, out_pcb, **kw):
        calls.append((engine, Path(pcb_in).read_text()))
        Path(out_pcb).write_text(writes[engine](Path(pcb_in).read_text()))
        res = {"ok": True, "engine": engine, "pcb_out": str(out_pcb), "route_secs": 1.0}
        if kw.get("verify"):
            res.update(engines.grade_routed(pcb_in, out_pcb, kw.get("cli"), workdir=None))
        return res
    monkeypatch.setattr(external_arm, "route_external", fake)


# ------------------------------------------------------------- registration

def test_hybrids_are_engines_and_reserved_names():
    for name in hybrid.HYBRIDS:
        assert name in engines.known_engines()
        assert name in external.RESERVED
    assert "krt_then_fr" not in hybrid.HYBRIDS        # the older built-in keeps its code


def test_trouting_then_krt_is_the_one_default_pipeline_and_follows_trouting():
    """The 2026-12-08 bench supported one default change (see the record), and
    the arm is cheap only when ``trouting`` ran first in the same call."""
    arms = engines.DEFAULT_BEST_ARMS
    assert set(hybrid.HYBRIDS) & set(arms) == {"trouting_then_krt"}
    assert arms.index("trouting") < arms.index("trouting_then_krt")


# ------------------------------------------------------- reports and rip-up

def test_new_error_nets_skip_what_the_input_already_had():
    before = _report(errors=[("clearance", "A")])
    after = _report(errors=[("clearance", "A"), ("shorting_items", "B"),
                            ("hole_clearance", "<no net>")])
    assert hybrid.new_error_nets(before, after) == ["B"]
    assert hybrid.open_nets(_report(unconnected=["B", "A", "B"])) == ["A", "B"]


def test_rip_up_takes_only_the_added_copper_of_the_named_nets():
    routed = _with(BOARD, _seg("a-new", 1, 3), _seg("b-new", 2, 7))
    text, n = hybrid.rip_up_added(BOARD, routed, {"A"})
    assert n == 1
    assert '"pre-1"' in text            # the input's own copper on A stays
    assert '"a-new"' not in text and '"b-new"' in text


# ------------------------------------------------------------- the pipeline

def test_a_complete_first_stage_is_the_result_and_the_second_never_runs(
        tmp_path, board, grader, monkeypatch):
    calls: list = []
    _external(monkeypatch, {"trouting": lambda t: _with(t, _seg("t1", 2, 3))}, calls)

    def fr(*a):
        pytest.fail("Freerouting must not run on a complete board")

    out = tmp_path / "o.kicad_pcb"
    res = engines.route_with_engine(board, "trouting_then_fr", out_pcb=out, fr_route=fr,
                                    cli=object(), fr_version="2.5.0")
    assert res["ok"] and res["stage"] == "first_complete_second_skipped"
    assert res["engine"] == "trouting_then_fr"
    assert '"t1"' in out.read_text()
    assert [c[0] for c in calls] == ["trouting"]


def test_the_second_stage_finishes_around_the_first_stage_copper_locked(
        tmp_path, board, grader, monkeypatch):
    calls: list = []
    _external(monkeypatch, {"trouting": lambda t: _with(t, _seg("t1", 1, 3))}, calls)
    grader.queued["board.trouting.kicad_pcb"] = {"after": _report(unconnected=["B"])}
    seen = {}

    def fr(pcb_in, out, timeout_s):
        text = Path(pcb_in).read_text()
        seen["locked"] = text.count("(locked yes)")
        seen["timeout_s"] = timeout_s
        Path(out).write_text(_with(text, _seg("fr1", 2, 9)))
        return {"ok": True, "pcb_out": str(out)}

    out = tmp_path / "o.kicad_pcb"
    res = engines.route_with_engine(board, "trouting_then_fr", out_pcb=out, fr_route=fr,
                                    cli=object(), fr_version="2.5.0", timeout_s=600)
    assert res["ok"] and res["stage"] == "freerouting_finished_around_trouting"
    assert seen["locked"] == 2                # the input's segment and Trouting's
    assert seen["timeout_s"] <= engines.FR_FINISH_TIMEOUT_S
    assert res["residual_nets"] == ["B"]
    assert res["first_copper_kept"] == {"locked": 2, "found_after": 2, "all_kept": True}
    text = out.read_text()
    assert '"t1"' in text and '"fr1"' in text and "(locked yes)" not in text
    assert res["stages"]["first"]["engine"] == "trouting"
    assert res["stages"]["second"]["engine"] == "freerouting"
    assert grader.seen[-1] == "o.kicad_pcb"   # graded against the caller's board, last


@pytest.mark.parametrize("told,passed_on", [
    ("isolation_gate", "isolation_gate"), ("isolation_unchecked", "isolation_unchecked"),
    ("backend", "second")])
def test_a_refusal_of_the_finished_board_is_passed_on(tmp_path, board, grader, monkeypatch,
                                                      told, passed_on):
    """The refused board is on disk: who grades it has to learn that it was refused (#143)."""
    _external(monkeypatch, {"trouting": lambda t: _with(t, _seg("t1", 1, 3))}, [])
    grader.queued["board.trouting.kicad_pcb"] = {"after": _report(unconnected=["B"])}

    def fr(pcb_in, out, timeout_s):
        Path(out).write_text(_with(Path(pcb_in).read_text(), _seg("fr1", 2, 9)))
        return {"ok": False, "stage": told, "reason": "why", "pcb_out": str(out)}

    out = tmp_path / "o.kicad_pcb"
    res = engines.route_with_engine(board, "trouting_then_fr", out_pcb=out, fr_route=fr,
                                    cli=object(), fr_version="2.5.0", timeout_s=600)
    assert (res["ok"], res["stage"], res["reason"]) == (False, passed_on, "why")
    assert "(locked yes)" not in out.read_text()


def test_a_finisher_that_drops_the_fixed_copper_is_reported(
        tmp_path, board, grader, monkeypatch):
    calls: list = []
    _external(monkeypatch, {"trouting": lambda t: BOARD}, calls)   # drops FR's copper

    def fr(pcb_in, out, timeout_s):       # graded by the arm: the caller ran it unverified
        Path(out).write_text(_with(Path(pcb_in).read_text(), _seg("fr1", 1, 3)))
        return {"ok": True, "pcb_out": str(out)}

    grader.queued["board.freerouting.kicad_pcb"] = {"after": _report(unconnected=["B"])}
    out = tmp_path / "o.kicad_pcb"
    res = engines.route_with_engine(board, "fr_then_trouting", out_pcb=out, fr_route=fr,
                                    cli=object(), timeout_s=600)
    assert res["first_copper_kept"]["all_kept"] is False
    assert [c[0] for c in calls] == ["trouting"]
    assert "(locked yes)" in calls[0][1]      # Trouting was handed FR's copper locked


def test_first_stage_errors_are_ripped_up_before_the_finish(
        tmp_path, board, grader, monkeypatch):
    calls: list = []
    _external(monkeypatch, {"gridless": lambda t: _with(t, _seg("g-ok", 1, 3),
                                                       _seg("g-short", 2, 7))}, calls)
    grader.queued["board.gridless.kicad_pcb"] = {
        "after": _report(errors=[("shorting_items", "B")])}
    seen = {}

    def fr(pcb_in, out, timeout_s):
        seen["text"] = Path(pcb_in).read_text()
        Path(out).write_text(_with(seen["text"], _seg("fr-b", 2, 11)))
        return {"ok": True, "pcb_out": str(out)}

    res = engines.route_with_engine(board, "gridless_then_fr", out_pcb=tmp_path / "o.kicad_pcb",
                                    fr_route=fr, cli=object(), fr_version="2.5.0")
    assert res["ripped"] == {"nets": ["B"], "blocks": 1}
    assert res["residual_nets"] == ["B"]
    assert '"g-short"' not in seen["text"] and '"g-ok"' in seen["text"]


def test_krt_as_the_finisher_routes_only_the_residual_with_it_unlocked(
        tmp_path, board, grader, monkeypatch):
    calls: list = []
    _external(monkeypatch, {"trouting": lambda t: _with(t, _seg("t1", 1, 3))}, calls)
    grader.queued["board.trouting.kicad_pcb"] = {"after": _report(unconnected=["B"])}
    seen = {}

    def fake_krt(pcb_in, *, out_pcb, route_nets, **kw):
        seen["nets"] = route_nets
        seen["text"] = Path(pcb_in).read_text()
        Path(out_pcb).write_text(_with(seen["text"], _seg("k1", 2, 9)))
        return {"ok": True, "pcb_out": str(out_pcb)}

    monkeypatch.setattr(engines, "route_krt", fake_krt)
    res = engines.route_with_engine(board, "trouting_then_krt", out_pcb=tmp_path / "o.kicad_pcb",
                                    fr_route=None, cli=object())
    assert res["ok"] and seen["nets"] == ["B"]
    assert res["stage"] == "krt_finished_around_trouting"


def test_an_old_jar_is_refused_before_the_first_stage_spends_anything(tmp_path, board,
                                                                      monkeypatch):
    monkeypatch.setattr(engines, "route_with_engine",
                        lambda *a, **k: pytest.fail("stage A must not run"))
    res = hybrid.route_hybrid(board, "trouting_then_fr", out_pcb=tmp_path / "o.kicad_pcb",
                              fr_route=None, fr_version="2.2.4", cli=object())
    assert res["ok"] is False and res["stage"] == "fr_unfit_for_locked_copper"


def test_an_uninstalled_router_is_a_free_census_row(tmp_path, board, monkeypatch):
    monkeypatch.setenv("TROUTING", str(tmp_path / "not_installed.py"))
    res = hybrid.route_hybrid(board, "fr_then_trouting", out_pcb=tmp_path / "o.kicad_pcb",
                              fr_route=None, cli=object())
    assert res["ok"] is False and res["stage"] == "unavailable"
    assert "not_installed.py" in res["reason"]


def test_a_failed_first_stage_is_reported_not_finished(tmp_path, board, grader, monkeypatch):
    def fail(pcb_in, engine, *, out_pcb, **kw):
        return {"ok": False, "engine": engine, "reason": "trouting timed out"}

    monkeypatch.setattr(external_arm, "route_external", fail)
    res = engines.route_with_engine(board, "trouting_then_fr", out_pcb=tmp_path / "o.kicad_pcb",
                                    fr_route=None, cli=object(), fr_version="2.5.0")
    assert res["ok"] is False and res["stage"] == "first"
    assert res["reason"] == "trouting timed out"


def test_a_hybrid_is_a_best_arm(tmp_path, board, grader, monkeypatch):
    calls: list = []
    _external(monkeypatch, {"trouting": lambda t: _with(t, _seg("t1", 1, 3))}, calls)
    grader.queued["board.trouting.kicad_pcb"] = {"after": _report(unconnected=["B"])}

    def fr(pcb_in, out, timeout_s=None):
        Path(out).write_text(_with(Path(pcb_in).read_text(), _seg("fr1", 2, 9)))
        return {"ok": True, "pcb_out": str(out), "unconnected_after": 1,
                "drc_errors_by_type": {}, "vias": 0, "track_mm": 1.0}

    res = engines.route_with_engine(board, "best", out_pcb=tmp_path / "o.kicad_pcb",
                                    fr_route=fr, cli=object(), fr_version="2.5.0",
                                    best_arms=("freerouting", "trouting_then_fr"))
    assert res["engine_chosen"] == "trouting_then_fr"
    assert res["engines"]["trouting_then_fr"]["unconnected"] == 0


def test_best_starts_a_hybrid_from_its_first_routers_arm(tmp_path, board, grader, monkeypatch):
    """Trouting runs once per ``best`` call: ``trouting_then_krt`` finishes the
    ``trouting`` arm's board instead of routing the board again, under the input's rules
    (#1130: without the project KRT routes to its own defaults)."""
    calls: list = []
    board.with_suffix(".kicad_dru").write_text("(version 1)\n")
    _external(monkeypatch, {"trouting": lambda t: _with(t, _seg("t1", 1, 3))}, calls)
    grader.queued["/trouting/board.routed.kicad_pcb"] = {"after": _report(unconnected=["B"])}

    def fake_krt(pcb_in, *, out_pcb, route_nets, **kw):
        assert '"t1"' in Path(pcb_in).read_text()
        assert Path(pcb_in).with_suffix(".kicad_pro").read_text() == "{}"
        assert Path(pcb_in).with_suffix(".kicad_dru").read_text() == "(version 1)\n"
        Path(out_pcb).write_text(_with(Path(pcb_in).read_text(), _seg("k1", 2, 9)))
        return {"ok": True, "pcb_out": str(out_pcb)}

    monkeypatch.setattr(engines, "route_krt", fake_krt)
    res = engines.route_with_engine(board, "best", out_pcb=tmp_path / "o.kicad_pcb",
                                    fr_route=None, cli=object(),
                                    best_arms=("trouting", "trouting_then_krt"))
    assert [c[0] for c in calls] == ["trouting"]
    assert res["engine_chosen"] == "trouting_then_krt"
    assert res["budget"]["first_reused"] is True
