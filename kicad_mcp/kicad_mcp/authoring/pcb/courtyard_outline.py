# silkroute: alias of silkroute.layout.authoring.pcb.courtyard_outline
"""Moved to ``silkroute.layout.authoring.pcb.courtyard_outline`` (SR-3091, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.layout.authoring.pcb import courtyard_outline as _impl

sys.modules[__name__] = _impl
