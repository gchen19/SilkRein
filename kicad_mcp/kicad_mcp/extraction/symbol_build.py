# silkrein: alias of silkrein.parts.extraction.symbol_build
"""Moved to ``silkrein.parts.extraction.symbol_build`` (SR-3092, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkrein.parts.extraction import symbol_build as _impl

sys.modules[__name__] = _impl
