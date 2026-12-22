# silkrein: alias of silkrein.layout.authoring.pcb.decap_underside_score
"""Moved to ``silkrein.layout.authoring.pcb.decap_underside_score`` (SR-3091, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkrein.layout.authoring.pcb import decap_underside_score as _impl

sys.modules[__name__] = _impl
