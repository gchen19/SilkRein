# silkrein: alias of silkrein.layout.authoring.pcb.via_pad_shorts
"""Moved to ``silkrein.layout.authoring.pcb.via_pad_shorts`` (SR-3091, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkrein.layout.authoring.pcb import via_pad_shorts as _impl

sys.modules[__name__] = _impl
