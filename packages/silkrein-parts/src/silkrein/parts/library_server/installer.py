"""Helpers for setting up the KiCad side of the HTTP library workflow.

KiCad needs three things to consume our generated parts:

  1. A ``.kicad_httplib`` config file pointing at the running server.
  2. A ``sym-lib-table`` row of type ``HTTP`` referencing that file.
  3. ``sym-lib-table`` + ``fp-lib-table`` rows of type ``KiCad`` pointing
     at the shared on-disk ``.kicad_sym`` + ``.pretty`` directories that
     our server's catalog references via ``symbolIdStr``.

This module emits (1) and prints copy-pasteable text for (2) + (3). It
doesn't auto-edit the user's lib-table files — those live in
``~/.config/kicad/<ver>/sym-lib-table`` or per-project, and silently
editing them would surprise the user. The user pastes once and is done.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from silkrein.core import sexpr
from silkrein.core.module_command import python_m
from silkrein.parts.library_server.catalog import DEFAULT_LIBRARY_NAME


@dataclass
class InstallPlan:
    """Bundle of files + lib-table text the user needs to wire up KiCad."""
    httplib_path: Path
    sym_lib_table_row: str
    fp_lib_table_row: str
    httplib_lib_table_row: str
    library_dir: Path
    library_name: str
    server_url: str


def write_httplib_config(
    out_path: Path | str,
    *,
    server_url: str,
    name: str = "kicad-mcp generated parts",
    description: str = "Parts emitted by kicad-mcp.generate_part",
    token: Optional[str] = None,
    timeout_parts_seconds: int = 60,
    timeout_categories_seconds: int = 600,
) -> Path:
    """Emit the ``.kicad_httplib`` JSON config KiCad expects.

    ``server_url`` should be the base URL of the running
    :class:`PartsHttpServer` — typically ``http://127.0.0.1:8088``. The
    URL is stored verbatim; agents on different machines than the server
    need to use the server's network-reachable URL, not localhost.

    Per the KiCad spec, this file's schema is fixed: ``meta.version``,
    ``name``, ``description``, and ``source`` with ``type=REST_API``.
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    source: dict = {
        "type": "REST_API",
        "api_version": "v1",
        "root_url": server_url,
        "timeout_parts_seconds": timeout_parts_seconds,
        "timeout_categories_seconds": timeout_categories_seconds,
    }
    if token:
        source["token"] = token
    payload = {
        "meta": {"version": 1.0},
        "name": name,
        "description": description,
        "source": source,
    }
    out_path.write_text(json.dumps(payload, indent=2) + "\n")
    return out_path


def build_install_plan(
    library_dir: Path | str,
    *,
    server_url: str,
    library_name: str = DEFAULT_LIBRARY_NAME,
    token: Optional[str] = None,
) -> InstallPlan:
    """Compute the file paths + lib-table rows the user needs to wire up.

    Writes the ``.kicad_httplib`` to ``<library_dir>/kicad_mcp.kicad_httplib``;
    returns lib-table row text for the user to paste into their KiCad
    library tables. Doesn't modify any user-owned files.
    """
    library_dir = Path(library_dir).resolve()
    httplib_path = library_dir / "kicad_mcp.kicad_httplib"
    write_httplib_config(httplib_path, server_url=server_url, token=token)

    sym_lib = library_dir / f"{library_name}.kicad_sym"
    fp_lib = library_dir / f"{library_name}.pretty"

    sym_row = (
        f'(lib (name "{sexpr.escape(library_name)}") (type "KiCad") '
        f'(uri "{sexpr.escape(sym_lib)}") (options "") '
        '(descr "Shared symbol library written by kicad-mcp"))'
    )
    fp_row = (
        f'(lib (name "{sexpr.escape(library_name)}") (type "KiCad") '
        f'(uri "{sexpr.escape(fp_lib)}") (options "") '
        '(descr "Shared footprint library written by kicad-mcp"))'
    )
    httplib_row = (
        f'(lib (name "kicad_mcp_http") (type "HTTP") '
        f'(uri "{sexpr.escape(httplib_path)}") (options "") '
        '(descr "kicad-mcp HTTP catalog"))'
    )
    return InstallPlan(
        httplib_path=httplib_path,
        sym_lib_table_row=sym_row,
        fp_lib_table_row=fp_row,
        httplib_lib_table_row=httplib_row,
        library_dir=library_dir,
        library_name=library_name,
        server_url=server_url,
    )


def emit_install_help(plan: InstallPlan) -> str:
    """Human-readable installation instructions matching ``plan``.

    Returned as a string so the caller can ``print()`` it (CLI) or surface
    it via an MCP tool response. Tells the user exactly which KiCad menu
    path to open and exactly what to paste.
    """
    return f"""\
KiCad HTTP library install (one-time per KiCad project or globally):

1. Symbol library table — KiCad menu: Preferences → Manage Symbol Libraries

   Add this row (under the "Global Libraries" or "Project Specific Libraries"
   tab depending on whether you want this everywhere or just for one project):

     {plan.sym_lib_table_row}

   AND this row (the HTTP catalog itself):

     {plan.httplib_lib_table_row}

2. Footprint library table — KiCad menu: Preferences → Manage Footprint
   Libraries

   Add this row:

     {plan.fp_lib_table_row}

3. Start the server (in a separate terminal, or as a background process):

     {python_m('silkrein.parts.library_server')} serve --library-dir {plan.library_dir}

   Server runs at {plan.server_url}.

That's it. Every kicad_mcp.generate_part call with library_dir={plan.library_dir!s}
will write its symbol + footprint to the shared library and register the part
in the catalog at {plan.library_dir / 'catalog.json'}. KiCad's symbol chooser
will pick them up on its next refresh (TTL: 60 s for parts, 600 s for
categories).
"""


__all__ = [
    "InstallPlan",
    "build_install_plan",
    "emit_install_help",
    "write_httplib_config",
]
