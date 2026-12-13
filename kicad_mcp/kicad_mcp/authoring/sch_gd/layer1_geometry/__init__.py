"""Moved to ``silkroute.schematic.authoring.sch_gd.layer1_geometry`` (SR-3090, epic SR-3084).

Every module in this directory is now an alias of its moved file. This package stays a
real one, so ``kicad_mcp.authoring.sch_gd.layer1_geometry.<module>`` keeps resolving
through those aliases to the one moved module; its names are re-exported from
``silkroute.schematic.authoring.sch_gd.layer1_geometry``, so ``from
kicad_mcp.authoring.sch_gd.layer1_geometry import X`` hands back the same objects.
"""
from silkroute.schematic.authoring.sch_gd.layer1_geometry import *
from silkroute.schematic.authoring.sch_gd.layer1_geometry import __all__

from kicad_mcp import _mirror_package

# Setting or deleting a name here (a monkeypatch) does the same to the moved
# package, so code that reads the name there sees it.
_mirror_package(__name__, "silkroute.schematic.authoring.sch_gd.layer1_geometry")
