"""#159 — the board takes the schematic's name for a net that never leaves its sheet.

KiCad gives a net a bare name (``LED_A``) only through a ``global_label`` or a power
symbol. A plain label is named with its sheet path (``/power/LED_A``, ``/LED_A`` on a
root sheet) and a bare wire after a pin (``Net-(D1-A)``). The board carries the
spec's bare name, so the default build draws one global flag on every sheet-internal
net (``sch/one_global_label``) — a glyph that reads "this net leaves the sheet" on a
net that does not. Measured on kicad-cli 10.0 (``design/internal_net_flags_159.md``):
no label kind short of the flag keeps the bare name.

``build_project(single_sheet_global_labels="follow")`` is the other way round: the
sheet keeps the wires and plain labels the solver drew, and the BOARD is renamed to
what KiCad calls each such net. Parity holds (``netlist_partition.renamed`` empty);
the price is that the board's name for the net is KiCad's, not the spec's verbatim,
and a net drawn as bare wire loses its author's name altogether. Opt-in for that
reason.

A board net is followed here when every pad of it that the schematic knows sits on
ONE schematic net of another name (``board_schematic_sync._whole_net_moves``), no
other board net has or takes that name, and that name is one of:

* the board's own name behind a sheet path — ``/power/LED_A`` for ``LED_A``;
* a KiCad auto-name (``Net-(D1-A)``): nothing on the sheet names the net;
* any name at all where the board's own is an auto-name: nobody chose that one, and the
  rule layout draws a ground or a supply without a name under a proper one (#366).

Any other disagreement (a label that says a different name) is not this module's to
paper over and stays a ``renamed`` finding. An auto-named board net taking the
schematic's auto-name is ``auto_net_follow``'s, on every build; both passes report in
``auto_names_followed`` so that every reader of that list (the isolation report,
``board_net_names.followed_names``, the route grader) finds these nets too. An
entry this pass made carries ``why``: ``"sheet_label"``, ``"unnamed_wire"`` or
``"named_on_sheet"``.
"""
from __future__ import annotations

from .auto_net_follow import is_auto_name

#: The ``single_sheet_global_labels`` value that asks for this pass.
MODE = "follow"


def is_sheet_form(schematic_name: str, name: str) -> bool:
    """Is ``schematic_name`` the plain-label name of ``name`` — ``name`` behind a
    sheet path (``/NAME``, ``/sheet/NAME``)?"""
    return bool(name) and schematic_name.startswith("/") and schematic_name.endswith("/" + name)


def why_followed(board_name: str, schematic_name: str) -> str | None:
    """``"sheet_label"`` / ``"unnamed_wire"`` / ``"named_on_sheet"`` when the rule above lets a
    board net named ``board_name`` take ``schematic_name``, else ``None``. A pair of
    auto-names is ``auto_net_follow``'s own and answers ``None`` here."""
    if is_sheet_form(schematic_name, board_name):
        return "sheet_label"
    if is_auto_name(schematic_name) and not is_auto_name(board_name):
        return "unnamed_wire"
    if is_auto_name(board_name) and not is_auto_name(schematic_name):
        return "named_on_sheet"
    return None


def accepts(board_name: str, schematic_name: str) -> bool:
    """The predicate ``auto_net_follow.follow_auto_named_nets(accept=…)`` takes."""
    return why_followed(board_name, schematic_name) is not None


def follow_sheet_named_nets(pcb_text: str, pin_nets: dict) -> tuple[str, list[dict]]:
    """Rename each board net the module docstring's rule follows. Same contract as
    ``auto_net_follow.follow_auto_named_nets`` (``(text, followed)``, ``text is
    pcb_text`` when nothing moved); each entry also carries ``why``."""
    from . import auto_net_follow
    text, followed = auto_net_follow.follow_auto_named_nets(pcb_text, pin_nets, accept=accepts)
    return text, [{**f, "why": why_followed(f["spec_net"], f["board_net"])} for f in followed]
