"""The real kicad_mcp server plus two stub tools, for the SR-2257 stdio-guard
tests. Spawned as a subprocess so the transport is a REAL fd 1 — the thing
the guard is about. Not a test module (leading underscore)."""
import time
from pathlib import Path

import kicad_mcp.server as server  # wraps mcp.tool before the stubs register
from kicad_mcp import mcp_app
from kicad_mcp.openems.health import _redirect_fds_to


@mcp_app.mcp.tool()
def stub_solve(seconds: float, log_path: str) -> dict:
    """Sleep with fds 1/2 redirected into ``log_path`` — the shape of
    ``run_engine_logged`` around ``fdtd.Run``."""
    with _redirect_fds_to(Path(log_path)):
        time.sleep(seconds)
    return {"ok": True, "slept_s": seconds}


@mcp_app.mcp.tool()
def stub_ping() -> dict:
    """A 1 ms reply — the ``openems_status`` of the recorded run."""
    return {"ok": True, "pong": time.time()}


if __name__ == "__main__":
    server.main()
