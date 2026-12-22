"""SR-2700 — one ``timeout_s`` for a whole multi-stage route, and a Freerouting
run stopped at the pass a repeated score proved was its best.

Before: ``cooperative_route(timeout_s=600)`` handed the full 600 s to
Freerouting, again to the KRT diagnosis, again to the KRT finish and gave the
per-net fallback its own 900 s; ``autoroute`` handed it again to the walled
re-route and the short repair. And Freerouting 2.5.0 ran 18 passes (552 s) on
the 100-ball BGA board (SR-2549) to ship its pass-1 board.

The fast tests drive the deadline arithmetic on a fake clock, the cooperative
and orchestrator stages on stubs, and the pass-cap memo on the real backend
with the stub ``java`` from SR-2569's tests. The ``freerouting`` test routes
the real board twice on the real jar.
"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.autorouter import cooperative as coop
from kicad_mcp.autorouter import deadline as dl
from kicad_mcp.autorouter import fr_pass_cap
from kicad_mcp.autorouter.base import AutorouterResult


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def clock(monkeypatch):
    """Every Deadline the code under test starts runs on this clock."""
    c = Clock()
    real = dl.Deadline
    monkeypatch.setattr(dl, "Deadline", lambda budget_s, clock=c: real(budget_s, clock=clock))
    return c


# ------------------------------------------------------------- the arithmetic

def test_a_grant_is_what_is_left_capped_and_refused_under_the_floor():
    c = Clock()
    d = dl.Deadline(100.0, clock=c)
    assert d.grant("fr") == 100.0
    c.t += 70
    assert d.remaining() == 30.0 and d.elapsed() == 70.0
    assert d.grant("diag", 10.0) == 10.0          # the stage's own cap wins
    assert d.grant("finish") == 30.0              # nothing was spent between
    c.t += 15
    assert d.grant("per_net") is None             # 15 s < STAGE_MIN_S
    assert d.grant("route", min_s=1.0) == 15.0    # a stage that may run short
    c.t += 50
    assert d.remaining() == 0.0 and d.grant("late", min_s=0.0) == 0.0
    led = d.to_dict()
    assert led["budget_s"] == 100.0 and led["elapsed_s"] == 135.0
    assert [s["stage"] for s in led["stages"]] == ["fr", "diag", "finish", "per_net",
                                                   "route", "late"]
    assert led["stages"][3] == {"stage": "per_net", "at_s": 85.0, "left_s": 15.0,
                                "granted_s": None, "skipped": True}
    assert "0s of the 100s budget left (needs 20s)" in d.spent_reason("x")


def test_a_reserve_is_kept_back_for_the_stages_after():
    c = Clock()
    d = dl.Deadline(300.0, clock=c)
    assert d.finish_reserve() == 90.0
    assert d.grant("freerouting", reserve_s=d.finish_reserve()) == 210.0
    assert d.stages[-1]["reserved_s"] == 90.0
    c.t += 210
    assert d.grant("krt_finish") == 90.0
    small = dl.Deadline(40.0, clock=c)
    assert small.finish_reserve() == dl.STAGE_MIN_S      # never under the stage floor
    assert small.grant("freerouting", reserve_s=small.finish_reserve()) == 20.0
    assert dl.Deadline(30.0, clock=c).grant("fr", reserve_s=20.0) is None


def test_start_reuses_a_callers_deadline():
    d = dl.Deadline(50.0)
    assert dl.start(600.0, d) is d
    assert dl.start(600.0).budget_s == 600.0


def test_the_per_net_fallback_is_held_inside_the_budget():
    c = Clock()
    d = dl.Deadline(600.0, clock=c)
    c.t += 500
    got = dl.cap_per_net(None, d)                 # defaults: 900 s, 120 s a net
    assert got["budget_s"] == 100.0 and got["net_timeout_s"] == 100.0
    got = dl.cap_per_net({"budget_s": 40, "max_nets": 3}, d)
    assert got["budget_s"] == 40.0 and got["max_nets"] == 3 and got["net_timeout_s"] == 40.0
    assert dl.cap_per_net(False, d) is False      # off stays off
    c.t += 90
    assert dl.cap_per_net(None, d) is False       # 10 s left: not started


# ------------------------------------------------------- cooperative_route

class _FR:
    version = "2.5.0"

    def __init__(self, clock, spend_s):
        self.clock, self.spend_s, self.timeouts = clock, spend_s, []

    def available(self):
        return True, ""

    def route_pcb(self, pcb, out, options=None, timeout_s=0.0, **kw):
        self.timeouts.append(timeout_s)
        self.clock.t += self.spend_s
        shutil.copy(pcb, out)
        return AutorouterResult(ok=True, backend="fr", pcb_out=Path(out))


class _KRT:
    version = "0.22.0"

    def __init__(self, clock, spend_s):
        self.clock, self.spend_s, self.timeouts = clock, spend_s, []

    def available(self):
        return True, ""

    def route_pcb(self, pcb, out, nets=None, locked_nets=None, options=None, timeout_s=0.0):
        self.timeouts.append(timeout_s)
        self.clock.t += self.spend_s
        shutil.copy(pcb, out)
        return AutorouterResult(ok=True, backend="krt", pcb_out=Path(out))


class _Cli:
    def drc(self, board, schematic_parity=False, rules_from=None):
        return SimpleNamespace(report={"violations": [], "unconnected_items": [{}]})

    def refill_zones(self, board, rules_from=None):
        pass


@pytest.fixture
def coop_env(tmp_path, monkeypatch, clock):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)\n")
    diag = []

    def diagnose(board, route_nets=None, backend=None, timeout_s=0.0, **kw):
        diag.append(timeout_s)
        clock.t += 15
        return {"failed": [], "placement_bound": []}
    monkeypatch.setattr(coop, "diagnose_routability", diagnose)
    monkeypatch.setattr(coop, "list_unrouted_nets", lambda b, cli=None: {"nets": [{"name": "N1"}]})
    monkeypatch.setattr(coop, "_partition_residual",
                        lambda res, d: {"finish": list(res), "needs_placement": []})
    monkeypatch.setattr(coop, "_stamp_verdict", lambda out, before, after, pcb: out)
    return pcb, diag


def test_cooperative_route_holds_every_stage_to_one_timeout(coop_env, clock, tmp_path):
    """FR is granted 70 of 100 s (30 % kept for the finish) and spends it: the
    diagnosis gets the 30 s left (not 100), and the finish — with 15 s left —
    is not started at all."""
    pcb, diag = coop_env
    fr, krt = _FR(clock, 70), _KRT(clock, 0)
    t0 = clock.t
    out = coop.cooperative_route(pcb, out_pcb=tmp_path / "o.kicad_pcb", fr_backend=fr,
                                 krt_backend=krt, timeout_s=100.0, cli=_Cli())
    assert fr.timeouts == [70.0] and diag == [30.0] and krt.timeouts == []
    assert out["ok"] is True and out["stage"] == "budget_spent"
    assert "the KRT finish not started" in out["reason"]
    assert out["final_residual"] == ["N1"]
    stages = {s["stage"]: s for s in out["budget"]["stages"]}
    assert stages["krt_finish"]["skipped"] is True
    assert clock.t - t0 <= 100.0


def test_cooperative_route_finish_gets_only_the_remainder(coop_env, clock, tmp_path,
                                                          monkeypatch):
    pcb, diag = coop_env
    fr, krt = _FR(clock, 40), _KRT(clock, 0)
    monkeypatch.setattr(coop, "_adopt_finish", lambda *a, **kw: {"ok": True,
                                                                 "stage": "krt_finished"})
    coop.cooperative_route(pcb, out_pcb=tmp_path / "o.kicad_pcb", fr_backend=fr,
                           krt_backend=krt, timeout_s=100.0, cli=_Cli())
    assert fr.timeouts == [70.0] and diag == [60.0] and krt.timeouts == [45.0]


def test_krt_finish_residual_shares_its_timeout_between_diagnosis_and_finish(
        coop_env, clock, tmp_path):
    pcb, diag = coop_env
    krt = _KRT(clock, 0)
    out = coop.krt_finish_residual(pcb, out_pcb=tmp_path / "f.kicad_pcb", krt_backend=krt,
                                   timeout_s=40.0, cli=_Cli())
    assert diag == [40.0] and krt.timeouts == [25.0] and out["stage"] == "krt_finished"
    spent = coop.krt_finish_residual(pcb, out_pcb=tmp_path / "g.kicad_pcb", krt_backend=krt,
                                     timeout_s=5.0, cli=_Cli())
    assert spent["stage"] == "budget_spent" and spent["finished"] is False
    assert diag == [40.0]                         # the diagnosis was not started


# ------------------------------------------------------------- autoroute

def test_autoroutes_cooperative_finish_gets_what_the_route_left(tmp_path, monkeypatch, clock):
    """The orchestrator's KRT finish used to get the full timeout_s again."""
    from kicad_mcp.autorouter import dsn as dsn_mod
    from kicad_mcp.autorouter import orchestrator
    from tests.test_autoroute_stages_1840 import BOARD, FakeCli, StubBackend
    board = tmp_path / "vd.kicad_pcb"
    shutil.copy(BOARD, board)
    FakeCli.unconnected = {"routed.coopcount.kicad_pcb": 3, "finished.coopcount.kicad_pcb": 3}
    FakeCli.errors, FakeCli.seen = {}, []
    monkeypatch.setattr(orchestrator, "KiCadCli", FakeCli)
    monkeypatch.setattr(dsn_mod, "import_ses", lambda pcb_in, ses, pcb_out=None: {"ok": True})
    got = []

    def finish(pcb_in, *, out_pcb, route_nets, sidecar_src, cli, timeout_s):
        got.append(timeout_s)
        shutil.copy(pcb_in, out_pcb)
        return {"stage": "krt", "finished": True, "pcb_out": str(out_pcb)}
    monkeypatch.setattr(coop, "krt_finish_residual", finish)

    class Slow(StubBackend):
        def route(self, dsn_path, out_dir, options=None, timeout_s=600.0):
            self.timeouts = [*getattr(self, "timeouts", []), timeout_s]
            clock.t += 450
            return super().route(dsn_path, out_dir, options, timeout_s)
    be = Slow()
    r = orchestrator.autoroute(board, be, verify=False, cooperative=True, timeout_s=600.0)
    assert be.timeouts == [420.0]                 # 30 % of 600 s kept for the finish
    assert got == [150.0], got
    assert r["budget"]["budget_s"] == 600.0
    assert [s["stage"] for s in r["budget"]["stages"]][:2] == ["route", "krt_finish_residual"]


def test_no_walled_reroute_once_the_budget_is_spent(tmp_path, monkeypatch, clock):
    """SR-1981's second full route is not started with the budget gone."""
    from kicad_mcp.autorouter import orchestrator
    from tests import test_autoroute_edge_nudge as en

    class Spent(en._Pass):
        def route(self):
            clock.t += 590
            return super().route()
    en._Pass.built, en._Pass.shipped, en._Pass.graded = [], [], []
    monkeypatch.setattr(orchestrator, "_AutoroutePass", Spent)
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)\n")
    en._Pass.cfg = {"unwalled": en._graded(1, {"copper_edge_clearance": 2}),
                    "nudged": en._graded(1, {}), "walled": en._graded(0, {})}
    out = orchestrator.autoroute(pcb, backend=None, timeout_s=600.0)
    assert en._Pass.built == [0], en._Pass.built        # no walled pass was built
    ek = out["edge_keepout"]
    assert "the walled re-route not started" in ek["reason"]
    assert ek["walled_score"] is None


# ------------------------------------------------------------- the pass cap

def _passes(scores):
    return [{"pass": i + 1, "seconds": 30.0, "score": s, "unrouted": 21 if s > 700 else 62}
            for i, s in enumerate(scores)]


BGA100 = [742.72, 280.95, 280.95, 293.18, 280.95, 287.07, 280.95, 742.72, 287.07, 274.83,
          287.07, 742.72, 287.07, 274.83, 287.07, 742.72, 287.07, 274.83]


def test_the_bga100_log_caps_at_pass_one():
    got = fr_pass_cap.cycle_cap(_passes(BGA100))
    assert got["cap"] == 1 and got["best_score"] == 742.72 and got["best_unrouted"] == 21
    assert got["after_best"] == 17 and got["wasted_s"] == 510.0


@pytest.mark.parametrize("scores,cap", [
    ([273.14, 279.81, 286.48, 273.14, 279.81, 273.14], 3),   # UFBGA-81's alternation
    ([100.0, 200.0, 300.0, 400.0], None),                    # still improving
    ([300.0, 250.0, 260.0, 270.0], None),                    # no score repeats
    ([300.0, 250.0, 250.0], None),                           # too few passes after
    ([], None),
])
def test_cycle_cap(scores, cap):
    got = fr_pass_cap.cycle_cap(_passes(scores))
    assert (got or {}).get("cap") == cap


def test_the_memo_key_ignores_budget_knobs(tmp_path):
    dsn = tmp_path / "a.dsn"
    dsn.write_text("(pcb a\n (net x))")
    k = fr_pass_cap.job_key(dsn, "2.5.0", {"threads": 1})
    assert k == fr_pass_cap.job_key(dsn, "2.5.0", {"threads": 1, "job_timeout_s": 5,
                                                  "self_stop": False})
    assert k != fr_pass_cap.job_key(dsn, "2.4.1", {"threads": 1})
    assert k != fr_pass_cap.job_key(dsn, "2.5.0", {"threads": 2})
    dsn.write_text("(pcb a\n (net y))")
    assert k != fr_pass_cap.job_key(dsn, "2.5.0", {"threads": 1})


def test_the_memo_key_ignores_the_temp_path_in_the_dsn_header(tmp_path):
    """Each autoroute exports its DSN into a fresh temp dir and the header names
    it; keyed on raw bytes, two runs of one board never shared a cap (the PR
    SR-2749 measurement learned cap 1 twice and applied it never)."""
    a, b = tmp_path / "a.dsn", tmp_path / "b.dsn"
    a.write_text("(pcb /tmp/kicad_mcp_autoroute_fwpyqa2p/bga100.dsn\n (net x))")
    b.write_text("(pcb /tmp/kicad_mcp_autoroute_5tlet6pb/bga100.dsn\n (net x))")
    assert fr_pass_cap.job_key(a, "2.5.0", {}) == fr_pass_cap.job_key(b, "2.5.0", {})
    b.write_text('(pcb "/tmp/with space/bga100.dsn"\n (net x))')
    assert fr_pass_cap.job_key(a, "2.5.0", {}) == fr_pass_cap.job_key(b, "2.5.0", {})
    b.write_text("(pcb /tmp/other/bga100.dsn\n (net y))")
    assert fr_pass_cap.job_key(a, "2.5.0", {}) != fr_pass_cap.job_key(b, "2.5.0", {})


# The stub JVM: logs the BGA100 score sequence, honours max_passes, writes the
# SES and exits 0 when it runs out of passes or reaches the cap.
STUB = '''\
import json, os, sys
if "-version" in sys.argv:
    sys.exit(0)
open(os.environ["FR_STUB_ARGV"], "a").write(json.dumps(sys.argv[1:]) + "\\n")
scores = json.loads(os.environ["FR_STUB_SCORES"])
cap = None
for a in sys.argv:
    if a.startswith("--router.autorouter.max_passes="):
        cap = int(a.split("=", 1)[1])
ses = sys.argv[sys.argv.index("-do") + 1]
for n, s in enumerate(scores[:cap] if cap else scores, 1):
    print(f"INFO Auto-routing pass #{n} on board 'x' was completed in 0.01 seconds "
          f"with score {s} (21 unrouted and 0 violations)", flush=True)
open(ses, "w").write("(session x)")
'''


@pytest.fixture
def stub_jar(tmp_path, monkeypatch):
    import sys

    from kicad_mcp.autorouter.freerouting import FreeroutingJarBackend
    script = tmp_path / "stub_java.py"
    script.write_text(STUB)
    java = tmp_path / "java"
    java.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
    java.chmod(0o755)
    (tmp_path / "freerouting-2.5.0.jar").write_bytes(b"")
    argv = tmp_path / "argv.jsonl"
    monkeypatch.setenv("FR_STUB_ARGV", str(argv))
    monkeypatch.setenv(fr_pass_cap.ENV, str(tmp_path / "memo.json"))
    dsn = tmp_path / "b.dsn"
    dsn.write_text("(pcb b)")

    def run(scores, options=None):
        monkeypatch.setenv("FR_STUB_SCORES", json.dumps(scores))
        be = FreeroutingJarBackend(jar_path=tmp_path / "freerouting-2.5.0.jar",
                                   java_path=str(java))
        res = be.route(dsn, tmp_path / "out", options=options or {}, timeout_s=60.0)
        last = json.loads(argv.read_text().splitlines()[-1])
        return res, last
    return run, tmp_path


def test_a_cycling_run_teaches_the_next_run_of_the_same_job_its_cap(stub_jar):
    run, _tmp = stub_jar
    first, argv1 = run(BGA100)
    assert first.ok and not any("max_passes" in a for a in argv1)
    assert first.stats["pass_cap"]["applied"] is None
    assert first.stats["pass_cap"]["learned"]["cap"] == 1
    second, argv2 = run(BGA100)
    assert "--router.autorouter.max_passes=1" in argv2
    rec = second.stats["pass_cap"]
    assert rec["applied"] == 1 and rec["reproduced"] is True
    # an explicit passes wins, and pass_cap=False skips the memo
    _, argv3 = run(BGA100, {"passes": 5})
    assert "--router.autorouter.max_passes=5" in argv3
    r4, argv4 = run(BGA100, {"pass_cap": False})
    assert not any("max_passes" in a for a in argv4) and "pass_cap" not in r4.stats


def test_a_capped_run_that_does_not_reproduce_forgets_the_cap(stub_jar):
    run, tmp = stub_jar
    run(BGA100)
    changed = [500.0, *BGA100[1:]]               # the job is not what it was
    second, _ = run(changed)
    assert second.stats["pass_cap"]["reproduced"] is False
    assert json.loads((tmp / "memo.json").read_text()) == {}


def test_the_memo_is_off_for_the_suite_and_for_old_jars(stub_jar, monkeypatch):
    run, tmp = stub_jar
    monkeypatch.setenv(fr_pass_cap.ENV, "off")
    res, _ = run(BGA100)
    assert "pass_cap" not in res.stats and not (tmp / "memo.json").exists()
    assert fr_pass_cap.PassCap(tmp / "b.dsn", "2.2.4", (2, 2, 4), {}).key is None


# ------------------------------------------------------------- the real jar

def _build(tmp_path, name):
    from kicad_mcp.authoring import project_builder as pb
    spec = json.loads((Path(__file__).parent / "datasets" / "bga_2549"
                       / f"{name}.spec.json").read_text())
    built = pb.build_project(spec, tmp_path / "b", project_name=name, schematic=False)
    assert built.get("ok"), built
    return tmp_path / "b" / f"{name}.kicad_pcb"


def _route_record(result, wall) -> str:
    """What a route did, for a failure message (#525: a bare ``KeyError`` hid it)."""
    from kicad_mcp.autorouter.fr_budget import passes_from_log
    log = (result.get("backend_result") or {}).get("log") or ""
    keep = {k: result.get(k) for k in ("ok", "reason", "timed_out", "partial", "unconnected_after")}
    return (f"no pass_cap after {wall:.0f} s: {keep}\npasses: {passes_from_log(log)}\n"
            f"log head: {log[:3000]}\nlog tail: {log[-3000:]}")


def test_a_route_record_names_its_passes():
    line = ("Auto-routing pass #1 on board 'x' was completed in 47.28 seconds with score "
            "775.31 (18 unrouted and 12 violations)")
    said = _route_record({"ok": True, "backend_result": {"log": line}}, 820.4)
    assert "after 820 s" in said and "'score': 775.31" in said and line in said
    assert "passes: []" in _route_record({"ok": False}, 1.0)


@pytest.mark.freerouting
@pytest.mark.slow
def test_bga100_second_route_stops_at_the_learned_pass(tmp_path, monkeypatch):
    """The measured board: run 1 learns the cap from its repeated score, run 2
    of the same job stops there — same board, a fraction of the wall."""
    from kicad_mcp.autorouter.freerouting import FreeroutingJarBackend
    from kicad_mcp.autorouter.orchestrator import autoroute
    be = FreeroutingJarBackend()
    ok, why = be.available()
    if not ok or be.version not in ("2.5.0", "2.6.0"):
        pytest.skip(why or f"measured on 2.5.0, not {be.version}")
    monkeypatch.setenv(fr_pass_cap.ENV, str(tmp_path / "memo.json"))
    pcb = _build(tmp_path, "bga100_stm32f103")
    walls, results = [], []
    for i in range(2):
        t = time.monotonic()
        results.append(autoroute(pcb, be, out_pcb=tmp_path / f"r{i}.kicad_pcb",
                                 timeout_s=900.0))
        walls.append(time.monotonic() - t)
    first, second = results
    assert first["ok"] and second["ok"]
    assert "pass_cap" in first, _route_record(first, walls[0])
    assert "pass_cap" in second, _route_record(second, walls[1])
    assert first["pass_cap"]["learned"]["cap"] >= 1
    assert second["pass_cap"]["applied"] == first["pass_cap"]["learned"]["cap"]
    assert second["pass_cap"]["reproduced"] is True
    assert second["unconnected_after"] <= first["unconnected_after"]
    assert walls[1] < walls[0] / 2, walls
