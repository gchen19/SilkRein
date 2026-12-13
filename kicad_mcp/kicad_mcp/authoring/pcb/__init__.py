"""Moved to ``silkroute.layout.authoring.pcb`` (SR-3091, epic SR-3084).

Every module in this directory is now an alias of its moved file, except the
toy boards (``toys``), which are authoring and stay here. This package stays a
real one, so ``kicad_mcp.authoring.pcb.<module>`` keeps resolving through those
aliases to the one moved module; its names are re-exported from
``silkroute.layout.authoring.pcb``, so ``from kicad_mcp.authoring.pcb import X``
hands back the same objects.
"""
from silkroute.layout.authoring.pcb import *

from kicad_mcp import _mirror_package

# Setting or deleting a name here (a monkeypatch) does the same to the moved
# package, so code that reads the name there sees it.
_mirror_package(__name__, "silkroute.layout.authoring.pcb")
