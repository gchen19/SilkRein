# silkrein: alias of silkrein.authoring.review.cli_result
"""Moved to ``silkrein.authoring.review.cli_result`` (SR-3092, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkrein.authoring.review import cli_result as _impl

sys.modules[__name__] = _impl
