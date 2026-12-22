"""Stop Freerouting at the pass a repeated score proved was its best (SR-2700).

Measured on the 100-ball BGA board (SR-2549, Freerouting 2.5.0, two runs with the
same log): pass 1 scored 742.72 with 21 unrouted; passes 2-18 never beat it —
from pass 8 the run is a four-pass cycle (742.72, 287.07, 274.83, 287.07) — and
Freerouting's own stagnation rule ("has not improved by more than 0.5 points in
the last 10 passes") stopped it after **18 passes, 552 s, with the pass-1
board** (21 unconnected). On the UFBGA-81 board two scores alternated for five
passes and the 600 s budget ran out first.

Freerouting's CLI has no in-run stop channel: the job timeout and the pass
limit are fixed at launch, and a kill writes no SES. So the stop is LEARNED:
when a run's pass log (:func:`fr_budget.passes_from_log`) shows its best score
followed by at least :data:`CYCLE_MIN_PASSES` passes that never beat it while
a score repeats, the pass that reached the best is remembered for that exact
job — the DSN's bytes, the jar version and the routing options — and the next
run of the same job is launched with ``max_passes`` = that pass. Freerouting is
deterministic single-threaded (the two bga100 runs above logged the same
scores pass for pass), so the capped run ends on the same board, early.

The memo is a JSON file (``$SILKROUTE_FR_PASS_CAPS``, default
``~/.cache/silkroute/fr_pass_caps.json``; ``0`` / ``off`` switches it off). An
explicit ``options["passes"]`` always wins, ``options["pass_cap"] = False``
skips the memo for one run, and a capped run whose last score is not the
remembered best forgets the entry (the job was not as deterministic as
assumed). What happened is ``stats["pass_cap"]`` on the result.

The memo is bounded (SR-2747): at most :data:`MAX_ENTRIES` jobs
(``$SILKROUTE_FR_PASS_CAPS_MAX`` overrides it), each stamped ``last_used``
(epoch seconds) when it is learned and every time a capped run reproduces it;
a write past the cap drops the least recently used. Every read-modify-write
holds an exclusive ``flock`` on a ``.lock`` sidecar, so concurrent sessions do
not lose each other's entries, and the file itself is replaced atomically from
a unique temp file. A corrupt file reads as empty, and malformed entries are
dropped; an entry from before SR-2747 (no ``last_used``) ages from its
``learned_at``.

**Comparisons pin it (SR-2971).** The memo is box-wide history: the first route
of a board runs uncapped and learns, every later route of the same DSN runs
capped, and a board that moved a part never matches its base's key. The
``.ses`` agrees, but the *time* left for the later stages (the cooperative KRT
finish, the per-net finish) and for a budget-bound run does not — rp2040_min
read 12 vs 5 unconnected on identical code (SR-2796). So anything that compares
two routes runs inside :func:`pinned` (``"off"``, or a private file) and
records :func:`state` beside its numbers; a single route keeps the memo.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any

from .fr_budget import passes_from_log

ENV = "SILKROUTE_FR_PASS_CAPS"
DEFAULT_PATH = Path.home() / ".cache" / "silkroute" / "fr_pass_caps.json"
MAX_ENV = "SILKROUTE_FR_PASS_CAPS_MAX"
#: Jobs remembered before the least recently used is evicted (SR-2747).
MAX_ENTRIES = 256
#: Freerouting 2.5's own stagnation tolerance: a pass within this of the best
#: did not improve the board.
CYCLE_SCORE_TOL = 0.5
#: Non-improving passes after the best, with a score repeating among them,
#: before the run counts as cycling.
CYCLE_MIN_PASSES = 3
#: The oldest jar the memo is used with — the pass dialect that carries a
#: score, and the jars measured to end on their best board.
MIN_VERSION = (2, 4)
#: Options that set the budget, not the route: they do not split the memo.
_HEADER = re.compile(rb'\A\s*\(pcb\s+(?:"[^"]*"|\S+)')
_BUDGET_KEYS = frozenset({"job_timeout_s", "self_stop", "fatal_grace_s", "pass_cap",
                          "per_net_finish", "neck_repair", "cycle_stop",
                          "optimizer_timeout_s"})


def cycle_cap(passes: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The pass to stop at, from a run's parsed passes, or ``None`` when the
    run shows no repeated-score cycle after its best."""
    scored = [p for p in passes if p.get("score") is not None]
    if not scored:
        return None
    best = max(scored, key=lambda p: p["score"])        # max() keeps the first
    after = [p for p in scored if p["pass"] > best["pass"]]
    if len(after) < CYCLE_MIN_PASSES:
        return None
    seen = [round(p["score"], 2) for p in after]
    if len(set(seen)) == len(seen) and round(best["score"], 2) not in seen:
        return None                                   # still moving, not cycling
    return {"cap": best["pass"], "best_score": best["score"],
            "best_unrouted": best.get("unrouted"), "passes_seen": len(scored),
            "after_best": len(after),
            "wasted_s": round(sum(p["seconds"] for p in after), 1)}


def _memo_path() -> Path | None:
    raw = os.environ.get(ENV)
    if raw is None:
        return DEFAULT_PATH
    if raw.strip().lower() in ("", "0", "off", "false", "no"):
        return None
    return Path(raw)


def state() -> str:
    """The memo a route started now would use — ``"off"`` or its file. What a
    comparison records next to the numbers it compares (SR-2971)."""
    path = _memo_path()
    return "off" if path is None else str(path)


@contextlib.contextmanager
def pinned(value: str | os.PathLike = "off"):
    """Route reproducibly (SR-2971): inside the block ``$SILKROUTE_FR_PASS_CAPS``
    is ``value`` — ``"off"``, or a private memo file — whatever the caller's
    environment said; it is restored on exit. Yields :func:`state`."""
    before = os.environ.get(ENV)
    os.environ[ENV] = str(value)
    try:
        yield state()
    finally:
        if before is None:
            os.environ.pop(ENV, None)
        else:
            os.environ[ENV] = before


def job_key(dsn_path: Path, version: str, options: dict) -> str:
    """Everything that decides the route: the DSN's bytes, the jar, the
    routing options (budget knobs excluded)."""
    # The DSN's header names the file it was exported to — a fresh temp dir
    # per run — so it is dropped, or no key ever repeats (PR SR-2749 measured
    # two runs of one board learning under two keys).
    h = hashlib.sha256(_HEADER.sub(b"(pcb", Path(dsn_path).read_bytes(), count=1))
    h.update(str(version).encode())
    routing = {k: v for k, v in (options or {}).items() if k not in _BUDGET_KEYS}
    h.update(json.dumps(routing, sort_keys=True, default=str).encode())
    return h.hexdigest()


def _max_entries() -> int:
    try:
        return max(1, int(os.environ.get(MAX_ENV, MAX_ENTRIES)))
    except ValueError:
        return MAX_ENTRIES


def _valid(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    try:
        int(entry["cap"])
        float(entry["best_score"])
    except (KeyError, TypeError, ValueError):
        return False
    return True


def _last_used(entry: dict) -> float:
    """When the entry last earned its place; a pre-SR-2747 entry ages from
    ``learned_at``, and one with neither goes first."""
    try:
        return float(entry["last_used"])
    except (KeyError, TypeError, ValueError):
        pass
    try:
        # learned_at was written with local time.strftime
        return time.mktime(time.strptime(entry["learned_at"], "%Y-%m-%dT%H:%M:%S"))
    except (KeyError, TypeError, ValueError, OverflowError):
        return 0.0


def _load(path: Path) -> dict:
    """The memo, keeping only well-formed entries; ``{}`` for a missing,
    unreadable or corrupt file."""
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {k: v for k, v in raw.items() if isinstance(k, str) and _valid(v)}


def _evict(memo: dict, limit: int) -> dict:
    """Keep the ``limit`` most recently used entries."""
    if len(memo) <= limit:
        return memo
    keep = sorted(memo, key=lambda k: _last_used(memo[k]), reverse=True)[:limit]
    return {k: memo[k] for k in keep}


def _store(path: Path, memo: dict) -> None:
    """Atomic replace from a temp file unique to this writer."""
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(json.dumps(memo, indent=1, sort_keys=True))
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


@contextlib.contextmanager
def _locked(path: Path):
    """Exclusive lock on ``<memo>.lock`` for one read-modify-write; a no-op
    where ``fcntl`` is missing (the replace itself stays atomic)."""
    try:
        import fcntl
    except ImportError:                           # Windows
        yield
        return
    with open(path.with_name(path.name + ".lock"), "a") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _update(path: Path, key: str, entry: dict | None) -> None:
    """Set (``entry``) or forget (``None``) one job under the lock, then evict
    down to the cap. Never raises: it is a memo, not a result."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with _locked(path):
            memo = _load(path)
            if entry is None:
                if memo.pop(key, None) is None:
                    return
            else:
                memo[key] = entry
            _store(path, _evict(memo, _max_entries()))
    except OSError:
        pass


class PassCap:
    """One run's view of the memo: :meth:`options` before the launch,
    :meth:`settle` after it."""

    def __init__(self, dsn_path: Path, version: str, version_tuple: tuple, options: dict):
        self.path = _memo_path()
        self.key = None
        self.applied: dict | None = None
        if (self.path is None or options.get("pass_cap") is False
                or options.get("passes") is not None
                or tuple(version_tuple[:2]) < MIN_VERSION):
            return
        try:
            self.key = job_key(dsn_path, version, options)
        except OSError:
            return
        self.applied = _load(self.path).get(self.key)

    def options(self, options: dict) -> dict:
        if self.applied is None:
            return options
        return {**options, "passes": int(self.applied["cap"])}

    def settle(self, log: str) -> dict | None:
        """Learn from (or check) the run's log; the ``stats["pass_cap"]``
        record, ``None`` when the memo had nothing to do with this run."""
        if self.key is None:
            return None
        passes = passes_from_log(log)
        if self.applied is not None:
            last = next((p for p in reversed(passes) if p.get("score") is not None), None)
            same = last is not None and abs(last["score"] - self.applied["best_score"]) \
                <= CYCLE_SCORE_TOL
            _update(self.path, self.key,
                    {**self.applied, "last_used": time.time()} if same else None)
            return {"applied": int(self.applied["cap"]), "learned_from": self.applied,
                    "reproduced": same,
                    **({} if same else {"forgotten": "the capped run did not end on "
                                                     "the remembered best score"})}
        found = cycle_cap(passes)
        if found is None:
            return None
        _update(self.path, self.key, {**found, "learned_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                      "last_used": time.time()})
        return {"applied": None, "learned": found}
