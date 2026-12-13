# silkroute: alias of silkroute.parts.footprints.digikey_parametric
"""Moved to ``silkroute.parts.footprints.digikey_parametric`` (SR-3090, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.parts.footprints import digikey_parametric as _impl

sys.modules[__name__] = _impl
