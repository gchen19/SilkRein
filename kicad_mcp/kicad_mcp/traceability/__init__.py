"""Moved to ``silkroute.analysis.traceability`` (SR-3092, epic SR-3084).

Every module in this directory is now an alias of its moved file. This package stays a
real one, so ``kicad_mcp.traceability.<module>`` keeps resolving through those aliases
to the one moved module; its names are re-exported from
``silkroute.analysis.traceability``, so ``from kicad_mcp.traceability import X``
hands back the same objects.
"""
import types as _types

from silkroute.analysis import traceability as _impl
from silkroute.analysis.traceability import *
from silkroute.analysis.traceability import __all__

# The old package bound its submodules as attributes (``kicad_mcp.traceability.model``
# and the like) by importing from them; bind the ones the moved package has
# loaded, so attribute access through this name keeps working.
globals().update({_k: _v for _k, _v in vars(_impl).items()
                  if isinstance(_v, _types.ModuleType)
                  and _v.__name__.startswith(_impl.__name__ + ".")})

from kicad_mcp import _mirror_package  # noqa: E402

# Setting or deleting a name here (a monkeypatch) does the same to the moved
# package, so code that reads the name there sees it.
_mirror_package(__name__, "silkroute.analysis.traceability")
