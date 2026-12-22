# silkrein: alias of silkrein.layout.authoring.pcb.bga_escape_build
"""Moved to ``silkrein.layout.authoring.pcb.bga_escape_build`` (SR-3091, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkrein.layout.authoring.pcb import bga_escape_build as _impl

sys.modules[__name__] = _impl
