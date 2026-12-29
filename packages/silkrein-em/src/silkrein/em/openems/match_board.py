"""The matching slots of a board: which part is which slot, and what goes in it.

:func:`find_chain` walks the nets from an antenna (or its u.FL
connector) towards the radio and names each two-pad L / C / R it meets by its
slot in the pi, T or L footprint: series between two signal nets, shunt to a
reference net. It is electrical, not geometric: the netlist on the pads decides,
so an unrouted board reads the same. The walk follows
:func:`~.chip_antenna_static._feed_chain`'s idea and adds the order, which a
matching network cannot do without.

:func:`write_values` writes the values back. It edits the text of the
named footprints' ``Value`` property and ``(attr … dnp)`` token and nothing
else, so putting the old values back gives the old file byte for byte. The
schematic is not touched: KiCad's *Update PCB from Schematic* puts its values
back over these until the schematic says the same.
"""
from __future__ import annotations

import re
from pathlib import Path

from silkrein.analysis.analysis.pdn import _parse_pcb
from silkrein.core import sexpr
from silkrein.core.analysis.pdn_parse import _net_name_of, _net_tables
from silkrein.core.authoring.sch.net_roles import is_ground_net, is_power_net
from silkrein.core.pad_copper import _balanced_end

from .chip_antenna_static import _footprint_node, _property
from .ifa_lumped_match import MATCH_PROPERTY
from .match_tuner import DNP, LAYOUTS, Part, read_value, slot_role

__all__ = ["feed_parts", "find_chain", "is_dnp", "is_ground_name", "pad_nets", "roles_of",
           "write_values"]

#: Radio grounds :func:`~silkrein.core.authoring.sch.net_roles.is_ground_net`
#: does not know.
_RF_GROUND = {"RFGND", "RF_GND", "GND_RF", "GNDRF", "ANT_GND", "GND_ANT"}
#: Reference letters that can hold a matching part. Anything else on the feed
#: (a TVS, a connector, a test point) is reported, not taken for a slot.
_SLOT_PREFIX = {"L", "C", "R", "Z", "FB"}
_MAX_SERIES = 8
_BY_ROLES = {tuple(slot_role(s) for s in slots): (name, slots)
             for name, layouts in LAYOUTS.items() for slots in layouts}
_BY_ROLES[("series",)] = ("series", ("series",))
_BY_ROLES[("shunt",)] = ("shunt", ("shunt_antenna",))
#: Properties that order a part by number: stale once its value changes.
_ORDER_FIELDS = re.compile(
    r"mpn|lcsc|mouser|digi-?key|manufacturer.?part|mfg.?part|part.?number|jlc", re.IGNORECASE)


def is_ground_name(net: str) -> bool:
    """A reference net by name, on any sheet, when the caller names none."""
    bare = net.rsplit("/", 1)[-1]
    return is_ground_net(bare) or bare.upper() in _RF_GROUND


def _read_board(pcb_path: Path | str) -> dict:
    """The parsed board, or ``ValueError`` for a file that is not one."""
    path = Path(pcb_path)
    with path.open(encoding="utf-8") as fh:
        head = fh.read(200)
    if not head.lstrip().startswith("(kicad_pcb"):
        msg = f"{path.name} is not a KiCad board file (.kicad_pcb)"
        raise ValueError(msg)
    return _parse_pcb(path)


def _prefix(ref: str) -> str:
    m = re.match(r"[A-Za-z]+", ref)
    return m.group(0).upper() if m else ""


# ---------------------------------------------------------------------------
# reading the chain
# ---------------------------------------------------------------------------

def _parts_by_ref(pcb: dict) -> dict[str, list]:
    out: dict[str, list] = {}
    for pad in pcb["all_pads"]:
        out.setdefault(pad.ref, []).append(pad)
    return out


def _ground_nets(names: set, given: list | None) -> set:
    if given:
        missing = [n for n in given if n not in names]
        if missing:
            msg = f"reference net(s) not on this board: {', '.join(map(repr, missing))}"
            raise ValueError(msg)
        return set(given)
    found = {n for n in names if is_ground_name(n)}
    if not found:
        msg = ("no ground net recognised on this board; name it in find_match_network's "
               "reference_nets")
        raise ValueError(msg)
    return found


def _antenna_net(nets_of: dict, antenna_ref: str | None, net: str | None,
                 ground: set, names: set) -> str:
    if net is not None:
        if net not in names:
            msg = f"no net {net!r} on this board"
            raise ValueError(msg)
        if net in ground:
            msg = f"{net!r} is a reference net, not the antenna's"
            raise ValueError(msg)
        return net
    if antenna_ref is None:
        msg = ("name the antenna: antenna_ref (its footprint, or the u.FL "
               "connector it plugs into) or net")
        raise ValueError(msg)
    if antenna_ref not in nets_of:
        msg = f"no footprint {antenna_ref!r} with pads on this board"
        raise ValueError(msg)
    signal = sorted({n for n in nets_of[antenna_ref] if n and n not in ground})
    if len(signal) != 1:
        what = "no signal net" if not signal else f"{len(signal)} signal nets {signal}"
        msg = f"{antenna_ref!r} has {what}; name the feed with net="
        raise ValueError(msg)
    return signal[0]


def _two_nets(nets: list) -> bool:
    return len(nets) == 2 and all(nets) and nets[0] != nets[1]


def _two_pad_nets(ref: str, nets: list) -> tuple | None:
    """The two nets of a part a slot can hold, else ``None``."""
    return (nets[0], nets[1]) if _prefix(ref) in _SLOT_PREFIX and _two_nets(nets) else None


def _walk_chain(doc, nets_of: dict, start: str, ground: set, antenna_ref: str | None) -> dict:
    """From the antenna's net to the radio's: rows in antenna → source order.
    Where the feed branches, a branch whose part is marked DNP is open: a board
    that can fit either of two antennas has one."""
    rows: list[dict] = []
    others: list[dict] = []
    open_branches: list[dict] = []
    seen: set = {antenna_ref}
    net = start
    for _ in range(_MAX_SERIES + 1):
        series = []
        for ref, nets in sorted(nets_of.items()):
            if ref in seen or net not in nets:
                continue
            pair = _two_pad_nets(ref, nets)
            if pair is None:
                others.append({"ref": ref, "net": net})
                continue
            far = pair[1] if pair[0] == net else pair[0]
            if far in ground:
                rows.append({"ref": ref, "role": "shunt", "net": net})
                seen.add(ref)
            else:
                series.append((ref, far))
        if not series:
            return {"rows": rows, "others": others, "source_net": net,
                    "open_branches": open_branches}
        if len(series) > 1:
            fitted = [s for s in series if _describe(doc, s[0])["installed"] != "DNP"]
            if len(fitted) == 1:
                open_branches += [{"ref": r, "net": net} for r, _ in series if r != fitted[0][0]]
                seen.update(r["ref"] for r in open_branches)
                series = fitted
        if len(series) > 1:
            msg = (f"the feed branches on net {net!r}: {', '.join(r for r, _ in series)} "
                   "all leave it in series. Mark every branch but the one in "
                   "use DNP, or pass topology and assign the values by reference")
            raise ValueError(msg)
        ref, far = series[0]
        rows.append({"ref": ref, "role": "series", "net": net, "to": far})
        seen.add(ref)
        net = far
    msg = (f"more than {_MAX_SERIES} series parts from net {start!r}: this is not "
           "a matching network")
    raise ValueError(msg)


def roles_of(pcb_path: Path | str, refs: set) -> dict[str, str]:
    """``series`` / ``shunt`` for each of ``refs`` that is a two-pad L / C / R:
    shunt with one pad on a ground net. Nothing on a board with no such net."""
    pcb = _read_board(pcb_path)
    names = pcb["net_names"]
    out = {}
    for ref, pads in _parts_by_ref(pcb).items():
        pair = _two_pad_nets(ref, [names.get(p.net_id) for p in pads]) if ref in refs else None
        if pair:
            out[ref] = "shunt" if any(is_ground_name(n) for n in pair) else "series"
    return out


def is_dnp(fp) -> bool:
    """Is the footprint node marked do-not-populate?"""
    return any(sexpr._sym(t) == "dnp" for t in (sexpr.first(fp, "attr") or [])[1:])


def pad_nets(fp, names: dict) -> list:
    """The net name of each pad with copper, ``""`` for none, in either net dialect
    (``names`` is the board's net table)."""
    return [_net_name_of(pad, names) for pad in sexpr.find_all(fp, "pad")
            if any(str(ly).endswith(".Cu") for ly in (sexpr.first(pad, "layers") or [])[1:])]


def feed_parts(doc, antenna_ref: str) -> tuple[set, list[dict]]:
    """``(start, rows)`` (#636): the nets the feed of ``antenna_ref`` starts from, the two-pad
    parts on it, and every part tagged as its match, wherever that one is.

    ``start`` is the nets of the antenna's pads that are neither a known ground name nor
    poured, or its one poured net when that leaves none; empty for an antenna no footprint
    names. The walk goes through each fitted series part and ends at ground (known names
    and poured nets) and at a supply rail. ``role`` is what a part does by the nets on its
    pads, ``None`` for one off the feed or that joins it to neither ground nor another net
    of it. ``place`` counts the series parts between it and the antenna; a series part
    counts half of itself."""
    names = _net_tables(doc)[0]
    fps = [(fp, _property(fp, "Reference") or "", pad_nets(fp, names))
           for fp in sexpr.find_all(doc, "footprint")]
    poured = {_net_name_of(z, names) for z in sexpr.find_all(doc, "zone")} - {""}
    own = {n for _fp, ref, nets in fps if ref == antenna_ref
           for n in nets if n and not is_ground_name(n)}
    start = own - poured or (own if len(own) == 1 else set())
    ground = {n for *_, nets in fps for n in nets if n and is_ground_name(n)} | poured - start
    parts = []
    for fp, ref, nets in fps:
        tagged = _property(fp, MATCH_PROPERTY) == antenna_ref
        if tagged or (ref != antenna_ref and _two_nets(nets)):
            row = {"fp": fp, "ref": ref, "nets": nets, "match_of": _property(fp, MATCH_PROPERTY),
                   "value": _property(fp, "Value") or "", "part": _fitted(fp, ref),
                   "lcr": _prefix(ref) in _SLOT_PREFIX}
            series = (_property(fp, "Antenna_Match_Role") or "").lower() == "series"
            parts.append((row, tagged, series if tagged else row["part"] != DNP))
    at = dict.fromkeys(start, 0)
    reached = list(at)
    for net in reached:                                    # grows as the walk goes on
        for row, tagged, through in parts:
            if not through or net not in row["nets"] or len(row["nets"]) != 2:
                continue
            far = row["nets"][row["nets"][0] == net]
            # a tagged series part may lead to a poured feed line
            if far and far not in at and not is_ground_name(far) and (
                    tagged or not (far in ground or is_power_net(far.rsplit("/", 1)[-1]))):
                at[far] = at[net] + 1
                reached.append(far)
    return start, [{**row, **_on_feed(row["nets"], at, ground)} for row, tagged, _ in parts
                   if tagged or at.keys() & set(row["nets"])]


def _on_feed(nets: list, at: dict, ground: set) -> dict:
    """``{net, role, place}`` of a part, ``at`` being how far each net of the feed is
    from the antenna."""
    on, off = sorted({n for n in nets if n in at}, key=at.get), [n for n in nets if n not in at]
    role = place = None
    if len(nets) == 2 and len(on) == 2:
        # between two nets the feed starts from it lies across the port, not in line
        role, place = "series" if at[on[1]] else "shunt", (at[on[0]] + at[on[1]]) / 2
    elif len(nets) == 2 and len(on) == len(off) == 1 and off[0] in ground:
        role, place = "shunt", at[on[0]]
    return {"net": on[0] if on else None, "role": role, "place": place}


def _fitted(fp, ref: str) -> Part | None:
    """What the footprint says is fitted, or ``None`` for a Value that is a part number or
    cannot be read."""
    if is_dnp(fp):
        return DNP
    hint = _prefix(ref) if _prefix(ref) in ("L", "C") else None
    try:
        return read_value(_property(fp, "Value") or "", hint=hint)
    except ValueError:
        return None


def _describe(doc, ref: str) -> dict:
    fp = _footprint_node(doc, ref)
    part = _fitted(fp, ref)
    fields = {str(p[1]): str(p[2]) for p in sexpr.find_all(fp, "property")
              if len(p) >= 3 and _ORDER_FIELDS.search(str(p[1])) and str(p[2])}
    return {"value": _property(fp, "Value") or "", "dnp": is_dnp(fp),
            "installed": part.label if part else None,
            "footprint": str(fp[1]) if len(fp) > 1 else None,
            "layer": str(sexpr.value_of(fp, "layer", "")), "order_fields": fields}


def _assign_slots(chain: list[dict]) -> tuple[str | None, tuple, list[dict], str | None]:
    """``(topology, slot names, the chain rows they name, why not)``: the
    longest footprint that ends at the antenna."""
    roles = tuple(r["role"] for r in chain)
    if not chain:
        return None, (), [], "no two-pad L / C / R part sits between the antenna and the radio"
    n = next(n for n in (3, 2, 1) if len(roles) >= n and roles[-n:] in _BY_ROLES)
    # Two shunt parts on one node are one slot with two parts in it.
    for k in range(max(len(chain) - n, 1), len(chain)):
        if roles[k - 1] == roles[k] == "shunt":
            return None, (), [], (f"{chain[k - 1]['ref']} and {chain[k]['ref']} are both shunt "
                                  f"on net {chain[k]['net']!r}; assign values by reference")
    name, slots = _BY_ROLES[roles[-n:]]
    return name, slots, chain[-n:], None


def find_chain(pcb_path: Path | str, *, antenna_ref: str | None = None, net: str | None = None,
               reference_nets: list | None = None) -> dict:
    """What :func:`~.match_tool.find_match_network` reports. ``ValueError``
    when the feed cannot be followed."""
    pcb = _read_board(pcb_path)
    names = pcb["net_names"]
    nets_of = {ref: [names.get(p.net_id) for p in pads]
               for ref, pads in _parts_by_ref(pcb).items()}
    all_names = {n for n in names.values() if n}
    ground = _ground_nets(all_names, reference_nets)
    start = _antenna_net(nets_of, antenna_ref, net, ground, all_names)
    doc = sexpr.load(pcb_path)
    walk = _walk_chain(doc, nets_of, start, ground, antenna_ref)
    chain = [{**row, **_describe(doc, row["ref"])} for row in reversed(walk["rows"])]
    topology, slots, held, why_not = _assign_slots(chain)
    used = {row["ref"] for row in held}
    upstream = [row["ref"] for row in chain if row["ref"] not in used]
    source = [o["ref"] for o in walk["others"] if o["net"] == walk["source_net"]]
    beside = [o for o in walk["others"] if o["net"] != walk["source_net"]]
    warnings = []
    if why_not:
        warnings.append(why_not)
    elif upstream:
        warnings.append(f"{', '.join(upstream)} sit(s) between the radio and these slots and is "
                        "not modelled by a tune of them")
    warnings += [f"{o['ref']} hangs on {o['net']!r} inside the network; its capacitance is not "
                 "modelled" for o in beside]
    warnings += [f"{o['ref']} leaves {o['net']!r} in series too and is not fitted: its branch is "
                 "taken as open" for o in walk["open_branches"]]
    unread = [row["ref"] for row in held if row["installed"] is None]
    if unread:
        warnings.append(f"the value of {', '.join(unread)} is not an L, C, 0R or DNP this tool "
                        "reads")
    return {"antenna_ref": antenna_ref, "antenna_net": start, "topology": topology,
            "slots": {s: {k: row[k] for k in ("ref", "value", "dnp", "footprint", "layer",
                                              "order_fields")}
                      for s, row in zip(slots, held, strict=True)},
            "installed": {s: row["installed"] for s, row in zip(slots, held, strict=True)},
            "chain": [{k: row[k] for k in ("ref", "role", "net", "value", "dnp")}
                      for row in chain],
            "source": {"net": walk["source_net"], "parts": source},
            "reference_nets": sorted(ground), "warnings": warnings}


# ---------------------------------------------------------------------------
# writing values
# ---------------------------------------------------------------------------

def _children(text: str) -> list[tuple[int, int]]:
    """Spans of the direct child nodes of the node ``text`` holds."""
    spans, k, quoted = [], 1, False
    while k < len(text):
        ch = text[k]
        if quoted:
            if ch == "\\":
                k += 1
            elif ch == '"':
                quoted = False
        elif ch == '"':
            quoted = True
        elif ch == "(":
            end = _balanced_end(text, k)
            spans.append((k, end))
            k = end
            continue
        k += 1
    return spans


_PROPERTY = re.compile(r'\(property\s+"((?:[^"\\]|\\.)*)"\s+"((?:[^"\\]|\\.)*)"')


def _properties(block: str) -> dict[str, tuple[int, int, str]]:
    """``name → (start, end, text)`` of each property's value string."""
    out = {}
    for a, b in _children(block):
        m = _PROPERTY.match(block, a, b)
        if m:
            out[sexpr.unescape(m[1])] = (m.start(2), m.end(2), sexpr.unescape(m[2]))
    return out


def _set_property(block: str, name: str, value: str) -> str:
    prop = _properties(block).get(name)
    if prop is None:
        return block
    return block[:prop[0]] + sexpr.escape(value) + block[prop[1]:]


def _with_property(block: str, name: str, value: str) -> str:
    """``name`` set to ``value``; a footprint without the field gets it, hidden, after
    its last one."""
    if name in _properties(block):
        return _set_property(block, name, value)
    a, b = [span for span in _children(block) if block.startswith("(property", span[0])][-1]
    gap = re.search(r"\s*\Z", block[:a])[0]
    layer = re.search(r'\(layer\s+"([FB])\.', block[:a])
    node = (f'(property "{sexpr.escape(name)}" "{sexpr.escape(value)}" (at 0 0 0) '
            f'(layer "{layer[1] if layer else "F"}.Fab") (hide yes) '
            "(effects (font (size 1 1) (thickness 0.15))))")
    return f"{block[:b]}{gap}{node}{block[b:]}"


def _set_dnp(block: str, dnp: bool) -> str:
    spans = _children(block)
    attr = next(((a, b) for a, b in spans if re.match(r"\(attr[\s)]", block[a:b])), None)
    if attr is None:
        if not dnp:
            return block
        props = [(a, b) for a, b in spans if block.startswith("(property", a)]
        a, b = props[-1]
        gap = block[block.rfind("\n", 0, a):a]
        return f"{block[:b]}{gap}(attr dnp){block[b:]}"
    a, b = attr
    tokens = block[a + 5:b - 1].split()
    if dnp == ("dnp" in tokens):
        return block
    if dnp:
        return f"{block[:b - 1]} dnp{block[b - 1:]}"
    if tokens == ["dnp"]:                      # the whole node, back to its line's start
        return block[:len(block[:a].rstrip())] + block[b:]
    return block[:a] + re.sub(r"\s+dnp\b", "", block[a:b], count=1) + block[b:]


def _footprint_spans(text: str) -> dict[str, list[tuple[int, int]]]:
    root = text.index("(")
    out: dict[str, list[tuple[int, int]]] = {}
    for a, b in _children(text[root:]):
        block = text[root + a:root + b]
        if block.startswith("(footprint"):
            ref = _properties(block).get("Reference")
            if ref:
                out.setdefault(ref[2], []).append((root + a, root + b))
    return out


def _edited(block: str, part: Part, text: str) -> str:
    block = _set_dnp(_set_property(block, "Value", text), part.kind == "DNP")
    if _properties(block).get(MATCH_PROPERTY):
        # The reader's copy of the Value: blank on a part that is on purpose no L or C,
        # so ifa_lumped_match.board_match_findings reports nothing about it.
        block = _set_property(block, "Antenna_Match_Value_SI",
                              f"{part.value_si:.6g}" if part.counts else "")
        if part.counts:
            block = _set_property(block, "Antenna_Match_Kind", part.kind)
    return block


def write_values(text: str, values: dict[str, tuple[Part, str]],
                 orders: dict[str, dict[str, str]] | None = None) -> tuple[str, list[dict]]:
    """The board's text with each ``ref → (part, value text)`` in place, and
    one ``{ref, value: [old, new], dnp: [old, new], stale_order_fields}`` per
    part. ``orders`` is ``ref → {field: text}``, the order numbers to write with it
    (``order_fields: {field: [old, new]}`` in the change). ``ValueError`` for a
    reference that is missing or not unique."""
    spans = _footprint_spans(text)
    changes, edits = [], []
    for ref, (part, label) in values.items():
        found = spans.get(ref, [])
        if len(found) != 1:
            msg = f"{len(found)} footprints named {ref!r} on this board; expected one"
            raise ValueError(msg)
        a, b = found[0]
        old = text[a:b]
        props = _properties(old)
        if "Value" not in props:
            msg = f"footprint {ref!r} has no Value property"
            raise ValueError(msg)
        new = _edited(old, part, label)
        was = props["Value"][2]
        order = (orders or {}).get(ref, {})
        for name, number in order.items():
            new = _with_property(new, name, number)
        stale = {n: p[2] for n, p in props.items()
                 if _ORDER_FIELDS.search(n) and p[2] and n not in order
                 and p[2] not in order.values()}
        moved = {n: [props[n][2] if n in props else None, v] for n, v in order.items()}
        reordered = was != label or any(a != b for a, b in moved.values())
        old_dnp = _set_dnp(old, True) == old
        edits.append((a, b, new))
        changes.append({"ref": ref, "value": [was, label],
                        "dnp": [old_dnp, part.kind == "DNP"],
                        **({"order_fields": moved} if moved else {}),
                        "stale_order_fields": stale if part.kind != "DNP" and reordered
                        else {}})
    for a, b, new in sorted(edits, reverse=True):
        text = text[:a] + new + text[b:]
    return text, changes
