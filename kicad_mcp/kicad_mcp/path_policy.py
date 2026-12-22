# silkrein: alias of silkrein.core.path_policy
"""Moved to ``silkrein.core.path_policy`` (SR-3087, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkrein.core import path_policy as _impl

sys.modules[__name__] = _impl
