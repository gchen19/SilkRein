"""KiCad HTTP-library server (KiCad 8+ spec).

Exposes ``generate_part``'s on-disk output to KiCad's library browser
via the HTTP-library protocol so generated parts appear in KiCad's
symbol chooser without manual library-table edits.

Two pieces:
  - :mod:`.catalog` — JSON-backed registry of parts. ``register_part()``
    is called by ``generate_part`` after a successful build.
  - :mod:`.server` — :class:`PartsHttpServer` implements the four read-only
    GET endpoints KiCad expects. Uses stdlib ``http.server`` (no FastAPI
    dep) since the surface is small.

KiCad HTTP libraries are **metadata-only** — they don't ship symbol /
footprint bodies. The user still needs ``sym-lib-table`` and ``fp-lib-table``
rows pointing at the shared on-disk ``kicad_mcp_generated.kicad_sym``
and ``kicad_mcp_generated.pretty/`` that ``generate_part`` writes to.
``installer.emit_install_help()`` prints the exact rows to add.

Quick start:

  >>> from kicad_mcp.library_server import PartsHttpServer
  >>> with PartsHttpServer(library_dir="~/kicad_mcp_library", port=8088) as s:
  ...     print(s.url)  # add to .kicad_httplib's root_url
  ...     input("Press enter to stop")
"""
from silkroute.parts.library_server.catalog import (
    CATALOG_FILENAME,
    CATALOG_SCHEMA_VERSION,
    DEFAULT_LIBRARY_NAME,
    Catalog,
    CatalogEntry,
    register_part,
)
from silkroute.parts.library_server.installer import (
    InstallPlan,
    build_install_plan,
    emit_install_help,
    write_httplib_config,
)
from silkroute.parts.library_server.server import (
    API_VERSION,
    PartsHttpServer,
    ServerConfig,
)

__all__ = [
    "API_VERSION",
    "CATALOG_FILENAME",
    "CATALOG_SCHEMA_VERSION",
    "Catalog",
    "CatalogEntry",
    "DEFAULT_LIBRARY_NAME",
    "InstallPlan",
    "PartsHttpServer",
    "ServerConfig",
    "build_install_plan",
    "emit_install_help",
    "register_part",
    "write_httplib_config",
]
