# silkroute: alias of silkroute.authoring.authoring.spec_schematic_identity
"""Moved to ``silkroute.authoring.authoring.spec_schematic_identity`` (SR-3092, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.authoring.authoring import spec_schematic_identity as _impl

sys.modules[__name__] = _impl
