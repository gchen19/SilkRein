# silkroute: alias of silkroute.core.authoring.netlist_partition
"""Moved to ``silkroute.core.authoring.netlist_partition`` (SR-3090, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.core.authoring import netlist_partition as _impl

sys.modules[__name__] = _impl
