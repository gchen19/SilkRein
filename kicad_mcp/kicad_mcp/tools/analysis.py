# silkroute: alias of silkroute.server.tools.analysis
"""Moved to ``silkroute.server.tools.analysis`` (SR-3092, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.server.tools import analysis as _impl

sys.modules[__name__] = _impl
