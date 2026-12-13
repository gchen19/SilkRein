# silkroute: alias of silkroute.schematic.authoring.sch_gd.verification.corpus_render
"""Moved to ``silkroute.schematic.authoring.sch_gd.verification.corpus_render`` (SR-3090, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
Run as ``python -m kicad_mcp.authoring.sch_gd.verification.corpus_render``,
it runs the moved module as ``__main__``.
"""
import sys

if __name__ == "__main__":
    import runpy

    runpy.run_module("silkroute.schematic.authoring.sch_gd.verification.corpus_render",
                     run_name="__main__", alter_sys=True)
    sys.exit(0)

from silkroute.schematic.authoring.sch_gd.verification import corpus_render as _impl

sys.modules[__name__] = _impl
