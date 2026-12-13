# silkroute: alias of silkroute.server.call_log
"""Moved to ``silkroute.server.call_log`` (SR-3092, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.server import call_log as _impl

sys.modules[__name__] = _impl
