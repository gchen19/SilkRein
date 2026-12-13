# silkroute: alias of silkroute.layout.authoring.recipes.datasheet_intent
"""Moved to ``silkroute.layout.authoring.recipes.datasheet_intent`` (SR-3091, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.layout.authoring.recipes import datasheet_intent as _impl

sys.modules[__name__] = _impl
