"""SR-2569 — Freerouting keeps to its budget and a timeout returns the board it had.

Measured on the 0.5 mm UFBGA-81 board (SR-2549): ``autoroute(timeout_s=600)``
took 1203 s and returned nothing. Freerouting writes its ``.ses`` only when its
job ends, so our kill at ``timeout_s`` threw seven passes away, and the
margin-0 fallback then ran the same job for a second full ``timeout_s``.

The fast tests drive the real ``FreeroutingJarBackend.route`` against a stub
``java`` that honours ``--router.job_timeout`` the way 2.5.0 does (stop,
log ``TIMED_OUT``, write the SES, exit 0), and the orchestrator against stub
backends. The ``freerouting`` test routes the real board on the real jar.
"""
from __future__ import annotations

import json
import sys
import textwrap
import time
from pathlib import Path

import pytest

from kicad_mcp.autorouter import fr_budget
from kicad_mcp.autorouter.base import AutorouterResult
from kicad_mcp.autorouter.freerouting import FreeroutingJarBackend, freerouting_cli_args

# Real 2.5.0 lines (the UFBGA-81 DSN, 2026-11-15; board hashes trimmed).
PASS_25 = ("2026-11-15 07:48:26.465 INFO   [3F1049\\A14A6E] Auto-routing pass #{n} on "
           "board 'x' was completed in 35.33 seconds with score 605.14 "
           "({u} unrouted and 12 violations), using 34.83 CPU seconds")
PASS_224 = ("2026-10-12 22:03:45.344 INFO   [6248A9] Auto-router pass #1 on board 'x' was "
            "completed in 0.20 seconds with the score of 765.17 (150 unrouted), using 1.94 CPU sec")
STOPPED_25 = ("2026-11-15 07:48:26.635 INFO   [3F1049\\A14A6E] Job '3F1049\\A14A6E' finished "
              "with state: TIMED_OUT (elapsed: 45.39 seconds)")
STOPPED_241 = ("2026-11-15 07:49:21.733 INFO   [B69337\\6E0060] Auto-routing stage completed "
               "with timeout: started with 94 unrouted nets, completed in 30.10 seconds")
SAVED = "2026-11-15 07:48:26.662 INFO   Successfully saved output file 'u.ses' (24647 bytes)."

# A stub JVM: emits a pass line every `pass_s`; if handed --router.job_timeout
# and `honour` is set, stops at that limit the way 2.5.0 does.
STUB = textwrap.dedent('''\
    import json, os, sys, time
    if "-version" in sys.argv:
        sys.exit(0)
    plan = json.load(open(os.environ["FR_STUB_PLAN"]))
    open(os.environ["FR_STUB_ARGV"], "w").write(json.dumps(sys.argv[1:]))
    ses = sys.argv[sys.argv.index("-do") + 1]
    limit = None
    for a in sys.argv:
        if a.startswith("--router.job_timeout="):
            h, m, s = a.split("=", 1)[1].split(":")
            limit = int(h) * 3600 + int(m) * 60 + int(s)
    t0, n = time.monotonic(), 0
    while True:
        if plan.get("honour") and limit is not None and time.monotonic() - t0 >= limit:
            print(plan["stopped"], flush=True)
            open(ses, "w").write("(session x)")
            print(plan["saved"], flush=True)
            sys.exit(0)
        time.sleep(0.05)
        if time.monotonic() - t0 >= (n + 1) * plan["pass_s"]:
            n += 1
            print(plan["pass"].replace("{n}", str(n)).replace("{u}", str(57 + n % 3)),
                  flush=True)
''')


@pytest.fixture
def stub(tmp_path, monkeypatch):
    script = tmp_path / "stub_java.py"
    script.write_text(STUB)
    java = tmp_path / "java"
    java.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
    java.chmod(0o755)
    dsn = tmp_path / "b.dsn"
    dsn.write_text("(pcb b)")
    argv_file = tmp_path / "argv.json"
    monkeypatch.setenv("FR_STUB_ARGV", str(argv_file))

    def run(timeout_s, *, honour=True, pass_s=0.5, jar="freerouting-2.5.0.jar",
            stopped=STOPPED_25, options=None):
        plan = {"honour": honour, "pass_s": pass_s, "pass": PASS_25,
                "stopped": stopped, "saved": SAVED}
        (tmp_path / "plan.json").write_text(json.dumps(plan))
        monkeypatch.setenv("FR_STUB_PLAN", str(tmp_path / "plan.json"))
        (tmp_path / jar).write_bytes(b"")
        be = FreeroutingJarBackend(jar_path=tmp_path / jar, java_path=str(java))
        t = time.monotonic()
        res = be.route(dsn, tmp_path / "out", options=options or {}, timeout_s=timeout_s)
        return res, time.monotonic() - t, json.loads(argv_file.read_text())
    return run


def test_a_self_stopped_run_returns_its_board_as_partial(stub):
    """The SR-2569 shape: still producing passes at the limit. Freerouting is told
    to stop inside the budget, writes its SES, and the board comes back."""
    res, wall, argv = stub(20.0)                       # reserve 15 s -> stop at 5 s
    assert "--router.job_timeout=00:00:05" in argv
    assert res.ok, res.reason
    assert res.ses_path is not None and res.ses_path.exists()
    st = res.stats
    assert st["timed_out"] is True and st["partial"] is True and st["killed"] is False
    assert st["self_stop_s"] == 5 and st["budget_s"] == 20.0
    assert st["completed_passes"] >= 5
    assert st["last_pass"]["unrouted"] in (57, 58, 59)
    assert wall < 12, f"took {wall:.1f}s for a 5 s self-stop"


def test_2_4_1_counts_its_stage_timeout_as_a_self_stop(stub):
    res, _, argv = stub(20.0, jar="freerouting-2.4.1.jar", stopped=STOPPED_241)
    assert "--router.job_timeout=00:00:05" in argv
    assert res.ok and res.stats["partial"] is True


def test_a_kill_still_reports_the_passes_and_no_board(stub):
    """A jar that does not honour the limit (or a budget too short to hold the
    reserve) is killed at timeout_s, as before — but says what it had done."""
    res, wall, argv = stub(3.0, honour=False, pass_s=0.4)
    assert not any(a.startswith("--router.job_timeout") for a in argv)
    assert not res.ok and "timed out after 3.0s" in res.reason
    st = res.stats
    assert st["timed_out"] is True and st["partial"] is False and st["killed"] is True
    assert st["completed_passes"] >= 4
    assert wall < 10


def test_self_stop_can_be_turned_off(stub):
    _, _, argv = stub(3.0, honour=False, options={"self_stop": False})
    assert not any(a.startswith("--router.job_timeout") for a in argv)


@pytest.mark.parametrize("version,timeout_s,want", [
    ((2, 5, 0), 600.0, 540),          # 10 % reserve
    ((2, 5, 0), 1800.0, 1680),        # reserve capped at 120 s
    ((2, 5, 0), 60.0, 45),            # reserve floored at 15 s
    ((2, 4, 1), 600.0, 540),
    ((2, 2, 4), 600.0, None),         # untried jar: no self-stop
    ((), 600.0, None),
    ((2, 5, 0), 10.0, None),          # no room for the reserve
])
def test_self_stop_s(version, timeout_s, want):
    assert fr_budget.self_stop_s(timeout_s, version) == want


def test_cli_args_carry_the_job_timeout_only_where_it_works(tmp_path):
    def args(v):
        return freerouting_cli_args(v, tmp_path / "a.dsn", tmp_path / "a.ses", tmp_path,
                                    {"job_timeout_s": 3725})
    assert "--router.job_timeout=01:02:05" in args("2.5.0")
    assert "--router.job_timeout=01:02:05" in args("2.4.1")
    assert not any("job_timeout" in a for a in args("2.2.4"))
    plain = freerouting_cli_args("2.5.0", tmp_path / "a.dsn", tmp_path / "a.ses",
                                 tmp_path, {})
    assert not any("job_timeout" in a for a in plain)


def test_pass_lines_parse_on_both_log_dialects():
    log = "\n".join([PASS_25.format(n=3, u=57), PASS_25.format(n=4, u=59), PASS_224])
    got = fr_budget.passes_from_log(log)
    assert [p["pass"] for p in got] == [3, 4, 1]
    assert got[0] == {"pass": 3, "seconds": 35.33, "score": 605.14, "unrouted": 57}
    assert got[2]["unrouted"] == 150 and got[2]["score"] == 765.17


def test_watchdog_grace_reads_2_5_pass_lines():
    """The SR-2089 grace scales with the longest pass; its pattern never matched
    2.4+'s "Auto-routing pass" lines."""
    from kicad_mcp.autorouter.fr_watchdog import _PASS_RE
    assert _PASS_RE.search(PASS_25.format(n=1, u=29)).group(1) == "35.33"
    assert _PASS_RE.search(PASS_224).group(1) == "0.20"


def test_a_fanout_timeout_is_not_a_self_stop():
    assert fr_budget.self_stopped(STOPPED_25, 5)
    assert fr_budget.self_stopped(STOPPED_241, 5)
    assert not fr_budget.self_stopped("Fanout stage completed with timeout: x", 5)
    assert not fr_budget.self_stopped(STOPPED_25, None)


# ---------------------------------------------------------------- orchestrator

def _orchestrate(tmp_path, monkeypatch, route, timeout_s):
    from kicad_mcp.autorouter import orchestrator

    def fake_export(p, out):
        Path(out).write_text("(pcb (clearance 150))")
        return {"ok": True, "size_bytes": 22}
    monkeypatch.setattr(orchestrator._dsn, "export_dsn", fake_export)
    calls = []

    class Stub:
        name = "stub"
        def available(self):
            return True, ""
        def route(self, dsn_path, out_dir, options=None, timeout_s=0.0):
            calls.append({"dsn": Path(dsn_path).name, "timeout_s": timeout_s})
            return route(len(calls))

    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    res = orchestrator.autoroute(pcb, Stub(), out_pcb=tmp_path / "o.kicad_pcb",
                                 verify=False, clearance_margin_um=5.0, timeout_s=timeout_s)
    return res, calls


def test_no_margin_retry_after_a_timeout_that_was_routing(tmp_path, monkeypatch):
    """The second half of the 1203 s: a run killed while completing passes is
    not re-run at margin 0 for another full budget."""
    stats = {"timed_out": True, "partial": False, "completed_passes": 7, "budget_s": 600.0}

    def route(n):
        return AutorouterResult(ok=False, backend="stub", stats=dict(stats),
                                reason="Freerouting timed out after 600.0s")
    res, calls = _orchestrate(tmp_path, monkeypatch, route, 600.0)
    assert len(calls) == 1, calls
    assert res["ok"] is False and res["margin_fallback_used"] is False
    assert res["timed_out"] is True and res["partial"] is False and res["budget_s"] == 600.0
    assert res["margin_fallback_reason"].startswith("no margin-0 retry")
    assert "7 completed pass" in res["margin_fallback_reason"]


def test_the_margin_retry_gets_only_what_is_left(tmp_path, monkeypatch):
    """A fast failure (the SR-2089 crash class) still retries — on the remainder."""
    def route(n):
        if n == 1:
            time.sleep(0.5)
        return AutorouterResult(ok=False, backend="stub", reason="Freerouting crashed: X")
    _, calls = _orchestrate(tmp_path, monkeypatch, route, 100.0)
    assert [c["dsn"].endswith(".m0.dsn") for c in calls] == [False, True]
    assert calls[0]["timeout_s"] == 100.0
    assert calls[1]["timeout_s"] <= 99.5, calls


def test_no_margin_retry_when_the_budget_is_spent(tmp_path, monkeypatch):
    def route(n):
        time.sleep(1.2)
        return AutorouterResult(ok=False, backend="stub", reason="Freerouting crashed: X")
    res, calls = _orchestrate(tmp_path, monkeypatch, route, fr_budget.RETRY_MIN_S + 1.0)
    assert len(calls) == 1
    assert "budget left" in res["margin_fallback_reason"]


def test_stamp_budget_warns_on_a_partial_board():
    stats = fr_budget.timeout_stats(PASS_25.format(n=7, u=58), timeout_s=600.0,
                                    elapsed_s=540.4, stop_s=540, killed=False, produced=True)
    r = fr_budget.stamp_budget({}, stats, 600.0)
    assert r["timed_out"] and r["partial"] and r["budget_s"] == 600.0
    assert "PARTIAL board" in r["warnings"][0] and "58 unrouted" in r["warnings"][0]
    clean = fr_budget.stamp_budget({}, {}, 600.0)
    assert clean == {"budget_s": 600.0, "timed_out": False, "partial": False}


# ---------------------------------------------------------------- the real jar

@pytest.mark.freerouting
def test_ufbga81_timeout_returns_a_graded_partial_board_inside_budget(tmp_path):
    """The SR-2569 board on the pinned jar: a budget far below what the board
    needs still returns a routed board, graded by DRC, flagged partial, and
    the route stage ends inside its budget (no margin-0 second run)."""
    from kicad_mcp.authoring import project_builder as pb
    from kicad_mcp.autorouter.orchestrator import autoroute
    be = FreeroutingJarBackend()
    ok, why = be.available()
    if not ok:
        pytest.skip(why)
    if fr_budget.self_stop_s(60.0, tuple(int(x) for x in be.version.split(".")[:2])
                             if be.version != "unknown" else ()) is None:
        pytest.skip(f"Freerouting {be.version} cannot self-stop")
    name = "ufbga81_stm32u073_hdi"
    spec = json.loads((Path(__file__).parent / "datasets" / "bga_2549"
                       / f"{name}.spec.json").read_text())
    built = pb.build_project(spec, tmp_path / "b", project_name=name, schematic=False)
    assert built.get("ok"), built
    pcb = tmp_path / "b" / f"{name}.kicad_pcb"
    timeout_s = 60.0                                  # self-stop at 45 s
    t = time.monotonic()
    res = autoroute(pcb, be, out_pcb=tmp_path / "routed.kicad_pcb", timeout_s=timeout_s)
    wall = time.monotonic() - t
    br = res["backend_result"]
    assert res["ok"], res.get("reason") or br.get("reason")
    assert res["timed_out"] is True and res["partial"] is True, br["stats"]
    assert br["stats"]["killed"] is False and br["stats"]["elapsed_s"] <= timeout_s
    assert res["margin_fallback_used"] is False
    assert res["unconnected_after"] is not None and "drc_errors_by_type" in res
    assert any("PARTIAL board" in w for w in res.get("warnings", []))
    assert Path(res["pcb_out"]).exists()
    assert wall < timeout_s + 180, f"{wall:.0f}s (route + DRC) for a {timeout_s:g}s budget"
