"""Two-pad passive land patterns: the emitter's table, as plain data (SR-3087).

``(pad_w, pad_h, pitch)`` in mm per package code. The footprint emitter
(:mod:`kicad_mcp.authoring.pcb.footprint_catalog`, parts) builds its pads from
this table, and the board spec's component-size check reads each package's
inter-pad copper gap from it. It lives in core so that the spec check does not
import the emitter; ``footprint_catalog`` re-exports it under the old name.
"""
from __future__ import annotations

PASSIVE_FAMILIES: dict[str, tuple[float, float, float]] = {
    # name: (pad_w, pad_h, pitch)
    "01005": (0.40, 0.30, 0.25 * 2),  # 01005 (0402 metric): KiCad R_01005 land, 0.10mm pad gap
    "0201": (0.46, 0.40, 0.32 * 2),   # 0201 (0603 metric): KiCad R_0201 land, 0.18mm pad gap
    "0402": (0.54, 0.64, 0.53 * 2),   # 0402: 1.0 x 0.5 mm body
    "0603": (0.90, 1.00, 0.825 * 2),  # 0603: 1.6 x 0.8 mm body
    "0805": (1.20, 1.40, 0.95 * 2),   # 0805: 2.0 x 1.25 mm body
    "1206": (1.25, 1.80, 1.50 * 2),   # 1206: 3.2 x 1.6 mm body
    # SR-1227: the sizes a switcher BOM actually calls for above 1206 — bulk /
    # input caps and power / sense resistors. Lands copied from the stock KiCad
    # footprints named in the comment (pad w, pad h, pad-centre pitch), so a
    # spec can say "1210" the way it says "0603" instead of the Lib:Footprint id.
    "1210": (1.15, 2.70, 1.475 * 2),  # C_1210_3225Metric: 3.2 x 2.5 mm body
    "1812": (1.40, 3.40, 2.05 * 2),   # C_1812_4532Metric: 4.5 x 3.2 mm body
    "2220": (1.80, 5.40, 2.55 * 2),   # C_2220_5750Metric: 5.7 x 5.0 mm body
    "2512": (1.225, 3.35, 2.9625 * 2),  # R_2512_6332Metric: 6.3 x 3.2 mm body
}


def passive_pad_gaps() -> dict[str, float]:
    """Package code -> copper gap between the two lands (mm), ``pitch - pad_w``."""
    return {name: round(pitch - pw, 4) for name, (pw, _ph, pitch) in PASSIVE_FAMILIES.items()}
