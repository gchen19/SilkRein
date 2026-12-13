"""silkroute.analysis — L1 — PDN, impedance, IBIS, SPICE, thermal, reliability and traceability.

Filled one module at a time by the steps of SR-3084 (first by SR-3088, which moved
what the openEMS package needs): a moved file keeps its path below the package
(``kicad_mcp/analysis/pdn.py`` -> ``silkroute/analysis/analysis/pdn.py``)
and leaves an alias at its old ``kicad_mcp`` path. What has not moved yet still
lives in ``kicad_mcp`` at the paths ``.github/layer_ratchet.py`` maps here.
"""
