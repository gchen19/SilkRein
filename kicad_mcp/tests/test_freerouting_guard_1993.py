"""SR-1993 — three loose ends around "is another Freerouting running on this box".

1. `route_serial.py` waited on a foreign Freerouting with NO ceiling, holding the
   box-wide route lock: one hung JVM (or one false positive) stopped every arm.
2. The shared predicate counted any non-ancestor process that `pgrep -f
   freerouting` listed and whose command line contained `fr_bench` — a log tail,
   an editor, a watcher loop. `fr_bench` is not even a script: it is the temp-dir
   prefix of KiCadRoutingTools' `bench/run_fr.py`, whose python leg names neither
   word and so was never seen.
3. `evals/run_scenario.py::_freerouting_busy` was a private copy of the predicate.

No router runs here. The process table is faked at `subprocess.run`; the one live
case is a childless python sleeper this test spawns and kills by its own pid, and
it is deliberately a NON-job — a live process that looked like a runner would make
every real bench on the box refuse for as long as it lived.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

import kicad_mcp.autorouter.freerouting as fr
from kicad_mcp.autorouter.freerouting import _is_fr_bench_runner, freerouting_busy

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "experiments/authoring_ab_1792/harness/route_serial.py"
sys.path.insert(0, str(REPO_ROOT / "evals"))

import run_scenario  # noqa: E402 — evals/ is not a package; imported off sys.path

JDK = "/home/user/.local/opt/jdk25/bin/java"
VPY = "/home/user/SilkRoute/kicad_mcp/.venv/bin/python"
KRT = "/home/user/SilkRoute/references/KiCadRoutingTools"

#: a kicad_mcp route: `FreeroutingJarBackend.route` argv
REAL_JOB = (f"{JDK} -jar /o/jar/freerouting-2.2.4.jar -de /tmp/kicad_mcp_autoroute_a/b.dsn "
            "-do /tmp/kicad_mcp_autoroute_a/b.ses --user_data_path=/tmp/x -host kicad-mcp -mt 1")
#: the two legs of a KRT `bench/run_fr.py` run (bench_routers.py's `route_fr` argv,
#: and the JVM `FreeroutingJarBackend.route` starts inside its `fr_bench_*` dir)
RUNNER_PY = (f"{VPY} {KRT}/bench/run_fr.py /b/tigard.kicad_pcb /o/tigard_fr.kicad_pcb "
             "--clearance 0.15 --track-width 0.15 --timeout 600")
RUNNER_JVM = (f"{JDK} -jar /o/jar/freerouting-2.2.4.jar -de /tmp/fr_bench_k3j2x9/tigard.dsn "
              "-do /tmp/fr_bench_k3j2x9/tigard.ses "
              "--user_data_path=/tmp/fr_bench_k3j2x9/freerouting_cfg -host kicad-mcp -mt 1")
#: FREEROUTING_JAR may point at a jar under any file name — `_FR_JOB_RE` is blind to it
RUNNER_JVM_RENAMED = RUNNER_JVM.replace("/o/jar/freerouting-2.2.4.jar", "/o/jar/fr-nightly.jar")
RUNNERS = [RUNNER_PY, RUNNER_JVM, RUNNER_JVM_RENAMED,
           "python3 bench/run_fr.py in.kicad_pcb out.kicad_pcb --clearance 0.2 --track-width 0.2",
           "/usr/bin/python3.12 -X dev -u run_fr.py in.kicad_pcb out.kicad_pcb"]

#: every one names `freerouting` AND `fr_bench`, and none of them routes anything
NOT_RUNNERS = [
    "tail -F /tmp/fr_bench_k3j2x9/freerouting_cfg/freerouting.log",
    "vim /home/g/notes/fr_bench_freerouting.md",
    "less /tmp/fr_bench_k3j2x9/freerouting.log",
    "bash -c while pgrep -f 'freerouting|fr_bench' >/dev/null; do sleep 20; done",
    "bash -c until ! ls /tmp/fr_bench_* ; do sleep 5; done  # wait for freerouting",
    "watch -n 5 ls /tmp/fr_bench_k3j2x9/ /tmp/freerouting",
    f"{VPY} -c import time; time.sleep(60) freerouting /tmp/fr_bench_abc/notes",
    f"{VPY} -m pytest tests/test_run_fr.py -k 'freerouting and fr_bench'",
    f"{VPY} /s/idle_waiter.py --pattern freerouting|fr_bench --then bench/run_fr.py",
    f"{VPY} /s/grep_logs.py /tmp/fr_bench_k3j2x9/freerouting.log",
    "vim references/KiCadRoutingTools/bench/run_fr.py  # the freerouting fr_bench_ adapter",
    f"{JDK} -cp /o/tools.jar LogViewer --title fr_bench freerouting.log",
    "git log --all -S fr_bench -- kicad_mcp/kicad_mcp/autorouter/freerouting.py",
]


#: The pid of every faked FOREIGN process. `freerouting_busy` drops each line whose
#: pid is in the caller's own ancestry, so a fake pid that happens to be a real
#: ancestor makes the fake job vanish: the old fixed 4242 was one on hosted CI
#: runners, which start with low pids (#206). Linux caps pids below
#: PID_MAX_LIMIT = 2**22 and macOS below 100 000, so this one names no process
#: at all — least of all one of ours.
PID_LIMIT = 2**22
FAKE_PID = PID_LIMIT + 4242

#: the predicate's own ancestry walk, kept before any test patches it
_REAL_ANCESTORS = fr._self_and_ancestors


def _table(monkeypatch, lines, seen=None, *, guard=True):
    """Answer every `pgrep` with `lines`; record what it was asked for.

    Each line's pid must be one of the caller's real ancestors (a test about
    the ancestry filter) or at least `PID_LIMIT` (a foreign process that no
    ancestry can contain). A low made-up pid is refused here, because whether
    it survives the filter depends on the machine the test runs on.
    """
    if guard:
        mine = _REAL_ANCESTORS()
        for ln in lines:
            pid = ln.partition(" ")[0]
            assert pid in mine or int(pid) >= PID_LIMIT, (
                f"fake pid {pid} could be a real ancestor; use FAKE_PID")

    def fake_run(cmd, *a, **k):
        assert cmd[0] == "pgrep", f"unexpected subprocess: {cmd}"
        if seen is not None:
            seen.append(list(cmd))
        return types.SimpleNamespace(stdout="\n".join(lines) + "\n", returncode=0)
    monkeypatch.setattr(subprocess, "run", fake_run)


# --------------------------------------------------------------------------
# 2. the shared predicate
# --------------------------------------------------------------------------

@pytest.mark.parametrize("cmd", NOT_RUNNERS)
def test_naming_fr_bench_and_freerouting_is_not_a_job(monkeypatch, cmd):
    """The defect: these were all reported as a running router."""
    _table(monkeypatch, [f"{FAKE_PID} {cmd}"])
    assert freerouting_busy() == "", f"false positive — every bench would refuse: {cmd}"


@pytest.mark.parametrize("cmd", [*RUNNERS, REAL_JOB])
def test_a_real_job_still_counts(monkeypatch, cmd):
    _table(monkeypatch, [f"{FAKE_PID} {cmd}"])
    assert freerouting_busy() == f"{FAKE_PID} {cmd}"


def test_the_python_leg_of_run_fr_is_a_runner_and_was_never_seen_before():
    """Its argv names neither `freerouting` nor `fr_bench`, so the old
    `"fr_bench" in cmd` could not match the one process it was written for."""
    assert "fr_bench" not in RUNNER_PY and "freerouting" not in RUNNER_PY
    assert _is_fr_bench_runner(RUNNER_PY)


def test_pgrep_is_asked_for_both_legs_of_the_runner(monkeypatch):
    """A rule nobody feeds is dead: `pgrep -f freerouting` lists neither the
    python leg nor a JVM on a renamed jar."""
    seen = []
    _table(monkeypatch, [], seen)
    freerouting_busy()
    assert seen and seen[0][:3] == ["pgrep", "-a", "-f"]
    pattern = re.compile(seen[0][3])       # pgrep -f takes an ERE; this one is also valid `re`
    for cmd in [*RUNNERS, REAL_JOB]:
        assert pattern.search(cmd), f"pgrep would not list: {cmd}"


def test_mixed_table_keeps_only_the_jobs_in_order(monkeypatch):
    lines = [f"{FAKE_PID + 100 + i} {c}" for i, c in enumerate(NOT_RUNNERS)]
    jobs = [f"{FAKE_PID + 901} {RUNNER_PY}", f"{FAKE_PID + 902} {RUNNER_JVM}",
            f"{FAKE_PID + 903} {REAL_JOB}"]
    _table(monkeypatch, lines[:5] + jobs[:1] + lines[5:] + jobs[1:])
    assert freerouting_busy().splitlines() == jobs


@pytest.mark.parametrize("cmd", [RUNNER_PY, RUNNER_JVM])
def test_own_ancestor_is_never_a_job_even_as_a_runner(monkeypatch, cmd):
    _table(monkeypatch, [f"{os.getppid()} {cmd}", f"{os.getpid()} {cmd}"])
    assert freerouting_busy() == ""


def test_the_fake_pid_survives_an_ancestry_holding_every_low_pid(monkeypatch):
    """The runner on which 4242 WAS an ancestor, made on purpose (#206).

    Every pid below 100 000 joins the real ancestry. The fixture's job is still
    counted, by the predicate and by run_scenario's delegate; the old fixed pid
    is dropped as "mine", which is how the hosted-CI failures read.
    """
    low = {str(p) for p in range(1, 100_000)}
    monkeypatch.setattr(fr, "_self_and_ancestors", lambda: _REAL_ANCESTORS() | low)
    assert "4242" in fr._self_and_ancestors()

    _table(monkeypatch, [f"{FAKE_PID} {REAL_JOB}"])
    assert freerouting_busy() == f"{FAKE_PID} {REAL_JOB}"
    assert run_scenario._freerouting_busy() == f"{FAKE_PID} {REAL_JOB}"

    _table(monkeypatch, [f"4242 {REAL_JOB}"], guard=False)
    assert freerouting_busy() == ""
    assert run_scenario._freerouting_busy() is None


def test_the_fixture_refuses_a_pid_that_could_be_an_ancestor(monkeypatch):
    mine = _REAL_ANCESTORS()
    low = next(p for p in range(4242, PID_LIMIT) if str(p) not in mine)
    with pytest.raises(AssertionError, match="could be a real ancestor"):
        _table(monkeypatch, [f"{low} {REAL_JOB}"])


@pytest.mark.skipif(not Path("/proc/self/cmdline").exists() or not shutil.which("pgrep"),
                    reason="needs /proc and pgrep (the predicate's own platform)")
def test_live_process_naming_both_words_is_not_a_job():
    """The issue's claim, against a real process: confirmed on main (reported),
    gone here. One childless process, killed by its own pid."""
    dummy = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)",
         "tail-like-watcher", "freerouting.log", "/tmp/fr_bench_abc/notes"])
    try:
        cmdline, deadline = "", time.monotonic() + 10
        while "fr_bench_abc" not in cmdline and time.monotonic() < deadline:
            time.sleep(0.02)       # between fork and exec the child has no argv yet
            cmdline = Path(f"/proc/{dummy.pid}/cmdline").read_bytes().decode()
        assert "freerouting" in cmdline and "fr_bench" in cmdline
        listed = subprocess.run(["pgrep", "-a", "-f", fr._FR_PGREP],
                                capture_output=True, text=True, check=False).stdout
        assert any(ln.split()[0] == str(dummy.pid) for ln in listed.splitlines()), (
            "pgrep must LIST the dummy, or this test proves nothing about the filter")
        assert not [ln for ln in freerouting_busy().splitlines()
                    if ln.split()[0] == str(dummy.pid)]
    finally:
        dummy.kill()
        dummy.wait()


# --------------------------------------------------------------------------
# 1. route_serial.py: the wait has a ceiling
# --------------------------------------------------------------------------

@pytest.fixture()
def rs(monkeypatch, tmp_path):
    # route_serial.py takes a flock, so it imports `fcntl` at its top: on a
    # platform without it (the Windows smoke lane) these tests SKIP. Nothing at
    # this file's module level may import it — that fails collection outright.
    pytest.importorskip("fcntl")
    monkeypatch.setattr(sys, "argv", ["route_serial.py"])
    monkeypatch.delenv("ROUTE_SERIAL_MAX_WAIT_S", raising=False)
    spec = importlib.util.spec_from_file_location("route_serial_1993", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "LOCK", str(tmp_path / "lock" / "fr.lock"))
    return mod


def _clock(rs, monkeypatch, sleep):
    """Give the SCRIPT a fake `time.sleep`, and nobody else.

    `rs.time` is the real `time` module, so `setattr(rs.time, "sleep", …)`
    replaces it for every thread in the worker: measured under xdist, some
    other back-off loop then spun on the instant sleep and its 0.001, 0.002, …
    delays landed in this test's ledger.
    """
    monkeypatch.setattr(rs, "time", types.SimpleNamespace(sleep=sleep, time=time.time))


class _NoCeiling(AssertionError):
    pass


def _stuck(rs, monkeypatch, lines=(f"5151 {REAL_JOB}",)):
    """A foreign job that never exits; returns the list of sleeps taken."""
    slept = []
    monkeypatch.setattr(rs, "foreign_fr", lambda: list(lines))

    def sleep(s):
        slept.append(s)
        if len(slept) > 100_000:
            raise _NoCeiling
    _clock(rs, monkeypatch, sleep)
    return slept


def test_the_default_ceiling_outlasts_a_real_route(rs):
    """A route here runs with timeout_s=1200; the ceiling must not cut a
    legitimate neighbour short, and it must exist."""
    assert 1200 < rs.DEFAULT_MAX_WAIT_S < float("inf")
    assert rs.resolve_max_wait() == rs.DEFAULT_MAX_WAIT_S
    assert rs.DEFAULT_MAX_WAIT_S % rs.POLL_S == 0, "the ceiling lands on a poll"


def test_wait_gives_up_at_the_default_ceiling_and_names_the_process(rs, monkeypatch):
    slept = _stuck(rs, monkeypatch)
    with pytest.raises(rs.ForeignFreeroutingTimeout) as ei:
        rs.wait_for_foreign_fr()
    assert sum(slept) == rs.DEFAULT_MAX_WAIT_S == ei.value.waited
    assert ei.value.blocking == [f"5151 {REAL_JOB}"]
    assert "5151" in str(ei.value) and "freerouting-2.2.4.jar" in str(ei.value)


def test_a_job_that_exits_before_the_ceiling_is_still_just_waited_on(rs, monkeypatch):
    polls = iter([[REAL_JOB]] * 3 + [[]])
    monkeypatch.setattr(rs, "foreign_fr", lambda: next(polls))
    _clock(rs, monkeypatch, lambda s: None)
    assert rs.wait_for_foreign_fr(4 * rs.POLL_S) == 3 * rs.POLL_S


def test_no_limit_waits_past_the_default(rs, monkeypatch):
    n = rs.DEFAULT_MAX_WAIT_S // rs.POLL_S + 50
    polls = iter([[REAL_JOB]] * n + [[]])
    monkeypatch.setattr(rs, "foreign_fr", lambda: next(polls))
    _clock(rs, monkeypatch, lambda s: None)
    assert rs.wait_for_foreign_fr(None) == n * rs.POLL_S > rs.DEFAULT_MAX_WAIT_S


@pytest.mark.parametrize("text,want", [("none", None), ("INF", None), ("off", None),
                                       ("0", 0.0), ("90", 90.0), ("7200.5", 7200.5)])
def test_parse_max_wait(rs, text, want):
    assert rs.parse_max_wait(text) == want


@pytest.mark.parametrize("text", ["-1", "soon", "nan", ""])
def test_parse_max_wait_rejects_garbage(rs, text):
    with pytest.raises(ValueError):
        rs.parse_max_wait(text)


def test_the_flag_beats_the_env_beats_the_default(rs, monkeypatch):
    monkeypatch.setenv(rs.MAX_WAIT_ENV, "120")
    assert rs.resolve_max_wait() == 120.0
    assert rs.resolve_max_wait("none") is None
    monkeypatch.setenv(rs.MAX_WAIT_ENV, "none")
    assert rs.resolve_max_wait() is None
    assert rs.resolve_max_wait("30") == 30.0


def _boards(tmp_path):
    src, dst = tmp_path / "a.kicad_pcb", tmp_path / "out" / "b.kicad_pcb"
    dst.parent.mkdir()
    src.write_text("(kicad_pcb)")
    return src, dst


def _no_route(monkeypatch):
    from kicad_mcp.tools import routing

    def boom(*a, **k):
        pytest.fail("routed while a foreign Freerouting was still running")
    monkeypatch.setattr(routing, "autoroute", boom)


def test_main_records_the_ceiling_as_a_failed_route(rs, monkeypatch, tmp_path, capsys):
    """Non-zero exit, the blocker named on stderr, and a route.json that says so."""
    slept = _stuck(rs, monkeypatch, [f"5151 {REAL_JOB}", f"6262 {RUNNER_PY}"])
    _no_route(monkeypatch)
    src, dst = _boards(tmp_path)
    rec_path = Path(str(dst) + ".route.json")
    rec_path.write_text(json.dumps({"ok": True, "stale": "an earlier pass"}))

    status = rs.main(["route_serial.py", str(src), str(dst), "best"])

    assert status == rs.EXIT_WAIT_CEILING != 0
    assert sum(slept) == rs.DEFAULT_MAX_WAIT_S
    rec = json.loads(rec_path.read_text())
    assert rec["ok"] is False and "stale" not in rec
    assert rec["error"] == "foreign_freerouting_wait_ceiling"
    assert rec["_blocking"] == [f"5151 {REAL_JOB}", f"6262 {RUNNER_PY}"]
    assert rec["_waited_for_foreign_fr_s"] == rs.DEFAULT_MAX_WAIT_S == rec["_max_wait_s"]
    assert "5151" in rec["reason"] and "6262" in rec["reason"]
    assert not dst.exists(), "nothing was routed, so no board may appear"
    io = capsys.readouterr()
    assert "5151" in io.err and "run_fr.py" in io.err and "not routed" in io.err
    assert json.loads(io.out.strip().splitlines()[-1])["ok"] is False
    fcntl = rs.fcntl                    # the script's own; never imported up here
    with open(rs.LOCK, "w") as lk:      # the queue gets its lock back
        fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)


@pytest.mark.parametrize("how", ["flag", "flag=", "env"])
def test_main_honours_an_overridden_ceiling(rs, monkeypatch, tmp_path, how):
    slept = _stuck(rs, monkeypatch)
    _no_route(monkeypatch)
    src, dst = _boards(tmp_path)
    argv = ["route_serial.py", str(src), str(dst)]
    if how == "flag":
        argv += ["--max-wait-s", "45"]
    elif how == "flag=":
        argv.insert(1, "--max-wait-s=45")
    else:
        monkeypatch.setenv(rs.MAX_WAIT_ENV, "45")
    assert rs.main(argv) == rs.EXIT_WAIT_CEILING
    assert sum(slept) == 45
    assert json.loads(Path(str(dst) + ".route.json").read_text())["_max_wait_s"] == 45


def test_zero_refuses_at_once(rs, monkeypatch, tmp_path):
    slept = _stuck(rs, monkeypatch)
    _no_route(monkeypatch)
    src, dst = _boards(tmp_path)
    assert rs.main(["route_serial.py", str(src), str(dst), "--max-wait-s", "0"]) == 3
    assert slept == []


def test_no_limit_from_the_cli_routes_after_a_wait_longer_than_the_default(
        rs, monkeypatch, tmp_path):
    from kicad_mcp.tools import routing
    n = rs.DEFAULT_MAX_WAIT_S // rs.POLL_S + 4
    polls = iter([[REAL_JOB]] * n + [[]])
    monkeypatch.setattr(rs, "foreign_fr", lambda: next(polls))
    _clock(rs, monkeypatch, lambda s: None)
    monkeypatch.setattr(routing, "autoroute",
                        lambda pcb, **kw: {"ok": True, "engine_chosen": kw["engine"]})
    src, dst = _boards(tmp_path)
    assert rs.main(["route_serial.py", str(src), str(dst), "krt", "--max-wait-s", "none"]) == 0
    rec = json.loads(Path(str(dst) + ".route.json").read_text())
    assert rec["ok"] is True and rec["_waited_for_foreign_fr_s"] == n * rs.POLL_S
    assert dst.read_text() == "(kicad_pcb)"


def test_the_script_exits_with_mains_status():
    """`main()` returning 3 is no use if `__main__` drops it."""
    assert "sys.exit(main(sys.argv))" in SCRIPT.read_text()


# --------------------------------------------------------------------------
# 3. evals/run_scenario.py delegates
# --------------------------------------------------------------------------

def test_run_scenario_has_no_pgrep_of_its_own(monkeypatch):
    """It answers with whatever the shared predicate says — first line, or None."""
    monkeypatch.setattr(fr, "freerouting_busy", lambda: "11 a job\n22 another")
    assert run_scenario._freerouting_busy() == "11 a job"
    monkeypatch.setattr(fr, "freerouting_busy", lambda: "")
    assert run_scenario._freerouting_busy() is None
    assert "pgrep" not in "".join(
        ln for ln in Path(run_scenario.__file__).read_text().splitlines()
        if "subprocess.run" in ln)


def test_run_scenario_does_not_refuse_itself(monkeypatch):
    """The private copy never dropped its own ancestors (the SR-1454 defect)."""
    own = (f"{os.getppid()} bash -lc {VPY} evals/run_scenario.py s.json "
           "# after /o/jar/freerouting-2.2.4.jar finishes")
    own_jvm = f"{os.getppid()} {REAL_JOB}"
    _table(monkeypatch, [own, own_jvm])
    assert run_scenario._freerouting_busy() is None


@pytest.mark.parametrize("cmd", [
    "vim /home/g/notes/freerouting-2.4.1.jar.md",
    "tail -F /tmp/fr_bench_k3j2x9/freerouting.log",
    f"{VPY} -m pytest -k 'fr_bench and not freerouting'",
])
def test_run_scenario_does_not_count_a_command_line(monkeypatch, cmd):
    _table(monkeypatch, [f"{FAKE_PID} {cmd}"])
    assert run_scenario._freerouting_busy() is None


@pytest.mark.parametrize("cmd", [
    REAL_JOB, RUNNER_PY, RUNNER_JVM,
    # the private copy's deny list (`bash -c|shell-snapshots|idle_waiter`) hid
    # a real JVM whose own arguments carried one of those words
    REAL_JOB.replace("/tmp/x", "/home/g/.claude/shell-snapshots/fr_cfg"),
    REAL_JOB.replace("b.dsn", "idle_waiter.dsn"),
])
def test_run_scenario_still_refuses_on_a_real_job(monkeypatch, cmd):
    _table(monkeypatch, [f"{FAKE_PID} {cmd}"])
    assert run_scenario._freerouting_busy() == f"{FAKE_PID} {cmd}"


def test_run_scenario_fails_closed_when_the_predicate_cannot_be_imported(monkeypatch):
    monkeypatch.setitem(sys.modules, "kicad_mcp.autorouter.freerouting", None)
    out = run_scenario._freerouting_busy()
    assert isinstance(out, str) and "guard unavailable" in out
