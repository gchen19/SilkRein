# silkrein: alias of silkrein.parts.authoring.pcb.static_bodies
"""Moved to ``silkrein.parts.authoring.pcb.static_bodies`` (SR-3090, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkrein.parts.authoring.pcb import static_bodies as _impl

sys.modules[__name__] = _impl
