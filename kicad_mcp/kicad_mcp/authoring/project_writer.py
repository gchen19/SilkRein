# silkroute: alias of silkroute.core.authoring.project_writer
"""Moved to ``silkroute.core.authoring.project_writer`` (SR-3087, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch
through either name patches the one module.
"""
import sys

from silkroute.core.authoring import project_writer as _impl

sys.modules[__name__] = _impl
