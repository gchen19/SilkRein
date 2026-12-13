"""Moved to ``silkroute.layout.authoring.recipes`` (SR-3091, epic SR-3084).

Every module in this directory is now an alias of its moved file, except the
best-of-N sweeps and the recipe extractor (``place_best``, ``place_nuisance``,
``recipe_extractor``), which are authoring and stay here. This package stays a
real one, so ``kicad_mcp.authoring.recipes.<module>`` keeps resolving through
those aliases to the one moved module; its names are re-exported from
``silkroute.layout.authoring.recipes``, so
``from kicad_mcp.authoring.recipes import X`` hands back the same objects.
"""
from silkroute.layout.authoring.recipes import *
from silkroute.layout.authoring.recipes import __all__

from kicad_mcp import _mirror_package

# Setting or deleting a name here (a monkeypatch) does the same to the moved
# package, so code that reads the name there sees it.
_mirror_package(__name__, "silkroute.layout.authoring.recipes")
