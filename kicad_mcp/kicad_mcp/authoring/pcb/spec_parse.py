# silkroute: alias of silkroute.parts.authoring.pcb.spec_parse
"""Moved to ``silkroute.parts.authoring.pcb.spec_parse`` (SR-3090, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.parts.authoring.pcb import spec_parse as _impl

sys.modules[__name__] = _impl
