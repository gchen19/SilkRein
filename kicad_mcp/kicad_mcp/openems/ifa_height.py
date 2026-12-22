# silkrein: alias of silkrein.em.openems.ifa_height
"""Moved to ``silkrein.em.openems.ifa_height`` (SR-3088, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkrein.em.openems import ifa_height as _impl

sys.modules[__name__] = _impl
