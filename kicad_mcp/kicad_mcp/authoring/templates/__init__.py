"""Moved to ``silkroute.authoring.authoring.templates`` (SR-3092, epic SR-3084).

Every module in this directory is now an alias of its moved file. This
package stays a real one, so ``kicad_mcp.authoring.templates.<module>`` keeps resolving
through those aliases to the one moved module. Its names are the moved
package's, so ``from kicad_mcp.authoring.templates import X`` hands back the same
objects, and setting or deleting a name here (a monkeypatch) does the
same to the moved package, so code that reads the name there sees it.
"""
from silkroute.authoring.authoring.templates import *
from silkroute.authoring.authoring.templates import __all__

from silkroute.authoring.authoring import templates as _impl

# The old package also defined names outside ``__all__`` and bound its loaded
# submodules as attributes; bind every one the moved package has.
globals().update({_k: _v for _k, _v in vars(_impl).items()
                  if not _k.startswith("__")})

from kicad_mcp import _mirror_package  # noqa: E402

# Setting or deleting a name here (a monkeypatch) does the same to the moved
# package, so code that reads the name there sees it.
_mirror_package(__name__, "silkroute.authoring.authoring.templates")
