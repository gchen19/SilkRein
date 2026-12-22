# silkrein: alias of silkrein.analysis.analysis.annotate
"""Moved to ``silkrein.analysis.analysis.annotate`` (SR-3088, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

# The package binds its function ``annotate`` over this submodule's name, so
# take the module from sys.modules rather than as a package attribute.
import silkrein.analysis.analysis.annotate  # noqa: F401  (read back from sys.modules)

sys.modules[__name__] = sys.modules["silkrein.analysis.analysis.annotate"]
