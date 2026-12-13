# silkroute: alias of silkroute.parts.library_server.__main__
"""Moved to ``silkroute.parts.library_server.__main__`` (SR-3092, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module. Run as ``python -m kicad_mcp.library_server``, it
runs the moved module's ``main``.
"""
import sys

from silkroute.parts.library_server import __main__ as _impl

if __name__ == "__main__":
    sys.exit(_impl.main())
sys.modules[__name__] = _impl
