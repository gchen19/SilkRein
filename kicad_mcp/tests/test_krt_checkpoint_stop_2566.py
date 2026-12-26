"""SR-2566 — a KRT run cut in a late phase hands back the board it has.

Measured on the 50-part TFBGA-216 board (``bga_2549/bga216_stm32f429_sdram``):
``autoroute(engine="krt", timeout_s=900)`` ran 901 s and returned no board.
The main pass had routed 56 of 64 nets; both the full run and its no-rescue
fallback were killed in the multi-point taps, before KRT's only board write.
Now each run is handed ``KICAD_STOP_FILE`` and the file is touched a grace
before the deadline; the pinned KRT checks it at every phase boundary and
between nets of the late passes, then writes.

Hermetic: the runner against a stub ``route.py`` that really runs and really
polls the stop file; the engine against a fake backend. The real board is the
``slow`` + ``krt`` repro at the bottom, under a 300 s budget since SR-2915.
"""
from __future__ import annotations

import json
import os
import sys
import textwrap
import time
from pathlib import Path

import pytest

from kicad_mcp.autorouter import engines, krt_run
from kicad_mcp.autorouter.base import AutorouterResult
from kicad_mcp.autorouter.krt_run import describe_progress, krt_progress, run_streamed
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend

# KRT's own words: the SE-loop stop (0.22.1) and the late-phase stop (our KRT patch, SR-2566).
_SE_STOP = ("CHECKPOINT STOP (KICAD_STOP_FILE): /t/s exists; writing partial board\n")
_LATE_STOP = ("CHECKPOINT STOP (KICAD_STOP_FILE): /t/s exists before the multi-point "
              "taps (Phase 3); skipping the remaining passes and writing the board as-is\n")
# ...and from inside the plane finalize (the same patch): its
# nested sub-runs' SE loop names the finalize instead of printing the bare form,
# which read as a main-pass stop. On bga216 the stop landed in the finalize's
# GND pad repair, which polled nothing, so the run was killed (nightly 11-27).
_FINALIZE_STOP = ("CHECKPOINT STOP (KICAD_STOP_FILE): /t/s exists before the plane "
                  "finalize's next net; writing partial board\n")


def test_progress_reads_both_kinds_of_checkpoint_stop():
    p = krt_progress("[3/64] Routing A (id=1)\n" + _SE_STOP)
    assert p["checkpoint_stop"] == {"before": "the next main-pass net"}
    p = krt_progress("[64/64 (8 failed)] Routing A (id=1)\nMulti-point Phase 3: Routing "
                     "141 tap connections\n" + _LATE_STOP + "Successfully wrote /x\n")
    assert p["checkpoint_stop"] == {"before": "the multi-point taps (Phase 3)"}
    assert p["board_writes"] == 1
    assert "checkpoint stop before the multi-point taps (Phase 3)" in describe_progress(p)
    p = krt_progress("[64/64 (8 failed)] Routing A (id=1)\nPlane finalize (#562): repairing "
                     "1 zone net(s) in-run: GND\n" + _FINALIZE_STOP + _SE_STOP)
    assert p["checkpoint_stop"] == {"before": "the plane finalize's next net"}
    assert krt_progress("[1/2] Routing A (id=1)\n")["checkpoint_stop"] is None


def test_a_bare_stop_in_the_final_reconciliation_is_not_a_main_pass_stop():
    # The final reconciliation re-runs batch_route, whose own SE loop prints the
    # bare stop line. Read as "the next main-pass net", a stop taken there failed
    # the bga216 late-phase check on a run whose main pass had ended (heavy
    # nightly 12-11: stop at 216 s, main_pass_s < requested_s).
    p = krt_progress("[64/64 (8 failed)] Routing A (id=1)\nRouting complete\n"
                     "Final reconciliation: retrying 3 failed net(s)\n"
                     "[1/3] Routing B (id=2)\n" + _SE_STOP)
    assert p["phase"] == "final_reconcile"
    assert p["checkpoint_stop"] == {"before": "the next net of a sub-run in final_reconcile"}


def test_the_stop_is_a_grace_before_the_deadline():
    # 10 % of the budget, at least 20 s, at most 120 s; none under 60 s
    assert krt_run.stop_after_s(630.0) == 567.0
    assert krt_run.stop_after_s(270.0) == 243.0
    assert krt_run.stop_after_s(100.0) == 80.0
    assert krt_run.stop_after_s(3000.0) == 2880.0
    assert krt_run.stop_after_s(59.0) is None
    assert krt_run.stop_after_s(3.0) is None


# --------------------------------------------------------------------------
# the runner, against a stub route.py that polls the stop file like KRT
# --------------------------------------------------------------------------

#: Main pass done, then a long multi-point phase that checks the stop file
#: between nets; on the stop it writes the board and exits 0 — like the patched KRT.
_HONOURS_STOP = """\
    import os, sys, time
    out, stop = sys.argv[1], os.environ.get("KICAD_STOP_FILE")
    print("[64/64 (8 failed)] Routing CC2 (id=10)", flush=True)
    print("Multi-point Phase 3: Routing 141 tap connections", flush=True)
    for i in range(600):
        if stop and os.path.exists(stop):
            print("CHECKPOINT STOP (KICAD_STOP_FILE): " + stop + " exists before the "
                  "net rescue; skipping the remaining passes and writing the board as-is",
                  flush=True)
            open(out, "w").write("(kicad_pcb main_pass_and_some_taps)")
            print("Successfully wrote " + out, flush=True)
            sys.exit(0)
        time.sleep(0.1)
    sys.exit(0)
"""

#: KRT 0.22.1: the stop file is not read after the main pass, so the kill wins.
_IGNORES_STOP = """\
    import time
    print("[64/64 (8 failed)] Routing CC2 (id=10)", flush=True)
    print("Multi-point Phase 3: Routing 141 tap connections", flush=True)
    time.sleep(60)
"""


def _stub(tmp_path: Path, body: str) -> Path:
    script = tmp_path / "stub_route.py"
    script.write_text(textwrap.dedent(body))
    return script


def test_a_run_past_its_main_pass_takes_the_stop_and_writes(tmp_path):
    out = tmp_path / "b.kicad_pcb"
    out.write_text("(kicad_pcb unrouted)")
    t0 = time.monotonic()
    run = run_streamed([sys.executable, str(_stub(tmp_path, _HONOURS_STOP)), str(out)],
                       timeout_s=30.0, pcb_out=out, cwd=str(tmp_path), stop_after_s=1.0)
    assert time.monotonic() - t0 < 15                    # it did not wait for the kill
    assert run.stopped and not run.timed_out and run.returncode == 0
    assert 1.0 <= run.stop_requested_s < 5
    assert run.main_pass_s is not None and run.main_pass_s < run.stop_requested_s
    assert out.read_text() == "(kicad_pcb main_pass_and_some_taps)"
    assert run.progress["checkpoint_stop"] == {"before": "the net rescue"}
    assert not list(tmp_path.glob(".b.krt_run.*"))       # stop file cleaned up too


def test_a_main_pass_stop_is_touched_the_moment_the_main_pass_ends(tmp_path):
    """The fallback's mode: no waiting for the deadline — the main pass's
    board is what it is for."""
    out = tmp_path / "b.kicad_pcb"
    out.write_text("(kicad_pcb unrouted)")
    t0 = time.monotonic()
    run = run_streamed([sys.executable, str(_stub(tmp_path, _HONOURS_STOP)), str(out)],
                       timeout_s=60.0, pcb_out=out, cwd=str(tmp_path),
                       stop_after_s=50.0, stop_on_main_pass=True)
    assert time.monotonic() - t0 < 20
    assert run.stopped and run.stop_requested_s < 10
    assert run.stop_requested_s >= run.main_pass_s
    assert out.read_text() == "(kicad_pcb main_pass_and_some_taps)"


def test_the_main_pass_end_is_read_off_krts_own_lines():
    from kicad_mcp.autorouter.krt_run import _AFTER_MAIN_PASS
    # the lines KRT 0.22.1 prints right after the last [k/n] Routing line
    for line in ("[REROUTE 65/78 (8 failed)] Re-routing ripped net PA0",
                 "Sync pcb_data: 1869 -> 6 (kept stubs) -> 1869 (after adding 1863)",
                 "Multi-point Phase 3: Routing 141 tap connections"):
        assert any(tok in line for tok in _AFTER_MAIN_PASS), line
    # ...and none of the main pass's own lines
    for line in ("[64/64 (8 failed)] Routing CC2 (id=10)",
                 "  Multi-point net Phase 1: routing longest MST edge (pads 1 and 3)",
                 "  Ripping up PA0 to retry...", "  REROUTE SUCCESS: 15 segments"):
        assert not any(tok in line for tok in _AFTER_MAIN_PASS), line


def test_a_krt_that_ignores_the_stop_is_still_killed_at_the_deadline(tmp_path):
    out = tmp_path / "b.kicad_pcb"
    out.write_text("(kicad_pcb unrouted)")
    run = run_streamed([sys.executable, str(_stub(tmp_path, _IGNORES_STOP)), str(out)],
                       timeout_s=3.0, pcb_out=out, cwd=str(tmp_path), stop_after_s=1.0)
    assert run.timed_out and not run.stopped and run.stop_requested_s is not None
    assert not run.restored_checkpoint


def test_no_stop_file_without_stop_after_s(tmp_path):
    out = tmp_path / "b.kicad_pcb"
    out.write_text("(kicad_pcb)")
    stub = _stub(tmp_path, """\
        import os
        print("STOP=" + os.environ.get("KICAD_STOP_FILE", "unset"))
    """)
    env_before = os.environ.get("KICAD_STOP_FILE")
    run = run_streamed([sys.executable, str(stub)], timeout_s=30, pcb_out=out,
                       cwd=str(tmp_path))
    assert "STOP=unset" in run.stdout or env_before is not None
    assert run.stop_requested_s is None and not run.stopped


# --------------------------------------------------------------------------
# route_pcb: a stopped run is a PARTIAL board, graded like any other
# --------------------------------------------------------------------------

def _stub_checkout(tmp_path: Path, body: str) -> KiCadRoutingToolsBackend:
    d = tmp_path / "krt"
    (d / "rust_router").mkdir(parents=True)
    (d / "rust_router/grid_router.so").write_text("")
    (d / "route.py").write_text("# if not args.no_fix_drc_settings:\n"
                                + textwrap.dedent(body))
    return KiCadRoutingToolsBackend(krt_dir=d, python=sys.executable)


def test_route_pcb_returns_the_stopped_runs_board_as_partial(
        tmp_path, monkeypatch, fake_krt_interpreter_deps_ok):
    monkeypatch.setattr(krt_run, "stop_after_s", lambda t: 1.0)
    pcb = tmp_path / "in.kicad_pcb"
    pcb.write_text("(kicad_pcb unrouted)")
    out = tmp_path / "o" / "out.kicad_pcb"
    b = _stub_checkout(tmp_path, _HONOURS_STOP)
    res = b.route_pcb(pcb, out, options={"refill": False, "checkpoint_stop": True},
                      timeout_s=30.0)
    assert res.ok is True, res.reason
    assert res.stats["timed_out"] is True and res.stats["partial"] is True
    stop = res.stats["checkpoint_stop"]
    assert stop["stopped"] is True and stop["stop_after_s"] == 1.0
    assert stop["before"] == "the net rescue" and stop["main_pass_s"] is not None
    assert res.stats["krt_progress"]["phase"] == "multipoint_taps"
    assert out.read_text() == "(kicad_pcb main_pass_and_some_taps)"


def test_route_pcb_asks_for_no_stop_unless_told(tmp_path, monkeypatch,
                                               fake_krt_interpreter_deps_ok):
    seen = []
    monkeypatch.setattr(krt_run, "stop_after_s", lambda t: seen.append(t) or 1.0)
    pcb = tmp_path / "in.kicad_pcb"
    pcb.write_text("(kicad_pcb unrouted)")
    b = _stub_checkout(tmp_path, """\
        import os, sys
        open(sys.argv[2] if len(sys.argv) > 2 else "x", "a").close()
        print("STOP=" + os.environ.get("KICAD_STOP_FILE", "unset"))
    """)
    res = b.route_pcb(pcb, tmp_path / "out.kicad_pcb", options={"refill": False},
                      timeout_s=30.0)
    assert seen == []
    assert res.stats.get("checkpoint_stop") is None


# --------------------------------------------------------------------------
# route_krt: both runs ask for the stop, and the result says which board it is
# --------------------------------------------------------------------------

class _FakeKrt:
    name, version = "kicad-routing-tools", "0.22.1"

    def __init__(self, script):
        self.script, self.calls = list(script), []

    def available(self):
        return True, None

    def route_pcb(self, pcb_in, pcb_out, *, nets=None, options=None, timeout_s=600.0):
        self.calls.append({"timeout_s": timeout_s, "options": dict(options or {})})
        kind = self.script.pop(0)
        if kind == "killed":
            return AutorouterResult(ok=False, backend=self.name, pcb_out=Path(pcb_out),
                                    reason="KRT timed out after Xs with no board written",
                                    stats={"timed_out": True, "partial": False,
                                           "krt_progress": {"phase": "multipoint_taps"}})
        Path(pcb_out).write_text("(kicad_pcb routed)")
        stop = {"stop_after_s": 567.0, "requested_s": 567.2, "stopped": True,
                "before": "the multi-point taps (Phase 3)", "main_pass_s": 212.0}
        return AutorouterResult(ok=True, backend=self.name, pcb_out=Path(pcb_out),
                                stats={"timed_out": True, "partial": True,
                                       "krt_progress": {"phase": "multipoint_taps"},
                                       "checkpoint_stop": stop})


def _route_krt(tmp_path, fake, timeout_s=900.0, **kw):
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    return engines.route_krt(pcb, out_pcb=tmp_path / "o" / "b.kicad_pcb", krt_backend=fake,
                             timeout_s=timeout_s, verify=False, cli=object(), **kw)


def test_route_krt_asks_for_the_stop_and_a_stopped_run_needs_no_fallback(tmp_path):
    fake = _FakeKrt(["stopped"])
    res = _route_krt(tmp_path, fake)
    assert len(fake.calls) == 1 and fake.calls[0]["options"]["checkpoint_stop"] is True
    assert fake.calls[0]["timeout_s"] == 630.0
    assert res["ok"] and res["timed_out"] and res["partial"]
    assert res["timeout_fallback"] is None
    assert res["checkpoint_stop"]["before"] == "the multi-point taps (Phase 3)"
    (warning,) = [w for w in res["warnings"] if "PARTIAL" in w]
    assert "checkpoint stop at 567.2s, before the multi-point taps (Phase 3)" in warning


def test_the_fallback_asks_for_the_stop_too(tmp_path):
    fake = _FakeKrt(["killed", "stopped"])
    res = _route_krt(tmp_path, fake)
    assert [c["timeout_s"] for c in fake.calls] == [630.0, 270.0]
    assert fake.calls[0]["options"]["checkpoint_stop"] is True
    assert fake.calls[1]["options"]["checkpoint_stop"] == "main_pass"
    assert fake.calls[1]["options"]["krt_env"] == engines.KRT_FALLBACK_ENV
    assert res["ok"] and res["partial"]
    assert res["timeout_fallback"]["checkpoint_stop"]["stopped"] is True
    assert any("no-rescue fallback run's board, written when KRT took the checkpoint stop"
               in w for w in res["warnings"])


def test_the_stop_can_be_turned_off(tmp_path):
    fake = _FakeKrt(["stopped"])
    _route_krt(tmp_path, fake, krt_options={"checkpoint_stop": False})
    assert fake.calls[0]["options"]["checkpoint_stop"] is False


# --------------------------------------------------------------------------
# the board the issue was filed on (~4 min; run by hand / weekly)
# --------------------------------------------------------------------------

#: SR-2915 — the budget the real-board repro routes under. At the issue's 900 s
#: the KRT pin of 11-19 onward FINISHES bga216 on its own (route_secs 407-446 s
#: on the runner, 558.5 s on a loaded dev box) before the 567 s stop is due, so
#: no stop fires and the test went red on a router that got faster. 300 s puts
#: the stop at 189 s: ~170 s after the main pass ends (11-19 s) and >200 s
#: before a natural finish, so it lands in a late phase on either machine
#: (measured 11-24: taken before the terminal escalation, 203 s total).
_REPRO_BUDGET_S = 300.0

_SPEC = Path(__file__).parent / "datasets/bga_2549/bga216_stm32f429_sdram.spec.json"


@pytest.mark.slow
def test_bga216_krt_returns_a_partial_board_from_a_late_phase_stop(tmp_path):
    from kicad_mcp.authoring import project_builder as pb
    from kicad_mcp.tools import routing
    ok, why = KiCadRoutingToolsBackend().available()
    if not ok:
        pytest.skip(f"KRT not available: {why}")
    spec = json.loads(_SPEC.read_text())
    built = pb.build_project(spec, tmp_path / "b", project_name="bga216", schematic=False,
                             generate_pours=True, pour_power_planes=True, pour_thermal=False)
    t0 = time.time()
    res = routing.autoroute(built["files"]["pcb"], out_pcb=str(tmp_path / "r.kicad_pcb"),
                            timeout_s=_REPRO_BUDGET_S, engine="krt")
    assert time.time() - t0 < _REPRO_BUDGET_S + 60
    assert res["ok"] is True, res.get("reason")
    stop = res["checkpoint_stop"]
    # SR-2915: say WHICH premise broke — a router that finished first, or a stop not taken
    assert stop["requested_s"] is not None, (
        f"KRT finished bga216 in {res.get('route_secs')}s, before the stop was due at "
        f"{stop['stop_after_s']}s — the budget no longer exercises the stop: {stop}")
    assert stop["stopped"] is True, (
        f"stop requested but not taken: {stop} / {res.get('krt_progress')}")
    assert res["partial"] is True and res["timeout_fallback"] is None
    # a LATE-phase stop: the main pass was over when the file was touched
    assert stop["main_pass_s"] is not None and stop["main_pass_s"] < stop["requested_s"]
    assert stop["before"] != "the next main-pass net", stop
    assert isinstance(res["unconnected_after"], int)           # KiCad's DRC counted it
