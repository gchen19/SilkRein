"""Change the CIRCUIT of an existing ``.kicad_sch``: add a part, remove a part,
connect two pins (SR-2583).

``schematic_edit`` repositions what is already there and refuses any netlist
change. These three are its complement for a schematic the tools did not
generate (a brownfield sheet): they change the netlist on purpose, and they do it
without disturbing a byte they were not asked to touch.

**Why in place, not extract → rebuild.** Measured on ``solar_charger`` (SR-2583):
the 4b-8 round trip re-places and re-draws the sheet, so none of the hand-drawn
wires survive it. Here the tree is parsed only to reason about pins and nets; the
file changes by splicing text (``schematic_splice``): whole items are deleted,
new ones inserted, and every other byte stays the user's.

**What each edit returns** — the ``_run_with_drc`` shape with ERC as the signal,
plus the netlist: ``{ok, op, …, netlist_delta, erc_delta, lex_delta, written}``.
``netlist_delta`` is kicad-cli's netlist before vs after (components and nets
added / removed / renamed). Each op also states the partition it MEANS to
produce and is written only when kicad-cli agrees — an ``add_part`` that
silently touched a neighbour's wire is refused, not reported.

**Hierarchy.** One sheet file is edited at a time. A new symbol gets the
``(instances …)`` path of the sheet it lands on (root or sub-sheet). A sheet
drawn more than once, a hierarchical sheet symbol named as a part, and a ref
that lives on another sheet are each REFUSED by name.
"""
from __future__ import annotations

import copy
from pathlib import Path

from .schematic_circuit_hier import HierarchyError, hierarchy_of, sheet_symbol_named
from .schematic_circuit_route import route_wire
from .schematic_circuit_verify import expectation_gap, partition, report, run_oracles
from .schematic_edit import (
    EditError,
    _bodies,
    _clone_carrier,
    _find_all,
    _local_label,
    _stub_terminal_carriers,
    _stub_to_no_connect,
)
from .schematic_edit_model import (
    NetModel,
    child,
    children,
    fnum,
    is_power,
    lib_id_of,
    new_uuid,
    on_grid,
    on_interior,
    place_offset,
    private_chain,
    prop,
    q,
    snap_half_up,
    sym,
)
from .schematic_edit_places import open_ways, place_fallback, place_new
from .schematic_splice import Doc, SpliceError

MIN_VERSION = 20231120          # KiCad 8: the instance layout written here
_NAMED = ("label", "glyph")


def _open(text: str) -> Doc:
    try:
        doc = Doc.parse(text)
    except SpliceError as e:
        raise EditError(str(e)) from e
    if doc.version < MIN_VERSION:
        msg = (f"schematic format version {doc.version} predates KiCad 8 "
               f"({MIN_VERSION}); open and save it in KiCad first")
        raise EditError(msg)
    return doc


def _parts(doc: Doc) -> list[str]:
    return sorted({prop(s, "Reference") or "" for s in doc.sheet.instances()
                   if not is_power(s)})


def _instances(doc: Doc, ref: str) -> list[list]:
    insts = [s for s in doc.sheet.instances_of(ref) if not is_power(s)]
    if insts:
        return insts
    block = sheet_symbol_named(doc.tree, ref)
    if block is not None:
        msg = (f"{ref!r} is a hierarchical sheet symbol on this sheet (file "
               f"{block}), not a part: sheet symbols and their pins are not edited "
               f"here — pass {block} as sch_path to edit what is inside it")
        raise EditError(msg)
    msg = f"no placed part {ref!r} on this sheet; parts here: {', '.join(_parts(doc)[:80])}"
    raise EditError(msg)


def _pin(doc: Doc, spec: str):
    ref, _, num = str(spec).partition(".")
    if not ref or not num:
        msg = f"a pin is written 'REF.PIN' (e.g. 'R4.2'), got {spec!r}"
        raise EditError(msg)
    pins = [p for inst in _instances(doc, ref) for p in doc.sheet.pins_of(inst)]
    hit = [p for p in pins if p.number == num]
    if not hit:
        msg = (f"{ref} has no pin {num!r} on this sheet; its pins: "
               f"{', '.join(sorted({p.number for p in pins}))}")
        raise EditError(msg)
    return ref, hit[0]


# --- add_part -------------------------------------------------------------------

def _field(lib_prop: list, value: str, origin, rot: int, mirror) -> list:
    at = child(lib_prop, "at") or [sym("at"), 0, 0, 0]
    dx, dy = place_offset(float(at[1]), float(at[2]), rot, mirror)
    ang = (round(float(at[3]) if len(at) >= 4 else 0.0) - rot) % 180
    node = [sym("property"), str(lib_prop[1]), value,
            [sym("at"), fnum(origin[0] + dx), fnum(origin[1] + dy), ang]]
    node += [copy.deepcopy(c) for c in lib_prop[3:]
             if isinstance(c, list) and str(c[0]) not in ("at", "id")]
    return node


def _flag(top: list, tag: str, default: str):
    c = child(top, tag)
    return [sym(tag), c[1] if c is not None and len(c) >= 2 else sym(default)]


def _instance_node(doc: Doc, top: list, *, lib_id, ref, origin, rot, mirror, unit,
                   overrides: dict, project: str, paths: list[str]) -> list:
    node = [sym("symbol"), [sym("lib_id"), lib_id],
            [sym("at"), fnum(origin[0]), fnum(origin[1]), rot]]
    if mirror:
        node.append([sym("mirror"), sym(mirror)])
    node += [[sym("unit"), unit], _flag(top, "exclude_from_sim", "no"),
             _flag(top, "in_bom", "yes"), _flag(top, "on_board", "yes"),
             [sym("dnp"), sym("no")], [sym("uuid"), new_uuid()]]
    seen = set()
    for lp in children(top, "property"):
        name = str(lp[1])
        seen.add(name)
        val = ref if name == "Reference" else str(overrides.get(name, lp[2]))
        node.append(_field(lp, val, origin, rot, mirror))
    for name, val in overrides.items():
        if name not in seen:
            node.append([sym("property"), name, str(val),
                         [sym("at"), fnum(origin[0]), fnum(origin[1]), 0],
                         [sym("effects"), [sym("font"), [sym("size"), 1.27, 1.27]],
                          [sym("hide"), sym("yes")]]])
    nums = []
    for num, *_ in doc.sheet.lib_pins(lib_id, unit, 1):
        if num not in nums:
            nums.append(num)
    node += [[sym("pin"), n, [sym("uuid"), new_uuid()]] for n in nums]
    node.append([sym("instances"), [sym("project"), project, *[
        [sym("path"), p, [sym("reference"), ref], [sym("unit"), unit]] for p in paths]]])
    return node


def _touching(model: NetModel, pt) -> str | None:
    """What already sits on ``pt`` — a new pin tip there would connect silently."""
    for a in model.anchors.get(q(pt), []):
        who = prop(a.node, "Reference") if a.kind in ("pin", "glyph") else a.name
        return f"{a.kind} {who or ''}".strip()
    for _w, a, b in model.wires:
        if q(pt) in (q(a), q(b)) or on_interior(pt, a, b):
            return "a wire"
    return None


def _inside_body(doc: Doc, pts: list) -> str | None:
    """The part whose drawn body contains one of ``pts`` (a new symbol dropped on
    top of an IC reads as that IC's pin — the render showed exactly that)."""
    for x0, y0, x1, y1 in _bodies(doc.tree):
        if any(x0 < x < x1 and y0 < y < y1 for x, y in pts):
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            near = min(doc.sheet.instances(), default=None, key=lambda s: (
                (float(child(s, "at")[1]) - cx) ** 2 + (float(child(s, "at")[2]) - cy) ** 2))
            return (prop(near, "Reference") if near is not None else None) or "another symbol"
    return None


def _units_of(top: list) -> set[int]:
    out = set()
    for sub in children(top, "symbol"):
        parts = str(sub[1]).rsplit("_", 2)
        try:
            if children(sub, "pin") and int(parts[-2]) > 0:
                out.add(int(parts[-2]))
        except (ValueError, IndexError):
            continue
    return out


def _symbol_for(doc: Doc, lib_id: str, lib_block: list | None) -> tuple[list, bool]:
    """The lib symbol to place, and whether it has to be embedded first."""
    top = doc.sheet.lib.get(lib_id)
    if top is not None:
        return top, False
    if lib_block is None:
        msg = f"no symbol {lib_id!r} in this sheet's lib_symbols and none was resolved"
        raise EditError(msg)
    top = copy.deepcopy(lib_block)
    top[1] = lib_id                        # the entry is ALWAYS library-qualified
    doc.sheet.lib[lib_id] = top
    return top, True


def _check_clear(doc: Doc, ref: str, origin, pins: list) -> None:
    """Refuse a position whose pins touch copper or that sits on another body."""
    model = NetModel(doc.sheet)
    for p in pins:
        hit = _touching(model, p.world)
        if hit:
            msg = (f"{ref}.{p.number} would land on {hit} at ({fnum(p.world[0])}, "
                   f"{fnum(p.world[1])}) and connect to it silently; place the part "
                   "clear of existing copper, then connect_pins")
            raise EditError(msg)
    inside = _inside_body(doc, [origin, *(p.world for p in pins)])
    if inside:
        msg = (f"({fnum(origin[0])}, {fnum(origin[1])}) puts {ref} inside the body of "
               f"{inside}; pick a position on open sheet")
        raise EditError(msg)


def apply_add_part(text: str, *, lib_id: str, ref: str, x_mm: float, y_mm: float,
                   rotation: int = 0, mirror: str | None = None, unit: int = 1,
                   value: str | None = None, footprint: str | None = None,
                   fields: dict | None = None, lib_block: list | None = None,
                   project: str = "", paths: list[str] | None = None) -> dict:
    """Pure core: place one new symbol in the sheet ``text``. ``lib_block`` is the
    parsed ``(symbol "Lib:Name" …)`` to embed when the sheet does not carry it."""
    doc = _open(text)
    if ":" not in lib_id:
        msg = f"lib_id must be library-qualified ('Device:R'), got {lib_id!r}"
        raise EditError(msg)
    if rotation not in (0, 90, 180, 270) or mirror not in (None, "x", "y"):
        msg = "rotation must be 0/90/180/270 and mirror None, 'x' or 'y'"
        raise EditError(msg)
    if doc.sheet.instances_of(ref):
        msg = f"{ref} is already placed on this sheet"
        raise EditError(msg)
    top, lib_added = _symbol_for(doc, lib_id, lib_block)
    units = _units_of(top)
    if not doc.sheet.lib_pins(lib_id, unit, 1):
        msg = f"{lib_id} has no pins in unit {unit} (units with pins: {sorted(units)})"
        raise EditError(msg)

    def pins_at(origin):
        probe = [sym("symbol"), [sym("lib_id"), lib_id],
                 [sym("at"), origin[0], origin[1], rotation],
                 *([[sym("mirror"), sym(mirror)]] if mirror else []), [sym("unit"), unit]]
        return doc.sheet.pins_of(probe)

    origin = (float(x_mm), float(y_mm))
    first = pins_at(origin)[0].world
    corr = (snap_half_up(first[0]) - first[0], snap_half_up(first[1]) - first[1])
    origin = (origin[0] + corr[0], origin[1] + corr[1])
    pins = pins_at(origin)
    _check_clear(doc, ref, origin, pins)
    overrides = dict(fields or {})
    if value is not None:
        overrides["Value"] = value
    if footprint is not None:
        overrides["Footprint"] = footprint
    node = _instance_node(doc, top, lib_id=lib_id, ref=ref, origin=origin, rot=rotation,
                          mirror=mirror, unit=unit, overrides=overrides, project=project,
                          paths=paths or [])
    if lib_added:
        doc.insert_lib_symbol(top)
    doc.insert([node])
    warnings = []
    if len(units) > 1:
        warnings.append(f"{lib_id} has units {sorted(units)}; only unit {unit} was placed "
                        "(ERC reports the others as missing)")
    if not all(on_grid(p.world) for p in pins):
        warnings.append("some pins are off the 1.27 mm grid")
    return {"text": doc.result(), "warnings": warnings, "lib_symbol_added": lib_added,
            "grid_snap_mm": [fnum(corr[0]), fnum(corr[1])],
            "placed": {"ref": ref, "lib_id": lib_id, "unit": unit,
                       "at": [fnum(origin[0]), fnum(origin[1])], "rotation": rotation,
                       "mirror": mirror, "value": prop(node, "Value"),
                       "pins": {p.number: [fnum(p.world[0]), fnum(p.world[1])]
                                for p in pins}}}


# --- remove_part ----------------------------------------------------------------

def _connections(model: NetModel, pt, gone: set, own: set) -> int:
    """How many things still meet at ``pt`` once ``gone`` wires and ``own`` pins
    are removed: wire ends and pins count one, a wire passing through counts two."""
    n = sum(1 for w in model.wire_ends.get(q(pt), []) if id(w) not in gone)
    n += sum(1 for a in model.anchors.get(q(pt), []) if a.kind == "pin" and id(a) not in own)
    n += sum(2 for w, a, b in model.wires if id(w) not in gone and on_interior(pt, a, b))
    return n


def apply_remove_part(text: str, ref: str) -> dict:
    """Pure core: delete ``ref`` (every unit on this sheet), the wires that served
    only its pins, and whatever would be left dangling by that."""
    doc = _open(text)
    insts = _instances(doc, ref)
    model = NetModel(doc.sheet)
    moved = {id(i) for i in insts}
    removed = {"wires": 0, "labels": [], "power_glyphs": [], "no_connects": 0,
               "junctions": 0}
    gone: set[int] = set()
    own_all: set[int] = set()
    checks = []

    def drop_carrier(a):
        doc.remove(a.node)
        if a.kind == "label":
            removed["labels"].append(a.name)
        elif a.kind == "glyph":
            removed["power_glyphs"].append(a.name or prop(a.node, "Value"))
        elif a.kind == "no_connect":
            removed["no_connects"] += 1

    for inst in insts:
        for pin in doc.sheet.pins_of(inst):
            at_tip = model.anchors.get(q(pin.world), [])
            own = {id(a) for a in at_tip if a.pin is not None and id(a.pin.owner) in moved}
            own_all |= own
            others = [a for a in at_tip if id(a) not in own]
            mid = any(on_interior(pin.world, a, b) for _w, a, b in model.wires)
            if not model.wire_ends.get(q(pin.world)) and not mid:
                if not any(a.kind in ("pin", "junction") for a in others):
                    for a in others:               # would dangle on a bare point
                        drop_carrier(a)
                continue
            terminal, dropped = private_chain(model, pin.world, own)
            for w in dropped:
                if id(w) not in gone:
                    gone.add(id(w))
                    doc.remove(w)
                    removed["wires"] += 1
            tail = (_stub_terminal_carriers(model, terminal, dropped)
                    or _stub_to_no_connect(model, terminal, dropped))     # #1312
            for a in tail or ():
                drop_carrier(a)
            checks.append(terminal if terminal is not None else pin.world)
            checks.append(pin.world)
    for pt in checks:
        for a in model.anchors.get(q(pt), []):
            if a.kind == "junction" and _connections(model, pt, gone, own_all) < 3:
                removed["junctions"] += doc.remove(a.node)
    lib_id = lib_id_of(insts[0]) or ""
    for inst in insts:
        doc.remove(inst)
    still = any(lib_id_of(s) == lib_id for s in doc.sheet.instances() if id(s) not in moved)
    lib_removed = bool(lib_id) and not still and doc.remove_lib_symbol(lib_id)
    return {"text": doc.result(), "warnings": [],
            "removed": {"ref": ref, "lib_id": lib_id, "units": len(insts), **removed,
                        "lib_symbol": lib_removed}}


# --- connect_pins ---------------------------------------------------------------

def _global_label(name: str, pt, outward) -> list:
    ang = {(1, 0): 0, (-1, 0): 180, (0, -1): 90, (0, 1): 270}[(int(outward[0]), int(outward[1]))]
    just = "left" if ang in (0, 90) else "right"
    return [sym("global_label"), name, [sym("shape"), sym("bidirectional")],
            [sym("at"), fnum(pt[0]), fnum(pt[1]), ang],
            [sym("effects"), [sym("font"), [sym("size"), 1.27, 1.27]],
             [sym("justify"), sym(just)]],
            [sym("uuid"), new_uuid()],
            [sym("property"), "Intersheetrefs", "${INTERSHEET_REFS}",
             [sym("at"), fnum(pt[0]), fnum(pt[1]), 0],
             [sym("effects"), [sym("font"), [sym("size"), 1.27, 1.27]],
              [sym("hide"), sym("yes")]]]]


def _rename_glyph(node: list, taken: set[str]) -> None:
    """Give a cloned power glyph a reference no sheet of the project uses."""
    cur = prop(node, "Reference") or ""
    if cur not in taken:
        taken.add(cur)
        return
    n = 1
    while f"#PWR_MCP{n}" in taken:
        n += 1
    new = f"#PWR_MCP{n}"
    taken.add(new)
    for p in children(node, "property"):
        if str(p[1]) == "Reference":
            p[2] = new
    for r in _find_all(node, "reference"):
        r[1] = new


def _a_part_pin(model: NetModel, net) -> tuple[str, str] | None:
    for lst in model.anchors.values():
        for a in lst:
            if a.kind == "pin" and model.net(a.pt) == net:
                return (prop(a.node, "Reference") or "", a.pin.number)
    return None


def _join_pins(doc: Doc, model: NetModel, out: dict, names: tuple, ref_a: str, a, b,
               mode: str) -> None:
    """Add to the sheet what joins pin ``a`` to pin ``b``: a trimmed wire, else a label at a
    free place."""
    pin, to_pin = names
    out["to"] = to_pin
    why = None
    if mode != "label":
        nodes, info, why = route_wire(doc.sheet, a, b.world)
        if why and mode == "wire":
            msg = (f"no clean wire from {pin} to {to_pin}: {why}; use mode='auto' "
                   "or 'label', or move a part first")
            raise EditError(msg)
        if not why:
            out.update(how="wire", points=info["points"])
            out["junctions_added"] = len(info["junctions"])
            doc.tree.extend(nodes)
            return
    info = place_fallback(doc.sheet, ref_a, a, b.world, b)
    out.update(how="label", label=info, **({"reason": why} if why else {}))


def _join_net(doc: Doc, model: NetModel, out: dict, a, net: str, label_kind: str):
    """``(joined, target_pin, carriers)``: put pin ``a`` on the net called ``net``, its label at
    a free place; ``joined`` is false when it is already there."""
    out["net"] = net
    carriers = [x for lst in model.anchors.values() for x in lst
                if x.kind in _NAMED and x.name == net]
    if model.net(a.world) in {model.net(x.pt) for x in carriers}:
        return False, None, carriers
    if carriers:
        rank = {"label": 0, "global_label": 1, "hierarchical_label": 2}
        src = min(carriers, key=lambda x: rank.get(str(x.node[0]), 9))
        nodes, info = _clone_carrier(doc.sheet, src, a)
        out.update(how="label", label=info | place_new(doc.sheet, nodes, [open_ways(model, a)]))
        return True, _a_part_pin(model, model.net(src.pt)), carriers
    make = _global_label if label_kind == "global" else _local_label
    nodes = [make(net, a.world, a.outward)]
    out.update(how="label", label={"label": net, "fresh": True, "kind": str(nodes[0][0]),
                                   **place_new(doc.sheet, nodes, [open_ways(model, a)])})
    out["warnings"].append(
        f"no net named {net!r} on this sheet: placed a new {label_kind} label. "
        + ("It joins same-named GLOBAL labels on other sheets, not power symbols' "
           "rails unless the names match." if label_kind == "global" else
           "A local label does not join a same-named net on another sheet."))
    return True, None, carriers


def apply_connect_pins(text: str, pin: str, *, to_pin: str | None = None,
                       net: str | None = None, mode: str = "auto",
                       label_kind: str = "local", taken_refs: set | None = None) -> dict:
    """Pure core: join ``pin`` to ``to_pin`` (wire or label) or onto ``net`` (label)."""
    if (to_pin is None) == (net is None):
        msg = "give exactly one of to_pin ('REF.PIN') or net (a net name)"
        raise EditError(msg)
    if mode not in ("auto", "wire", "label") or label_kind not in ("local", "global"):
        msg = "mode is 'auto', 'wire' or 'label'; label_kind is 'local' or 'global'"
        raise EditError(msg)
    if net is not None and mode == "wire":
        msg = "a net NAME is joined with a label: use mode='label' (or 'auto') with net="
        raise EditError(msg)
    doc = _open(text)
    there = [c for c in doc.tree if isinstance(c, list)]   # kept alive, so no id is used again
    known = {id(c) for c in there}
    ref_a, a = _pin(doc, pin)
    model = NetModel(doc.sheet)
    out = {"from": pin, "warnings": [], "no_connects_removed": 0, "junctions_added": 0}
    ends = [a]
    carriers: list = []
    target = None                              # a (ref, pin) the joined net must hold
    b = None
    if to_pin is not None:
        ref_b, b = _pin(doc, to_pin)
        ends.append(b)
        target = (ref_b, b.number)
        if model.net(a.world) == model.net(b.world):
            return {"text": text, "already_connected": True, "expect": None,
                    "connected": {**out, "to": to_pin, "how": "none"}}
    for p in ends:
        for anc in model.anchors.get(q(p.world), []):
            if anc.kind == "no_connect":
                doc.remove(anc.node)
                doc.tree[:] = [c for c in doc.tree if c is not anc.node]
                out["no_connects_removed"] += 1
    if out["no_connects_removed"]:
        model = NetModel(doc.sheet)

    def new_nodes():
        return [c for c in doc.tree if isinstance(c, list) and id(c) not in known]

    if to_pin is not None:
        _join_pins(doc, model, out, (pin, to_pin), ref_a, a, b, mode)
    else:
        joined, target, carriers = _join_net(doc, model, out, a, net, label_kind)
        if not joined:
            return {"text": text, "already_connected": True, "expect": None,
                    "connected": {**out, "how": "none"}}
    added = new_nodes()
    for n in added:
        if is_power(n) and taken_refs is not None:
            _rename_glyph(n, taken_refs)
    doc.insert(added)
    out["added"] = {"wires": sum(str(n[0]) == "wire" for n in added),
                    "labels": sum(str(n[0]).endswith("label") for n in added),
                    "power_glyphs": sum(str(n[0]) == "symbol" for n in added),
                    "junctions": sum(str(n[0]) == "junction" for n in added)}
    return {"text": doc.result(), "connected": out, "warnings": out.pop("warnings"),
            "expect": {"a": (ref_a, a.number), "target": target,
                       "fresh": net is not None and not carriers}}


# --- the netlist each op means to produce ---------------------------------------

def _gate_add(ref: str):
    def gate(before: dict, after_nl) -> str | None:
        got = set(partition(after_nl))
        lost = [g for g in before if g not in got]
        foreign = [g for g in got if g not in before and any(r != ref for r, _p in g)]
        if not lost and not foreign:
            return None
        return (f"adding {ref} changed {len(lost) + len(foreign)} net(s) that are not "
                f"its own — a pin or its body touched existing copper")
    return gate


def _gate_remove(ref: str):
    def gate(before: dict, after_nl) -> str | None:
        want = {frozenset(n for n in g if n[0] != ref) for g in before}
        return expectation_gap({g for g in want if g}, after_nl)
    return gate


def _gate_connect(expect: dict):
    def gate(before: dict, after_nl) -> str | None:
        if after_nl is None:
            return "kicad-cli netlist export of the edited sheet failed"
        got = set(partition(after_nl))
        lost, new = set(before) - got, got - set(before)
        if not lost and not new:
            if expect["target"] is None:
                return None               # a name on a net: same pins, new label
            return "the edit drew its items but kicad-cli reads the two pins as still apart"
        a, tgt = expect["a"], expect["target"]
        ok = (len(new) == 1 and len(lost) == 2 and frozenset().union(*lost) == next(iter(new))
              and any(a in g for g in lost) and (tgt is None or any(tgt in g for g in lost)))
        if ok:
            return None
        return (f"the nets joined are not the two that were asked for ({len(lost)} "
                f"net(s) gone, {len(new)} new)")
    return gate


# --- file-level entry points ------------------------------------------------------

def _read(p: Path) -> str:
    with p.open(newline="", encoding="utf-8") as f:
        return f.read()


def _write(p: Path, text: str) -> None:
    with p.open("w", newline="", encoding="utf-8") as f:
        f.write(text)


def _finish(p: Path, op: str, original: str, res: dict, gate, *, apply: bool,
            out_path: str | None, lens: str) -> dict:
    new_text = res.pop("text")
    res.pop("expect", None)
    b, a = run_oracles(p, original, new_text, lens=lens)
    out = {"ok": False, "op": op, "sch_path": str(p), **res, **report(b, a, lens),
           "written": None}
    if b["net"] is None:
        out["error"] = "kicad-cli could not export the netlist of the sheet as it stands"
        return out
    gap = gate(partition(b["net"]), a["net"])
    if gap:
        out["error"] = f"refused: {gap}; nothing written"
        return out
    out["ok"] = True
    if apply:
        dest = Path(out_path) if out_path else p
        _write(dest, new_text)
        out["written"] = str(dest)
    return out


def _refuse_orphan(p: Path) -> None:
    h = hierarchy_of(p)
    if h.orphan:
        msg = (f"{p.name} is not drawn anywhere under {h.root.name}, the root of "
               f"project {h.project!r} in this directory: kicad-cli's ERC and netlist "
               "never see it, so an edit to it cannot be verified — refused. Edit a "
               "sheet the root reaches, or move this file out of the project folder")
        raise EditError(msg)


def _guard(op: str, sch_path: str, fn) -> dict:
    p = Path(sch_path)
    if not p.is_file():
        return {"ok": False, "op": op, "error": f"schematic not found: {sch_path}"}
    try:
        _refuse_orphan(p)
        return fn(p, _read(p))
    except (EditError, HierarchyError) as e:
        return {"ok": False, "op": op, "sch_path": str(p), "error": str(e)}


def _elsewhere(p: Path, ref: str, err: EditError) -> EditError:
    """Name the sheet a missing ref actually lives on."""
    where = hierarchy_of(p).refs.get(ref)
    if where is None or where == p.name or "hierarchical sheet symbol" in str(err):
        return err
    return EditError(
        f"{ref} is not on {p.name}; it is on {where}. One sheet file is edited at a "
        f"time: pass {where} as sch_path. A net that crosses sheets needs a "
        "hierarchical or global label on each side (connect_pins(net=…) per sheet)")


def add_part(sch_path: str, lib_id: str, x_mm: float, y_mm: float, *,
             ref: str | None = None, value: str | None = None,
             footprint: str | None = None, rotation: int = 0, mirror: str | None = None,
             unit: int = 1, fields: dict | None = None, apply: bool = True,
             out_path: str | None = None, lens: str = "production") -> dict:
    """Place a new symbol at ``(x_mm, y_mm)``; see the module docstring."""
    from .schematic_circuit_hier import next_ref, resolve_lib_block

    def run(p: Path, text: str) -> dict:
        h = hierarchy_of(p)
        if len(h.paths) != 1:
            names = ", ".join(h.instance_names) or "none"
            msg = (f"{p.name} is drawn {len(h.paths)} times in project {h.project!r} "
                   f"({names}): a part added to it needs one reference per instance, "
                   "which this tool does not assign — refused")
            raise EditError(msg)
        doc = _open(text)
        block = None
        if ":" not in lib_id:
            msg = f"lib_id must be library-qualified ('Device:R'), got {lib_id!r}"
            raise EditError(msg)
        if lib_id not in doc.sheet.lib:
            block = resolve_lib_block(p, lib_id)
        r = ref or next_ref(h.refs, doc.sheet.lib.get(lib_id) or block)
        if r in h.refs:
            msg = f"{r} already exists in the project (on {h.refs[r]}); pick another ref"
            raise EditError(msg)
        res = apply_add_part(text, lib_id=lib_id, ref=r, x_mm=x_mm, y_mm=y_mm,
                             rotation=int(rotation), mirror=mirror, unit=int(unit),
                             value=value, footprint=footprint, fields=fields,
                             lib_block=block, project=h.project, paths=h.paths)
        return _finish(p, "add_part", text, res, _gate_add(r), apply=apply,
                       out_path=out_path, lens=lens)
    return _guard("add_part", sch_path, run)


def remove_part(sch_path: str, ref: str, *, apply: bool = True,
                out_path: str | None = None, lens: str = "production") -> dict:
    """Delete ``ref`` and the wiring that served only it; see the module docstring."""
    def run(p: Path, text: str) -> dict:
        try:
            res = apply_remove_part(text, ref)
        except EditError as e:
            raise _elsewhere(p, ref, e) from e
        return _finish(p, "remove_part", text, res, _gate_remove(ref), apply=apply,
                       out_path=out_path, lens=lens)
    return _guard("remove_part", sch_path, run)


def connect_pins(sch_path: str, pin: str, to_pin: str | None = None, *,
                 net: str | None = None, mode: str = "auto", label_kind: str = "local",
                 apply: bool = True, out_path: str | None = None,
                 lens: str = "production") -> dict:
    """Join ``pin`` to ``to_pin`` or onto ``net``; see the module docstring."""
    def run(p: Path, text: str) -> dict:
        taken = set(hierarchy_of(p).all_refs)
        try:
            res = apply_connect_pins(text, pin, to_pin=to_pin, net=net, mode=mode,
                                     label_kind=label_kind, taken_refs=taken)
        except EditError as e:
            for spec in (pin, to_pin or ""):
                r = spec.partition(".")[0]
                if r and f"no placed part {r!r}" in str(e):
                    raise _elsewhere(p, r, e) from e
            raise
        if res.get("already_connected"):
            return {"ok": True, "op": "connect_pins", "sch_path": str(p),
                    "already_connected": True, "connected": res["connected"],
                    "written": None}
        return _finish(p, "connect_pins", text, res, _gate_connect(res["expect"]),
                       apply=apply, out_path=out_path, lens=lens)
    return _guard("connect_pins", sch_path, run)


__all__ = ["MIN_VERSION", "add_part", "apply_add_part", "apply_connect_pins",
           "apply_remove_part", "connect_pins", "remove_part"]
