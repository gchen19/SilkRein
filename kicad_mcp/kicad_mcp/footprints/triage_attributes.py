# silkroute: alias of silkroute.parts.footprints.triage_attributes
"""Moved to ``silkroute.parts.footprints.triage_attributes`` (SR-3090, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.parts.footprints import triage_attributes as _impl

sys.modules[__name__] = _impl
