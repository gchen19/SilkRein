"""Opt-in server-side tool-call audit log (issue SR-527, kickoff gap G3).

Set ``KICAD_MCP_CALL_LOG=<path>`` and every tool call that crosses the MCP
boundary appends one JSON line to that file: which tool, the *shape* of its
arguments, how long it took, and whether it succeeded. Unset (the default) the
whole mechanism is a single module-attribute read in the tool wrapper —
:data:`ACTIVE` is ``None``, nothing is timed, no file is opened, no directory
is created.

Why it exists
-------------
Two things were unmeasurable before it:

* **Interactive sessions.** ``evals/`` transcripts only cover *harness* runs.
  The friction a real user hits in a real session left no trace at all.
* **Which tools are ever exercised.** The SR-518 headline ("10 of 148 tools
  graded") had to be hand-computed by grepping rubrics against a live
  ``tools/list``. ``evals/report.py --coverage`` now consumes this log
  alongside the transcripts, and the two cross-check each other: the
  transcript says what the model *intended* to call, this log says what the
  server actually executed.

What is NOT written
-------------------
**No argument values as such.** Tool arguments carry absolute host paths, and
some carry vendor API credentials. Each record keeps the argument *names* and
*types* plus a truncated SHA-256 over the argument values, which is enough to
tell "same call again" from "different call" without storing anything
sensitive. Result payloads are likewise never written, only ``ok`` and, on
failure, the error: the class name of an exception, or the text a tool returned
as its ``error``. **That text can repeat an argument**, such as the path of a
file that is missing.

Failure policy
--------------
A log is an observability aid; it may never be the reason a tool call fails.
An unwritable or malformed path disables logging (one warning on stderr, at
configure time) rather than raising, and a write that fails mid-session
disables the log and counts the drop. Every path through :meth:`CallLog.record`
is wrapped, including record *construction*.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

ENV_VAR = "KICAD_MCP_CALL_LOG"
SCHEMA = "kicad_mcp.call_log/1"

#: The live log, or ``None`` when logging is off. Read directly by the tool
#: wrapper in :mod:`kicad_mcp.server` — a module-attribute lookup, so the
#: disabled path costs one load and one ``is not None`` test per tool call.
ACTIVE: "Optional[CallLog]" = None


def _digest(kwargs: dict) -> str:
    """Truncated SHA-256 over the argument *values*.

    ``default=repr`` keeps non-JSON arguments hashable without ever writing
    them out — only this digest reaches the file. Truncated to 16 hex chars:
    this is a correlation key ("the agent called build_project with the same
    spec three times"), not a security boundary.
    """
    try:
        blob = json.dumps(kwargs, sort_keys=True, default=repr)
    except Exception:  # noqa: BLE001 — a digest must never break a tool call
        blob = repr(sorted(kwargs))
    return hashlib.sha256(blob.encode("utf-8", "replace")).hexdigest()[:16]


class CallLog:
    """A JSONL sink for tool-call records. Append-only, thread-safe.

    Opened per record rather than held open: tool bodies run in worker threads
    (``KICAD_MCP_OFFLOAD``), sessions are long-lived, and a crash mid-session
    should still leave every completed call on disk.
    """

    def __init__(self, path: "str | Path") -> None:
        self.path = Path(path).expanduser()
        self.session = uuid.uuid4().hex[:12]
        self.pid = os.getpid()
        self.written = 0
        self.dropped = 0
        self.disabled_reason: Optional[str] = None
        self._lock = threading.Lock()

    # -- lifecycle ---------------------------------------------------------
    def probe(self) -> Optional[str]:
        """Create the parent directory and confirm the path is appendable.

        Returns ``None`` when usable, else the reason it is not. Called once at
        configure time so a typo'd path fails loudly *there* instead of
        silently dropping every record afterwards.
        """
        try:
            if self.path.parent and not self.path.parent.exists():
                self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8"):
                pass
        except OSError as exc:
            return f"{type(exc).__name__}: {exc}"
        except Exception as exc:  # noqa: BLE001 — never propagate
            return f"{type(exc).__name__}: {exc}"
        return None

    def disable(self, reason: str) -> None:
        self.disabled_reason = reason

    # -- recording ---------------------------------------------------------
    def record(self, tool: str, args: tuple, kwargs: dict,
               duration_ms: float, result: Any,
               exc: Optional[BaseException] = None) -> None:
        """Append one record. Never raises, never re-raises, never blocks long.

        ``ok`` is false when the body raised *or* when the tool returned its own
        structured ``{"ok": false, ...}`` — the two failure surfaces this server
        has. Both are worth mining; conflating them would hide the difference
        between a crash and a handled refusal, so ``error_kind`` distinguishes
        them.
        """
        if self.disabled_reason is not None:
            self.dropped += 1
            return
        try:
            rec = self._build(tool, args, kwargs, duration_ms, result, exc)
            line = json.dumps(rec, separators=(",", ":")) + "\n"
        except Exception:  # noqa: BLE001 — a malformed record is not a failure
            self.dropped += 1
            return
        try:
            with self._lock, self.path.open("a", encoding="utf-8") as fh:
                fh.write(line)
            self.written += 1
        except Exception as exc2:  # noqa: BLE001 — disk full, path yanked, ...
            self.dropped += 1
            self.disable(f"{type(exc2).__name__}: {exc2}")
            print(f"silkrein: {ENV_VAR} disabled after write failure on "
                  f"{self.path}: {exc2}", file=sys.stderr)

    def _build(self, tool: str, args: tuple, kwargs: dict,
               duration_ms: float, result: Any,
               exc: Optional[BaseException]) -> dict:
        ok = True
        error: Optional[str] = None
        error_kind: Optional[str] = None
        if exc is not None:
            ok, error, error_kind = False, type(exc).__name__, "raised"
        elif isinstance(result, dict) and result.get("ok") is False:
            ok = False
            error = str(result.get("error")
                        or result.get("error_type") or "unspecified")
            error_kind = "structured"
        return {
            "schema": SCHEMA,
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "session": self.session,
            "pid": self.pid,
            "tool": tool,
            # Argument SHAPE only — names and types, never values (see module
            # docstring). Positional args never appear at the MCP boundary
            # (FastMCP calls with keywords), so a nonzero count is itself a
            # signal that someone called the wrapper directly.
            "arg_types": {k: type(v).__name__ for k, v in sorted(kwargs.items())},
            "positional": len(args),
            "args_sha256": _digest(kwargs),
            "duration_ms": round(float(duration_ms), 3),
            "ok": ok,
            "error": error,
            "error_kind": error_kind,
        }


def configure(path: "str | Path | None" = None) -> Optional[CallLog]:
    """Point :data:`ACTIVE` at a log, or turn logging off.

    * ``configure()`` — read :data:`ENV_VAR` from the environment (what the
      server does at import).
    * ``configure("/some/file.jsonl")`` — explicit path (what tests do).
    * ``configure("")`` — explicitly off.

    An unusable path warns once on stderr and leaves logging **off** rather
    than raising: the audit log is never allowed to be the reason a server
    fails to start.
    """
    global ACTIVE
    raw = os.getenv(ENV_VAR, "") if path is None else str(path)
    raw = raw.strip()
    if not raw:
        ACTIVE = None
        return None
    log = CallLog(raw)
    reason = log.probe()
    if reason is not None:
        print(f"silkrein: {ENV_VAR}={raw!r} is not writable ({reason}) — "
              f"tool-call logging is OFF", file=sys.stderr)
        ACTIVE = None
        return None
    ACTIVE = log
    return log


def now() -> float:
    """Monotonic clock for the timed path. Indirected so tests can assert the
    disabled path never consults it."""
    return time.perf_counter()


def read_log(path: "str | Path") -> list[dict]:
    """Parse a JSONL call log, skipping unparsable lines.

    Used by ``evals/report.py --coverage``; a truncated final line (the process
    was killed mid-write) is normal and must not be an error.
    """
    out: list[dict] = []
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(rec, dict) and rec.get("tool"):
            out.append(rec)
    return out
