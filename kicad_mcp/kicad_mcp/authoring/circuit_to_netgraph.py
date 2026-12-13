# silkroute: alias of silkroute.analysis.authoring.circuit_to_netgraph
"""Moved to ``silkroute.analysis.authoring.circuit_to_netgraph`` (SR-3091, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.analysis.authoring import circuit_to_netgraph as _impl

sys.modules[__name__] = _impl
