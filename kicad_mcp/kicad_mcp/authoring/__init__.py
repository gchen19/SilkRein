"""Moved to ``silkroute.authoring.authoring`` (SR-3092, epic SR-3084).

Every module in this directory is now an alias of its moved file. This
package stays a real one, so ``kicad_mcp.authoring.<module>`` keeps resolving
through those aliases to the one moved module. Its names are the moved
package's, so ``from kicad_mcp.authoring import X`` hands back the same
objects, and setting or deleting a name here (a monkeypatch) does the
same to the moved package, so code that reads the name there sees it.
"""

# ``circuit_to_spec`` and ``panelize`` are both submodules and the package's
# functions of those names. Importing a submodule through this package later
# would rebind the name to the module, so import them first and let the star
# import bind the functions.
import kicad_mcp.authoring.circuit_to_spec  # isort: skip  (must precede the star import)
import kicad_mcp.authoring.panelize  # isort: skip  (must precede the star import)
from silkroute.authoring.authoring import *
from silkroute.authoring.authoring import __all__

from silkroute.authoring import authoring as _impl

# The old package also defined names outside ``__all__`` and bound its loaded
# submodules as attributes; bind every one the moved package has, except the
# subpackages that stay legacy packages here (``pcb``, ``recipes``, ...): the
# moved package's own ``pcb`` holds only the toys, and
# ``from kicad_mcp.authoring import pcb`` must hand back this one.
globals().update({_k: _v for _k, _v in vars(_impl).items()
                  if not _k.startswith("__")
                  and _k not in {"pcb", "recipes", "sch", "sch_gd", "templates",
                                 "trace_solver"}})

from kicad_mcp import _mirror_package  # noqa: E402

# Setting or deleting a name here (a monkeypatch) does the same to the moved
# package, so code that reads the name there sees it.
_mirror_package(__name__, "silkroute.authoring.authoring")
