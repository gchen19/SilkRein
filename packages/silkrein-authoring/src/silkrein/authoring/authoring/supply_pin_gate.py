"""A supply pin in no net is refused before the schematic search (#854).

The part would ship without power or without a return, and nothing after the build says so:
the sheet marks the pin no-connect, so ERC is silent, and DRC cannot report a netless pad.
The rows are the spec check's own ``structure.supply_pin_unwired``: only a pin the symbol
types ``power_in``, on a part that is no connector, not stacked on a wired pin, and no
thermal pad beside a wired ground. The doubtful ones stay warnings.

A part that is in no net at all is not refused either: the rows are of parts the spec
wires somewhere. Such a part is ``structure.part_in_no_net`` (a warning), and the build
says that it has no supply. A part left so on purpose says why in its ``unwired`` (#1301);
both warnings are then a waiver that the spec check lists.

A pin meant to be open is declared in the part's ``no_connect``. The gate has a switch of
its own, ``strict_supply_pins`` (#1187): ``False`` builds and warns, as a board-only build
does, and leaves the refusal of a merged or split net on. The sheet still draws a no-connect
mark on a pin let through, as on every pin in no net, so ERC stays silent and the warning,
the spec check and the command's exit code say it. A rail nothing feeds
(``netplan.rail_without_source``) is not refused: what can feed a net is a judgement, and a
block of a design is built without its supply on purpose.
"""
from __future__ import annotations

from silkrein.core.sch_build_error import SchematicBuildError

HINT = ("add the pin to its rail; if the datasheet lets it float, list it in the part's "
        "no_connect: {pin: reason}")


def check_supply_pins(opts, circuit, extra_lib_symbols) -> None:
    """Raise ``supply_pin_unwired`` naming every such pin. ``reuse_schematic=True`` may keep
    the caller's own sheet, which is never refused."""
    if not opts.strict_supply_pins or opts.reuse_schematic is True:
        return
    from silkrein.authoring.authoring.spec_check_supply import (
        SymbolPins,
        needed_pins,
        pins_not_in_spec,
        unwired_pins,
    )
    sym = SymbolPins(circuit, extra_lib_symbols, opts.stock_library_root)
    needed = needed_pins(sym, pins_not_in_spec(sym))
    if needed:
        said = " ".join(r["message"] for r in unwired_pins(sym, needed))
        raise SchematicBuildError(
            "supply_pin_unwired",
            f"build_project: {said} Refusing before the schematic search. "
            "(strict_supply_pins=False builds with a warning and leaves the pin open.)",
            parts=needed, detail={"pins": needed}, hint=HINT)
