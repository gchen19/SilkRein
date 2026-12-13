# silkroute: alias of silkroute.parts.extraction.pin_limits_run
"""Moved to ``silkroute.parts.extraction.pin_limits_run`` (SR-3092, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
Run as ``python -m kicad_mcp.extraction.pin_limits_run``,
it runs the moved module as ``__main__``.
"""
import sys

if __name__ == "__main__":
    import runpy

    runpy.run_module("silkroute.parts.extraction.pin_limits_run",
                     run_name="__main__", alter_sys=True)
    sys.exit(0)

from silkroute.parts.extraction import pin_limits_run as _impl

sys.modules[__name__] = _impl
