# silkroute: alias of silkroute.core.authoring.impedance_width
"""Moved to ``silkroute.core.authoring.impedance_width`` (SR-3087, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.core.authoring import impedance_width as _impl

sys.modules[__name__] = _impl
