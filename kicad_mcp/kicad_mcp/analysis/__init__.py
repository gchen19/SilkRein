"""Moved to ``silkroute.analysis.analysis`` (SR-3092, epic SR-3084).

Every module in this directory is now an alias of its moved file. This package stays a
real one, so ``kicad_mcp.analysis.<module>`` keeps resolving through those aliases
to the one moved module; its names are re-exported from
``silkroute.analysis.analysis``, so ``from kicad_mcp.analysis import X``
hands back the same objects.
"""
# ``annotate`` is both a submodule and the package's function of that name.
# Importing the submodule through this package later would rebind the name to
# the module, so import it first and let the star import bind the function.
import kicad_mcp.analysis.annotate  # isort: skip  (must precede the star import)
from silkroute.analysis.analysis import *
from silkroute.analysis.analysis import __all__

# The old package bound its submodules as attributes (``kicad_mcp.analysis.model``
# and the like) by importing from them; bind the ones the moved package has
# loaded, so attribute access through this name keeps working.
import types as _types

from silkroute.analysis import analysis as _impl

globals().update({_k: _v for _k, _v in vars(_impl).items()
                  if isinstance(_v, _types.ModuleType)
                  and _v.__name__.startswith(_impl.__name__ + ".")})

from kicad_mcp import _mirror_package  # noqa: E402

# Setting or deleting a name here (a monkeypatch) does the same to the moved
# package, so code that reads the name there sees it.
_mirror_package(__name__, "silkroute.analysis.analysis")
