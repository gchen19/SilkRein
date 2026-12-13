# silkroute: alias of silkroute.analysis.analysis.thermal_geometry
"""Moved to ``silkroute.analysis.analysis.thermal_geometry`` (SR-3091, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.analysis.analysis import thermal_geometry as _impl

sys.modules[__name__] = _impl
