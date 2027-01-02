"""SR-2943 — the emitted board takes the SCHEMATIC's name for a net nobody named.

A spec net called ``Net-(J8-Pad5)`` carries a name KiCad made up for the source
design. ``one_global_label`` used to give every such net that is drawn as wire a
global flag reading that name, so that the schematic and the board agree (SR-1797,
SR-1974) — a 20 mm hex outline that says what the wire already says. Since SR-2943
(owner's decision, option 1) a flag with no free place is not drawn for such a net,
KiCad names the wire by its own rule (``Net-(J8-Pin_5)``), and the board follows:
this pass renames the board's net to the name ``kicad-cli``'s netlist of the emitted
schematic gives it. Parity holds; the board's name for that net is KiCad's, not the
spec's verbatim.

The rule is read off the two files, not off the promotion report, so a schematic
reused from disk, a second build over the first and a hand-moved wire all get the
same answer. A board net is followed when ALL of these hold:

* its name on the board is an auto-name (:func:`is_auto_name`) — an author-chosen
  name is never touched, whatever the schematic calls the net;
* every pad of it that the schematic knows sits on ONE schematic net of another name
  (a split is SR-1868's finding, not a rename);
* that name is an auto-name too — nothing on the sheet names the net. ``/Net-(X)``
  (a local label on a root sheet) is the ``single_sheet_global_labels`` question and
  stays a ``renamed`` finding;
* no other board net has or takes that name — two nets on one name is a short.

The board's ``.kicad_pro`` / ``.kicad_dru`` are the build's own files and are
written from the spec's names, so a rule that quotes a followed net is carried to
the new name with it (:func:`follow_in_sidecars`).
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

from silkrein.core.authoring.board_record import write_text
from silkrein.core.authoring.dru_build_rules import note_rewritten
from silkrein.core.kicad_files import parse_project
from silkrein.core.netclass_patterns import board_nets, pattern_for, spelled_exactly
from silkrein.core.sexpr import dru_literal, quote

_AUTO_NAME = re.compile(r"^Net-\(.+\)$")


def is_auto_name(name: str) -> bool:
    """Is ``name`` shaped like the name KiCad gives a net nothing names —
    ``Net-(R1-Pad1)``, ``Net-(U1-SW)``, ``Net-(J8-Pin_5)``? A one-pin
    ``unconnected-(…)`` is not: the SR-1797 pass owns those."""
    return bool(_AUTO_NAME.match(name or ""))


def _both_auto(board_name: str, schematic_name: str) -> bool:
    return is_auto_name(board_name) and is_auto_name(schematic_name)


def auto_name_moves(pads: list[dict], pin_nets: dict, accept=None) -> dict[str, str]:
    """``{board net: schematic net}`` for the nets the module docstring's rule
    follows. ``pads`` is ``board_schematic_sync._pad_nets``'s list, ``pin_nets``
    ``{(ref, pin): schematic net name}`` spelled as the board stores names.
    ``accept(board name, schematic name)`` replaces the two auto-name clauses of
    the rule (#159, ``sheet_name_follow``); the other two always hold."""
    from .board_schematic_sync import _whole_net_moves
    accept = accept or _both_auto
    moves = {b: s for b, s in _whole_net_moves(pads, pin_nets).items() if accept(b, s)}
    on_board = {p["net"] for p in pads if p["net"]}
    taken = Counter(moves.values())
    return {b: s for b, s in moves.items() if s not in on_board and taken[s] == 1}


def follow_auto_named_nets(pcb_text: str, pin_nets: dict,
                           accept=None) -> tuple[str, list[dict]]:
    """Rename each board net the rule follows, copper and zones with it.

    ``pin_nets`` is the schematic's ``{(ref, pin): net name}`` as the XML netlist
    spells it. Returns ``(text, followed)`` — ``followed`` is ``[{spec_net,
    board_net, schematic_net, pads}]`` sorted by ``spec_net``: the name the spec
    (and the board until now) had, the name the board carries after, the XML
    spelling of that name (they differ only by ``{slash}``, see
    ``board_schematic_sync._as_board_stores``) and how many pads moved.
    ``text is pcb_text`` when nothing is followed. ``accept`` is
    :func:`auto_name_moves`'s."""
    from .board_schematic_sync import _apply_whole_net_moves, _as_board_stores, _pad_nets
    pads = _pad_nets(pcb_text)
    xml_of = {_as_board_stores(n): n for n in set(pin_nets.values())}
    moves = auto_name_moves(pads, {pin: _as_board_stores(n) for pin, n in pin_nets.items()},
                            accept)
    if not moves:
        return pcb_text, []
    count = Counter(p["net"] for p in pads)
    followed = [{"spec_net": b, "board_net": s, "schematic_net": xml_of[s], "pads": count[b]}
                for b, s in sorted(moves.items())]
    return _apply_whole_net_moves(pcb_text, moves), followed


def follow_in_sidecars(pcb_path: Path | str, followed: list[dict]) -> list[str]:
    """Carry ``followed`` to the board's ``.kicad_pro`` / ``.kicad_dru``: every
    QUOTED occurrence of a followed net's old name (a netclass assignment, a
    custom rule's ``A.NetName == '…'``) becomes the new one. A wildcard pattern is
    not a quoted name and is left as written. Returns the file names changed."""
    changed = []
    for ext in (".kicad_pro", ".kicad_dru"):
        side = Path(pcb_path).with_suffix(ext)
        if not followed or not side.exists():
            continue
        old = side.read_text(encoding="utf-8")
        body = _follow_in(old, followed, ext)
        if ext == ".kicad_pro" and body != old:
            body = _one_net_each(old, body, Path(pcb_path))
        if body != old:
            if ext == ".kicad_dru":        # a build that stops here must know both forms
                note_rewritten(pcb_path, lambda b: _follow_in(b, followed, ".kicad_dru"))
            write_text(side, body, encoding="utf-8")
            changed.append(side.name)
    return changed


def _one_net_each(old: str, body: str, pcb_path: Path) -> str:
    """``body``, the project ``old`` with the followed names in it, with each of those holding
    its net alone among the patterns: a name with a ``{slash}`` holds the others that have one
    too (#1309). The other patterns stay as they are."""
    try:
        was, doc, nets = parse_project(old), parse_project(body), board_nets(pcb_path)
    except (OSError, ValueError):
        return body
    before, now = ((d.get("net_settings") or {}).get("netclass_patterns") or []
                   for d in (was, doc))
    exact = [row if row.get("pattern") == then.get("pattern")
             else {**row, "pattern": pattern_for(row["pattern"], nets)}
             for then, row in zip(before, now, strict=True)]
    if exact == now:
        return body
    doc["net_settings"]["netclass_patterns"] = exact
    return json.dumps(doc, indent=2, ensure_ascii=body.isascii()) + "\n"


def _follow_in(body: str, followed: list[dict], ext: str) -> str:
    for f in followed:
        for was, now in _quoted_forms(f["spec_net"], f["board_net"], ext):
            body = body.replace(was, now)
    return body


def followed_rules(blocks: list[str], followed: list[dict]) -> list[str]:
    """``.kicad_dru`` rules as :func:`follow_in_sidecars` leaves them in the file."""
    return [_follow_in(b, followed, ".kicad_dru") for b in blocks]


def _quoted_forms(old: str, new: str, ext: str) -> list[tuple[str, str]]:
    """The ways a sidecar spells ``old`` quoted, each paired with ``new`` spelled the
    same way. A ``.kicad_pro`` is JSON, so a quote, a backslash or a non-ASCII
    character in the name is stored escaped — ``\\uXXXX`` or raw UTF-8 (SR-3170).

    Escaped spellings come first: a plain ``old`` matches them too, and the bare one
    would put a quote in ``new`` into the file as it stands (#106)."""
    raw = [(f"{q}{old}{q}", f"{q}{new}{q}") for q in ('"', "'")]
    if ext == ".kicad_pro":
        forms = [(json.dumps(old, ensure_ascii=a), json.dumps(new, ensure_ascii=a))
                 for a in (False, True)]
        # the net constraints are JSON inside a JSON string (#702)
        forms.append(tuple(json.dumps(json.dumps(n))[1:-1] for n in (old, new)))
        forms += [(json.dumps(spelled_exactly(old), ensure_ascii=a), now)     # #1309
                  for a, (_was, now) in zip((False, True), forms, strict=False)]
        forms += raw
    else:                              # a rule's condition escapes the name (#106)
        now = (quote(new), f"'{dru_literal(new)}'")
        forms = [*zip((quote(old), f"'{dru_literal(old)}'"), now, strict=True),
                 *((was, to) for (was, _), to in zip(raw, now, strict=True))]
    return list(dict.fromkeys(forms))


def as_followed(pin_nets: dict, followed: list[dict]) -> dict:
    """``pin_nets`` with each followed net spelled as the board now stores it, so
    the SR-1974 name comparison reads a ``{slash}`` name the way KiCad does."""
    stored = {f["schematic_net"]: f["board_net"] for f in followed}
    return {pin: stored.get(n, n) for pin, n in pin_nets.items()} if stored else pin_nets
