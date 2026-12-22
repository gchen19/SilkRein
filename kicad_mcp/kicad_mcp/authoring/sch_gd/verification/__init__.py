"""Moved to ``silkrein.schematic.authoring.sch_gd.verification`` (SR-3090, epic SR-3084).

Every module in this directory is now an alias of its moved file. This package stays a
real one, so ``kicad_mcp.authoring.sch_gd.verification.<module>`` keeps resolving
through those aliases to the one moved module; its names are re-exported from
``silkrein.schematic.authoring.sch_gd.verification``, so ``from
kicad_mcp.authoring.sch_gd.verification import X`` hands back the same objects.
"""
from silkrein.schematic.authoring.sch_gd.verification import *
from silkrein.schematic.authoring.sch_gd.verification import __all__

from kicad_mcp import _mirror_package

# Setting or deleting a name here (a monkeypatch) does the same to the moved
# package, so code that reads the name there sees it.
_mirror_package(__name__, "silkrein.schematic.authoring.sch_gd.verification")
