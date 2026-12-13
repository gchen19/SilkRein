"""In-flight tool-call token: cancellation hooks + a progress source (SR-2191).

The MCP boundary wrapper (:mod:`.mcp_app`) opens one :class:`Token` per tool
call and sets it in a :class:`contextvars.ContextVar` *before* offloading the
body to a worker thread. anyio copies the context into that thread, so the
body reads the same token back with :func:`current`. Two things flow through
it:

* **cancellation** — the wrapper fires :meth:`Token.cancel` when the client
  cancels the request (``notifications/cancelled``). A body that can stop a
  long external computation says how with :meth:`Token.on_cancel`; the
  openEMS engine, for one, stops on an ``ABORT`` file in its working
  directory (:mod:`.openems.solve_lock`). A body without a hook runs on as
  before — the token only adds a way to be told.
* **progress** — the wrapper's heartbeat polls :meth:`Token.progress_report`
  and forwards it as an MCP progress notification, so a client idle timer
  (Claude Code aborts after 1800 s of "no response or progress") does not
  fire on a healthy long run. A body that knows where it is installs a
  :meth:`Token.set_progress_source`; one that does not still gets a
  "running for N s" heartbeat.

Everything here is process-local and thread-safe, and nothing imports MCP, so
library code that registers a hook stays importable without the server.
"""
from __future__ import annotations

import contextlib
import contextvars
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

__all__ = ["Token", "begin", "current"]

_CURRENT: contextvars.ContextVar[Token | None] = contextvars.ContextVar(
    "kicad_mcp_inflight", default=None)


class Token:
    """One tool call's cancellation + progress channel."""

    def __init__(self, tool: str) -> None:
        self.tool = tool
        self.t0 = time.monotonic()
        self._lock = threading.Lock()
        self._hooks: list[Callable[[], Any]] = []
        self._cancelled = False
        self._progress_source: Callable[[], dict | None] | None = None

    # --- cancellation ------------------------------------------------------
    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def on_cancel(self, hook: Callable[[], Any]) -> None:
        """Run ``hook`` when the call is cancelled. A hook registered after
        the cancellation runs immediately — the body raced the client."""
        with self._lock:
            if not self._cancelled:
                self._hooks.append(hook)
                return
        _run_hook(hook)

    def cancel(self) -> list[str]:
        """Fire every hook once; returns their names. Hooks that raise are
        contained — a cancellation must never turn into a second error."""
        with self._lock:
            if self._cancelled:
                return []
            self._cancelled = True
            hooks, self._hooks = self._hooks, []
        for hook in hooks:
            _run_hook(hook)
        return [getattr(h, "__name__", repr(h)) for h in hooks]

    # --- progress ------------------------------------------------------------
    def set_progress_source(self, source: Callable[[], dict | None]) -> None:
        """``source()`` → ``{progress?, total?, message?}`` or ``None``."""
        self._progress_source = source

    @property
    def elapsed_s(self) -> float:
        return time.monotonic() - self.t0

    def progress_report(self) -> dict:
        """What the heartbeat sends: the body's own sample when it has one,
        else the elapsed time. Always ``{progress, total, message}``."""
        elapsed = self.elapsed_s
        report = {"progress": round(elapsed, 1), "total": None,
                  "message": f"{self.tool}: running for {elapsed:.0f} s"}
        source = self._progress_source
        sample = None
        if source is not None:
            try:
                sample = source()
            except Exception:  # a progress read never fails the call
                sample = None
        if sample:
            for key in ("progress", "total", "message"):
                if sample.get(key) is not None:
                    report[key] = sample[key]
        return report


def _run_hook(hook: Callable[[], Any]) -> None:
    with contextlib.suppress(Exception):      # see Token.cancel
        hook()


def current() -> Token | None:
    """The token of the tool call this code runs under, or ``None`` outside
    the MCP boundary (direct library callers, the test suite)."""
    return _CURRENT.get()


@contextlib.contextmanager
def begin(tool: str) -> Iterator[Token]:
    """Open a token for ``tool`` and make it :func:`current` for the block —
    and, through anyio's context propagation, for the worker thread the
    body is offloaded to."""
    token = Token(tool)
    reset = _CURRENT.set(token)
    try:
        yield token
    finally:
        _CURRENT.reset(reset)
