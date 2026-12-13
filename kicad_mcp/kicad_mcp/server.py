# silkroute: alias of silkroute.server.server
"""Moved to ``silkroute.server.server`` (SR-3092, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module. The ``kicad-mcp`` console script
(``kicad_mcp.server:main``) resolves through it to the moved ``main``.
Run as ``python -m kicad_mcp.server``,
it runs the moved module as ``__main__``.
"""
import sys

if __name__ == "__main__":
    import runpy

    runpy.run_module("silkroute.server.server",
                     run_name="__main__", alter_sys=True)
    sys.exit(0)

from silkroute.server import server as _impl

sys.modules[__name__] = _impl
