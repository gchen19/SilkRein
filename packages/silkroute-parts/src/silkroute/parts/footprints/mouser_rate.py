"""Mouser call ceilings, shared by every backend that uses the same API key (#255).

The Mouser Search API terms (§6) bind the *key* to a number of calls per minute
and per day. Every MCP tool builds its own ``MouserBackend``, so a window kept
on the instance started empty on each call and neither ceiling ever held. Here
the call times live in one :class:`_CallWindow` per key:

* **in this process**, for every backend and every thread;
* **across processes and restarts**, through a small state file — a server
  restart does not hand the key a fresh daily quota, and two servers on one
  key count each other's calls.

The state file is ``<hash>.json`` under ``$XDG_CACHE_HOME`` (else ``~/.cache``)
``/kicad_mcp/mouser_rate/``; ``$SILKROUTE_MOUSER_RATE_STATE`` names another
directory, or ``off`` for no file. It holds call *times* only: no Mouser
content (§4), and the key appears solely as a PBKDF2 digest (§2). A file that
cannot be read, locked or written never blocks a call: the window falls back
to this process's memory.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

try:
    import fcntl
except ImportError:              # Windows: no cross-process lock, see _file_lock
    fcntl = None  # type: ignore[assignment]

# Mouser API ToS default rate limits (https://www.mouser.com/apiterms/ §6).
# §6 ties the real ceiling to "the number of calls assigned to you" — these are
# the documented defaults and are overridable per-instance (see MouserBackend).
MAX_CALLS_PER_MINUTE = 30
MAX_CALLS_PER_DAY = 1000

STATE_ENV = "SILKROUTE_MOUSER_RATE_STATE"

_MINUTE = 60.0
_DAY = 86400.0
#: Shortest wait handed out, so a rounding residue cannot spin.
_MIN_WAIT = 0.001

# Wall clock, not monotonic: the state file is read by other processes.
_now: Callable[[], float] = time.time
_sleep: Callable[[float], None] = time.sleep


class MouserRateLimitError(RuntimeError):
    """Raised when the per-day Mouser call ceiling is reached (can't be slept
    out within a request)."""


class _CallWindow:
    """The call times of one key over the last day. Thread-safe; with a
    ``path``, also shared with other processes."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._calls: list[float] = []

    def take(self, now: float, per_minute: int, per_day: int) -> float:
        """Take a slot at ``now`` and return 0, or return the seconds to wait
        before asking again (no slot taken). Raises
        :class:`MouserRateLimitError` when the day is full."""
        with self._lock, self._file_lock():
            before = self._load()
            # A time ahead of the clock (it was set back) counts as "now", or
            # it would hold its slot for longer than the window.
            self._calls = calls = sorted(min(t, now) for t in before if now - t < _DAY)
            if len(calls) >= per_day:
                wait = int(_DAY - (now - calls[-per_day]))
                msg = f"Mouser daily limit of {per_day} calls reached; resets in ~{wait} s"
                raise MouserRateLimitError(msg)
            recent = [t for t in calls if now - t < _MINUTE]
            full = len(recent) >= per_minute
            if not full:
                calls.append(now)
            if calls != before:
                self._store()
            return max(_MINUTE - (now - recent[-per_minute]), _MIN_WAIT) if full else 0.0

    # -- the state file ------------------------------------------------------

    @contextlib.contextmanager
    def _file_lock(self) -> Iterator[None]:
        """Exclusive across processes while the file is read and rewritten.
        Where the platform has no ``fcntl`` the file still carries the count
        over a restart, but two processes racing can lose a call."""
        handle = None
        if self.path is not None and fcntl is not None:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                handle = self.path.with_suffix(".lock").open("w")
                fcntl.flock(handle, fcntl.LOCK_EX)
            except OSError:
                self.path = None
        try:
            yield
        finally:
            if handle is not None:
                handle.close()               # releases the lock

    def _load(self) -> list[float]:
        """The file's call times; this process's own when there is no readable
        file (deleted, corrupt, or persistence off)."""
        if self.path is None:
            return self._calls
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))["calls"]
            calls = [float(t) for t in raw]
        except (OSError, ValueError, TypeError, KeyError):
            return self._calls
        return calls if all(map(math.isfinite, calls)) else self._calls

    def _store(self) -> None:
        if self.path is None:
            return
        tmp = self.path.with_suffix(f".{os.getpid()}.tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps({"calls": self._calls}), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            self.path = None                 # memory from here on


class _RateLimiter:
    """Sliding-window limiter enforcing the Mouser ToS call ceilings.

    Two windows over one list of call times: 60 s capped at ``per_minute`` and
    86400 s capped at ``per_day``. :meth:`acquire` sleeps while the *minute* is
    full (a bounded wait) and raises :class:`MouserRateLimitError` when the
    *day* is (sleeping out hours inside a request is never the right behavior).

    ``window`` is where the call times live: private to this limiter by
    default, or the key's shared one (:func:`shared_window`). ``time_fn`` /
    ``sleep_fn`` are injectable so tests can drive the clock without sleeping.
    """

    def __init__(
        self,
        *,
        per_minute: int = MAX_CALLS_PER_MINUTE,
        per_day: int = MAX_CALLS_PER_DAY,
        time_fn: Callable[[], float] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        window: _CallWindow | None = None,
    ) -> None:
        self._per_minute = per_minute
        self._per_day = per_day
        self._time = time_fn or _now
        self._sleep = sleep_fn or _sleep
        self._window = window or _CallWindow()

    def acquire(self) -> float:
        """Block until a call slot is free, or raise on the daily ceiling.
        Returns the seconds it waited."""
        waited = 0.0
        # Another thread can take the slot this one slept for: ask again.
        while wait := self._window.take(self._time(), self._per_minute, self._per_day):
            self._sleep(wait)
            waited += wait
        return waited


_WINDOWS: dict[str, _CallWindow] = {}
_WINDOWS_LOCK = threading.Lock()


def _state_dir() -> Path | None:
    raw = os.environ.get(STATE_ENV)
    if raw is not None:
        if raw.strip().lower() in ("", "0", "off", "false", "no"):
            return None
        return Path(raw).expanduser()
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "kicad_mcp" / "mouser_rate"


def _file_id(api_key: str) -> str:
    """The state file's name for a key: the same in every process, and slow to
    test a guessed key against. Costs about 0.1 s, once per key and process."""
    return hashlib.pbkdf2_hmac("sha256", api_key.encode(), b"silkroute mouser rate window",
                               200_000, dklen=16).hex()


def shared_window(api_key: str | None) -> _CallWindow:
    """The one window of ``api_key``. Without a key nothing can be called, so
    the window is a private, empty one."""
    if not api_key:
        return _CallWindow()
    with _WINDOWS_LOCK:
        window = _WINDOWS.get(api_key)
        if window is None:
            root = _state_dir()
            window = _CallWindow(root / f"{_file_id(api_key)}.json" if root else None)
            _WINDOWS[api_key] = window
        return window
