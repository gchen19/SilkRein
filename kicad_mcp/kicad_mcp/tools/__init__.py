"""Moved to ``silkrein.server.tools`` (SR-3092, epic SR-3084).

Every module in this directory is now an alias of its moved file. This package stays a
real one, so ``kicad_mcp.tools.<module>`` keeps resolving through those aliases
to the one moved module; its names are re-exported from
``silkrein.server.tools``, so ``from kicad_mcp.tools import X``
hands back the same objects.
"""
from silkrein.server.tools import *

from kicad_mcp import _mirror_package

# Setting or deleting a name here (a monkeypatch) does the same to the moved
# package, so code that reads the name there sees it.
_mirror_package(__name__, "silkrein.server.tools")
