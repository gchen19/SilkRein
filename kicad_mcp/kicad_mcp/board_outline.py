# silkrein: alias of silkrein.core.board_outline
"""Moved to ``silkrein.core.board_outline`` (SR-3088, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkrein.core import board_outline as _impl

sys.modules[__name__] = _impl
