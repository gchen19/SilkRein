#!/usr/bin/env python
"""Headless e2e agent-eval driver (SR-463, P1 skeleton).

Runs one scenario through ``claude -p`` against the kicad_mcp MCP server,
captures the full stream-json transcript (every model utterance, tool call,
and tool result), grades the result, and persists everything append-only:

    evals/runs/<scenario_id>/<UTCstamp>_<model>_<gitrev>_<uniq>/
        transcript.jsonl   # the agent's entire behavior, verbatim
        stderr.log
        workdir/           # everything the agent emitted (KiCad project, PNGs)
        reports/           # kicad-cli ERC/DRC JSON reports from grading
        scorecard.json     # layered rubric verdicts (see grade.py)
        meta.json          # model, git revs, wall clock, cost, turn count

``--model`` is required (#518): the CLI's own default moves, and a round that
followed it changed model unnoticed. ``meta.json`` records the name asked for
(``model``) and the one the CLI says it ran (``model_reported``), because an
alias such as ``opus`` moves too.

Usage (run with the kicad_mcp venv python — grading imports kicad_mcp):

    kicad_mcp/.venv/bin/python evals/run_scenario.py \
        evals/scenarios/ne555_pwm_tht.json --model sonnet

Exit code: 0 = scorecard pass, 1 = scorecard fail, 2 = infra error (which
includes a harness fault — a permission wall, an ungranted tool call, an
ungranted tool merely being OFFERED, or a checkout with no MCP server to run
means the run measured the wrong thing, so it is neither a pass nor a fail;
SR-571, SR-1105).

Requires Claude Code >= 2.1 for ``--tools`` (the tool-grant allow list below).

Hermeticity notes:
- ``--strict-mcp-config`` pins the agent to ONLY the kicad server built here
  (no user-level MCP servers leak in).
- Tool-grant enforcement (SR-571, SR-1105) is three walls, deepest first:
  1. ``--tools`` — an ALLOW list over the CLI's whole built-in set (``""``
     disables every built-in; MCP tools are unaffected). This is
     deny-by-default, so a built-in that ships in a future CLI is unreachable
     the day it lands instead of the day someone notices.
  2. ``permissions.deny`` carrying the complement of
     :data:`DENIABLE_BUILTIN_TOOLS` — the pre-SR-1105 wall, kept as a backstop
     for CLIs whose ``--tools`` coverage is incomplete.
  3. :func:`_ungranted_offered` — the driver re-reads the tool list the agent
     was actually offered (the ``system``/``init`` event) after every turn and
     hard-fails the run as an infra error if anything ungranted is in it. That
     turns a stale wall into a loud refusal instead of a bogus model verdict.
  grade.py then audits the transcript for ungranted calls and permission
  denials, so enforcement is verified rather than assumed.
- Settings isolation (DEFAULT ON, ``--no-isolated-settings`` to opt out):
  a minimal settings JSON is written into the run dir and passed via
  ``--settings``, and ``--setting-sources project,local`` excludes the
  invoking user's ``~/.claude/settings.json`` (hooks, permission allowlists —
  the measured P1 leak). The agent's cwd is the empty run ``workdir/``, so
  the ``project``/``local`` sources are vacuous there and effectively only
  the run-dir settings apply. ``--setting-sources ""`` is undocumented and
  ``--bare`` would break subscription-OAuth auth, hence this incantation.
- The agent's cwd is the run's ``workdir/`` — outside the repo, so repo
  CLAUDE.md instructions don't apply to the run.
- A scenario may ``seed`` a tracked fixture tree into that workdir before the
  agent starts (SR-520), which is what makes repair / respin / fab-release
  scenarios expressible at all — see :func:`_seed_workdir`.
- A scenario may run several ``turns`` (SR-526): each turn is its own
  ``claude -p`` invocation resumed onto the previous turn's session, and all
  of them append to ONE ``transcript.jsonl`` separated by ``eval_turn``
  marker events. That is what makes a second-turn requirement change — and
  therefore the lock-file edit-preservation contract — expressible.
- A scenario may declare a ``dialogue`` map (SR-526, gap G4): a second MCP
  server is then mounted exposing a single ``ask_user`` tool that answers
  from the map, so "did the agent ask before it built" becomes a
  transcript-order assertion instead of a prose match — see
  ``evals/dialogue_server.py``.
- The MCP server subprocess inherits this driver's env (FREEROUTING_JAVA etc.),
  and a scenario may add to it through an ``env`` map (SR-534) — see
  :func:`_apply_scenario_env`.
- The kicad server's per-server ``"timeout"`` is the scenario's ``timeout_s``
  (SR-2257): Claude Code's 1800 s idle abort and its per-call wall clock are
  both raised to the run's own budget, so a 40-minute solve is never cut by
  a client default. No ``MCP_TOOL_TIMEOUT`` / ``CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT``
  export is needed — see :func:`_mcp_config`.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from agent_session import (
    estimate_turn_cost,
    reported_models,
    run_agent,
    turn_cost,
)

EVALS_DIR = Path(__file__).resolve().parent
REPO_ROOT = EVALS_DIR.parent
VENV_PY = REPO_ROOT / "kicad_mcp" / ".venv" / "bin" / "python"

#: Env override for the live-workdir cache root (SR-1107). The default is
#: deliberately OUTSIDE the repo — see :func:`live_workdir_root` — and the
#: override exists so tests can point it at ``tmp_path`` instead of the real
#: user cache, not so the default can move back inside the tree.
EVALS_CACHE_ENV = "KICAD_MCP_EVALS_CACHE"


def venv_preflight(venv_py: Path | None = None) -> str | None:
    """Why this checkout cannot host a run, or ``None`` if it can (SR-1105).

    ``VENV_PY`` is what launches the MCP server subprocess. When it is absent —
    the normal state of a fresh ``git worktree``, which has no
    ``kicad_mcp/.venv`` of its own — the CLI's server spawn simply fails, the
    agent opens with ``mcp_servers: []`` and ZERO ``mcp__kicad`` tools, says so
    politely, and the run scores ``pass: false``. That is a *model* FAIL
    recorded for a box that never presented the model a surface to work on:
    the single most misleading artifact this harness can produce, and the only
    tell in ``meta.json`` is ``server_package: "?"``.

    So it is checked before anything is spent, and reported as an infra error.

    ``venv_py`` defaults to :data:`VENV_PY` at CALL time, not at definition
    time, so a test (or a caller that relocated the venv) can point it
    elsewhere.
    """
    venv_py = venv_py or VENV_PY
    if not venv_py.exists():
        return (f"MCP server interpreter not found: {venv_py}\n"
                f"  Nothing would start the kicad server, so the agent would "
                f"run with zero mcp__kicad tools and the run would grade the "
                f"model for the harness's fault.\n"
                f"  This checkout is probably a git worktree — create the venv "
                f"here, or run the driver from a checkout that has one.")
    if not os.access(venv_py, os.X_OK):
        return f"MCP server interpreter is not executable: {venv_py}"
    return None


def model_preflight(model: str | None) -> str | None:
    """Why this run has no pinned model, or ``None`` if it has one (#518).

    ``default`` is refused like an omitted name: it is the CLI's own word for
    "whatever the account's default is today".
    """
    if model and model.strip() and model.strip().lower() != "default":
        return None
    return ("no model named. Pass --model <name>; the CLI's default changes "
            "over time, so a run that follows it cannot be compared with "
            "another. A full ID (claude-opus-5-5) is safer than an alias "
            "(opus), which moves too.")


def _dir_safe(name: str) -> str:
    """``name`` as one path component that no glob or shell reads specially."""
    return re.sub(r"[^A-Za-z0-9.-]+", "-", name).strip("-.") or "model"


def _git_rev(path: Path) -> str:
    try:
        return subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=10).stdout.strip() or "?"
    except OSError:
        return "?"


# Built-in (non-MCP) tools the driver knows how to withhold BY NAME.
#
# ``--allowedTools`` grants AUTO-APPROVAL, not availability (SR-571, measured on
# the first live repair_drc run): a read-only built-in outside the scenario's
# list still executes, while a write outside it stalls on an interactive
# permission prompt that ``-p`` mode cannot answer. Both halves corrupt the
# measurement — the eval grades the model against the *MCP surface*, so an
# agent that inspects a board with ``Bash``/``Read`` instead of
# ``describe_region`` scores the same, and one that hand-edited s-expressions
# would exercise none of the surface while passing the artifact layers.
#
# SR-1105: this roster used to be the ONLY wall, and it went stale exactly the
# way its own docstring warned it would. Measured on Claude Code 2.1.245 with
# the corpus grant ``["mcp__kicad", "Read"]``: 17 built-ins offered, 16 of them
# ungranted and reachable — every ``Cron*``, ``SendMessage``, ``Workflow``,
# ``Monitor``, ``ReadMcpResourceDirTool`` … and two the roster *thought* it had
# covered under names the CLI had since changed (``ListMcpResources`` →
# ``ListMcpResourcesTool``, ``ReadMcpResource`` → ``ReadMcpResourceTool``).
# A name-keyed roster cannot be made correct by adding names to it.
#
# So the primary wall is now :func:`_granted_builtins` + ``--tools``, which is
# deny-by-default over whatever set the CLI ships. This roster stays as the
# second wall (``permissions.deny``), because it costs nothing and covers a CLI
# whose ``--tools`` handling is narrower than advertised. The names below are
# the union of the historical roster and the 2.1.x set observed in a live
# ``system``/``init`` event; unknown names in ``permissions.deny`` are ignored
# by the CLI rather than rejected (verified 2026-08-24), so listing a tool that
# a given CLI does not ship is harmless.
DENIABLE_BUILTIN_TOOLS = (
    "Agent", "Bash", "BashOutput", "CronCreate", "CronDelete", "CronList",
    "DesignSync", "Edit", "EnterWorktree", "ExitPlanMode", "ExitWorktree",
    "Glob", "Grep", "KillShell", "ListAgents", "ListMcpResources",
    "ListMcpResourcesTool", "Monitor", "NotebookEdit", "PushNotification",
    "Read", "ReadMcpResource", "ReadMcpResourceDirTool", "ReadMcpResourceTool",
    "RemoteTrigger", "ReportFindings", "ScheduleWakeup", "SendMessage",
    "Skill", "SlashCommand", "Task", "TaskOutput", "TaskStop", "TodoWrite",
    "ToolSearch", "WebFetch", "WebSearch", "Workflow", "Write",
)


def _tool_granted(tool: str, allowed: list[str]) -> bool:
    """Does ``allowed_tools`` grant ``tool``?

    Entries are matched the way ``--allowedTools`` matches them: either an
    exact tool name (``Read``) or an MCP server prefix (``mcp__kicad``,
    granting every tool that server exposes).
    """
    return any(tool == entry or tool.startswith(entry + "__")
               for entry in allowed)


def _denied_builtins(allowed: list[str]) -> list[str]:
    """The complement of the scenario's grant over the known roster."""
    return [t for t in DENIABLE_BUILTIN_TOOLS if not _tool_granted(t, allowed)]


def _granted_builtins(allowed: list[str]) -> list[str]:
    """The built-in tool names the scenario grants — the ``--tools`` allow list.

    ``--tools`` (Claude Code >= 2.1) takes the list of built-ins to make
    available AT ALL: ``--tools ""`` ships a session with zero built-ins, and
    MCP tools are unaffected by it (verified 2026-08-24 — ``--tools ""`` with a
    one-tool MCP server yields exactly ``['mcp__harness__ask_user']``).

    That inverts SR-571's policy from deny-the-complement-of-a-hardcoded-roster
    to allow-only-what-the-scenario-asked-for, which is the whole point: the
    roster no longer has to know a built-in exists in order to withhold it
    (SR-1105).

    MCP grants (``mcp__kicad``) are dropped — they are not built-ins, and
    ``--allowedTools`` carries them. A permission specifier is stripped
    (``Bash(git *)`` → ``Bash``): ``--tools`` decides *availability*, and the
    narrower auto-approval is still ``--allowedTools``'s job.
    """
    out: list[str] = []
    for entry in allowed:
        if entry.startswith("mcp__"):
            continue
        name = entry.split("(", 1)[0].strip()
        if name and name not in out:
            out.append(name)
    return out


def _offered_tools(events: list[dict]) -> list[str] | None:
    """The tool list the CLI advertised in its ``system``/``init`` event.

    This is the CLI's own answer to "what can the agent reach", which is the
    only authority that cannot go stale relative to the CLI. ``None`` means no
    init event was seen at all (a turn that died before the session opened) —
    distinct from "an init event that offered nothing".
    """
    for ev in events:
        if ev.get("type") == "system" and ev.get("subtype") == "init":
            tools = ev.get("tools")
            if isinstance(tools, list):
                return [str(t) for t in tools]
    return None


def _ungranted_offered(offered: list[str], allowed: list[str]) -> list[str]:
    """Offered tools the scenario's grant does not cover — the staleness alarm.

    Under a working wall this is empty. Anything in it is a built-in (or MCP
    tool) the agent could have reached but the scenario never granted, which
    makes the run a measurement of a different system — reported as an infra
    error (exit 2), never as a model verdict (SR-1105).
    """
    return sorted(t for t in offered if not _tool_granted(t, allowed))


def _isolated_settings(run_dir: Path, denied: list[str]) -> Path:
    """Write the run's minimal settings file (see module docstring).

    Empty hooks so no user-level hook fires mid-run, and ``permissions.deny``
    carrying the complement of the scenario's grant so ``allowed_tools`` is
    enforced as availability rather than merely auto-approved (SR-571). ``allow``
    stays empty: the scenario's ``--allowedTools`` is the only grant, and deny
    takes precedence anyway. Kept as a file (not inline JSON) so the run dir
    records exactly what the agent ran under.
    """
    settings = {
        "hooks": {},
        "permissions": {"allow": [], "deny": list(denied)},
        # SR-2473: the agent under test keeps no auto-memory — 3 of 6 round-3
        # antenna agents tried to Write a memory file against the grant.
        "autoMemoryEnabled": False,
    }
    path = run_dir / "settings.json"
    path.write_text(json.dumps(settings, indent=2))
    return path


def _server_launcher(run_dir: Path) -> Path:
    """Write the MCP-server launcher that PINS this checkout.

    Measured 2026-07-24: the venv is shared and its editable-install finder
    resolves ``kicad_mcp`` to whichever checkout ``pip install -e`` last ran
    in — on this box a *sibling clone*, not this repo. The server runs with
    cwd = the agent's workdir (outside the repo by design), so nothing on
    sys.path[0] shadows the finder, and the finder beats PYTHONPATH. A bare
    ``-m kicad_mcp.server`` therefore silently tested the wrong tree while
    ``meta.json`` recorded THIS repo's git rev — every scorecard attributed
    to the wrong revision.

    An explicit sys.path prepend is the only thing that reliably wins, so the
    launcher is written into the run dir: it both fixes the resolution and
    records, in the run's own artifacts, exactly what was launched.
    """
    src = (
        '"""Launcher written by evals/run_scenario.py — pins the MCP server to\n'
        'the checkout under test (see _server_launcher for why -m is unsafe)."""\n'
        "import runpy\n"
        "import sys\n"
        "\n"
        f"sys.path.insert(0, {str(REPO_ROOT / 'kicad_mcp')!r})\n"
        'runpy.run_module("kicad_mcp.server", run_name="__main__")\n'
    )
    path = run_dir / "mcp_server_launcher.py"
    path.write_text(src)
    return path


def _resolved_server_path(launcher: Path) -> str:
    """Where the launcher actually resolves ``kicad_mcp`` to — recorded in
    ``meta.json`` as provenance, so a run can never again claim a git rev it
    did not exercise.

    ``"?"`` means the server package could not be imported at all, i.e. the
    session the agent is about to get would have no ``mcp__kicad`` surface.
    The driver treats that as an infra error rather than letting it become a
    model FAIL (SR-1105) — see :func:`run`.
    """
    probe = ("import sys;"
             f"sys.path.insert(0, {str(REPO_ROOT / 'kicad_mcp')!r});"
             "import kicad_mcp;print(kicad_mcp.__file__)")
    try:
        return subprocess.run([str(VENV_PY), "-c", probe],
                              capture_output=True, text=True, timeout=60,
                              cwd=launcher.parent).stdout.strip() or "?"
    except (OSError, subprocess.SubprocessError):
        return "?"


def _mcp_config(run_dir: Path, dialogue: dict | None = None,
                tool_timeout_s: float | None = None) -> Path:
    """The run's MCP config: the pinned kicad server, plus — only when the
    scenario declares a ``dialogue`` map — the ``harness`` server that serves
    ``ask_user`` (SR-526).

    ``tool_timeout_s`` (SR-2257) becomes the kicad server's per-server
    ``"timeout"`` (ms). Claude Code's idle abort — 1800 s of "no response or
    progress" on a stdio server — is raised to this value, as is its hard
    per-call wall clock, so a solver call may be silent for as long as the
    scenario has budget. The driver passes the scenario's ``timeout_s``; the
    server's SR-2191 heartbeat (delivered since SR-2257) is what normally keeps
    the call alive, this is the backstop for a genuinely hung server. It is
    what the SR-2184 agent set by hand with ``CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT``
    / ``MCP_TOOL_TIMEOUT``; neither env var is needed now.

    The harness server is mounted per-scenario rather than always: a tool the
    agent can see changes its behavior, and a scenario that is *not* about
    elicitation must not have an ``ask_user`` affordance sitting in its tool
    list confounding the comparison.

    The kicad server runs with its audit log on. ``KICAD_MCP_CALL_LOG``
    (SR-527) is off by default everywhere else; a harness run is exactly the
    case where it should be on, because it is the only record of what the
    server *executed* as opposed to what the model *intended* to call.
    ``evals/report.py --coverage`` picks up ``<run>/calls.jsonl``
    automatically and cross-checks it against the transcript. It is scoped to
    this server subprocess, so nothing else on the box starts logging.
    """
    kicad: dict = {
        "command": str(VENV_PY),
        "args": [str(_server_launcher(run_dir))],
        "env": {"KICAD_MCP_CALL_LOG": str(run_dir / "calls.jsonl"),
                **_private_pass_caps(run_dir)},
    }
    if tool_timeout_s:
        # The CLI ignores a per-server timeout under 1000 ms.
        kicad["timeout"] = max(1000, round(tool_timeout_s * 1000))
    cfg: dict = {"mcpServers": {"kicad": kicad}}
    if dialogue is not None:
        map_path = run_dir / "dialogue.json"
        map_path.write_text(json.dumps(dialogue, indent=2))
        cfg["mcpServers"]["harness"] = {
            "command": str(VENV_PY),
            "args": [str(EVALS_DIR / "dialogue_server.py")],
            "env": {
                "KICAD_MCP_EVAL_DIALOGUE": str(map_path),
                "KICAD_MCP_EVAL_DIALOGUE_LOG": str(run_dir / "dialogue.jsonl"),
            },
        }
    path = run_dir / "mcp-config.json"
    path.write_text(json.dumps(cfg, indent=2))
    return path


def _private_pass_caps(run_dir: Path) -> dict:
    """SR-2971: the kicad server's Freerouting pass-cap memo is the run's own
    (``<run>/fr_pass_caps.json``, starting empty), so a run does not inherit a
    cap an earlier run on this box learned for the same seeded board — two
    arms of an A/B route alike — while the agent's own re-routes inside the run
    still learn. An operator's or a scenario's explicit choice is kept."""
    if PASS_CAP_ENV in os.environ or OLD_PASS_CAP_ENV in os.environ:
        return {}
    return {PASS_CAP_ENV: str(run_dir / "fr_pass_caps.json")}


PASS_CAP_ENV = "SILKREIN_FR_PASS_CAPS"
OLD_PASS_CAP_ENV = "SILKROUTE_FR_PASS_CAPS"  # legacy-name


def _freerouting_busy() -> str | None:
    """Return the offending process line if a real Freerouting run is active.

    The agent under test may call ``autoroute`` at any point, and concurrent
    Freerouting across sessions confounds results (box rule).

    SR-1993: this DELEGATES to ``kicad_mcp.autorouter.freerouting.freerouting_busy``
    — the one predicate (SR-1454) the benches, the nightly guard and
    ``route_serial.py`` already share. It used to be a private copy
    (``pgrep -af 'java|fr_bench'``, minus lines matching
    ``bash -c|shell-snapshots|idle_waiter``), and the copy had drifted both ways:

    * it never excluded this process's own ancestors, so a driver launched as
      ``python evals/run_scenario.py … # after freerouting-2.2.4.jar`` from a
      plain shell refused itself;
    * it counted any line naming ``fr_bench`` or ``freerouting-<n>….jar`` — an
      editor on the jar's notes, a ``tail`` of a bench log — as a router;
    * and its three-word deny list dropped a REAL job whenever the JVM's own
      arguments happened to contain one of those words.

    Return shape is unchanged for the callers: the first offending ``pgrep -a``
    line, or ``None`` when the box is free.

    The package is imported from THIS checkout (same prepend ``grade.py`` and the
    server launcher use — the shared venv's editable finder may point at a
    sibling clone). If it cannot be imported the guard cannot answer, and it says
    so as an offender rather than waving the run through: this driver is already
    documented to need the kicad_mcp venv python.
    """
    pkg = str(REPO_ROOT / "kicad_mcp")
    if pkg not in sys.path:
        sys.path.insert(0, pkg)
    try:
        from kicad_mcp.autorouter.freerouting import freerouting_busy
    except Exception as exc:  # noqa: BLE001 — any import failure blinds the guard
        return (f"(Freerouting guard unavailable: cannot import "
                f"kicad_mcp.autorouter.freerouting — {type(exc).__name__}: {exc}; "
                f"run the driver with {VENV_PY})")
    lines = freerouting_busy().splitlines()
    return lines[0] if lines else None


def _cassette_env(scenario: dict) -> tuple[dict, dict | None]:
    """Supply-cassette env for the agent's server, from a scenario ``cassette``
    key (SR-522).

    ``{"dir": "cassettes/ne555", "mode": "replay"}`` → the run exports
    ``KICAD_MCP_SUPPLY_CASSETTE=replay:<abs dir>``. Replay is the default and
    the point: it needs no vendor credentials, cannot drift with live stock,
    and serves the L3 sourcing layer the *same* catalog the agent saw. Until
    now scenarios were expected to export this by hand, which meant a run's
    determinism depended on the operator remembering.

    Returns ``(env_overrides, meta)`` — meta is recorded in ``meta.json`` so a
    scorecard always says which catalog produced it.
    """
    spec = scenario.get("cassette")
    if not spec:
        return {}, None
    mode = spec.get("mode", "replay")
    if mode not in ("replay", "record"):
        raise ScenarioError(
            f"cassette mode must be 'replay' or 'record', got {mode!r}")
    path = (EVALS_DIR / spec["dir"]).resolve()
    if mode == "replay" and not path.is_dir():
        raise ScenarioError(f"cassette dir does not exist: {spec['dir']}")
    path.mkdir(parents=True, exist_ok=True)
    return ({"KICAD_MCP_SUPPLY_CASSETTE": f"{mode}:{path}"},
            {"dir": spec["dir"], "mode": mode,
             "files": len(list(path.rglob("*.json")))})


class ScenarioError(RuntimeError):
    """The scenario file itself is malformed — reported as an infra error
    (exit 2), never graded: a scenario bug is not the agent's failure."""


def scenario_turns(scenario: dict) -> list[dict]:
    """The scenario's turns, oldest first (SR-526).

    ``{"prompt": "..."}`` is the single-turn shorthand every existing scenario
    uses and stays exactly one turn. ``{"turns": [{"prompt": ...}, ...]}`` is
    the multi-turn form; a turn may override ``max_turns`` / ``timeout_s``.

    Declaring both is an error rather than a precedence rule: a scenario with
    two prompts, one of which is silently ignored, is the kind of thing that
    produces a trend line nobody can explain six weeks later.
    """
    if "turns" in scenario:
        if "prompt" in scenario:
            raise ScenarioError(
                "scenario declares both 'prompt' and 'turns' — use one")
        turns = scenario["turns"]
        if not isinstance(turns, list) or not turns:
            raise ScenarioError("'turns' must be a non-empty list")
        for i, t in enumerate(turns):
            if not isinstance(t, dict) or not t.get("prompt"):
                raise ScenarioError(f"turn {i} has no 'prompt'")
        return turns
    if not scenario.get("prompt"):
        raise ScenarioError("scenario has neither 'prompt' nor 'turns'")
    return [{"prompt": scenario["prompt"]}]


def _allowed_tools(scenario: dict) -> list[str]:
    """The scenario's tool grant, with the harness server added when the
    scenario declares a dialogue.

    Auto-added rather than required in the scenario file: forgetting it would
    present the agent with an ``ask_user`` tool it is not permitted to call,
    which grades as "did not ask" — a harness bug wearing a model-behavior
    costume.
    """
    tools = list(scenario.get("allowed_tools", ["mcp__kicad"]))
    if scenario.get("dialogue") and not any(
            t == "mcp__harness" or t.startswith("mcp__harness__")
            for t in tools):
        tools.append("mcp__harness")
    return tools


def _session_id(events: list[dict]) -> str | None:
    """The session to resume, from the events one turn emitted."""
    for ev in reversed(events):
        if sid := ev.get("session_id"):
            return str(sid)
    return None


#: The ``result`` subtype the claude CLI emits when ``--max-budget-usd`` ends a
#: session (SR-3265).
BUDGET_SUBTYPE = "error_max_budget_usd"


def graded_with(run_dir: Path, scorecard: dict) -> dict:
    """The KiCad version(s) in the run's ERC / DRC reports, and the layers graded.

    ``kicad`` is empty when no layer ran kicad-cli (a run that shipped no project).
    """
    versions = set()
    for name in ("erc.json", "drc.json"):
        for report in (run_dir / "reports").rglob(name):
            try:
                versions.add(json.loads(report.read_text())["kicad_version"])
            except (OSError, ValueError, KeyError, TypeError):
                continue
    return {"kicad": sorted(versions), "layers": sorted(scorecard.get("layers") or {})}


def _usd_left(max_budget_usd: float | None, turn_meta: list[dict]) -> float | None:
    """Dollars the next turn may spend, or None when the run has no cap (SR-3265).

    The cap covers the whole run, so a multi-turn scenario hands each turn
    what the earlier turns left: each ``claude -p`` invocation reports its own
    ``total_cost_usd``, and they are summed the same way ``turn_totals`` is.
    """
    if max_budget_usd is None:
        return None
    spent = sum(turn_cost(t) for t in turn_meta)
    return max_budget_usd - spent


def _budget_args(usd_left: float | None) -> list[str]:
    """``--max-budget-usd`` for one turn, rounded DOWN to the cent (SR-3265)."""
    if usd_left is None:
        return []
    return ["--max-budget-usd", f"{int(usd_left * 100) / 100:.2f}"]


def _budget_hit(turn_meta: list[dict]) -> bool:
    """Did the CLI's own budget end any turn of this run?"""
    return any((t.get("result") or {}).get("subtype") == BUDGET_SUBTYPE
               for t in turn_meta)


def _read_events(path: Path, offset: int) -> tuple[list[dict], int]:
    """Parse the stream-json events appended past ``offset``; new offset."""
    with path.open("rb") as fh:
        fh.seek(offset)
        blob = fh.read()
        end = fh.tell()
    events = []
    for line in blob.decode("utf-8", "replace").splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return events, end


#: What a per-turn snapshot keeps. The design state — not the renders, not the
#: fab output — because the snapshot exists to answer "what did turn 1 leave
#: behind", and a full copytree of a workdir with PNGs and gerbers in it would
#: bloat every multi-turn run dir for no grading benefit.
SNAPSHOT_GLOBS = ("*.kicad_sch", "*.kicad_pcb", "*.kicad_pro",
                  "*.kicad_mcp.lock.json")


def _snapshot_turn(workdir: Path, run_dir: Path, index: int) -> dict:
    """Copy the design state after turn ``index`` into ``snapshots/turn_N/``.

    A respin scenario (SR-535) grades the *delta* a later turn made: did the
    requirement change land, did the lock file survive, and how much of the
    earlier placement got thrown away. None of that is answerable from the
    final workdir alone — by then turn 1's state has been overwritten by the
    very edit under test.

    Relative layout is preserved, so a snapshot is diffable against the final
    workdir path-for-path.
    """
    import shutil

    dest = run_dir / "snapshots" / f"turn_{index}"
    # Created even when the turn emitted nothing: an EMPTY snapshot ("that
    # turn produced no design state") and a MISSING one ("this run never
    # snapshotted") are different findings, and the respin layer reports them
    # differently.
    dest.mkdir(parents=True, exist_ok=True)
    files = 0
    for pattern in SNAPSHOT_GLOBS:
        for src in workdir.rglob(pattern):
            if "-backups" in str(src) or "autosave" in src.name:
                continue
            out = dest / src.relative_to(workdir)
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, out)
            files += 1
    return {"turn": index, "files": files,
            "path": str(dest.relative_to(run_dir))}


def _apply_scenario_env(env: dict, workdir: Path) -> dict:
    """Export a scenario's ``env`` map before the agent launches (SR-534).

    Set on this process, not on the ``claude`` command line, because the thing
    that has to see it is the **MCP server subprocess** — which the CLI spawns
    itself, and which inherits this driver's environment (the mechanism the
    module docstring already documents for FREEROUTING_JAVA).

    Why a scenario needs this at all: the part-CAD chain writes a *new* symbol
    and footprint library into the agent's workdir, and the emitter resolves
    custom libraries only through ``KICAD_SYMBOL_DIR`` / ``KICAD_FOOTPRINT_DIR``
    (both additive — the stock roots stay). Without a way to point those at the
    workdir, "generate a part and then use it" is unrepresentable, exactly as
    "start from an existing board" was before ``seed`` (SR-520). It also finally
    gives ``KICAD_MCP_SUPPLY_CASSETTE`` a home: replaying the cassettes has been
    a manual pre-export since P2.

    Values are ``{workdir}``-interpolated like prompts are, and echoed into
    ``meta.json`` so a run records the environment it was measured under.
    """
    import os

    applied = {k: str(v).replace("{workdir}", str(workdir))
               for k, v in env.items()}
    os.environ.update(applied)
    return applied


class SeedError(RuntimeError):
    """A scenario's seed fixture is missing or has drifted.

    Raised (and reported as an infra error, exit 2) rather than graded: a
    broken fixture is not the agent's failure, and grading it would attribute
    a fixture bug to the model.
    """


def _tree_sha256(root: Path) -> str:
    """Content hash over a fixture tree — sorted relative path + bytes.

    A scenario's difficulty is a property of its fixture, so scorecards are
    only comparable across runs if the fixture was byte-identical. Recorded in
    ``meta.json`` so fixture drift (someone regenerates a seed and the DRC
    baseline shifts under it) shows up instead of silently invalidating a
    trend line.
    """
    import hashlib

    h = hashlib.sha256()
    for p in sorted(q for q in root.rglob("*") if q.is_file()):
        h.update(str(p.relative_to(root)).encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def _seed_workdir(spec: dict, workdir: Path) -> dict:
    """Copy a tracked fixture tree into the agent's cwd before launch (SR-520).

    Scenarios that grade *iteration on existing state* — repair, respin, fab
    release from an already-routed board — need the agent to open its first
    turn with files already present. ``from`` is repo-relative under
    ``evals/`` because fixtures are tracked inputs (unlike ``runs/``, which is
    gitignored output); an untracked input makes a run unreproducible.

    Only what the scenario points ``from`` at is copied, so fixture metadata
    kept alongside the seeded project — the generator script, the recorded
    baseline DRC report — stays out of the agent's reach. That separation is
    load-bearing for ``repair_drc``: ``make_seed.py`` spells out exactly which
    violations were injected, which is the answer key.
    """
    import shutil

    src = (EVALS_DIR / spec["from"]).resolve()
    if not src.is_dir():
        raise SeedError(f"seed source is not a directory: {src}")
    dest = (workdir / spec.get("into", ".")).resolve()
    if not str(dest).startswith(str(workdir.resolve())):
        raise SeedError(f"seed 'into' escapes the workdir: {spec.get('into')}")
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dest, dirs_exist_ok=True)

    got = _tree_sha256(dest)
    want = spec.get("tree_sha256")
    if want and got != want:
        raise SeedError(
            f"seed fixture drift: {spec['from']} hashes {got}, scenario "
            f"pins {want}. Regenerate the scenario's pin deliberately (and "
            f"re-record any baseline report) — do not just update the hash.")
    files = sum(1 for p in dest.rglob("*") if p.is_file())
    return {"from": spec["from"], "into": spec.get("into", "."),
            "files": files, "tree_sha256": got}


def _unique_dir(parent: Path, prefix: str) -> Path:
    """Create ``parent`` if needed and a uniquely-named child under it.

    ``mkdtemp`` rather than a hand-rolled suffix: uniqueness is guaranteed by
    the create-exclusive retry loop, not by hoping the clock ticked between two
    runs (SR-1107). ``mkdtemp``'s 0700 is relaxed to the 0755 a plain ``mkdir``
    used to produce, so the artifact tree keeps the permissions other tooling
    (and a human poking at ``evals/runs/``) has always seen.
    """
    parent.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(prefix=prefix, dir=parent))
    path.chmod(0o755)
    return path


def live_workdir_root() -> Path:
    """Where the agent's live workdir is created.

    The agent's cwd must live OUTSIDE the repo: a workdir under ``evals/runs/``
    made the agent under test inherit the repo's CLAUDE.md, project memory (one
    run WROTE to it), and settings scope (measured 2026-07-24). The default is
    therefore ``~/.cache/kicad-mcp-evals`` and must stay outside the tree.

    ``KICAD_MCP_EVALS_CACHE`` overrides the root so a test suite can aim the
    live workdir at its own ``tmp_path`` and stop writing into the real user
    cache (SR-1107).
    """
    if (override := os.environ.get(EVALS_CACHE_ENV)):
        return Path(override).expanduser()
    return Path.home() / ".cache" / "kicad-mcp-evals"


def _make_live_workdir(sid: str, stamp: str) -> Path:
    """Create a fresh, collision-proof live workdir and return it.

    The name used to be exactly ``<sid>_<stamp>`` with a stamp resolved to the
    second, created with ``mkdir(exist_ok=False)`` — so two runs of the same
    scenario starting in the same second raced and the loser died with
    ``FileExistsError`` (SR-1107; reproduced ~100 % under xdist, and equally
    reachable by two real eval runs on one box). ``mkdtemp`` keeps the
    human-readable ``<sid>_<stamp>_`` prefix while making the leaf unique by
    construction rather than by hoping the clock ticked.
    """
    return _unique_dir(live_workdir_root(), prefix=f"{sid}_{stamp}_")


def run(scenario_path: Path, model: str, runs_dir: Path,
        max_turns: int | None, timeout_s: int | None,
        ignore_fr_busy: bool = False, isolated_settings: bool = True,
        max_budget_usd: float | None = None) -> int:
    scenario = json.loads(scenario_path.read_text())
    sid = scenario["id"]

    if (why := model_preflight(model)):
        print(f"infra: {why}", file=sys.stderr)
        return 2

    # Before anything is spent: a checkout that cannot host the MCP server
    # would grade the model for the harness's fault (SR-1105).
    if (why := venv_preflight()):
        print(f"infra: {why}", file=sys.stderr)
        return 2

    busy = _freerouting_busy()
    if busy and not ignore_fr_busy:
        print(f"infra: Freerouting already active on this box — refusing to "
              f"start (agent may autoroute). Offender:\n  {busy}\n"
              f"Re-run with --ignore-fr-busy to override.", file=sys.stderr)
        return 2

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%SZ")
    # Unique by construction, same reason as the live workdir (SR-1107): the
    # stamp resolves to the second, so same-scenario/same-model/same-rev runs
    # started together used to race on this path too. The leaf still SORTS and
    # READS the same — stamp first, so report.py's ``name.split("_")[0]``
    # start-date parse is unchanged.
    run_dir = _unique_dir(
        runs_dir / sid,
        prefix=f"{stamp}_{_dir_safe(model)}_{_git_rev(REPO_ROOT)}_")
    # The agent's cwd lives OUTSIDE the repo (see live_workdir_root) and its
    # leaf is unique by construction (see _make_live_workdir). It is moved into
    # run_dir/workdir after the run so grading and the run-dir layout are
    # unchanged.
    live_workdir = _make_live_workdir(sid, stamp)
    workdir = live_workdir

    # Seeding happens BEFORE the prompt is interpolated and the agent launched:
    # the seeded files must be what it sees on turn 1. The settings file, MCP
    # config, and launcher all land in run_dir rather than the workdir, so
    # there is no ordering interaction with them.
    seed_meta: dict | None = None
    if (seed_spec := scenario.get("seed")):
        try:
            seed_meta = _seed_workdir(seed_spec, workdir)
        except SeedError as exc:
            print(f"infra: {exc}", file=sys.stderr)
            return 2
        print(f"[{sid}] seeded {seed_meta['files']} file(s) from "
              f"{seed_meta['from']} (sha256 {seed_meta['tree_sha256'][:12]})",
              flush=True)

    # Lint BEFORE launching: an unknown rubric key is an assertion that will
    # not happen, and finding that out after a $2-5 metered session has been
    # spent is the wrong end of the run (SR-566).
    sys.path.insert(0, str(EVALS_DIR))
    from grade import validate_scenario

    if (unknown := validate_scenario(scenario)):
        print("infra: scenario declares key(s) no grader reads — the "
              "assertion would silently not happen:\n  "
              + "\n  ".join(unknown), file=sys.stderr)
        return 2

    # Before the MCP config is written and the agent launched: the server
    # subprocess must be born with these already set.
    scenario_env = _apply_scenario_env(scenario.get("env") or {}, workdir)
    if scenario_env:
        print(f"[{sid}] env: {', '.join(sorted(scenario_env))}", flush=True)

    try:
        turn_specs = scenario_turns(scenario)
    except ScenarioError as exc:
        print(f"infra: {exc}", file=sys.stderr)
        return 2
    budget_s = timeout_s or scenario.get("timeout_s", 1800)
    dialogue = scenario.get("dialogue")
    try:
        cassette_env, cassette_meta = _cassette_env(scenario)
    except ScenarioError as exc:
        print(f"infra: {exc}", file=sys.stderr)
        return 2
    # The agent's MCP server subprocess is spawned by the claude CLI, so it
    # inherits whatever env we hand the CLI — which is how the cassette
    # reaches the supply backends.
    agent_env = dict(os.environ, **cassette_env) if cassette_env else None
    # SR-2257: a tool call may be silent for the scenario's whole budget.
    mcp_config = _mcp_config(run_dir, dialogue, tool_timeout_s=budget_s)
    # Resolve the server package BEFORE the agent launches, not just for
    # meta.json afterwards: "?" means the session about to start would have no
    # mcp__kicad surface, and grading that produces a model FAIL for a harness
    # fault (SR-1105). Same probe, moved earlier; the value is reused in meta.
    server_package = _resolved_server_path(run_dir / "mcp_server_launcher.py")
    if server_package == "?":
        print(f"infra: the MCP server package would not import under "
              f"{VENV_PY}\n"
              f"  The agent would open with mcp_servers: [] and zero "
              f"mcp__kicad tools, and the scorecard would blame the model.\n"
              f"  Probe: {VENV_PY} -c 'import kicad_mcp' with "
              f"{REPO_ROOT / 'kicad_mcp'} prepended to sys.path.",
              file=sys.stderr)
        return 2

    tools = _allowed_tools(scenario)
    # SR-571 + SR-526: the permission wall is computed over the EFFECTIVE grant.
    # For a dialogue scenario that grant includes the harness server, so it
    # must come from _allowed_tools(), not the raw scenario key — otherwise
    # the wall would be built against a list the agent isn't running under.
    # No prompt/--max-turns here: SR-526 drives one `claude` invocation per
    # turn off this base, so both are per-turn arguments now.
    allowed = tools
    denied = _denied_builtins(tools)
    granted_builtins = _granted_builtins(tools)

    base_cmd = [
        "claude",
        "--output-format", "stream-json", "--verbose",
        "--mcp-config", str(mcp_config),
        "--strict-mcp-config",
        # The deny-by-default wall (SR-1105). Always passed, including as the
        # empty string, which is how the CLI spells "no built-ins at all".
        # Placed before --allowedTools because both are variadic options and
        # the parser only stops collecting at the next `-`-prefixed token.
        "--tools", ",".join(granted_builtins),
        "--allowedTools", ",".join(tools),
    ]
    if isolated_settings:
        base_cmd += ["--settings", str(_isolated_settings(run_dir, denied)),
                     "--setting-sources", "project,local"]
    base_cmd += ["--model", model]

    print(f"[{sid}] run dir: {run_dir}", flush=True)
    if cassette_meta:
        print(f"[{sid}] cassette: {cassette_meta['mode']}:"
              f"{cassette_meta['dir']} ({cassette_meta['files']} recording(s))",
              flush=True)
    if dialogue:
        print(f"[{sid}] dialogue: harness ask_user serving "
              f"{len([k for k in dialogue if k != 'fallback'])} topic(s)",
              flush=True)
    if len(turn_specs) > 1:
        print(f"[{sid}] {len(turn_specs)} turns", flush=True)
    print(f"[{sid}] built-ins available: "
          f"{', '.join(granted_builtins) or '(none)'}", flush=True)

    transcript_path = run_dir / "transcript.jsonl"
    transcript_path.write_text("")
    result_event: dict = {}
    turn_meta: list[dict] = []
    agent_rc: int | str = 0
    session: str | None = None
    offset = 0
    #: Set when the CLI offered a tool the scenario never granted (SR-1105).
    breach: list[str] = []
    offered_tools: list[str] | None = None
    t0 = time.monotonic()

    from box_health import BoxSampler
    with BoxSampler() as box, (run_dir / "stderr.log").open("w") as errlog:
        for i, spec in enumerate(turn_specs):
            remaining = budget_s - (time.monotonic() - t0)
            turn_budget = spec.get("timeout_s") or remaining
            turn_budget = min(turn_budget, remaining)
            if turn_budget <= 0:
                agent_rc = f"timeout({budget_s}s)"
                turn_meta.append({"turn": i, "skipped": "budget exhausted"})
                break
            # SR-3265: the dollar cap travels into the session itself, so one run
            # cannot carry a capped panel past its limit.
            usd_left = _usd_left(max_budget_usd, turn_meta)
            if usd_left is not None and usd_left < 0.01:
                agent_rc = "usd_budget_exhausted"
                turn_meta.append({"turn": i, "skipped": "usd budget exhausted"})
                break

            prompt = spec["prompt"].replace("{workdir}", str(workdir))
            cmd = list(base_cmd) + [
                "-p", prompt,
                "--max-turns", str(max_turns or spec.get("max_turns")
                                   or scenario.get("max_turns", 60)),
            ] + _budget_args(usd_left)
            # Turn 2+ continues the SAME agent session: the point of a
            # multi-turn scenario is that the agent still remembers what it
            # built, so the second requirement lands as a revision rather than
            # a fresh build in a workdir that happens to have files in it.
            if i and session:
                cmd += ["--resume", session]
            elif i:
                print(f"infra: no session id from turn {i - 1}; cannot resume",
                      file=sys.stderr)
                agent_rc = "no-session-id"
                break

            # Marker event: the transcript stays one file (every layer already
            # reads it whole) while remaining sliceable per turn.
            with transcript_path.open("a") as fh:
                fh.write(json.dumps({
                    "type": "eval_turn", "index": i,
                    "prompt": prompt, "resumed": bool(i and session)}) + "\n")

            turn_t0 = time.monotonic()
            with transcript_path.open("a") as transcript:
                try:
                    # #209: own session; the whole tree is reaped on any exit.
                    rc, reaped = run_agent(
                        cmd, cwd=workdir, stdout=transcript, stderr=errlog,
                        timeout=turn_budget, env=agent_env)
                except FileNotFoundError:
                    print("infra error: `claude` CLI not on PATH",
                          file=sys.stderr)
                    return 2
            turn_wall = round(time.monotonic() - turn_t0, 1)

            events, offset = _read_events(transcript_path, offset)
            session = _session_id(events) or session
            # The CLI's own tool list, checked against the grant while the run
            # is still going (SR-1105). A wall that has gone stale is found HERE,
            # loudly, instead of surfacing as an ungranted call in the grade —
            # or, worse, not surfacing at all because the agent happened not to
            # touch the tool it should never have been offered.
            if (turn_offered := _offered_tools(events)) is not None:
                offered_tools = turn_offered
                breach = _ungranted_offered(turn_offered, allowed)
            results = [ev for ev in events if ev.get("type") == "result"]
            turn_result = {k: results[-1].get(k) for k in
                           ("subtype", "is_error", "num_turns",
                            "total_cost_usd", "duration_ms")} if results else {}
            if turn_result:
                result_event = turn_result
            entry = {"turn": i, "wall_s": turn_wall, "exit": rc,
                     "resumed": bool(i), "result": turn_result, "reaped": reaped}
            if turn_result.get("total_cost_usd") is None:
                # #209: a killed CLI reports no cost; the cap must still see it.
                entry["cost_estimate"] = estimate_turn_cost(events, usd_left)
            # Snapshot BEFORE the next turn overwrites what this one left —
            # including after a failed turn, where the partial state is the
            # most informative artifact the run has. Skipped entirely for
            # single-turn scenarios: nothing can have been overwritten.
            if len(turn_specs) > 1:
                entry["snapshot"] = _snapshot_turn(workdir, run_dir, i)
            turn_meta.append(entry)
            print(f"[{sid}] turn {i + 1}/{len(turn_specs)} done in "
                  f"{turn_wall}s (exit {rc})", flush=True)

            if breach:
                # Nothing after this point is a measurement of the scenario, so
                # do not spend the remaining turns on it.
                agent_rc = rc
                print(f"[{sid}] tool wall BREACHED — {len(breach)} ungranted "
                      f"tool(s) offered; stopping", file=sys.stderr, flush=True)
                break

            if rc != 0:
                # A turn that died takes the rest of the conversation with it:
                # resuming onto a broken session would grade a state no
                # scenario describes.
                agent_rc = rc
                break
            agent_rc = rc
    wall = round(time.monotonic() - t0, 1)
    box_load = box.summary()

    import shutil
    shutil.move(str(live_workdir), str(run_dir / "workdir"))

    costs = [turn_cost(t) for t in turn_meta if "skipped" not in t]
    estimated = any("cost_estimate" in t for t in turn_meta)
    nturns = [t["result"].get("num_turns") for t in turn_meta
              if t.get("result", {}).get("num_turns") is not None]
    turn_totals = {
        "turns_run": len([t for t in turn_meta if "skipped" not in t]),
        "turns_declared": len(turn_specs),
        # Per-turn cost is what makes the "multi-turn scenarios cost roughly
        # double" claim in SR-518 checkable rather than asserted.
        "total_cost_usd": round(sum(costs), 4) if costs else None,
        # #209: true when any turn's figure is a transcript/cap estimate.
        "cost_estimated": estimated,
        "num_turns": sum(nturns) if nturns else None,
    }

    # #518: the whole transcript, so a turn that resumed onto another model shows.
    model_reported = reported_models(_read_events(transcript_path, 0)[0])
    print(f"[{sid}] model: asked for {model}, CLI reported "
          f"{', '.join(model_reported['session']) or 'none'}", flush=True)

    from grade import grade_run
    scorecard = grade_run(run_dir, scenario, box_load)
    (run_dir / "scorecard.json").write_text(json.dumps(scorecard, indent=2))

    meta = {
        "scenario": sid,
        "scenario_file": str(scenario_path),
        "model": model,
        # #518: what the CLI said it ran. ``model`` may be an alias, and an
        # alias moves. Empty lists mean the CLI reported nothing.
        "model_reported": model_reported,
        "repo_rev": _git_rev(REPO_ROOT),
        # Provenance: the file the server's `kicad_mcp` package ACTUALLY
        # resolved to. `repo_rev` alone is a claim about this checkout;
        # this is evidence the run exercised it (see _server_launcher).
        # Probed before launch now (SR-1105) — "?" refuses the run outright, so
        # this field can no longer be the only tell on a run that measured
        # nothing. The old call passed `run_dir`, which made the probe's cwd
        # the *scenario* dir rather than the run dir.
        "server_package": server_package,
        "started_utc": stamp,
        "wall_s": wall,
        # #117: the load this box was under while the agent session ran.
        "box_load": box_load,
        "isolated_settings": isolated_settings,
        # The effective tool policy this run actually ran under (SR-571), so
        # scorecards stay comparable when the policy changes: a run graded
        # before enforcement existed is not the same experiment as one after.
        "tool_grant": {
            "allowed": allowed,
            # SR-1105: the deny roster is now the SECOND wall. `available_builtins`
            # is the `--tools` allow list — the set the CLI was told to ship —
            # and `offered_tools` is what it actually advertised. The three
            # together are what makes a run comparable: expanding the roster
            # changes `denied_builtins` for every scenario, so a scorecard from
            # before this landed is not the same experiment as one from after.
            "available_builtins": granted_builtins,
            "denied_builtins": denied if isolated_settings else [],
            "enforced": isolated_settings,
            "offered_tools": offered_tools,
            "ungranted_offered": breach,
        },
        "seed": seed_meta,
        "env": scenario_env or None,
        "agent_exit": agent_rc,
        "agent_result": result_event,
        # Multi-turn (SR-526): per-turn wall/cost/turn-count, plus totals. The
        # single-turn case keeps one entry here rather than a special shape,
        # so trend tooling never has to branch on scenario arity.
        "turns": turn_meta,
        "turn_totals": turn_totals,
        # SR-3265: the dollar cap this run was given, and whether it ended a
        # turn. A run the cap cut short is a measurement of the cap.
        "budget": {"max_usd": max_budget_usd,
                   "hit": _budget_hit(turn_meta)
                   or agent_rc == "usd_budget_exhausted"},
        "cassette": cassette_meta,
        "dialogue_topics": sorted(k for k in (dialogue or {})
                                  if k != "fallback") or None,
        "harness": scorecard.get("harness", {}),
        # What the verdict below was made with: a later KiCad or a later layer
        # can turn the same files red.
        "graded_with": graded_with(run_dir, scorecard),
        "pass": scorecard["pass"],
    }
    (run_dir / "meta.json").write_text(json.dumps(meta, indent=2))

    print(json.dumps(scorecard, indent=2))

    # The tool wall itself failed (SR-1105). Reported ahead of the grade-time
    # audit because it is the more fundamental finding: the audit can only see
    # tools the agent chose to CALL, whereas this says the agent was offered a
    # surface the scenario never described — true whether or not it took the
    # bait, and therefore the thing that invalidates the run.
    if breach:
        print(f"[{sid}] INVALID (tool wall) in {wall}s — {run_dir}\n"
              f"  {len(breach)} ungranted tool(s) offered to the agent: "
              f"{', '.join(breach)}\n"
              f"  The grant was {', '.join(allowed)}; --tools shipped "
              f"{', '.join(granted_builtins) or '(none)'}.\n"
              f"  Add them to DENIABLE_BUILTIN_TOOLS and check whether this "
              f"CLI honours --tools (evals/run_scenario.py, SR-1105).",
              file=sys.stderr, flush=True)
        return 2

    # A harness fault is not a model verdict. A run that hit a permission wall
    # or reached a tool the scenario never granted measured the wrong thing,
    # and `agent_exit: 0` / `subtype: "success"` make it indistinguishable from
    # a completed session (SR-571). Report it as an infra error (exit 2) so it
    # never lands in a trend line as a model PASS or FAIL.
    harness = scorecard.get("harness", {})
    if not harness.get("pass", True):
        print(f"[{sid}] INVALID (harness) in {wall}s — {run_dir}\n"
              f"  {harness.get('note', '')}", file=sys.stderr, flush=True)
        return 2

    print(f"[{sid}] {'PASS' if scorecard['pass'] else 'FAIL'} "
          f"in {wall}s — {run_dir}", flush=True)
    return 0 if scorecard["pass"] else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("scenario", type=Path)
    ap.add_argument("--model", required=True,
                    help="model for the agent under test; required, because the "
                         "CLI's default changes. Prefer a full ID over an alias")
    ap.add_argument("--runs-dir", type=Path, default=EVALS_DIR / "runs")
    ap.add_argument("--max-turns", type=int, default=None)
    ap.add_argument("--timeout", type=int, default=None, dest="timeout_s")
    ap.add_argument("--ignore-fr-busy", action="store_true",
                    help="start even if another Freerouting run is active")
    ap.add_argument("--no-isolated-settings", action="store_true",
                    help="inherit the invoking user's ~/.claude settings/"
                         "hooks/allowlists instead of the run-dir minimal "
                         "settings (non-hermetic; default is isolated)")
    ap.add_argument("--max-budget-usd", type=float, default=None,
                    help="dollar cap for the whole run, passed to each claude "
                         "turn as --max-budget-usd (SR-3265)")
    a = ap.parse_args()
    return run(a.scenario, a.model, a.runs_dir, a.max_turns, a.timeout_s,
               ignore_fr_busy=a.ignore_fr_busy,
               isolated_settings=not a.no_isolated_settings,
               max_budget_usd=a.max_budget_usd)


if __name__ == "__main__":
    sys.exit(main())
