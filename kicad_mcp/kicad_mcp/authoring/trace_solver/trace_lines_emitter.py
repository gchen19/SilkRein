# silkroute: alias of silkroute.schematic.authoring.trace_solver.trace_lines_emitter
"""Moved to ``silkroute.schematic.authoring.trace_solver.trace_lines_emitter`` (SR-3090, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.schematic.authoring.trace_solver import trace_lines_emitter as _impl

sys.modules[__name__] = _impl
