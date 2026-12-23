"""Issue SR-2191 — a client-aborted openEMS call must not run on as an orphan,
must not be joined by a second solve, and must be visible while it runs.

What the antenna eval measured: the client gave up on a 40 × 90 mm gate after
1800 s of silence, the engine ran on inside the server for 49 more minutes,
the next ``openems_synthesize_ifa`` solved alongside it at half speed each,
and nothing on the surface said a solve was in progress. These tests pin the
four pieces that close it — the per-process solve lock, the ``ABORT``-file
cancel hook, the ``openems_status`` report, and the MCP progress heartbeat —
with fake engines. No solver, no bindings.
"""
from __future__ import annotations

import asyncio
import contextvars
import os
import threading
import time

import anyio
import pytest
from mcp.server.fastmcp import FastMCP

import kicad_mcp.mcp_app as mcp_app
import kicad_mcp.server as server
from kicad_mcp import inflight
from kicad_mcp.openems import health, solve_lock
from kicad_mcp.openems.server import _TOOLS, openems_status
from kicad_mcp.openems.solve_lock import (
    ABORT_FILE,
    SolveAborted,
    engine_run,
    one_solve_at_a_time,
    request_abort,
    snapshot,
)


@pytest.fixture(autouse=True)
def _idle():
    """Every test starts and ends with no solve recorded in this process."""
    solve_lock._STATE["active"] = None
    yield
    solve_lock._STATE["active"] = None


class _FakeFDTD:
    """Stands in for ``openEMS.openEMS``: ``Run`` chdirs into the sim dir the
    way the real binding does (SR-942), records what it was called with, and
    optionally runs a callback mid-"solve" and writes an engine log."""

    def __init__(self, *, during=None, log_text: str = ""):
        self.calls: list[dict] = []
        self.during = during
        self.log_text = log_text

    def Run(self, sim_path, cleanup=False, **kw):  # the binding's own name
        os.chdir(sim_path)
        self.calls.append({"sim_path": sim_path, "cleanup": cleanup, **kw,
                           "abort_present": os.path.exists(ABORT_FILE)})
        if self.during is not None:
            self.during()
        if self.log_text:
            # The real engine writes to fd 1/2, which run_engine_logged
            # redirects into the log; the fake writes the file directly.
            with open(os.path.join(sim_path, "openems_engine.log"), "a") as fh:
                fh.write(self.log_text)


def _hold_solve(name: str, started: threading.Event, release: threading.Event):
    """A decorated tool body that parks until released — the long solve."""
    def tool():
        started.set()
        release.wait(5.0)
        return {"ok": True, "tool": name}
    tool.__name__ = name
    return one_solve_at_a_time(tool)


# --- 1. one solve per process --------------------------------------------------

def test_second_solve_gets_a_busy_reply_not_a_concurrent_run():
    """Acceptance 3: while one engine tool is in flight, a second returns
    ``{ok: False, busy}`` naming the first — it does not start a solve."""
    started, release = threading.Event(), threading.Event()
    first = _hold_solve("first_tool", started, release)
    t = threading.Thread(target=first, daemon=True)
    t.start()
    assert started.wait(2.0)
    try:
        @one_solve_at_a_time
        def second_tool():
            pytest.fail("the second solve must not run")
        res = second_tool()
    finally:
        release.set()
        t.join(5.0)
    assert res["ok"] is False
    assert res["busy"]["tool"] == "first_tool"
    assert "openEMS is busy" in res["error"] and "openems_status" in res["error"]
    assert res["busy"]["elapsed_s"] >= 0
    # And once the first returns, the slot is free again.
    assert snapshot() is None


def test_the_slot_clears_even_when_the_solve_raises():
    @one_solve_at_a_time
    def boom():
        msg = "mesh exploded"
        raise RuntimeError(msg)
    with pytest.raises(RuntimeError):
        boom()
    assert snapshot() is None

    @one_solve_at_a_time
    def fine():
        return {"ok": True}
    assert fine() == {"ok": True}


def test_the_decorator_keeps_name_doc_and_signature():
    """FastMCP reads the schema off ``__wrapped__``; the parity test for
    SR-2183 compares signatures. Neither may see the wrapper."""
    import inspect

    @one_solve_at_a_time
    def solve(pcb_path: str, n_freq: int = 201) -> dict:
        """doc"""
        return {}
    assert solve.__name__ == "solve" and solve.__doc__ == "doc"
    assert list(inspect.signature(solve).parameters) == ["pcb_path", "n_freq"]


def test_every_engine_running_tool_is_serialised_and_the_pure_ones_are_not():
    flagged = {f.__name__ for f in _TOOLS if getattr(f, "one_solve_at_a_time", False)}
    engine = {"openems_simulate_microstrip", "openems_simulate",
              "openems_simulate_net", "openems_check_connectivity",
              "openems_rf_net_sparams", "openems_simulate_diff_pair",
              "openems_measure_crosstalk", "openems_antenna_selftest",
              "openems_synthesize_ifa", "openems_antenna_gate",
              "openems_antenna_in_product", "openems_antenna_isolation",
              "openems_synthesize_antenna", "openems_frame_antenna"}
    assert flagged == engine
    # Pure tools answer during a solve: a static check must never be told busy.
    assert "openems_status" not in flagged
    assert "openems_antenna_setup_check" not in flagged
    assert "openems_export_summary" not in flagged


# --- 2. the cooperative stop --------------------------------------------------------

def test_request_abort_writes_the_abort_file_into_the_engine_directory(tmp_path):
    """Acceptance 2: the ABORT file lands where the engine is running, which
    is what ``openEMS::CheckAbortCond`` polls."""
    sim = tmp_path / "sim"
    sim.mkdir()
    with engine_run(sim) as rec:
        out = request_abort()
        assert out["requested"] is True
        assert out["abort_file"] == str(sim / ABORT_FILE)
        assert (sim / ABORT_FILE).read_text().startswith("abort requested at")
        assert rec["abort_requested_at"]
        assert snapshot()["abort_requested_at"] == rec["abort_requested_at"]


def test_abort_pinned_to_a_record_cannot_stop_the_next_callers_solve(tmp_path):
    """A late cancel for call A (its hook fires after A returned) must not
    abort call B, which now holds the slot."""
    stale_rec = {"tool": "A", "abort_requested_at": None}
    with engine_run(tmp_path) as rec_b:
        out = request_abort(stale_rec)
        assert out["requested"] is False
        assert rec_b["abort_requested_at"] is None
        assert not (tmp_path / ABORT_FILE).exists()
    assert request_abort() == {"requested": False,
                               "reason": "no matching solve in flight"}


def test_a_cancelled_call_does_not_start_its_next_solve(tmp_path):
    """A tuner has N solves per call. After the client cancels, the one in
    flight is ABORT-ed; every later one must refuse at the door."""
    @one_solve_at_a_time
    def tuner():
        with engine_run(tmp_path / "iter1"):
            request_abort()           # the cancel hook, mid-solve
        with engine_run(tmp_path / "iter2"):
            pytest.fail("iteration 2 must not start")
    with pytest.raises(SolveAborted, match="cancelled by its client"):
        tuner()
    assert snapshot() is None


def test_an_already_cancelled_call_refuses_at_the_door_without_a_record_leak(tmp_path):
    """An undecorated tool (a static check whose solve stage reaches the
    engine) whose client cancelled during setup: ``engine_run`` wires the
    call's token, the hook fires at once, the run is refused — with no
    deadlock on the record lock and no transient record left behind to tell
    the next caller ``busy``."""
    token = inflight.Token("openems_chip_antenna_check")
    token.cancel()                                  # cancelled before the engine
    reset = inflight._CURRENT.set(token)
    try:
        done = threading.Event()
        outcome: dict = {}

        def enter():
            try:
                with engine_run(tmp_path):
                    outcome["ran"] = True
            except SolveAborted as exc:
                outcome["aborted"] = str(exc)
            done.set()

        # A plain thread starts with an empty context; anyio's worker thread
        # gets a copy of the caller's, which is what this stands in for.
        ctx = contextvars.copy_context()
        threading.Thread(target=ctx.run, args=(enter,), daemon=True).start()
        assert done.wait(2.0), "engine_run deadlocked on the record lock"
    finally:
        inflight._CURRENT.reset(reset)
    assert "ran" not in outcome and "cancelled by its client" in outcome["aborted"]
    assert snapshot() is None, "the refused transient record leaked"


def test_engine_call_clears_a_stale_abort_file_and_keeps_the_cwd(tmp_path):
    """The file is the stop signal; one left by an earlier cancelled run in a
    reused sim dir must not stop the new run at its first check. And the
    SR-942 guard still holds through the new path."""
    sim = tmp_path / "sim"
    sim.mkdir()
    (sim / ABORT_FILE).write_text("stale\n")
    fake = _FakeFDTD()
    cwd = os.getcwd()
    rec = health.engine_call(fake, sim, cleanup=True, verbose=0)
    assert os.getcwd() == cwd
    assert fake.calls == [{"sim_path": str(sim), "cleanup": True, "verbose": 0,
                           "abort_present": False}]
    assert rec["abort_requested_at"] is None
    assert snapshot() is None                     # transient record released


def test_run_engine_logged_raises_solve_aborted_when_the_client_cancelled(tmp_path):
    """The engine honours the file, returns, and what it left is not a result:
    ``run_engine_logged`` raises instead of handing a truncated run to the
    tap law / the gate verdict."""
    log = ("Max. number of timesteps: 150000 ( --> 4.00 * Excitation signal length)\n"
           "[@     1m02s] Timestep:         2000 || Speed:   80.1 MC/s (1.0e-02 s/TS)"
           " || Energy: ~4.76e-16 (- 0.00dB)\n"
           'openEMS::CheckAbortCond(): Found file "ABORT", aborting simulation '
           "gracefully...\n")
    fake = _FakeFDTD(during=request_abort, log_text=log)
    with pytest.raises(SolveAborted, match="stopped at the client's request"):
        health.run_engine_logged(fake, tmp_path / "sim")
    assert fake.calls[0]["abort_present"] is False   # the file came mid-run
    assert (tmp_path / "sim" / ABORT_FILE).exists()


def test_parse_engine_log_flags_an_aborted_run():
    text = ('[@     1m02s] Timestep: 2000 || Speed: 80.1 MC/s (1.0e-02 s/TS) '
            "|| Energy: ~4.76e-16 (- 0.00dB)\n"
            '[@     1m06s] Timestep: 2400 || Speed: 80.1 MC/s (1.0e-02 s/TS) '
            "|| Energy: ~4.70e-16 (- 0.05dB)\n"
            'openEMS::CheckAbortCond(): Found file "ABORT", aborting simulation '
            "gracefully...\n")
    out = health.parse_engine_log(text)
    assert out["aborted"] is True
    assert out["verdict"] == "aborted" and out["healthy"] is False
    clean = health.parse_engine_log(text.replace("aborting", "x"))
    assert clean["aborted"] is False and clean["verdict"] != "aborted"
    # A manual `touch ABORT` with no samples yet is still named.
    assert health.parse_engine_log(text.splitlines()[-1])["verdict"] == "aborted"


# --- 3. the surface sees it ----------------------------------------------------------

def test_status_reports_the_solve_in_progress(tmp_path):
    """Acceptance 4: idle → ``null``; during an engine run → the record with
    the sim dir and the engine's latest progress line."""
    assert openems_status()["solve_in_progress"] is None
    log = tmp_path / "openems_engine.log"
    log.write_text(
        "Max. number of timesteps: 150000 ( --> 4.00 * Excitation signal length)\n"
        "[@    48m41s] Timestep:        73008 || Speed:   80.1 MC/s (4.0e-02 s/TS)"
        " || Energy: ~1.00e-12 (-20.0dB)\n")
    with engine_run(tmp_path, log_path=log):
        rec = openems_status()["solve_in_progress"]
    assert rec["sim_dir"] == str(tmp_path)
    assert rec["pid"] == os.getpid() and rec["started_at"]
    assert rec["engine"] == {"max_timesteps": 150000, "timestep": 73008,
                             "speed_mc_s": 80.1, "engine_time": "48m41s"}
    assert openems_status()["solve_in_progress"] is None


def test_progress_sample_is_the_heartbeat_shape(tmp_path):
    log = tmp_path / "openems_engine.log"
    log.write_text(
        "Max. number of timesteps: 1000 ( --> 4.00 * Excitation signal length)\n"
        "[@       10s] Timestep:          250 || Speed:   80.1 MC/s (4.0e-02 s/TS)"
        " || Energy: ~1.00e-12 (-20.0dB)\n")
    assert solve_lock.progress_sample() is None
    with engine_run(tmp_path, log_path=log):
        s = solve_lock.progress_sample()
        assert (s["progress"], s["total"]) == (250.0, 1000.0)
        assert "timestep 250/1000" in s["message"] and "80.1 MC/s" in s["message"]
        request_abort()
        assert "(abort requested)" in solve_lock.progress_sample()["message"]
    # No log yet: elapsed seconds, no total.
    with engine_run(tmp_path / "fresh"):
        s = solve_lock.progress_sample()
        assert s["total"] is None and "engine setting up" in s["message"]


# --- 4. the MCP boundary -----------------------------------------------------------------

def _build_mcp(monkeypatch):
    monkeypatch.setattr("kicad_mcp.mcp_app._OFFLOAD_ENABLED", True)
    m = FastMCP("inflight-test")
    server._install_structured_errors(m)
    return m


def test_mcp_cancel_fires_the_bodys_hook_and_returns_at_once(monkeypatch):
    """Acceptance 2 at the boundary: the body registers a cancel hook on the
    in-flight token (what ``one_solve_at_a_time`` does); the client's cancel
    reaches the handler task, fires the hook, and returns without waiting for
    the thread. The token is the body's, through anyio's context copy."""
    m = _build_mcp(monkeypatch)
    fired = threading.Event()
    release = threading.Event()
    seen: dict = {}

    @m.tool()
    def solve() -> dict:
        token = inflight.current()
        seen["tool"] = token.tool if token else None
        token.on_cancel(fired.set)
        release.wait(5.0)
        return {"ok": True}

    async def main():
        task = asyncio.create_task(m._tool_manager.call_tool("solve", {}))
        await asyncio.sleep(0.5)          # let the body enter its thread
        t0 = time.monotonic()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return time.monotonic() - t0

    dt = asyncio.run(main())
    try:
        assert seen["tool"] == "solve"
        assert fired.wait(1.0), "the cancel hook never fired"
        assert dt < 1.0, f"the cancel waited for the thread ({dt:.2f}s)"
    finally:
        release.set()
    # Outside a call there is no token — library callers are unaffected.
    assert inflight.current() is None


def test_mcp_heartbeat_reports_progress_for_a_long_call_only(monkeypatch):
    """Acceptance 1: a long body produces progress notifications on the
    configured interval, carrying the body's own sample when it set one; a
    short body produces none; a failing send ends the heartbeat, not the call."""
    m = _build_mcp(monkeypatch)
    monkeypatch.setattr(mcp_app, "_PROGRESS_INTERVAL_S", 0.05)
    reports: list[dict] = []

    async def fake_report(mcp_obj, report):
        reports.append(report)

    monkeypatch.setattr(mcp_app, "_report_progress", fake_report)

    @m.tool()
    def slow(secs: float) -> dict:
        inflight.current().set_progress_source(
            lambda: {"progress": 3.0, "total": 10.0, "message": "timestep 3/10"})
        time.sleep(secs)
        return {"ok": True}

    @m.tool()
    def fast() -> dict:
        return {"ok": True}

    async def main():
        r1 = await m._tool_manager.call_tool("slow", {"secs": 1.0})
        n_slow = len(reports)
        # A call shorter than one interval sends nothing. On a loaded box a
        # "fast" call can still take tens of ms to reach its thread, so the
        # interval is widened for it rather than trusting the 50 ms one.
        monkeypatch.setattr(mcp_app, "_PROGRESS_INTERVAL_S", 5.0)
        r2 = await m._tool_manager.call_tool("fast", {})
        return r1, n_slow, r2, len(reports)

    r1, n_slow, r2, n_total = anyio.run(main)
    assert r1["ok"] is True and r2["ok"] is True
    # ~20 ticks at 50 ms over 1 s; the floor is low because the box may be
    # loaded (the asserts here ran at load average 220).
    assert n_slow >= 3, f"expected ~20 heartbeats in 1 s at 50 ms, got {n_slow}"
    assert n_total == n_slow, "a call shorter than the interval must not heartbeat"
    assert reports[0] == {"progress": 3.0, "total": 10.0, "message": "timestep 3/10"}

    # The default send has no request context here → it stops quietly and
    # the call still returns its result.
    monkeypatch.undo()
    monkeypatch.setattr(mcp_app, "_PROGRESS_INTERVAL_S", 0.05)
    assert anyio.run(m._tool_manager.call_tool, "slow", {"secs": 0.15})["ok"] is True


def test_progress_notifications_reach_a_real_client(monkeypatch):
    """Acceptance 1 end to end: over a real ``ServerSession``/``ClientSession``
    pair, a client that asked for progress (``progress_callback`` → a
    ``progressToken`` in ``_meta``) receives the heartbeat's notifications
    while the tool sleeps in the offload thread — the traffic that resets a
    client's idle timer. A client that did not ask receives none (the SDK
    no-ops without a token), and the call still returns."""
    from mcp.shared.memory import create_connected_server_and_client_session

    m = _build_mcp(monkeypatch)
    monkeypatch.setattr(mcp_app, "_PROGRESS_INTERVAL_S", 0.05)

    @m.tool()
    def slow(secs: float) -> dict:
        inflight.current().set_progress_source(
            lambda: {"progress": 7.0, "total": 10.0, "message": "timestep 7/10"})
        time.sleep(secs)
        return {"ok": True}

    got: list[tuple] = []

    async def on_progress(progress, total, message):
        got.append((progress, total, message))

    async def main():
        async with create_connected_server_and_client_session(m._mcp_server) as s:
            r1 = await s.call_tool("slow", {"secs": 1.0}, progress_callback=on_progress)
            n_with = len(got)
            r2 = await s.call_tool("slow", {"secs": 0.2})
            return r1, n_with, r2

    r1, n_with, r2 = anyio.run(main)
    assert not r1.isError and not r2.isError
    assert n_with >= 3, f"client saw {n_with} progress notifications in 1 s"
    assert got[0] == (7.0, 10.0, "timestep 7/10")
    assert len(got) == n_with, "a call without a progress token must send none"


def test_heartbeat_falls_back_to_elapsed_time_without_a_source():
    token = inflight.Token("autoroute")
    time.sleep(0.15)
    r = token.progress_report()
    assert r["total"] is None and r["progress"] > 0
    assert r["message"].startswith("autoroute: running for")
    token.set_progress_source(lambda: None)
    assert token.progress_report()["message"].startswith("autoroute: running for")
    token.set_progress_source(lambda: 1 / 0)
    assert token.progress_report()["message"].startswith("autoroute: running for")


def test_token_cancel_runs_each_hook_once_and_late_hooks_immediately():
    token = inflight.Token("t")
    calls: list[str] = []
    token.on_cancel(lambda: calls.append("a"))
    token.on_cancel(lambda: 1 / 0)                # a raising hook is contained
    token.on_cancel(lambda: calls.append("b"))
    assert len(token.cancel()) == 3 and calls == ["a", "b"]
    assert token.cancel() == []                   # idempotent
    token.on_cancel(lambda: calls.append("late"))
    assert calls == ["a", "b", "late"] and token.cancelled
