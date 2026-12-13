# silkroute: alias of silkroute.parts.datasheets.isolation_table
"""Moved to ``silkroute.parts.datasheets.isolation_table`` (SR-3092, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.parts.datasheets import isolation_table as _impl

sys.modules[__name__] = _impl
