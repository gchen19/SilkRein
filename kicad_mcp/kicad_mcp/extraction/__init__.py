"""Moved to ``silkroute.parts.extraction`` (SR-3092, epic SR-3084).

Every module in this directory is now an alias of its moved file. This package stays a
real one, so ``kicad_mcp.extraction.<module>`` keeps resolving through those aliases
to the one moved module; its names are re-exported from
``silkroute.parts.extraction``, so ``from kicad_mcp.extraction import X``
hands back the same objects.
"""
# ``generate_part`` is a submodule the package shadows with a same-named function:
# load it first, so a later ``import kicad_mcp.extraction.generate_part`` finds it loaded
# and does not rebind the package attribute over the function
import kicad_mcp.extraction.generate_part  # isort: skip  (must precede the star import)
from silkroute.parts.extraction import *
from silkroute.parts.extraction import __all__

from kicad_mcp import _mirror_package

# Setting or deleting a name here (a monkeypatch) does the same to the moved
# package, so code that reads the name there sees it.
_mirror_package(__name__, "silkroute.parts.extraction")
