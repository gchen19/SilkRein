"""silkrein.core — L0 — KiCad file I/O, kicad-cli, DRC, the circuit spec model and board parsing.

Filled one module at a time by SR-3087: a moved file keeps its path below the
package (``kicad_mcp/authoring/ratings.py`` -> ``silkrein/core/authoring/ratings.py``)
and leaves an alias at its old ``kicad_mcp`` path. What has not moved yet still
lives in ``kicad_mcp`` at the paths ``.github/layer_ratchet.py`` maps to core.
"""
from .legacy_env import adopt_legacy_env as _adopt_legacy_env

_adopt_legacy_env()
