"""Keep the MCP stdio transport off file descriptor 1 (SR-2257).

The stdio transport is *fd 1*: the SDK's ``stdio_server`` writes every
response and notification through ``sys.stdout.buffer``, whose descriptor is
resolved at each write. Anything in this process that re-points fd 1 — and
the openEMS engine path does, because the engine prints from C++ ``cout``
and :func:`~kicad_mcp.openems.health._redirect_fds_to` ``dup2``'s fds 1/2 into
the engine log for the whole ``fdtd.Run`` — silently re-points the transport
with it. MEASURED on the 2026-10-26 ``antenna_ifa_ble`` run (Claude Code
2.1.310): a 2209 s ``openems_synthesize_ifa`` was aborted at 1800 s of
"no response or progress" although the SR-2191 heartbeat was ticking every
20 s, and an ``openems_status`` the server answered in 1 ms during the solve
never reached the client. Over a real stdio pair the stub reproduction is
exact: every ``notifications/progress`` frame sent while the redirect is in
force lands in the engine log, the client sees none, and a response written
in that window is lost for good. The client was never at fault: Claude Code
attaches a ``progressToken`` to every ``tools/call`` and resets its idle
clock on each ``notifications/progress`` it receives.

The fix is to give the transport a descriptor nobody else knows about.
:func:`detach_transport` duplicates fd 1 to a private descriptor, hands the
SDK a text stream on that duplicate, and points fd 1 at fd 2. From then on an
engine redirect, a stray ``print()`` in a tool body, or a C library writing to
``stdout`` reaches the server's stderr (which the client logs) instead of the
protocol stream. ``KICAD_MCP_PROTECT_STDOUT=0`` restores the SDK's bare
``sys.stdout`` transport.
"""
from __future__ import annotations

import os
import sys
from io import TextIOWrapper

import anyio

__all__ = ["ENV", "detach_transport", "enabled", "run", "serve_stdio"]

#: Set to ``0``/``false``/``no``/``off`` to serve on the bare ``sys.stdout``.
ENV = "KICAD_MCP_PROTECT_STDOUT"


def enabled() -> bool:
    """Whether the transport is moved off fd 1 (default: yes)."""
    return os.getenv(ENV, "1").strip().lower() not in ("0", "false", "no", "off")


def detach_transport() -> anyio.AsyncFile[str]:
    """Move the client pipe off fd 1 and return the stream the SDK writes to.

    After this call fd 1 is a duplicate of fd 2, so whatever is written to
    "stdout" by any means goes where stderr goes; the returned stream is the
    only handle on the pipe the client reads. The duplicate is not
    inheritable, so a ``kicad-cli`` or Freerouting child cannot write into
    the protocol either. Call once, before the transport starts.
    """
    sys.stdout.flush()
    private_fd = os.dup(1)
    os.set_inheritable(private_fd, False)
    os.dup2(2, 1)
    pipe = os.fdopen(private_fd, "wb", closefd=True)
    return anyio.wrap_file(TextIOWrapper(pipe, encoding="utf-8"))


async def serve_stdio(mcp_obj) -> None:
    """``FastMCP.run_stdio_async`` with the transport detached from fd 1."""
    from mcp.server.stdio import stdio_server

    stdout = detach_transport() if enabled() else None
    async with stdio_server(stdout=stdout) as (read_stream, write_stream):
        await mcp_obj._mcp_server.run(
            read_stream, write_stream,
            mcp_obj._mcp_server.create_initialization_options(),
        )


def run(mcp_obj) -> None:
    """Serve ``mcp_obj`` over stdio — the ``FastMCP.run()`` of this server."""
    anyio.run(serve_stdio, mcp_obj)
