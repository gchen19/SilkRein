# silkroute: alias of silkroute.parts.extraction.generate_part
"""Moved to ``silkroute.parts.extraction.generate_part`` (SR-3092, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

import silkroute.parts.extraction.generate_part  # noqa: F401  (read back from sys.modules)

# the package re-exports a same-named function over the submodule, so the
# module is taken from sys.modules rather than by attribute
sys.modules[__name__] = sys.modules["silkroute.parts.extraction.generate_part"]
