"""Issue SR-244 — sync tool bodies are offloaded off the stdio event loop.

FastMCP runs synchronous tools directly on the asyncio event loop, so a long
tool (``autoroute``, ``spice_simulate``, a slow ``kicad-cli`` export) blocks the
single stdio server for its whole duration — no concurrent tool call, no
``ping``, no cancellation. The boundary wrapper installed by
``server._install_structured_errors`` now registers an *async* wrapper that runs
the sync body via ``anyio.to_thread.run_sync``, freeing the loop.

These tests exercise the wrapper mechanism directly (no KiCad required) plus the
``ipc.py`` batch lock that makes the concurrency safe.
"""
from __future__ import annotations

import asyncio
import threading
import time

import pytest

from mcp.server.fastmcp import FastMCP

import kicad_mcp.server as server
import kicad_mcp.ipc as ipc


def _build_mcp(monkeypatch, *, offload: bool):
    """Fresh FastMCP with the repo's boundary wrapper installed, registering a
    ``slow`` and a ``fast`` tool. ``offload`` toggles the SR-244 code path (read
    at registration time, so it must be patched before the decorators run)."""
    monkeypatch.setattr("kicad_mcp.mcp_app._OFFLOAD_ENABLED", offload)
    m = FastMCP("offload-test")
    server._install_structured_errors(m)

    @m.tool()
    def slow(secs: float) -> dict:
        time.sleep(secs)
        return {"ok": True, "slept": secs}

    @m.tool()
    def fast() -> dict:
        return {"ok": True, "fast": True}

    return m


def test_slow_tool_keeps_loop_responsive(monkeypatch):
    """A heartbeat coroutine keeps ticking while a slow tool is in flight —
    proof the sync body ran off the loop."""
    m = _build_mcp(monkeypatch, offload=True)

    async def main():
        ticks = 0

        async def heartbeat():
            nonlocal ticks
            while True:
                await asyncio.sleep(0.01)
                ticks += 1

        hb = asyncio.create_task(heartbeat())
        try:
            res = await m._tool_manager.call_tool("slow", {"secs": 0.4})
        finally:
            hb.cancel()
        return res, ticks

    res, ticks = asyncio.run(main())
    assert res["ok"] is True and res["slept"] == 0.4
    # ~40 ticks expected over 0.4s; if the body had blocked the loop, ticks≈0.
    assert ticks >= 10, f"loop was starved during slow tool ({ticks} ticks)"


def test_slow_tool_does_not_block_second_call(monkeypatch):
    """A second tool call returns while the first is still running in a thread."""
    m = _build_mcp(monkeypatch, offload=True)

    async def main():
        slow = asyncio.create_task(m._tool_manager.call_tool("slow", {"secs": 0.5}))
        await asyncio.sleep(0.05)  # let slow enter the worker thread
        assert not slow.done(), "slow finished inline — it was not offloaded"

        loop = asyncio.get_running_loop()
        t0 = loop.time()
        fast = await m._tool_manager.call_tool("fast", {})
        fast_elapsed = loop.time() - t0

        assert not slow.done(), "fast waited for slow — loop was blocked"
        slow_res = await slow
        return fast, fast_elapsed, slow_res

    fast, fast_elapsed, slow_res = asyncio.run(main())
    assert fast["ok"] is True and fast["fast"] is True
    assert fast_elapsed < 0.3, f"fast call was blocked ({fast_elapsed:.2f}s)"
    assert slow_res["ok"] is True


def test_offload_disabled_still_returns_correct_result(monkeypatch):
    """With KICAD_MCP_OFFLOAD off the body runs inline (old behavior) but still
    returns the same structured result."""
    m = _build_mcp(monkeypatch, offload=False)
    res = asyncio.run(m._tool_manager.call_tool("fast", {}))
    assert res == {"ok": True, "fast": True}


def test_offload_wrapper_preserves_schema(monkeypatch):
    """The async offload wrapper still exposes the original signature — the JSON
    schema must carry ``secs`` and not leak ``*args``/``**kwargs``."""
    m = _build_mcp(monkeypatch, offload=True)
    tools = {t.name: t for t in m._tool_manager.list_tools()}
    props = tools["slow"].parameters["properties"]
    assert "secs" in props
    assert "args" not in props and "kwargs" not in props


def test_offloaded_body_error_is_structured(monkeypatch):
    """An exception raised inside the offloaded thread is normalized to the
    SR-239 structured error dict, not surfaced as a raw ToolError."""
    monkeypatch.setattr("kicad_mcp.mcp_app._OFFLOAD_ENABLED", True)
    m = FastMCP("offload-err")
    server._install_structured_errors(m)

    @m.tool()
    def boom(msg: str) -> dict:
        raise ValueError(msg)

    res = asyncio.run(m._tool_manager.call_tool("boom", {"msg": "kaboom"}))
    assert res["ok"] is False
    assert res["error_type"] == "input"
    assert res["error"] == "ValueError"
    assert res["reason"] == "kaboom"


# --- ipc.py batch-state concurrency (the audited race, issue SR-244) ----------


class _FakeBoard:
    """Minimal stand-in for a kipy board so begin_batch runs without KiCad."""

    def begin_commit(self):
        time.sleep(0.03)  # widen the window two threads could both slip through
        return object()

    def drop_commit(self, commit):
        pass


def test_concurrent_begin_batch_is_serialized(monkeypatch):
    """Two threads racing ``begin_batch`` must not both open a batch — the lock
    closes the check-then-act TOCTOU on ``_active_batch``."""
    monkeypatch.setattr(ipc, "_connect_board", lambda: (_FakeBoard(), None))
    # Reset any leftover state and guarantee cleanup.
    monkeypatch.setattr(ipc, "_active_batch", None, raising=False)

    results: list[dict] = []
    barrier = threading.Barrier(2)

    def worker():
        barrier.wait()  # release both threads at once
        results.append(ipc.begin_batch(label="race", run_drc=False))

    threads = [threading.Thread(target=worker) for _ in range(2)]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)

        oks = [r for r in results if r.get("ok")]
        refused = [r for r in results if not r.get("ok")]
        assert len(oks) == 1, f"expected exactly one batch to open, got {results}"
        assert len(refused) == 1
        assert "already active" in refused[0]["reason"]
    finally:
        ipc._active_batch = None


def test_batch_lock_exists():
    """The batch machinery is guarded by a reentrant lock."""
    assert isinstance(ipc._BATCH_LOCK, type(threading.RLock()))
