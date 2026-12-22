"""Eval-harness defects found in the paid trials of 2026-12-15 (#209).

1. Every seeded scenario's ``seed.tree_sha256`` matches its committed fixture,
   so a fixture edit (the public-export scrub changed one line of the
   rf_layout_rules seed) fails CI instead of an eval run.
2. A timed-out agent turn takes its whole process tree with it: the MCP
   server and a Freerouting child it started used to outlive the run and make
   every later run of the panel refuse as infra.
3. A timed-out turn's spend is counted toward ``--max-usd``, marked estimated.

Offline: no key, no agent. The agent is a fake ``claude`` that spawns
grandchildren and sleeps.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
EVALS = REPO / "evals"
PAID = EVALS / "paid"


def _load(name: str, where: Path):
    spec = importlib.util.spec_from_file_location(f"s209_{name}", where / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(where))
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(where))
    return mod


rs = _load("run_scenario", EVALS)
sess = _load("agent_session", EVALS)
sp = _load("scenario_panel", PAID)

needs_proc = pytest.mark.skipif(not Path("/proc/self/stat").exists(),
                                reason="process-tree reaping is exercised on Linux")

OPUS = "claude-opus-5-5"


# ------------------------------------------------------------ 1. seed pins

def _seeded() -> list[tuple[str, dict]]:
    out = []
    for path in sorted((EVALS / "scenarios").glob("*.json")):
        seed = json.loads(path.read_text()).get("seed")
        if seed:
            out.append((path.stem, seed))
    return out


def _committed_copy(src: Path, dest: Path) -> Path:
    """The fixture as git tracks it, so a stray local file cannot mask drift."""
    try:
        names = subprocess.run(["git", "ls-files", "-z", "--", "."], cwd=src,
                               capture_output=True, check=True,
                               timeout=60).stdout.decode().split("\0")
    except (OSError, subprocess.SubprocessError):
        return src  # no git (an sdist): the tree on disk is the fixture
    for name in filter(None, names):
        (dest / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src / name, dest / name)
    return dest


def test_there_are_seeded_scenarios():
    assert len(_seeded()) >= 9


@pytest.mark.parametrize(("sid", "seed"), _seeded(), ids=[s for s, _ in _seeded()])
def test_seed_pin_matches_the_committed_fixture(sid, seed, tmp_path):
    assert seed.get("tree_sha256"), f"{sid}: a seeded scenario must pin its fixture"
    src = EVALS / seed["from"]
    assert src.is_dir(), f"{sid}: seed fixture {seed['from']} is missing"
    got = rs._tree_sha256(_committed_copy(src, tmp_path / "fx"))
    assert got == seed["tree_sha256"], (
        f"{sid}: {seed['from']} hashes {got}, the scenario pins "
        f"{seed['tree_sha256']}. A fixture changed: re-pin deliberately and say "
        f"why in the fixture's README (run_scenario refuses the run otherwise).")


# --------------------------------------------------------- 2. process tree

# A fake agent: one grandchild in its process group, one that escapes into its
# own session (as a JVM launched with setsid would), then it hangs.
HANG = r"""
import json, os, subprocess, sys, time
sleeper = [sys.executable, "-c", "import time; time.sleep(120)"]
a = subprocess.Popen(sleeper)
b = subprocess.Popen(sleeper, start_new_session=True)
with open(sys.argv[1], "w") as fh:
    json.dump([os.getpid(), a.pid, b.pid], fh)
time.sleep(120)
"""

# The CLI exits normally but leaves an orphan behind.
LEAVE = r"""
import json, os, subprocess, sys
a = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
with open(sys.argv[1], "w") as fh:
    json.dump([os.getpid(), a.pid], fh)
"""


def _alive(pid: int) -> bool:
    try:
        state = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    return state[state.rfind(")") + 2] not in "ZX"


def _wait_for(path: Path, timeout: float = 20.0) -> list[int]:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if path.exists() and path.read_text():
            return json.loads(path.read_text())
        time.sleep(0.05)
    pytest.fail("the fake agent never wrote its pids")


def _gone(pids, timeout: float = 5.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not any(_alive(p) for p in pids):
            return True
        time.sleep(0.05)
    return False


@needs_proc
def test_a_timeout_reaps_the_whole_tree(tmp_path):
    pids_file = tmp_path / "pids.json"
    script = tmp_path / "hang.py"
    script.write_text(HANG)
    with (tmp_path / "out").open("w") as out:
        rc, reaped = sess.run_agent([sys.executable, str(script), str(pids_file)],
                                    cwd=tmp_path, stdout=out, stderr=out,
                                    env=dict(os.environ), timeout=2.0, grace_s=5.0)
    pids = _wait_for(pids_file)
    assert rc == "timeout(2s)"
    assert _gone(pids), f"left running: {[p for p in pids if _alive(p)]}"
    # The escaped grandchild is found through the tree, not the group.
    assert pids[2] in reaped["terminated"] + reaped["killed"]
    assert os.getpid() not in reaped["terminated"] + reaped["killed"]


@needs_proc
def test_a_clean_exit_still_reaps_what_it_left(tmp_path):
    pids_file = tmp_path / "pids.json"
    script = tmp_path / "leave.py"
    script.write_text(LEAVE)
    with (tmp_path / "out").open("w") as out:
        rc, reaped = sess.run_agent([sys.executable, str(script), str(pids_file)],
                                    cwd=tmp_path, stdout=out, stderr=out,
                                    env=dict(os.environ), timeout=30.0, grace_s=5.0)
    pids = _wait_for(pids_file)
    assert rc == 0
    assert _gone(pids)
    assert pids[1] in reaped["terminated"] + reaped["killed"]


@needs_proc
def test_a_child_that_ignores_sigterm_is_killed(tmp_path):
    script = tmp_path / "stubborn.py"
    script.write_text("import signal, time\n"
                      "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                      "time.sleep(120)\n")
    with (tmp_path / "out").open("w") as out:
        rc, reaped = sess.run_agent([sys.executable, str(script)], cwd=tmp_path,
                                    stdout=out, stderr=out, env=dict(os.environ),
                                    timeout=1.0, grace_s=1.0)
    assert rc == "timeout(1s)"
    assert reaped["killed"], reaped


def test_a_recycled_leader_pid_matches_nothing():
    table = {100: {"ppid": 1, "pgid": 100, "sid": 100, "start": "new"},
             101: {"ppid": 100, "pgid": 100, "sid": 100, "start": "x"}}
    assert sess.session_members(100, "old", table) == {}
    assert set(sess.session_members(100, "new", table)) == {100, 101}


def test_session_members_follow_descendants_and_orphans():
    table = {
        200: {"ppid": 1, "pgid": 200, "sid": 200, "start": "a"},     # leader
        201: {"ppid": 200, "pgid": 201, "sid": 201, "start": "b"},   # setsid child
        202: {"ppid": 201, "pgid": 201, "sid": 201, "start": "c"},   # its child
        203: {"ppid": 1, "pgid": 200, "sid": 200, "start": "d"},     # orphan
        300: {"ppid": 1, "pgid": 300, "sid": 300, "start": "e"},     # unrelated
    }
    assert set(sess.session_members(200, "a", table)) == {200, 201, 202, 203}


# Driven through the real run_scenario.run(): a fake claude that streams one
# assistant message with usage, starts a "Freerouting" grandchild and hangs.
FAKE_CLAUDE = r"""#!/usr/bin/env python3
import json, os, subprocess, sys, time
sleeper = [sys.executable, "-c", "import time; time.sleep(120)"]
fr = subprocess.Popen(sleeper, start_new_session=True)
with open(os.environ["FAKE_CLAUDE_PIDS"], "w") as fh:
    json.dump([os.getpid(), fr.pid], fh)
usage = {"input_tokens": 1000, "cache_creation_input_tokens": 0,
         "cache_read_input_tokens": 0, "output_tokens": 100000}
print(json.dumps({"type": "system", "subtype": "init", "session_id": "s1"}))
for block in range(2):  # the stream repeats one message's usage per block
    print(json.dumps({"type": "assistant", "session_id": "s1", "message": {
        "id": "msg_1", "model": "claude-opus-5-5", "usage": usage,
        "content": [{"type": "text", "text": "working"}]}}), flush=True)
time.sleep(120)
"""


@needs_proc
def test_a_timed_out_run_is_reaped_and_its_cost_counted(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "claude").write_text(FAKE_CLAUDE)
    (bindir / "claude").chmod(0o755)
    pids_file = tmp_path / "pids.json"
    monkeypatch.setenv("FAKE_CLAUDE_PIDS", str(pids_file))
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    monkeypatch.setenv(rs.EVALS_CACHE_ENV, str(tmp_path / "cache"))
    monkeypatch.setattr(rs, "venv_preflight", lambda *a, **k: None)
    monkeypatch.setattr(rs, "_freerouting_busy", lambda: None)
    monkeypatch.setattr(rs, "_resolved_server_path", lambda p: "x")
    spath = tmp_path / "s.json"
    spath.write_text(json.dumps({"id": "hang", "timeout_s": 3, "max_turns": 5,
                                 "prompt": "go", "rubric": {"process": {}}}))

    rs.run(spath, "stub-model", tmp_path / "runs", None, None, max_budget_usd=50.0)

    pids = _wait_for(pids_file)
    assert _gone(pids), f"left running: {[p for p in pids if _alive(p)]}"
    meta = json.loads(next((tmp_path / "runs" / "hang").glob("*/meta.json")).read_text())
    turn = meta["turns"][0]
    assert str(turn["exit"]).startswith("timeout(")
    assert pids[1] in turn["reaped"]["terminated"] + turn["reaped"]["killed"]
    # One message, counted once: (1000 * 4 + 100000 * 20) / 1e6 = $2.004 list.
    est = turn["cost_estimate"]
    assert est["estimated"] and est["source"] == "transcript_usage"
    assert est["messages"] == 1
    assert est["usd"] == pytest.approx(2.004 * sess.ESTIMATE_SCALE, abs=1e-4)
    assert meta["turn_totals"]["total_cost_usd"] == pytest.approx(est["usd"])
    assert meta["turn_totals"]["cost_estimated"] is True
    # ...and the panel reads it back as spend.
    row = sp.read_run(tmp_path / "runs")
    assert row["cost_usd"] == pytest.approx(est["usd"])
    assert row["cost_estimated"] is True


# ------------------------------------------------------------------ 3. cost

def _assistant(mid, usage, model=OPUS):
    return {"type": "assistant", "message": {"id": mid, "model": model,
                                             "usage": usage}}


def test_usage_is_priced_once_per_message_at_list_price():
    u = {"input_tokens": 1_000_000, "output_tokens": 0}
    events = [_assistant("m1", u), _assistant("m1", u),
              _assistant("m2", {"cache_read_input_tokens": 1_000_000}),
              {"type": "user"}]
    usd, n, unpriced = sess.transcript_usage_usd(events)
    assert (n, unpriced) == (2, [])
    assert usd == pytest.approx(4.00 + 0.20)


def test_a_dated_model_id_prices_as_its_family():
    usd, _, unpriced = sess.transcript_usage_usd(
        [_assistant("m", {"output_tokens": 1_000_000}, "claude-opus-5-5-20261101")])
    assert unpriced == [] and usd == pytest.approx(20.0)


def test_unpriceable_or_empty_usage_charges_the_turn_cap():
    est = sess.estimate_turn_cost(
        [_assistant("m", {"output_tokens": 10}, "mystery-model")], usd_cap=7.5)
    assert (est["usd"], est["source"]) == (7.5, "turn_cap")
    assert est["unpriced_models"] == ["mystery-model"]
    assert sess.estimate_turn_cost([], usd_cap=3.0)["usd"] == 3.0
    # No cap: the (zero) usage figure stands, still flagged as an estimate.
    none = sess.estimate_turn_cost([], usd_cap=None)
    assert none["usd"] == 0.0 and none["estimated"] is True


def test_turn_cost_prefers_the_cli_figure():
    assert sess.turn_cost({"result": {"total_cost_usd": 1.25},
                           "cost_estimate": {"usd": 9.0}}) == 1.25
    assert sess.turn_cost({"result": {}, "cost_estimate": {"usd": 9.0}}) == 9.0
    assert sess.turn_cost({"skipped": "x"}) == 0.0


def test_an_estimated_turn_shrinks_the_next_turns_budget():
    meta = [{"result": {"total_cost_usd": 2.0}},
            {"result": {}, "cost_estimate": {"usd": 5.0}}]
    assert rs._usd_left(10.0, meta) == pytest.approx(3.0)


def test_the_panel_counts_an_estimated_run_toward_max_usd(tmp_path, monkeypatch):
    d = tmp_path / "evals"
    (d / "scenarios").mkdir(parents=True)
    for sid in ("a", "b"):
        (d / "scenarios" / f"{sid}.json").write_text(
            json.dumps({"id": sid, "est_usd": {OPUS: 1.0}}))
    monkeypatch.setattr(sp, "EVALS", d)
    calls = []

    def fake_run_one(scenario, model, run_root, max_budget_usd=None):
        calls.append(scenario)
        # "a" timed out: no CLI figure, its transcript priced at $9.
        return {"scenario": scenario, "verdict": "fail", "cost_usd": 9.0,
                "cost_estimated": True}

    monkeypatch.setattr(sp, "run_one", fake_run_one)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    out = tmp_path / "rep.json"
    assert sp.main(["--model", OPUS, "--scenarios", "a,b", "--max-usd", "9.5",
                    "--out", str(out), "--runs-dir", str(tmp_path / "runs")]) == 0
    rep = json.loads(out.read_text())
    assert calls == ["a"]  # b ($1 est.) no longer fits in the $0.50 left
    assert rep["billed_this_run_usd"] == pytest.approx(9.0)
    assert rep["billed_estimated_usd"] == pytest.approx(9.0)
    assert [s["scenario"] for s in rep["skipped"]] == ["b"]
