"""SR-2089 — a Freerouting job whose routing thread died is killed promptly.

Freerouting 2.2.4 logged ``ERROR  Error during routing passes`` + a
``NullPointerException`` in ``BasicBoard.normalize_traces`` three seconds into a
rip-up re-route, then idled without writing a ``.ses`` until our 1200 s
timeout — twice, because the margin fallback re-ran it. These tests drive the
real ``FreeroutingJarBackend.route`` against a stub ``java`` (a Python script
that replays a log script and then idles), so no Freerouting is needed.
"""
from __future__ import annotations

import os
import sys
import textwrap
import time
from pathlib import Path

import pytest

from kicad_mcp.autorouter.fr_watchdog import is_fatal_exception
from kicad_mcp.autorouter.freerouting import FreeroutingJarBackend

# The SR-2089 log, verbatim (frames trimmed).
NPE = [
    "2026-10-12 22:03:41.147 INFO   Freerouting v2.2.4 (build-date: 2026-05-13)",
    "2026-10-12 22:03:42.883 INFO   [6248A9] Job '6248A9' started",
    "2026-10-12 22:03:44.517 ERROR  Error during routing passes",
    ("java.lang.NullPointerException: Cannot load from object array because "
     '"to_trace_entries" is null'),
    "\tat app.freerouting.board.ShapeSearchTree.merge_entries_in_front(ShapeSearchTree.java:175)",
    "\tat app.freerouting.board.PolylineTrace.combine_at_start(PolylineTrace.java:289)",
    "\tat app.freerouting.board.BasicBoard.normalize_traces(BasicBoard.java:830)",
    "\tat app.freerouting.autoroute.BatchAutorouter.runBatchLoop(BatchAutorouter.java:744)",
    ("2026-10-12 22:03:45.344 INFO   [6248A9] Auto-router pass #1 on board 'x' was "
     "completed in 0.20 seconds with the score of 765.17 (150 unrouted), using 1.94 CPU sec"),
]
# A startup exception outside the router (offline version check): benign.
BENIGN = [
    "2026-10-12 22:03:41.147 INFO   Freerouting v2.2.4 (build-date: 2026-05-13)",
    "java.net.UnknownHostException: api.freerouting.app",
    "\tat java.base/java.net.InetAddress.getAllByName0(InetAddress.java:1)",
    "\tat app.freerouting.management.VersionChecker.run(VersionChecker.java:40)",
]

STUB = textwrap.dedent('''\
    import json, os, sys, time
    if "-version" in sys.argv:
        sys.exit(0)
    plan = json.load(open(os.environ["FR_STUB_PLAN"]))
    open(os.environ["FR_STUB_PIDFILE"], "w").write(str(os.getpid()))
    ses = sys.argv[sys.argv.index("-do") + 1]
    for step in plan:
        if "sleep" in step:
            time.sleep(step["sleep"])
        elif "ses" in step:
            open(ses, "w").write("(session x)")
        elif "exit" in step:
            sys.exit(step["exit"])
        else:
            stream = sys.stderr if step.get("err") else sys.stdout
            stream.write(step["line"] + "\\n"); stream.flush()
    time.sleep(3600)          # the hang: never exits on its own
''')


def _lines(lines, err=False):
    return [{"line": s, "err": err} for s in lines]


@pytest.fixture
def stub(tmp_path, monkeypatch):
    script = tmp_path / "stub_java.py"
    script.write_text(STUB)
    java = tmp_path / "java"
    java.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
    java.chmod(0o755)
    jar = tmp_path / "freerouting-2.2.4.jar"
    jar.write_bytes(b"")
    dsn = tmp_path / "b.dsn"
    dsn.write_text("(pcb b)")
    pidfile = tmp_path / "pid"
    monkeypatch.setenv("FR_STUB_PIDFILE", str(pidfile))

    def run(plan, timeout_s=30.0, grace=1.0, jar_name=None):
        (tmp_path / "plan.json").write_text(__import__("json").dumps(plan))
        monkeypatch.setenv("FR_STUB_PLAN", str(tmp_path / "plan.json"))
        j = jar
        if jar_name:
            j = tmp_path / jar_name
            j.write_bytes(b"")
        be = FreeroutingJarBackend(jar_path=j, java_path=str(java))
        t = time.monotonic()
        res = be.route(dsn, tmp_path / "out", options={"fatal_grace_s": grace},
                       timeout_s=timeout_s)
        return res, time.monotonic() - t, int(pidfile.read_text())
    return run


def _dead(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    # a zombie still answers kill(0); check its state
    try:
        return Path(f"/proc/{pid}/stat").read_text().split()[2] == "Z"
    except OSError:
        return True


def test_routing_exception_then_silence_kills_our_jvm_fast(stub):
    """The SR-2089 shape: NPE on stderr, a pass line, then nothing forever."""
    res, wall, pid = stub(_lines(NPE[:2]) + _lines(NPE[2:8], err=True)
                          + _lines(NPE[8:]), timeout_s=60.0, grace=1.0)
    assert not res.ok
    assert wall < 15, f"waited {wall:.1f}s — the watchdog did not fire"
    assert res.reason.startswith("Freerouting crashed: java.lang.NullPointerException"), res.reason
    assert "timed out" not in res.reason
    assert res.stats["fatal_exception"].startswith("java.lang.NullPointerException")
    assert "normalize_traces" in res.log            # the evidence ships with it
    assert "fixed in 2.3.0+" in res.reason          # 2.2.4 jar: point at the jar
    assert _dead(pid), "the stub JVM is still alive"


def test_progress_after_the_exception_keeps_the_run_alive(stub):
    """An exception that FR survives (passes keep completing) is not killed,
    and a run that then writes its SES and exits is ok."""
    plan = [*_lines(NPE[:8], err=True),
            *[x for _ in range(4) for x in ({"sleep": 0.6}, {"line": NPE[8]})],
            {"ses": 1}, {"exit": 0}]
    res, _, _ = stub(plan, grace=1.0)
    assert res.ok, res.reason
    assert res.stats.get("fatal_exception_seen", "").startswith("java.lang.NullPointer")


def test_a_benign_startup_exception_never_triggers_the_watchdog(stub):
    """Offline version check throws outside the router; the run then stays
    silent longer than the grace (a long first pass) and finishes fine."""
    plan = [*_lines(BENIGN, err=True), {"sleep": 2.5}, {"ses": 1}, {"exit": 0}]
    res, wall, _ = stub(plan, grace=0.5)
    assert res.ok, res.reason
    assert wall >= 2.5


def test_a_plain_hang_still_reports_a_timeout(stub):
    res, wall, pid = stub(_lines(NPE[:2]), timeout_s=2.0, grace=0.5)
    assert not res.ok and "timed out after 2.0s" in res.reason
    assert wall < 10 and _dead(pid)


def test_grace_scales_with_the_longest_pass(stub):
    """A board whose passes take ~1 s gets 3 s of grace even with a 0.2 s
    floor — a dense board's slow passes are not mistaken for a hang."""
    slow_pass = NPE[8].replace("0.20 seconds", "1.00 seconds")
    plan = _lines([slow_pass]) + _lines(NPE[2:8], err=True)
    res, wall, _ = stub(plan, grace=0.2)
    assert not res.ok and res.reason.startswith("Freerouting crashed")
    assert wall >= 3.0, wall


@pytest.mark.parametrize("header,ctx,fatal", [
    (NPE[3], NPE[2:8], True),
    (NPE[3], NPE[4:8], True),                        # frames alone suffice
    (NPE[3], [NPE[2]], True),                        # wrapper alone suffices
    (BENIGN[1], BENIGN[1:], False),
    ('Exception in thread "main" java.lang.StackOverflowError', [], True),
    ("INFO not an exception", NPE, False),
])
def test_is_fatal_exception(header, ctx, fatal):
    assert is_fatal_exception(header, ctx) is fatal


def test_failed_margin_fallback_reports_its_own_reason(tmp_path, monkeypatch):
    """When the margin-0 retry fails as well, the result says how — a doubled
    wall time used to be invisible (only the first attempt's result shipped)."""
    from kicad_mcp.autorouter import orchestrator
    from kicad_mcp.autorouter.base import AutorouterResult

    def fake_export(p, out):
        Path(out).write_text("(pcb (clearance 150))")
        return {"ok": True, "size_bytes": 22}
    monkeypatch.setattr(orchestrator._dsn, "export_dsn", fake_export)

    class Both:
        name = "stub"
        def available(self):
            return True, ""
        def route(self, dsn_path, out_dir, options=None, timeout_s=0.0):
            tag = "m0" if str(dsn_path).endswith(".m0.dsn") else "padded"
            return AutorouterResult(ok=False, backend="stub", log=f"log {tag}",
                                    reason=f"Freerouting crashed: X ({tag})")

    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    res = orchestrator.autoroute(pcb, Both(), out_pcb=tmp_path / "o.kicad_pcb",
                                 verify=False, clearance_margin_um=5.0)
    assert res["ok"] is False and res["margin_fallback_used"] is False
    assert res["backend_result"]["reason"].endswith("(padded)")
    assert res["margin_fallback_reason"] == "Freerouting crashed: X (m0)"
    assert res["margin_fallback_log_tail"] == "log m0"


def test_no_jar_hint_for_a_jar_that_already_has_the_fix(stub):
    """The 'use a newer jar' hint is for <2.3 only; the crash itself is still
    caught and reported on any version."""
    res, _, _ = stub(_lines(NPE[2:8], err=True), grace=0.5,
                     jar_name="freerouting-2.4.1.jar")
    assert res.reason.startswith("Freerouting crashed: java.lang.NullPointerException")
    assert "fixed in 2.3.0+" not in res.reason
