"""One agent turn as a process tree the driver owns, and what it cost (#209).

Two defects of the paid trials of 2026-12-15 live here:

* **Orphans.** ``subprocess.run(..., timeout=)`` kills only the ``claude`` CLI
  on a timeout. The kicad MCP server the CLI spawned, and a Freerouting JVM
  an in-flight ``autoroute`` started, were re-parented to init and kept
  running, so the next run's Freerouting guard refused as infra: one timed-out
  run cost 12 later runs of a panel. :func:`run_agent` starts the CLI as the
  leader of its own session and process group, and :func:`reap_session`
  ends everything that run left: the group, the session, and every descendant
  of the leader (a child that called ``setsid`` itself leaves the group but not
  the tree). Processes are found by their ids and their parentage, never by a
  name pattern, and each is checked against its recorded start time before a
  signal, so a recycled pid is never hit.
* **Uncounted spend.** A killed CLI writes no ``result`` event, so the turn
  has no ``total_cost_usd`` and ``--max-usd`` never saw it (~$11.55 in that
  panel). :func:`estimate_turn_cost` prices the turn's own transcript usage at
  list price, scaled up by :data:`ESTIMATE_SCALE`; with no priceable usage it
  charges the turn's dollar cap. The figure is always marked estimated.

Linux reads ``/proc``. Elsewhere the descendants come from ``ps`` and the
session is not read, so a grandchild that left the process group is reaped
only while its parent chain is still intact.
"""
from __future__ import annotations

import importlib.util
import os
import signal
import subprocess
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent

#: Seconds between SIGTERM and SIGKILL.
GRACE_S = 10.0

#: List-price usage read ~10 % low against runs whose CLI did report a cost
#: (#209: ~$10.64 + ~$0.91 after this factor). The estimate leans high on
#: purpose: it feeds a hard dollar cap.
ESTIMATE_SCALE = 1.15


# ---------------------------------------------------------------- processes

def _proc_table() -> dict[int, dict]:
    """``pid -> {ppid, pgid, sid, start}`` for every process visible now."""
    proc = Path("/proc")
    if not (proc / "self" / "stat").exists():
        return _ps_table()
    table: dict[int, dict] = {}
    for d in proc.iterdir():
        if not d.name.isdigit():
            continue
        try:
            raw = (d / "stat").read_text()
        except OSError:
            continue
        # comm may hold spaces and parens; the fields after its last ')' do not.
        fields = raw[raw.rfind(")") + 2:].split()
        if fields[0] in ("Z", "X"):
            continue  # already dead; only its parent can reap it
        table[int(d.name)] = {"ppid": int(fields[1]), "pgid": int(fields[2]),
                              "sid": int(fields[3]), "start": fields[19]}
    return table


def _ps_table() -> dict[int, dict]:
    try:
        out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,pgid=,stat=,lstart="],
                             capture_output=True, text=True, timeout=30,
                             check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    table = {}
    for line in out.splitlines():
        parts = line.split(None, 4)
        if len(parts) < 5 or parts[3].startswith("Z"):
            continue
        table[int(parts[0])] = {"ppid": int(parts[1]), "pgid": int(parts[2]),
                                "sid": None, "start": parts[4].strip()}
    return table


def _protected() -> set[int]:
    """This process and its ancestors: never a target, whatever the table says."""
    table = _proc_table()
    keep, pid = set(), os.getpid()
    while pid > 1 and pid not in keep:
        keep.add(pid)
        pid = (table.get(pid) or {}).get("ppid", 0)
    return keep


def session_members(leader: int, leader_start: str | None = None,
                    table: dict[int, dict] | None = None) -> dict[int, str]:
    """``pid -> start`` of every live process the run started under ``leader``.

    The union of ``leader`` itself, its process group, its session and all of
    their descendants. Orphans re-parented to init keep the session and group
    ids, so they are found after the leader has exited (Linux does not hand a
    pid out again while a process still names it as its group or session).
    If ``leader`` now names a different process than the one started at
    ``leader_start``, the pid was recycled, so nothing of the run is left and
    nothing is returned.
    """
    table = _proc_table() if table is None else table
    now = table.get(leader)
    if leader_start is not None and now is not None and now["start"] != leader_start:
        return {}
    found = {p for p, row in table.items()
             if p == leader or row["pgid"] == leader or row["sid"] == leader}
    children: dict[int, list[int]] = {}
    for p, row in table.items():
        children.setdefault(row["ppid"], []).append(p)
    stack = list(found)
    while stack:
        for child in children.get(stack.pop(), []):
            if child not in found:
                found.add(child)
                stack.append(child)
    found -= _protected()
    return {p: table[p]["start"] for p in found}


def _signal_all(targets: dict[int, str], sig: int) -> list[int]:
    """Send ``sig`` to each target still running with its recorded start time."""
    now = _proc_table()
    hit = []
    for pid, start in targets.items():
        if (now.get(pid) or {}).get("start") != start:
            continue  # gone, or the pid now names another process
        try:
            os.kill(pid, sig)
            hit.append(pid)
        except (ProcessLookupError, PermissionError):
            continue
    return hit


def reap_session(leader: int, proc: subprocess.Popen | None = None,
                 grace_s: float = GRACE_S, leader_start: str | None = None) -> dict:
    """End every process of the run led by ``leader``: TERM, wait, KILL.

    Returns what was signalled, for ``meta.json``. Safe to call when the run
    has already ended cleanly: it then finds nothing and signals nothing.
    """
    targets = session_members(leader, leader_start)
    termed = _signal_all(targets, signal.SIGTERM)
    deadline = time.monotonic() + grace_s
    while True:
        if proc is not None:
            proc.poll()  # reap the leader's zombie so it stops counting
        # Re-read: a process may have forked while it was being stopped.
        targets.update(session_members(leader, leader_start))
        live = {p: s for p, s in targets.items()
                if (_proc_table().get(p) or {}).get("start") == s}
        if not live or time.monotonic() >= deadline:
            break
        time.sleep(0.1)
    killed = _signal_all(live, signal.SIGKILL)
    if proc is not None:
        try:
            proc.wait(timeout=grace_s)
        except subprocess.TimeoutExpired:
            pass
    return {"terminated": sorted(termed), "killed": sorted(killed)}


def run_agent(cmd: list[str], *, cwd, stdout, stderr, env, timeout: float,
              grace_s: float = GRACE_S) -> tuple[int | str, dict]:
    """Run one agent turn in its own session; reap its tree however it ends.

    Returns ``(exit, reaped)``: the CLI's return code, or ``"timeout(<n>s)"``,
    and what :func:`reap_session` had to stop. ``FileNotFoundError`` (no CLI)
    propagates to the caller.
    """
    proc = subprocess.Popen(cmd, cwd=cwd, stdout=stdout, stderr=stderr, env=env,
                            start_new_session=True)
    leader_start = (_proc_table().get(proc.pid) or {}).get("start")
    try:
        rc: int | str = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        rc = f"timeout({round(timeout)}s)"
    # Always, not only on a timeout: a CLI that exits normally can still leave
    # a server or a router behind, and nothing of this session may outlive it.
    reaped = reap_session(proc.pid, proc, grace_s, leader_start)
    return rc, reaped


# --------------------------------------------------------------------- cost

def _claude_models():
    spec = importlib.util.spec_from_file_location(
        "eval_claude_models", HERE / "paid" / "claude_models.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _priced_model(model: str | None, pricing: dict) -> str | None:
    if not model:
        return None
    if model in pricing:
        return model
    # A dated ID (``claude-opus-5-5-20261101``) prices as its family.
    return next((k for k in sorted(pricing, key=len, reverse=True)
                 if model.startswith(k)), None)


def transcript_usage_usd(events: list[dict]) -> tuple[float, int, list[str]]:
    """List-price USD of every assistant message in ``events``.

    The stream repeats one message's usage on each of its content blocks, so a
    message is counted once, by id, with the last usage it carried. Returns
    ``(usd, messages priced, models with no price)``.
    """
    cm = _claude_models()
    last: dict[str, tuple[str | None, dict]] = {}
    for n, ev in enumerate(events):
        msg = ev.get("message") if ev.get("type") == "assistant" else None
        if not isinstance(msg, dict) or not isinstance(msg.get("usage"), dict):
            continue
        last[msg.get("id") or f"#{n}"] = (msg.get("model"), msg["usage"])
    usd, unpriced = 0.0, set()
    for model, usage in last.values():
        key = _priced_model(model, cm.PRICING)
        if key is None:
            unpriced.add(str(model))
            continue
        usd += cm.cost_of(usage, key)
    return usd, len(last), sorted(unpriced)


def estimate_turn_cost(events: list[dict], usd_cap: float | None) -> dict:
    """What a turn that reported no cost should be charged, marked estimated.

    The transcript's usage at list price × :data:`ESTIMATE_SCALE`. When some
    usage cannot be priced (an unknown model) or none was recorded at all, the
    turn's own dollar cap is charged instead if it had one, as the most it
    could have spent; with neither, the usage figure stands, flagged.
    """
    usd, messages, unpriced = transcript_usage_usd(events)
    est = {"estimated": True, "messages": messages, "scale": ESTIMATE_SCALE,
           "usd": round(usd * ESTIMATE_SCALE, 4), "source": "transcript_usage"}
    if unpriced:
        est["unpriced_models"] = unpriced
    if (unpriced or not messages) and usd_cap is not None:
        est.update(usd=round(max(usd_cap, est["usd"]), 4), source="turn_cap")
    return est


def turn_cost(entry: dict) -> float:
    """A turn's spend: the CLI's own figure, else the recorded estimate."""
    reported = (entry.get("result") or {}).get("total_cost_usd")
    if reported is not None:
        return float(reported)
    return float((entry.get("cost_estimate") or {}).get("usd") or 0.0)


def reported_models(events: list[dict]) -> dict[str, list[str]]:
    """The models the CLI says a run used, each list in first-seen order (#518).

    ``session`` is the ``init`` event's model, one per distinct value over the
    turns: what the requested name resolved to. ``answered`` is what the
    assistant messages carry, and ``billed`` the ``result`` events'
    ``modelUsage`` keys, which also name a side model the CLI used on its own.
    """
    session: dict[str, None] = {}
    answered: dict[str, None] = {}
    billed: dict[str, None] = {}
    for ev in events:
        kind = ev.get("type")
        if kind == "system" and ev.get("subtype") == "init":
            session[ev.get("model")] = None
        elif kind == "assistant":
            answered[(ev.get("message") or {}).get("model")] = None
        elif kind == "result":
            billed.update(dict.fromkeys(ev.get("modelUsage") or {}))
    # The CLI labels its own notices "<synthetic>"; no model wrote those.
    return {name: [m for m in seen if m and m != "<synthetic>"]
            for name, seen in (("session", session), ("answered", answered),
                               ("billed", billed))}
