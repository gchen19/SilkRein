"""Two ways to reach the same tools, on the same tasks.                 PAID MODEL RUNS

usage: run.py OUT MODEL REPS [TASK,TASK ...]

One pair at a time: both arms of a task start together, so whatever else the machine does
weighs on both. EVAL_ARMS names the two: `mcp,cli` (default) or `mcp,short`.
Needs root (a private /tmp per run) and, in the environment, SILKREIN_REPO
(the checkout, with kicad_mcp/.venv), EVAL_FX (the task folders) and EVAL_WORK (scratch).
The KiCad bind mount fits a KiCad unpacked in /opt/kicad10; drop it for another."""
import json
import os
import random
import shutil
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tasks import TASKS

REPO, FX, WORK = (Path(os.environ[k]) for k in ("SILKREIN_REPO", "EVAL_FX", "EVAL_WORK"))
SILKREIN = REPO / "kicad_mcp/.venv/bin/silkrein"
OUT, MODEL, REPS = Path(sys.argv[1]).resolve(), sys.argv[2], int(sys.argv[3])
CHOSEN = sys.argv[4].split(",") if len(sys.argv) > 4 else list(TASKS)
ARMS = os.environ.get("EVAL_ARMS", "mcp,cli").split(",")
SESSION = ("CLAUDE_CODE_SESSION", "CLAUDE_CODE_CHILD", "CLAUDE_CODE_REMOTE", "CLAUDE_CODE_MESS",
           "CLAUDE_CODE_ADDITIONAL", "CLAUDE_CODE_ARTIFACT", "CLAUDE_EFFORT", "CCR_",
           "SESSION_", "CLAUDECODE", "AI_AGENT")
#: what the documentation says to put in an agent's instructions; an MCP client gets the
#: same guidance from the server when it connects
CLI_TEXT = ("\n\nThe KiCad tools of this project are the command `silkrein`, on PATH. "
            "`silkrein --help` prints this:\n\n")


def listing(folder):
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def one(task, arm, rep):
    d = OUT / f"{task}.{arm}.{rep}"
    if (d / "meta.json").exists():
        return
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    w = WORK / uuid.uuid4().hex[:10]
    (w / "tmp").mkdir(parents=True)
    shutil.copytree(FX / task, w / "project")
    before = listing(w / "project")
    env = {k: v for k, v in os.environ.items() if not k.startswith(SESSION)}
    env |= {"TMPDIR": "/tmp", "KICAD_MCP_STALENESS": "0"}
    tools = "Bash,Read,Write,Edit"
    if arm != "cli":
        env["ENABLE_TOOL_SEARCH"] = "true"
        tools += ",ToolSearch"
        server = {"command": str(SILKREIN), "env": {"KICAD_MCP_STALENESS": "0"}}
        if arm == "short":
            server |= {"command": str(SILKREIN.with_name("python")),
                       "args": [str(Path(__file__).with_name("short_server.py"))]}
        (w / "tmp/mcp.json").write_text(json.dumps({"mcpServers": {"silkrein": server}}))
        extra = ["--mcp-config", "/tmp/mcp.json", "--allowedTools", tools + ",mcp__silkrein"]
    else:
        (w / "bin").mkdir()
        (w / "bin/silkrein").symlink_to(SILKREIN)
        env["PATH"] = f"{w / 'bin'}:{env['PATH']}"
        text = subprocess.run([SILKREIN, "--help"], capture_output=True, text=True, check=True).stdout
        extra = ["--allowedTools", tools, "--append-system-prompt", CLI_TEXT + text]
    cmd = ["claude", "-p", TASKS[task], "--model", MODEL, "--output-format", "stream-json",
           "--verbose", "--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands",
           "--no-session-persistence", "--max-budget-usd", "1.5", "--max-turns", "80",
           "--tools", tools, *extra]
    cmd = ["unshare", "-m", "bash", "-c", 'mount --bind "$0" /opt/kicad10/tmp && '
           'mount --bind "$0" /tmp && exec "$@"', str(w / "tmp"), *cmd]
    t0 = time.time()
    with (d / "t.jsonl").open("w") as f, (d / "err.txt").open("w") as e:
        try:
            rc = subprocess.run(cmd, cwd=w, env=env, stdin=subprocess.DEVNULL, stdout=f, stderr=e,
                                timeout=900, check=False).returncode
        except subprocess.TimeoutExpired:
            rc = "timeout"
    wall = round(time.time() - t0, 1)
    after = listing(w / "project")
    changed = {"new": sorted(set(after) - set(before)), "deleted": sorted(set(before) - set(after)),
               "overwritten": sorted(k for k in before if k in after and after[k] != before[k])}
    (d / "meta.json").write_text(json.dumps({"task": task, "arm": arm, "rep": rep, "model": MODEL,
                                             "work": str(w), "wall_s": wall, "rc": rc,
                                             "project": changed}))
    print(task, arm, rep, rc, wall, flush=True)


pairs = [(t, r) for r in range(REPS) for t in CHOSEN]
random.Random(875).shuffle(pairs)
with ThreadPoolExecutor(2) as pool:
    for task, rep in pairs:
        list(pool.map(lambda arm, t=task, r=rep: one(t, arm, r), ARMS))
