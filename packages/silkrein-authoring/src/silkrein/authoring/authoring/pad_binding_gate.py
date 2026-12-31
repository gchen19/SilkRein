"""#693 — a spec net on a pin the part's footprint has no pad for is refused.

The board carries nothing for such a node: the pad it was meant for ships netless, KiCad's
DRC cannot report a netless pad as unconnected, and the schematic beside the board is
clean. ``Device:D_Photo`` (pins 1, 2) on a footprint with pads A and K built that way with
``netlist_partition.ok: true``.

The rows are the board writer's own (``pin_pad_map.resolve_pin_pads``), so a node a
``pin_map`` or the SOT-23 transistor pinout binds is not here. A part dropped under
``strict_footprints=False`` is not either: ``skipped_parts`` names it. Like the
schematic's opens and shorts it answers to ``strict_net_merge``: ``False`` builds the
board and lists the nodes in ``netlist_partition.nodes_without_pad``, with ``ok`` false.
"""
from __future__ import annotations

from silkrein.core.sch_build_error import SchematicBuildError

HINT = ("give the part a pin_map ({symbol pin: pad}) from its datasheet, or a footprint "
        "whose pads carry the symbol's pin numbers; take the pin off the net if the "
        "package does not bring it out")
HINT_NO_NUMBER = ("a hole or a mark takes no net: take the pin off the net, or give the part "
                  "a footprint with a numbered pad (KiCad's MountingHole_..._Pad has one)")


def nodes_without_pad(circuit, extra_lib_symbols=None, stock_library_root=None) -> list[dict]:
    """One row per spec node whose pin reaches no pad: ``ref``, ``pin``, ``net``,
    ``footprint``, its ``pads``, and ``pin_map_pad`` when a ``pin_map`` names a pad that
    does not exist."""
    from silkrein.parts.authoring.pcb.pin_pad_map import resolve_pin_pads
    from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog
    _circuit, report = resolve_pin_pads(
        circuit, [], SymbolCatalog(stock_library_root, extra_lib_symbols))
    return (report or {}).get("unresolved") or []


def nodes_without_pad_error(rows: list[dict]) -> SchematicBuildError:
    """``node_without_pad`` naming every row, in the words the board writer warns with."""
    from silkrein.parts.authoring.pcb.pin_pad_map import pin_pad_warnings
    return SchematicBuildError(
        "node_without_pad",
        f"build_project: {'. '.join(pin_pad_warnings([], rows))}. Refusing "
        "(strict_net_merge=True; pass False to ship the board with the nodes reported).",
        parts=dict.fromkeys(r["ref"] for r in rows),
        nets=dict.fromkeys(r["net"] for r in rows),
        detail={"nodes": rows},
        hint=HINT if any(r["pads"] for r in rows) else HINT_NO_NUMBER)


def check_nodes_have_pads(opts, circuit, extra_lib_symbols) -> None:
    """Refuse before the schematic search. ``reuse_schematic=True`` may keep the caller's
    own sheet, which is never refused; the partition report still names the nodes."""
    if not opts.strict_net_merge or opts.reuse_schematic is True:
        return
    rows = nodes_without_pad(circuit, extra_lib_symbols, opts.stock_library_root)
    if rows:
        raise nodes_without_pad_error(rows)
