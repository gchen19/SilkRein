# silkroute: alias of silkroute.schematic.authoring.sch_gd.layer2_templates.por_rc
"""Moved to ``silkroute.schematic.authoring.sch_gd.layer2_templates.por_rc`` (SR-3090, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.schematic.authoring.sch_gd.layer2_templates import por_rc as _impl

sys.modules[__name__] = _impl
