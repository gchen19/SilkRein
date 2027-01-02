"""MCP tools — circuit-changing edits on an existing schematic (SR-2583).

``add_part`` / ``remove_part`` / ``connect_pins`` / ``rename_net`` edit a ``.kicad_sch`` in place
by text splicing (``kicad_mcp.schematic_circuit_edit``); importing this module
REGISTERS them on the shared ``mcp`` instance.
"""
from __future__ import annotations

from silkrein.schematic import schematic_circuit_edit
from silkrein.server import design_record_writers as records
from silkrein.server.mcp_app import mcp


@mcp.tool()
@records.keeps_schematic
def add_part(
    sch_path: str,
    lib_id: str,
    x_mm: float,
    y_mm: float,
    ref: str | None = None,
    value: str | None = None,
    footprint: str | None = None,
    rotation: int = 0,
    mirror: str | None = None,
    unit: int = 1,
    fields: dict | None = None,
    apply: bool = True,
    out_path: str | None = None,
    lens: str = "production",
) -> dict:
    """Add one part to an EXISTING ``.kicad_sch`` (hand-drawn or emitted), in place.

    Places symbol ``lib_id`` (library-qualified, ``"Device:R"``) with its origin
    at ``(x_mm, y_mm)`` (schematic mm, Y down; snapped so pins sit on the
    1.27 mm grid — ``grid_snap_mm``). ``ref`` defaults to the next free
    ``<prefix><n>`` in the whole project. The symbol is taken from the sheet's
    own ``lib_symbols``, else another sheet of the project, else the KiCad
    stock libraries (then embedded, library-qualified). ``value`` /
    ``footprint`` / ``fields`` override the symbol's defaults.

    The file is spliced, not re-written: every existing symbol, wire and label
    stays byte-identical. The new part is NOT wired — follow with
    ``connect_pins``; until then ``erc_delta.added`` lists its
    ``pin_not_connected`` errors. Library-table ERC items (they depend on the
    machine's KiCad config, not the edit) are in ``erc_delta.library_config``.

    Returns ``{ok, placed{ref, at, pins{num: [x, y]}}, lib_symbol_added,
    netlist_delta, erc_delta, lex_delta, written}``. ``netlist_delta`` is
    kicad-cli's netlist before vs after (``components_added``, ``nets_added``,
    ``nets_removed``, ``renamed``). **Gate:** written only if the netlist gained
    exactly this part and changed no other net.

    Refused (``ok`` False, ``error``, nothing written): a pin tip landing on
    existing copper (it would connect silently), a position inside another
    symbol's body, a ref already used anywhere in the project, an unresolvable
    ``lib_id``, a sheet file drawn more than once in the hierarchy (named).
    ``apply=False`` previews; ``out_path`` writes elsewhere. Then
    ``render_schematic`` and look.
    """
    return schematic_circuit_edit.add_part(
        sch_path, lib_id, x_mm, y_mm, ref=ref, value=value, footprint=footprint,
        rotation=rotation, mirror=mirror, unit=unit, fields=fields, apply=apply,
        out_path=out_path, lens=lens)


@mcp.tool()
@records.keeps_schematic
def remove_part(
    sch_path: str,
    ref: str,
    apply: bool = True,
    out_path: str | None = None,
    lens: str = "production",
) -> dict:
    """Remove one part from an EXISTING ``.kicad_sch``, in place.

    Deletes every unit of ``ref`` on this sheet, plus what only it used: the
    wires serving just its pins (each pin's private run up to the first
    branch, junction, label or other pin), labels / power glyphs / no-connect
    flags left on a bare point, a junction dot that no longer joins three
    things, and its ``lib_symbols`` entry when no other part uses it. Nothing
    else is touched — the rest of the file stays byte-identical, and
    ``add_part`` → ``connect_pins`` → ``remove_part`` returns the original
    bytes.

    Returns ``{ok, removed{wires, labels, power_glyphs, no_connects, junctions,
    lib_symbol}, netlist_delta, erc_delta, lex_delta, written}``. **Gate:**
    written only if kicad-cli's netlist afterwards is the old one minus this
    part's pins — a removal that would split or merge any other net is refused.
    Nets the part bridged stay separate, as they electrically were; read
    ``netlist_delta`` and ``erc_delta.added`` (a net left with one pin shows up
    there).

    Refused by name (``ok`` False, ``error``): an unknown ref, a ref that
    lives on another sheet of the project (the error says which file), and a
    hierarchical sheet symbol. ``apply=False`` previews; ``out_path`` writes
    elsewhere. Then ``render_schematic`` and look.
    """
    return schematic_circuit_edit.remove_part(
        sch_path, ref, apply=apply, out_path=out_path, lens=lens)


@mcp.tool()
@records.keeps_schematic
def connect_pins(
    sch_path: str,
    pin: str,
    to_pin: str | None = None,
    net: str | None = None,
    mode: str = "auto",
    label_kind: str = "local",
    apply: bool = True,
    out_path: str | None = None,
    lens: str = "production",
) -> dict:
    """Connect a pin in an EXISTING ``.kicad_sch`` — by wire or by label — in place.

    ``pin`` is ``"REF.PIN"`` (``"R4.2"``). Give exactly one target:

    * ``to_pin="U3.5"`` — join the two pins. ``mode="wire"`` draws a wire with
      the sch_gd maze router (1.27 mm grid, clear of symbol bodies, never
      touching or crossing another net) that stops at the first copper of the
      target's net, adding a junction dot where it lands mid-wire;
      ``mode="label"`` names the pin onto the target's net instead (a copy of
      that net's label / power glyph, or a fresh label pair on an unnamed
      net) at a free place, if need be on a short wire (``label.stub``);
      ``"auto"`` wires when a clean route exists, else labels
      (``connected.how`` + ``reason`` say which).
    * ``net="GND"`` — put the pin on a named net: copies the label or power
      glyph that carries the name on this sheet; a name not on the sheet gets a
      NEW ``label_kind`` label (``"local"`` | ``"global"``) and a warning.

    A no-connect flag on a joined pin is removed. Existing items stay
    byte-identical (text splice, no re-serialization).

    Returns ``{ok, connected{how, points | label, added}, netlist_delta,
    erc_delta, lex_delta, written}``. **Gate:** written only if kicad-cli's
    netlist shows exactly the two intended nets merged (or, for a new name,
    no change in which pins connect); anything else is refused. Already on the
    same net ⇒ ``already_connected``, nothing written.

    Refused by name: unknown ref / pin, a ref on another sheet (the error names
    the file — cross-sheet nets need a label on each side), a hierarchical
    sheet symbol, ``mode="wire"`` with no clean route. One sheet file per call.
    Then ``render_schematic`` and look: a routed wire can still run over text.
    """
    return schematic_circuit_edit.connect_pins(
        sch_path, pin, to_pin, net=net, mode=mode, label_kind=label_kind,
        apply=apply, out_path=out_path, lens=lens)


@mcp.tool()
@records.keeps_schematic
def rename_net(
    sch_path: str,
    old: str,
    new: str,
    scope: str = "net",
    apply: bool = True,
    out_dir: str | None = None,
    lens: str = "production",
    power: bool = False,
    allow_ground: bool = False,
) -> dict:
    """Rename one net of an EXISTING (hand-drawn) schematic project, in place.

    ``sch_path`` is any sheet of the project or its ``.kicad_pro``. ``old`` is
    the netlist name (``"/Sheet/NAME"``, ``"NAME"``) or the label text. Every
    item naming the net is rewritten on every sheet the root reaches: local
    labels, global labels, a hierarchical label AND the matching sheet pins.
    Only name tokens change, so renaming back is byte-identical. The files
    are staged, verified and written together — or none is.

    Returns ``{ok, nets[{before, after}], renamed_items, files_changed,
    netlist_delta, erc_delta, lex_delta{sheet: …}, written}``. **Gate:** written
    only if kicad-cli's netlist afterwards has the same pin partition and
    exactly the asked-for name changed; anything else is refused.
    ``erc_delta`` pairs a violation that merely carries the renamed label with
    its old self.

    Refused by name (``ok`` False, ``error``, nothing written):

    * a power net (``+3V0``) unless ``power=True``: then EVERY glyph of the
      (global) rail is swapped to stock ``power:<new>`` (lib_id + Value, the
      lib symbol embedded), or keeps its symbol and changes only its Value
      when there is no stock one — ``power_swap`` says which. A ground-class
      rail also needs ``allow_ground=True``; ``power_pin_not_driven`` must
      not grow;
    * an auto-named net (``Net-(R1-Pad2)``) — the error gives the
      ``connect_pins(net=…)`` call that names it;
    * ``new`` already used by a net it would join (a merge, both named);
    * a label on a sheet file drawn more than once: it names the net in every
      instance — pass ``scope="all_instances"`` to rename them all;
    * an orphan sheet kicad-cli never reads.

    ``apply=False`` previews; ``out_dir`` writes the changed sheets there.
    The board follows with ``sync_board_to_schematic``. Then
    ``render_schematic`` and look.
    """
    from silkrein.schematic import schematic_rename_net
    return schematic_rename_net.rename_net(
        sch_path, old, new, scope=scope, apply=apply, out_dir=out_dir, lens=lens,
        power=power, allow_ground=allow_ground)
