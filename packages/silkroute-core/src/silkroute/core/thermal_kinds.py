"""The thermal-metric kinds a datasheet table carries: what the datasheet
parser (parts) writes and the JEDEC cross-check (analysis) reads.

Moved out of ``kicad_mcp.datasheets.thermal_table`` by SR-3092, so the board
model's known-answer control can read a kind without importing the parser.
``kicad_mcp.datasheets.thermal_table`` re-exports every name.
"""

from __future__ import annotations

THETA_JA = "theta_ja"
THETA_JC_TOP = "theta_jc_top"
THETA_JC_BOTTOM = "theta_jc_bottom"
THETA_JC = "theta_jc"            # unqualified — vendor did not say top/bottom
THETA_JB = "theta_jb"
PSI_JT = "psi_jt"
PSI_JB = "psi_jb"

#: Kinds that may be placed in series with our board model, best first.
COMPOSABLE_ORDER = (THETA_JC_BOTTOM, THETA_JC, THETA_JC_TOP, THETA_JB)

#: Kinds that are characterization parameters, never resistances.
CHARACTERIZATION_KINDS = (PSI_JT, PSI_JB)

KIND_LABEL = {
    THETA_JA: "junction-to-ambient (board-dependent)",
    THETA_JC_TOP: "junction-to-case, top",
    THETA_JC_BOTTOM: "junction-to-case, bottom (exposed pad)",
    THETA_JC: "junction-to-case, unqualified",
    THETA_JB: "junction-to-board",
    PSI_JT: "junction-to-top characterization parameter",
    PSI_JB: "junction-to-board characterization parameter",
}
