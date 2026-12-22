# silkrein: alias of silkrein.authoring.authoring.project_builder_options
"""Moved to ``silkrein.authoring.authoring.project_builder_options`` (SR-3092, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkrein.authoring.authoring import project_builder_options as _impl

sys.modules[__name__] = _impl
