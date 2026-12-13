"""Issue SR-2202 — a client cancel of an in-flight OFFLOADED tool call must not
take the server down.

The SR-244 wrapper runs every sync tool body in a worker thread via
``anyio.to_thread.run_sync``. With the default ``abandon_on_cancel=False`` the
await is shielded until the thread returns, so the SDK's ``RequestResponder.
cancel()`` (driven by ``notifications/cancelled`` from the receive loop) could
not reach the handler task. It marked the request completed and answered the
client with an error anyway — and when the thread finally returned, the
handler called ``respond()`` on a completed responder, whose ``assert`` tore
the lowlevel server's task group down. After that the connection answered
nothing, forever, with no error logged.

These tests drive a REAL ``ServerSession``/``ClientSession`` pair over memory
streams (receive loop, lowlevel dispatch, the wrapper, the SDK's cancel path),
with a tool that sleeps in the offload thread. No KiCad, no solver.
"""
from __future__ import annotations

import threading
import time

import anyio
import pytest
from mcp import types
from mcp.server.fastmcp import FastMCP
from mcp.shared.exceptions import McpError
from mcp.shared.memory import create_connected_server_and_client_session

import kicad_mcp.server as server

SLOW_SECS = 1.5          # the orphan thread's life; the asserts run inside it
ANSWER_WITHIN_S = 1.0    # acceptance: the next call is answered within a second


def _build_mcp(monkeypatch, *, offload: bool = True):
    """Fresh FastMCP with the repo's boundary wrapper installed. ``ended`` is
    set by the slow body when its thread finishes — the orphan's death is the
    moment the pre-fix server died."""
    monkeypatch.setattr("kicad_mcp.mcp_app._OFFLOAD_ENABLED", offload)
    m = FastMCP("cancel-test")
    server._install_structured_errors(m)
    ended = threading.Event()

    @m.tool()
    def slow(secs: float) -> dict:
        time.sleep(secs)
        ended.set()
        return {"ok": True, "slept": secs}

    @m.tool()
    def fast() -> dict:
        return {"ok": True, "fast": True}

    return m, ended


async def _cancel_in_flight(session, delay_s: float = 0.2) -> dict:
    """Start ``slow``, cancel it ``delay_s`` later (the client's own abort path:
    ``notifications/cancelled`` for the in-flight request id). Returns what
    the cancelled call did on the client side."""
    outcome: dict = {}

    async def call_slow():
        try:
            await session.call_tool("slow", {"secs": SLOW_SECS})
            outcome["returned"] = True
        except McpError as exc:
            outcome["error"] = str(exc)

    async with anyio.create_task_group() as tg:
        tg.start_soon(call_slow)
        await anyio.sleep(delay_s)
        rid = session._request_id - 1  # the in-flight slow call
        await session.send_notification(types.ClientNotification(
            types.CancelledNotification(
                method="notifications/cancelled",
                params=types.CancelledNotificationParams(requestId=rid))))
        # The SDK answers a cancelled request with an error at once.
        with anyio.fail_after(ANSWER_WITHIN_S):
            while "returned" not in outcome and "error" not in outcome:
                await anyio.sleep(0.01)
    return outcome


async def _timed_fast(session) -> float:
    t0 = time.monotonic()
    with anyio.fail_after(ANSWER_WITHIN_S):
        res = await session.call_tool("fast", {})
    assert not res.isError, res
    assert '"fast": true' in res.content[0].text
    return time.monotonic() - t0


def test_cancel_during_offloaded_tool_keeps_the_server_answering(monkeypatch):
    """Acceptance 1: cancel a tool sleeping in the offload thread; the next
    ``tools/call`` is answered within a second — while the orphan thread is
    still running AND after it has finished (the moment that used to kill the
    server), and the session still closes cleanly."""
    m, ended = _build_mcp(monkeypatch, offload=True)

    async def main():
        async with create_connected_server_and_client_session(m._mcp_server) as s:
            outcome = await _cancel_in_flight(s)
            assert "error" in outcome and "cancelled" in outcome["error"].lower(), outcome
            assert not ended.is_set(), "the thread must still be running here"
            dt1 = await _timed_fast(s)          # during the orphan
            ended.wait(SLOW_SECS + 2.0)
            assert ended.is_set(), "the orphan thread never finished"
            await anyio.sleep(0.1)              # let its result land on the loop
            dt2 = await _timed_fast(s)          # after the orphan: the SR-2202 death
            return dt1, dt2

    dt1, dt2 = anyio.run(main)                   # a clean exit: no ExceptionGroup
    assert dt1 < ANSWER_WITHIN_S and dt2 < ANSWER_WITHIN_S, (dt1, dt2)


def test_cancelled_call_does_not_answer_twice(monkeypatch):
    """The orphan's result is dropped, not sent: the client sees exactly one
    reply for the cancelled id (the SDK's error), never a late result that
    would land on a request the client has forgotten."""
    m, ended = _build_mcp(monkeypatch, offload=True)
    late: list = []

    async def main():
        async with create_connected_server_and_client_session(m._mcp_server) as s:
            outcome = await _cancel_in_flight(s)
            assert "error" in outcome
            ended.wait(SLOW_SECS + 2.0)
            await anyio.sleep(0.2)
            # A stray late result for an id with no waiter is logged by the
            # SDK as a warning and dropped — the session must still be usable.
            await _timed_fast(s)
            late.append(len(s._response_streams))
    anyio.run(main)
    assert late == [0], f"response streams left dangling: {late}"


def test_inline_path_is_unchanged(monkeypatch):
    """Control (``KICAD_MCP_OFFLOAD=0``): the sync body blocks the loop, so the
    cancel is read only after the body returns and the call answers normally
    — exactly the pre-SR-2202 control run on the issue. Pinning it so the fix
    is seen to live in the offload branch alone."""
    m, _ended = _build_mcp(monkeypatch, offload=False)

    async def main():
        async with create_connected_server_and_client_session(m._mcp_server) as s:
            outcome: dict = {}

            async def call_slow():
                res = await s.call_tool("slow", {"secs": 0.3})
                outcome["returned"] = not res.isError

            async with anyio.create_task_group() as tg:
                tg.start_soon(call_slow)
                await anyio.sleep(0.05)
                rid = s._request_id - 1
                await s.send_notification(types.ClientNotification(
                    types.CancelledNotification(
                        method="notifications/cancelled",
                        params=types.CancelledNotificationParams(requestId=rid))))
            await _timed_fast(s)
            return outcome
    outcome = anyio.run(main)
    assert outcome.get("returned") is True, outcome


@pytest.mark.parametrize("sdk_assert_text", ["Request already responded to"])
def test_the_sdk_still_asserts_on_a_double_respond(sdk_assert_text):
    """The failure this guards against is the SDK's own ``assert`` in
    ``RequestResponder.respond``. If a future mcp release drops it, the
    checkpoint still matters but the test above would pass for a different
    reason — so record the SDK surface the fix is written against."""
    import inspect

    from mcp.shared.session import RequestResponder
    src = inspect.getsource(RequestResponder.respond)
    assert sdk_assert_text in src, (
        "mcp SDK no longer asserts on a double respond — re-read SR-2202 before "
        "changing the offload wrapper")
