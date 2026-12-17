"""Moved to ``silkroute.core.board_load_check`` (#107), so the fab and layout
packages can ask KiCad to load the boards they write.

This name stays importable: importing it hands back the moved module itself, so
both names are the same module object, and a monkeypatch through either name
patches the one module (the verdict cache ``_SEEN`` included).
"""
import sys

from silkroute.core import board_load_check as _impl

sys.modules[__name__] = _impl
