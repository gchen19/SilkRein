"""MCP tool — pin swaps that untangle the placed board (#466).

Importing this module REGISTERS its tool on the shared ``mcp`` instance.
"""
from __future__ import annotations

from silkroute.authoring.authoring import pin_swaps as _pin_swaps
from silkroute.server.mcp_app import mcp


@mcp.tool()
def suggest_pin_swaps(project_path: str, ref: str | None = None,
                      pin_data: dict[str, str] | None = None,
                      max_suggestions: int = 10) -> dict:
    """Suggest MCU pin swaps that remove ratsnest crossings or shorten the
    ratsnest of the PLACED board. Read-only: it proposes spec edits and
    applies none. Run it after placement, before routing.

    ``project_path``: ``.kicad_pro``, root ``.kicad_sch`` or project dir; the
    ``.kicad_pcb`` beside it is scored. An unplaced (stacked) board is REFUSED.
    ``ref``: one MCU; omitted = all. ``pin_data``: ``{"U1": vendor file}`` as
    in ``check_pinmux``, whose pin-function sources and checks are used.

    ``suggestions``, best first, none with a conflict: ``kind`` (``move`` to a
    free pin | ``exchange`` of two nets), ``nets`` (``from``, ``to``,
    ``function`` before / after), ``spec_edit`` (per net the node to remove
    and to add), ``gain`` (``crossings_removed``, ``hpwl_saved_mm``, and
    ``[now, after]`` of each; HPWL may grow when a crossing goes). Each is
    scored alone: apply ONE, rebuild, run again.

    ``conflicted``: swaps that would gain but break something; ``conflicts``
    rows have ``kind``: pin_in_use | function_unavailable | shared_pad (pin
    bonded to several pads) | special_pin (debug, reset, boot, crystal) |
    f1_remap (STM32F1 remaps a peripheral as a whole) | signal_conflict |
    bus_split | shared_instance | an nRF advisory. Do not apply these as is.

    A net's function must be verified on the target pin, else no swap:
    ``not_considered`` lists nets with none to verify (``LED1``) and why;
    ``unchecked`` the MCUs with no pin-function data. ``verdict``:
    suggestions | none | unchecked. Poured nets are not scored. A bus moves
    one net at a time; moving it whole to another instance is not tried.
    """
    return _pin_swaps.suggest_pin_swaps(project_path, ref=ref, pin_data=pin_data,
                                        max_suggestions=max_suggestions)
