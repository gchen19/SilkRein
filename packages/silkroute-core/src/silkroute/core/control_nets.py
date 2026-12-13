"""Reset / enable / shutdown nets, by name: the one rule the board placer and
the schematic's comb planner share about which capacitor is not a decoupler.

Moved out of ``kicad_mcp.authoring.pcb.decap_infer`` (rule 1 of that module's
docstring) by SR-3090, so the schematic engine can ask it without importing the
board placer. ``decap_infer`` re-exports both functions.
"""
from __future__ import annotations

import re

# Reset / enable / shutdown control names: a cap there sets a delay or filters
# noise, it does not decouple a supply.
_CONTROL_TOKENS = frozenset({
    "RST", "NRST", "RSTN", "XRST", "XRES", "RESET", "NRESET", "RESETN", "MR", "NMR",
    "EN", "NEN", "ENABLE", "CE", "SHDN", "NSHDN", "SD", "PWRON", "PWREN",
})


def is_control_name(name) -> bool:
    """A reset / enable / shutdown net or pin name (``NRST``, ``/MCU/~{RESET}``,
    ``EN``, ``VREG_EN``, ``SHDN``)."""
    text = re.sub(r"~\{([^}]*)\}", r"N\1", str(name or "")).upper()
    return any(tok.rstrip("0123456789") in _CONTROL_TOKENS
               for tok in re.split(r"[^A-Z0-9]+", text))


def is_crystal_or_control_net(net) -> bool:
    """Rule 1 of ``decap_infer``'s docstring: ``net`` is a crystal's (a ``Y*`` member) or a
    reset / enable / shutdown net by its NAME, so a cap from it to ground is a
    load or delay cap, not a supply decoupler. Shared with the schematic's comb
    planner (SR-2573), which drew a power glyph on OSC_IN / OSC_OUT / NRST
    because it took those caps as decouplers."""
    return (any(str(r).startswith("Y") for r, _ in net.nodes)
            or is_control_name(net.name))
