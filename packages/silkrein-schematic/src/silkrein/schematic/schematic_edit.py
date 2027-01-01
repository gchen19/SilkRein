"""Move / rotate / mirror ONE placed symbol in an emitted ``.kicad_sch`` (SR-1537).

The agent-steering seam SR-1817 ranked first: an agent that sees a part overlapping
a neighbour had no tool to fix it — ``refine_region`` only turns labels and
glyphs, and the IPC move/rotate/flip tools are PCB-only (KiCad 10 has no
schematic IPC). These edit the S-expression directly, the repo's stable
interface.

**What an edit does.** The symbol instance's ``(at x y rot)`` / ``(mirror …)``
are rewritten ONCE and the pins follow from the ``lib_symbols`` copy (see
``schematic_edit_model`` for the convention); its property fields move rigidly
with it and keep their drawn orientation. Then every pin is reconnected:

* a pin whose old tip carried only a glyph / label / no-connect (no wire, no
  other pin) takes that item along, transformed the same way;
* a "pin → stub wire(s) → label / glyph" with nothing else on it rides along
  rigidly too, stub and all (the shape the emitters draw), unless its copy would
  land on another net;
* otherwise the wires serving ONLY that pin (the "private chain" up to the first
  branch, junction, label, glyph or other pin) are dropped and the new tip is
  routed back to that terminal with the sch_gd maze router
  (``layer1_geometry.maze_router.MazeRouter``: 1.27 mm grid A*, bodies and
  foreign pin stubs blocked, foreign copper never touched);
  The route keeps off the outline of every part and off every supply / ground symbol,
  its own net's included (#1168);
* if that route is not clean, the pin gets a label on its net instead (a copy of
  the net's own label / power glyph, or a fresh local-label pair on an unnamed
  net) and the result says so under ``label_fallbacks``. It goes to the first free
  place round the pin, if need be at the end of a short wire (``stub``), once every
  wire of the edit is drawn (``schematic_edit_places``, #1258);
* a pin whose own stub ends in a no-connect flag takes both along: it has no net;
* a pin that lands on a wire of its own net needs neither wire nor label: it gets a junction dot
  there, or that wire is cut back to it when its end would be left loose (#1312);
* a power symbol that rode along and collided goes to the first free place at its pin (#1312).

**Captions (#1168).** A part's Reference and Value move with it. Only when the edit puts
one of them on something are the two placed anew, by the caption pass of
``build_project`` and for this part alone; otherwise a caption stays where its owner
put it. What the edit still spoils is named in ``warnings`` (``schematic_edit_drawing``).

**Power symbols (SR-3222)** are editable too — a glyph drawn into its own pin is
turned in place (its pin is its origin, so nothing re-routes; a quarter turn puts a
name that would lie across the arrow past its tip, ``schematic_edit_names``) or moved and wired
back to what it powered (no label fallback: a route that is not clean refuses).
They are addressed by reference, the scorer's ``#PWR_<net>``, or ``ref@x,y`` —
see :func:`_resolve_targets`; a name that fits more than one glyph is refused
with every candidate listed, never guessed.

**What it returns** — the ``_run_with_drc`` shape, with ERC as the signal:
``{ok, before, after, erc_delta, lex_delta, netlist, rerouted, carried,
label_fallbacks, written}``. ``netlist`` compares ``kicad-cli sch export
netlist`` before and after; an edit that would change the pin partition (or
rename a declared net) is REFUSED — nothing is written and ``ok`` is False —
so a move can cost legibility but never connectivity.

**Edit preservation.** The edit is just a hand edit to ``build_project``: its
lock (``<name>.kicad_mcp.lock.json``) sees the part's position / rotation /
mirror differ from what it last emitted and pins the part there on the next
rebuild (mirror since SR-1537). The re-routed wires are NOT preserved: the
pipeline places as if the part were free, then re-poses it and drags its wire
ends along — connectivity holds, legibility is not planned around it (SR-720).
"""
from __future__ import annotations

import copy
import itertools
import re
import tempfile
from collections import Counter
from pathlib import Path

from silkrein.core import sexpr

from .authoring.sch.label_geometry import symbol_field_justify
from .schematic_edit_drawing import finish_drawing
from .schematic_edit_model import (
    GRID_MM,
    IDENTITY,
    Linear,
    NetModel,
    Sheet,
    child,
    children,
    compose_instance,
    fnum,
    is_power,
    lib_id_of,
    mirror_linear,
    mirror_of,
    new_uuid,
    on_grid,
    on_interior,
    private_chain,
    prop,
    q,
    rot_of,
    rotation_linear,
    set_at,
    set_mirror,
    snap_half_up,
    sym,
    wire_pts,
    xy_of,
)
from .schematic_edit_names import name_off_its_symbol, name_to_a_free_place, points_to
from .schematic_edit_verify import dumps_kicad, verify_edit

_XY = tuple[float, float]
_LABEL_TAGS = ("label", "global_label", "hierarchical_label")
# A re-route longer than this (vs the Manhattan gap it closes) is a loop around a
# body, and a label reads better than a wire wrapped round the part: measured on
# lmr33630 moving U1, the two loops ran 4.7× and 2.6× their gap.
_DETOUR_FACTOR = 1.5
_DETOUR_SLACK_MM = 5.08


# --- field / label / glyph transforms ------------------------------------------

def _justify_node(prop_node: list) -> tuple[list | None, list | None]:
    eff = child(prop_node, "effects")
    return eff, (child(eff, "justify") if eff is not None else None)


def _set_h_justify(prop_node: list, h: str | None) -> None:
    """Replace the left/right token of a field/label's ``(justify …)``, keeping
    top/bottom/mirror; ``None`` = centred."""
    eff, jn = _justify_node(prop_node)
    if eff is None:
        if h is None:
            return
        eff = [sym("effects")]
        prop_node.append(eff)
    rest = [t for t in (jn[1:] if jn else []) if str(t) not in ("left", "right")]
    toks = ([sym(h)] if h else []) + rest
    if jn is not None:
        eff.remove(jn)
    if toks:
        eff.append([sym("justify"), *toks])


def _h_justify(prop_node: list) -> str | None:
    _eff, jn = _justify_node(prop_node)
    for t in (jn[1:] if jn else []):
        if str(t) in ("left", "right"):
            return str(t)
    return None


def _transform_fields(node: list, f, lin: Linear, before: tuple, after: tuple) -> None:
    """Move a symbol's property fields rigidly with it, keeping each field's DRAWN
    orientation (horizontal stays horizontal) and its drawn reading direction
    where the map preserves that axis (centred where it turns it across).

    KiCad draws a field at ``field_angle + symbol_rot`` with its justify pushed
    through the symbol transform (SR-1742, measured over 72 fields); this reads the
    drawn justify through that rule and writes the token that redraws it."""
    (rot0, mir0), (rot1, mir1) = before, after
    for p in children(node, "property"):
        at = child(p, "at")
        if at is None or len(at) < 3:
            continue
        pos = f((float(at[1]), float(at[2])))
        if lin.is_identity:
            set_at(p, pos)
            continue
        fa = float(at[3]) if len(at) >= 4 else 0.0
        horizontal = (round(fa) + round(rot0)) % 180 == 0
        tok = _h_justify(p)
        drawn = symbol_field_justify(tok, field_angle=fa, symbol_rot=rot0,
                                     symbol_mirror=mir0) if tok else None
        new_fa = ((0 if horizontal else 90) - round(rot1)) % 180
        new_drawn = None
        if drawn in ("left", "right"):
            sign = 1 if drawn == "left" else -1
            d = (sign, 0) if horizontal else (0, -sign)
            d2 = lin(d)
            axis = (1, 0) if horizontal else (0, -1)
            if d2 == axis:
                new_drawn = "left"
            elif d2 == (-axis[0], -axis[1]):
                new_drawn = "right"
        new_tok = symbol_field_justify(new_drawn, field_angle=new_fa, symbol_rot=rot1,
                                       symbol_mirror=mir1) if new_drawn else None
        set_at(p, pos, new_fa)
        _set_h_justify(p, new_tok)


_DIR_TO_LABEL = {(1, 0): (0, "left"), (-1, 0): (180, "right"),
                 (0, -1): (90, "left"), (0, 1): (270, "right")}


def _label_dir(node: list) -> tuple[int, int]:
    ang = round(rot_of(node)) % 360
    h = _h_justify(node) or ("left" if ang in (0, 90) else "right")
    if ang in (0, 180):
        return (1, 0) if h == "left" else (-1, 0)
    return (0, -1) if h == "left" else (0, 1)


def _orient_label(node: list, d: tuple) -> None:
    ang, h = _DIR_TO_LABEL[(int(d[0]), int(d[1]))]
    set_at(node, xy_of(node), ang)
    _set_h_justify(node, h)


def _transform_label(node: list, f, lin: Linear) -> None:
    d = _label_dir(node)
    set_at(node, f(xy_of(node)))
    if not lin.is_identity:
        _orient_label(node, lin(d))
    for p in children(node, "property"):            # Intersheetrefs & co.
        at = child(p, "at")
        if at is not None and len(at) >= 3:
            set_at(p, f((float(at[1]), float(at[2]))))


def _unmirrored(rot: float, mirror: str) -> int:
    """The plain angle that draws a power glyph as ``(rot, mirror)`` does. A glyph is symmetric
    about its own axis, so a mirror along that axis turns it round and one across it does
    nothing: for an upright glyph ``x`` turns it, for a lying one ``y`` (#1258)."""
    turns = "y" if round(rot) % 180 else "x"
    return (round(rot) + (180 if mirror == turns else 0)) % 360


def _transform_instance(node: list, f, lin: Linear, op: str, arg) -> None:
    """Rigid transform of a placed symbol (a part or a carried power glyph)."""
    rot0, mir0 = rot_of(node), mirror_of(node)
    rot1, mir1 = compose_instance(rot0, mir0, op, arg)
    if is_power(node) and mir1 is not None and mir0 is None:
        # Write the plain rotation the emitters use, not a mirror flag on a glyph.
        rot1, mir1 = _unmirrored(rot1, mir1), None
    set_at(node, f(xy_of(node)), rot1)
    set_mirror(node, mir1)
    _transform_fields(node, f, lin, (rot0, mir0), (rot1, mir1))
    if is_power(node) and lin.a == 0:                 # a quarter turn lays it across the arrow
        name_off_its_symbol(node)


# --- the edit -------------------------------------------------------------------

class EditError(ValueError):
    """A request the tool refuses before touching anything."""


# --- which symbol: parts by reference, power symbols by reference / net / anchor -
#
# A power symbol (SR-3222) is addressed three ways, and is edited only when exactly
# ONE glyph answers: its ``Reference`` as stored in the file (``#PWR_0_GND`` from
# sch_gd, ``#PWR01`` from KiCad's annotator — but a hand sheet often leaves every
# glyph ``#PWR`` / ``#PWR?``); the scorer's pin name ``#PWR_<net>`` (what an agent
# reads off a legibility violation — the non-flag glyphs whose Value is
# ``<net>``); and an anchor suffix ``@x,y``, which picks the glyph whose pin is at
# (x, y) and is what every ambiguity refusal lists.

_AT_SUFFIX = re.compile(
    r"^(?P<ref>[^@]*?)\s*@\s*\(?\s*(?P<x>[-+]?\d+(?:\.\d+)?)\s*[,\s]\s*"
    r"(?P<y>[-+]?\d+(?:\.\d+)?)\s*\)?$")
_LIST_CAP = 40


def _split_selector(ref: str) -> tuple[str, _XY | None]:
    m = _AT_SUFFIX.match(ref.strip())
    if m is None:
        return ref.strip(), None
    return m["ref"].strip(), (float(m["x"]), float(m["y"]))


def _unit_of(inst: list) -> int:
    return int((child(inst, "unit") or [None, 1])[1])


def _power_selector(inst: list) -> str:
    x, y = xy_of(inst)
    return f"{prop(inst, 'Reference') or ''}@{fnum(x)},{fnum(y)}"


def _power_listing(insts: list) -> str:
    shown = [f"{_power_selector(s)} [{prop(s, 'Value') or lib_id_of(s)}]"
             for s in insts[:_LIST_CAP]]
    more = len(insts) - len(shown)
    return ", ".join(shown) + (f", … {more} more" if more > 0 else "")


def _power_candidates(sheet: Sheet, base: str) -> tuple[list, str]:
    """The power symbols ``base`` names, and how it named them."""
    power = [s for s in sheet.instances() if is_power(s)]
    if not base:
        return power, "anchor"
    exact = [s for s in power if prop(s, "Reference") == base]
    if exact:
        return exact, "reference"
    if base.startswith("#PWR_"):
        net = base[len("#PWR_"):]
        return [s for s in power if prop(s, "Value") == net
                and not (lib_id_of(s) or "").endswith("PWR_FLAG")], "net"
    return [], "reference"


def _resolve_targets(sheet: Sheet, ref: str, unit: int | None) -> tuple[list, dict | None]:
    """``(instances to edit, power-symbol report or None)``; raises
    :class:`EditError` for an unknown ref and for a power ref that names more
    than one glyph — never a guess between them."""
    base, at = _split_selector(ref)

    def keep(insts):
        if unit is not None:
            insts = [s for s in insts if _unit_of(s) == int(unit)]
        if at is not None:
            insts = [s for s in insts if q(xy_of(s)) == q(at)]
        return insts

    parts = keep([s for s in sheet.instances_of(base) if not is_power(s)])
    if parts:
        return parts, None
    cands, how = _power_candidates(sheet, base)
    hits = keep(cands)
    if len(hits) == 1:
        x, y = xy_of(hits[0])
        return hits, {"reference": prop(hits[0], "Reference"), "matched_by": how,
                      "net": prop(hits[0], "Value"), "lib_id": lib_id_of(hits[0]),
                      "at": [fnum(x), fnum(y)], "selector": _power_selector(hits[0])}
    if hits:
        stacked = len({q(xy_of(s)) for s in hits}) < len(hits)
        msg = (f"{ref!r} names {len(hits)} power symbols on this sheet; nothing "
               "edited. Pick ONE by its anchor (its pin), e.g. ref="
               f"{_power_selector(hits[0])!r}: {_power_listing(hits)}"
               + ("; some are stacked on one point and cannot be told apart here"
                  if stacked else ""))
        raise EditError(msg)
    refs = sorted({prop(s, "Reference") or "" for s in sheet.instances() if not is_power(s)})
    msg = (f"no placed symbol {ref!r}" + (f" unit {unit}" if unit is not None else "")
           + f"; refs on this sheet: {', '.join(refs[:80])}")
    if cands and at is not None:
        msg += (f"; none of {base or 'the power symbols'} has its pin at "
                f"({fnum(at[0])}, {fnum(at[1])})")
    power = [s for s in sheet.instances() if is_power(s)]
    if power:
        msg += ("; power symbols (address one as <reference>@<pin x>,<pin y>): "
                f"{_power_listing(cands or power)}")
    raise EditError(msg)


def _plan_transform(sheet: Sheet, insts: list, op: str, arg, absolute: bool):
    """``(f, lin, t)`` — the world map ``p ↦ pivot + lin·(p − pivot) + t`` with
    ``t`` grid-corrected so the first pin lands on the 1.27 mm grid."""
    primary = insts[0]
    pivot = xy_of(primary)
    if op == "move":
        lin = IDENTITY
        if absolute:
            t = (float(arg[0]) - pivot[0], float(arg[1]) - pivot[1])
        else:
            t = (float(arg[0]), float(arg[1]))
    elif op == "rotate":
        lin, t = rotation_linear(int(arg)), (0.0, 0.0)
    else:
        lin, t = mirror_linear(arg), (0.0, 0.0)

    def make(tt):
        def f(pt):
            v = lin((pt[0] - pivot[0], pt[1] - pivot[1]))
            return (pivot[0] + v[0] + tt[0], pivot[1] + v[1] + tt[1])
        return f

    f = make(t)
    pins = sheet.pins_of(primary)
    probe = f(pins[0].world) if pins else f(pivot)
    corr = (snap_half_up(probe[0]) - probe[0], snap_half_up(probe[1]) - probe[1])
    if abs(corr[0]) > 1e-9 or abs(corr[1]) > 1e-9:
        t = (t[0] + corr[0], t[1] + corr[1])
        f = make(t)
    return f, lin, t, corr


def _state(sheet: Sheet, insts: list) -> dict:
    out = []
    for inst in insts:
        x, y = xy_of(inst)
        out.append({
            "unit": int((child(inst, "unit") or [None, 1])[1]),
            "at": [fnum(x), fnum(y)], "rotation": round(rot_of(inst)) % 360,
            "mirror": mirror_of(inst),
            "pins": {p.number: [fnum(p.world[0]), fnum(p.world[1])]
                     for p in sheet.pins_of(inst)},
        })
    return {"instances": out}


def _foreign_contact(model: NetModel, pt: _XY, net, moved_ids: set, *,
                     skip_anchors: set, skip_wires: set) -> str | None:
    """What of ANOTHER net still sits on ``pt`` (a moved pin's new tip) once the
    edit's own carried items and dropped wires are gone."""
    for a in model.anchors.get(q(pt), []):
        if (a.pin is not None and id(a.pin.owner) in moved_ids) or id(a) in skip_anchors:
            continue
        if model.net(a.pt) != net:
            return f"{a.kind} {a.name or (prop(a.node, 'Reference') or '')}".strip()
    for w, a, b in model.wires:
        if id(w) in skip_wires:
            continue
        if (q(pt) in (q(a), q(b)) or on_interior(pt, a, b)) and model.net(a) != net:
            return "a wire of another net"
    return None


def _carry(model: NetModel, items: list, f, lin: Linear, op: str, arg) -> list[dict]:
    out = []
    for a in items:
        if a.kind == "glyph":
            _transform_instance(a.node, f, lin, op, arg)
            out.append({"kind": "power_glyph", "name": prop(a.node, "Value")})
        elif a.kind == "label":
            _transform_label(a.node, f, lin)
            out.append({"kind": str(a.node[0]), "name": a.name})
        elif a.kind == "no_connect":
            set_at(a.node, f(a.pt))
            out.append({"kind": "no_connect"})
    return out


def _wire(a: _XY, b: _XY) -> list:
    return [sym("wire"),
            [sym("pts"), [sym("xy"), fnum(a[0]), fnum(a[1])],
             [sym("xy"), fnum(b[0]), fnum(b[1])]],
            [sym("stroke"), [sym("width"), 0], [sym("type"), sym("default")]],
            [sym("uuid"), new_uuid()]]


def _junction(pt: _XY) -> list:
    return [sym("junction"), [sym("at"), fnum(pt[0]), fnum(pt[1])],
            [sym("diameter"), 0], [sym("color"), 0, 0, 0, 0],
            [sym("uuid"), new_uuid()]]


def _local_label(name: str, pt: _XY, outward: _XY) -> list:
    node = [sym("label"), name, [sym("at"), fnum(pt[0]), fnum(pt[1]), 0],
            [sym("effects"), [sym("font"), [sym("size"), 1.27, 1.27]],
             [sym("justify"), sym("left")]],
            [sym("uuid"), new_uuid()]]
    _orient_label(node, (int(outward[0]), int(outward[1])))
    return node


def _insert_items(tree: list, nodes: list) -> None:
    """Append new top-level items before ``sheet_instances`` / ``embedded_fonts``
    so the file keeps KiCad's section order."""
    idx = len(tree)
    for i, c in enumerate(tree):
        if isinstance(c, list) and str(c[0]) in ("sheet_instances", "embedded_fonts"):
            idx = i
            break
    tree[idx:idx] = nodes


#: How far a wire keeps off the outline of a part, mm (#1168): the maze takes the edge of a box
#: as free, and a wire that runs on an outline reads as a part of it.
_OUTLINE_GAP_MM = 0.3


def _drawn_boxes(tree: list) -> tuple[list[tuple], list[tuple]]:
    """``(boxes of the parts, boxes of the power symbols)`` as drawn on the sheet."""
    from .authoring.sch.obstacle_pool import Kind
    from .authoring.sch.obstacle_pool_parser import build_pool_from_sch
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_symedit_") as td:
        path = Path(td) / "probe.kicad_sch"
        path.write_text(dumps_kicad(tree))
        pool = build_pool_from_sch(path, drop_hidden_pin_names=True)
    return tuple([tuple(ob.bbox) for ob in pool.iter_obstacles() if ob.kind == kind]
                 for kind in (Kind.BODY, Kind.POWER_SYMBOL))


def _bodies(tree: list) -> list[tuple]:
    return _drawn_boxes(tree)[0]


def _wire_obstacles(drawn: tuple[list[tuple], list[tuple]], ends: tuple,
                    foreign: tuple | list = ()) -> list[tuple]:
    """What a wire between ``ends`` may not run through (#1168): each part with a margin, and
    each supply / ground symbol, the wire's own net's included. A side of a part has no margin
    where an end lies in it (a pin without a lead). A power symbol gets none at all: its box
    starts at its pin, where a wire has to arrive. Of the pins ``foreign`` to the net, the
    whole lead: the maze boxes 2.54 mm of it, and some are twice as long (#1258)."""
    parts, glyphs = drawn
    out = []
    for box in parts:
        sides = list(box)
        for i in range(4):
            grown = [*sides]
            grown[i] += _OUTLINE_GAP_MM if i > 1 else -_OUTLINE_GAP_MM
            if not any(grown[0] < x < grown[2] and grown[1] < y < grown[3] for x, y in ends):
                sides = grown
        out.append(tuple(sides))
    return out + glyphs + [p.lead for p in foreign]


def _maze_boxes(model: NetModel, drawn: tuple, ends: tuple, own: set) -> list[tuple]:
    """Everything the maze keeps off on the way between ``ends``, on a net of ``own``."""
    from .authoring.sch_gd.layer1_geometry.maze_router import maze_obstacles
    foreign = [a for lst in model.anchors.values() for a in lst
               if a.kind in ("pin", "glyph", "label") and model.net(a.pt) not in own
               and q(a.pt) not in (q(ends[0]), q(ends[1]))]
    return maze_obstacles(
        _wire_obstacles(drawn, ends, [a.pin for a in foreign if a.pin]),
        [a.pt for a in foreign],
        {(round(a.pt[0], 3), round(a.pt[1], 3)): a.pin.outward for a in foreign if a.pin})


def _relocate_carriers(items: list, pin) -> list[dict]:
    """Move a terminal's own name carriers (labels / power glyphs that nothing
    else holds) onto the pin, instead of leaving them dangling."""
    out = []
    for a in items:
        if a.kind == "label":
            d = (pin.world[0] - a.pt[0], pin.world[1] - a.pt[1])
            set_at(a.node, pin.world)
            _orient_label(a.node, (int(pin.outward[0]), int(pin.outward[1])))
            for p in children(a.node, "property"):
                at = child(p, "at")
                set_at(p, (float(at[1]) + d[0], float(at[2]) + d[1]))
            out.append({"label": a.name, "kind": str(a.node[0]), "moved": True})
        elif a.kind == "glyph":
            _translate_instance(a.node, (pin.world[0] - a.pt[0], pin.world[1] - a.pt[1]))
            _face_glyph(a.node, pin.outward)
            out.append({"label": a.name or prop(a.node, "Value"), "kind": "power_glyph",
                        "moved": True})
    return out


def _face_glyph(node: list, outward: _XY) -> None:
    """Turn a power glyph (its pin is its origin) to point along ``outward``. Ground hangs
    DOWN at rotation 0; every supply points UP, a negative one too (SR-2450)."""
    want = (int(outward[0]), int(outward[1]))
    if mirror_of(node) is not None:
        set_at(node, xy_of(node), _unmirrored(rot_of(node), mirror_of(node)))
        set_mirror(node, None)
    here = points_to(node)
    for deg in (90, 180, 270):
        lin, o = rotation_linear(deg), xy_of(node)
        if lin(here) == want:
            def f(pt, lin=lin, o=o):
                v = lin((pt[0] - o[0], pt[1] - o[1]))
                return (o[0] + v[0], o[1] + v[1])
            _transform_instance(node, f, lin, "rotate", deg)
            return


def _translate_instance(node: list, d: _XY) -> None:
    x, y = xy_of(node)
    set_at(node, (x + d[0], y + d[1]))
    for p in children(node, "property"):
        at = child(p, "at")
        if at is not None and len(at) >= 3:
            set_at(p, (float(at[1]) + d[0], float(at[2]) + d[1]))


def _clone_carrier(sheet: Sheet, src, pin) -> tuple[list, dict]:
    node = copy.deepcopy(src.node)
    child(node, "uuid")[1] = new_uuid()
    if src.kind == "label":
        set_at(node, pin.world)
        _orient_label(node, (int(pin.outward[0]), int(pin.outward[1])))
        for p in children(node, "property"):
            set_at(p, pin.world)
        return [node], {"label": src.name, "kind": str(node[0])}
    _translate_instance(node, (pin.world[0] - src.pt[0], pin.world[1] - src.pt[1]))
    _face_glyph(node, pin.outward)
    used ={prop(s, "Reference") for s in sheet.instances()}
    n = 1
    while f"#PWR_MCP{n}" in used:
        n += 1
    new_ref = f"#PWR_MCP{n}"
    for p in children(node, "property"):
        if str(p[1]) == "Reference":
            p[2] = new_ref
    for r in _find_all(node, "reference"):
        r[1] = new_ref
    for pn in children(node, "pin"):
        u = child(pn, "uuid")
        if u is not None:
            u[1] = new_uuid()
    return [node], {"label": src.name, "kind": "power_glyph"}


def _fallback_label(sheet: Sheet, model: NetModel, ref: str, pin, terminal,
                    ) -> tuple[list, dict]:
    """Name the pin onto its net instead of drawing a wire.

    ``model`` is the post-edit connectivity, where ``terminal`` still sits on the
    net. A terminal holding nothing but name carriers gives them to the pin (they
    would dangle otherwise); else the pin gets a COPY of the net's own carrier
    (local label > global > hierarchical > power glyph); an unnamed net gets a
    fresh local label at both ends."""
    at_t = model.anchors.get(q(terminal), [])
    if at_t and not model.wire_ends.get(q(terminal)) and all(
            a.kind in ("label", "glyph") for a in at_t):
        moved = _relocate_carriers(at_t, pin)
        return [], {**moved[0], "carriers_moved": len(moved)}
    carriers = model.name_carriers(model.net(terminal))
    rank = {"label": 0, "global_label": 1, "hierarchical_label": 2}
    labels = sorted((a for a in carriers if a.kind == "label"),
                    key=lambda a: rank.get(str(a.node[0]), 9))
    glyphs = [a for a in carriers if a.kind == "glyph"]
    if labels or glyphs:
        return _clone_carrier(sheet, (labels or glyphs)[0], pin)
    used_names = {a.name for lst in model.anchors.values() for a in lst if a.name}
    name, n = f"{ref}_{pin.number}", 2
    while name in used_names:
        name, n = f"{ref}_{pin.number}_{n}", n + 1
    nodes = [_local_label(name, pin.world, pin.outward),
             _local_label(name, terminal, (1.0, 0.0))]
    return nodes, {"label": name, "kind": "label", "fresh": True}


def _find_all(node, tag):
    out = []
    if isinstance(node, list):
        if node and str(node[0]) == tag:
            out.append(node)
        for c in node:
            out.extend(_find_all(c, tag))
    return out


def _crosses_foreign(pts: list, segs: list, net) -> bool:
    """A proper X-crossing with another net's wire. KiCad does not join it, but
    the legibility ruler prices it LETHAL (``inter_net_wire_crossing``), so a
    re-route that needs one is not "clean" — the pin gets a label instead."""
    for p, r in itertools.pairwise(pts):
        for a, b, n in segs:
            if n == net:
                continue
            for (h0, h1), (v0, v1) in (((p, r), (a, b)), ((a, b), (p, r))):
                if abs(h0[1] - h1[1]) > 1e-6 or abs(v0[0] - v1[0]) > 1e-6:
                    continue
                x, y = v0[0], h0[1]
                if (min(h0[0], h1[0]) + 1e-6 < x < max(h0[0], h1[0]) - 1e-6
                        and min(v0[1], v1[1]) + 1e-6 < y < max(v0[1], v1[1]) - 1e-6):
                    return True
    return False


def _leaves_outward(pts: list, outward: _XY) -> bool:
    """The route's first leg runs AWAY from the body, the way the pin points."""
    if len(pts) < 2:
        return True
    dx, dy = pts[1][0] - pts[0][0], pts[1][1] - pts[0][1]
    return dx * outward[0] + dy * outward[1] > 1e-6


def _route_defect(r, pts, pin, manhattan: float, segs: list, net) -> str | None:
    """Why a maze route is not clean enough to draw — ``None`` when it is."""
    from .authoring.sch_gd.layer1_geometry.routing import segments_touch_foreign
    checks = (
        (lambda: not r.clear or len(pts) < 2, "no route clear of symbol bodies"),
        (lambda: not all(on_grid(p) for p in pts), "the route leaves the 1.27 mm grid"),
        (lambda: not _leaves_outward(pts, pin.outward),
         "the route would leave the pin back across its own body"),
        (lambda: r.length > _DETOUR_FACTOR * manhattan + _DETOUR_SLACK_MM,
         f"the route loops around ({r.length:.1f} mm for a {manhattan:.1f} mm gap)"),
        (lambda: segments_touch_foreign(pts, segs, net=net),
         "the route would touch another net's wire"),
        (lambda: _crosses_foreign(pts, segs, net), "the route would cross another net's wire"),
    )
    return next((why for bad, why in checks if bad()), None)


def _arms(model: NetModel, pt: _XY) -> int:
    """How many lines meet at ``pt``: a wire end and a pin count one, a wire that passes two."""
    return (len(model.wire_ends.get(q(pt), []))
            + sum(a.kind == "pin" for a in model.anchors.get(q(pt), []))
            + sum(2 for _w, a, b in model.wires if on_interior(pt, a, b)))


def _land_on_own_wire(model: NetModel, pin, terminal: _XY, shared: bool) -> list | None:
    """What joins a moved ``pin`` whose tip is on a wire of its own net (#1312): a junction dot, or
    nothing where it stands on a wire end. ``None``: it is on no such wire, or something at
    ``terminal`` would be left loose, a name alone there or the bare end of another wire.
    ``shared``: another pin of the edit goes back to ``terminal`` too, so the wire there stays."""
    mid = any(on_interior(pin.world, a, b) for _w, a, b in model.wires)
    if not (mid or model.wire_ends.get(q(pin.world))):
        return None
    if model.net(pin.world) != model.net(terminal):
        return None
    ends, at_t = model.wire_ends.get(q(terminal), []), model.anchors.get(q(terminal), [])
    if not ends and at_t and all(a.kind in ("label", "glyph") for a in at_t):
        return None
    if len(ends) == 1 and not at_t and _arms(model, terminal) == 1 and not shared:
        return _cut_back(model, ends[0], pin, terminal)
    dotted = any(a.kind == "junction" for a in model.anchors.get(q(pin.world), []))
    return [_junction(pin.world)] if (mid or _arms(model, pin.world) >= 3) and not dotted else []


def _cut_back(model: NetModel, wire: list, pin, terminal: _XY) -> list | None:
    """Move the loose end of ``wire`` from ``terminal`` to ``pin`` when the pin stands on it with
    nothing between; ``None`` when it does not."""
    ends = children(child(wire, "pts"), "xy")
    pts = wire_pts(wire)
    if len(pts) != 2 or not on_interior(pin.world, *pts) \
            or model.interior_items(terminal, pin.world):
        return None
    end = ends[0] if q(pts[0]) == q(terminal) else ends[1]
    end[1], end[2] = fnum(pin.world[0]), fnum(pin.world[1])
    return []


def _drop_spare_dots(sheet: Sheet, points: list[_XY]) -> None:
    """Take the junction dots at ``points`` away where fewer than three lines still meet."""
    model = NetModel(sheet)
    spare = {id(a.node) for pt in points for a in model.anchors.get(q(pt), [])
             if a.kind == "junction" and _arms(model, pt) < 3}
    sheet.tree[:] = [c for c in sheet.tree if id(c) not in spare]


def _task_row(pin, terminal: _XY | None, n_dropped: int) -> dict:
    row = {"pin": pin.number, "from": [fnum(pin.world[0]), fnum(pin.world[1])],
           "dropped_wires": n_dropped}
    return row if terminal is None else {**row, "to": [fnum(terminal[0]), fnum(terminal[1])]}


def _land_pins(model: NetModel, tasks: list) -> tuple[list, list, list, list]:
    """The pins that need no route (:func:`_land_on_own_wire`): ``(other tasks, new nodes, result
    rows, old terminals)``."""
    goals = Counter(q(t) for _p, t, _n in tasks if t is not None)
    others, nodes, rows, left = [], [], [], []
    for pin, terminal, n_dropped in tasks:
        joint = None
        if terminal is not None and q(terminal) != q(pin.world):
            joint = _land_on_own_wire(model, pin, terminal, goals[q(terminal)] > 1)
        if joint is None:
            others.append((pin, terminal, n_dropped))
            continue
        nodes += joint
        left.append(terminal)
        rows.append({**_task_row(pin, terminal, n_dropped), "points": [],
                     **({"junction_added": True} if joint else {})})
    return others, nodes, rows, left


def _route_pins(sheet: Sheet, tasks: list, ref: str, *,
                glyph: bool = False) -> tuple[list, list]:
    """Reconnect each task ``(pin, terminal, n_dropped)`` on the post-edit sheet —
    a clean maze route, else a label (see :func:`_fallback_label`). A moved power
    ``glyph`` has no label fallback (its own pin IS the net's name; a copy of it
    there would leave the terminal unnamed), so an unclean route refuses."""
    from .authoring.sch_gd.layer1_geometry.maze_router import MazeRouter

    model = NetModel(sheet)
    drawn = _drawn_boxes(sheet.tree)
    router = MazeRouter(cross_cost=60.0)   # crossings are LETHAL to the ruler: avoid hard
    segs = [(a, b, model.net(a)) for _w, a, b in model.wires]
    tasks, new_nodes, rerouted, left = _land_pins(model, tasks)
    unwired = []
    for pin, terminal, n_dropped in tasks:
        entry = _task_row(pin, terminal, n_dropped)
        if terminal is None:
            entry["note"] = "pin was connected to nothing; its stub wires were removed"
            rerouted.append(entry)
            continue
        if q(terminal) == q(pin.world):
            entry["points"] = []
            rerouted.append(entry)
            continue
        net = model.net(terminal)
        own = {net, model.net(pin.world)}
        obstacles = _maze_boxes(model, drawn, (pin.world, terminal), own)
        foreign_segs = [(a, b, net if n in own else n) for a, b, n in segs]
        r = router.route(pin.world, terminal, obstacles, foreign_segs=foreign_segs,
                         net=net, esc_a=pin.outward)
        pts = list(r.points)
        manhattan = abs(terminal[0] - pin.world[0]) + abs(terminal[1] - pin.world[1])
        why = _route_defect(r, pts, pin, manhattan, foreign_segs, net)
        if why and glyph:
            msg = (f"{ref}: no clean wire from its new pin back to "
                   f"({fnum(terminal[0])}, {fnum(terminal[1])}) — {why}; nothing "
                   "edited. Pick another spot (a glyph's wire leaves the side "
                   "opposite its body), or turn it in place with rotate_symbol")
            raise EditError(msg)
        if why:
            unwired.append((entry, pin, terminal, why))
            continue
        ends = len(model.wire_ends.get(q(terminal), [])) + 1 + sum(
            1 for a in model.anchors.get(q(terminal), []) if a.kind == "pin")
        # A wire end on another wire's INTERIOR joins it only through a junction
        # dot (measured, SR-1531); without one KiCad bonds the two through the
        # label sitting there and flags label_multiple_wires.
        t_mid = any(on_interior(terminal, a, b) for _w, a, b in model.wires)
        if (ends >= 3 or t_mid) and not any(
                a.kind == "junction" for a in model.anchors.get(q(terminal), [])):
            new_nodes.append(_junction(terminal))
            entry["junction_added"] = True
        for a, b in itertools.pairwise(pts):
            if q(a) != q(b):
                new_nodes.append(_wire(a, b))
                segs.append((a, b, net))
        model.uf.union(q(pin.world), q(terminal))
        entry["points"] = [[fnum(x), fnum(y)] for x, y in pts]
        rerouted.append(entry)
    _insert_items(sheet.tree, new_nodes)
    if left:
        _drop_spare_dots(sheet, left)
    # Every wire is drawn before the first name is placed, so none runs over it (#1258).
    from .schematic_edit_places import place_fallback
    return rerouted, [{**entry, **place_fallback(sheet, ref, pin, terminal), "reason": why}
                      for entry, pin, terminal, why in unwired]


def _stub_terminal_carriers(model: NetModel, terminal, dropped: list) -> list | None:
    """The name carriers at a private chain's far end when NOTHING else is there —
    the "pin → stub → label" shape the emitters draw. ``None`` otherwise."""
    if terminal is None or not dropped:
        return None
    k = q(terminal)
    if [w for w in model.wire_ends.get(k, []) if not any(w is d for d in dropped)]:
        return None
    at_t = model.anchors.get(k, [])
    if not at_t or any(a.kind not in ("label", "glyph") for a in at_t):
        return None
    return at_t


def _stub_to_no_connect(model: NetModel, terminal, dropped: list) -> list | None:
    """The no-connect flag at the far end of a pin's own stub when nothing else is there: such
    a pin has no net to go back to (#1258). ``None`` otherwise."""
    at_t = model.anchors.get(q(terminal), []) if terminal is not None and dropped else []
    return at_t if at_t and all(a.kind == "no_connect" for a in at_t) else None


def _transform_wire(w: list, f) -> None:
    for p in children(child(w, "pts"), "xy"):
        x, y = f((float(p[1]), float(p[2])))
        p[1], p[2] = fnum(x), fnum(y)


def _classify(model: NetModel, old_pins, new_pins, moved_ids: set):
    """Per moved pin: ``carry`` (items on a wire-less tip ride along), ``stub``
    (a private chain ending in labels/glyphs only rides along rigidly), or
    ``route`` (drop the private chain, reconnect to its terminal)."""
    carry, stubs, tasks = [], [], []
    for o, n in zip(old_pins, new_pins, strict=True):
        if q(o.world) == q(n.world):
            continue
        at_old = model.anchors.get(q(o.world), [])
        own = {id(a) for a in at_old if a.pin is not None and id(a.pin.owner) in moved_ids}
        others = [a for a in at_old if id(a) not in own]
        wires_here = model.wire_ends.get(q(o.world), [])
        mid_wire = any(on_interior(o.world, a, b) for _w, a, b in model.wires)
        if not wires_here and not mid_wire and not any(
                a.kind in ("pin", "junction") for a in others):
            carry.append((n, others))
            continue
        terminal, dropped = private_chain(model, o.world, own)
        tail = (_stub_terminal_carriers(model, terminal, dropped)
                or _stub_to_no_connect(model, terminal, dropped))
        if tail is not None:
            stubs.append((n, tail, dropped))
            continue
        if terminal is not None and q(terminal) != q(o.world):
            # The chain ends on ANOTHER pin of the part being moved: aim at
            # where that pin is going (a pin's own old tip stays the target).
            for o2, n2 in zip(old_pins, new_pins, strict=True):
                if o2 is not o and q(o2.world) == q(terminal):
                    terminal = n2.world
                    break
        tasks.append((n, terminal, dropped))
    return carry, stubs, tasks


def _check_landing(model: NetModel, ref: str, f, old_pins, new_pins, moved_ids: set,
                   carry: list, stubs: list, tasks: list) -> list:
    """Refuse an edit that puts a new pin tip (or a carried stub) on another net.
    Returns the stubs that must fall back to routing because their rigid copy
    would land on something; raises :class:`EditError` for a pin tip."""
    leaving = {id(a) for _n, items in carry for a in items}
    leaving |= {id(a) for _n, items, _d in stubs for a in items}
    gone = {id(w) for t in tasks for w in t[2]} | {id(w) for s in stubs for w in s[2]}
    for o, n in zip(old_pins, new_pins, strict=True):
        if q(o.world) == q(n.world):
            continue
        hit = _foreign_contact(model, n.world, model.net(o.world), moved_ids,
                               skip_anchors=leaving, skip_wires=gone)
        if hit:
            msg = (f"{ref}.{n.number} would land on {hit} at "
                   f"({fnum(n.world[0])}, {fnum(n.world[1])}) — a short; "
                   "pick another position")
            raise EditError(msg)
    blocked = []
    for s in stubs:
        n, items, dropped = s
        pts = {q(f(p)) for w in dropped for p in wire_pts(w)} | {q(f(a.pt)) for a in items}
        net = model.net(items[0].pt)
        if any(_foreign_contact(model, (k[0] / 100.0, k[1] / 100.0), net, moved_ids,
                                skip_anchors=leaving, skip_wires=gone) for k in pts):
            blocked.append(s)
    return blocked


def _clear_symbols(sheet: Sheet, before: str, rode: list, turned: list) -> None:
    """Move the names of the ``turned`` power symbols off what they lie on, then the carried
    symbols that collided (#1312)."""
    from .schematic_edit_places import free_carried
    for node in turned:
        name_to_a_free_place(sheet.tree, node)
    free_carried(sheet, before, rode)


def apply_symbol_edit(text: str, ref: str, op: str, arg, *, unit: int | None = None,
                      absolute: bool = False) -> dict:
    """Pure core: transform ``ref`` in the sheet ``text`` and reconnect it.

    ``ref`` is a part's reference or a power-symbol selector (see
    :func:`_resolve_targets`). Returns ``{text, uuids, power_symbol, before, after,
    rerouted, carried, label_fallbacks, grid_snap_mm, warnings}``
    (``power_symbol`` is ``None`` for a part, ``uuids`` names the edited parts);
    raises :class:`EditError` on a refused request."""
    tree = sexpr.loads(text)
    sheet = Sheet.from_tree(tree)
    insts, power = _resolve_targets(sheet, ref, unit)
    if power is not None:
        ref = power["selector"]
    insts.sort(key=_unit_of)
    if not sheet.lib.get(lib_id_of(insts[0]) or ""):
        msg = f"{ref}: lib_symbols carries no {lib_id_of(insts[0])!r}; cannot resolve its pins"
        raise EditError(msg)
    model = NetModel(sheet)
    before = _state(sheet, insts)
    old_pins = [p for inst in insts for p in sheet.pins_of(inst)]
    moved_ids = {id(i) for i in insts}

    f, lin, _t, corr = _plan_transform(sheet, insts, op, arg, absolute)
    for inst in insts:
        _transform_instance(inst, f, lin, op, arg)
    new_pins = [p for inst in insts for p in sheet.pins_of(inst)]
    for o, n in zip(old_pins, new_pins, strict=True):
        exp = f(o.world)
        if abs(exp[0] - n.world[0]) > 1e-3 or abs(exp[1] - n.world[1]) > 1e-3:
            msg = (f"{ref}.{o.number}: instance update put the pin at {n.world}, "
                   f"the rigid map says {exp}")
            raise RuntimeError(msg)      # a transform bug, never a user error
    warnings = []
    off = [n.number for n in new_pins if not on_grid(n.world)]
    if off:
        warnings.append(f"pins off the 1.27 mm grid after the edit: {off}")

    carry, stubs, tasks = _classify(model, old_pins, new_pins, moved_ids)
    bare = []
    for s in _check_landing(model, ref, f, old_pins, new_pins, moved_ids, carry, stubs,
                            tasks):
        stubs.remove(s)
        if s[1][0].kind == "no_connect":              # no net to go back to: flag the pin itself
            bare.append(s)
        else:
            tasks.append((s[0], s[1][0].pt, s[2]))

    carried, rode = [], []

    def ride(n, items: list, dropped: list, note: dict) -> None:
        rows = [{"pin": n.number, **note, **c} for c in _carry(model, items, f, lin, op, arg)]
        carried.extend(rows)
        rode.extend((n, a.node, dropped, row) for a, row in zip(items, rows, strict=True)
                    if a.kind == "glyph" and a.name)           # a PWR_FLAG has no name

    for n, items, _dropped in bare:
        for a in items:
            set_at(a.node, n.world)
        carried.append({"pin": n.number, "kind": "no_connect"})
    for n, items in carry:
        ride(n, items, [], {})
    for n, items, dropped in stubs:
        for w in dropped:
            _transform_wire(w, f)
        ride(n, items, dropped, {"with_stub_wires": len(dropped)})
    gone = {id(w) for t in (*tasks, *bare) for w in t[2]}
    tree[:] = [c for c in tree if id(c) not in gone]
    rerouted, fallbacks = _route_pins(sheet, [(n, t, len(d)) for n, t, d in tasks], ref,
                                      glyph=power is not None)
    turned = [a.node for _n, items, *_ in (*carry, *stubs) for a in items if a.kind == "glyph"]
    _clear_symbols(sheet, text, rode,                 # a quarter turn: see to the names
                   [*turned, *(insts if power is not None else ())] if lin.a == 0 else [])
    after = _state(sheet, insts)
    if power is not None:
        warnings.append("power symbols are not in build_project's lock: a rebuild "
                        "re-emits this glyph where the emitter places it")
    return {"text": dumps_kicad(tree), "power_symbol": power,
            "uuids": {str(child(inst, "uuid")[1]) for inst in insts
                      if power is None and child(inst, "uuid")},
            "before": before, "after": after,
            "rerouted": rerouted, "carried": carried, "label_fallbacks": fallbacks,
            "grid_snap_mm": [fnum(corr[0]), fnum(corr[1])], "warnings": warnings}


def _run(sch_path: str, ref: str, op: str, arg, *, unit, apply: bool,
         out_path: str | None, lens: str, absolute: bool = False) -> dict:
    p = Path(sch_path)
    if not p.is_file():
        return {"ok": False, "error": f"schematic not found: {sch_path}"}
    original = p.read_text()
    try:
        res = apply_symbol_edit(original, ref, op, arg, unit=unit, absolute=absolute)
    except EditError as e:
        return {"ok": False, "op": op, "ref": ref, "error": str(e)}
    res["text"], notes = finish_drawing(p, original, res["text"], res["uuids"])
    res["warnings"] += notes
    report = verify_edit(p, original, res["text"], lens=lens)
    out = {"ok": bool(report["netlist"].get("equivalent")), "op": op, "ref": ref,
           "sch_path": str(p),
           **{k: v for k, v in res.items() if k not in ("text", "uuids")},
           **report, "written": None}
    if not out["ok"]:
        out["error"] = ("refused: the edit would change the netlist "
                        f"({report['netlist'].get('reason', 'see netlist')}); nothing written")
        return out
    if apply:
        dest = Path(out_path) if out_path else p
        dest.write_text(res["text"])
        out["written"] = str(dest)
    return out


def move_symbol(sch_path: str, ref: str, dx_mm: float | None = None,
                dy_mm: float | None = None, *, x_mm: float | None = None,
                y_mm: float | None = None, unit: int | None = None,
                apply: bool = True, out_path: str | None = None,
                lens: str = "production") -> dict:
    """Translate ``ref`` by ``(dx_mm, dy_mm)`` or to origin ``(x_mm, y_mm)``."""
    rel = dx_mm is not None or dy_mm is not None
    absl = x_mm is not None or y_mm is not None
    if rel == absl:
        return {"ok": False, "op": "move", "ref": ref,
                "error": "give exactly one of (dx_mm, dy_mm) or (x_mm, y_mm)"}
    if absl:
        if x_mm is None or y_mm is None:
            return {"ok": False, "op": "move", "ref": ref,
                    "error": "x_mm and y_mm go together"}
        return _run(sch_path, ref, "move", (x_mm, y_mm), unit=unit, apply=apply,
                    out_path=out_path, lens=lens, absolute=True)
    return _run(sch_path, ref, "move", (dx_mm or 0.0, dy_mm or 0.0), unit=unit,
                apply=apply, out_path=out_path, lens=lens)


def rotate_symbol(sch_path: str, ref: str, degrees: int, *, unit: int | None = None,
                  apply: bool = True, out_path: str | None = None,
                  lens: str = "production") -> dict:
    """Rotate ``ref`` counter-clockwise on screen by 90 / 180 / 270 about its origin."""
    try:
        deg = int(degrees) % 360
    except (TypeError, ValueError):
        deg = -1
    if deg not in (90, 180, 270):
        return {"ok": False, "op": "rotate", "ref": ref,
                "error": f"degrees must be 90, 180 or 270 (got {degrees!r})"}
    return _run(sch_path, ref, "rotate", deg, unit=unit, apply=apply,
                out_path=out_path, lens=lens)


def mirror_symbol(sch_path: str, ref: str, axis: str, *, unit: int | None = None,
                  apply: bool = True, out_path: str | None = None,
                  lens: str = "production") -> dict:
    """Mirror ``ref`` about its origin: ``axis="x"`` flips top↔bottom (KiCad's
    ``(mirror x)``), ``"y"`` flips left↔right (``(mirror y)``)."""
    ax = str(axis).lower()
    if ax not in ("x", "y"):
        return {"ok": False, "op": "mirror", "ref": ref,
                "error": f"axis must be 'x' or 'y' (got {axis!r})"}
    return _run(sch_path, ref, "mirror", ax, unit=unit, apply=apply,
                out_path=out_path, lens=lens)


__all__ = ["GRID_MM", "EditError", "apply_symbol_edit", "mirror_symbol",
           "move_symbol", "rotate_symbol"]
