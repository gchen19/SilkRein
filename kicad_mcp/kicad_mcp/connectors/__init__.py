"""Moved to ``silkroute.parts.connectors`` (SR-3092, epic SR-3084).

Every module in this directory is now an alias of its moved file. This package stays a
real one, so ``kicad_mcp.connectors.<module>`` keeps resolving through those aliases
to the one moved module; its names are re-exported from
``silkroute.parts.connectors``, so ``from kicad_mcp.connectors import X``
hands back the same objects.
"""
from silkroute.parts.connectors import *
from silkroute.parts.connectors import __all__

from kicad_mcp import _mirror_package

# Setting or deleting a name here (a monkeypatch) does the same to the moved
# package, so code that reads the name there sees it.
_mirror_package(__name__, "silkroute.parts.connectors")
