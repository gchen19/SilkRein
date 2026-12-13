# silkroute: alias of silkroute.schematic.authoring.sch_gd.verification.on_grid
"""Moved to ``silkroute.schematic.authoring.sch_gd.verification.on_grid`` (SR-3090, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.schematic.authoring.sch_gd.verification import on_grid as _impl

sys.modules[__name__] = _impl
