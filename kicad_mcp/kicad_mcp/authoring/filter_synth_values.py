# silkroute: alias of silkroute.analysis.authoring.filter_synth_values
"""Moved to ``silkroute.analysis.authoring.filter_synth_values`` (SR-3088, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkroute.analysis.authoring import filter_synth_values as _impl

sys.modules[__name__] = _impl
