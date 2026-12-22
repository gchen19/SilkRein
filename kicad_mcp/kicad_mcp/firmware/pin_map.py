# silkrein: alias of silkrein.firmware.firmware.pin_map
"""Moved to ``silkrein.firmware.firmware.pin_map`` (SR-3092, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkrein.firmware.firmware import pin_map as _impl

sys.modules[__name__] = _impl
