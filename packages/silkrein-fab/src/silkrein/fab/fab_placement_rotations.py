"""Rotation offsets between KiCad's stock footprints and JLCPCB's placement (#707).

JLCPCB turns a part by the angle in the placement file measured from ITS OWN
zero for that package, which it does not publish. The offsets here are other
people's, not ours: no board was assembled to check them.

Source: ``plugins/transformations.csv`` of Fabrication-Toolkit (Apache-2.0),
the exporter JLCPCB's own KiCad guide tells its customers to use. A row was
taken only when

* a second public table (JLCKicadTools, GPL-3.0: compared, nothing copied) gives
  the same angle for the same KiCad stock footprints. The two are related, so
  this finds stale and disputed rows; it is not an independent measurement; and
* every KiCad 10 stock footprint the row matches has pin 1 at the same place
  (one offset cannot fit two orientations: SOT-143 / SOT-143R, SW_SPST_B3*), and
* neither table contradicts itself about it (VSSOP-8, SOP-4, SOP-18).

Where the two tables differ the package is in :data:`DISPUTED` and gets no offset.
An offset holds for the orientation of KiCad's footprint only, so a row applies
to a footprint of that KiCad library, or to one SilkRein generated whose own
pads show pin 1 in KiCad's place (:func:`offset_for`).
"""
from __future__ import annotations

import re

SOURCES = [
    {"what": "offsets", "access": "read", "date": "2026-12-24",
     "url": "https://github.com/bennymeg/Fabrication-Toolkit/blob/"
            "7f627b6be76081b962161b9eb9fe3a326a18c915/plugins/transformations.csv"},
    {"what": "compared with", "access": "read", "date": "2026-12-24",
     "url": "https://github.com/matthewlai/JLCKicadTools/blob/"
            "500a9fff5998edb23f9bc36920a6f8f598f4ff67/jlc_kicad_tools/cpl_rotations_db.csv"},
    {"what": "JLCPCB recommends the first", "access": "read", "date": "2026-12-24",
     "url": "https://jlcpcb.com/help/article/how-to-generate-the-bom-and-centroid-file-from-kicad"},
]

_SOT = "Package_TO_SOT_SMD"
#: ``(footprint name pattern, degrees counter-clockwise, KiCad library, dual)``.
#: ``dual``: KiCad draws every member with pin 1 top left and pin 2 below it,
#: which is what a generated footprint is held to.
OFFSETS: tuple[tuple[str, int, str, bool], ...] = (
    (r"Bosch_LGA-8_2x2\.5mm_P0\.65mm_ClockwisePinNumbering", 90, "Package_LGA", False),
    (r"CP_EIA-", 180, "Capacitor_Tantalum_SMD", False),
    (r"CP_Elec_(?:6\.3x7\.7|8x5\.4|8x6\.7|8x10|10x10)(?![\d.])", 180, "Capacitor_SMD", False),
    (r"DFN-", 270, "Package_DFN_QFN", True),
    (r"HTSSOP-", 270, "Package_SO", True),
    (r"JST_GH_SM", 180, "Connector_JST", False),
    (r"JST_PH_S", 180, "Connector_JST", False),
    (r"LQFP-", 270, "Package_QFP", True),
    (r"PowerPAK_SO-8_Single", 270, "Package_SO", True),
    (r"R_Array_Con(?:cave|vex)_", 90, "Resistor_SMD", True),
    (r"SC-74-6", 180, _SOT, True),
    (r"SOIC-", 270, "Package_SO", True),
    (r"SOP-(?!18_|4_)", 270, "Package_SO", True),
    (r"SOT-223", 180, _SOT, True),
    (r"SOT-3[56]3", 180, _SOT, True),
    (r"SOT-89", 180, _SOT, False),
    (r"SSOP-", 270, "Package_SO", True),
    (r"TDSON-8-1", 270, _SOT, True),
    (r"TO-277", 90, _SOT, False),
    (r"TQFP-", 270, "Package_QFP", True),
    (r"TSOT-23", 180, _SOT, True),
    (r"TSSOP-", 270, "Package_SO", True),
    (r"UDFN-10", 270, "Package_DFN_QFN", True),
    (r"USON-10", 270, "Package_SON", True),
    (r"VSON-8_", 270, "Package_SON", True),
)

#: The two tables give different angles: ``(pattern, (first, second))``.
DISPUTED: tuple[tuple[str, tuple[int, int]], ...] = (
    (r"SOT-23", (180, 270)),
    (r"QFN-(?:16|20|24|28|40)(?=-|_|$)", (90, 270)),
)
#: the library name of the footprints SilkRein generates
GENERATED = "kicad_mcp"


def pin1_top_left(pads: dict[str, tuple[float, float]], bottom: bool) -> bool:
    """Is pin 1 top left with pin 2 below it, at rotation 0, seen from the
    part's own side? KiCad stores a bottom footprint with its pads' Y negated."""
    if "1" not in pads or "2" not in pads:
        return False
    s = -1 if bottom else 1
    (x1, y1), (x2, y2) = pads["1"], pads["2"]
    return x1 < 0 and s * y1 < 0 and abs(x1 - x2) < 0.01 and s * y2 > s * y1


def offset_for(lib_id: str, pads: dict[str, tuple[float, float]],
               bottom: bool) -> tuple[int | None, dict]:
    """``(degrees, {})``, or ``(None, {reason, ...})`` when no offset can be cited."""
    lib, _, name = lib_id.rpartition(":")
    for pattern, readings in DISPUTED:
        if re.match(pattern, name):
            return None, {"reason": "sources disagree", "readings_deg": list(readings)}
    for pattern, deg, library, dual in OFFSETS:
        if not re.match(pattern, name):
            continue
        if lib == library or (lib == GENERATED and dual and pin1_top_left(pads, bottom)):
            return deg, {}
        return None, {"reason": f"not KiCad's {library} footprint, so its orientation "
                                "is not the one the offset is for"}
    return None, {"reason": "no entry"}
