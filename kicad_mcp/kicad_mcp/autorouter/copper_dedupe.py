# silkrein: alias of silkrein.route.autorouter.copper_dedupe
"""Moved to ``silkrein.route.autorouter.copper_dedupe`` (SR-3089, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkrein.route.autorouter import copper_dedupe as _impl

sys.modules[__name__] = _impl
