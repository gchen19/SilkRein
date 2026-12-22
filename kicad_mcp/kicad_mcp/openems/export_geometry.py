# silkrein: alias of silkrein.em.openems.export_geometry
"""Moved to ``silkrein.em.openems.export_geometry`` (SR-3088, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkrein.em.openems import export_geometry as _impl

sys.modules[__name__] = _impl
