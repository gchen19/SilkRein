# silkroute: alias of silkroute.route.autorouter._pcbnew_worker
"""Moved to ``silkroute.route.autorouter._pcbnew_worker`` (SR-3089, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.route.autorouter import _pcbnew_worker as _impl

sys.modules[__name__] = _impl
