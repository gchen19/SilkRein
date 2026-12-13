"""silkroute.firmware — L2 — firmware handoff: pin maps, pinmux, Zephyr devicetree.

Filled by SR-3092 (step 8 of SR-3084): a moved file keeps its path below the package
(``kicad_mcp/firmware/pinmux.py`` -> ``silkroute/firmware/firmware/pinmux.py``)
and leaves an alias at its old ``kicad_mcp`` path, which stays importable until
v1.0. The pin-function tables (``firmware/pin_functions``) are parts'.
"""
