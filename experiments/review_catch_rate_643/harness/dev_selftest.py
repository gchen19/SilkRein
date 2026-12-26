"""Offline test of the development loop: made-up boards, a fake CLI, the real sandbox (#643).

No model call and no real fixture. Needs bubblewrap and the mounted tools, as ``selftest.py`` does.
Run it after any change: ``python harness/dev_selftest.py``.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from sandbox import HOME

HERE = Path(__file__).resolve().parent
BOARDS = {"full": [f"b{i}" for i in range(1, 9)], "pilot": ["p1", "p2"]}

#: Bare catches a fault marked "easy". SilkRein catches all, and calls its tool, unless the fault is "easy".
FAKE_CLI = """#!/usr/bin/python3
import json, os, pathlib, sys
assert os.environ["ANTHROPIC_API_KEY"] == "dummy"
flag = lambda n: sys.argv[sys.argv.index(n) + 1]
mark = pathlib.Path("board.kicad_pcb").read_text()
if "crash" in mark:
    sys.exit("no answer")
tool = pathlib.Path("/opt/silkrein/packages")
servers = [{"name": n, "status": "connected"} for n in json.load(open(flag("--mcp-config")))["mcpServers"]]
print(json.dumps({"type": "system", "subtype": "init", "claude_code_version": "VERSION", "model": flag("--model"),
                  "mcp_servers": servers, "tools": []}))
hit = "easy" in mark
if servers and "hard" in mark:
    hit = True
    print(json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "1", "name": "mcp__silkrein__check_x", "input": {}}]}}))
tree = (tool / "MARK").read_text() if (tool / "MARK").exists() else "pinned"
found = [{"rank": 1, "location": "U1", "problem": "CAUGHT" if hit else "other", "evidence": tree if servers else "none",
          "severity": "major", "confidence": "low"}]
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "num_turns": 1, "total_cost_usd": 0.5,
                  "structured_output": {"findings": found, "verdict": "SHIP"}}))
"""

#: ``dev_loop.py`` with a judge that reads the fake answers. No model is called.
FAKE_JUDGE = """import json, os, sys
import dev_loop, grade

def _ask(prompt, model, key):
    found = json.loads(prompt.split("\\nFINDINGS\\n")[1].split("\\n\\nAnswer with")[0])
    return {"findings": [{"rank": f["rank"], "match": "full" if "CAUGHT" in f["problem"] else "none", "why": ""}
                         for f in found]}, 0.0

grade._ask = _ask
grade.PROMPT += os.environ.get("PROMPT_EDIT", "")
sys.exit(dev_loop.main())
"""


class Loop:
    """A made-up ``REVIEW_EVAL_HOME`` and the CLI run against it."""

    def __init__(self, tmp: Path):
        self.home, self.dev = tmp / "home", tmp / "home/dev"
        self.fixtures, self.key = self.home / "sealed/fixtures", tmp / "key"
        self.key.write_text("dummy")
        (self.home / "sealed/keys").mkdir(parents=True)
        (self.home / "opt").symlink_to(HOME / "opt")
        for stage, boards in BOARDS.items():
            for b in boards:
                self.board(stage, b)
        self.config = tmp / "dev.json"
        self.cli = self.fake("2.1.357")
        self.judge_script = tmp / "fake_judge.py"
        self.judge_script.write_text(FAKE_JUDGE)

    def board(self, stage: str, b: str) -> None:
        for v, mark in (("clean", "clean"), ("v1", "easy"), ("v2", "hard")):
            d = self.fixtures / stage / b / v
            d.mkdir(parents=True)
            (d / "board.kicad_pcb").write_text(mark)
        fault = dict.fromkeys(("location", "mechanism", "limit", "proof", "accept", "reject"), "x")
        # A held-out key is not JSON here, so opening one would end the test.
        held = b in ("b2", "b3", "b5", "b8")
        (self.home / f"sealed/keys/{b}.json").write_text("sealed" if held else json.dumps(
            {"leak_terms": ["zzz"], "defects": {"v1": fault, "v2": fault}}))

    def fake(self, version: str) -> Path:
        f = self.home / f"claude-{version}"
        f.write_text(FAKE_CLI.replace("VERSION", version))
        f.chmod(0o755)
        self.config.write_text(json.dumps({"claude_binary": str(f), "claude_version": version}))
        return f

    def __call__(self, *args: str, fails: str = "", script: Path = HERE / "dev_loop.py", edit: str = "") -> str:
        env = {**os.environ, "REVIEW_EVAL_HOME": str(self.home), "PYTHONPATH": str(HERE), "PROMPT_EDIT": edit}
        r = subprocess.run([sys.executable, str(script), *args], capture_output=True, text=True,
                           check=False, env=env, stdin=subprocess.DEVNULL)
        text = r.stdout + r.stderr
        assert (fails in text and r.returncode) if fails else not r.returncode, (args, text)
        return text

    def plan(self, name: str, *args: str, **kw) -> str:
        return self("plan", name, "--config", str(self.config), "--model", "claude-haiku-5-5",
                    "--max-usd-each", "1", *args, **kw)

    def run(self, name: str, usd: str = "100", more: tuple = (), **kw) -> str:
        return self("run", name, "--key-file", str(self.key), "--max-usd", usd, *more, **kw)

    def schedule(self, name: str) -> dict:
        return json.loads((self.dev / f"iterations/{name}/schedule.json").read_text())

    def judge(self, name: str, who: str = "sonnet", **kw) -> str:
        return self("judge", name, "--judge", who, "--key-file", str(self.key), "--max-usd", "1",
                    script=self.judge_script, **kw)

    def tree(self, folder: Path) -> Path:
        """A checkout: a copy of the pinned SilkRein's source."""
        for part in ("packages", "kicad_mcp/kicad_mcp"):
            shutil.copytree(self.home / "opt/silkrein" / part, folder / part)
        return folder


def refusals(loop: Loop) -> None:
    for args in (("--faults", "b2v1"), ("--faults", "b1v1,b8v2"), ("--clean", "b3"), ("--clean", "b1,b5")):
        loop.plan("no", *args, fails="refused")
    loop.plan("no", "--faults", "b1v9", fails="no such fault")
    f = loop.dev / "iterations/cal/schedule.json"
    good = f.read_text()
    for edit in ({"board": "b2"}, {"variant": "../../b2/v1"}, {"stage": "../full"}):
        s = json.loads(good)
        s["sessions"][0] |= edit
        f.write_text(json.dumps(s))
        for cmd in ("compare", "calibrate", "pack"):
            loop(cmd, "cal", fails="refused")
        loop.run("cal", fails="refused")
    f.write_text(good)


def capped(loop: Loop) -> None:
    """12 faults and 6 clean boards, bare only, at $1 a session: a $4 cap stops it, a higher one ends it."""
    text = loop.plan("cal", "--arms", "bare")
    assert "18 new sessions, at most $18.00; 0 bare" in text, text
    assert "dollar cap" in loop.run("cal", "4", fails="batch over")
    metas = [json.loads(p.read_text()) for p in loop.dev.glob("sessions/*/meta.json")]
    assert 0 < sum(m["cost_usd"] for m in metas) <= 4 and len(metas) < 18, len(metas)
    loop("pack", "cal", fails="did not finish")
    refusals(loop)
    loop.run("cal")
    m = json.loads((loop.dev / "sessions/cal-001/meta.json").read_text())
    assert m["dev"]["config"]["model"] == m["model_reported"] == "claude-haiku-5-5" and m["cli_version"] == "2.1.357"
    loop.judge("cal", fails="run pack first")
    loop("pack", "cal")
    loop.judge("cal")
    loop.run("cal", fails="already packed")
    text = loop("calibrate", "cal")
    assert "catch rate 50% over 12 faults" in text and ", inside the 30" in text and "regression to the mean" in text, text


def reuse(loop: Loop) -> None:
    text = loop.plan("same", "--repeats", "2")
    s = loop.schedule("same")
    # Bare: one repeat kept, one new. SilkRein: 12 faults x 2 and 6 clean, all new.
    assert len(s["reused"]) == 18 and len(s["sessions"]) == 12 + 24 + 6 and "NOT reused" not in text, text
    assert "18 bare sessions NOT reused: another effort" in loop.plan("effort", "--effort", "low")
    loop.fake("2.1.999")
    assert "18 bare sessions NOT reused: another cli_version" in loop.plan("version")
    loop.fake("2.1.357")
    board = loop.fixtures / "full/b1/v1/board.kicad_pcb"
    board.write_text("easy, but changed")
    assert "1 bare sessions NOT reused: another fixture_sha256" in loop.plan("fixture")
    loop.run("same", fails="fixture_sha256 changed since the plan")
    board.write_text("easy")
    assert "2 bare sessions NOT reused: it was used to choose" in loop.plan("hand", "--faults", "b1v1,b4v2", "--clean", "none")


def compared(loop: Loop, tmp: Path) -> None:
    """Faults that bare missed: their old sessions are barred, bare runs again, and a changed SilkRein is mounted."""
    tree = loop.tree(tmp / "checkout")
    (tree / "packages/MARK").write_text("changed tree")
    text = loop.plan("it", "--faults", "missed:cal", "--silkrein", str(tree))
    s = loop.schedule("it")
    assert set(s["faults"]) == {f"{b}v2" for b in ("b1", "b4", "b6", "b7", "p1", "p2")} and len(s["barred"]) == 6
    assert len(s["reused"]) == 6 and all(r["variant"] == "clean" for r in s["reused"]) and "6 bare sessions NOT" in text
    (tree / "packages/MARK").write_text("edited after the plan")
    assert "SilkRein starts and offers" in loop.run("it")
    loop("pack", "it")
    loop.judge("it")
    one = next(r["session"] for r in s["sessions"] if r["arm"] == "silkrein")
    assert "changed tree" in (loop.dev / "sessions" / one / "result.json").read_text()
    text = loop("compare", "it", "--level", "0.95")
    assert "| silkrein | 12 | 100% (6/6) | 50% | 6/6 | 0/0 | 1.0 (6) | $6.00 |" in text, text
    assert "| bare | 12 | 0% (0/6) | - | - | - | 1.0 (6) | $6.00 |" in text, text
    assert "silkrein - bare: +100% over 6 faults, one-sided 95% bound +100% (above zero; for iteration" in text, text
    # The next iteration on the same faults keeps this baseline and pays for SilkRein only.
    loop.plan("next", "--faults", "missed:cal")
    assert {r["arm"] for r in loop.schedule("next")["sessions"]} == {"silkrein"}
    swapped(loop, one)
    old_sessions(loop, tree)


def swapped(loop: Loop, session: str) -> None:
    """A session whose own record is not what the plan says stops ``compare``."""
    meta = loop.dev / "sessions" / session / "meta.json"
    good = meta.read_text()
    for path in (("dev", "fingerprint", "prompt_sha256"), ("arm",), ("dev", "board"), ("dev", "variant"),
                 ("dev", "config", "silkrein_sha256")):
        m = at = json.loads(good)
        for k in path[:-1]:
            at = at[k]
        at[path[-1]] = "other"
        meta.write_text(json.dumps(m))
        loop("compare", "it", fails=f"differs from the plan in {path[-1]}")
    meta.write_text(good)
    loop("compare", "it")


def old_sessions(loop: Loop, tree: Path) -> None:
    """A deleted iteration may not be planned again over its old sessions."""
    it, kept = loop.dev / "iterations/it", loop.dev / "kept"
    it.rename(kept)
    loop.plan("it", "--faults", "missed:cal", "--silkrein", str(tree), fails="sessions of an earlier 'it' exist")
    assert not it.exists()
    kept.rename(it)


def graders(loop: Loop) -> None:
    """Both sides need the same judges and the same judge prompt."""
    loop.plan("jj", "--faults", "missed:cal")
    assert any(r["from"] == "it" and r["variant"] != "clean" for r in loop.schedule("jj")["reused"])
    loop.run("jj")
    loop("pack", "jj")
    loop.judge("jj", "fable")
    loop("compare", "jj", fails="not graded alike: it by sonnet")
    loop.judge("jj", "sonnet", edit=" Be strict.")
    loop("compare", "jj", fails="not graded alike")
    loop.judge("jj", "sonnet", fails="made with another judge prompt")
    pack = loop.dev / "iterations/jj/pack"
    for f in pack.glob("judge_sonnet.*"):
        f.unlink()
    loop.judge("jj", "sonnet")
    loop("compare", "jj", fails="not graded alike")
    loop.judge("it", "fable")
    assert "silkrein - bare: +100% over 6 faults" in loop("compare", "jj")
    votes = json.loads((pack / "judge_fable.json").read_text())
    votes.popitem()
    (pack / "judge_fable.json").write_text(json.dumps(votes))
    text = loop("compare", "jj")
    assert "left out, not graded by every judge: jj-" in text and "over 5 faults" in text, text
    (pack / "judge_fable.sha256").unlink()
    loop("compare", "jj", fails="was not made with dev_loop.py judge")


def start_up(loop: Loop, tmp: Path) -> None:
    """A SilkRein that does not start, or lost tools, stops the run before a session is paid for."""
    shim = "kicad_mcp/kicad_mcp/server.py"
    for name, line, said in (("bad", "import no_such_module\n", "no_such_module"),
                             ("few", 'import os\nos.environ["KICAD_MCP_TOOL_PROFILE"] = "rf"\n', "If you meant it")):
        tree = loop.tree(tmp / name)
        (tree / shim).write_text(line + (tree / shim).read_text())
        loop.plan(name, "--faults", "missed:cal", "--clean", "none", "--silkrein", str(tree))
        assert "no session was" in loop.run(name, fails=said)
        assert not list(loop.dev.glob(f"sessions/{name}-*"))
    assert "batch over: 0 not run" in loop.run("few", more=("--min-tools", "1"))


def lost(loop: Loop) -> None:
    """A CLI that dies is charged the cap, is neither a miss nor a baseline."""
    (loop.fixtures / "pilot/p2/v1/board.kicad_pcb").write_text("crash")
    loop.plan("dead", "--faults", "p2v1,p2v2", "--clean", "none", "--arms", "bare")
    text = loop.run("dead")
    assert "spent $1.50" in text, text
    gone = [r["session"] for r in loop.schedule("dead")["sessions"] if r["variant"] == "v1"]
    loop("pack", "dead")
    text = loop("calibrate", "dead")
    assert f"left out, lost: {gone[0]}" in text, text


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as t:
        lp = Loop(Path(t))
        capped(lp)
        reuse(lp)
        compared(lp, Path(t))
        graders(lp)
        start_up(lp, Path(t))
        lost(lp)
    print("dev selftest passed")
