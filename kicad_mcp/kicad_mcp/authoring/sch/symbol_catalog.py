# silkroute: alias of silkroute.parts.authoring.sch.symbol_catalog
"""Moved to ``silkroute.parts.authoring.sch.symbol_catalog`` (SR-3090, SR-3091, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.parts.authoring.sch import symbol_catalog as _impl

sys.modules[__name__] = _impl
