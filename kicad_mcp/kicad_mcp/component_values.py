# silkroute: alias of silkroute.core.component_values
"""Moved to ``silkroute.core.component_values`` (SR-3087, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch
through either name patches the one module.
"""
import sys

from silkroute.core import component_values as _impl

sys.modules[__name__] = _impl
