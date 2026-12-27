"""Prototype (#719, #766): a hierarchical project whose sheets the rule layout draws.

    python compose.py SPEC OUT --plan PLAN.json --variant D --evals 2000 --jobs 4

``--variant`` says where a port's name stands: ``A`` anywhere on its wire, ``B`` in columns at the
edge, ``C`` one stand-in for each port, ``D`` at the pin when the block has one pin of the net and
at the edge otherwise. ``D`` is the one the results use; the others are kept as evidence.

The spec says which sheet a part is on (``parts[].sheet``); a part without one goes to ``main``.
Every sheet is drawn by the rule layout in a process of its own. A net that leaves its sheet is a
*port*: its name is a hierarchical label with a shape, and a pin on the root's box. Supplies stay
global symbols. Nothing here edits the engine: what it has to learn is patched in below, and each
patch is a line of the change list in the plan.
"""
from __future__ import annotations

import argparse
import collections
import copy
import dataclasses
import json
import math
import re
import subprocess
import time
import uuid
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import kicad_mcp  # noqa: F401  (sets the import path up)
import pages as sheets_of
from says import feeds, power_map, supply_pins
from together import Circuit, pin_types_of


def _mend_engine() -> None:
    """Two faults of the engine that only circuits it was not tried on show.

    ``likeness._grown`` stops at a part that hangs on two of the groups it compares (``hdev007``). Such
    groups are not alike: no channels, as it says elsewhere. ``Model._is_two`` takes a part whose two pins
    look opposite ways for one that lies in a wire, also when the pins are not in one line, as on
    ``Switch:SW_Push_45deg``: its wires and symbols then miss the pins and the block is refused."""
    from silkrein.schematic.authoring.rule_layout import likeness
    from silkrein.schematic.authoring.rule_layout.model import Model
    grown, is_two = likeness._grown, Model._is_two

    def safe(*args):
        try:
            return grown(*args)
        except ValueError:
            return ()

    def in_line(self, r):
        if not is_two(self, r):
            return False
        a, b = self.d.pins(r)
        across = (b.at[0] - a.at[0]) * a.out[1] - (b.at[1] - a.at[1]) * a.out[0]
        return abs(across) < 0.01
    likeness._grown, Model._is_two = safe, in_line

    from silkrein.schematic.authoring.rule_layout.sheet import Drawing
    pins = Drawing.pins

    def kept(self, ref):
        """The pins of a part, read once for each place it takes while the drawing is tidied: a part that
        moves is a new object, so the object says whether the answer still holds."""
        known = self.__dict__.get("pins_kept")
        if known is None:
            return pins(self, ref)
        part = self.parts[ref]
        if ref not in known or known[ref][0] is not part:
            known[ref] = part, pins(self, ref)
        return list(known[ref][1])

    Drawing.pins = kept


_mend_engine()


def ports_of(spec: dict) -> tuple[dict, dict, dict]:
    """``(sheet of each part, {sheet: {net: shape}}, {sheet: {net: pwr_flag}})``."""
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec
    from silkrein.schematic.authoring.sch import hierarchy as h
    from silkrein.schematic.authoring.sch.port_direction import pin_type_lookup, sheet_port_shape
    circuit = parse_spec(spec, strict=False)
    where = {p.ref: p.sheet for p in circuit.parts}
    libs = spec.get("_lib_symbols") or {}
    pin_type = pin_type_lookup(circuit, libs)
    ports = collections.defaultdict(dict)
    nets = {n.name: n for n in circuit.nets}
    for name, sheets in h._cross_sheet_nets(circuit, where).items():
        for s in sheets:
            ports[s][name] = sheet_port_shape(nets[name], s, where, style="hierarchical",
                                              pin_type_of=pin_type)[0]
    flags = h._cross_sheet_pwr_flag_overrides(circuit, where, libs)
    return where, dict(ports), flags


GROUND = re.compile(r"(?<![A-Z0-9])[A-Z]?GND[A-Z]?\d*(?![A-Z0-9])")
SUPPLY = re.compile(r"[A-Z]{0,3}V(CC|DD|DDA|DDIO|BAT)[A-Z0-9]{0,3}$")


def classes_of(spec: dict) -> dict:
    """``{net: (class, name on the sheet)}`` by the rule layout's own model of the WHOLE circuit:
    one answer for every sheet. Asked per sheet, a rail is a supply here and a signal there."""
    from silkrein.schematic.authoring.rule_layout.model import Model
    from silkrein.schematic.authoring.rule_layout.reading import Reading
    from silkrein.schematic.authoring.sch.power_symbols import power_symbol_for
    from silkrein.schematic.authoring.sch.rule_bridge import layout_spec
    reading = Reading(layout_spec(spec))
    model = Model(reading.source, reading)
    said = {n["name"]: reading.renamed.get(n["name"], n["name"]) for n in spec["nets"]}
    # a +3V3 fed by an ordinary output pin is a signal to the model, but the writer still gives its
    # name a power symbol: some blocks had the symbol and some a label, and nothing joined them
    def supply(n, m):       # CPVDD behind its inductor is a rail as VCC is
        nodes = next(x["nodes"] for x in spec["nets"] if x["name"] == n)
        return power_symbol_for(m) or (SUPPLY.match(m) and len(nodes) > 1)
    out = {n: ("P" if model.c(m) == "S" and supply(n, m) else model.c(m), m) for n, m in said.items()}
    # GND_L of a keyboard half: the engine believes such a name only on a pin that is a ground as well
    return {n: ("G" if c == "P" and GROUND.search(m.upper()) else c, m) for n, (c, m) in out.items()}


def without_paths(spec: dict) -> dict:
    """The nets without a sheet path in their name: the layout writes the last part of
    ``inverter/A`` at a lone pin and the whole of it elsewhere, which are two nets to KiCad."""
    short = collections.Counter(n["name"].split("/")[-1] for n in spec["nets"])
    return {**spec, "nets": [n if "/" not in n["name"].strip("/") or n["name"].startswith("Net-(") else
                             {**n, "name": last if short[last := n["name"].split("/")[-1]] == 1
                              else n["name"].strip("/").replace("/", "_")} for n in spec["nets"]]}


def rail_flags(spec: dict, where: dict, cls: dict, flags: dict, rank) -> dict:
    """One PWR_FLAG for each undriven rail of the project, on the first block by ``rank`` that
    draws it: a block drawn once comes first, a copy of it would bring the flag again."""
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec
    from silkrein.schematic.authoring.sch.port_direction import pin_type_lookup
    from silkrein.schematic.authoring.sch.power_symbols import power_symbol_for
    circuit = parse_spec(spec, strict=False)
    pin_type = pin_type_lookup(circuit, spec.get("_lib_symbols") or {})
    out = {s: dict(f) for s, f in flags.items()}
    for net in circuit.nets:
        sheets = sorted({where[r] for r, _p in net.nodes if where.get(r)}, key=rank)
        if (cls.get(net.name, "S")[0] == "S" and power_symbol_for(net.name) is None) \
                or len(sheets) < 2:
            continue
        given = any(pin_type(r, str(p)) == "power_out" for r, p in net.nodes)
        for i, s in enumerate(sheets):
            out.setdefault(s, {})[net.name] = (net.pwr_flag is not False) and not given and i == 0
    return out


GUARD = re.compile("rotection|ESD")
PORT = "PORT9"          # refs of the stand-ins for the ports, dropped before the file is written


def with_ports(spec: dict, ports: dict, variant: str) -> dict:
    """The sheet with stand-ins for its ports, so that the layout gives them a place: ``C`` one
    one-pin connector for each, ``B`` one connector for what comes in and one for what goes out."""
    if variant == "D":      # a net with one pin here gets its name at that pin, no stand-in
        # nor one at a protection part: with a third device on it the net would be joined by names
        guard = {p["ref"] for p in spec["parts"] if GUARD.search(p.get("symbol") or "")}
        many = {n["name"] for n in spec["nets"] if len(n["nodes"]) > 1
                and not any(r in guard for r, _p in n["nodes"])}
        ports = {n: s for n, s in ports.items() if n in many}
    if variant == "A" or not ports:
        return spec
    ways = {"in": [n for n, s in ports.items() if s == "input"],
            "out": [n for n, s in ports.items() if s and s != "input"],
            "near": [n for n, s in ports.items() if s is None]}
    groups = [[n] for n in ports] if variant == "C" else [
        ns[i:i + 20] for ns in ways.values() for i in range(0, len(ns), 20)]
    parts, nodes = [], collections.defaultdict(list)
    for i, ns in enumerate(groups):
        ref = f"{PORT}{i:02d}"
        parts.append({"ref": ref, "value": ns[0] if len(ns) == 1 else "PORTS",
                      "symbol": f"Connector_Generic:Conn_01x{len(ns):02d}", "footprint": "",
                      "sheet": spec["parts"][0].get("sheet")})
        for j, n in enumerate(ns, 1):
            nodes[n].append([ref, str(j)])
    return {**spec, "parts": [*spec["parts"], *parts],
            "nets": [{**n, "nodes": [*n["nodes"], *nodes.get(n["name"], [])]}
                     for n in spec["nets"]]}


def _named_rails(d, rails):
    """A supply that is a plain wire here but a symbol elsewhere gets its name as a global label:
    two pins of it are no rail to the layout, and nothing would join them to the others."""
    from silkrein.schematic.authoring.rule_layout.emission import _show_name
    d.labels = list(d.labels)
    here = {q.net for r in d.parts for q in d.pins(r)}
    for n in sorted(here & set(rails)):
        _show_name(d, n)
    return d


def _to_labels(d, ports, variant):
    """The drawing with a label on each stand-in's pin and the stand-in gone."""
    out = copy.copy(d)
    side = {(1, 0): "left", (-1, 0): "right", (0, -1): "down", (0, 1): "up"}
    gone = [r for r in d.parts if r.startswith(PORT)]
    tips = [(q.net, q.at, side[q.out]) for r in gone for q in d.pins(r)]
    out.labels = [*tips, *d.labels]
    out.parts = {r: p for r, p in d.parts.items() if r not in gone}
    if variant == "D":
        held = collections.defaultdict(list)
        for r in out.parts:
            for q in out.pins(r):
                held[q.net].append(q)
        lone = {n: qs[0] for n, qs in held.items() if ports.get(n) and len(qs) == 1
                and not any(n in ms for ms, *_ in d.buses) and any(n == m for m, *_ in d.labels)}
        out.wires = [w for w in out.wires if w[0] not in lone]
        out.labels = [x for x in out.labels if x[0] not in lone]
        ahead = {(1, 0): "right", (-1, 0): "left", (0, -1): "up", (0, 1): "down"}
        out.labels += [(n, q.at, ahead[q.out]) for n, q in lone.items()]
    out.text = {r: t for r, t in d.text.items() if r not in gone}
    return out


def _teach(ports: dict, variant: str = "A", away=(), rails=(), twins=()) -> None:
    """What the engine has to know of ports: they carry their name, nobody hangs a source on
    them, and the first name of each is a hierarchical label."""
    import shapes
    import tidy
    from silkrein.schematic.authoring.rule_layout import board_names, emission, reading, sources
    from silkrein.schematic.authoring.sch import emit
    from silkrein.schematic.authoring import rule_layout
    whole = rule_layout.sheet_text

    def tidied(d, flags=None, doc=None):
        d, left = tidy.tidy(_to_labels(d, ports, variant), rails, ports)
        d = _named_rails(d, left)
        if doc and (got := shapes.on_its_paper(d, PAPERS)):
            d, paper = got
            tidy.LAST[-1], doc = d, dataclasses.replace(doc, paper=paper)
        return whole(d, flags, doc)
    rule_layout.sheet_text = tidied
    flow = reading.against_the_flow     # one chip used twice looks the same twice
    reading.against_the_flow = lambda d, ref, rd, block: \
        d.parts[ref].symbol not in twins and flow(d, ref, rd, block)
    names, fed, label = board_names.board_nets, sources.fed_nets, emit.emit_label
    if variant in "AD":      # a stand-in carries the name already
        board_names.board_nets = lambda m: names(m) | {
            n for n in ports if m.c(n) == "S" and not any(
                r.startswith(PORT) for r, _p in m.nodes_of.get(n, ()))}
    sources.fed_nets = emission.fed_nets = lambda d: [n for n in fed(d) if n not in ports and n not in away]
    done = set()

    def port_label(text, pos, uid, justify="left", rotation_deg=0):
        if text in rails:
            return emit.emit_global_label(text, pos, uid, rotation_deg=rotation_deg,
                                          justify=justify.split()[0])
        if ports.get(text) is None or text in done:   # None: named for another block of the sheet
            return label(text, pos, uid, justify=justify, rotation_deg=rotation_deg)
        done.add(text)
        return emit.emit_hierarchical_label(text, pos, uid, shape=ports[text],
                                            rotation_deg=rotation_deg,
                                            justify=justify.split()[0])
    emit.emit_label = port_label
    spots = emission.cross_spots
    emission.cross_spots = lambda d: [*spots(d), *_plain_crosses(d)]



def _plain_crosses(d) -> list:
    """An open pin that its symbol calls "not connected" gets the cross that every open pin has: the mark KiCad
    draws there by itself is a quarter of the size. The pins a symbol hides stay without."""
    shown = {}
    for r, p in d.parts.items():
        if p.symbol not in shown:
            pins = re.findall(r"\(pin no_connect \w+(.*?)\(number \"([^\"]*)\"", d.cat.block(p.symbol), re.S)
            shown[p.symbol] = {n for body, n in pins if not re.search(r"\(hide yes\)|\bhide\b", body.split("(name")[0])}
    return [(r, q, q.at) for r in d.parts for q in d.pins(r)
            if q.net is None and q.type == "no_connect" and q.num in shown[d.parts[r].symbol]]


def _blocks_text(text: str) -> tuple[dict, list]:
    """``({symbol name: its copy}, [every other item])`` of a sheet file, as text."""
    def items(body):
        depth, start, quoted, k = 0, None, False, 0
        while k < len(body):
            ch = body[k]
            if quoted:
                if ch == "\\":
                    k += 1
                elif ch == '"':
                    quoted = False
            elif ch == '"':
                quoted = True
            elif ch == "(":
                if depth == 0:
                    start = k
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    yield body[start:k + 1]
            k += 1
    inner = text.strip()[len("(kicad_sch"):-1]
    syms, rest = {}, []
    for it in items(inner):
        word = re.match(r"\((\w+)", it)[1]
        if word == "lib_symbols":
            for sym in items(it[len("(lib_symbols"):-1]):
                syms[re.match(r'\(symbol\s+"([^"]+)"', sym)[1]] = sym
        elif word not in ("version", "generator", "generator_version", "uuid", "paper",
                          "title_block", "sheet_instances"):
            rest.append(it)
    return syms, rest


_XY = re.compile(r"\((at|xy|start|end|mid|center) (-?[\d.]+) (-?[\d.]+)")


def _moved(item: str, dx: float, dy: float) -> str:
    return _XY.sub(lambda m: f"({m[1]} {round(float(m[2]) + dx, 4):g} "
                             f"{round(float(m[3]) + dy, 4):g}", item)


def draw_one(job: dict) -> dict:
    """Draw one block (a whole sheet when the sheet has no blocks); the text comes back."""
    import motifs
    import shapes
    import tidy
    from silkrein.schematic.authoring.rule_layout.document import _ink
    from silkrein.schematic.authoring.sch.rule_bridge import draw_sheet, layout_spec
    ports, out = job["ports"], Path(job["out"])
    _teach(ports, job["variant"], job["away"], job["rails"], job["twins"])
    tidy.READERS = job["readers"]
    motifs.TITLES, motifs.FEEDS, motifs.DECOUPLES = job["titles"], job["feeds"], job["decouples"]
    if job["evals"]:
        from functools import partial
        from silkrein.schematic.authoring import rule_layout
        rule_layout.draw = partial(rule_layout.draw, max_evals=job["evals"])
    start = time.monotonic()
    said = {"sheet": job["sheet"], "block": job["block"], "parts": len({p["ref"] for p in
            job["spec"]["parts"]}), "ports": sum(v is not None for v in ports.values()),
            "near": sum(v is None for v in ports.values())}
    try:
        got = draw_sheet(layout_spec(with_ports(job["spec"], ports, job["variant"])), out,
                         sheet_uuid=job["file_uuid"], project=job["project"],
                         max_parts=job["max_parts"], max_seconds=job["seconds"])
    except Exception as e:  # noqa: BLE001 - a sheet that crashes is a result
        return {**said, "seconds": round(time.monotonic() - start, 1), "result": "crashed",
                "why": f"{type(e).__name__}: {e}"[:300]}
    said["seconds"] = round(time.monotonic() - start, 1)
    if got.drawing is None:
        return {**said, "result": "declined", "why": got.report.declined}
    d, r = tidy.LAST[-1], got.report        # as it was written
    text = out.read_text()
    out.unlink()
    ink = [*_ink(d), *((x - 3, y - 6, x + 3, y + 4) for x, y in (      # the writer adds a flag of its own at times
        map(float, at) for at in re.findall(r'\(lib_id "power:[^"]*"\)\s*\(at (\S+) (\S+)', text)))]
    shown = set(re.findall(r'\(hierarchical_label "([^"]+)"', text))
    return {**said, "result": "drawn", "faults": {k: v for k, v in r.faults.items() if v},
            "missed": [m.id for m in r.missed], "cut_short": r.cut_short, "text": text,
            "ink": [min(b[0] for b in ink), min(b[1] for b in ink),
                    max(b[2] for b in ink), max(b[3] for b in ink)],
            "ports_without_label": sorted({n for n, v in ports.items() if v} - shown),
            "renamed": dict(r.renamed), "tidied": dict(tidy.DONE),
            "texts": tidy.text_faults(d, ports), "sections_without_title": sorted(set(shapes.UNTITLED))}


def readers(spec: dict) -> dict:
    """``{(ref, pin): [(chip, "U100 pin 16 (P0.27)")]}`` for the nets between two resistors that one or
    two chips measure: a divider drawn on another sheet than its chip says there who reads it."""
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec
    from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog
    parts = {p.ref: p for p in parse_spec(spec, strict=False).parts}
    cat, out = SymbolCatalog(preloaded=spec.get("_lib_symbols") or {}), collections.defaultdict(list)
    for n in spec["nets"]:
        nodes = [(str(r), str(p)) for r, p in n["nodes"]]
        rest = [(r, p) for r, p in nodes if not re.match(r"R\d", r)]
        if len(nodes) - len(rest) != 2 or not 0 < len(rest) < 3 or not all(re.match(r"U\d", r) for r, _p in rest):
            continue
        said = []
        for r, p in rest:
            try:
                cat.ensure(parts[r].symbol)
                name = cat.pin_name(parts[r].symbol, p)
            except (KeyError, LookupError, ValueError):
                name = ""
            said.append((r, f"{r} pin {p}" + (f" ({name})" if name and name not in (p, "~") else "")))
        out.update(dict.fromkeys(nodes, said))
    return out


# --- the same circuit twice -----------------------------------------------------------------
def signature(spec: dict, ports: dict, cls: dict) -> tuple[str, dict, dict]:
    """``(what the circuit is without its names, {ref: slot}, {net: slot})``. Two jobs with one
    signature are the same circuit, part by part and net by net, and need one drawing."""
    parts = {p["ref"]: p for p in spec["parts"]}
    def rail(n):
        return n if cls.get(n, ("S",))[0] != "S" else ""
    look = {r: repr((p.get("symbol"), p.get("value"), p.get("footprint"))) for r, p in parts.items()}
    net = {n["name"]: repr((rail(n["name"]), ports.get(n["name"], "-"))) for n in spec["nets"]}
    pins = {n["name"]: [(r, str(q)) for r, q in n["nodes"]] for n in spec["nets"]}
    for _ in range(8):
        net = {n: str(hash((net[n], tuple(sorted((look[r], q) for r, q in pins[n]))))) for n in net}
        on = collections.defaultdict(list)
        for n, ps in pins.items():
            for r, q in ps:
                on[r].append((q, net[n]))
        look = {r: str(hash((look[r], tuple(sorted(on[r]))))) for r in look}
    def key(ref):
        return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", ref)]
    refs = {r: i for i, r in enumerate(sorted(look, key=lambda r: (look[r], key(r))))}
    nets = {n: i for i, n in enumerate(sorted(net, key=lambda n: (
        net[n], sorted((refs[r], q) for r, q in pins[n]))))}
    exact = sorted((nets[n], rail(n), str(ports.get(n, "-")), sorted((refs[r], q) for r, q in ps))
                   for n, ps in pins.items())
    what = [repr((p.get("symbol"), p.get("value"))) for r in sorted(refs, key=refs.get)
            for p in [parts[r]]]
    return repr((what, exact)), refs, nets


def reworded(text: str, refs: dict, nets: dict) -> str:
    """The sheet of one instance as that of another: only names change."""
    for word in ("label", "hierarchical_label"):
        text = re.sub(rf'\({word} "([^"]+)"', lambda m, w=word: f'({w} "{nets.get(m[1], m[1])}"', text)
    text = re.sub(r'\(property "Reference" "([^"]+)"',
                  lambda m: f'(property "Reference" "{refs.get(m[1], m[1])}"', text)
    text = re.sub(r'\(reference "([^"]+)"\)', lambda m: f'(reference "{refs.get(m[1], m[1])}")', text)
    return re.sub(r'\(text "([^"]+)"', lambda m: '(text "' + re.sub(
        r"[A-Za-z]+\d+", lambda t: refs.get(t[0], t[0]), m[1]) + '"', text)


# --- one page from its blocks ---------------------------------------------------------------
PAPERS = (("A4", 297, 210), ("A3", 420, 297), ("A2", 594, 420), ("A1", 841, 594))
MARGIN, GAP, PAD, HEAD = 15.24, 7.62, 5.08, 7.62


def pack(sizes: list) -> tuple[str, list]:
    """The smallest paper on which the boxes fit in rows, in their order, clear of the title
    block, and where each goes."""
    for name, w, h in PAPERS:
        for way in ("in order", "tall first", "any row"):
            order = range(len(sizes)) if way == "in order" else \
                sorted(range(len(sizes)), key=lambda i: -sizes[i][1])
            rows, spots = [], {}            # a row: [x of the next box, y, height]
            for i in order:
                bw, bh = sizes[i]
                row = next((r for r in (rows if way == "any row" else rows[-1:])
                            if r[0] + bw <= w - MARGIN), None)
                if row is None:
                    rows.append(row := [MARGIN, rows[-1][1] + rows[-1][2] + GAP if rows else MARGIN, 0.0])
                spots[i] = (row[0], row[1])
                row[0], row[2] = row[0] + bw + GAP, max(row[2], bh)
            fits = all(px + sizes[i][0] <= w - MARGIN and py + sizes[i][1] <= h - MARGIN
                       and not (px + sizes[i][0] > w - 112 and py + sizes[i][1] > h - 45)
                       for i, (px, py) in spots.items())
            if fits:
                return name, [spots[i] for i in range(len(sizes))]
    return "A0", [spots[i] for i in range(len(sizes))]


def box_of(row: dict) -> tuple[float, float]:
    """The size of a drawn block with its frame and title."""
    b = row["ink"]
    return (math.ceil(max(b[2] - b[0] + 2 * PAD, 1.55 * len(row["block"]) + PAD) / 2.54) * 2.54,
            math.ceil((b[3] - b[1] + 2 * PAD + HEAD) / 2.54) * 2.54)


def further_sheets(work: list, rows: dict, function: dict, largest: str) -> dict:
    """``{"to": {(sheet, block): new sheet}, "function": {new sheet: its function}}`` when a
    function does not fit on ``largest``, else nothing."""
    names = [p[0] for p in PAPERS]
    allowed = names[:names.index(largest) + 1]
    out, said = {}, {}
    for f in dict.fromkeys(function[j["sheet"]] for j in work):
        mine = [k for k, j in enumerate(work) if function[j["sheet"]] == f]
        if any(rows[k]["result"] != "drawn" for k in mine):
            continue
        now = collections.defaultdict(list)
        for k in mine:
            now[work[k]["sheet"]].append(box_of(rows[k]))
        if all(len(v) == 1 or pack(v)[0] in allowed for v in now.values()):
            continue
        parts = sheets_of.divide([set(work[k]["_signals"]) for k in mine], lambda g, m=mine: pack(
            [box_of(rows[m[i]]) for i in g])[0] in allowed)
        for i, group in enumerate(parts, 1):
            name = f"{f}_p{i}" if len(parts) > 1 else f     # the product's name for such a page
            said[name] = f
            out |= {(work[mine[g]]["sheet"], work[mine[g]]["block"]): name for g in group}
    return {"to": out, "function": said} if out else {}


def title_of(sheet: str, function: dict) -> str:
    """``inout_user (2 of 3)`` for a further sheet, else the name."""
    f = function[sheet]
    same = [s for s, g in function.items() if g == f]
    return sheet if sheet == f else f"{f} ({sheet.rsplit('_p', 1)[1]} of {len(same)})"


def page_text(job: dict, rows: list, title: str) -> tuple[str, str]:
    """``(the .kicad_sch of one sheet, its paper)`` from the drawn blocks."""
    alone = len(rows) == 1
    syms, items = {}, []
    if alone:
        paper = re.search(r'\(paper "([^"]+)"\)', rows[0]["text"])[1]
        spots = [None]
    else:
        sizes = [box_of(r) for r in rows]
        paper, spots = pack(sizes)
    for k, (row, spot) in enumerate(zip(rows, spots)):
        own, body = _blocks_text(row["text"])
        body = "\n\t".join(body)
        for name, block in own.items():
            if syms.get(name, block) != block:      # the same symbol, drawn differently here
                other = f"{name}_{k}"
                short, new = name.split(":")[-1], other.split(":")[-1]
                block = block.replace(f'"{name}"', f'"{other}"', 1).replace(
                    f'(symbol "{short}_', f'(symbol "{new}_')
                body = body.replace(f'(lib_id "{name}")', f'(lib_id "{other}")')
                name = other
            syms[name] = block
        if spot:
            snapped = [round(v / 1.27) * 1.27 for v in (spot[0] + PAD - row["ink"][0],
                                                       spot[1] + PAD + HEAD - row["ink"][1])]
            body = _moved(body, *snapped)
            (x, y), (w, h) = spot, sizes[k]
            body += (f'\n\t(rectangle (start {x:g} {y:g}) (end {x + w:g} {y + h:g})\n\t\t(stroke '
                     f'(width 0.1524) (type dash)) (fill (type none)) (uuid "box/{k}"))\n\t(text '
                     f'"{row["block"]}" (exclude_from_sim no) (at {x + 1.27:g} {y + 2.54:g} 0)\n'
                     f'\t\t(effects (font (size 1.8 1.8) bold) (justify left)) (uuid "head/{k}"))')
        body = re.sub(r'"#PWR_?(\w+)"', rf'"#PWR{k}\1"', body)
        body = body.replace(f'(label "{job["function"]}/', '(label "')   # the sheet's own path
        space = uuid.uuid5(uuid.UUID(job["instance_uuid"]), str(k))
        body = re.sub(r'\(uuid "([^"]+)"\)', lambda m: f'(uuid "{uuid.uuid5(space, m[1])}")', body)
        items.append(body)
    path = f'/{job["root_uuid"]}/{job["instance_uuid"]}'
    body = re.sub(r'\(path "/[^"]+"', f'(path "{path}"', "\n\t".join(items))
    return ('(kicad_sch\n\t(version 20250114)\n\t(generator "silkrein_compose")\n'
            f'\t(generator_version "1.0")\n\t(uuid "{job["file_uuid"]}")\n\t(paper "{paper}")\n'
            f'\t(title_block (title "{title}"))\n\t(lib_symbols\n\t'
            + "\n\t".join(syms.values()) + "\n\t)\n\t" + body + "\n)\n"), paper


def compose(spec: dict, out: Path, *, max_parts=None, seconds=60.0, jobs=4, variant="B",
            blocks=True, reuse=True, evals=None, page="A3", wired=3, titles=None, _again=None) -> dict:
    """``page``: the largest paper of a function; what does not fit goes on further sheets.
    ``wired``: the root is wired up to this many crossings, above it the pins are joined by name.
    ``_again``: for the call to itself after a function got further sheets."""
    from silkrein.core.authoring.netlist_partition import check_netlist_partition
    from silkrein.core.authoring.project_writer import build_pro
    from silkrein.core.cli import find_kicad_cli
    from silkrein.schematic.authoring.sch import hierarchy as h
    from silkrein.schematic.authoring.sch.power_symbols import power_symbol_for
    from silkrein.schematic.authoring.sch.uuids import (
        sheet_file_uuid,
        sheet_instance_uuid,
        sheet_uuid_for,
    )
    again = _again or {"start": time.monotonic(), "function": {}, "drawn": {}, "cpu": 0.0, "round": 0}
    start, function = again["start"], again["function"]
    out.mkdir(parents=True, exist_ok=True)
    spec = without_paths({**spec, "parts": [{**p, "sheet": p.get("sheet") or "main"} for p in spec["parts"]]})
    where, ports, _flags = ports_of(spec)
    cls = classes_of(spec)
    who = Circuit(spec)
    types = supply_pins(spec, who, pin_types_of(spec))
    ports = {s: {n: x for n, x in ps.items() if cls[n][0] == "S"} for s, ps in ports.items()}
    # a block of a sheet is asked for with ``subsystem``; without blocks the sheet is one
    split = {p["ref"]: (p["sheet"], (p.get("subsystem") or "other") if blocks else "")
             for p in spec["parts"]}
    fine = {**spec, "parts": [{**p, "sheet": "\x1f".join(split[p["ref"]])} for p in spec["parts"]]}
    where_b, ports_b, flags_b = ports_of(fine)
    crossing = {n["name"] for n in spec["nets"]
                if len({where_b[str(r)] for r, _p in n["nodes"]}) > 1}
    name = "compose"
    root_uuid = sheet_uuid_for(name)
    sheets = list(dict.fromkeys(p["sheet"] for p in spec["parts"]))
    work, infos, pages, claimed = [], [], {}, set()
    for i, s in enumerate(sheets):
        inst = sheet_instance_uuid(name, s)
        file = re.sub(r"[^A-Za-z0-9_-]+", "_", s)
        function.setdefault(s, s)
        base = {"sheet": s, "function": function[s], "project": name, "file_uuid": sheet_file_uuid(name, s),
                "instance_uuid": inst, "root_uuid": root_uuid, "variant": variant,
                "max_parts": max_parts, "seconds": seconds, "evals": evals, "file": out / f"{file}.kicad_sch"}
        pages[s] = base
        for b in dict.fromkeys(split[p["ref"]][1] for p in spec["parts"] if p["sheet"] == s):
            key = f"{s}\x1f{b}"
            sub = h._subset_spec_dict_for_sheet(fine, key, where_b)
            sub["parts"] = [{k: v for k, v in p.items() if k not in ("subsystem", "sheet")}
                            for p in sub["parts"]]
            sub["nets"] = [{**{k: v for k, v in n.items() if k not in ("net_style", "direction")},
                            "_was": n["name"], **({"_class": cls[n["name"]][0], "name": cls[n["name"]][1]}
                               # every supply, for a block without GND calls its own unnamed ground GND
                               if n["name"] in crossing or cls[n["name"]][0] != "S" else {})} for n in sub["nets"]]
            if not any(n["nodes"] for n in sub["nets"]):    # mounting holes: nothing to wire
                sub["nets"] = [{"name": f"unconnected-({p['ref']}-Pad1)", "_was": "",
                                "nodes": [[p["ref"], "1"]]} for p in sub["parts"]]
            for k in ("board", "clusters", "sheets", "draw"):
                sub.pop(k, None)
            mine = {}
            for n in ports_b.get(key, {}):
                if cls[n][0] == "S":
                    first = n in ports.get(s, {}) and (s, n) not in claimed
                    mine[n] = ports[s][n] if first else None
                    claimed |= {(s, n)} if first else set()
            work.append({**{k: v for k, v in base.items() if k != "file"}, "block": b, "spec": sub,
                         "ports": mine, "_key": key,
                         "_signals": [n for n in ports_b.get(key, {}) if cls[n][0] == "S"],
                         "away": sorted({cls[n][1] for n in crossing}),
                         "rails": sorted({cls[n][1] for n in crossing if cls[n][0] != "S"}), "out": str(out / f".{len(work)}.part")})
        refs = {p["ref"] for p in spec["parts"] if p["sheet"] == s}
        nets = {n["name"] for n in spec["nets"] if any(str(r) in refs for r, _p in n["nodes"])}
        infos.append({"name": s, "filename": f"{file}.kicad_sch", "instance_uuid": inst,
                      "blocks": list(dict.fromkeys(split[p["ref"]][1] for p in spec["parts"] if p["sheet"] == s)),
                      "pins": sorted(ports.get(s, {}).items()), "part_count": len(refs),
                      "part_roles": [], "category": "", "spec_order": i,
                      "parts": [{"ref": p["ref"], "value": p.get("value"), "role": p.get("role")}
                                for p in spec["parts"] if p["sheet"] == s],
                      "global_nets": [], "cross_sheet_nets": sorted(ports.get(s, {})),
                      "power_nets": sorted(n for n in nets if power_symbol_for(n))})
    read, whom = readers(spec), feeds(who, types, {n: m for n, (_c, m) in cls.items()})
    meant = {p["ref"]: str(p["decouples"]) for p in spec["parts"] if p.get("decouples")}
    chips = collections.Counter(p.get("symbol") for p in {q["ref"]: q for q in spec["parts"]}.values())
    for job in work:
        job["twins"] = sorted(k for k, n in chips.items() if k and n > 1)
        own = {p["ref"] for p in job["spec"]["parts"]}
        far = {n["name"]: sorted(text for r, text in read.get(tuple(map(str, n["nodes"][0])), ()) if r not in own)
               for n in job["spec"]["nets"] if n["nodes"]}
        job["readers"] = {n: "\nand ".join(v) for n, v in far.items() if v}    # an empty one would part twins
        near = {n["name"] for n in job["spec"]["nets"]}
        job["feeds"] = {n: t for n, t in whom.items() if n in near}
        job["decouples"] = {r: t for r, t in meant.items() if r in own}
        job["titles"] = {u: t for u, t in (titles or {}).items() if u.rstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ") in own}
    said = {"variant": variant, "parts": len(where), "jobs": len(work),
            "ports": len({n for p in ports.values() for n in p})}
    first_of, todo = {}, []
    signs = [signature(job["spec"], job["ports"], cls) for job in work]
    often = collections.Counter(sig for sig, _r, _n in signs)
    rank = {job["_key"]: (often[sig[0]], k) for k, (job, sig) in enumerate(zip(work, signs))}
    flags_b = rail_flags(fine, where_b, cls, flags_b, rank.get)
    for k, job in enumerate(work):
        sig, job["_refs"], job["_nets"] = signs[k]
        own = flags_b.get(job["_key"], {})
        sig += repr(sorted((n, v) for n, v in own.items() if v)) + repr(sorted(job["readers"].items()))
        sig += "".join(repr(sorted(job[k].items())) for k in ("feeds", "decouples", "titles") if job[k])
        for n in job["spec"]["nets"]:
            if (was := n.pop("_was")) in own:
                n["pwr_flag"] = own[was]
        job["_sig"] = sig
        job["_like"] = first_of.setdefault(sig, k) if reuse else k
        if job["_like"] == k and not (reuse and sig in again["drawn"]):
            todo.append(k)
    said["prepare_seconds"] = round(time.monotonic() - start, 1)
    todo.sort(key=lambda k: -sum(len(n["nodes"]) for n in work[k]["spec"]["nets"]))
    rows = {}
    with ProcessPoolExecutor(jobs, max_tasks_per_child=1) as pool:
        plain = [{k: v for k, v in work[i].items() if k[0] != "_"} for i in todo]
        rows.update(zip(todo, pool.map(draw_one, plain)))
    again["cpu"] += sum(r["seconds"] for r in rows.values())
    again["drawn"] |= {work[k]["_sig"]: (work[k], row) for k, row in rows.items()}
    for k, job in enumerate(work):
        if k in rows:
            continue
        old, like = again["drawn"][job["_sig"]]
        refs = {v: r for r, v in job["_refs"].items()}
        nets = {v: n for n, v in job["_nets"].items()}
        rows[k] = {**like, "sheet": job["sheet"], "block": job["block"], "seconds": 0.0,
                   "like": old["sheet"] + "/" + old["block"],
                   **({"text": reworded(like["text"], {r: refs[v] for r, v in old["_refs"].items()},
                                        {n: nets[v] for n, v in old["_nets"].items()})}
                      if "text" in like else {})}
    said["draw_seconds"] = round(time.monotonic() - start, 1)
    said["cpu_seconds"] = round(again["cpu"], 1)
    more = further_sheets(work, rows, function, page) if blocks and again["round"] < 4 else {}
    if more:                    # a net between two sheets of a function needs a port: draw those blocks
        moved = {**spec, "parts": [{**p, "sheet": more["to"].get(
            (p["sheet"], p.get("subsystem") or "other"), p["sheet"])} for p in spec["parts"]]}
        kept = {p["sheet"]: function.get(p["sheet"], p["sheet"]) for p in moved["parts"]}
        return compose(moved, out, max_parts=max_parts, seconds=seconds, jobs=jobs, variant=variant,
                       reuse=reuse, evals=evals, page=page, wired=wired, titles=titles,
                       _again={**again, "function": kept | more["function"], "round": again["round"] + 1})
    said["further_sheets"] = {s: f for s, f in function.items() if s != f}
    drawn, papers = set(), {}
    for s in sheets:
        mine = [rows[k] for k, j in enumerate(work) if j["sheet"] == s]
        if all(r["result"] == "drawn" for r in mine):
            text, papers[s] = page_text(pages[s], mine, title_of(s, function))
            pages[s]["file"].write_text(text)
            drawn.add(s)
    said["papers"] = papers
    said["left_over"] = sorted({f.name for f in out.glob("*.kicad_sch")} - {pages[s]["file"].name for s in sheets}
                               - {f"{name}.kicad_sch"})     # of an earlier run: no part of this project
    said["not_drawn"] = [s for s in sheets if s not in drawn]
    root = out / f"{name}.kicad_sch"
    said["parts_not_drawn"] = sum(p["sheet"] not in drawn for p in {q["ref"]: q for q in spec["parts"]}.values())
    power = power_map(who, types, where, {n: m for n, (_c, m) in cls.items()})
    got = sheets_of.wired_root(root, [i for i in infos if i["name"] in drawn], root_uuid=root_uuid, project=name, power=power)
    build_pro(out / f"{name}.kicad_pro", sheet_uuid=root_uuid, project_name=name,
              sub_sheets=[(i["instance_uuid"], i["name"]) for i in infos if i["name"] in drawn])
    said["root"] = {"paper": got.get("paper"), "joined_by": "wires", "wire_crossings": got.get("wire_crossings") or []}
    if (tangle := len(said["root"]["wire_crossings"])) > wired:
        said["root"] = {"joined_by": "names", "wire_crossings": [], "crossings_if_wired": tangle,
                        "paper": sheets_of.named_root(root, [i for i in infos if i["name"] in drawn],
                                                      root_uuid=root_uuid, project=name, pack=pack, power=power)}
    nets = [(n["name"], [tuple(x) for x in n["nodes"]]) for n in spec["nets"]]
    same = check_netlist_partition(root, nets)
    said["netlist"] = {k: same.get(k) for k in ("checked", "ok", "merged", "split",
                                                "unverified_pins", "reason") if same.get(k)}
    # the partition check passes over pins it does not see: a sheet that is missing is no pass
    said["netlist"]["ok"] = bool(same.get("ok")) and not said["parts_not_drawn"]
    erc = out / "erc.json"
    subprocess.run([find_kicad_cli(), "sch", "erc", "--format", "json", "-o", str(erc),
                    str(root)], capture_output=True, timeout=120, check=False)
    found = [v for s in json.loads(erc.read_text())["sheets"] for v in s["violations"]]
    for sev in ("error", "warning"):
        said[f"erc_{sev}s"] = dict(collections.Counter(v["type"] for v in found
                                                       if v["severity"] == sev))
    said["total_seconds"] = round(time.monotonic() - start, 1)
    said["sheets"] = [{k: v for k, v in rows[k].items() if k not in ("text", "ink")}
                      for k in range(len(work))]
    return said


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("spec", type=Path)
    a.add_argument("out", type=Path)
    a.add_argument("--plan", type=Path, help='{"sheets": [{"name", "blocks": [{"name", "parts"}]}]}')
    a.add_argument("--max-parts", type=int, default=None)
    a.add_argument("--seconds", type=float, default=40)
    a.add_argument("--jobs", type=int, default=4)
    a.add_argument("--variant", choices="ABCD", default="D")
    a.add_argument("--evals", type=int, default=None)
    a.add_argument("--page", choices=[p[0] for p in PAPERS], default="A3")
    a.add_argument("--wired", type=int, default=3, help="crossings up to which the root is wired")
    a.add_argument("--no-blocks", action="store_true")
    a.add_argument("--no-reuse", action="store_true")
    o = a.parse_args()
    the_spec, titles = json.loads(o.spec.read_text()), {}
    if o.plan:
        plan = json.loads(o.plan.read_text())
        at = {r: (s["name"], b["name"]) for s in plan["sheets"] for b in s["blocks"]
              for r in b["parts"]}
        if lost := {p["ref"] for p in the_spec["parts"]} ^ set(at):
            raise SystemExit(f"the plan and the circuit differ in the parts {sorted(lost)}")
        new, titles = plan.get("net_names") or {}, plan.get("titles") or {}
        taken = {n["name"] for n in the_spec["nets"]}
        the_spec["nets"] = [{**n, "name": new[n["name"]] if new.get(n["name"]) not in (None, *taken)
                             else n["name"]} for n in the_spec["nets"]]
        the_spec["parts"] = [{**p, "sheet": at[p["ref"]][0], "subsystem": at[p["ref"]][1]}
                             for p in the_spec["parts"]]
    print(json.dumps(compose(the_spec, o.out, max_parts=o.max_parts, seconds=o.seconds,
                             jobs=o.jobs, variant=o.variant, blocks=not o.no_blocks,
                             reuse=not o.no_reuse, evals=o.evals, page=o.page, wired=o.wired, titles=titles), indent=1))
