# silkrein: alias of silkrein.layout.authoring.pcb.placement_pin_order
"""Moved to ``silkrein.layout.authoring.pcb.placement_pin_order`` (SR-3091, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkrein.layout.authoring.pcb import placement_pin_order as _impl

sys.modules[__name__] = _impl
