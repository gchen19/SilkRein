"""One openEMS solve per server process — visible, serialised, stoppable (SR-2191).

What the antenna eval measured (issue SR-2191): the MCP client gave up on a
40 × 90 mm gate after 1800 s of silence, the engine ran on *inside the server
process* for another 49 minutes, the agent's next ``openems_synthesize_ifa``
started alongside it and both crawled at half speed, and nothing on the
surface — not ``openems_status``, not ``pgrep`` (the engine is a thread of
the server, not a process) — said a solve was in progress. Four pieces close
that, all process-local and importable without the engine bindings:

* :func:`one_solve_at_a_time` — decorator on every engine-running MCP tool.
  A second call while one is in flight gets ``{ok: False, busy: {...}}`` at
  once (which tool, since when, where, whether it is already winding down)
  instead of a concurrent solve. It also wires the call's
  :mod:`~kicad_mcp.inflight` token: cancel → :func:`request_abort`, progress
  → :func:`progress_sample`.
* :func:`engine_run` — the context every ``FDTD.Run`` executes in
  (:func:`~.health.engine_call`). It records the engine's working directory,
  which is where the ``ABORT`` file has to land, and refuses with
  :class:`SolveAborted` to start the *next* solve of a call whose client has
  already cancelled — a tuner would otherwise grind through its remaining
  iterations for nobody.
* :func:`request_abort` — what the cancel hook does: write ``ABORT`` into
  the running engine's directory. ``openEMS::CheckAbortCond`` (openems.cpp)
  looks for that file in its CWD once per progress interval and stops
  gracefully; the Python call returns, :func:`~.health.run_engine_logged`
  sees the request on the record and raises :class:`SolveAborted` instead
  of post-processing a truncated run into a verdict.
* :func:`snapshot` — the record ``openems_status`` reports and the
  heartbeat reads: tool, start time, elapsed, sim dir, abort state, and the
  engine's latest ``Timestep … Speed`` line parsed from the live log.
"""
from __future__ import annotations

import contextlib
import contextvars
import functools
import os
import re
import threading
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from pathlib import Path

from silkroute.core import inflight

__all__ = ["ABORT_FILE", "SolveAborted", "SolveBusy", "engine_run",
           "one_solve_at_a_time", "progress_sample", "request_abort", "snapshot"]

#: The file openEMS polls for in its working directory (``CheckAbortCond``).
ABORT_FILE = "ABORT"

_LOCK = threading.Lock()
# The one record of the solve in progress (``None`` when idle), behind _LOCK.
_STATE: dict = {"active": None}
# The record THIS call holds (set by :func:`one_solve_at_a_time` around the
# tool body), so :func:`engine_run` can tell its own call's record from
# another call's (issue #235).
_HELD: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "silkroute_openems_held_solve", default=None)

# "[@    16m43s] Timestep:        18928 || Speed:  100.3 MC/s (…"
_PROGRESS_RE = re.compile(
    r"\[@\s*([0-9hms ]+?)\]\s*Timestep:\s*(\d+)\s*\|\|\s*Speed:\s*([0-9.]+)\s*MC/s")
_MAX_TS_RE = re.compile(r"Max\. number of timesteps:\s*(\d+)")
_LOG_HEAD_BYTES = 65536
_LOG_TAIL_BYTES = 8192


class SolveAborted(RuntimeError):
    """The client cancelled this call; the engine was stopped (or never
    started) on purpose, and there is no result worth post-processing."""


class SolveBusy(RuntimeError):
    """Another call holds the solve slot; this one did not start the engine
    beside it (issue #235). The message is the decorator's ``busy`` text."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _new_record(tool: str) -> dict:
    return {"tool": tool, "started_at": _now_iso(), "t0": time.monotonic(),
            "pid": os.getpid(), "thread": threading.current_thread().name,
            "sim_dir": None, "log_path": None, "engine_started_at": None,
            "abort_requested_at": None}


def _public(rec: dict) -> dict:
    out = {k: v for k, v in rec.items() if k != "t0"}
    out["elapsed_s"] = round(time.monotonic() - rec["t0"], 1)
    return out


# --- the tool-level lock -----------------------------------------------------

def _acquire(tool: str) -> tuple[dict | None, dict | None]:
    """``(record, None)`` when this call now holds the solve slot;
    ``(None, busy)`` when another call does."""
    with _LOCK:
        if _STATE["active"] is not None:
            return None, _public(_STATE["active"])
        _STATE["active"] = _new_record(tool)
        return _STATE["active"], None


def _release(rec: dict) -> None:
    with _LOCK:
        if _STATE["active"] is rec:
            _STATE["active"] = None


def _busy_message(busy: dict) -> str:
    where = f" in {busy['sim_dir']}" if busy.get("sim_dir") else ""
    tail = (f"; its client cancelled it at {busy['abort_requested_at']} and the "
            f"engine is winding down" if busy.get("abort_requested_at") else "")
    return (f"openEMS is busy: {busy['tool']} has been solving{where} since "
            f"{busy['started_at']} ({busy['elapsed_s']:.0f} s){tail}. One solve "
            f"per server at a time — poll openems_status().solve_in_progress "
            f"and retry when it is null.")


def one_solve_at_a_time(fn: Callable, *, tool: str | None = None) -> Callable:
    """Serialise the engine-running tools: the second concurrent call is told
    ``busy`` instead of starting a solve beside the first. The wrapped tool
    keeps its name, docstring and signature (FastMCP reads the schema off
    ``__wrapped__``). ``tool`` names the slot's holder when ``fn`` is not the
    tool itself — a tool whose only *one* stage solves wraps that stage's
    callee at call time (``openems_chip_antenna_check``, issue #235)."""
    name = tool or fn.__name__

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        rec, busy = _acquire(name)
        if busy is not None:
            return {"ok": False, "error": _busy_message(busy), "busy": busy}
        _wire_token(rec)
        held = _HELD.set(rec)
        try:
            return fn(*args, **kwargs)
        finally:
            _HELD.reset(held)
            _release(rec)

    wrapper.one_solve_at_a_time = True  # type: ignore[attr-defined]
    return wrapper


def _wire_token(rec: dict) -> None:
    """Connect the in-flight MCP token (if this runs under one) to ``rec``:
    client cancel → :func:`request_abort` on *this* record, heartbeat →
    :func:`progress_sample`. Under a caller without the decorator (a script, or
    a tool path that reaches the engine unserialised) :func:`engine_run`
    does this for its transient record, so no engine run is unreachable."""
    token = inflight.current()
    if token is not None:
        token.on_cancel(functools.partial(request_abort, rec))
        token.set_progress_source(progress_sample)


def _caller_name() -> str:
    token = inflight.current()
    return token.tool if token is not None else "(library call)"


# --- the engine-level hooks ----------------------------------------------------

@contextlib.contextmanager
def engine_run(sim_dir: str | Path, *, log_path: str | Path | None = None,
               ) -> Iterator[dict]:
    """Mark the engine as running in ``sim_dir`` for the duration.

    Under a tool call the active record is updated in place; a direct library
    caller (the test suite, a script) gets a transient record so
    ``openems_status`` still sees the solve. Raises :class:`SolveAborted`
    rather than starting when the call has already been cancelled, and
    :class:`SolveBusy` when the active record belongs to another call — it
    used to adopt that record, run a second engine beside the first and then
    blank the first's ``sim_dir`` (issue #235).
    """
    sim_dir = Path(sim_dir)
    with _LOCK:
        rec = _STATE["active"]
        transient = rec is None
        if transient:
            rec = _STATE["active"] = _new_record(_caller_name())
        elif rec is not _HELD.get():
            raise SolveBusy(_busy_message(_public(rec)))
    if transient:
        # Outside _LOCK: a token that is ALREADY cancelled runs the hook at
        # once, and the hook (request_abort) takes _LOCK itself.
        _wire_token(rec)
    with _LOCK:
        if rec["abort_requested_at"]:
            if transient and _STATE["active"] is rec:
                _STATE["active"] = None
            msg = (f"not starting a solve in {sim_dir}: this call was cancelled "
                   f"by its client at {rec['abort_requested_at']}")
            raise SolveAborted(msg)
        rec.update(sim_dir=str(sim_dir), engine_started_at=_now_iso(),
                   log_path=str(log_path) if log_path else None)
    try:
        yield rec
    finally:
        with _LOCK:
            rec.update(sim_dir=None, log_path=None, engine_started_at=None)
            if transient and _STATE["active"] is rec:
                _STATE["active"] = None


def request_abort(rec: dict | None = None) -> dict:
    """Stop the solve in flight: mark the record and drop ``ABORT`` into the
    engine's working directory. ``rec`` pins the request to one call, so a
    cancellation that arrives after that call finished cannot stop the next
    caller's solve. Never raises."""
    with _LOCK:
        active = _STATE["active"]
        if active is None or (rec is not None and active is not rec):
            return {"requested": False, "reason": "no matching solve in flight"}
        active["abort_requested_at"] = _now_iso()
        sim_dir = active.get("sim_dir")
    out = {"requested": True, "abort_file": None, "tool": active["tool"]}
    if sim_dir:
        path = Path(sim_dir) / ABORT_FILE
        try:
            path.write_text(f"abort requested at {active['abort_requested_at']} by the MCP "
                            f"client cancelling {active['tool']}\n")
            out["abort_file"] = str(path)
        except OSError as exc:
            out["error"] = str(exc)
    return out


# --- what the surface reads ------------------------------------------------------

def _read_span(path: Path, start: int, size: int) -> str:
    with open(path, "rb") as fh:
        fh.seek(start)
        return fh.read(size).decode(errors="replace")


def _engine_progress(log_path: str) -> dict:
    """The latest progress line of a live engine log, plus the run's timestep
    ceiling (printed once at start-up) so a fraction can be formed."""
    path = Path(log_path)
    try:
        size = path.stat().st_size
        head = _read_span(path, 0, min(size, _LOG_HEAD_BYTES))
        tail = (head if size <= _LOG_TAIL_BYTES
                else _read_span(path, size - _LOG_TAIL_BYTES, _LOG_TAIL_BYTES))
    except OSError:
        return {}
    m_max = _MAX_TS_RE.search(head)
    lines = _PROGRESS_RE.findall(tail)
    out: dict = {"max_timesteps": int(m_max.group(1)) if m_max else None}
    if lines:
        engine_time, ts, speed = lines[-1]
        out.update(timestep=int(ts), speed_mc_s=float(speed),
                   engine_time=engine_time.strip())
    return out


def snapshot() -> dict | None:
    """The solve in progress in this process, or ``None`` when idle."""
    with _LOCK:
        active = _STATE["active"]
        rec = _public(active) if active is not None else None
    if rec is None:
        return None
    if rec.get("log_path") and os.path.exists(rec["log_path"]):
        rec["engine"] = _engine_progress(rec["log_path"])
    return rec


def progress_sample() -> dict | None:
    """:func:`snapshot` in the ``{progress, total, message}`` shape the
    heartbeat forwards to the client."""
    rec = snapshot()
    if rec is None:
        return None
    eng = rec.get("engine") or {}
    ts, cap = eng.get("timestep"), eng.get("max_timesteps")
    msg = f"{rec['tool']}: {rec['elapsed_s']:.0f} s"
    if ts is not None:
        msg += f", timestep {ts}" + (f"/{cap}" if cap else "")
        msg += f", {eng['speed_mc_s']:.1f} MC/s, engine {eng['engine_time']}"
    elif rec.get("sim_dir"):
        msg += ", engine setting up"
    if rec.get("abort_requested_at"):
        msg += " (abort requested)"
    progress = float(ts) if ts is not None and cap else rec["elapsed_s"]
    return {"progress": progress, "total": float(cap) if ts is not None and cap else None,
            "message": msg}
