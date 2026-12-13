# silkroute: alias of silkroute.analysis.analysis.enable_tree
"""Moved to ``silkroute.analysis.analysis.enable_tree`` (SR-3092, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.analysis.analysis import enable_tree as _impl

sys.modules[__name__] = _impl
