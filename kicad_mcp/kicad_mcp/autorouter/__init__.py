"""Moved to ``silkroute.route.autorouter`` (SR-3089, epic SR-3084).

Every module in this directory is now an alias of its moved file. This package
stays a real one, so ``kicad_mcp.autorouter.<module>`` keeps resolving through
those aliases to the one moved module; its names are re-exported from
``silkroute.route.autorouter``, so ``from kicad_mcp.autorouter import X`` hands back the
same objects (the backend registry included: it is registered once, there).
"""
from silkroute.route.autorouter import *
from silkroute.route.autorouter import __all__

from kicad_mcp import _mirror_package

# Setting or deleting a name here (a monkeypatch) does the same to the moved
# package, so code that reads the name there sees it.
_mirror_package(__name__, "silkroute.route.autorouter")
