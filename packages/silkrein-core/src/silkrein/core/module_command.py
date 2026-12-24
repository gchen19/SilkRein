"""The ``python -m …`` line that works in the install that is running (#638).

A venv holding the ``silkrein-*`` packages runs ``python -m silkrein.parts.threed``.
One made with ``pip install -e kicad_mcp`` cannot: there the packages are importable
only after ``kicad_mcp`` has put them on ``sys.path``, so the same tool is
``python -m kicad_mcp.threed``. Anything that tells a user what to type goes
through here. It goes away with the ``kicad_mcp`` aliases.
"""
from __future__ import annotations

import sys


def python_m(module: str) -> str:
    """``python -m <module>``, by its old name where only that one runs.

    ``module`` is the real one, ``silkrein.<package>.<path>``.
    """
    if "kicad_mcp" in sys.modules:
        module = "kicad_mcp." + module.split(".", 2)[2]
    return f"python -m {module}"
