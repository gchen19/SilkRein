# silkroute: alias of silkroute.schematic.schematic_rename_project
"""Moved to ``silkroute.schematic.schematic_rename_project`` (SR-3090, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.schematic import schematic_rename_project as _impl

sys.modules[__name__] = _impl
