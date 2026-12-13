# silkroute: alias of silkroute.layout.authoring.pcb.route_feedback_accept
"""Moved to ``silkroute.layout.authoring.pcb.route_feedback_accept`` (SR-3091, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
Run as ``python -m kicad_mcp.authoring.pcb.route_feedback_accept``,
it runs the moved module as ``__main__``.
"""
import sys

if __name__ == "__main__":
    import runpy

    runpy.run_module("silkroute.layout.authoring.pcb.route_feedback_accept",
                     run_name="__main__", alter_sys=True)
    sys.exit(0)

from silkroute.layout.authoring.pcb import route_feedback_accept as _impl

sys.modules[__name__] = _impl
