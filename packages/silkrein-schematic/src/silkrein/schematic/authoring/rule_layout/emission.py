"""The drawing as the text of a ``.kicad_sch`` file."""

from __future__ import annotations

import copy
import itertools
import re
from collections import Counter
from dataclasses import replace

from silkrein.core import sexpr
from silkrein.schematic.authoring.sch import emit
from silkrein.schematic.authoring.sch.power_symbols import (
    emit_power_symbol,
    power_symbol_for,
)
from silkrein.schematic.authoring.sch.uuids import deterministic_uuid

from .board_names import longest_run
from .document import Document, on_page, remarks
from .flags import flag_spot, tag_spot
from .grid import G, drawn_width, on_segment, point, snap
from .net_use import FLAG_CLASH
from .scene import Scene
from .sheet import Drawing
from .sources import fed_nets, pin_types, source_spot
from .stacked import hide_repeated
from .values import AMPLIFIERS

SHEET_SEED = "rule_layout/sheet"
FLAG = "power:PWR_FLAG"
PORT = "rule_layout:SOURCE"
FEED = "rule_layout:SUPPLY_SOURCE"  # the same drawing, for a supply
_FONT = "(effects (font (size 1.27 1.27)))"
_PORT_BLOCK = (
    f'\t(symbol "{PORT}"\n\t\t(pin_numbers (hide yes))\n\t\t(pin_names (offset 0) (hide yes))\n'
    "\t\t(exclude_from_sim no)\n\t\t(in_bom no)\n\t\t(on_board no)\n"
    + "".join(
        f'\t\t(property "{sexpr.escape(k)}" "{v}" (at 0 0 0) '
        f'{"(hide yes) " if h else ""}{_FONT})\n'
        for k, v, h in (
            ("Reference", "#PWR", 1),
            ("Value", "SOURCE", 1),
            ("Footprint", "", 1),
            ("Datasheet", "", 1),
            ("Description", "", 1),
        )
    )
    + '\t\t(symbol "SOURCE_0_1"\n\t\t\t(polyline (pts (xy 0 0) (xy -0.762 0.762) '
    "(xy -2.286 0.762) (xy -2.286 -0.762) (xy -0.762 -0.762) "
    "(xy 0 0))\n\t\t\t\t(stroke (width 0) (type default)) (fill (type none))))\n"
    '\t\t(symbol "SOURCE_1_1"\n\t\t\t(pin output line (at 0 0 180) (length 0)\n'
    f'\t\t\t\t(name "" {_FONT}) (number "1" {_FONT})))\n\t)'
)
_FEED_BLOCK = _PORT_BLOCK.replace("SOURCE", "SUPPLY_SOURCE").replace("pin output", "pin power_out")
_OWN = {PORT: _PORT_BLOCK, FEED: _FEED_BLOCK}
_PAPER = (("A4", 297, 210), ("A3", 420, 297), ("A2", 594, 420), ("A1", 841, 594))
_STROKE = "(stroke (width 0) (type default))"
_LABEL_POSE = {
    "right": (0, "left bottom"),
    "left": (180, "right bottom"),
    "up": (90, "left bottom"),
    "down": (270, "right bottom"),
}


def undriven_nets(d: Drawing) -> list[str]:
    """Nets KiCad's rule check would call an undriven supply: a supply input pin or a supply
    symbol is on them and no pin that gives a supply. A net with an output on it is none of them:
    a flag states that a supply feeds the net, and KiCad rightly reports two sources that fight.
    When a supply pin reads such a net, KiCad says that its driver is a plain output."""
    kinds = pin_types(d)
    glyphs = {n for n, *_ in d.powers}
    named = {n for n, *_ in d.labels}
    wired = {n for n, *_ in d.wires}
    pins = Counter(q.net for r in d.parts for q in d.pins(r))
    touching = {n for n, count in pins.items() if count > 1}  # two pins that meet need no wire
    return sorted(
        n
        for n in glyphs | set(kinds)
        if ("power_in" in kinds[n] or n in glyphs)
        and not kinds[n] & {"power_out", *FLAG_CLASH}
        and n in glyphs | named | wired | touching
    )


def _level_name(d, net, at, rot):
    """The name at a lying glyph runs level, in the space :meth:`Drawing.glyph_boxes` keeps."""
    boxes = d.glyph_boxes(net, at, rot)
    if rot % 180 == 0 or len(boxes) == 1:
        return {}
    x0, y0, x1, y1 = boxes[1]
    return {"value_at": ((x0 + x1) / 2, (y0 + y1) / 2), "value_deg": 90}


def _glyph_symbol(d, net):
    return power_symbol_for(net) or ("power:GND" if d.is_ground(net) else "power:VCC")


def with_flag_wires(d):
    """The drawing as the sheet shows it, with the wires on which the emitter hangs its flags."""
    return _hang_drivers(d, undriven_nets(d))[0]


def _hang_drivers(d, flags):
    """``(drawing with the wires of the flags in it, [(symbol, net, at, rotation, seed)])``: a
    small source symbol where a signal comes in from nowhere, and a PWR_FLAG on every net of
    ``flags``, or a source symbol where there is no room for one."""
    extra, loose = [], []
    for n in fed_nets(d):
        at = None if n in flags or d.is_ground(n) else source_spot(d, n)  # one driver on a net
        if at is None:
            loose.append(n)
        else:
            extra.append((PORT, n, *at, f"s{len(extra)}"))
    out = copy.copy(d)  # the drawing itself stays as it is
    out.wires = list(d.wires)
    left = []
    for n in sorted({*flags, *loose}):
        got, symbol = flag_spot(out, n, Scene(out)), FLAG
        if got is None:
            got, symbol = tag_spot(out, n, Scene(out)), FEED if n in flags else PORT
        if got is None:
            left.append(n)
            continue
        p, q, rot = got
        out.wire(n, p, q)
        out.wires = _split(out.wires, n, p)
        out.ends = (*out.ends, q)
        extra.append((symbol, n, q, rot, f"f{len(extra)}"))
    return out, extra, left


def _split(wires, net, p):
    """A flag in the middle of a wire connects only where the wire ends."""
    out = []
    for n, a, b in wires:
        level = min(a[0], b[0]) <= p[0] <= max(a[0], b[0]) and a[1] == b[1] == p[1]
        upright = min(a[1], b[1]) <= p[1] <= max(a[1], b[1]) and a[0] == b[0] == p[0]
        cut = n == net and p not in (a, b) and (level or upright)
        out += [(n, a, p), (n, p, b)] if cut else [(n, a, b)]
    return out


def _cut_where_joined(d):
    """The wires of the drawing, each ended where another wire or a name joins it, as KiCad
    writes them itself. KiCad connects a wire in its middle too; a reader that follows the wire
    ends of a file does not."""
    wires = d.wires
    on = {n: set() for n, *_ in wires}
    joints = d.junctions()
    for n, a, b in wires:
        on[n] |= {p for p in joints if p in (a, b) or on_segment(p, a, b)}
    for n, at, *_ in (*d.labels, *d.powers):
        if n in on:
            on[n].add(at)
    for n, points in on.items():
        for p in sorted(points):
            wires = _split(wires, n, p)
    return wires


def sheet_text(drawing: Drawing, flags=None, doc: Document | None = None) -> str:
    """The sheet. ``flags`` are the nets that get a PWR_FLAG; by default the ones that need one
    (:func:`undriven_nets`). ``drawing`` is written where it stands; :func:`page` first moves it
    to the middle of its page."""
    doc = doc or Document(deterministic_uuid(SHEET_SEED), paper=_paper(drawing))
    d, extra, left = _hang_drivers(
        drawing, undriven_nets(drawing) if flags is None else sorted(flags)
    )
    sheet, own = doc.sheet_uuid, {"instance_project": doc.project}
    title = emit.emit_title_block(doc.metadata)
    bank = _flag_bank(d, left)
    lines = [
        *_notes(d),
        *_regions(d),
        *_buses(d),
        *(emit.emit_junction(p, deterministic_uuid(f"j/{p}")) for p in d.junctions()),
        *_open_pins(d),
        *(
            emit.emit_wire_segment(a, b, deterministic_uuid(f"w/{i}/{n}"))
            for i, (n, a, b) in enumerate(_cut_where_joined(d))
        ),
        *_labels(d),
        *(
            emit_power_symbol(
                _glyph_symbol(d, n), n, at, rot, deterministic_uuid(f"p/{i}/{n}"), sheet, f"p{i}",
                show_value=n in d.named_grounds or None, **_level_name(d, n, at, rot), **own,
            )
            for i, (n, at, rot) in enumerate(d.powers)
        ),
        *(
            emit_power_symbol(FLAG, n, at, 0, deterministic_uuid(f"f/{i}"), sheet, f"f{i}", **own)
            for i, (n, at) in enumerate(bank)
        ),
        *remarks(d, doc, doc.paper),
        *(_part(d, r, doc) for r in d.parts),
        *(
            emit_power_symbol(
                lib, n, at, rot, deterministic_uuid(f"x/{s}"), sheet, s, show_value=False, **own
            )
            for lib, n, at, rot, s in extra
        ),
        *(
            f'\t(bus_alias "{n}"\n\t\t(members {_quoted(ms)})\n\t)'
            for n, ms in d.bus_aliases().items()
        ),
    ]
    head = [
        "(kicad_sch",
        "\t(version 20250114)",
        '\t(generator "silkrein_rule_layout")',
        '\t(generator_version "1.0")',
        f'\t(uuid "{sheet}")',
        f'\t(paper "{sexpr.escape(doc.paper)}")',
        *([title] if title else []),
        "\t(lib_symbols",
        *_symbols(d, {x[0] for x in extra} | ({FLAG} if bank else set())),
        "\t)",
    ]
    tail = ["\t(sheet_instances", '\t\t(path "/" (page "1"))', "\t)", ")"]
    return "\n".join([*head, *lines, *tail]) + "\n"


def page(drawing: Drawing, doc: Document) -> tuple[Drawing, Document]:
    """The drawing where it stands on its page, and ``doc`` with the size of that page."""
    d, paper = on_page(drawing, doc.paper)
    return d, replace(doc, paper=paper)


def _quoted(names):
    return " ".join(f'"{sexpr.escape(n)}"' for n in names)


def _flag_bank(d, nets):
    """Flags no net had room for stand in a row under the sheet, each on a named stub."""
    x0, _y0, _x1, y1 = d.extent()
    out = []
    for i, n in enumerate(nets):
        _show_name(d, n)
        a = (snap(x0 + 5.08 + i * 15.24), snap(y1 + 15.24))
        b = point((a[0] + 5.08, a[1]))
        d.wires = [*d.wires, (n, a, b)]
        out.append((n, b))
        if any(m == n for m, *_ in d.powers):
            d.powers = [*d.powers, (n, a, 0)]
        else:
            d.labels = [*d.labels, (n, a, "left")]
    return out


def _show_name(d, net):
    """Write the name of a net on its wire when the sheet does not show it yet: a stub elsewhere
    joins the net by that name alone. With room where there is some."""
    if any(n == net for n, *_ in (*d.labels, *d.powers)):
        return
    spots = [a for n, a, _b in d.wires if n == net]
    spots += [q.at for r in d.parts for q in d.pins(r) if q.net == net]
    if at := longest_run(d, Scene(d), net, net) or (spots and (spots[0], "right")):
        d.labels = [*d.labels, (net, *at)]


def _symbols(d, extra):
    """The symbol copies the sheet carries."""
    for n, *_ in d.powers:
        d.cat.ensure(_glyph_symbol(d, n))
    for lib in sorted(extra - set(_OWN)):
        d.cat.ensure(lib)
    blocks = [hide_repeated(_quiet(d, b)) for b in d.cat.all_blocks()]
    return [*blocks, *(_OWN[lib] for lib in sorted(extra & set(_OWN)))]


def _quiet(d, block):
    """The supply pins of an amplifier triangle print their names on the + and - of its inputs.
    The glyph at the pin names the supply, so the sheet's copy of such a symbol leaves those two
    names out."""
    lib = re.search(r'\(symbol\s+"([^"]+)"', block)
    uses = {r for r, p in d.parts.items() if lib and p.symbol == lib[1]}
    if not any(d.kinds.get(r) in AMPLIFIERS for r in uses):
        return block
    gates = [q for r in uses if any(k.out[0] for k in d.pins(r)) for q in d.pins(r)]
    nums = {q.num for q in gates if q.out[1]}  # supply pins drawn apart keep their names
    return re.sub(
        r'(\(pin\s+\w+\s+\w+(?:(?!\(pin\s).)*?\(name\s+")([^"]*)'
        r'("(?:(?!\(pin\s).)*?\(number\s+"([^"]*)")',
        lambda q: q[1] + ("" if q[4] in nums else q[2]) + q[3],
        block,
        flags=re.DOTALL,
    )


def _paper(d):
    x0, y0, x1, y1 = d.extent()
    w, h = x1 - x0 + 40, y1 - y0 + 60
    return next((n for n, pw, ph in _PAPER if w < pw and h < ph), "A0")


def _text(s, x, y, font, justify, seed):
    return (
        f'\t(text "{sexpr.escape(s)}"\n\t\t(exclude_from_sim no)\n\t\t(at {x} {y} 0)\n'
        f"\t\t(effects (font {font}) (justify {justify}))\n"
        f'\t\t(uuid "{deterministic_uuid(seed)}")\n\t)'
    )


def _notes(d):
    return [
        _text(t, *p, "(size 1.27 1.27)", "left", f"note/{i}") for i, (t, p) in enumerate(d.notes)
    ]


def _regions(d):
    out = []
    for i, (t, (x0, y0, x1, y1)) in enumerate(d.regions):
        out.append(
            f"\t(rectangle\n\t\t(start {x0} {y0})\n\t\t(end {x1} {y1})\n"
            "\t\t(stroke (width 0.1524) (type dash))\n\t\t(fill (type none))\n"
            f'\t\t(uuid "{deterministic_uuid(f"region/{i}")}")\n\t)'
        )
        at = point((x0 + 1.27, y0 + 1.9))
        out.append(_text(t, *at, "(size 1.6 1.6) bold", "left", f"region-title/{i}"))
    return out


def _buses(d):
    out = []
    for i, (ms, pts, at, side) in enumerate(d.buses):
        for j, (a, b) in enumerate(itertools.pairwise(pts)):
            seed = f"bus/{i}/{j}"
            out.append(
                f"\t(bus (pts (xy {a[0]} {a[1]}) (xy {b[0]} {b[1]}))\n\t\t{_STROKE}\n"
                f'\t\t(uuid "{deterministic_uuid(seed)}")\n\t)'
            )
        rot, just = _LABEL_POSE[side]
        uuid = deterministic_uuid(f"bus-label/{i}")
        out.append(emit.emit_label(d.bus_name(ms), at, uuid, justify=just, rotation_deg=rot))
    for i, (a, (dx, dy)) in enumerate(d.bus_entries):
        out.append(
            f"\t(bus_entry (at {a[0]} {a[1]}) (size {dx} {dy})\n\t\t{_STROKE}\n"
            f'\t\t(uuid "{deterministic_uuid(f"bus-entry/{i}")}")\n\t)'
        )
    return out


def _labels(d):
    out, ends = [], Counter(p for _n, a, b in d.wires for p in (a, b))
    ends.update(q.at for r in d.parts for q in d.pins(r))
    ends.update(at for _n, at, _r in d.powers)
    for i, (n, spot, way) in enumerate(d.labels):
        at, side = _to_free_end(d, n, spot, way, ends)
        rot, just = _LABEL_POSE[side]
        uuid = deterministic_uuid(f"l/{i}/{n}")
        out.append(emit.emit_label(n, at, uuid, justify=just, rotation_deg=rot))
    return out


def _to_free_end(d, net, at, side, ends):
    """A name written along a wire that ends in the open sits on that end and reads back over the
    wire: the same place on the sheet, and KiCad sees no loose wire end."""
    way = {"left": -1, "right": 1}.get(side)
    for n, a, b in d.wires if way else ():
        if n != net or not a[1] == b[1] == at[1]:
            continue
        tip, foot = sorted((a, b), key=lambda p: -way * p[0])
        reach = (tip[0] - at[0]) * way
        if ends[tip] == 1 and (at[0] - foot[0]) * way >= 0 and 0 < reach <= drawn_width(net) + G:
            return tip, "left" if way > 0 else "right"
    return at, side


def _open_pins(d):
    """The cross on every open pin. Where a pin carries a long number the cross stands one step
    further out on a short wire, so that it does not cover the number. Pins on one point have one
    cross."""
    sc, out, seen = Scene(d, True), [], set()
    for r in d.parts:
        for q in d.pins(r):
            if q.net is not None or q.type == "no_connect" or q.at in seen:
                continue
            seen.add(q.at)
            (x, y), (ox, oy) = q.at, q.out
            uuid, to = deterministic_uuid(f"nc/{r}/{q.num}"), point((x + ox * G, y + oy * G))
            x0, x1 = sorted((x + ox * 0.1, to[0] + ox * 0.7))
            y0, y1 = sorted((y + oy * 0.1, to[1] + oy * 0.7))
            box = (x0, y0 - 0.7, x1, y1 + 0.7) if oy == 0 else (x0 - 0.7, y0, x1 + 0.7, y1)
            far = len(q.num) > 1 and sc.clear(box)
            out.append(emit.emit_no_connect(to if far else q.at, uuid))
            if far:
                stub = deterministic_uuid(f"ncw/{r}/{q.num}")
                out.append(emit.emit_wire_segment(q.at, to, stub))
    return out


def _part(d, ref, doc):
    cap = tuple((x, y, j or "center") for x, y, j in d.captions(ref))
    part = d.parts[ref]
    first = next(r for r, p in d.parts.items() if p.ref == part.ref)
    fields = doc.fields.get(part.ref) if ref == first else None  # on one body of a package
    s = emit.emit_part_symbol(
        part, doc.sheet_uuid, d.cat, prop_overrides=cap, horizontal_fields=True,
        instance_project=doc.project, extra_properties=fields,
    )
    return s.replace(" (justify center)", "")
