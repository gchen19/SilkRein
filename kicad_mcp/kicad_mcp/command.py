"""The console scripts of this distribution: ``silkrein`` and the old ``kicad-mcp`` (#875).

Importing ``kicad_mcp`` puts the ``silkrein-*`` packages of this checkout on the path; the
command itself is :mod:`silkrein.server.command`. ``kicad_mcp.server:main`` still starts
the server.
"""
from silkrein.server.command import main

__all__ = ["main"]
