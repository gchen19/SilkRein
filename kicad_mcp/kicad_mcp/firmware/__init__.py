"""Moved to ``silkroute.firmware.firmware`` (SR-3092, epic SR-3084).

Every module in this directory is now an alias of its moved file. This package stays a
real one, so ``kicad_mcp.firmware.<module>`` keeps resolving through those aliases
to the one moved module; its names are re-exported from
``silkroute.firmware.firmware``, so ``from kicad_mcp.firmware import X``
hands back the same objects.
"""
from silkroute.firmware import firmware as _impl
from silkroute.firmware.firmware import *
from silkroute.firmware.firmware import __all__

# The old package also defined names outside ``__all__`` and bound its loaded
# submodules as attributes; bind every one the moved package has, so
# ``from kicad_mcp.firmware import X`` and ``kicad_mcp.firmware.<module>`` keep working.
globals().update({_k: _v for _k, _v in vars(_impl).items()
                  if not _k.startswith("__")})

from kicad_mcp import _mirror_package  # noqa: E402

# Setting or deleting a name here (a monkeypatch) does the same to the moved
# package, so code that reads the name there sees it.
_mirror_package(__name__, "silkroute.firmware.firmware")
