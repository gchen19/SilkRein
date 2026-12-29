"""SR-2186 — a KRT run that cannot finish must not cost ``best`` the whole
timeout, and must not come back empty-handed.

Measured on rp2040_min (40 parts, QFN-56, KRT 0.22.1): ``engine="krt"`` ran to
the 600 s wall in the per-net rescue (26 of 41 candidates) and returned no
board; ``engine="best"`` paid those 600 s beside a ~150 s Freerouting arm.

Hermetic unless marked: the runner is exercised against a stub ``route.py``
that really runs (a python script that writes the board, prints KRT's write
line, and hangs), the engines against faked arms and a fake clock.
"""
from __future__ import annotations

import sys
import textwrap
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.autorouter import engines
from kicad_mcp.autorouter.base import AutorouterResult
from kicad_mcp.autorouter.krt_run import describe_progress, krt_progress, run_streamed
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend

sys.path.insert(0, str(Path(__file__).resolve().parent))

# A log in KRT 0.22.1's own words (trimmed from the rp2040_min run).
_LOG = """\
Building base obstacle map...
[1/55] Routing USB_CONN_DM (id=18)
Route found in 161 iterations, path length: 161
[9/55 (4 failed)] Routing GPIO8 (id=35)
No route found after 5001 iterations (both directions)
[55/55 (35 failed)] Routing GPIO29 (id=60)
Multi-point Phase 3: Routing 82 tap connections
    [5/82] Routing MST edge: pad 12 -> pad 9 (length=6.01mm)
Per-net fine-parameter rescue (#331/#371): 41 candidate net(s)
  Rescuing +1V1 (partial, 4 disconnected parts)
  Rescuing GPIO5 (failed, 2 disconnected parts)
  Rescuing GPIO6 (failed, 2 disconnected parts)
"""


# --------------------------------------------------------------------------
# progress parsing
# --------------------------------------------------------------------------

def test_progress_names_the_phase_and_how_far_each_pass_got():
    p = krt_progress(_LOG)
    assert p["phase"] == "net_rescue"
    # the indented multipoint ``[5/82] Routing MST edge`` is NOT the main pass
    assert p["single_ended"] == {"attempted": 55, "total": 55, "failed": 35,
                                 "last_net": "GPIO29"}
    assert p["net_rescue"] == {"candidates": 41, "attempted": 3, "current": "GPIO6"}
    assert p["board_writes"] == 0
    line = describe_progress(p)
    assert "phase net_rescue" in line and "rescue 3/41 candidates (on GPIO6)" in line
    assert "main pass 55/55 nets (35 failed)" in line


def test_progress_phases_only_move_forward():
    """The final reconciliation re-runs the router and reprints ``[k/n]
    Routing`` lines at column 0 — that must not read as the main pass again."""
    log = _LOG + ("Routing complete\nSuccessfully wrote /x.kicad_pcb\n"
                  "Final reconciliation: retrying 40 incomplete/custody net(s)\n"
                  "[3/40 (1 failed)] Routing GPIO4 (id=31)\n")
    p = krt_progress(log)
    assert p["phase"] == "final_reconcile"
    assert p["final_reconcile"] == {"nets": 40}
    assert p["single_ended"]["attempted"] == 55          # not overwritten by 3/40
    assert p["board_writes"] == 1


# --------------------------------------------------------------------------
# the streamed runner, against a stub route.py that really runs
# --------------------------------------------------------------------------

def _stub(tmp_path: Path, body: str) -> Path:
    script = tmp_path / "stub_route.py"
    script.write_text(textwrap.dedent(body))
    return script


_WRITES_THEN_HANGS = """\
    import sys, time
    out = sys.argv[1]
    print("[1/2] Routing A (id=1)", flush=True)
    open(out, "w").write("(kicad_pcb routed_main_pass)")
    print("Successfully wrote " + out, flush=True)
    print("Final reconciliation: retrying 1 incomplete/custody net(s)", flush=True)
    time.sleep(1.5)                     # KRT's next write is seconds later, not instant
    open(out, "w").write("(kicad_pcb half-writ")    # a write in flight at the kill
    time.sleep(60)
"""

_HANGS_BEFORE_ANY_WRITE = """\
    import sys, time
    print("[1/2] Routing A (id=1)", flush=True)
    print("Per-net fine-parameter rescue (#331/#371): 2 candidate net(s)", flush=True)
    print("  Rescuing A (failed, 2 disconnected parts)", flush=True)
    time.sleep(60)
"""


def test_a_killed_run_puts_back_the_last_board_krt_finished_writing(tmp_path):
    out = tmp_path / "b.kicad_pcb"
    out.write_text("(kicad_pcb unrouted)")
    stub = _stub(tmp_path, _WRITES_THEN_HANGS)
    t0 = time.monotonic()
    run = run_streamed([sys.executable, str(stub), str(out)], timeout_s=3.0,
                       pcb_out=out, cwd=str(tmp_path))
    assert time.monotonic() - t0 < 20                      # the deadline held
    assert run.timed_out and run.returncode is None
    assert run.checkpoints == 1 and run.restored_checkpoint
    # the checkpoint, not the half-written file the kill interrupted
    assert out.read_text() == "(kicad_pcb routed_main_pass)"
    assert run.progress["phase"] == "final_reconcile"
    assert not list(tmp_path.glob(".b.krt_run.*"))         # scratch cleaned up


def test_a_torn_copy_is_never_the_checkpoint(tmp_path):
    """The watcher can look after KRT has started the NEXT write: that copy is
    rejected, so the board put back is a whole one or none at all."""
    from kicad_mcp.autorouter.krt_run import complete_board
    assert complete_board('(kicad_pcb (net 1 "a)b") (segment))\n')
    assert not complete_board("(kicad_pcb (segment)")
    assert not complete_board('(kicad_pcb (net 1 "a)b)')
    out = tmp_path / "b.kicad_pcb"
    out.write_text("(kicad_pcb unrouted)")
    stub = _stub(tmp_path, """\
        import sys, time
        out = sys.argv[1]
        print("Successfully wrote " + out, flush=True)
        open(out, "w").write("(kicad_pcb half-writ")    # torn before we look
        time.sleep(60)
    """)
    run = run_streamed([sys.executable, str(stub), str(out)], timeout_s=3.0,
                       pcb_out=out, cwd=str(tmp_path))
    assert run.timed_out and run.torn_copies == 1 and run.checkpoints == 0
    assert not run.restored_checkpoint


def test_a_run_killed_before_any_write_says_where_it_was(tmp_path):
    out = tmp_path / "b.kicad_pcb"
    out.write_text("(kicad_pcb unrouted)")
    stub = _stub(tmp_path, _HANGS_BEFORE_ANY_WRITE)
    run = run_streamed([sys.executable, str(stub), str(out)], timeout_s=3.0,
                       pcb_out=out, cwd=str(tmp_path))
    assert run.timed_out and not run.restored_checkpoint and run.checkpoints == 0
    assert run.progress["phase"] == "net_rescue"
    assert run.progress["net_rescue"] == {"candidates": 2, "attempted": 1, "current": "A"}


def test_env_knobs_reach_the_run(tmp_path):
    out = tmp_path / "b.kicad_pcb"
    out.write_text("(kicad_pcb)")
    stub = _stub(tmp_path, """\
        import os
        print("RESCUE=" + os.environ.get("KICAD_NET_RESCUE", "unset"))
    """)
    run = run_streamed([sys.executable, str(stub)], timeout_s=30, pcb_out=out,
                       cwd=str(tmp_path), env_extra={"KICAD_NET_RESCUE": "0"})
    assert run.returncode == 0 and not run.timed_out
    assert "RESCUE=0" in run.stdout


# --------------------------------------------------------------------------
# route_pcb: the backend's timeout result
# --------------------------------------------------------------------------

def _stub_checkout(tmp_path: Path, body: str) -> KiCadRoutingToolsBackend:
    """A checkout ``available()`` accepts whose route.py is ``body``."""
    d = tmp_path / "krt"
    (d / "rust_router").mkdir(parents=True)
    (d / "rust_router/grid_router.so").write_text("")
    # the sniffed token rides in a comment, the script itself is ``body``
    (d / "route.py").write_text("# if not args.no_fix_drc_settings:\n"
                                + textwrap.dedent(body))
    return KiCadRoutingToolsBackend(krt_dir=d, python=sys.executable)


def test_route_pcb_returns_the_partial_board_on_a_timeout(tmp_path,
                                                         fake_krt_interpreter_deps_ok):
    pcb = tmp_path / "in.kicad_pcb"
    pcb.write_text("(kicad_pcb unrouted)")
    out = tmp_path / "o" / "out.kicad_pcb"
    b = _stub_checkout(tmp_path, _WRITES_THEN_HANGS)
    res = b.route_pcb(pcb, out, options={"refill": False}, timeout_s=3.0)
    assert res.ok is True, res.reason
    assert res.stats["timed_out"] is True and res.stats["partial"] is True
    assert res.stats["krt_progress"]["phase"] == "final_reconcile"
    assert out.read_text() == "(kicad_pcb routed_main_pass)"


def test_route_pcb_timeout_with_no_board_says_where_it_was_stuck(
        tmp_path, fake_krt_interpreter_deps_ok):
    pcb = tmp_path / "in.kicad_pcb"
    pcb.write_text("(kicad_pcb unrouted)")
    b = _stub_checkout(tmp_path, _HANGS_BEFORE_ANY_WRITE)
    res = b.route_pcb(pcb, tmp_path / "out.kicad_pcb", timeout_s=3.0)
    assert res.ok is False
    assert res.reason.startswith("KRT timed out after 3.0s with no board written")
    assert "phase net_rescue" in res.reason and "rescue 1/2 candidates" in res.reason
    assert res.stats["timed_out"] is True and res.stats["partial"] is False


# --------------------------------------------------------------------------
# route_krt: the no-rescue fallback inside the arm's budget
# --------------------------------------------------------------------------

class _FakeKrt:
    """Records each route_pcb call; answers from ``script`` in order."""
    name, version = "kicad-routing-tools", "0.22.1"

    def __init__(self, script):
        self.script, self.calls = list(script), []

    def available(self):
        return True, None

    def route_pcb(self, pcb_in, pcb_out, *, nets=None, options=None, timeout_s=600.0):
        self.calls.append({"timeout_s": timeout_s, "env": (options or {}).get("krt_env")})
        kind = self.script.pop(0)
        if kind == "timeout_no_board":
            return AutorouterResult(ok=False, backend=self.name, pcb_out=Path(pcb_out),
                                    reason="KRT timed out after Xs with no board written",
                                    stats={"timed_out": True, "partial": False,
                                           "krt_progress": {"phase": "net_rescue"}})
        Path(pcb_out).write_text("(kicad_pcb routed)")
        return AutorouterResult(ok=True, backend=self.name, pcb_out=Path(pcb_out),
                                stats={"timed_out": kind == "partial",
                                       "partial": kind == "partial"})


def _route_krt(tmp_path, fake, timeout_s=600.0, **kw):
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    return engines.route_krt(pcb, out_pcb=tmp_path / "o" / "b.kicad_pcb", krt_backend=fake,
                             timeout_s=timeout_s, verify=False, cli=object(), **kw)


def test_a_timed_out_krt_run_falls_back_to_no_rescue_inside_the_same_budget(tmp_path):
    fake = _FakeKrt(["timeout_no_board", "ok"])
    res = _route_krt(tmp_path, fake, timeout_s=600.0)
    assert [c["timeout_s"] for c in fake.calls] == [420.0, 180.0]     # 70 / 30, sums to 600
    assert fake.calls[0]["env"] is None
    assert fake.calls[1]["env"] == engines.KRT_FALLBACK_ENV
    assert res["ok"] is True and res["timed_out"] is True and res["partial"] is True
    fb = res["timeout_fallback"]
    assert fb["primary_budget_s"] == 420.0 and fb["budget_s"] == 180.0 and fb["ok"] is True
    assert fb["primary_progress"] == {"phase": "net_rescue"}
    assert any("PARTIAL board" in w for w in res["warnings"])


def test_a_finished_or_checkpointed_run_needs_no_fallback(tmp_path):
    fake = _FakeKrt(["partial"])
    res = _route_krt(tmp_path, fake)
    assert len(fake.calls) == 1
    assert res["ok"] and res["timed_out"] and res["partial"] and res["timeout_fallback"] is None
    fake = _FakeKrt(["ok"])
    res = _route_krt(tmp_path, fake)
    assert res["ok"] and not res["timed_out"] and not res["partial"]


def test_no_fallback_when_the_reserve_would_be_too_small_to_route(tmp_path):
    fake = _FakeKrt(["timeout_no_board"])
    res = _route_krt(tmp_path, fake, timeout_s=150.0)      # 30 % = 45 s < 60 s floor
    assert [c["timeout_s"] for c in fake.calls] == [150.0]
    assert res["ok"] is False and res["stage"] == "krt_timed_out" and res["timed_out"]
    fake = _FakeKrt(["timeout_no_board"])
    _route_krt(tmp_path, fake, timeout_fallback=False)
    assert [c["timeout_s"] for c in fake.calls] == [600.0]


def test_both_runs_timing_out_is_ok_false_naming_both(tmp_path):
    fake = _FakeKrt(["timeout_no_board", "timeout_no_board"])
    res = _route_krt(tmp_path, fake)
    assert res["ok"] is False and res["stage"] == "krt_timed_out"
    assert "no-rescue fallback" in res["reason"] and res["timeout_fallback"]["ok"] is False


# --------------------------------------------------------------------------
# best: the KRT arms' budget, from the Freerouting arm's wall
# --------------------------------------------------------------------------

def _graded(pcb_out: Path, unconnected: int, **extra) -> dict:
    pcb_out.parent.mkdir(parents=True, exist_ok=True)
    pcb_out.write_text("(kicad_pcb)")
    return {"ok": True, "pcb_out": str(pcb_out), "unconnected_after": unconnected,
            "drc_errors_by_type": {}, "drc_after": {"unconnected_items": [{}] * unconnected,
                                                    "violations": []},
            "vias": 0, "track_mm": 0.0, **extra}


@pytest.fixture
def clock(monkeypatch):
    now = SimpleNamespace(t=1000.0)
    monkeypatch.setattr(time, "time", lambda: now.t)
    return now


def _best(tmp_path, monkeypatch, clock, *, fr_secs, fr_graded=True, krt_kind="ok",
          arms=("freerouting", "krt", "krt_then_fr"), timeout_s=600.0, fr_version=None,
          real_krt_then_fr=False):
    seen: dict[str, float] = {}
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text("(kicad_pcb)")

    def fake_fr(pcb_in, out, t=None):
        clock.t += fr_secs
        return _graded(Path(out), 2) if fr_graded else {"ok": False, "reason": "no jar"}

    def fake_krt(pcb_in, *, out_pcb, timeout_s, **kw):
        seen["krt"] = timeout_s
        if krt_kind == "timeout":
            clock.t += timeout_s
            return {"ok": False, "engine": "krt", "timed_out": True, "stage": "krt_timed_out",
                    "reason": "KRT timed out"}
        return _graded(Path(out_pcb), 5)

    def fake_ktf(pcb_in, *, out_pcb, timeout_s, **kw):
        seen["krt_then_fr"] = timeout_s
        return _graded(Path(out_pcb), 4)

    monkeypatch.setattr(engines, "route_krt", fake_krt)
    if not real_krt_then_fr:
        monkeypatch.setattr(engines, "route_krt_then_fr", fake_ktf)
    monkeypatch.setattr(engines, "KiCadCli", object)
    res = engines.route_with_engine(pcb, "best", out_pcb=tmp_path / "o" / "b.kicad_pcb",
                                    fr_route=fake_fr, best_arms=arms, timeout_s=timeout_s,
                                    fr_version=fr_version)
    return res, seen


def test_best_that_ran_out_of_time_with_no_board_says_so(tmp_path, monkeypatch, clock):
    res, _ = _best(tmp_path, monkeypatch, clock, fr_secs=9.0, fr_graded=False, krt_kind="timeout",
                   arms=("freerouting", "krt"))
    assert (res["ok"], res["timed_out"]) == (False, True)


@pytest.mark.parametrize("fr_secs,timeout_s,budget", [
    (80.0, 600.0, 240.0),     # 3 x 80 = 240
    (90.0, 600.0, 270.0),     # 3 x 90
    (150.0, 600.0, 300.0),    # rp2040_min idle: 3 x 150 = 450, capped at half of 600
    (593.0, 600.0, 300.0),    # rp2040_min at load ~35: the cap, not the whole timeout
    (10.0, 600.0, 240.0),     # a fast FR arm: the floor, room for KRT's rescue
    (150.0, 300.0, 240.0),    # half of 300 is below the floor: the floor
    (10.0, 200.0, 200.0),     # ... but never more than timeout_s
])
def test_krt_arms_get_three_times_the_freerouting_wall_within_bounds(
        tmp_path, monkeypatch, clock, fr_secs, timeout_s, budget):
    res, seen = _best(tmp_path, monkeypatch, clock, fr_secs=fr_secs, timeout_s=timeout_s)
    assert seen == {"krt": budget, "krt_then_fr": budget}
    b = res["arm_budgets"]
    assert b["freerouting"]["budget_s"] == timeout_s and b["freerouting"]["cut"] is False
    assert b["krt"]["budget_s"] == budget and b["krt"]["cut"] is (budget < timeout_s)
    assert f"freerouting wall {fr_secs:g}s" in b["krt"]["rule"]
    assert res["engines"]["krt"]["budget_s"] == budget            # the census row says so
    assert res["engines"]["freerouting"]["wall_s"] == fr_secs
    assert res["engine_chosen"] == "freerouting"


def test_no_graded_freerouting_arm_means_the_full_timeout(tmp_path, monkeypatch, clock):
    _, seen = _best(tmp_path, monkeypatch, clock, fr_secs=5.0, fr_graded=False)
    assert seen["krt"] == 600.0
    res, seen = _best(tmp_path, monkeypatch, clock, fr_secs=5.0, arms=("krt", "freerouting"))
    assert seen["krt"] == 600.0                                  # KRT ran first
    assert "no graded freerouting arm" in res["arm_budgets"]["krt"]["rule"]


def test_krt_then_fr_is_skipped_when_the_krt_arm_already_timed_out(tmp_path, monkeypatch,
                                                                    clock):
    res, seen = _best(tmp_path, monkeypatch, clock, fr_secs=150.0, krt_kind="timeout")
    assert "krt_then_fr" not in seen                              # not paid twice
    row = res["engines"]["krt_then_fr"]
    assert row["skipped"] is True and row["stage"] == "skipped_krt_timed_out"
    assert res["engines"]["krt"]["timed_out"] is True
    assert res["arm_budgets"]["krt"]["wall_s"] == 300.0
    assert res["engine_chosen"] == "freerouting"
    # FR 150 s + KRT 300 s, not FR + 600 + 600
    assert sum(b.get("wall_s") or 0 for b in res["arm_budgets"].values()) == 450.0


def test_an_unfit_jar_still_refuses_krt_then_fr_by_its_own_reason(tmp_path, monkeypatch,
                                                                    clock):
    """On the 2.2.4 jar the arm refuses for the jar, before any KRT — that
    reason (with its fix) stays in the census rather than the timeout skip."""
    res, _ = _best(tmp_path, monkeypatch, clock, fr_secs=150.0, krt_kind="timeout",
                   fr_version="2.2.4", real_krt_then_fr=True)
    assert res["engines"]["krt_then_fr"]["stage"] == "fr_unfit_for_locked_copper"


# --------------------------------------------------------------------------
# live
# --------------------------------------------------------------------------

@pytest.mark.krt
def test_live_krt_cut_short_reports_the_cut(tmp_path):
    """The pinned KRT on a toy, cut at 0.5 s: whatever phase it was in, the
    result says it timed out and either hands back the board it had written or
    says where it was — never the bare 'timed out' of before SR-2186."""
    from tests.conftest import require_krt
    require_krt()
    from kicad_mcp.authoring.pcb import toys
    b = toys.build_toy("decap_ladder", tmp_path / "toy")
    res = engines.route_krt(b.pcb, out_pcb=tmp_path / "r" / "t.kicad_pcb", timeout_s=0.5)
    assert res["timed_out"] is True
    assert res["timeout_fallback"] is None                         # 0.15 s reserve < floor
    if res["ok"]:
        assert res["partial"] is True and "unconnected_after" in res
    else:
        assert res["stage"] == "krt_timed_out"
        assert "with no board written (phase" in res["reason"]
        assert res["krt_progress"] is not None


@pytest.mark.freerouting
def test_live_best_budgets_the_krt_arm_from_the_freerouting_wall(tmp_path):
    from tests.conftest import require_krt
    require_krt()
    from kicad_mcp.authoring.pcb import toys
    from kicad_mcp.tools import routing as R
    fn = getattr(R.autoroute, "fn", R.autoroute)
    b = toys.build_toy("decap_ladder", tmp_path / "toy")
    timeout = 300.0
    res = fn(str(b.pcb), out_pcb=str(tmp_path / "routed.kicad_pcb"), engine="best",
             timeout_s=timeout)
    budgets = res["arm_budgets"]
    fr_wall = budgets["freerouting"]["wall_s"]
    want = round(min(timeout, max(engines.KRT_ARM_MIN_S,
                                  min(engines.KRT_ARM_FR_MULT * fr_wall,
                                      engines.KRT_ARM_MAX_SHARE * timeout))), 1)
    assert budgets["krt"]["budget_s"] == want
    assert budgets["krt"]["wall_s"] <= want + 60                  # grading on top
    assert res["engines"]["krt"]["budget_s"] == want
    assert res["engine_chosen"] in res["engines"]
