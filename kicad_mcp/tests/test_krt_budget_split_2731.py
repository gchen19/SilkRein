"""SR-2731 — the 70/30 primary/fallback split follows the main pass's own speed.

With SR-2566 the full-effort KRT run takes the checkpoint stop and writes its
board before the kill, so the 30 % fallback reserve mostly went unused: on
``bga_2549/bga216_stm32f429_sdram`` (``timeout_s=900``) the full run wrote a
partial board at 608 s and the 270 s reserve was never spent, while the main
pass itself was over in 36 s. Now the full run starts on its 630 s, and the
moment its main pass ends the reserve shrinks to what a fallback of that main
pass needs (``KRT_FALLBACK_MAIN_PASS_MULT`` x ``main_pass_s``, at least
``KRT_FALLBACK_MIN_S``); the full run's deadline and its stop move out by the
difference. A main pass slow enough to need the whole reserve keeps the 70/30.

Hermetic: the sizing rule, the runner against a stub ``route.py`` that really
runs, ``route_pcb`` against a stub checkout, ``route_krt`` against a fake
backend. The real-board before/after is in the PR, not here.
"""
from __future__ import annotations

import sys
import textwrap
import time
from pathlib import Path

import pytest

from kicad_mcp.autorouter import engines, krt_run
from kicad_mcp.autorouter.base import AutorouterResult
from kicad_mcp.autorouter.krt_run import extended_budget_s, run_streamed
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend

_BGA216 = {"total_s": 900.0, "keep_min_s": 60.0, "keep_mult": 3.0}


# --------------------------------------------------------------------------
# the sizing rule
# --------------------------------------------------------------------------

@pytest.mark.parametrize(("main_pass_s", "budget"), [
    (36.0, 792.0),     # bga216 at SR-2730: 3 x 36 = 108 s kept back, not 270
    (11.0, 840.0),     # the 11-19 pin: the 60 s floor is what is kept
    (20.0, 840.0),     # 60 s floor still
    (89.0, 633.0),     # just under 0.1 x timeout_s: 3 s more
    (90.0, None),      # 3 x 90 = 270: the whole reserve is needed, no change
    (200.0, None),     # a slow main pass keeps the 70/30
])
def test_the_reserve_kept_back_is_three_main_passes_at_least_a_minute(main_pass_s, budget):
    assert extended_budget_s(_BGA216, main_pass_s, 630.0) == budget


def test_no_spec_or_no_main_pass_moves_nothing():
    assert extended_budget_s(None, 10.0, 630.0) is None
    assert extended_budget_s({}, 10.0, 630.0) is None
    assert extended_budget_s(_BGA216, None, 630.0) is None
    # never SHORTER than the run started with, whatever the spec says
    assert extended_budget_s({"total_s": 500.0, "keep_min_s": 0.0}, 1.0, 630.0) is None


# --------------------------------------------------------------------------
# the runner: the deadline (and the stop) move once, at the main pass's end
# --------------------------------------------------------------------------

def _stub(tmp_path: Path, body: str) -> Path:
    script = tmp_path / "stub_route.py"
    script.write_text(textwrap.dedent(body))
    return script


#: ``MAIN_PASS_S`` seconds of main pass, then a late phase that only ends on
#: the stop file (written board, exit 0) or the kill.
_LATE_PHASE = """\
    import os, sys, time
    out, stop = sys.argv[1], os.environ.get("KICAD_STOP_FILE")
    time.sleep(float(sys.argv[2]))
    print("[64/64 (8 failed)] Routing CC2 (id=10)", flush=True)
    print("Multi-point Phase 3: Routing 141 tap connections", flush=True)
    for i in range(600):
        if stop and os.path.exists(stop):
            print("CHECKPOINT STOP (KICAD_STOP_FILE): " + stop + " exists before the "
                  "net rescue; skipping the remaining passes and writing the board as-is",
                  flush=True)
            open(out, "w").write("(kicad_pcb late)")
            print("Successfully wrote " + out, flush=True)
            sys.exit(0)
        time.sleep(0.1)
"""


def _run(tmp_path, main_pass_s, **kw):
    out = tmp_path / "b.kicad_pcb"
    out.write_text("(kicad_pcb unrouted)")
    t0 = time.monotonic()
    run = run_streamed([sys.executable, str(_stub(tmp_path, _LATE_PHASE)), str(out),
                        str(main_pass_s)], pcb_out=out, cwd=str(tmp_path), **kw)
    return run, time.monotonic() - t0, out


def test_a_quick_main_pass_moves_the_kill_out(tmp_path):
    run, wall, _ = _run(tmp_path, 0.0, timeout_s=2.0,
                        extend_budget={"total_s": 5.0, "keep_min_s": 1.0, "keep_mult": 1.0})
    assert run.main_pass_s is not None and run.main_pass_s < 1.0
    assert run.extended_to_s == 4.0 and run.budget_s == 4.0
    assert run.timed_out and wall >= 3.5          # killed at 4 s, not at 2 s
    assert not list(tmp_path.glob(".b.krt_run.*"))


def test_a_slow_main_pass_keeps_the_deadline_it_started_with(tmp_path):
    # 1.5 s main pass x 3 = 4.5 s to keep back, more than the 2 s held: no change
    run, wall, _ = _run(tmp_path, 1.5, timeout_s=3.0,
                        extend_budget={"total_s": 5.0, "keep_min_s": 1.0, "keep_mult": 3.0})
    assert run.main_pass_s is not None and run.extended_to_s is None
    assert run.budget_s == 3.0 and run.timed_out and wall < 4.5


def test_the_stop_moves_with_the_deadline(tmp_path, monkeypatch):
    monkeypatch.setattr(krt_run, "stop_after_s", lambda t: round(t - 1.0, 1))
    run, wall, out = _run(tmp_path, 0.0, timeout_s=2.0, stop_after_s=1.0,
                          extend_budget={"total_s": 5.0, "keep_min_s": 1.0,
                                         "keep_mult": 1.0})
    assert run.extended_to_s == 4.0 and run.stop_due_s == 3.0
    assert run.stop_requested_s >= 3.0           # past the 2 s it started with
    assert run.stopped and not run.timed_out and wall < 4.5
    assert out.read_text() == "(kicad_pcb late)"


def test_no_extension_once_the_stop_is_already_touched(tmp_path):
    """A stop touched before the main pass ends means the run is writing:
    a later main-pass line moves nothing."""
    w = krt_run._Watcher(tmp_path / "l", tmp_path / "b", tmp_path / "c", 0.1,
                         budget_s=2.0, extend_budget={"total_s": 5.0})
    w.stop_requested_s, w.main_pass_s = 1.0, 0.5
    w.maybe_extend()
    assert w.budget_s == 2.0 and w.extended_to_s is None and w.extend_budget is None


def test_without_extend_budget_the_run_is_the_plain_subprocess_run(tmp_path, monkeypatch):
    seen = []
    real = krt_run.subprocess.run
    monkeypatch.setattr(krt_run.subprocess, "run",
                        lambda *a, **k: seen.append(k["timeout"]) or real(*a, **k))
    run, _, _ = _run(tmp_path, 0.0, timeout_s=1.0)
    assert seen == [1.0] and run.timed_out and run.extended_to_s is None
    assert run.budget_s == 1.0


# --------------------------------------------------------------------------
# route_pcb: the option reaches the runner and the report
# --------------------------------------------------------------------------

def _stub_checkout(tmp_path: Path, body: str) -> KiCadRoutingToolsBackend:
    d = tmp_path / "krt"
    (d / "rust_router").mkdir(parents=True)
    (d / "rust_router/grid_router.so").write_text("")
    (d / "route.py").write_text("# if not args.no_fix_drc_settings:\n"
                                + textwrap.dedent(body))
    return KiCadRoutingToolsBackend(krt_dir=d, python=sys.executable)


_QUICK_MAIN_PASS_THEN_HANG = """\
    import time
    print("[2/2] Routing A (id=1)", flush=True)
    print("Multi-point Phase 3: Routing 3 tap connections", flush=True)
    time.sleep(60)
"""


def test_route_pcb_reports_the_extended_deadline(tmp_path, fake_krt_interpreter_deps_ok):
    pcb = tmp_path / "in.kicad_pcb"
    pcb.write_text("(kicad_pcb unrouted)")
    b = _stub_checkout(tmp_path, _QUICK_MAIN_PASS_THEN_HANG)
    res = b.route_pcb(pcb, tmp_path / "out.kicad_pcb",
                      options={"refill": False, "extend_budget": {
                          "total_s": 4.0, "keep_min_s": 1.0, "keep_mult": 1.0}},
                      timeout_s=2.0)
    assert res.ok is False and res.stats["timed_out"] is True
    assert res.reason.startswith("KRT timed out after 3.0s with no board written")
    stop = res.stats["checkpoint_stop"]
    assert stop["extended_to_s"] == 3.0 and stop["main_pass_s"] is not None
    assert stop["requested_s"] is None        # no stop was asked for


# --------------------------------------------------------------------------
# route_krt: the split it asks for, and the fallback gets what is left
# --------------------------------------------------------------------------

class _FakeKrt:
    name, version = "kicad-routing-tools", "0.22.1"

    def __init__(self, script):
        self.script, self.calls = list(script), []

    def available(self):
        return True, None

    def route_pcb(self, pcb_in, pcb_out, *, nets=None, options=None, timeout_s=600.0):
        self.calls.append({"timeout_s": timeout_s, "options": dict(options or {})})
        kind, extended = self.script.pop(0)
        stop = {"stop_after_s": 713.0, "requested_s": 713.1, "stopped": kind == "stopped",
                "before": "the terminal escalation", "main_pass_s": 36.0,
                "extended_to_s": extended}
        if kind == "killed":
            return AutorouterResult(ok=False, backend=self.name, pcb_out=Path(pcb_out),
                                    reason="KRT timed out after Xs with no board written",
                                    stats={"timed_out": True, "partial": False,
                                           "krt_progress": {"phase": "multipoint_taps"},
                                           "checkpoint_stop": stop})
        Path(pcb_out).write_text("(kicad_pcb routed)")
        return AutorouterResult(ok=True, backend=self.name, pcb_out=Path(pcb_out),
                                stats={"timed_out": kind == "stopped",
                                       "partial": kind == "stopped",
                                       "checkpoint_stop": stop})


def _route_krt(tmp_path, fake, timeout_s=900.0, **kw):
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    return engines.route_krt(pcb, out_pcb=tmp_path / "o" / "b.kicad_pcb", krt_backend=fake,
                             timeout_s=timeout_s, verify=False, cli=object(), **kw)


def test_the_full_run_may_take_the_reserve_its_main_pass_does_not_need(tmp_path):
    fake = _FakeKrt([("stopped", 792.0)])
    res = _route_krt(tmp_path, fake)
    (call,) = fake.calls
    assert call["timeout_s"] == 630.0                    # it still STARTS on 70 %
    assert call["options"]["extend_budget"] == {
        "total_s": 900.0, "keep_min_s": engines.KRT_FALLBACK_MIN_S,
        "keep_mult": engines.KRT_FALLBACK_MAIN_PASS_MULT}
    assert res["ok"] and res["partial"] and res["timeout_fallback"] is None
    assert res["budget_split"] == {"primary_s": 792.0, "reserve_s": 108.0,
                                   "planned_primary_s": 630.0, "extended": True,
                                   "main_pass_s": 36.0}


def test_a_fallback_after_an_extended_run_gets_what_is_left_of_timeout_s(tmp_path):
    fake = _FakeKrt([("killed", 792.0), ("stopped", None)])
    res = _route_krt(tmp_path, fake)
    assert [c["timeout_s"] for c in fake.calls] == [630.0, 108.0]   # sums to 900
    assert "extend_budget" not in fake.calls[1]["options"]           # the fallback is fixed
    assert fake.calls[1]["options"]["checkpoint_stop"] == "main_pass"
    fb = res["timeout_fallback"]
    assert fb["primary_budget_s"] == 792.0 and fb["budget_s"] == 108.0
    assert "cut at 792.0s" in fb["why"] and "108.0s reserve" in fb["why"]


def test_an_unextended_run_keeps_the_70_30_split(tmp_path):
    fake = _FakeKrt([("killed", None), ("stopped", None)])
    res = _route_krt(tmp_path, fake)
    assert [c["timeout_s"] for c in fake.calls] == [630.0, 270.0]
    assert res["budget_split"]["extended"] is False
    assert res["budget_split"]["reserve_s"] == 270.0


def test_no_reserve_means_nothing_to_give_back(tmp_path):
    fake = _FakeKrt([("ok", None)])
    res = _route_krt(tmp_path, fake, timeout_s=150.0)    # 45 s < the 60 s floor
    assert fake.calls[0]["timeout_s"] == 150.0
    assert "extend_budget" not in fake.calls[0]["options"]
    assert res["budget_split"]["reserve_s"] == 0.0
    fake = _FakeKrt([("ok", None)])
    _route_krt(tmp_path, fake, timeout_fallback=False)
    assert "extend_budget" not in fake.calls[0]["options"]
