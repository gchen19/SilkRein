# silkroute: alias of silkroute.route.autorouter.isolation_dsn
"""Moved to ``silkroute.route.autorouter.isolation_dsn`` (SR-3089, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.route.autorouter import isolation_dsn as _impl

sys.modules[__name__] = _impl
