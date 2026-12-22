# silkrein: alias of silkrein.schematic.authoring.sch.placement.force_directed
"""Moved to ``silkrein.schematic.authoring.sch.placement.force_directed`` (SR-3090, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkrein.schematic.authoring.sch.placement import force_directed as _impl

sys.modules[__name__] = _impl
