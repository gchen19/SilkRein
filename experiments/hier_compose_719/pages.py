"""Further sheets for a function that is too big for one page, and a root page joined by names.

The owner's choice (2026-12-25): titled blocks on one page, and more sheets of the same function when
they do not fit. ``divide`` says which block goes on which sheet; ``named_root`` writes the root
without wires, for a project whose wired root is a tangle. ``compose.py`` calls both.
"""
from __future__ import annotations

import itertools
import re
import textwrap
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



def _said(sub: dict, width: float) -> list:
    """What stands below the box of a sheet: the titles of its blocks, broken to the width of the box."""
    said = [f"- {b}" for b in sub["blocks"] if b] or [f"{sub['part_count']} parts"]
    return [line for t in said for line in textwrap.wrap(t, max(12, int(width / LETTER)), subsequent_indent="   ")]


def _paper(boxes: list, rl) -> str:
    """The smallest paper that holds the boxes and what stands below them. Only the title block in the
    corner is kept free, not the whole strip beside it: a long list on the left may stand there."""
    ends = [(b["at"][0] + max(b["box_w"], *(LETTER * len(t) for t in b["caption"])), b["caption_at"][-1][1] + 2.54)
            for b in boxes]
    for name, w, h in rl.PAPER_SIZES_MM:
        if all(x <= w - rl.ROOT_MARGIN and y <= h - 15 and (x < w - 125 or y < h - 48) for x, y in ends):
            return name
    return rl.PAPER_SIZES_MM[-1][0]


def wired_root(path: Path, infos: list, *, root_uuid: str, project: str) -> dict:
    """The engine's wired root, with the titles of the blocks below each box in place of its list of parts
    and nets (the owner, 2026-12-26: the drawing says the nets already)."""
    from silkrein.schematic.authoring.sch import hierarchy as h
    from silkrein.schematic.authoring.sch import root_layout as rl
    boxes = []

    def titled(plan):
        def with_titles(*args, **more):
            got = plan(*args, **more)
            layout = got.get("layout", got)
            boxes[:] = layout["boxes"]
            for b in boxes:
                (x, y), high = b["at"], b["box_h"]
                b["caption"] = _said(b, b["box_w"])
                b["caption_at"] = [(x, round(y + high + 5.08 + 2.54 * k, 4)) for k in range(len(b["caption"]))]
            layout["paper"] = _paper(boxes, rl)
            return got
        return with_titles
    before = h.plan_root_wires, h.plan_root_layout, rl.ROW_GAP
    lines = max(len(_said(i, rl.box_size_for(i)[0])) for i in infos)
    h.plan_root_wires, h.plan_root_layout = titled(before[0]), titled(before[1])
    rl.ROW_GAP = max(rl.ROW_GAP, 10.16 + 2.54 * lines)
    try:
        got = h._build_root_sch(path, root_uuid=root_uuid, project_name=project, sub_sheets=infos)
    finally:
        h.plan_root_wires, h.plan_root_layout, rl.ROW_GAP = before
    text = path.read_text()
    for b in boxes:                                     # the engine writes the file name on the edge of the box
        text = re.sub(rf'("Sheetfile" "{re.escape(b["filename"])}"\s*\(at \S+) \S+',
                      rf"\1 {b['at'][1] + b['box_h'] + 1.27:.4f}", text)
    path.write_text(text)
    return got
