"""Further sheets for a function that is too big for one page, and a root page joined by names.

The owner's choice (2026-12-25): titled blocks on one page, and more sheets of the same function when
they do not fit. ``divide`` says which block goes on which sheet; ``named_root`` writes the root
without wires, for a project whose wired root is a tangle. ``compose.py`` calls both.
"""
from __future__ import annotations

import collections
import itertools
import re
from pathlib import Path

LETTER = 1.15           # width of one letter of a net name, mm, measured generously
STUB = 2.54


def _cut(groups: list, nets: list) -> int:
    """How many more sheets than one the nets stand on, together."""
    return sum(len(on) - 1 for net in set().union(*nets) if (on := [
        g for g in groups if any(net in nets[i] for i in g)]))


def _divisions(n: int, k: int):
    """Every way to put ``n`` blocks on exactly ``k`` sheets, once each."""
    def grow(i, groups):
        if i == n:
            if len(groups) == k:
                yield [list(g) for g in groups]
            return
        if len(groups) + n - i < k:
            return
        for g in groups:
            g.append(i)
            yield from grow(i + 1, groups)
            g.pop()
        if len(groups) < k:
            yield from grow(i + 1, [*groups, [i]])
    return grow(0, [])


EVERY = 9               # up to this many blocks every division is looked at


def divide(nets: list, fits) -> list:
    """``[[block, ...], ...]``: the fewest sheets on which the blocks fit, with the fewest nets
    between them. ``nets[i]`` are the signals of block ``i``, ``fits(blocks)`` says if they go on
    one page. A block that fits on no page gets one of its own."""
    known = {}

    def ok(group):
        key = tuple(group)
        if key not in known:
            known[key] = len(group) < 2 or fits(group)
        return known[key]

    n = len(nets)
    if n <= EVERY:
        for k in range(1, n + 1):
            ways = [(_cut(g, nets), g) for g in _divisions(n, k) if all(map(ok, g))]
            if ways:
                return min(ways)[1]
    groups = []
    for i in range(n):                                  # many blocks: in their order, page after page
        if groups and ok([*groups[-1], i]):
            groups[-1].append(i)
        else:
            groups.append([i])
    best = _cut(groups, nets)
    while True:                                         # then move or swap while that cuts less
        tries = []
        for a, b in itertools.permutations(range(len(groups)), 2):
            for i in groups[a]:
                for j in (None, *groups[b]):
                    new = [list(g) for g in groups]
                    new[a] = sorted({*groups[a], j} - {i, None})
                    new[b] = sorted({*groups[b], i} - {j})
                    new = [g for g in new if g]
                    if (len(new), _cut(new, nets)) < (len(groups), best):
                        tries.append((len(new), _cut(new, nets), new))
        found = next((t for t in sorted(tries) if all(ok(g) for g in t[2])), None)
        if found is None:
            return sorted(groups)
        _k, best, groups = found


def _natural(name: str) -> list:
    return [(0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.split(r"(\d+)", name) if t]


def named_root(path: Path, infos: list, *, root_uuid: str, project: str, pack) -> str:
    """Write the root: a box for each sheet with the titles of its blocks below, inputs left and the rest
    right, and at every pin the name of its net as a global label, which is also what gives the net its
    plain name. Returns the paper."""
    from silkrein.schematic.authoring.sch import hierarchy as h
    from silkrein.schematic.authoring.sch.emit import emit_global_label, emit_wire_segment
    from silkrein.schematic.authoring.sch.root_layout import order_sub_sheets
    from silkrein.schematic.authoring.sch.uuids import deterministic_uuid

    def grid(v):
        return round(v / 2.54 + 0.499) * 2.54

    boxes = []
    for sub in order_sub_sheets(infos):
        pins = sorted(sub["pins"], key=lambda p: _natural(p[0]))
        sides = [p for p in pins if p[1] == "input"], [p for p in pins if p[1] != "input"]
        text = [max((len(n) for n, _s in side), default=0) * LETTER for side in sides]
        out = [grid(t + STUB + 5) if t else 0.0 for t in text]
        w = grid(max(38.1, sum(text) + 10, len(sub["name"]) * 1.3))
        high = 2.54 * (max(map(len, sides)) + 2)
        said = [f"- {b}" for b in sub["blocks"] if b] or [f"{sub['part_count']} parts"]
        out[1] = max(out[1], grid(max(map(len, said)) * LETTER) - w)
        boxes.append((sub, sides, out, w, max(high, 15.24), said))
    paper, spots = pack([(out[0] + w + out[1], high + 12.7 + 2.54 * len(said)) for _s, _p, out, w, high, said in boxes])
    lines = []
    for page, ((sub, sides, out, w, high, said), spot) in enumerate(zip(boxes, spots), 2):
        x, y = grid(spot[0]) + out[0], grid(spot[1]) + 5.08
        placed = []
        for side, pins, px, way in (("left", sides[0], x, -1), ("right", sides[1], x + w, 1)):
            for k, (net, shape) in enumerate(pins, 1):
                at, end = (px, y + 2.54 * k), (px + way * STUB, y + 2.54 * k)
                key = f"{project}/{sub['name']}/{net}"
                placed.append((net, shape, side, at))
                lines += [emit_wire_segment(at, end, deterministic_uuid(f"rootstub/{key}")),
                          emit_global_label(net, end, deterministic_uuid(f"rootname/{key}"),
                                            rotation_deg=0 if way > 0 else 180,
                                            justify="left" if way > 0 else "right")]
        box = h._emit_root_sheet_block(
            sub["name"], sub["filename"], at=(x, y), size=(w, high), pins=placed, page=page,
            instance_uuid=sub["instance_uuid"], project_name=project, root_uuid=root_uuid)
        # the engine writes the file name on the edge of the box
        lines.append(re.sub(r'("Sheetfile" "[^"]*"\s*\(at \S+) \S+', rf"\1 {y + high + 1.27:.4f}", box))
        lines += [h._emit_root_caption(t, (x, y + high + 5.08 + 2.54 * k), project_name=project,
                                       sheet_name=sub["name"], line=k) for k, t in enumerate(said)]
    path.write_text('(kicad_sch\n\t(version 20250114)\n\t(generator "silkrein_compose")\n'
                    f'\t(generator_version "1.0")\n\t(uuid "{root_uuid}")\n\t(paper "{paper}")\n'
                    "\t(lib_symbols)\n" + "\n".join(lines) + '\n\t(sheet_instances\n\t\t(path "/"\n'
                    '\t\t\t(page "1")\n\t\t)\n\t)\n\t(embedded_fonts no)\n)\n')
    return paper


def _mixed_plan(ordered: list, named: set) -> tuple:
    """The engine's plan of a wired root for the nets that are not ``named``; a named net has its pins at
    the left edge of the boxes, below the wired ones, and ``[(net, pin, end of its stub)]``."""
    from silkrein.schematic.authoring.sch import root_wires as rw
    from silkrein.schematic.authoring.sch.root_layout import choose_paper, plan_root_layout
    ncols = rw.hier_columns(len(ordered))
    grid = [{**s, "col": i % ncols, "row": i // ncols} for i, s in enumerate(ordered)]
    everything = rw._topology(grid, ncols)
    topo = {n: t for n, t in everything.items() if n not in named}
    orders = rw._initial_orders(grid, topo, ncols)
    for row, nets in orders["slots"].items():
        orders["slots"][row] = sorted((n for n in nets if n in topo), key=_natural) + sorted(
            (n for n in nets if n in named), key=_natural)
    room = {True: max((rw.flag_length(n) for n in topo), default=0.0),
            False: max((grid_up(len(n) * LETTER + STUB) for n in named), default=0.0)}
    layout = plan_root_layout(
        ordered, lane_count=max((len(v) for v in orders["lanes"].values()), default=0), columns=ncols,
        band_lanes=len(orders["band"]), gutter_extra=max(room.values()) + 2 * STUB,
        row_heights={r: rw.row_height(len(nets)) for r, nets in orders["slots"].items()})
    left = room[False] if named else 0.0                # the names of the first column need a margin
    for b in layout["boxes"]:
        b["at"] = (b["at"][0] + left, b["at"][1])
        b["caption_at"] = [(x + left, y) for x, y in b["caption_at"]]
    for side in ("col_left", "col_right"):
        layout[side] = [x + left for x in layout[side]]
    layout["paper"] = choose_paper(max(b["at"][0] + b["box_w"] for b in layout["boxes"]),
                                   max(b["at"][1] + b["box_h"] + 12.7 for b in layout["boxes"]))
    orders, plan = rw._swap_orders(layout, topo, orders)
    plan |= {"layout": layout, "pins": {}, "reordered": False}
    stubs = []
    for b in layout["boxes"]:
        plan["pins"][b["name"]] = mine = {}
        for net, _shape in b["pins"]:
            side = "left" if net in named else topo[net]["ends"][b["name"]][0]
            at = rw.pin_point(b, side, orders["slots"][b["row"]].index(net))
            mine[net] = (side, at)
            if net in named:
                stubs.append((b["name"], net, at, (round(at[0] - STUB, 4), at[1])))
    plan["flags"] = rw.place_flags(plan)
    for net in named:
        plan["wires"][net], plan["junctions"][net] = [], []
    return plan, stubs


def grid_up(v: float) -> float:
    return round(v / 2.54 + 0.499) * 2.54


def many_sheets(infos: list, most: int = 2) -> set:
    """The nets that stand on more than ``most`` sheets."""
    on = collections.Counter(n for i in infos for n, _shape in i["pins"])
    return {n for n, k in on.items() if k > most}


def mixed_root(path: Path, infos: list, *, root_uuid: str, project: str) -> dict:
    """Write the root by the owner's rule (2026-12-26): a net with more than two connections, here on more
    than two sheets, is joined by its name; one that runs from a sheet to one other is a wire."""
    from silkrein.schematic.authoring.sch import hierarchy as h
    from silkrein.schematic.authoring.sch.emit import emit_global_label, emit_wire_segment
    from silkrein.schematic.authoring.sch.uuids import deterministic_uuid
    named, kept = many_sheets(infos), {}

    def plan(ordered, *, flags=False):
        kept["plan"], kept["stubs"] = _mixed_plan(ordered, named)
        return kept["plan"]
    engine, h.plan_root_wires = h.plan_root_wires, plan
    try:
        got = h._build_root_sch(path, root_uuid=root_uuid, project_name=project, sub_sheets=infos)
    finally:
        h.plan_root_wires = engine
    lines = []
    for sheet, net, at, end in kept.get("stubs", ()):
        key = f"{project}/{sheet}/{net}"
        lines += [emit_wire_segment(at, end, deterministic_uuid(f"rootstub/{key}")),
                  emit_global_label(net, end, deterministic_uuid(f"rootname/{key}"),
                                    rotation_deg=180, justify="right")]
    text = path.read_text()
    path.write_text(text.replace("\t(sheet_instances", "\n".join([*lines, "\t(sheet_instances"]), 1))
    return {"paper": got.get("paper"), "joined_by": "both", "named": sorted(named),
            "wire_crossings": kept["plan"]["crossings"] if kept else []}
