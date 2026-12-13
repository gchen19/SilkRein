# silkroute: alias of silkroute.firmware.firmware.series_walk
"""Moved to ``silkroute.firmware.firmware.series_walk`` (SR-3092, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.firmware.firmware import series_walk as _impl

sys.modules[__name__] = _impl
