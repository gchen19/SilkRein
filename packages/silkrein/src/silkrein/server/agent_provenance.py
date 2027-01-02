"""The MCP client and host agent this server is serving, for ``server_info``.

The MCP ``initialize`` handshake carries ``clientInfo`` — OpenCode sends
``opencode``, Pi sends ``pi``, Claude Code sends ``claude-code``. The low-level
server sets ``request_ctx`` for every request, so a tool reads the connected
client from the current request; outside a request it is ``None`` and the
agent comes from the environment markers alone.
"""
from __future__ import annotations

from mcp.server.lowlevel.server import request_ctx
from silkrein.core.agent_env import agent_info


def client_info() -> dict | None:
    """``{name, version}`` from the MCP ``initialize`` handshake, else ``None``."""
    try:
        ctx = request_ctx.get()
    except LookupError:
        return None
    params = getattr(getattr(ctx, "session", None), "client_params", None)
    info = getattr(params, "clientInfo", None)
    if info is None:
        return None
    return {"name": info.name, "version": info.version}


def info() -> dict:
    """The host agent and its selected model for this server's client."""
    return agent_info(client_info())
