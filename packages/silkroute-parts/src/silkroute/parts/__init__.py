"""silkroute.parts — L1 — footprints, symbols, connectors, 3D models, datasheets and part data.

Filled one module at a time by the steps of SR-3084 (first by SR-3088, which moved
what the openEMS package needs, then by SR-3090, which moved what the schematic
engine needs): a moved file keeps its path below the package
(``kicad_mcp/footprints/antenna_catalog.py`` -> ``silkroute/parts/footprints/antenna_catalog.py``)
and leaves an alias at its old ``kicad_mcp`` path. What has not moved yet still
lives in ``kicad_mcp`` at the paths ``.github/layer_ratchet.py`` maps here.
"""
