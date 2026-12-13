# silkroute: alias of silkroute.authoring.authoring.circuit_to_spec
"""Moved to ``silkroute.authoring.authoring.circuit_to_spec`` (SR-3092, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

# The package binds its function ``circuit_to_spec`` over this submodule's name,
# so take the module from sys.modules rather than as a package attribute.
import silkroute.authoring.authoring.circuit_to_spec  # noqa: F401  (read back from sys.modules)

sys.modules[__name__] = sys.modules["silkroute.authoring.authoring.circuit_to_spec"]
