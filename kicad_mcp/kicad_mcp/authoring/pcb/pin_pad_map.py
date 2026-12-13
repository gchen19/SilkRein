# silkroute: alias of silkroute.parts.authoring.pcb.pin_pad_map
"""Moved to ``silkroute.parts.authoring.pcb.pin_pad_map`` (SR-3090, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.parts.authoring.pcb import pin_pad_map as _impl

sys.modules[__name__] = _impl
