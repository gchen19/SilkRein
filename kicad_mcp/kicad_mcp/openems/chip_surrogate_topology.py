# silkroute: alias of silkroute.em.openems.chip_surrogate_topology
"""Moved to ``silkroute.em.openems.chip_surrogate_topology`` (SR-3088, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.em.openems import chip_surrogate_topology as _impl

sys.modules[__name__] = _impl
