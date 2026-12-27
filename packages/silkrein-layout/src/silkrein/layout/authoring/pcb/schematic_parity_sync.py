"""SR-1797 — make the emitted board agree with the emitted schematic about the two things
only the schematic knows: each symbol's fields, and what KiCad calls a pin nothing connects.

``kicad-cli pcb drc --schematic-parity`` compares the board with the netlist KiCad derives
from the schematic. Two of its findings are not about connectivity at all:

* ``footprint_symbol_field_mismatch`` — "Missing symbol field 'Subsystem' in footprint".
  Every spec hint (``Subsystem``, ``Role``, ``Purpose``, ``MCP_*``), every free-form
  ``properties`` key, the R25 net-intent carrier and the ``Sim.*`` passthrough is written as
  a hidden symbol property (``sch.emit.emit_custom_properties``); the footprint emitter wrote
  Reference and Value only. SR-1810's arm-E agents saw 40-42 of these per board.
* ``net_conflict`` — "Pad missing net given by schematic (unconnected-(U1-Pin_7-Pad7))".
  A pin with a no-connect marker is still a one-pin net to KiCad; the board left the pad
  netless.

Both are read from the netlist KiCad itself exports, not re-derived from the spec: the
symbol's fields are whatever ended up in the file (a hand edit kept by the lock included),
and the ``unconnected-(…)`` name is built from the SYMBOL's pin name, which the board
writer never sees. Pressing *Update PCB from Schematic* makes exactly these two edits; this
pass makes them at build time so that button has nothing left to do.

It is a pass over the emitted ``.kicad_pcb`` text rather than two more arguments to
``build_pcb``: there are two footprint emitters (the catalog families and the SR-320 library
pass-through) and both would need the same data threaded through; here one function owns
the rule. It touches footprint property lists and netless pads only — no geometry, no net
that the spec named.

This pass never renames a net the board already carries. ``/VIN`` vs ``VIN`` is the label
kind's business (``single_sheet_global_labels``), not this module's. The one exception is
its caller's to ask for and lives in ``auto_net_follow`` (SR-2943): a net whose name on the
board is a KiCad auto-name (``Net-(J8-Pad5)``) takes the auto-name the schematic gives it.
"""
from __future__ import annotations

import re
import uuid as _uuid
import xml.etree.ElementTree as ET
from pathlib import Path

# Lives in core since SR-3090 so the schematic engine can read KiCad's netlist too;
# imported here by name, so patching this module's export_netlist still reaches
# every call below.
from silkrein.core import sexpr
from silkrein.core.authoring.board_record import write_text
from silkrein.core.authoring.netlist_partition import export_netlist

#: Symbol fields KiCad's parity test does not look for on the footprint. Reference and Value
#: are the footprint's own two mandatory fields; the other three ride in the netlist as
#: component attributes, not as fields to mirror.
_NOT_MIRRORED = frozenset({"Reference", "Value", "Footprint", "Datasheet", "Description"})

_UUID_NS = _uuid.UUID("6f1d1797-0000-5000-8000-5c4e3a71c0de")


def _as_kicad_stores(name: str) -> str:
    """A net name as KiCad holds it — and as ``--schematic-parity`` compares it with the
    board's — from the XML netlist's spelling of it.

    The XML export UN-escapes names. KiCad builds ``unconnected-(REF-PINNAME-PadN)`` from the
    escaped pin name, so a pin called ``PA13/SWDIO`` makes the net
    ``unconnected-(U1-PA13{slash}SWDIO-Pad34)``; the XML says ``PA13/SWDIO``. Written to the
    board that way it is a ``net_conflict`` on the very pad this pass exists to name
    (SR-1974: 2 of them on ``debug_header_bdm26``). A ``/`` anywhere else in a name is a sheet
    path separator, which is not escaped — so only this one form is re-escaped."""
    return name.replace("/", "{slash}") if name.startswith("unconnected-(") else name


def read_schematic_identity(sch_path: Path | str) -> dict:
    """``{"fields": {ref: {name: value}}, "single_pin_nets": {(ref, pin): net_name},
    "pin_nets": {(ref, pin): net_name}}`` from :func:`export_netlist`; raises what it
    raises. ``pin_nets`` is every pin of every net (SR-1974: the name comparison reads the
    same export this pass already pays for)."""
    return identity_from_netlist(export_netlist(sch_path))


def identity_from_netlist(root: ET.Element) -> dict:
    """:func:`read_schematic_identity` on a netlist already exported (SR-2582: the file
    sync reads the same tree for more than this)."""
    fields: dict[str, dict[str, str]] = {}
    for comp in root.iter("comp"):
        own = {f.get("name"): (f.text or "") for f in comp.iter("field")
               if f.get("name") and f.get("name") not in _NOT_MIRRORED}
        if own:
            fields[str(comp.get("ref"))] = own
    single: dict[tuple[str, str], str] = {}
    every: dict[tuple[str, str], str] = {}
    for net in root.iter("net"):
        nodes = net.findall("node")
        if not net.get("name"):
            continue
        name = _as_kicad_stores(str(net.get("name")))
        for node in nodes:
            every[(str(node.get("ref")), str(node.get("pin")))] = name
        if len(nodes) == 1:
            single[(str(nodes[0].get("ref")), str(nodes[0].get("pin")))] = name
    return {"fields": fields, "single_pin_nets": single, "pin_nets": every}


def _block_end(text: str, start: int) -> int:
    """Index just past the ``)`` that closes the ``(`` at ``start``. Quoted strings may
    hold parentheses (a value like ``"10k (1%)"``), so they are skipped, not counted."""
    depth, i, n = 0, start, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    msg = "unbalanced s-expression in the emitted .kicad_pcb"
    raise ValueError(msg)


_escape = sexpr.escape          # the shared KiCad string writer (SR-3518)


_unescape = sexpr.unescape      # KiCad's string reader, the writer's inverse (SR-3585)


_PROP = re.compile(r'\(property\s+"((?:[^"\\]|\\.)*)"')
_PAD = re.compile(r'\(pad\s+"((?:[^"\\]|\\.)*)"')
_NO_NET = '(net 0 "")'
_PAD_NET = re.compile(r'\(net\s+(?:\d+\s+)?"((?:[^"\\]|\\.)*)"\)')
_NET_DECL = re.compile(r'^\t\(net (\d+) "(?:[^"\\]|\\.)*"\)\n', re.MULTILINE)


def _field_block(ref: str, name: str, value: str, fab_layer: str) -> str:
    uid = _uuid.uuid5(_UUID_NS, f"{ref}:field:{name}")
    return (f'\n\t\t(property "{_escape(name)}" "{_escape(value)}"\n'
            f"\t\t\t(at 0 0 0)\n\t\t\t(unlocked yes)\n"
            f'\t\t\t(layer "{fab_layer}")\n\t\t\t(hide yes)\n'
            f'\t\t\t(uuid "{uid}")\n'
            f"\t\t\t(effects (font (size 1 1) (thickness 0.15)))\n\t\t)")


def _sync_footprint(block: str, identity: dict, net_ids: dict[str, int], report: dict) -> str:
    props = [(m, _block_end(block, m.start())) for m in _PROP.finditer(block)]
    named = {_unescape(m.group(1)): (m, end) for m, end in props}
    if "Reference" not in named:
        return block
    ref = _unescape(re.match(r'\(property\s+"Reference"\s+"((?:[^"\\]|\\.)*)"',
                             block[named["Reference"][0].start():]).group(1))
    edits: list[tuple[int, str, int]] = []   # (at, insert, chars replaced)

    missing = {k: v for k, v in identity["fields"].get(ref, {}).items() if k not in named}
    if missing:
        layer = re.search(r'\(layer\s+"([FB])\.Cu"\)', block)
        fab = f"{layer.group(1) if layer else 'F'}.Fab"
        at = max(end for _m, end in props)
        blocks = "".join(_field_block(ref, k, missing[k], fab) for k in sorted(missing))
        edits.append((at, blocks, 0))
        report["fields_added"] += len(missing)

    for m in _PAD.finditer(block):
        name = identity["single_pin_nets"].get((ref, _unescape(m.group(1))))
        if not name:
            continue
        end = _block_end(block, m.start())
        has = re.search(r"\(net\s[^)]*\)", block[m.start():end])
        if has and has.group(0) != _NO_NET:
            continue
        nid = net_ids.setdefault(name, len(net_ids))
        new = f'(net {nid} "{_escape(name)}")'
        if has:  # the catalog emitter writes the sentinel on every netless pad
            edits.append((m.start() + has.start(), new, len(_NO_NET)))
        else:    # the library pass-through writes nothing
            edits.append((len(block[:end - 1].rstrip()), "\n\t\t\t" + new, 0))
        report["pads_named"] += 1

    for at, text, drop in sorted(edits, reverse=True):
        block = block[:at] + text + block[at + drop:]
    return block


def sync_board_text(pcb_text: str, identity: dict) -> tuple[str, dict]:
    """The pure half: ``(new_text, report)``. ``report`` counts ``fields_added`` and
    ``pads_named``; both zero ⇒ ``new_text is pcb_text``."""
    report = {"fields_added": 0, "pads_named": 0}
    decls = list(_NET_DECL.finditer(pcb_text))
    first_new = max((int(m.group(1)) for m in decls), default=0) + 1
    # ``net_ids`` hands out ids in first-seen order; seeded with placeholders so the next
    # ``len()`` is the next free id.
    net_ids: dict[str, int] = {f"\0{i}": i for i in range(first_new)}
    out, pos = [], 0
    for m in re.finditer(r"^\t\(footprint\s", pcb_text, re.MULTILINE):
        start = m.start() + 1
        end = _block_end(pcb_text, start)
        out.append(pcb_text[pos:start])
        out.append(_sync_footprint(pcb_text[start:end], identity, net_ids, report))
        pos = end
    if not (report["fields_added"] or report["pads_named"]):
        return pcb_text, report
    out.append(pcb_text[pos:])
    text = "".join(out)
    new = [(i, n) for n, i in net_ids.items() if not n.startswith("\0")]
    if new:
        at = decls[-1].end() if decls else None
        if at is None:
            msg = "no net table in the emitted .kicad_pcb to extend"
            raise ValueError(msg)
        decl = "".join(f'\t(net {i} "{_escape(n)}")\n' for i, n in sorted(new))
        text = text[:at] + decl + text[at:]
    return text, report


def read_board_pad_nets(pcb_text: str) -> dict[tuple[str, str], frozenset]:
    """``{(ref, pad_number): frozenset(net names)}`` for every NUMBERED pad of every
    footprint in the board text — ``""`` for a pad that carries no net. A set, because a
    footprint may repeat a pad number (a split thermal pad, a shield's four legs)."""
    pads: dict[tuple[str, str], set] = {}
    for m in re.finditer(r"^\t\(footprint\s", pcb_text, re.MULTILINE):
        start = m.start() + 1
        block = pcb_text[start:_block_end(pcb_text, start)]
        ref = re.search(r'\(property\s+"Reference"\s+"((?:[^"\\]|\\.)*)"', block)
        if not ref:
            continue
        for pad in _PAD.finditer(block):
            number = _unescape(pad.group(1))
            if not number:
                continue
            body = block[pad.start():_block_end(block, pad.start())]
            net = _PAD_NET.search(body)
            pads.setdefault((_unescape(ref.group(1)), number), set()).add(
                _unescape(net.group(1)) if net else "")
    return {k: frozenset(v) for k, v in pads.items()}


def sync_board_to_schematic(sch_path: Path | str, pcb_path: Path | str, *,
                            follow_auto_names: bool = False,
                            follow_sheet_names: bool = False) -> dict:
    """Mirror the schematic's symbol fields onto the board's footprints and give each
    netless pad of a one-pin schematic net that net's name.

    Returns ``{synced: True, fields_added, pads_named}``, or ``{synced: False, reason}``
    when there is no schematic to read or kicad-cli could not export it — the board is left
    as written and the caller reports why.

    A synced result also carries ``net_names`` (SR-1974): the schematic's net name of every
    pin against the name on its pad in the board AS LEFT BY THIS PASS
    (:func:`..netlist_partition.compare_net_names`). It is computed here because this is
    the one place that holds both — the netlist export and the final board text — so the
    comparison costs no kicad-cli run and no re-read.

    ``follow_auto_names`` (SR-2943, ``build_project`` passes it): a board net with a KiCad
    auto-name takes the auto-name the schematic gives it (``auto_net_follow`` has the
    rule), in the board and in any ``.kicad_pro`` / ``.kicad_dru`` rule that quotes it.
    The result then carries ``auto_names_followed`` — ``[{spec_net, board_net,
    schematic_net, pads}]`` — when any net was, and ``net_names`` is of the board after.

    ``follow_sheet_names`` (#159, ``single_sheet_global_labels="follow"``): a board net
    the schematic draws with plain labels or as bare wire takes the name KiCad gives it
    there (``sheet_name_follow`` has the rule). Same list, each such entry with ``why``."""
    sch_path, pcb_path = Path(sch_path), Path(pcb_path)
    if not sch_path.exists():
        return {"synced": False, "reason": "no schematic beside the board"}
    try:
        identity = read_schematic_identity(sch_path)
    except RuntimeError as e:
        return {"synced": False, "reason": str(e)}
    old = pcb_path.read_text()
    new, report = sync_board_text(old, identity)
    pin_nets, followed = identity["pin_nets"], []
    from . import auto_net_follow
    if follow_auto_names:
        new, followed = auto_net_follow.follow_auto_named_nets(new, pin_nets)
    if follow_sheet_names:
        from . import sheet_name_follow
        new, more = sheet_name_follow.follow_sheet_named_nets(new, pin_nets)
        followed = sorted(followed + more, key=lambda f: f["spec_net"])
    pin_nets = auto_net_follow.as_followed(pin_nets, followed)
    if new is not old:
        write_text(pcb_path, new)
    if followed:
        auto_net_follow.follow_in_sidecars(pcb_path, followed)
    from silkrein.core.authoring.netlist_partition import compare_net_names
    return {"synced": True, **report, **({"auto_names_followed": followed} if followed else {}),
            "net_names": compare_net_names(pin_nets, read_board_pad_nets(new))}


def sync_board_to_spec(pcb_path: Path | str, identity: dict) -> dict:
    """SR-1969 — the same two edits on a board that has NO schematic beside it, from the
    identity :func:`...spec_schematic_identity.identity_from_spec` predicts.

    Returns ``{synced: True, source: "spec", fields_added, pads_named}`` — ``source`` is
    what tells it from a sync that read a schematic — plus ``not_derived: [ref, …]`` when a
    symbol could not be loaded and that part's no-connect pads were therefore left netless.
    No ``net_names``: there is no schematic whose names the board could disagree with."""
    pcb_path = Path(pcb_path)
    old = pcb_path.read_text()
    new, report = sync_board_text(old, identity)
    if new is not old:
        write_text(pcb_path, new)
    out = {"synced": True, "source": "spec", **report}
    if identity.get("not_derived"):
        out["not_derived"] = list(identity["not_derived"])
    return out
