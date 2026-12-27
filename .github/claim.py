#!/usr/bin/env python3
"""Cross-machine issue claims for multi-agent work (SR-866).

Several agents run against this repo at once — this box, the Windows/WSL2 box,
cloud sessions — and they all authenticate as the same GitHub user. Without a
claim protocol two of them pick the same issue: ``fix/440-bjt-golden-verdict``
and ``fix/440-golden-regen`` both exist, as do two branches each for SR-128 and
SR-467. This script makes "who is working on what" a fact both machines can read.

The lock is a REF, created server-side before any work starts
-----------------------------------------------------------------------------
``POST /repos/{owner}/{repo}/git/refs`` is the only genuine test-and-set GitHub
offers: creating a ref that already exists returns ``422 Reference already
exists``. Issue assignment, labels, and comments are all last-write-wins and
cannot arbitrate a race.

Note that ``git push`` is NOT a substitute. If the remote branch already exists
at the same base commit, pushing that same sha succeeds as "Everything
up-to-date" — both agents get a green push and both believe they hold the
claim. The ref-create API is the only call that fails on contention.

The lock USED to be the work branch itself, which made ``--adopt`` unsafe: it
exists precisely for a branch whose ref is already there, so there was no
create-or-fail step in it and two agents could adopt the same handed-off branch
(SR-1141). The lock is now a ref in a namespace of its own,
``refs/silkroute-claims/<issue>``, pointing at a blob that names its holder.
Creating that is a test-and-set whether or not the branch exists, so an
ordinary claim and an adoption share ONE primitive with one guarantee. See
"THE LOCK" below the plumbing for the full argument, the re-entrancy rule that
keeps an agent from being refused by its own lock, and how a stale lock is
broken. The namespace is invisible to ``git ls-remote --heads``, to a default
``git fetch``, and to GitHub's branch list.

The branch is still created for an ordinary claim, still self-releases when it
is deleted on merge, and every pre-existing ``<type>/<issue>-<slug>`` branch
still counts as a claim retroactively.

Liveness: heartbeat, not commit activity — and it is AUTOMATIC
-----------------------------------------------------------------------------
A gate train runs 35-80 min (registry tier ~11 h) and produces ZERO commits, so
"no commit in N hours" would reap a perfectly healthy agent. Instead the claim
carries a declared TTL and the holder edits its claim comment to prove it is
alive. Long jobs claim with a TTL that covers them (``--ttl 720`` for a train).

Heartbeating used to be a MANUAL command, which is a liveness bug (SR-1131): an
agent that concentrated for longer than its TTL — a bisect, an FR sweep, a gate
train — silently lost its claim, and the next agent's ``claim`` handed the issue
away. Two duplications were measured in one session (SR-1012, SR-1076), and SR-920
lost six finished files. So now:

  * **every subcommand auto-heartbeats** every claim this agent holds, not just
    the issue on the command line (``_auto_heartbeat``). Running the script at
    all is the proof of life.
  * a **local breadcrumb** under ``$GIT_COMMON_DIR/silkroute-claims/`` records
    what this agent believes it holds. No other machine can delete it, so a
    claim that was taken anyway becomes LOUD (exit ``4``) on the next
    invocation, instead of being discovered via a merge conflict hours later.
    A breadcrumb whose record is gone is only ever LOUD when a worktree on this
    box is holding work the server does not have (SR-1175) — the release that
    ends a claim is often made from a different checkout, which cannot reach
    this breadcrumb, and an alarm that fires on the correct sequence is an
    alarm nobody reads. See ``_warn_claim_lost``.

Releasing a lock when the agent cannot finish

Clock skew across machines is designed out: the heartbeat timestamp is
GitHub's ``updated_at`` on the comment (server-stamped on write) and "now" is
GitHub's ``Date`` response header (server-stamped on read). Neither side
consults a local clock.

Releasing a lock when the agent cannot finish
-----------------------------------------------------------------------------
The reaper must not steal an issue from a live agent, and must never destroy
work. **A ref is deleted only when the reaper can PROVE there is nothing to
lose.** Per expired claim:

  * open PR on the branch      -> NEVER reap. The PR is the liveness proof; a
    finished agent whose session ended still owns the review.
  * a local worktree on this box is on the branch holding uncommitted or
    unpushed work -> NEVER reap, and change NOTHING. That is proof of life the
    server cannot see, and it is the SR-920 case: the agent was working, not
    dead.
  * branch has commits         -> KEEP THE BRANCH, handoff.
  * branch empty, claim made on THIS machine -> provable. Delete the ref, drop
    the label, release.
  * branch empty, claim made ELSEWHERE -> unprovable from here (we cannot list
    that box's worktrees). KEEP THE BRANCH, handoff.

A handoff drops ``in-progress``, adds ``stale-claim`` and posts a comment; the
next agent then takes it over deliberately with ``claim <n> --adopt``, which
itself refuses when a local worktree is still holding work on that branch.

"Has commits" is asked of the compare API (``ahead_by``), not of local git, so
the reaper works from a checkout that never fetched the branch. "Has local
work" is the opposite: only local git can answer it, and only on one box.

The cost of erring this way is branch clutter and an extra ``--adopt``. The
cost of erring the other way is an agent's only copy of finished work, so the
asymmetry is deliberate. ``reap --ignore-local-holders`` is the escape hatch.

The reaper runs opportunistically at the start of every ``claim``, so the
scheme is self-healing with no cron job or scheduled workflow.

Usage
-----------------------------------------------------------------------------
    python .github/claim.py claim 866 --ttl 240    # exit 3 if already held
    python .github/claim.py heartbeat 866          # optional: any subcommand
                                                   # already heartbeats
    python .github/claim.py release 866            # done (PR opened/merged)
    python .github/claim.py status                 # who holds what; exit 4 if
                                                   # one of YOUR claims is gone
    python .github/claim.py reap --dry-run         # what would be released
    python .github/claim.py reap --issue 866 --break-lock
                                                   # drop a lock ref that has
                                                   # no claim record (SR-1141)
    python .github/claim.py whoami                 # this session's identity

Agent identity: per SESSION, not per box (SR-1140)
-----------------------------------------------------------------------------
``_agent_id`` used to default the agent name to the hostname, so every agent on
one box was ONE identity — ``status`` showed seven concurrent claims all held by
``linux-box/linux-box``. That is not a cosmetic flaw: it is what
forced SR-1139 to scope its auto-heartbeat narrowly, because "refresh every claim
I hold" would have refreshed every claim the BOX holds and made all of them
immortal.

This script is a FRESH PROCESS per invocation, so it cannot remember who it is.
The identity must come from something the surrounding session INHERITS to every
subprocess it spawns. Resolution is layered, first hit wins:

  1. ``--agent NAME``                            — explicit, always wins.
  2. ``$SILKROUTE_AGENT_ID`` / ``$SILKROUTE_AGENT`` — a launcher naming its agent.
  3. a **session anchor** inherited from the environment — see
     ``SESSION_ANCHOR_ENV`` and ``_session_anchor``. Under Claude Code that is
     ``$CLAUDE_CODE_SESSION_ID`` (one UUID per agent session, exported into
     every tool call); failing that ``$CLAUDE_PID``, pinned to that pid's
     ``/proc`` start time so a recycled pid cannot inherit a dead agent's name.
     The anchor is hashed into a short stable ``agent-xxxxxxxx``.
  4. the hostname, exactly as before, so a box with no anchor keeps working.

Anchors that were considered and REJECTED, because the two failure modes are
not symmetric. Merging several agents into one identity is the status quo —
annoying, survivable. SPLITTING one agent across two identities is dangerous:
the agent stops recognising its own claims, so it gets ``CLAIM LOST`` and exit
3 against itself and its auto-heartbeat silently stops covering half its work.

  * the controlling tty / session id / process group — MEASURED on this box:
    every tool-call shell is its own session leader and has no tty, so these
    change between two invocations by one agent. They split. Rejected.
  * the worktree path — meaningful (the reaper already inspects it) but an
    agent legitimately runs this script from several worktrees, and did so in
    the session that wrote this. It splits. Rejected.

The derived name is a pure function of the anchor, so no state has to survive
for an agent to keep its identity; the record under
``$GIT_COMMON_DIR/silkroute-claims/sessions/`` is a lookup table for a human
reading ``status``, not the source of truth.

Backwards compatibility: a claim record whose ``agent`` EQUALS its ``machine``
is a pre-SR-1140 (or anchorless) record. It names a box, not an agent, so it is
still accepted as "ours" on that box — an existing claim must never be
spuriously judged someone else's. What it does not get is the unconditional
auto-heartbeat, precisely because we cannot tell whose it is.

The converse holds too (SR-1590): a record whose agent was hashed from a session
UUID is ours on ANY box. The hostname is incidental to it and can change under
a live session; gating on it first made ``release`` refuse a session's own
claim and let its auto-heartbeat skip them until they expired. A pid anchor or
a hand-picked name is not globally unique, so those stay machine-gated.

Public mode: nothing that names the box leaves it (SR-3539)
-----------------------------------------------------------------------------
On a public repository every claim comment is world-readable, and so is every
``refs/silkroute-claims/*`` blob (``git ls-remote`` lists the whole namespace).
The records above carry the hostname (``machine``) and the absolute working
directory (``worktree``, which also spells the user name). Public mode keeps
the protocol and drops those fields from everything that is written to GitHub:

  * ``machine`` becomes an opaque **box id**, ``box-<8 hex>``: random, made once
    per clone and kept in ``$GIT_COMMON_DIR/silkroute-claims/box-id``. It still
    answers the one question the reaper asks of it — "was this claim made on
    the box I am running on?" — and says nothing else. Two clones on one box
    get two ids, which only makes the reaper keep a ref it could have deleted.
  * ``worktree`` is never sent: not in the lock blob, not in the comment.
    Breadcrumbs and the session table stay local and keep it.
  * ``claim`` and ``heartbeat`` refuse (exit 2) without a session identity —
    ``$SILKROUTE_AGENT_ID``, ``--agent``, or a session anchor — and refuse a
    hand-picked name that contains this box's hostname or user name.

It is on when ``.github/claim_public.json`` (next to this script) says
``{"public": true}`` — the public export ships that file — or when
``$SILKROUTE_CLAIM_PUBLIC=1``. An environment variable can turn it ON, never
off: a present config file is not overridable, and a config file that cannot
be parsed counts as public. The lock ref, the reaper, ``--adopt`` and the exit
codes (3 held, 4 lost) are identical in both modes.
"""

from __future__ import annotations

import argparse
import base64
import fnmatch
import hashlib
import json
import getpass
import os
import re
import secrets
import socket
import subprocess
import sys
from datetime import datetime, timezone

CLAIM_MARKER = "<!-- silkroute-claim -->"
FENCE_LANG = "silkroute-claim"
# Whose comment can be a claim (#958). Anyone may comment on a public issue, and a
# claim record steers this script: which branch the reaper deletes, whose lock it
# drops, what it posts under the maintainer's name. The API's own
# `author_association` says who has write access; the text cannot.
TRUSTED_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
LABEL_HELD = "in-progress"
LABEL_STALE = "stale-claim"
# A claim expires when it goes un-heartbeaten for this long. Raised from 90
# (SR-1131) because 90 min sat INSIDE the band of a single routine operation —
# the fast gate-train tier is 35-80 min, the full tier 70-80, one adp5052
# Freerouting sample ~43 min — so the default guaranteed a mid-job expiry.
# This is a calibration fix, NOT the fix: a longer fuse still burns down while
# an agent concentrates. The fix is `_auto_heartbeat` + `_local_holders`.
DEFAULT_TTL_MIN = 240
# 2 (SR-1140): `agent` is a per-session identity rather than the hostname, and the
# payload carries `agent_source`/`worktree` so a human can find who to ask.
SCHEMA_VERSION = 2

# Environment variables carrying a value that is constant for one agent SESSION
# and inherited by every subprocess it spawns. First non-empty one wins. A
# fresh process can read nothing else that is both stable and per-agent.
SESSION_ANCHOR_ENV = (
    "SILKROUTE_SESSION_ID",    # explicit: any launcher can pin its own session
    "CLAUDE_CODE_SESSION_ID",  # Claude Code: one UUID per agent session
    "CLAUDE_SESSION_ID",       # older/alternate spelling
)

# Env vars naming the PID of the agent process itself, used only when no
# session id is exported. A bare pid is not enough — pids are recycled — so it
# is pinned to that process's /proc start time.
SESSION_ANCHOR_PID_ENV = ("SILKROUTE_AGENT_PID", "CLAUDE_PID")

# Env vars naming the agent outright.
AGENT_NAME_ENV = ("SILKROUTE_AGENT_ID", "SILKROUTE_AGENT")

# Public mode (SR-3539): see the module docstring. The config file is what the
# public export ships; the env var can only switch public mode ON.
PUBLIC_MODE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "claim_public.json")
PUBLIC_MODE_ENV = "SILKROUTE_CLAIM_PUBLIC"
# Fields that describe the local box and are never written to GitHub in public
# mode. `machine` is not here: public mode REPLACES it with the box id.
LOCAL_ONLY_FIELDS = ("worktree",)

# Exit status for "you believed you held this claim and you do not". Distinct
# from 3 (someone else holds it, you never did) because it means an agent's
# local work may be stranded and needs pushing NOW.
LOST_EXIT = 4

# Branch prefixes that count as a claim. `research/` and `split/` are in the
# tree's history alongside the four types CLAUDE.md names, so honour them too —
# missing one would mean handing out an issue somebody already branched for.
BRANCH_TYPES = ("feat", "fix", "chore", "docs", "research", "split")
BRANCH_RE = re.compile(rf"^(?:{'|'.join(BRANCH_TYPES)})/(\d+)-")

# Issue label -> branch type, when the caller does not pass --type.
LABEL_TYPE = {
    "bug": "fix",
    "enhancement": "feat",
    "documentation": "docs",
    "ci": "chore",
    "tracking": "chore",
    "needs-decision": "docs",
}


class ClaimError(RuntimeError):
    """A claim operation failed in a way the caller should report, not crash on."""


# --- plumbing ---------------------------------------------------------------


_REPO_ROOT_CACHE: str | None = None
_NWO_CACHE: str | None = None


def _repo_root() -> str:
    """The checkout we operate on. Memoized; resolved on first use, not import.

    Import must stay side-effect free: the module-scope ``_NWO = _nwo()`` this
    replaces turned a transient `gh` outage into a traceback before argparse had
    even run, and made the script impossible to unit-test without a network.
    """
    global _REPO_ROOT_CACHE
    if _REPO_ROOT_CACHE is None:
        _REPO_ROOT_CACHE = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
    return _REPO_ROOT_CACHE


#: SR-1316. `gh` keeps ONE active account per user, box-wide. When another
#: session runs `gh auth switch`, every other session's `gh` calls start failing
#: against this private repo — and they fail by saying the REPOSITORY does not
#: exist, not that auth is wrong:
#:
#:     Could not resolve to a Repository with the name 'gchen19/SilkRoute'.
#:
#: That is indistinguishable, to a caller reading a JSON result, from "the
#: record is not there". Two inputs to the CLAIM LOST decision are gh-shaped —
#: the claim record and `_open_pr` — so a mid-session account flip made
#: `claim.py` announce that a perfectly healthy claim had been stolen and that
#: local work was at risk (observed 3x on 2026-08-28/29, e.g. SR-1232).
#:
#: So this class of failure must never reach a caller as "absent". It raises,
#: loudly, naming the account that is active and the one this repo needs.
_GH_AUTH_FAILURE_MARKERS = (
    "could not resolve to a repository",
    "bad credentials",
    "requires authentication",
    "gh auth login",
    "http 401",
    "http 403",
)


def _active_gh_account() -> str:
    """The account `gh` is currently acting as, or '' if it cannot be read.

    Best-effort and never raises: this runs on the error path, and an
    unreadable account must not replace the real error with its own.
    """
    try:
        proc = subprocess.run(
            ["gh", "auth", "status"], capture_output=True, text=True,
            timeout=15, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    for line in (proc.stdout + proc.stderr).splitlines():
        if "Logged in to" in line and "account" in line:
            parts = line.split("account", 1)[1].strip().split()
            if parts:
                return parts[0]
    return ""


def _gh(args: list[str], *, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        ["gh", *args], capture_output=True, text=True, cwd=_repo_root(),
    )
    err = (proc.stderr or "").lower()
    # SR-1316: ALWAYS fatal, even under check=False. A caller that treats a failed
    # lookup as "not found" would turn an account flip into a phantom lost
    # claim — the one verdict in this script that must never be wrong.
    auth = proc.returncode != 0 and any(m in err
                                        for m in _GH_AUTH_FAILURE_MARKERS)
    if auth or (check and proc.returncode != 0):
        if auth:
            who = _active_gh_account()
            want = _NWO_CACHE.split("/")[0] if _NWO_CACHE else "the repo owner"
            msg = (
                f"gh {' '.join(args)} failed on AUTH, not on the record:\n"
                f"  {proc.stderr.strip()}\n"
                f"  gh's active account is {who or '(unreadable)'}; this repo "
                f"needs an account that can see {want}.\n"
                f"  `gh` keeps one active account per user box-wide, so another "
                f"session running `gh auth switch` breaks every other session.\n"
                f"  Fix:  gh auth switch --user <account-with-access>\n"
                f"  NOTHING has been concluded about your claim — this is an "
                f"auth failure, not a missing record."
            )
        else:
            msg = f"gh {' '.join(args)} failed:\n{proc.stderr.strip()}"
        raise ClaimError(msg)
    return proc


def _gh_json(args: list[str], *, check: bool = True, default=None):
    proc = _gh(args, check=check)
    if proc.returncode != 0:
        return default
    out = proc.stdout.strip()
    if not out:
        return default
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return default


def _nwo() -> str:
    """owner/name for the current repo. Memoized; resolved on first use."""
    global _NWO_CACHE
    if _NWO_CACHE is None:
        data = _gh_json(["repo", "view", "--json", "nameWithOwner"])
        if not data:
            raise ClaimError("cannot resolve the GitHub repo — is `gh` authenticated?")
        _NWO_CACHE = data["nameWithOwner"]
    return _NWO_CACHE


def _server_now() -> datetime:
    """UTC 'now' from GitHub's Date header, so no local clock is trusted.

    Falls back to the local clock if the header is unreadable; the generous
    default TTL absorbs the skew that reintroduces.
    """
    proc = _gh(["api", "-i", "rate_limit"], check=False)
    for line in proc.stdout.splitlines():
        if line.lower().startswith("date:"):
            stamp = line.split(":", 1)[1].strip()
            try:
                return datetime.strptime(
                    stamp, "%a, %d %b %Y %H:%M:%S %Z"
                ).replace(tzinfo=timezone.utc)
            except ValueError:
                break
    return datetime.now(timezone.utc)


def _parse_ts(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def _iso(when: datetime) -> str:
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _proc_start_time(pid: int) -> str | None:
    """Field 22 of /proc/<pid>/stat — the process's start time, in clock ticks.

    It is what turns a recycled pid into a different anchor. `comm` (field 2) is
    parenthesised and may itself contain spaces and brackets, so the split has
    to begin after the LAST ``)``.
    """
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
            stat = fh.read()
    except OSError:
        return None
    cut = stat.rfind(")")
    if cut < 0:
        return None
    fields = stat[cut + 2:].split()
    return fields[19] if len(fields) > 19 else None  # field 22, 3 already eaten


def _session_anchor() -> tuple[str, str] | None:
    """(kind, value) identifying THIS agent session, or None if nothing does.

    Everything here is read from the environment, because a fresh process has
    no other way to learn which session spawned it. The module docstring says
    why tty/sid/pgid and the worktree path were rejected: they split one agent
    into several identities, which is strictly worse than merging several into
    one.
    """
    for var in SESSION_ANCHOR_ENV:
        val = (os.environ.get(var) or "").strip()
        if val:
            return var.lower(), val
    for var in SESSION_ANCHOR_PID_ENV:
        raw = (os.environ.get(var) or "").strip()
        if not raw.isdigit():
            continue
        started = _proc_start_time(int(raw))
        if started:  # a pid that is gone anchors nothing; let the ladder fall
            return "pid", f"{raw}:{started}"
    return None


def _agent_name_for(anchor: tuple[str, str]) -> str:
    """A short, stable, readable name for a session anchor.

    A pure function of the anchor: no file has to survive for an agent to keep
    its identity across invocations, which is what makes the record under
    ``sessions/`` a lookup table rather than the source of truth.
    """
    digest = hashlib.sha256(f"{anchor[0]}={anchor[1]}".encode()).hexdigest()
    return f"agent-{digest[:8]}"


def _resolve_agent(
    explicit: str | None, machine: str
) -> tuple[str, str, tuple[str, str] | None]:
    """(agent, source, anchor) — the layered SR-1140 resolution, first hit wins."""
    if explicit:
        return explicit, "explicit", None
    for var in AGENT_NAME_ENV:
        val = (os.environ.get(var) or "").strip()
        if val:
            return val, f"env:{var}", None
    anchor = _session_anchor()
    if anchor:
        return _agent_name_for(anchor), f"session:{anchor[0]}", anchor
    # Nothing identifies the session. Fall back to the pre-SR-1140 behaviour so a
    # plain shell, a cron job or a cloud runner keeps working — it just gets the
    # shared box identity, with the conservative rules that go with it.
    return machine, "hostname", None


def _agent_id(explicit: str | None = None) -> tuple[str, str]:
    """(machine, agent) — the identity written into and matched against a claim."""
    machine = _machine()
    agent, _source, _anchor = _resolve_agent(explicit, machine)
    return machine, agent


# --- public mode (SR-3539) ----------------------------------------------------

_BOX_ID_CACHE: str | None = None


def _public_mode() -> bool:
    """True when claim records must not name this box (module docstring)."""
    if (os.environ.get(PUBLIC_MODE_ENV) or "").strip().lower() in {"1", "true", "yes"}:
        return True
    if not os.path.exists(PUBLIC_MODE_FILE):
        return False
    try:
        with open(PUBLIC_MODE_FILE, encoding="utf-8") as fh:
            return json.load(fh).get("public", True) is not False
    except (OSError, ValueError, AttributeError):
        return True  # the file is there for a reason: fail closed


def _box_id() -> str:
    """This clone's opaque stand-in for the hostname: ``box-<8 hex>``.

    Random, not derived from anything about the machine, so it cannot be
    reversed into a name. Made once and kept under the git common dir, which
    every worktree of the clone shares. If it cannot be stored, this process
    still gets one; the next gets another, so the reaper sees "another box"
    and keeps the ref — the safe direction.
    """
    global _BOX_ID_CACHE
    if _BOX_ID_CACHE is None:
        try:
            path = os.path.join(_breadcrumb_dir(), "box-id")
        except (OSError, subprocess.CalledProcessError):
            path = ""  # not in a clone: an id for this process only
        try:
            with open(path, encoding="utf-8") as fh:
                found = fh.read().strip()
        except OSError:
            found = ""
        if not re.fullmatch(r"box-[0-9a-f]{8}", found):
            found = f"box-{secrets.token_hex(4)}"
            try:
                if path:
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path, "w", encoding="utf-8") as fh:
                        fh.write(found + "\n")
            except OSError:
                pass
        _BOX_ID_CACHE = found
    return _BOX_ID_CACHE


def _machine() -> str:
    """The `machine` field: the hostname, or the box id in public mode."""
    return _box_id() if _public_mode() else socket.gethostname()


def _local_fields() -> dict:
    """Box-describing fields for a record that will be sent to GitHub."""
    return {} if _public_mode() else {"worktree": os.getcwd()}


def _publishable(record: dict) -> dict:
    """`record` as it may be written to GitHub. The one choke point every
    lock blob and claim comment passes, so public mode cannot be bypassed by a
    payload built somewhere that forgot `_local_fields`."""
    if not _public_mode():
        return record
    return {k: v for k, v in record.items() if k not in LOCAL_ONLY_FIELDS}


def _local_names() -> list[str]:
    """Hostname and user name, lower-cased: what a public record must not hold."""
    names = [socket.gethostname()]
    try:
        names.append(getpass.getuser())
    except (KeyError, OSError):
        pass
    return [n.lower() for n in names if n and len(n) >= 3]


def _require_public_identity(explicit: str | None, machine: str) -> None:
    """Public mode: refuse to write a claim under a box-shaped or leaky name."""
    if not _public_mode():
        return
    agent, source, _anchor = _resolve_agent(explicit, machine)
    if source == "hostname":
        raise ClaimError(
            "public mode needs a session identity: export SILKROUTE_AGENT_ID "
            "(or SILKROUTE_SESSION_ID), or pass --agent. Claude Code sessions "
            "get one from CLAUDE_CODE_SESSION_ID automatically.")
    leaked = [n for n in _local_names() if n in agent.lower()]
    if leaked and source in ("explicit",) + tuple(f"env:{v}" for v in AGENT_NAME_ENV):
        raise ClaimError(
            f"public mode: the agent name {agent!r} contains this box's host or "
            f"user name, and claim records are world-readable. Pick another.")


def _is_shared_identity(agent: str, machine: str) -> bool:
    """True when `agent` names a BOX, not a session — the pre-SR-1140 identity.

    Such an identity cannot tell two agents on one machine apart, so anything
    that acts on "everything this identity holds" must stay conservative.
    """
    return bool(agent) and agent == machine


def _is_portable_identity(record: dict) -> bool:
    """True when `record`'s agent name proves ownership on ANY box (SR-1590).

    Only a name hashed from a session UUID qualifies (``SESSION_ANCHOR_ENV``):
    it is globally unique, so the hostname beside it is incidental — and a
    hostname can change under a live session (a rename, a re-image, a container
    restart). A ``pid`` anchor is unique only within one boot of one box, and a
    hand-picked ``--agent``/``$SILKROUTE_AGENT_ID`` name is unique only as far
    as whoever picked it looked; both stay gated on the machine.
    """
    agent = str(record.get("agent") or "")
    if not agent or _is_shared_identity(agent, str(record.get("machine") or "")):
        return False
    source = str(record.get("agent_source") or "")
    return source in {f"session:{var.lower()}" for var in SESSION_ANCHOR_ENV}


def _same_identity(record: dict | None, machine: str, agent: str) -> bool:
    """Does `record` (a claim payload or a breadcrumb) belong to us?

    A session-anchored record is ours when its agent is, whatever box it names:
    gating on the machine first orphaned a live session's own claims when the
    hostname changed under it — ``release`` refused it and the auto-heartbeat
    let them expire (SR-1590).

    Any other record is ours only on the box it names: an exact match, or the
    backwards-compatible case — a record whose agent IS its machine predates
    SR-1140 (or was written where no session anchor existed). It names this box
    and nothing finer, so refusing it would strand every claim taken before
    that change — an existing claim must keep working and must not be
    spuriously judged someone else's.
    """
    if not record:
        return False
    if record.get("agent") == agent and _is_portable_identity(record):
        return True
    if record.get("machine") != machine:
        return False
    if record.get("agent") == agent:
        return True
    return _is_shared_identity(
        str(record.get("agent") or ""), str(record.get("machine") or "")
    )


def _rehome(payload: dict, machine: str, agent: str) -> None:
    """Move OUR session-anchored record onto the box we are running on now.

    `_same_identity` already recognises it across a hostname change (SR-1590);
    this keeps the ledger honest afterwards, so ``status`` stops naming a box
    that no longer exists and the reaper's "claimed on THIS machine" test — the
    one that lets it prove an empty branch is safe to delete — sees the truth.
    """
    if (payload.get("agent") == agent and payload.get("machine") != machine
            and _is_portable_identity(payload)):
        payload["machine"] = machine


def _slugify(title: str, limit: int = 40) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    if len(slug) <= limit:
        return slug or "work"
    # Cut on a word boundary so the branch name stays readable.
    return slug[:limit].rsplit("-", 1)[0] or slug[:limit]


# --- repo state -------------------------------------------------------------


def _remote_branches() -> dict[str, str]:
    """{branch: sha} for every branch on origin. One network call."""
    proc = subprocess.run(
        ["git", "ls-remote", "--heads", "origin"],
        capture_output=True, text=True, cwd=_repo_root(),
    )
    if proc.returncode != 0:
        raise ClaimError(f"git ls-remote failed:\n{proc.stderr.strip()}")
    out = {}
    for line in proc.stdout.splitlines():
        sha, _, ref = line.partition("\t")
        if ref.startswith("refs/heads/"):
            out[ref[len("refs/heads/"):]] = sha
    return out


# --- THE LOCK: one test-and-set for ordinary claims AND adoptions (SR-1141) ----
#
# The protocol's original lock was the WORK BRANCH: `POST /git/refs` for
# `refs/heads/<type>/<issue>-<slug>` returns 422 when the ref already exists,
# so exactly one agent wins. That is a genuine test-and-set — but only for a
# branch that does not exist yet.
#
# `--adopt` is the opposite case BY DEFINITION. It exists for a branch whose
# ref is already there: one predating the protocol, or one the reaper handed
# off. There is no create-or-fail step in it, so nothing serialised two agents
# adopting the same branch at the same moment. Both wrote a claim comment
# (last-write-wins), both took the label, both believed they held it — the same
# class of failure as the duplications behind SR-1131, through a different door.
# SR-1139 then made that door WIDER on purpose: the reaper keeps a ref whenever
# it cannot prove nothing would be lost, and every kept ref is an adopt
# candidate.
#
# So the lock moves off the work branch and onto a ref in a namespace of its
# own, `refs/silkroute-claims/<issue>`. Creating THAT is a create-or-fail
# whether or not the branch exists, which gives ordinary claims and adoptions
# ONE primitive with one guarantee instead of two paths with two. The branch
# ref is still created for an ordinary claim — it is the branch, after all —
# and its 422 is still honoured, because an agent running a pre-SR-1141 checkout
# races there and nowhere else.
#
# The ref points at a BLOB carrying the holder record, so the lock says WHO
# holds it. Measured against the live API before shipping: GitHub accepts a ref
# to a blob outside `refs/heads`/`refs/tags`, re-creating it is a 422, and
# `git ls-remote --heads` does not list it — so the namespace is invisible to
# every normal fetch, branch listing and PR flow. Naming the holder is only
# meaningful now that identities are per-session rather than per-box (SR-1140);
# before that every lock on this machine would have read `linux-box`.
#
# Two properties keep it from becoming a new way to get stuck:
#
#   * re-entrancy — a lock whose record is OURS is re-acquired, not refused.
#     The new ref must never lock an agent out of its own live claim, and there
#     are live claims that predate it.
#   * expiry — a process killed between taking the lock and writing the claim
#     comment would otherwise leave an issue unclaimable forever. The reaper
#     breaks such an orphan once it is past its TTL (`_reap_orphan_lock`), and
#     `reap --issue N --break-lock` is the human escape hatch.
#
# The claim COMMENT remains the liveness record and the authority on "is this
# held": this ref is the serialisation primitive for the moment of acquisition,
# not a second source of truth.

LOCK_REF_PREFIX = "refs/silkroute-claims"
LOCK_SCHEMA_VERSION = 1


def _lock_ref(issue: int) -> str:
    return f"{LOCK_REF_PREFIX}/{issue}"


def _lock_api_path(issue: int, *, single: bool) -> str:
    """`git/ref/<x>` reads exactly one ref; `git/refs/<x>` creates or deletes."""
    tail = _lock_ref(issue)[len("refs/"):]
    return f"repos/{_nwo()}/git/{'ref' if single else 'refs'}/{tail}"


def _lock_record(ns, machine: str, agent: str, branch: str, mode: str) -> dict:
    """What the lock ref will say about its holder."""
    _, source, _anchor = _resolve_agent(getattr(ns, "agent", None), machine)
    return {
        "v": LOCK_SCHEMA_VERSION,
        "issue": ns.issue,
        "branch": branch,
        "machine": machine,
        "agent": agent,
        "agent_source": source,
        **_local_fields(),
        "mode": mode,
        "taken_at": _iso(_server_now()),
        "ttl_minutes": int(getattr(ns, "ttl", None) or DEFAULT_TTL_MIN),
    }


def _read_lock(issue: int) -> tuple[bool, dict]:
    """``(exists, holder)``. ``holder`` is ``{}`` when the ref is unreadable.

    An unreadable lock is still a HELD lock — "we cannot say who" must never
    decay into "nobody".
    """
    ref = _gh_json(
        ["api", _lock_api_path(issue, single=True),
         "--jq", "{sha: .object.sha, type: .object.type}"],
        check=False,
    )
    if not ref or not ref.get("sha"):
        return False, {}
    if ref.get("type") != "blob":
        return True, {}
    blob = _gh_json(["api", f"repos/{_nwo()}/git/blobs/{ref['sha']}"], check=False)
    try:
        record = json.loads(base64.b64decode(blob["content"]).decode("utf-8"))
    except Exception:
        return True, {}
    return True, record if isinstance(record, dict) else {}


def _take_lock(issue: int, record: dict) -> tuple[bool, dict]:
    """Create the lock ref. ``(won, holder)`` — the holder either way.

    THE test-and-set. ``POST /git/refs`` is the only GitHub call that fails on
    contention; assignment, labels and comments are all last-write-wins and
    cannot arbitrate a race.
    """
    body = json.dumps(_publishable(record), sort_keys=True, indent=2) + "\n"
    blob = _gh_json(
        ["api", f"repos/{_nwo()}/git/blobs",
         "-f", f"content={body}", "-f", "encoding=utf-8", "--jq", "{sha: .sha}"],
        check=False,
    )
    if not blob or not blob.get("sha"):
        raise ClaimError(f"could not write the claim-lock payload for #{issue}")
    proc = _gh(
        ["api", f"repos/{_nwo()}/git/refs",
         "-f", f"ref={_lock_ref(issue)}", "-f", f"sha={blob['sha']}"],
        check=False,
    )
    if proc.returncode == 0:
        return True, record
    if "already exists" in (proc.stderr + proc.stdout):
        return False, _read_lock(issue)[1]
    raise ClaimError(
        f"could not take the claim lock for #{issue}:\n{proc.stderr.strip()}"
    )


def _acquire_lock(issue: int, record: dict, machine: str,
                  agent: str) -> tuple[bool, dict]:
    """``_take_lock``, but our OWN lock counts as won.

    Re-entrant on purpose. An agent retrying a claim, or resuming an adoption
    that died after the ref went up, must not be refused by its own lock.
    """
    won, holder = _take_lock(issue, record)
    if won or _same_identity(holder, machine, agent):
        return True, holder
    return False, holder


def _drop_lock(issue: int) -> None:
    _gh(["api", "-X", "DELETE", _lock_api_path(issue, single=False)], check=False)


def _describe_lock(holder: dict) -> str:
    if not holder:
        return "another agent (the lock ref carries no readable holder record)"
    bits = []
    if holder.get("taken_at"):
        bits.append(f"taken {holder['taken_at']}")
    if holder.get("mode"):
        bits.append(f"via {holder['mode']}")
    if holder.get("worktree"):
        bits.append(f"in {holder['worktree']}")
    who = f"{holder.get('machine')}/{holder.get('agent')}"
    return f"{who} ({', '.join(bits)})" if bits else who


def _report_lock_lost(issue: int, holder: dict, branch: str | None) -> None:
    what = f" for {branch}" if branch else ""
    print(
        f"#{issue}: the claim lock {_lock_ref(issue)} is held by "
        f"{_describe_lock(holder)}.\n"
        f"  Another agent won the race{what}. Pick a different issue.\n"
        f"  If that agent is genuinely dead, an expired lock is broken by the "
        f"reaper on the next claim; force it with\n"
        f"    python .github/claim.py reap --issue {issue} --break-lock",
        file=sys.stderr,
    )


# --- local holders: the work only THIS box can see ---------------------------
#
# SR-1131/SR-920. The reaper's "never destroys work" guarantee asks the *server*
# "does this branch have commits?" (`_ahead_by`). An agent that is heads-down
# with hours of uncommitted work has pushed nothing, so the server says 0 and
# the reaper deletes the ref. On SR-920 that ate the only copy of six finished
# files, which existed solely as uncommitted changes in a local worktree.
#
# `git worktree list` is the only thing that can see that holder, and only from
# the box the holder is on. So: this box checks; and when the claim came from
# another box, the reaper refuses to delete a ref it cannot prove is workless.


def _git(args: list[str], cwd: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], capture_output=True, text=True, cwd=cwd)


def _worktrees() -> list[tuple[str, str | None, str | None]]:
    """[(path, branch, head_sha)] for every worktree registered on this box.

    Linked worktrees all share the main checkout's ``.git``, so one call from
    the repo root enumerates every scratch worktree on the machine.
    """
    proc = _git(["worktree", "list", "--porcelain"], _repo_root())
    if proc.returncode != 0:
        return []
    out: list[tuple[str, str | None, str | None]] = []
    path: str | None = None
    branch: str | None = None
    head: str | None = None
    prunable = False

    def flush() -> None:
        # A prunable worktree's directory is gone, so `git status` there fails
        # and would read as "unpushed work" forever. It holds nothing.
        if path is not None and not prunable:
            out.append((path, branch, head))

    for line in proc.stdout.splitlines():
        if line.startswith("worktree "):
            flush()
            path, branch, head, prunable = line[len("worktree "):], None, None, False
        elif line.startswith("branch refs/heads/"):
            branch = line[len("branch refs/heads/"):]
        elif line.startswith("HEAD "):
            head = line[len("HEAD "):]
        elif line.startswith("prunable"):
            prunable = True
    flush()
    return out


def _commits_only_here(path: str, branch: str, head: str | None,
                       remote_sha: str | None) -> list[str] | None:
    """One-line log of commits on `head` that exist NOWHERE on the server.

    ``None`` means "could not tell" — the caller then falls back to the crude
    sha comparison, which over-reports rather than under-reports.

    SR-1427: this used to ask ``head != origin/<branch>``, which is a different
    question. Somebody who merges or fast-forwards `main` into their local
    branch and does not push is legitimately "ahead of the remote branch" — by
    main's OWN commits — and got a LOCAL WORK AT RISK banner naming five
    already-merged shas. That refusal's advice is `--force`, and CLAUDE.md is
    explicit that `--force` on `--adopt` is the one deliberate override (it
    breaks the claim lock too), so a guard that false-positives on a routine
    state trains agents into exactly the habit the lock exists to prevent.

    The question that justifies refusing is "does this commit exist only in this
    worktree?", so exclude BOTH server-side refs. Note that is stricter than
    SR-1427's suggested ``origin/main..<branch>``: work that is pushed to
    ``origin/<branch>`` but not yet merged is on the server, cannot be lost, and
    is the normal state of every in-flight PR — flagging it would re-introduce
    the same false positive one branch over.
    """
    if not head:
        return None
    excludes = ["origin/main"]
    if branch:
        excludes.append(f"origin/{branch}")
    known = [r for r in excludes
             if _git(["rev-parse", "--verify", "--quiet", f"{r}^{{commit}}"],
                     path).returncode == 0]
    if not known:
        return None
    proc = _git(["log", "--oneline", "--no-decorate", "-n", "20",
                 head, "--not", *known], path)
    if proc.returncode != 0:
        return None
    out = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    # A local ref that is BEHIND everything still reads as 0 commits, which is
    # correct: nothing is at risk. The sha comparison stays as the fallback
    # only for the cases above where git could not answer.
    if not out and remote_sha and head != remote_sha:
        return []
    return out


#: Untracked paths a SUBMODULE may carry that are provisioning, not work
#: (SR-2038). ``.github/provision_krt.py`` symlinks ``.venv`` into
#: ``references/KiCadRoutingTools`` (KRT's own ``.venv/`` ignore is
#: directory-only, so a SYMLINK named ``.venv`` is untracked), sets a venv that
#: fails its probe aside as ``.venv.broken-<stamp>``, and copies in the rust
#: core. Every finished, fully-pushed worktree that ran it read as "1
#: uncommitted file" and blocked ``--adopt`` and the reaper, leaving ``--force``
#: as the only way past. Patterns are fnmatch-ed against the path RELATIVE TO
#: THE SUBMODULE. Keep in step with ``provision_krt.PROVISIONED_ARTIFACTS``
#: (a test asserts that).
SUBMODULE_PROVISIONING_ARTIFACTS = (
    ".venv",
    ".venv.broken-*",
    "rust_router/grid_router.so",
    ".silkrein-patches.json",
)


def _porcelain_v2(path: str) -> list[str] | None:
    """``git status --porcelain=v2 -z`` entries (type 2's origPath folded into
    its own entry), or None when git could not answer."""
    # .gitmodules says ``ignore = dirty`` for KRT, whose tree carries our patches
    # (#908). Work somebody left in there must still be seen before a tree is reaped.
    st = _git(["status", "--porcelain=v2", "-z", "--untracked-files=normal",
               "--ignore-submodules=none"], path)
    if st.returncode != 0:
        return None
    tokens = st.stdout.split("\0")
    out, i = [], 0
    while i < len(tokens):
        tok = tokens[i]
        i += 1
        if not tok:
            continue
        if tok.startswith("2 "):
            i += 1                       # skip origPath
        out.append(tok)
    return out


def _is_provisioning_artifact(rel: str) -> bool:
    rel = rel.rstrip("/")
    return any(fnmatch.fnmatchcase(rel, pat)
               for pat in SUBMODULE_PROVISIONING_ARTIFACTS)


def _patched_files(path: str) -> set[str]:
    """Files of a submodule that are exactly as SilkRein's patches left them, by the
    stamp ``krt_patches`` wrote (#908): provisioning, not work. A file edited on top
    of a patch no longer has the stamped hash, so it still counts."""
    try:
        with open(os.path.join(path, ".silkrein-patches.json"), encoding="utf-8") as fh:
            files = json.load(fh)["files"]
        out = set()
        for rel, digest in files.items():
            with open(os.path.join(path, rel), "rb") as fh:
                if hashlib.sha256(fh.read()).hexdigest() == digest:
                    out.add(rel)
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return set()
    return out


def _uncommitted_paths(path: str, *, in_submodule: bool = False) -> list[str] | None:
    """Every path under `path` that holds work git has not committed.

    SR-920 is why this exists: tracked edits, staged changes and untracked files
    (the six lost files were untracked) all count. The ONE exception (SR-2038) is
    a submodule whose only dirt is untracked provisioning artifacts
    (:data:`SUBMODULE_PROVISIONING_ARTIFACTS`): git reports such a submodule as
    modified (porcelain v2 sub-state ``S..U``), so it used to count as a file.
    Its untracked list is now inspected — recursively, so a nested submodule
    gets the same treatment — and it counts only for what is NOT on the
    allow-list. Changed tracked files inside it are listed the same way, except the
    ones that are just as our KRT patches left them (:func:`_patched_files`, #908).
    A submodule whose commit moved (``SC..``) or whose change is staged in the
    superproject still counts, whole. The allow-list applies only inside a submodule;
    the superproject's own untracked files are never filtered.

    None means git could not answer.
    """
    entries = _porcelain_v2(path)
    if entries is None:
        return None
    dirt: list[str] = []
    patched = _patched_files(path) if in_submodule else set()
    for e in entries:
        kind = e[:1]
        if kind == "?":
            rel = e[2:]
            if in_submodule and (rel in patched or _is_provisioning_artifact(rel)):
                continue
            dirt.append(rel)
        elif kind == "1":
            parts = e.split(" ", 8)
            xy, sub, rel = parts[1], parts[2], parts[8]
            if rel in patched and xy == ".M":
                continue
            if sub in {"S..U", "S.M.", "S.MU"} and xy == ".M":
                # Uncommitted content inside the submodule, its commit unmoved: look inside.
                inner = _uncommitted_paths(os.path.join(path, rel),
                                           in_submodule=True)
                if inner is None:        # could not tell -> count it, as before
                    dirt.append(rel)
                else:
                    dirt.extend(f"{rel}/{p}" for p in inner)
                continue
            dirt.append(rel)
        elif kind == "2":
            dirt.append(e.split(" ", 9)[-1])
        elif kind == "u":
            dirt.append(e.split(" ", 10)[-1])
        elif kind != "!":
            dirt.append(e)
    return dirt


def _local_holders(branch: str, remote_sha: str | None = None) -> list[dict]:
    """Worktrees on this box sitting on `branch`, and the work they are holding.

    "Work" is anything the server does not already have: uncommitted changes
    (tracked or untracked — SR-920's six files were untracked) or commits that
    exist in this worktree and on neither ``origin/main`` nor
    ``origin/<branch>`` (SR-1427 — see :func:`_commits_only_here`).
    """
    if not branch:
        return []
    holders = []
    for path, wt_branch, head in _worktrees():
        if wt_branch != branch:
            continue
        uncommitted = _uncommitted_paths(path)
        dirty = len(uncommitted) if uncommitted is not None else 0
        only_here = _commits_only_here(path, branch, head, remote_sha)
        if only_here is None:            # git could not answer -> crude check
            unpushed = bool(head and remote_sha and head != remote_sha)
            only_here = []
        else:
            unpushed = bool(only_here)
        holders.append({
            "path": path,
            "dirty": dirty,
            "unpushed": unpushed,
            "only_here": only_here,
            "head": head,
        })
    return holders


def _holders_with_work(holders: list[dict]) -> list[dict]:
    return [h for h in holders if h["dirty"] or h["unpushed"]]


def _describe_holders(holders: list[dict]) -> str:
    """One line per holder. SR-1427: NAME the commits — "[unpushed commits]" with
    no shas cost five manual `rev-parse`s to disprove, and the thing being
    disproved was the guard, not the worktree."""
    parts = []
    for h in holders:
        bits = []
        if h["dirty"]:
            bits.append(f"{h['dirty']} uncommitted file(s)")
        only = h.get("only_here") or []
        if only:
            shown = "; ".join(only[:3]) + ("; …" if len(only) > 3 else "")
            bits.append(f"{len(only)} commit(s) only here: {shown}")
        elif h["unpushed"]:
            bits.append("unpushed commits (could not list them)")
        parts.append(f"{h['path']} [{', '.join(bits) or 'clean'}]")
    return "; ".join(parts)


# --- breadcrumbs: what THIS agent believes it holds --------------------------
#
# The server-side claim comment is the shared truth, and another agent's reaper
# can delete it. A breadcrumb under the shared git dir cannot be deleted by any
# other machine, so it is what lets a later invocation notice "you think you
# hold SR-920 and you do not" — instead of the agent finding out from a merge
# conflict two hours later. It is also the list the auto-heartbeat walks.


def _breadcrumb_dir() -> str:
    proc = _git(["rev-parse", "--path-format=absolute", "--git-common-dir"],
                _repo_root())
    common = proc.stdout.strip() if proc.returncode == 0 else ""
    if not common:
        common = os.path.join(_repo_root(), ".git")
    if not os.path.isabs(common):
        common = os.path.join(_repo_root(), common)
    return os.path.join(common, "silkroute-claims")


def _breadcrumb_path(issue: int) -> str:
    return os.path.join(_breadcrumb_dir(), f"{issue}.json")


def _write_breadcrumb(issue: int, payload: dict) -> None:
    try:
        os.makedirs(_breadcrumb_dir(), exist_ok=True)
        record = dict(payload)
        record["worktree"] = os.getcwd()
        with open(_breadcrumb_path(issue), "w", encoding="utf-8") as fh:
            json.dump(record, fh, sort_keys=True)
    except OSError:
        pass  # a breadcrumb is a diagnostic; never let it fail a claim


def _read_breadcrumb(issue: int) -> dict | None:
    try:
        with open(_breadcrumb_path(issue), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return None


def _read_breadcrumbs() -> list[dict]:
    try:
        names = sorted(os.listdir(_breadcrumb_dir()))
    except OSError:
        return []
    out = []
    for name in names:
        if not name.endswith(".json"):
            continue
        crumb = _read_breadcrumb(int(name[:-len(".json")])) if name[:-5].isdigit() else None
        if crumb:
            out.append(crumb)
    return out


def _session_dir() -> str:
    return os.path.join(_breadcrumb_dir(), "sessions")


def _record_session(machine: str, agent: str, source: str,
                    anchor: tuple[str, str] | None) -> None:
    """Log this session's identity so a human reading `status` can resolve it.

    A LOOKUP TABLE, not the source of truth: `_agent_name_for` is a pure
    function of the anchor, so losing this file costs discoverability and
    nothing else. `_read_breadcrumbs` only reads `*.json` in the parent
    directory, so this subdirectory is invisible to it.
    """
    try:
        os.makedirs(_session_dir(), exist_ok=True)
        with open(os.path.join(_session_dir(), f"{agent}.json"), "w",
                  encoding="utf-8") as fh:
            json.dump({
                "agent": agent, "machine": machine, "source": source,
                "anchor_kind": anchor[0] if anchor else None,
                "anchor": anchor[1] if anchor else None,
                "worktree": os.getcwd(),
                "seen": _iso(datetime.now(timezone.utc)),
            }, fh, sort_keys=True)
    except OSError:
        pass  # diagnostic only; never let it fail a claim


def _drop_breadcrumb(issue: int) -> None:
    try:
        os.remove(_breadcrumb_path(issue))
    except OSError:
        pass


def _branch_for_issue(issue: int, branches: dict[str, str]) -> str | None:
    """Any branch whose name claims this issue, whatever its slug or type."""
    for name in sorted(branches):
        m = BRANCH_RE.match(name)
        if m and int(m.group(1)) == issue:
            return name
    return None


def _ahead_by(branch: str, base: str = "main") -> int:
    """Commits on `branch` not on `base`, via the compare API (no local fetch)."""
    data = _gh_json(
        ["api", f"repos/{_nwo()}/compare/{base}...{branch}", "--jq",
         "{ahead_by: .ahead_by}"],
        check=False,
    )
    if not data:
        # Unknown -> treat as "has work" so the reaper takes the safe branch.
        return -1
    return int(data.get("ahead_by", -1))


def _open_pr(branch: str) -> int | None:
    prs = _gh_json(
        ["pr", "list", "--head", branch, "--state", "open",
         "--json", "number,isCrossRepository"],
        check=False, default=[],
    ) or []
    # `--head` matches the bare branch name, so a fork's branch of the same name
    # matches too (#958). That PR is not this claim's work.
    return next((p["number"] for p in prs if not p.get("isCrossRepository")), None)


def _issue(issue: int) -> dict:
    data = _gh_json(
        ["issue", "view", str(issue), "--json", "number,title,labels,state,url"]
    )
    if not data:
        raise ClaimError(f"issue #{issue} not found")
    return data


# --- the claim record -------------------------------------------------------


def _find_claim_comment(issue: int) -> tuple[int, dict, datetime] | None:
    """(comment_id, payload, server_updated_at) for this issue's claim, if any."""
    comments = _gh_json(
        ["api", f"repos/{_nwo()}/issues/{issue}/comments", "--paginate"],
        check=False, default=[],
    ) or []
    for c in reversed(comments):  # newest wins if an old one was left behind
        body = c.get("body") or ""
        if CLAIM_MARKER not in body:
            continue
        if c.get("author_association") not in TRUSTED_ASSOCIATIONS:
            continue
        m = re.search(rf"```{FENCE_LANG}\s*\n(.*?)\n```", body, re.S)
        if not m:
            continue
        try:
            payload = json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
        return c["id"], payload, _parse_ts(c["updated_at"])
    return None


def _claim_body(payload: dict, url: str) -> str:
    ttl = payload["ttl_minutes"]
    # A hostname-shaped agent name cannot say WHICH agent on that box holds the
    # issue (SR-1140). Flag it rather than implying a precision it does not have.
    shared = (
        " — ⚠️ box-wide identity, not one agent"
        if _is_shared_identity(str(payload.get("agent")), str(payload.get("machine")))
        else ""
    )
    # Public mode (SR-3539): a path names the user and the box layout.
    worktree_row = ("" if _public_mode() else
                    f"| worktree | `{payload.get('worktree', '(unrecorded)')}` |\n")
    return (
        f"{CLAIM_MARKER}\n"
        f"🔒 **Claimed** by `{payload['machine']}` / `{payload['agent']}` — "
        f"branch [`{payload['branch']}`]({url})\n\n"
        f"| | |\n|---|---|\n"
        f"| machine | `{payload['machine']}` |\n"
        f"| agent | `{payload['agent']}`{shared} |\n"
        f"| identity from | `{payload.get('agent_source', 'hostname')}` |\n"
        f"{worktree_row}"
        f"| claimed | {payload['claimed_at']} |\n"
        f"| ttl | {ttl} min |\n"
        f"| heartbeats | {payload['beat']} |\n\n"
        f"Liveness is this comment's **last-edited** time, not commit activity "
        f"(a gate train commits nothing for hours). If it goes un-edited for "
        f"{ttl} min the claim expires and `claim.py reap` releases it — "
        f"keeping the branch if it has commits.\n\n"
        f"```{FENCE_LANG}\n{json.dumps(payload, sort_keys=True)}\n```"
    )


def _write_claim(issue: int, payload: dict, comment_id: int | None) -> int:
    branch_url = f"https://github.com/{_nwo()}/tree/{payload['branch']}"
    body = _claim_body(_publishable(payload), branch_url)
    if comment_id is None:
        data = _gh_json(
            ["api", f"repos/{_nwo()}/issues/{issue}/comments",
             "-f", f"body={body}"]
        )
        return data["id"]
    _gh(["api", "-X", "PATCH", f"repos/{_nwo()}/issues/comments/{comment_id}",
         "-f", f"body={body}"])
    return comment_id


def _label(issue: int, *, add: list[str] = (), remove: list[str] = ()) -> None:
    args = ["issue", "edit", str(issue)]
    for name in add:
        args += ["--add-label", name]
    for name in remove:
        args += ["--remove-label", name]
    if len(args) > 3:
        _gh(args, check=False)


# --- liveness: heartbeat as a side effect, and a LOUD loss ------------------


def _warn_claim_lost(issue: int, crumb: dict, held) -> bool:
    """Report a claim we hold locally but no longer hold on the server.

    Returns True when this is a loss worth shouting about — the caller turns
    that into ``LOST_EXIT``.

    THE SEVERITY FOLLOWS THE WORK, NOT THE BREADCRUMB (SR-1175). A breadcrumb is
    written by the process that CLAIMS and removed by the process that
    RELEASES; when those are different checkouts — the normal orchestration
    pattern here, a coordinator claiming a batch and one worker per issue
    releasing its own as it opens its PR — the release cannot see the claimer's
    breadcrumb and it is orphaned. Every later invocation from the claiming
    checkout then found a breadcrumb with no server record and shouted, while
    printing "Nothing local is at risk" one line down. An alarm that fires on
    the CORRECT sequence teaches the next agent to skim past the real one, and
    the real one is SR-920: six finished files, uncommitted, ref deleted.

    So the question is not "is the breadcrumb stale?" but "is work at risk?",
    which `_holders_with_work` already answers:

      * nothing at risk        -> reconcile: one line, forget the breadcrumb,
                                  exit 0. Whatever happened, nothing can be
                                  lost by it.
      * an open PR on the branch -> reconcile too, even with a dirty worktree.
                                  The reaper is documented never to touch such
                                  a branch, so a missing record there cannot be
                                  a reap; it is the release CLAUDE.md asks for
                                  when the PR goes up, and the branch and its
                                  work are on the server for anyone to see.
      * a worktree holding uncommitted or unpushed work -> the banner, LOUD,
                                  and exit 4. Unchanged, and the reason the
                                  banner exists.
    """
    branch = crumb.get("branch") or ""
    branches = _remote_branches()
    holders = _holders_with_work(_local_holders(branch, branches.get(branch)))
    on_server = bool(branch) and branch in branches

    # Only when nobody else has taken the record: an open PR says "released
    # after opening it", but somebody else's name on the claim says handoff or
    # theft, and that is worth the banner if work is at stake.
    pr = _open_pr(branch) if on_server and not held else None
    if pr is not None:
        print(f"note: claim on #{issue} is gone but PR #{pr} is open on {branch} "
              f"— released after opening the PR. Forgetting the breadcrumb.",
              file=sys.stderr)
        if holders:
            print(f"      (still uncommitted/unpushed here: "
                  f"{_describe_holders(holders)} — push it if it belongs in "
                  f"PR #{pr}.)", file=sys.stderr)
        _drop_breadcrumb(issue)
        return False

    if held:
        who = f"{held[1].get('machine')}/{held[1].get('agent')}"
        headline = f"#{issue} is now held by {who}"
        reconciled = (f"note: claim on #{issue} is now held by {who} — nothing "
                      f"local is at risk. Forgetting the breadcrumb.")
    elif not on_server:
        headline = f"#{issue}: the branch {branch} was DELETED on the server"
        reconciled = (f"note: claim on #{issue} is gone and "
                      f"{branch or '(no branch)'} no longer exists — released "
                      f"or merged elsewhere.")
    else:
        headline = f"#{issue}: your claim record is gone (reaped) — {branch} still exists"
        reconciled = (f"note: claim on #{issue} is gone but {branch} still "
                      f"exists and nothing local is at risk — released from "
                      f"another checkout, or reaped. Forgetting the breadcrumb.")

    if not holders:
        print(reconciled, file=sys.stderr)
        _drop_breadcrumb(issue)
        return False

    # From here there IS work on this box that the server does not have.
    lines = [
        "",
        "!!! CLAIM LOST " + "!" * 50,
        f"  {headline}",
        f"  You claimed it at {crumb.get('claimed_at')} (ttl "
        f"{crumb.get('ttl_minutes')} min) from {crumb.get('worktree')}.",
        f"  LOCAL WORK AT RISK: {_describe_holders(holders)}",
        ("  That work exists nowhere else. COMMIT AND PUSH IT before "
         "doing anything else."),
        f"  Recover with:  git push -u origin {branch}",
        f"  Then:          python .github/claim.py claim {issue} --adopt",
        "!" * 65,
        "",
    ]
    print("\n".join(lines), file=sys.stderr)
    return True


def _auto_heartbeat(ns) -> list[int]:
    """Prove liveness on EVERY subcommand, for every claim this agent holds.

    THE SR-1131 fix. Heartbeating used to be a separate manual command, so an
    agent concentrating for longer than its TTL — a bisect, an FR sweep, a gate
    train — silently lost its claim and the next `claim` call was handed its
    issue. Any invocation of this script is now proof that the agent is alive,
    and it refreshes everything the agent holds, not just the issue on the
    command line.

    Runs BEFORE `cmd_claim`'s opportunistic reap, so an agent picking up a
    second issue refreshes its first one instead of reaping itself.

    Scope (SR-1140). This used to be narrowed: `_agent_id` defaulted the agent
    name to the hostname, so every agent on a box shared ONE identity, and
    "refresh everything I hold" would have refreshed everything the BOX holds —
    making dead sessions' claims immortal. So SR-1139 refreshed an
    already-expired claim only on the reaper's local-work evidence.

    Now that the identity is per SESSION, that narrowing is gone for records
    that carry one: this agent's own claims are refreshed UNCONDITIONALLY,
    which is the behaviour SR-1131 actually wanted. Running this script at all is
    proof THIS agent is alive, and another agent's claims are not in the list
    to be revived by accident — its breadcrumbs sit in the same shared
    directory but fail the identity test.

    The old conservative rule survives for exactly one case: a record whose
    agent name is the HOSTNAME. It predates SR-1140 (or came from a box with no
    session anchor), so it names a machine and its holder is unknowable; it is
    refreshed within its TTL and past that only when a worktree is still
    holding unpushed work. Same rule, same evidence, as the reaper.
    """
    if getattr(ns, "no_auto_heartbeat", False) or os.environ.get(
        "SILKROUTE_CLAIM_NO_AUTO_HEARTBEAT"
    ):
        return []
    # The command is about to rewrite this issue's claim itself; a second PATCH
    # would just cost an API call.
    skip = getattr(ns, "issue", None) if ns.cmd in ("claim", "heartbeat", "release") else None
    machine, agent = _agent_id(getattr(ns, "agent", None))
    # True when WE are anonymous — running under the pre-SR-1140 box identity, so
    # even an exact match cannot prove the claim is this session's.
    anonymous = _is_shared_identity(agent, machine)
    lost: list[int] = []
    beaten: list[int] = []
    # Resolved at most once per run: this walks every claim the agent holds and
    # the naive version cost a `Date` fetch plus an ls-remote per breadcrumb.
    cache: dict[str, object] = {}

    def now() -> datetime:
        if "now" not in cache:
            cache["now"] = _server_now()
        return cache["now"]  # type: ignore[return-value]

    def branches() -> dict[str, str]:
        if "branches" not in cache:
            cache["branches"] = _remote_branches()
        return cache["branches"]  # type: ignore[return-value]
    for crumb in _read_breadcrumbs():
        try:
            issue = int(crumb.get("issue"))
        except (TypeError, ValueError):
            continue
        if issue == skip:
            continue
        if not _same_identity(crumb, machine, agent):
            continue
        held = _find_claim_comment(issue)
        if _same_identity(held[1] if held else None, machine, agent):
            comment_id, payload, beat_at = held
            # Ours by SESSION, not merely by box: refresh it, expired or not.
            mine = payload.get("agent") == agent and not anonymous
            if not mine:
                # A hostname-shaped record. Whose it is cannot be known, so
                # keep SR-1139's rule: past its TTL, revive it only on the
                # evidence the reaper uses — a worktree holding work the server
                # does not have. Otherwise a dead session's claim is immortal.
                ttl = int(payload.get("ttl_minutes", DEFAULT_TTL_MIN))
                expired = (now() - beat_at).total_seconds() / 60.0 > ttl
                branch = payload.get("branch") or ""
                if expired and not _holders_with_work(
                    _local_holders(branch, branches().get(branch))
                ):
                    continue
            payload["beat"] = int(payload.get("beat", 1)) + 1
            _rehome(payload, machine, agent)
            _write_claim(issue, payload, comment_id)
            beaten.append(issue)
            continue
        if _warn_claim_lost(issue, crumb, held):
            lost.append(issue)
    if beaten:
        print("auto-heartbeat: "
              + " ".join(f"#{i}" for i in beaten), file=sys.stderr)
    return lost


# --- commands ---------------------------------------------------------------


def _new_payload(ns, machine: str, agent: str, branch: str) -> dict:
    _, source, anchor = _resolve_agent(getattr(ns, "agent", None), machine)
    _record_session(machine, agent, source, anchor)
    return {
        "v": SCHEMA_VERSION,
        "issue": ns.issue,
        "branch": branch,
        "machine": machine,
        "agent": agent,
        # SR-1140: how the agent name was resolved, and from where. The audit
        # trail used to name a machine, so a human reading a claim could not
        # tell which of the box's agents to go and ask.
        "agent_source": source,
        **_local_fields(),
        "base": ns.base,
        "claimed_at": _iso(_server_now()),
        "ttl_minutes": ns.ttl,
        "beat": 1,
    }


def _cmd_adopt(ns, machine: str, agent: str, existing: str,
               branches: dict[str, str]) -> int:
    """Attach a claim record to a branch that already has none.

    Two ways to get here: one of the 100+ branches that predate this protocol,
    or a branch the reaper handed off. Without adoption the handoff case is a
    dead end — the branch blocks the claim and nothing can ever re-establish a
    record for it.

    Its own function because the lock (SR-1141) made the path long enough that it
    stopped being readable inline, and because it now has exactly the shape of
    `cmd_claim`'s ordinary tail: take the lock, then write the record.
    """
    # Adopting a branch some OTHER agent is still sitting on is how SR-1012's
    # parallel effort overwrote a live file. If a worktree on this box holds
    # work on that branch and it is not ours, refuse.
    ours = _same_identity(_read_breadcrumb(ns.issue), machine, agent)
    holders = _holders_with_work(
        _local_holders(existing, branches.get(existing)))
    if holders and not ours and not ns.force:
        print(
            f"REFUSING to adopt #{ns.issue}: a worktree on this box is "
            f"holding work that exists nowhere else on {existing}.\n"
            f"  {_describe_holders(holders)}\n"
            f"  Another agent is probably still working. Talk to it, or "
            f"push/park that work.\n"
            f"  If the worktree is simply finished with, `git worktree remove "
            f"<path>` FIRST: it is non-destructive (git itself refuses while "
            f"anything is uncommitted) and it clears this refusal without "
            f"touching the claim lock. `--force` here also BREAKS the "
            f"refs/silkroute-claims/{ns.issue} lock (SR-1141), so it is the last "
            f"resort, not the next step.",
            file=sys.stderr,
        )
        _emit(ns, {"ok": False, "branch": existing,
                   "reason": "local-work", "holders": holders})
        return 3
    # THE lock, and the whole of SR-1141. `--adopt` targets a branch that already
    # exists, so the branch ref cannot be the test-and-set; a ref in our own
    # namespace is one whether the branch is there or not. Without this both
    # adopters wrote a claim comment over each other and both believed they
    # held the issue.
    record = _lock_record(ns, machine, agent, existing, "adopt")
    won, holder = _acquire_lock(ns.issue, record, machine, agent)
    if not won and ns.force:
        # `--force` is this command's one deliberate override and it already
        # means "another agent may be on this branch; take it anyway". Rather
        # than add a second flag, it breaks the lock — then RETAKES it through
        # the same test-and-set, so two agents forcing at once still serialise
        # instead of both walking through. (A forcer can still break a lock
        # somebody took in the last millisecond; that is what an override is.
        # The plain path, which is what SR-1141 is about, cannot.)
        print(f"--force: breaking the claim lock held by "
              f"{_describe_lock(holder)}", file=sys.stderr)
        _drop_lock(ns.issue)
        won, holder = _acquire_lock(ns.issue, record, machine, agent)
    if not won:
        _report_lock_lost(ns.issue, holder, existing)
        _emit(ns, {"ok": False, "branch": existing, "reason": "raced",
                   "lock_holder": holder})
        return 3
    payload = _new_payload(ns, machine, agent, existing)
    _write_claim(ns.issue, payload, None)
    _write_breadcrumb(ns.issue, payload)
    _label(ns.issue, add=[LABEL_HELD], remove=[LABEL_STALE])
    _gh(["issue", "edit", str(ns.issue), "--add-assignee", "@me"], check=False)
    print(f"adopted existing branch for #{ns.issue} -> {existing} "
          f"(ttl {ns.ttl} min, as {machine}/{agent})")
    _emit(ns, {"ok": True, "branch": existing, "adopted": True})
    return 0


def cmd_claim(ns) -> int:
    machine, agent = _agent_id(ns.agent)
    _require_public_identity(ns.agent, machine)

    if not ns.no_reap:
        # Self-healing: clear anything that expired before competing for it.
        reaped = _reap(dry_run=False, only=ns.issue, quiet=True,
                       ignore_local=ns.ignore_local_holders)
        for r in reaped:
            print(f"reaped stale claim on #{r['issue']} ({r['action']})")

    branches = _remote_branches()
    existing = _branch_for_issue(ns.issue, branches)

    if existing:
        held = _find_claim_comment(ns.issue)
        if _same_identity(held[1] if held else None, machine, agent):
            # Same identity: an agent that restarted re-acquires its own claim
            # instead of deadlocking against itself.
            # `cmd_heartbeat` writes the breadcrumb itself, from the payload it
            # just wrote back. Re-writing `held[1]` here would undo the SR-1140
            # identity upgrade it may have applied to a pre-SR-1140 record.
            cmd_heartbeat(argparse.Namespace(issue=ns.issue, agent=ns.agent,
                                             force=True, ttl=None))
            # Backfill the SR-1141 lock for a claim taken before it existed (or
            # by an agent on an older checkout). BEST-EFFORT by construction:
            # this claim is already provably ours, so being unable to put a ref
            # over it must never lock us out of our own work.
            try:
                _take_lock(ns.issue,
                           _lock_record(ns, machine, agent, existing, "reacquire"))
            except ClaimError as exc:
                print(f"note: could not backfill the claim lock: {exc}",
                      file=sys.stderr)
            print(f"re-acquired own claim on #{ns.issue} -> {existing}")
            _emit(ns, {"ok": True, "branch": existing, "reacquired": True})
            return 0
        if held:
            p = held[1]
            age = int((_server_now() - held[2]).total_seconds() // 60)
            print(
                f"#{ns.issue} is HELD by {p['machine']}/{p['agent']} on {existing}\n"
                f"  last heartbeat {age} min ago (ttl {p['ttl_minutes']} min)",
                file=sys.stderr,
            )
        elif ns.adopt:
            return _cmd_adopt(
                ns, machine, agent, existing, branches)
        else:
            # A branch with no claim record. Report it rather than reaping:
            # with no TTL there is no basis to call it dead.
            print(
                f"#{ns.issue} already has branch {existing} (no claim record — "
                f"predates the protocol, or was handed off by the reaper).\n"
                f"  Inspect it, then `claim.py claim {ns.issue} --adopt` to take it over.",
                file=sys.stderr,
            )
        _emit(ns, {"ok": False, "branch": existing, "reason": "held"})
        return 3

    meta = _issue(ns.issue)
    labels = [x["name"] for x in meta.get("labels", [])]
    btype = ns.type or next(
        (LABEL_TYPE[x] for x in labels if x in LABEL_TYPE), "fix"
    )
    slug = ns.slug or _slugify(meta["title"])
    branch = f"{btype}/{ns.issue}-{slug}"

    # THE lock — the same primitive `--adopt` uses (SR-1141), so both paths have
    # one guarantee instead of two.
    won, holder = _acquire_lock(
        ns.issue, _lock_record(ns, machine, agent, branch, "claim"), machine, agent)
    if not won:
        _report_lock_lost(ns.issue, holder, branch)
        _emit(ns, {"ok": False, "branch": branch, "reason": "raced",
                   "lock_holder": holder})
        return 3

    base_sha = _gh_json(
        ["api", f"repos/{_nwo()}/git/ref/heads/{ns.base}", "--jq", "{sha: .object.sha}"]
    )["sha"]

    # Creating the branch. Its 422 is still honoured: an agent running a
    # pre-SR-1141 checkout never took our lock, so the branch ref is the only
    # place we meet it. Losing there means our lock is stale the instant we
    # see it, so drop it rather than leaving the issue locked by a loser.
    proc = _gh(
        ["api", f"repos/{_nwo()}/git/refs",
         "-f", f"ref=refs/heads/{branch}", "-f", f"sha={base_sha}"],
        check=False,
    )
    if proc.returncode != 0:
        _drop_lock(ns.issue)
        if "already exists" in (proc.stderr + proc.stdout):
            print(
                f"#{ns.issue} was claimed by another agent while we looked "
                f"({branch} now exists). Pick a different issue.",
                file=sys.stderr,
            )
            _emit(ns, {"ok": False, "branch": branch, "reason": "raced"})
            return 3
        raise ClaimError(f"could not create {branch}:\n{proc.stderr.strip()}")

    payload = _new_payload(ns, machine, agent, branch)
    _write_claim(ns.issue, payload, None)
    _write_breadcrumb(ns.issue, payload)
    _label(ns.issue, add=[LABEL_HELD], remove=[LABEL_STALE])
    _gh(["issue", "edit", str(ns.issue), "--add-assignee", "@me"], check=False)

    print(f"claimed #{ns.issue} -> {branch} (ttl {ns.ttl} min, as {machine}/{agent})")
    print(f"  git fetch origin {branch} && git switch {branch}")
    _emit(ns, {"ok": True, "branch": branch, "ttl_minutes": ns.ttl})
    return 0


def cmd_heartbeat(ns) -> int:
    machine, agent = _agent_id(ns.agent)
    _require_public_identity(ns.agent, machine)
    held = _find_claim_comment(ns.issue)
    crumb = _read_breadcrumb(ns.issue)
    if not held:
        if _same_identity(crumb, machine, agent):
            # We believed we held this. Somebody's reaper took it while we
            # worked — the exact SR-1131 failure. Say so loudly, and do not
            # return 0 or 1 where a caller might read it as "nothing to do".
            _warn_claim_lost(ns.issue, crumb, None)
            return LOST_EXIT
        print(f"no claim record on #{ns.issue}", file=sys.stderr)
        return 1
    comment_id, payload, _ = held
    if not _same_identity(payload, machine, agent):
        if _same_identity(crumb, machine, agent):
            _warn_claim_lost(ns.issue, crumb, held)
            if not ns.force:
                return LOST_EXIT
        if not ns.force:
            print(
                f"#{ns.issue} is held by {payload['machine']}/{payload['agent']}, "
                f"not {machine}/{agent} — refusing to heartbeat someone else's claim "
                f"(use --force if you really mean to).",
                file=sys.stderr,
            )
            return 3
    # Bump the counter so the body genuinely changes; an identical PATCH body is
    # not guaranteed to move `updated_at`, and `updated_at` IS the heartbeat.
    payload["beat"] = int(payload.get("beat", 1)) + 1
    _rehome(payload, machine, agent)
    # An explicit heartbeat is the deliberate act that UPGRADES a pre-SR-1140,
    # hostname-identity record to this session (SR-1140). The auto-heartbeat must
    # not do this — it cannot tell whose the record is — but a human or agent
    # typing `heartbeat <n>` is asserting exactly that.
    if _is_shared_identity(str(payload.get("agent")), str(payload.get("machine"))):
        _, source, anchor = _resolve_agent(ns.agent, machine)
        if not _is_shared_identity(agent, machine):
            payload["agent"] = agent
            payload["agent_source"] = source
            for key, val in _local_fields().items():
                payload.setdefault(key, val)
            payload["v"] = SCHEMA_VERSION
            _record_session(machine, agent, source, anchor)
    # `is not None`, not truthiness: `--ttl 0` is the legitimate way to expire a
    # claim on purpose (hand it back without waiting out the TTL).
    if getattr(ns, "ttl", None) is not None:
        payload["ttl_minutes"] = ns.ttl
    _write_claim(ns.issue, payload, comment_id)
    _write_breadcrumb(ns.issue, payload)
    print(f"heartbeat #{ns.issue} (beat {payload['beat']}, ttl {payload['ttl_minutes']} min)")
    return 0


def cmd_release(ns) -> int:
    machine, agent = _agent_id(ns.agent)
    held = _find_claim_comment(ns.issue)
    if held and not ns.force:
        payload = held[1]
        if not _same_identity(payload, machine, agent):
            print(
                f"#{ns.issue} is held by {payload['machine']}/{payload['agent']} — "
                f"use --force to release someone else's claim.",
                file=sys.stderr,
            )
            return 3

    branches = _remote_branches()
    branch = (held[1]["branch"] if held else None) or _branch_for_issue(ns.issue, branches)

    if branch and ns.delete_branch:
        if branch not in branches:
            pass
        elif (pr := _open_pr(branch)) is not None:
            print(f"not deleting {branch}: PR #{pr} is open on it")
        elif (ahead := _ahead_by(branch, ns.base)) != 0:
            print(f"not deleting {branch}: {ahead} commit(s) ahead of {ns.base}")
        else:
            _gh(["api", "-X", "DELETE", f"repos/{_nwo()}/git/refs/heads/{branch}"],
                check=False)
            print(f"deleted empty branch {branch}")

    if held:
        _gh(["api", "-X", "DELETE", f"repos/{_nwo()}/issues/comments/{held[0]}"],
            check=False)
    # The SR-1141 lock ref goes with the claim, or the issue stays unclaimable.
    # Only ever OUR lock, or one the identity gate at the top already
    # authorised us to release — a release with no claim record must not become
    # a way to steal somebody's in-flight acquisition.
    if held or ns.force:
        _drop_lock(ns.issue)
    else:
        exists, lock_holder = _read_lock(ns.issue)
        if exists and _same_identity(lock_holder, machine, agent):
            _drop_lock(ns.issue)
    _label(ns.issue, remove=[LABEL_HELD, LABEL_STALE])
    _drop_breadcrumb(ns.issue)
    print(f"released #{ns.issue}")
    return 0


def _reap_orphan_lock(issue: int, now: datetime, dry_run: bool,
                      force: bool = False) -> dict | None:
    """Break a SR-1141 lock ref that outlived the claim it was taken for.

    The lock goes up a beat BEFORE the claim comment, so a process killed in
    that window leaves a ref with nothing to expire it and the issue would be
    unclaimable forever. The reaper closes that hole the way it closes every
    other one — only when it can say the lock is dead:

      * there must be NO claim comment. While a claim is alive its heartbeat is
        on the comment and this ref is never consulted, so a live claim whose
        `taken_at` is hours old is in no danger here.
      * the lock must be past its own declared TTL.
      * a lock whose record cannot be read is LEFT ALONE. `--break-lock` is the
        deliberate escape hatch for that, and for an orphan a human wants gone
        before its TTL runs out.
    """
    exists, holder = _read_lock(issue)
    if not exists:
        return None
    ttl = int(holder.get("ttl_minutes") or DEFAULT_TTL_MIN)
    age = None
    if holder.get("taken_at"):
        try:
            age = (now - _parse_ts(str(holder["taken_at"]))).total_seconds() / 60.0
        except ValueError:
            age = None
    expired = age is not None and age > ttl
    if not (expired or force):
        return None
    if not dry_run:
        _drop_lock(issue)
    return {
        "issue": issue,
        "action": ("lock broken (orphan: no claim record)" if expired
                   else "lock broken (--break-lock)"),
        "branch": holder.get("branch") or "",
        "age_min": None if age is None else round(age),
        "lock_holder": holder,
    }


def _reap(*, dry_run: bool, only: int | None = None, quiet: bool = False,
          ignore_local: bool = False, break_lock: bool = False) -> list[dict]:
    """Release expired claims. Returns the actions taken (or that would be).

    The reaper deletes a ref only when it can PROVE there is nothing to lose.
    Proof needs two things the server alone cannot supply (SR-1131/SR-920):

      * no worktree on this box is sitting on the branch holding unpushed work
        — `_local_holders`; a holder is treated as proof of life, exactly like
        an open PR, and the claim is left completely untouched;
      * the claim was made on THIS machine, so that check was meaningful. A
        claim from another box is unprovable from here, so it degrades to the
        same handoff a branch-with-commits gets: the ref is KEPT and the next
        agent takes it deliberately with `claim --adopt`.

    `ignore_local=True` restores the old prove-nothing behaviour; it exists so
    a human can clear a genuinely abandoned worktree, and so the regression
    test can exercise the before/after in one run.
    """
    if only is not None:
        # Scoped reap goes straight at the issue and never consults the label
        # listing below. That matters: GitHub's issue-label index lags a label
        # write by a second or two, so a freshly-labelled issue can be missing
        # from `issue list --label`. The opportunistic reap inside `claim` uses
        # this path, so it is immune; an unscoped sweep just catches it next run.
        issues = [{"number": only}]
    else:
        issues = _gh_json(
            ["issue", "list", "--label", LABEL_HELD, "--state", "open",
             "--limit", "200", "--json", "number"],
            check=False, default=[],
        ) or []

    now = _server_now()
    branches = _remote_branches()
    this_machine, _ = _agent_id(None)
    actions: list[dict] = []

    for item in issues:
        num = item["number"]
        held = _find_claim_comment(num)
        if not held:
            # No claim record — but there may still be a SR-1141 LOCK ref: an
            # acquisition that died between taking the lock and writing the
            # comment, or a claim released by a checkout too old to drop it.
            act = _reap_orphan_lock(num, now, dry_run, force=break_lock)
            if act:
                actions.append(act)
            continue
        comment_id, payload, beat_at = held
        ttl = int(payload.get("ttl_minutes", DEFAULT_TTL_MIN))
        age_min = (now - beat_at).total_seconds() / 60.0
        if age_min <= ttl:
            continue  # alive

        branch = payload.get("branch") or _branch_for_issue(num, branches) or ""

        # An open PR is proof of life regardless of heartbeat: the agent
        # finished and its session ended, but the work is in review.
        pr = _open_pr(branch) if branch else None
        if pr is not None:
            actions.append({"issue": num, "action": f"kept (PR #{pr} open)",
                            "branch": branch, "age_min": round(age_min)})
            if not dry_run:
                _label(num, remove=[LABEL_HELD])
                _gh(["api", "-X", "DELETE",
                     f"repos/{_nwo()}/issues/comments/{comment_id}"], check=False)
                _drop_lock(num)
            continue

        if branch and branch not in branches:
            action = "released (branch already gone)"
            if not dry_run:
                _gh(["api", "-X", "DELETE",
                     f"repos/{_nwo()}/issues/comments/{comment_id}"], check=False)
                _drop_lock(num)
                _label(num, remove=[LABEL_HELD])
            actions.append({"issue": num, "action": action, "branch": branch,
                            "age_min": round(age_min)})
            continue

        # PROOF OF LIFE the server cannot see. A worktree on this box sitting
        # on the claim branch with uncommitted or unpushed work means the
        # holder is mid-flight and its TTL was simply too short. On SR-920 the
        # reaper asked the server, was told "0 commits", and deleted the ref
        # while six finished files existed only in such a worktree. Leave the
        # claim entirely alone — ref, comment and label.
        holders = [] if ignore_local else _holders_with_work(
            _local_holders(branch, branches.get(branch)))
        if holders:
            actions.append({
                "issue": num,
                "action": f"kept (local work: {_describe_holders(holders)})",
                "branch": branch, "age_min": round(age_min), "holders": holders,
            })
            continue

        ahead = _ahead_by(branch, payload.get("base", "main")) if branch else 0
        provable = ignore_local or payload.get("machine") == this_machine
        if ahead == 0 and provable:
            # Nothing to lose, and we could actually check: drop the ref and
            # hand the issue back.
            action = "released (branch empty, ref deleted)"
            if not dry_run:
                _gh(["api", "-X", "DELETE",
                     f"repos/{_nwo()}/git/refs/heads/{branch}"], check=False)
                _gh(["api", "-X", "DELETE",
                     f"repos/{_nwo()}/issues/comments/{comment_id}"], check=False)
                _drop_lock(num)
                _label(num, remove=[LABEL_HELD])
            actions.append({"issue": num, "action": action, "branch": branch,
                            "age_min": round(age_min)})
            continue

        # Everything else is a HANDOFF with the ref kept. Two ways in:
        #   * the branch has commits — deleting could destroy the only copy;
        #   * the branch is empty but the claim came from another machine, so
        #     "no local work" is a claim we cannot check from here.
        if ahead != 0:
            action = f"handoff ({ahead} commit(s) kept on {branch})"
            why = (
                f"`{branch}` has **{ahead} commit(s)** that are not on "
                f"`{payload.get('base', 'main')}`, so the branch was **kept** — "
                f"deleting it could have destroyed the only copy of that work."
            )
        else:
            action = f"handoff (ref kept, unverifiable from {this_machine})"
            why = (
                f"`{branch}` has no commits, but the claim was made on "
                f"`{payload.get('machine')}` and the reap ran on "
                f"`{this_machine}`, so **this machine cannot see whether a local "
                f"worktree over there is holding uncommitted work** — which is "
                f"exactly how SR-920 lost six finished files. The ref was "
                f"therefore **kept**."
            )
        if not dry_run:
            _gh(["api", "-X", "DELETE",
                 f"repos/{_nwo()}/issues/comments/{comment_id}"], check=False)
            # The handoff is exactly the population SR-1141 is about: the next
            # agent takes this branch with `--adopt`, which now means winning
            # the lock ref. Leaving the dead agent's lock up would make every
            # handed-off issue permanently unadoptable.
            _drop_lock(num)
            body = (
                f"⚠️ **Stale claim released.** `{payload.get('machine')}`/"
                f"`{payload.get('agent')}` stopped heartbeating "
                f"{round(age_min)} min ago (ttl {ttl} min).\n\n"
                f"{why}\n\n"
                f"Pick it up with `git fetch origin {branch}`, or delete the "
                f"branch by hand if it is worthless, then take it over "
                f"deliberately:\n\n"
                f"    python .github/claim.py claim {num} --adopt\n"
            )
            _gh(["api", f"repos/{_nwo()}/issues/{num}/comments",
                 "-f", f"body={body}"], check=False)
            _label(num, add=[LABEL_STALE], remove=[LABEL_HELD])

        actions.append({"issue": num, "action": action, "branch": branch,
                        "age_min": round(age_min)})

    if not quiet:
        for a in actions:
            prefix = "would reap" if dry_run else "reaped"
            age = a.get("age_min")
            stale = "age unknown" if age is None else f"stale {age} min"
            print(f"{prefix} #{a['issue']}: {a['action']} "
                  f"({stale}) [{a['branch']}]")
        if not actions:
            print("no stale claims")
    return actions


def cmd_reap(ns) -> int:
    actions = _reap(dry_run=ns.dry_run, only=ns.issue,
                    ignore_local=ns.ignore_local_holders,
                    break_lock=ns.break_lock)
    _emit(ns, {"actions": actions})
    return 0


def cmd_status(ns) -> int:
    issues = _gh_json(
        ["issue", "list", "--label", LABEL_HELD, "--state", "open",
         "--limit", "200", "--json", "number,title"],
        check=False, default=[],
    ) or []
    now = _server_now()
    rows = []
    for item in issues:
        held = _find_claim_comment(item["number"])
        if not held:
            rows.append({"issue": item["number"], "holder": "?",
                         "branch": "?", "age_min": None, "ttl": None,
                         "state": "labelled but no claim record"})
            continue
        _, payload, beat_at = held
        ttl = int(payload.get("ttl_minutes", DEFAULT_TTL_MIN))
        age = (now - beat_at).total_seconds() / 60.0
        rows.append({
            "issue": item["number"],
            "holder": f"{payload.get('machine')}/{payload.get('agent')}",
            "branch": payload.get("branch"),
            "age_min": round(age),
            "ttl": ttl,
            "state": "EXPIRED" if age > ttl else "alive",
        })

    if ns.json:
        print(json.dumps(rows, indent=2))
        return 0
    if not rows:
        print("no active claims")
        return 0
    width = max(len(r["holder"]) for r in rows)
    for r in rows:
        age = "?" if r["age_min"] is None else f"{r['age_min']}/{r['ttl']}m"
        print(f"#{r['issue']:<5} {r['holder']:<{width}}  {age:>10}  "
              f"{r['state']:<8} {r['branch']}")
    return 0


def cmd_whoami(ns) -> int:
    """Print this session's identity. Offline — no `gh`, no auto-heartbeat.

    The debugging surface for SR-1140: if two agents on one box show the same
    `agent`, the protocol cannot tell them apart and `status` will not either.
    """
    machine = _machine()
    agent, source, anchor = _resolve_agent(ns.agent, machine)
    shared = _is_shared_identity(agent, machine)
    info = {
        "machine": machine,
        "agent": agent,
        "source": source,
        "anchor_kind": anchor[0] if anchor else None,
        "anchor": anchor[1] if anchor else None,
        "shared_box_identity": shared,
        "public_mode": _public_mode(),
        "worktree": os.getcwd(),
    }
    if ns.json:
        print(json.dumps(info, indent=2))
        return 0
    print(f"machine : {machine}")
    print(f"agent   : {agent}")
    print(f"source  : {source}" + (f" ({anchor[0]}={anchor[1]})" if anchor else ""))
    print(f"worktree: {os.getcwd()}")
    if _public_mode():
        print("mode    : public (machine is an opaque box id; no worktree "
              "path is sent to GitHub)")
    if shared:
        print("\nWARNING: this is the BOX identity — nothing distinguishes this "
              "agent from\n         any other on the same machine (SR-1140). Export "
              "SILKROUTE_AGENT_ID\n         (or SILKROUTE_SESSION_ID) to give this "
              "session a name of its own.", file=sys.stderr)
    return 0


def _emit(ns, data: dict) -> None:
    if getattr(ns, "json", False):
        print(json.dumps(data))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="claim.py", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    def _common(sp):
        sp.add_argument(
            "--no-auto-heartbeat", action="store_true",
            help="do not refresh the claims this agent holds (also "
                 "$SILKROUTE_CLAIM_NO_AUTO_HEARTBEAT)",
        )
        return sp

    c = sub.add_parser("claim", help="atomically take an issue (exit 3 if held)")
    c.add_argument("issue", type=int)
    c.add_argument("--slug", help="branch slug (default: from the issue title)")
    c.add_argument("--type", choices=BRANCH_TYPES,
                   help="branch type (default: from the issue labels)")
    c.add_argument("--ttl", type=int, default=DEFAULT_TTL_MIN,
                   help=f"minutes before the claim expires (default {DEFAULT_TTL_MIN}; "
                        "use ~720 for a gate train)")
    c.add_argument("--agent", help="agent name (default: $SILKROUTE_AGENT or hostname)")
    c.add_argument("--base", default="main")
    c.add_argument("--no-reap", action="store_true",
                   help="skip the opportunistic reap of expired claims")
    c.add_argument("--adopt", action="store_true",
                   help="take over an existing branch that has no claim record "
                        "(a pre-protocol branch, or one the reaper handed off)")
    c.add_argument("--force", action="store_true",
                   help="with --adopt: take the branch even though a worktree "
                        "on this box is holding unpushed work on it")
    c.add_argument("--ignore-local-holders", action="store_true",
                   help="let the opportunistic reap delete a ref without "
                        "checking local worktrees (the pre-SR-1131 behaviour)")
    c.add_argument("--json", action="store_true")
    _common(c)
    c.set_defaults(func=cmd_claim)

    h = sub.add_parser("heartbeat", help="prove the holder is still alive")
    h.add_argument("issue", type=int)
    h.add_argument("--agent")
    h.add_argument("--ttl", type=int, help="also extend the TTL to this many minutes")
    h.add_argument("--force", action="store_true")
    _common(h)
    h.set_defaults(func=cmd_heartbeat)

    r = sub.add_parser("release", help="give the issue back")
    r.add_argument("issue", type=int)
    r.add_argument("--agent")
    r.add_argument("--base", default="main")
    r.add_argument("--delete-branch", action="store_true",
                   help="also delete the branch, but only if empty and PR-free")
    r.add_argument("--force", action="store_true")
    _common(r)
    r.set_defaults(func=cmd_release)

    p_reap = sub.add_parser("reap", help="release claims whose TTL expired")
    p_reap.add_argument("--issue", type=int, help="only this issue")
    p_reap.add_argument("--dry-run", action="store_true")
    p_reap.add_argument("--ignore-local-holders", action="store_true",
                        help="delete empty refs without checking local "
                             "worktrees for unpushed work (pre-SR-1131 behaviour)")
    p_reap.add_argument("--break-lock", action="store_true",
                        help="also delete a claim-lock ref (SR-1141) that has no "
                             "claim record, without waiting for its TTL — the "
                             "escape hatch for a lock nobody can read")
    p_reap.add_argument("--json", action="store_true")
    _common(p_reap)
    p_reap.set_defaults(func=cmd_reap)

    w = sub.add_parser("whoami", help="print this session's claim identity")
    w.add_argument("--agent")
    w.add_argument("--json", action="store_true")
    _common(w)
    # Offline by construction: no network, so nothing to heartbeat against.
    w.set_defaults(func=cmd_whoami, no_auto_heartbeat=True)

    s = sub.add_parser("status", help="list active claims")
    s.add_argument("--json", action="store_true")
    _common(s)
    s.set_defaults(func=cmd_status)

    ns = p.parse_args(argv)
    try:
        # Liveness first: every invocation of this script is proof the agent is
        # alive, and it must run BEFORE `claim`'s opportunistic reap so an agent
        # picking up a second issue cannot reap its own first one.
        lost = _auto_heartbeat(ns)
        rc = ns.func(ns)
        if lost and rc == 0:
            print(f"warning: exiting {LOST_EXIT} — claim(s) lost: "
                  f"{', '.join('#%d' % i for i in lost)}", file=sys.stderr)
            return LOST_EXIT
        return rc
    except ClaimError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
