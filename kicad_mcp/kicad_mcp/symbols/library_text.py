# silkroute: alias of silkroute.parts.symbols.library_text
"""Moved to ``silkroute.parts.symbols.library_text`` (SR-3090, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.parts.symbols import library_text as _impl

sys.modules[__name__] = _impl
