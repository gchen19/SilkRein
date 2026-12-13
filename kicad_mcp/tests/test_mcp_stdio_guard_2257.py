"""SR-2257 — the stdio transport must survive an engine that redirects fd 1.

The 2026-10-26 ``antenna_ifa_ble`` run lost a 37-minute
``openems_synthesize_ifa`` to Claude Code's 1800 s idle abort although the
SR-2191 heartbeat ticked every 20 s, and lost a 1 ms ``openems_status`` reply
sent during the solve. Cause: ``_redirect_fds_to`` ``dup2``'s fd 1 — the
transport — into the engine log for the length of ``fdtd.Run``, so every
frame written meanwhile went into the log. These tests drive the REAL server
(``kicad_mcp.server.main``) over a real stdio pair with the Python MCP client
asking for progress, exactly as the CLI does (a ``progressToken`` in
``_meta``).
"""
from __future__ import annotations

import math
import os
import subprocess
import sys
import time
from datetime import timedelta
from functools import partial
from pathlib import Path

import anyio
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import McpError

from kicad_mcp import stdio_guard

STUB = Path(__file__).with_name("_stdio_guard_stub.py")
PKG_DIR = str(Path(__file__).resolve().parents[1])


def _server_params(tmp_path: Path, *, guard: str) -> StdioServerParameters:
    env = dict(os.environ, KICAD_MCP_PROGRESS_INTERVAL_S="0.2",
               KICAD_MCP_PROTECT_STDOUT=guard,
               PYTHONPATH=PKG_DIR + os.pathsep + os.environ.get("PYTHONPATH", ""))
    return StdioServerParameters(command=sys.executable, args=[str(STUB)], env=env)


async def _solve_with_progress(params, log_path: Path, secs: float, *,
                               ping_during: bool, errlog):
    """Call ``stub_solve`` asking for progress; optionally call ``stub_ping``
    while it runs. Returns ``(result, progress_samples, ping_elapsed_s)`` —
    ``ping_elapsed_s`` is ``inf`` when the ping's reply never arrived."""
    got: list = []

    async def on_progress(progress, total, message):
        got.append((progress, total, message))

    ping_elapsed = None
    async with stdio_client(params, errlog=errlog) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        result = {}

        async def solve():
            result["r"] = await s.call_tool(
                "stub_solve", {"seconds": secs, "log_path": str(log_path)},
                read_timeout_seconds=timedelta(seconds=secs + 10),
                progress_callback=on_progress)
            result["t"] = time.monotonic()

        async with anyio.create_task_group() as tg:
            tg.start_soon(solve)
            if ping_during:
                await anyio.sleep(secs / 2)
                t0 = time.monotonic()
                try:
                    pong = await s.call_tool(
                        "stub_ping", {}, read_timeout_seconds=timedelta(seconds=secs + 2))
                    assert not pong.isError
                    ping_elapsed = time.monotonic() - t0
                except McpError:  # the reply never came: swallowed, not delayed
                    ping_elapsed = math.inf
    return result["r"], got, ping_elapsed


def _leaked_frames(log_path: Path) -> list[str]:
    if not log_path.exists():
        return []
    return [line for line in log_path.read_text(errors="replace").splitlines()
            if '"jsonrpc"' in line]


def test_heartbeat_and_a_concurrent_reply_survive_an_engine_fd_redirect(tmp_path):
    """With the guard (default): the heartbeat's progress frames reach the
    client THROUGH the redirect window, a 1 ms call answered during the solve
    arrives at once instead of after it, and the engine log holds engine
    output only."""
    log = tmp_path / "openems_engine.log"
    with (tmp_path / "server.err").open("w") as errlog:
        res, got, ping_s = anyio.run(partial(
            _solve_with_progress, _server_params(tmp_path, guard="1"), log, 2.0,
            ping_during=True, errlog=errlog))
    assert not res.isError, res.content
    assert len(got) >= 3, f"client saw {len(got)} progress notifications in 2 s at 0.2 s"
    assert got[0][2].startswith("stub_solve: running for"), got[0]
    assert ping_s is not None and ping_s < 1.0, \
        f"a reply sent mid-solve took {ping_s:.2f}s — it waited for the redirect to lift"
    assert _leaked_frames(log) == [], "JSON-RPC frames in the engine log"


def test_without_the_guard_the_redirect_swallows_every_frame(tmp_path):
    """Characterisation of the fault (``KICAD_MCP_PROTECT_STDOUT=0``): the
    same call delivers NO progress, the frames are in the engine log, and
    the mid-solve reply is not delayed but LOST (the recorded run's
    ``openems_status``, answered in 1 ms and aborted at 1800 s). If this
    starts passing the guard has become unnecessary — or the stub stopped
    redirecting; look before deleting the guard."""
    log = tmp_path / "openems_engine.log"
    with (tmp_path / "server.err").open("w") as errlog:
        res, got, ping_s = anyio.run(partial(
            _solve_with_progress, _server_params(tmp_path, guard="0"), log, 2.0,
            ping_during=True, errlog=errlog))
    assert not res.isError, res.content  # the final response is sent after the restore
    assert got == [], f"progress reached the client without the guard: {got}"
    leaked = _leaked_frames(log)
    assert len(leaked) >= 3 and all("notifications/progress" in f or '"result"' in f
                                    for f in leaked), leaked
    assert any('"result"' in f for f in leaked), "the mid-solve reply should be in the log"
    assert ping_s == math.inf, \
        f"the 1 ms reply came back in {ping_s:.2f}s — expected it swallowed by the log"


def test_detach_transport_moves_fd1_to_stderr_and_keeps_the_pipe():
    """Unit: after ``detach_transport`` the returned stream is the only route
    to the original stdout pipe; fd-1 writes, ``print`` and a child process's
    stdout all land on stderr, and the private fd is not inherited."""
    code = r"""
import anyio, os, subprocess, sys
from kicad_mcp import stdio_guard
async def main():
    out = stdio_guard.detach_transport()
    os.write(1, b"fd1-write\n")
    print("python-print", flush=True)
    subprocess.run([sys.executable, "-c", "print('child-print')"], check=True)
    fds = os.listdir("/proc/self/fd") if os.path.isdir("/proc/self/fd") else []
    await out.write('{"jsonrpc":"2.0","id":1,"result":{}}\n'); await out.flush()
    r = subprocess.run([sys.executable, "-c",
        "import os,sys; print(sorted(int(f) for f in os.listdir('/proc/self/fd')))"],
        capture_output=True, text=True)
    print("child-fds", r.stdout.strip(), file=sys.stderr)
anyio.run(main)
"""
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          env=dict(os.environ, PYTHONPATH=PKG_DIR), timeout=60, check=False)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == '{"jsonrpc":"2.0","id":1,"result":{}}\n', proc.stdout
    for stray in ("fd1-write", "python-print", "child-print"):
        assert stray in proc.stderr, (stray, proc.stderr)
    if sys.platform.startswith("linux"):
        child_fds = proc.stderr.split("child-fds", 1)[1].split("\n", 1)[0]
        assert "3" not in child_fds.replace("[", "").split(","), \
            f"the private transport fd leaked into a child: {child_fds}"


def test_the_guard_is_on_by_default_and_a_knob_turns_it_off(monkeypatch):
    monkeypatch.delenv(stdio_guard.ENV, raising=False)
    assert stdio_guard.enabled() is True
    for off in ("0", "false", "No", " off "):
        monkeypatch.setenv(stdio_guard.ENV, off)
        assert stdio_guard.enabled() is False
    monkeypatch.setenv(stdio_guard.ENV, "1")
    assert stdio_guard.enabled() is True


@pytest.mark.skipif(sys.platform == "win32", reason="/proc-free assertions are above")
def test_server_main_serves_through_the_guard():
    """``server.main`` must route through ``stdio_guard.run`` — a revert to
    ``mcp.run()`` is the regression."""
    import inspect

    import kicad_mcp.server as server
    src = inspect.getsource(server.main)
    assert "stdio_guard.run(mcp)" in src and "mcp.run()" not in src
