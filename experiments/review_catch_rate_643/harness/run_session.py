"""One reviewer session: one board directory, one arm, one ``claude -p`` run (#643).

The board is copied into a fresh home inside the sandbox (``sandbox.py``), the
CLI runs there with the arm's tool mounted, and everything is kept under
``<out>/``: ``transcript.jsonl``, ``stderr.log``, ``result.json`` (the validated
answer, or null), ``meta.json`` and the home the agent left. A session is never
retried here, whatever happened to it: a failure is a row like any other.

What differs between arms is only what is mounted and announced: an MCP server
(silkrein), a plugin directory (happy), or nothing (bare). The CLI version, model,
effort, turn limit, dollar cap, clock limit, built-in tools and prompt are the same.

Every function takes the registered ``config.json`` unless it is given another
configuration. Only ``dev_loop.py`` does that, and such a session's ``meta.json`` has
a ``dev`` entry that says so.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "evals"))

from agent_session import estimate_turn_cost, run_agent
from sandbox import bwrap

CONFIG = json.loads((HERE.parent / "config.json").read_text())
BUILTINS = ["Bash", "Read", "Write", "Edit", "Glob", "Grep", "WebSearch", "WebFetch",
            "TodoWrite", "Skill", "ToolSearch", "BashOutput", "KillShell"]


def _mcp(arm: str, cfg: dict = CONFIG) -> dict:
    if arm != "silkrein":
        return {"mcpServers": {}}
    return {"mcpServers": {"silkrein": {
        "type": "stdio", "command": "/opt/silkrein/venv/bin/python",
        "args": ["-m", "kicad_mcp.server"], "timeout": cfg["timeout_s"] * 1000,
        "env": {"KICAD_MCP_TOOL_PROFILE": cfg["silkrein_profile"],
                # The server gets no model key: its tools may not spend outside the cap.
                "ANTHROPIC_API_KEY": "",
                "KICAD_MCP_CALL_LOG": "/home/user/.eval/calls.jsonl"}}}}


def command(arm: str, cfg: dict = CONFIG) -> list[str]:
    cmd = ["/opt/claude", "-p", (HERE.parent / "prompt.md").read_text(),
           "--output-format", "stream-json", "--verbose",
           "--model", cfg["model"], "--effort", cfg["effort"],
           "--max-turns", str(cfg["max_turns"]),
           "--max-budget-usd", f"{cfg['max_usd_per_session']:.2f}",
           "--json-schema", (HERE.parent / "schema.json").read_text(),
           "--strict-mcp-config", "--mcp-config", "/home/user/.eval/mcp.json",
           "--settings", "/home/user/.eval/settings.json", "--setting-sources", "user",
           "--no-session-persistence",
           "--tools", ",".join(BUILTINS)]
    if arm == "happy":
        cmd += ["--plugin-dir", "/opt/kicad-happy"]
    allowed = [*BUILTINS, *(["mcp__silkrein"] if arm == "silkrein" else [])]
    return [*cmd, "--allowedTools", ",".join(allowed), "--permission-mode", "dontAsk"]


def events(path: Path) -> list[dict]:
    out = []
    for line in path.read_text(errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def tree_sha(root: Path, skip: tuple[str, ...] = ()) -> str:
    """One hash over the names and bytes of every file under ``root``."""
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file() and not set(p.relative_to(root).parts) & set(skip):
            h.update(f"{p.relative_to(root)}\0{hashlib.sha256(p.read_bytes()).hexdigest()}\n".encode())
    return h.hexdigest()


def fingerprint(cfg: dict, cmd: list[str], board: Path) -> dict:
    """What must be equal before two development sessions may be compared."""
    text = {"prompt_sha256": cmd[2], "schema_sha256": cmd[cmd.index("--json-schema") + 1]}
    return {**{k: cfg[k] for k in ("model", "effort", "max_turns", "max_usd_per_session", "timeout_s")},
            **{k: hashlib.sha256(v.encode()).hexdigest() for k, v in text.items()},
            "cli_version": cfg["claude_version"], "fixture_sha256": tree_sha(board)}


def run(board: Path, arm: str, out: Path, key: str, session_id: str, dev_cfg: dict | None = None) -> dict:
    """Run one session and return its ``meta`` row."""
    cfg = dev_cfg or CONFIG
    cmd = command(arm, cfg)
    out.mkdir(parents=True)  # refuses to overwrite: a session runs once
    home = out / "home"
    shutil.copytree(board, home / "board")
    (home / ".eval").mkdir()
    (home / ".eval/mcp.json").write_text(json.dumps(_mcp(arm, cfg)))
    (home / ".eval/settings.json").write_text(json.dumps(
        {"hooks": {}, "autoMemoryEnabled": False, "includeCoAuthoredBy": False}))
    # The key reaches the CLI through bwrap's environment, not its argument list,
    # and the CLI is told to strip it from every command the agent starts.
    env = {"PATH": "/usr/bin:/bin", "ANTHROPIC_API_KEY": key}
    mounts = cfg.get("silkrein_mounts", {}) if arm == "silkrein" else {}
    sb = bwrap(home, arm, extra_ro={str(Path(cfg["claude_binary"]).expanduser()): "/opt/claude", **mounts},
               env={"CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": "1", "DISABLE_AUTOUPDATER": "1",
                    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                    "MCP_TIMEOUT": "120000",
                    "BASH_MAX_TIMEOUT_MS": "1800000"})
    sb.remove("--clearenv")  # run_agent already starts bwrap with ``env`` alone
    dev = {"dev": {"board": board.parent.name, "variant": board.name, "config": cfg, "fingerprint": fingerprint(cfg, cmd, home / "board")}} if dev_cfg else {}
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    t0 = time.monotonic()
    with (out / "transcript.jsonl").open("w") as so, (out / "stderr.log").open("w") as se:
        rc, reaped = run_agent([*sb, *cmd], cwd=out, stdout=so, stderr=se, env=env,
                               timeout=cfg["timeout_s"])
    wall = round(time.monotonic() - t0, 1)
    ev = events(out / "transcript.jsonl")
    res = next((e for e in reversed(ev) if e.get("type") == "result"), {})
    init = next((e for e in ev if e.get("type") == "system" and e.get("subtype") == "init"), {})
    answer = res.get("structured_output")
    (out / "result.json").write_text(json.dumps(answer, indent=1))
    cost = res.get("total_cost_usd")
    meta = {
        "session": session_id, "arm": arm, "started_utc": started, "wall_s": wall, "exit": rc,
        "reaped": reaped, "subtype": res.get("subtype"), "is_error": res.get("is_error"),
        "num_turns": res.get("num_turns"), "answered": answer is not None,
        "cost_usd": cost if cost is not None else estimate_turn_cost(
            ev, cfg["max_usd_per_session"])["usd"],
        "cost_estimated": cost is None, "model_usage": res.get("modelUsage"),
        "model_reported": init.get("model"), "cli_version": init.get("claude_code_version"),
        "mcp_servers": init.get("mcp_servers"), "n_tools_offered": len(init.get("tools", [])),
        "plugins": init.get("plugins"), "skills": init.get("skills"),
        "load_1m_at_end": os.getloadavg()[0], **dev,
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=1))
    return meta


if __name__ == "__main__":
    raise SystemExit("run sessions through run_batch.py")
