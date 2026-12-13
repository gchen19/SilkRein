"""SR-1971 — `route_serial.py` must wait on a real Freerouting, never on a command line.

`experiments/authoring_ab_1792/harness/route_serial.py` holds a box-wide flock and,
inside it, waits while another session's Freerouting is running. Its own predicate
was `pgrep -af java` kept when the line contained "freerouting" and not this pid as
a substring. Round 4 of SR-1792 launched a route as

    FREEROUTING_JAVA=/home/user/.local/opt/jdk25/bin/java … route_serial.py …

and the wrapper waited on its own launch shell while holding the lock: the whole
route queue stood still for ~25 minutes.

No router runs here. The process table is faked at `subprocess.run`, plus one live
case against a harmless childless `sleep` process this test spawns and kills by pid.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

SCRIPT = (Path(__file__).resolve().parents[2]
          / "experiments/authoring_ab_1792/harness/route_serial.py")

JDK = "/home/user/.local/opt/jdk25/bin/java"
REAL_JOB = (f"5151 {JDK} -jar /o/jar/freerouting-2.2.4.jar -de b.dsn -do b.ses "
            "--user_data_path=/tmp/x -host kicad-mcp -mt 1")
#: the round-4 line: an environment assignment and a script path, no JVM anywhere
LAUNCH = (f"bash -c FREEROUTING_JAVA={JDK} PYTHONPATH=/wt/kicad_mcp python "
          "/wt/experiments/authoring_ab_1792/harness/route_serial.py a.kicad_pcb "
          "b.kicad_pcb best  # freerouting via route.sh")


@pytest.fixture()
def rs(monkeypatch):
    """The script as a module. Importing it must not route anything.

    SR-1993: it imports `fcntl` for its flock, so where that module does not exist
    (the Windows smoke lane) every test here skips instead of erroring.
    """
    pytest.importorskip("fcntl")
    monkeypatch.setattr(sys, "argv", ["route_serial.py"])
    spec = importlib.util.spec_from_file_location("route_serial_1971", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _table(monkeypatch, lines):
    """Answer every `pgrep` with `lines`, whatever pattern it was asked for."""
    def fake_run(cmd, *a, **k):
        assert cmd[0] == "pgrep", f"unexpected subprocess: {cmd}"
        return types.SimpleNamespace(stdout="\n".join(lines) + "\n", returncode=0)
    monkeypatch.setattr(subprocess, "run", fake_run)


def test_a_launch_line_naming_java_and_freerouting_is_not_a_router(rs, monkeypatch):
    """The SR-1971 deadlock: own launch shell, and a sibling arm's identical one."""
    _table(monkeypatch, [f"{os.getppid()} {LAUNCH}", f"4242 {LAUNCH}"])
    assert rs.foreign_fr() == []


def test_a_foreign_jvm_on_the_jar_is_waited_on(rs, monkeypatch):
    _table(monkeypatch, [f"{os.getppid()} {LAUNCH}", f"4242 {LAUNCH}", REAL_JOB])
    assert rs.foreign_fr() == [REAL_JOB]


def test_own_ancestor_is_never_foreign_even_if_it_looks_like_a_job(rs, monkeypatch):
    own = REAL_JOB.replace("5151", str(os.getppid()), 1)
    _table(monkeypatch, [own])
    assert rs.foreign_fr() == []


def test_self_exclusion_is_by_pid_not_by_substring(rs, monkeypatch):
    """The other half of the old predicate: `str(getpid()) not in line` dropped any
    FOREIGN router whose pid or arguments merely contained this pid's digits — a
    real job went unseen and two routers ran at once."""
    me = str(os.getpid())
    by_pid = REAL_JOB.replace("5151", f"9{me}9", 1)
    by_arg = REAL_JOB.replace("/tmp/x", f"/tmp/fr_{me}", 1)
    _table(monkeypatch, [by_pid, by_arg])
    assert rs.foreign_fr() == [by_pid, by_arg]


def _cmdline(pid) -> str:
    """The command line of a live process. SR-2078: `/proc` where there is one,
    `ps` where there is not (the macOS runner) — reading `/proc` there raised
    FileNotFoundError before the test asserted anything."""
    proc = Path(f"/proc/{pid}/cmdline")
    if proc.exists():
        return proc.read_bytes().decode()
    return subprocess.run(["ps", "-o", "command=", "-p", str(pid)],
                          capture_output=True, text=True, check=False).stdout


def test_live_shell_with_freerouting_java_in_its_command_line(rs):
    """The issue's repro, against a real process this test owns.

    One process with no children (a `bash -c '…; sleep 60'` would leave its
    `sleep` behind when the shell is killed), so killing its pid is the cleanup.
    """
    dummy = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)",
         "FREEROUTING_JAVA=/x/java", "route.sh", "freerouting"])
    try:
        cmdline, deadline = "", time.monotonic() + 10
        while "FREEROUTING_JAVA=/x/java" not in cmdline and time.monotonic() < deadline:
            time.sleep(0.02)       # between fork and exec the child has no argv yet
            cmdline = _cmdline(dummy.pid)
        assert "FREEROUTING_JAVA=/x/java" in cmdline and "freerouting" in cmdline
        assert not [ln for ln in rs.foreign_fr() if ln.split()[0] == str(dummy.pid)]
    finally:
        dummy.kill()
        dummy.wait()


def test_it_waits_while_a_foreign_router_runs_and_stops_when_it_exits(rs, monkeypatch, capsys):
    """Policy: WAIT, not refuse — poll until the foreign job is gone."""
    polls = iter([[REAL_JOB], [REAL_JOB], []])
    slept = []
    monkeypatch.setattr(rs, "foreign_fr", lambda: next(polls))
    monkeypatch.setattr(rs.time, "sleep", slept.append)
    assert rs.wait_for_foreign_fr() == 2 * rs.POLL_S
    assert slept == [rs.POLL_S, rs.POLL_S]
    assert "waiting on 1 foreign Freerouting job" in capsys.readouterr().err


def test_main_routes_only_after_the_foreign_router_is_gone(rs, monkeypatch, tmp_path, capsys):
    from kicad_mcp.tools import routing

    events = []
    polls = iter([[REAL_JOB], []])

    def fr():
        busy = next(polls)
        events.append("busy" if busy else "free")
        return busy

    def fake_autoroute(pcb, **kw):
        events.append("route")
        return {"ok": True, "engine_chosen": kw["engine"]}

    monkeypatch.setattr(rs, "foreign_fr", fr)
    monkeypatch.setattr(rs.time, "sleep", lambda s: events.append("sleep"))
    monkeypatch.setattr(rs, "LOCK", str(tmp_path / "lock" / "fr.lock"))
    monkeypatch.setattr(routing, "autoroute", fake_autoroute)
    src, dst = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    src.write_text("(kicad_pcb)")
    src.with_suffix(".kicad_pro").write_text("{}")

    rs.main(["route_serial.py", str(src), str(dst), "krt"])

    assert events == ["busy", "sleep", "free", "route"]
    assert dst.read_text() == "(kicad_pcb)" and dst.with_suffix(".kicad_pro").exists()
    rec = json.loads(Path(str(dst) + ".route.json").read_text())
    assert rec["_waited_for_foreign_fr_s"] == rs.POLL_S and rec["engine_chosen"] == "krt"
    assert json.loads(capsys.readouterr().out)["ok"] is True
