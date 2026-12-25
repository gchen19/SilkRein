"""MCP tools — runtime.

Split out of ``server.py`` in SR-604; the bodies moved verbatim. Importing this
module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from silkrein.server.mcp_app import (
    mcp,
    threading,
)


@mcp.tool()
def inspect_checkpoint(slug_or_part_number: str) -> dict:
    """Return the full extraction checkpoint JSON for a part.

    Resolution: tries ``<slug>.extraction.json`` first (direct filename
    match), then falls back to scanning checkpoints for one whose
    ``extraction.part_number`` matches. Returns the entire payload:
    extraction (with merged BGA pinout pins[] when the BGA second pass
    fired), token metrics, and any ``pinout_pass`` sub-result.

    Useful for: debugging a previous extraction's output, auditing what
    a tier-1 hit will replay, or comparing two checkpoints when the
    extractor's behavior changes between runs.
    """
    from silkrein.parts.extraction import inspect_checkpoint as _inspect
    return _inspect(slug_or_part_number)


@mcp.tool()
def start_library_server(
    library_dir: str,
    host: str = "127.0.0.1",
    port: int = 8088,
    token: Optional[str] = None,
) -> dict:
    """Start a KiCad HTTP-library server pointing at ``library_dir``.

    Exposes parts registered in ``<library_dir>/catalog.json`` to KiCad's
    library browser via the HTTP-library protocol. Once running, every
    ``generate_part`` call with ``library_dir=<this dir>`` adds the
    generated part to the shared on-disk library and the HTTP catalog;
    KiCad's symbol chooser picks them up on its next refresh.

    The server runs in a background thread of the MCP process — when the
    MCP server stops, this server stops too. For long-lived deployments
    use the standalone CLI: ``python -m silkrein.parts.library_server serve``.

    Returns ``{ok, url, library_dir, install_help}`` — ``install_help`` is
    the human-readable text the user should paste into KiCad's Manage
    Symbol/Footprint Libraries dialogs (only needs to be done once).
    """
    from silkrein.parts.library_server import (
        PartsHttpServer,
        build_install_plan,
        emit_install_help,
    )

    out_dir = Path(library_dir).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)

    # Stash the server instance on the module so a follow-up
    # stop_library_server can find it.  Multi-server is out-of-scope for
    # V1 — calling start a second time stops the first. The lock serializes
    # start/stop so a concurrent offloaded call (issue SR-244) can't leak or
    # double-stop the handle.
    global _library_server  # type: ignore[name-defined]
    with _library_server_lock:
        if "_library_server" in globals() and _library_server is not None:
            _library_server.stop()
        _library_server = PartsHttpServer(
            library_dir=out_dir, host=host, port=port, token=token,
        )
        _library_server.start()
        url = _library_server.url
    plan = build_install_plan(out_dir, server_url=url, token=token)
    return {
        "ok": True,
        "url": url,
        "library_dir": str(out_dir),
        "httplib_config_path": str(plan.httplib_path),
        "install_help": emit_install_help(plan),
    }


@mcp.tool()
def stop_library_server() -> dict:
    """Stop the HTTP-library server started by ``start_library_server``."""
    global _library_server  # type: ignore[name-defined]
    with _library_server_lock:
        if "_library_server" not in globals() or _library_server is None:
            return {"ok": False, "error": "no library server is running"}
        url = _library_server.url
        _library_server.stop()
        _library_server = None
    return {"ok": True, "url": url}


_library_server = None  # set by start_library_server
_library_server_lock = threading.Lock()


