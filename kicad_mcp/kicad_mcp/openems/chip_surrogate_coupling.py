# silkroute: alias of silkroute.em.openems.chip_surrogate_coupling
"""Moved to ``silkroute.em.openems.chip_surrogate_coupling`` (SR-3088, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.em.openems import chip_surrogate_coupling as _impl

sys.modules[__name__] = _impl
