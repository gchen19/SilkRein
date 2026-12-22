# silkrein: alias of silkrein.parts.authoring.pcb.footprint_graphics
"""Moved to ``silkrein.parts.authoring.pcb.footprint_graphics`` (SR-3092, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkrein.parts.authoring.pcb import footprint_graphics as _impl

sys.modules[__name__] = _impl
