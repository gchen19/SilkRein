"""#367 — the seed poses of :func:`~.spec_plan.plan_spec` (``seed_poses=True``).

A coarse ``at_mm`` (and a ``rotation_deg`` where it is not 0) for every part the author
gave no ``at_mm``, per page of the build's sheet plan:

* the page's blocks are the sch_gd grouping (``layer3_judgment/grouping``:
  ``_group_parts`` + ``_merge_support_blocks``) in the build's block order
  (``_flow_ordered_blocks`` — source to sink where nets carry a ``driver``, else
  alphabetical), laid left to right;
* in a block the anchor goes first — the anchor of the largest non-neutral motif the
  checker forecasts there, else the part with the most connected pads — and every
  other part is put beside the placed part it shares a net with (a signal net before a
  supply net, ground never), on the side that part's pin points to, turned so the pin
  it connects by faces that pin: a decoupler lands by its consumer's supply pin;
* everything is on the 1.27 mm grid, with each part's pin-inclusive box kept a grid
  step clear of every other, so the checker's ``poses.body_overlap`` /
  ``poses.stacked`` come back clean. Authored ``at_mm`` parts are obstacles, never
  moved; new blocks start right of them.

What the build does with them (measured on #367, see the PR): sch_gd seeds its
placement solver from the spec ``at_mm`` only on a sheet whose layout plan is ONE block
(``glue_stages_place._stage_place_parts``); a sheet of two or more blocks is band-seeded
by block and the positions are discarded. ``rotation_deg`` is each symbol's starting
rotation everywhere. And ``at_mm`` is the BOARD position of a part with no
``pcb_at_mm``: once the parts are no longer stacked on the default point, the SR-1794
guard no longer runs the board placer, so the footprints are emitted at these
schematic coordinates (``rotation_deg`` also turns a footprint with no
``pcb_rotation_deg``, SR-3276). The report's ``pages`` say which sheets read the
positions and its ``warnings`` name the board effect.
"""
from __future__ import annotations

import contextlib
import io
import warnings

GRID = 1.27
#: Clearance kept between two parts' pin-inclusive boxes.
CLEAR = 2.54
#: Gap between two blocks, and the page origin of the first one.
BLOCK_GAP = 12.7
ORIGIN = (50.8, 50.8)
_NEUTRAL = frozenset({"decoupler", "bypass_rail", "user_pose"})


def _snap(v: float) -> float:
    return round(round(v / GRID) * GRID, 2)


def _row(field: str, value, reason: str) -> dict:
    return {"field": field, "value": value, "reason": reason}


class _Geo:
    """Pin positions and pin-inclusive boxes off the build's symbol catalog."""

    def __init__(self, circuit, lib_symbols: dict) -> None:
        from silkroute.schematic.authoring.sch_gd._util import _catalog_for
        self.catalog = _catalog_for(circuit, lib_symbols)

    def pin(self, part, pad):
        from silkroute.schematic.authoring.sch.geometry import pin_world_position
        try:
            return pin_world_position(part, str(pad), self.catalog)
        except Exception:
            return None

    def box(self, part, pads) -> tuple[float, float, float, float]:
        from silkroute.schematic.authoring.sch.geometry import body_world_bbox
        from silkroute.schematic.authoring.sch_gd._util import _lib_id
        try:
            x0, y0, x1, y1 = body_world_bbox(part, _lib_id(part), self.catalog)
        except Exception:
            x, y = part.at_mm
            x0, y0, x1, y1 = x - 5.08, y - 5.08, x + 5.08, y + 5.08
        for pad in pads:
            pt = self.pin(part, pad)
            if pt is not None:
                x0, y0, x1, y1 = min(x0, pt[0]), min(y0, pt[1]), max(x1, pt[0]), max(y1, pt[1])
        return x0, y0, x1, y1


def _hits(a, b, clear: float = CLEAR) -> bool:
    return (a[0] < b[2] + clear and b[0] < a[2] + clear
            and a[1] < b[3] + clear and b[1] < a[3] + clear)


def _shift(box, dx: float, dy: float):
    return box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy


# --- the netlist, as the seeder reads it ----------------------------------------

class _Nets:
    def __init__(self, circuit) -> None:
        from silkroute.core.authoring.sch.net_roles import is_ground_net, is_power_net
        self.pads: dict[str, set[str]] = {}
        self.links: dict[str, list[tuple[str, str, bool]]] = {}   # ref -> (net, pad, signal)
        self.members: dict[str, list[tuple[str, str]]] = {}
        for net in circuit.nets:
            nodes = list(dict.fromkeys((str(r), str(p)) for r, p in net.nodes))
            for ref, pad in nodes:
                self.pads.setdefault(ref, set()).add(pad)
            if is_ground_net(net.name):
                continue
            signal = not is_power_net(net.name)
            self.members[net.name] = nodes
            for ref, pad in nodes:
                self.links.setdefault(ref, []).append((net.name, pad, signal))

    def npads(self, ref: str) -> int:
        return len(self.pads.get(ref, ()))


# --- one page ---------------------------------------------------------------------

def _page_circuit(ctx: dict, page):
    """The circuit the page's sch_gd run parses (its slice of the spec)."""
    if not ctx["hierarchical"]:
        return ctx["circuit"]
    from silkroute.parts.authoring.pcb.spec_parse import parse_spec
    from silkroute.schematic.authoring.sch.hierarchy import _subset_spec_dict_for_sheet
    part_sheet = {p.ref: p.sheet for p in ctx["planned"].parts}
    sub = _subset_spec_dict_for_sheet(ctx["expanded"], page, part_sheet)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return parse_spec(sub, strict=False, allow_pad_conflicts=True)


def _blocks(circuit) -> list[tuple[str, list[str]]]:
    """``[(block id, refs)]`` in the build's block order (module docstring)."""
    from silkroute.schematic.authoring.sch_gd.layer3_judgment import grouping as g
    parts = list(circuit.parts)
    with warnings.catch_warnings(), contextlib.redirect_stderr(io.StringIO()):
        warnings.simplefilter("ignore")
        groups = g._group_parts(circuit, parts)
        groups = g._merge_support_blocks(circuit, groups, None,
                                         invented=g._invented_block_ids(parts, groups))
        order = g._flow_ordered_blocks(circuit, groups, None)
    return [(b, sorted({r for r, gid in groups.items() if gid == b})) for b in order]


def _anchor(refs: list[str], matches: list[dict], nets: _Nets) -> str:
    inside = [m for m in matches if m["anchor_ref"] in refs and m["template"] not in _NEUTRAL]
    if inside:
        best = max(inside, key=lambda m: (len(m["member_refs"]), m["anchor_ref"]))
        return best["anchor_ref"]
    return max(refs, key=lambda r: (nets.npads(r), r))


class _Block:
    """Lay one block out in its own frame, the anchor at the origin."""

    def __init__(self, geo: _Geo, nets: _Nets, items: dict, authored_rot: set) -> None:
        self.geo, self.nets, self.items, self.authored_rot = geo, nets, items, authored_rot
        self.placed: dict = {}      # key -> posed PartSpec
        self.boxes: dict = {}

    def _posed(self, part, xy, rot):
        from dataclasses import replace
        return replace(part, at_mm=(xy[0], xy[1]), rotation_deg=float(rot))

    def _rotations(self, key) -> list[float]:
        part = self.items[key]
        if key in self.authored_rot or self.nets.npads(part.ref) != 2:
            return [float(part.rotation_deg)]
        return [0.0, 90.0, 180.0, 270.0]

    def put(self, key, xy, rot) -> None:
        part = self._posed(self.items[key], xy, rot)
        self.placed[key] = part
        self.boxes[key] = self.geo.box(part, self.nets.pads.get(part.ref, ()))

    def free(self, box) -> bool:
        return not any(_hits(box, b) for b in self.boxes.values())

    def host_of(self, key):
        """``(host key, host pad, own pad)`` — the placed part to sit beside."""
        ref = self.items[key].ref
        best, best_score = None, None
        for net, pad, signal in self.nets.links.get(ref, ()):
            for hkey, hpart in self.placed.items():
                if hpart.ref == ref:
                    continue
                for href, hpad in self.nets.members.get(net, ()):
                    if href == hpart.ref:
                        score = (signal, self.nets.npads(href), str(hkey))
                        if best_score is None or score > best_score:
                            best, best_score = (hkey, hpad, pad), score
        return best

    def beside(self, key, host) -> bool:
        hkey, hpad, pad = host
        hpart = self.placed[hkey]
        hp = self.geo.pin(hpart, hpad)
        if hp is None:
            return False
        hb = self.boxes[hkey]
        cx, cy = (hb[0] + hb[2]) / 2, (hb[1] + hb[3]) / 2
        dx, dy = hp[0] - cx, hp[1] - cy
        side = ((1 if dx >= 0 else -1), 0) if abs(dx) >= abs(dy) else (0, (1 if dy >= 0 else -1))
        options = []
        for rot in self._rotations(key):
            options.extend(self._candidate(key, rot, pad, hp, side))
        options.sort(key=lambda o: o[0])
        for _cost, xy, rot in options:
            box = self.geo.box(self._posed(self.items[key], xy, rot),
                               self.nets.pads.get(self.items[key].ref, ()))
            if self.free(box):
                self.put(key, xy, rot)
                return True
        return False

    def _candidate(self, key, rot, pad, hp, side):
        """Positions for ``key`` at ``rot`` beyond the host pin ``hp`` on ``side``:
        flush first, then sliding along the side and outward."""
        part = self._posed(self.items[key], (0.0, 0.0), rot)
        pp = self.geo.pin(part, pad)
        if pp is None:
            return []
        b = self.geo.box(part, self.nets.pads.get(part.ref, ()))
        sx, sy = side
        if sx:
            base_x = hp[0] + CLEAR - b[0] if sx > 0 else hp[0] - CLEAR - b[2]
            base_y = hp[1] - pp[1]
        else:
            base_y = hp[1] + CLEAR - b[1] if sy > 0 else hp[1] - CLEAR - b[3]
            base_x = hp[0] - pp[0]
        out = []
        for outward in range(8):
            for k in range(25):
                slide = (k + 1) // 2 * (1 if k % 2 else -1) * CLEAR
                x = base_x + sx * outward * CLEAR + (0 if sx else slide)
                y = base_y + sy * outward * CLEAR + (slide if sx else 0)
                xy = (_snap(x), _snap(y))
                face = abs(xy[0] + pp[0] - hp[0]) + abs(xy[1] + pp[1] - hp[1])
                out.append(((outward, abs(slide), face), xy, rot))
        return out

    def below(self, key) -> None:
        """A part with no placed neighbour: on a row under the block."""
        rot = float(self.items[key].rotation_deg)
        y = max((b[3] for b in self.boxes.values()), default=0.0) + CLEAR * 2
        x = min((b[0] for b in self.boxes.values()), default=0.0)
        part = self._posed(self.items[key], (0.0, 0.0), rot)
        b = self.geo.box(part, self.nets.pads.get(part.ref, ()))
        for step in range(400):
            xy = (_snap(x - b[0] + step * CLEAR), _snap(y - b[1]))
            if self.free(_shift(b, *xy)):
                self.put(key, xy, rot)
                return
        self.put(key, (_snap(x - b[0]), _snap(y - b[1] + 400 * CLEAR)), rot)

    def lay_out(self, order: list) -> None:
        first = order[0]
        self.put(first, (0.0, 0.0), float(self.items[first].rotation_deg))
        pending = list(order[1:])
        while pending:
            for key in pending:
                host = self.host_of(key)
                if host is not None and self.beside(key, host):
                    pending.remove(key)
                    break
            else:
                self.below(pending.pop(0))


def _order_in_block(keys: list, anchor_key, nets: _Nets, items: dict) -> list:
    """The anchor, then breadth-first over shared non-ground nets."""
    ref_of = {k: items[k].ref for k in keys}
    order, frontier = [anchor_key], [anchor_key]
    rest = [k for k in keys if k != anchor_key]
    while rest:
        nxt = []
        for k in frontier:
            nets_k = {n for n, _p, _s in nets.links.get(ref_of[k], ())}
            near = [r for r in rest if nets_k & {n for n, _p, _s in nets.links.get(ref_of[r], ())}]
            near.sort(key=lambda r: (-nets.npads(ref_of[r]), str(r)))
            for r in near:
                rest.remove(r)
                order.append(r)
                nxt.append(r)
        if not nxt:
            rest.sort(key=lambda r: (-nets.npads(ref_of[r]), str(r)))
            order.append(rest[0])
            nxt = [rest.pop(0)]
        frontier = nxt
    return order


def _page(ctx: dict, page, forecast_rows: list, keys_by_ref: dict, posed: dict,
          authored_rot: set, cursor: float) -> tuple[dict, dict, float]:
    """``({key: (x, y, rot)}, page note, next cursor)`` for the unposed parts of one
    page, its blocks starting at x = ``cursor`` (pages carved out of one authored sheet
    share its frame: if the SR-2460 gate keeps the sheet whole they share a page)."""
    circuit = _page_circuit(ctx, page)
    geo, nets = _Geo(circuit, ctx["lib_symbols"]), _Nets(circuit)
    blocks = _blocks(circuit)
    obstacles = [geo.box(p, nets.pads.get(p.ref, ())) for p in circuit.parts
                 if posed.get((p.ref, int(p.unit))) is not None]
    cursor = max([cursor, *(b[2] + BLOCK_GAP for b in obstacles)])
    out: dict = {}
    for _bid, refs in blocks:
        keys = [k for r in refs for k in keys_by_ref.get(r, ()) if k not in posed]
        if not keys:
            continue
        items = {k: next(p for p in circuit.parts if (p.ref, int(p.unit)) == k) for k in keys}
        anchor = _anchor(sorted({k[0] for k in keys}), forecast_rows, nets)
        akey = next((k for k in keys if k[0] == anchor), keys[0])
        blk = _Block(geo, nets, items, authored_rot)
        blk.lay_out(_order_in_block(keys, akey, nets, items))
        x0 = min(b[0] for b in blk.boxes.values())
        y0 = min(b[1] for b in blk.boxes.values())
        dx, dy = _snap(cursor - x0), _snap(ORIGIN[1] - y0)
        for key, part in blk.placed.items():
            out[key] = (_snap(part.at_mm[0] + dx), _snap(part.at_mm[1] + dy),
                        float(part.rotation_deg))
        cursor = max(b[2] for b in blk.boxes.values()) + dx + BLOCK_GAP
    note = {"blocks": [b for b, _r in blocks],
            "sch_gd_reads_positions": len(blocks) <= 1}
    return out, note, cursor


def seed_poses(out: dict, ctx: dict, forecast: dict) -> dict:
    """Write seed poses into ``out`` (in place); return the report section."""
    sec: dict = {"filled": [], "kept": [], "skipped": [], "pages": {}, "warnings": []}
    raw = [p for p in out.get("parts") or () if isinstance(p, dict)]
    raw_by_key = {(str(p.get("ref")), int(p.get("unit") or 1)): p for p in raw}
    circuit = ctx["circuit"]
    keys_by_ref: dict[str, list] = {}
    for p in circuit.parts:
        keys_by_ref.setdefault(p.ref, []).append((p.ref, int(p.unit)))
    posed = {k: p for k, p in raw_by_key.items() if p.get("at_mm") is not None}
    sec["kept"].extend(_row(f"parts[{k[0]}].at_mm", p["at_mm"], "authored")
                       for k, p in sorted(posed.items()))
    for ref, keys in sorted(keys_by_ref.items()):
        if any(k not in raw_by_key for k in keys):
            sec["skipped"].append(_row(f"parts[{ref}].at_mm", None,
                                       "a multi-unit part listed once; its units are "
                                       "expanded at build time and have no entry to pose"))
            posed.update(dict.fromkeys(keys))
    authored_rot = {k for k, p in raw_by_key.items() if p.get("rotation_deg") is not None}
    page_of = {p.ref: p.sheet for p in ctx["planned"].parts} if ctx["hierarchical"] else {}
    pages = sorted({page_of.get(r) for r in keys_by_ref}, key=str)
    authored_of = {page_of.get(p.ref): p.sheet for p in circuit.parts}
    cursors: dict = {}
    for page in pages:
        refs = {r for r in keys_by_ref if page_of.get(r) == page}
        rows = (forecast.get(_key(page)) or {}).get("matches") or []
        sheet = authored_of.get(page)
        poses, note, cursors[sheet] = _page(ctx, page, rows,
                                            {r: keys_by_ref[r] for r in refs}, posed,
                                            authored_rot, cursors.get(sheet, ORIGIN[0]))
        sec["pages"][_key(page)] = note
        _write(raw_by_key, poses, authored_rot, note, sec)
    _board_warning(raw_by_key, sec)
    return sec


def _key(page) -> str:
    return "<root>" if page is None else str(page)


def _write(raw_by_key: dict, poses: dict, authored_rot: set, note: dict, sec: dict) -> None:
    why = ("seed pose: block order, anchor first, beside the pin it connects to"
           + ("" if note["sch_gd_reads_positions"] else
              "; this page has several blocks, so sch_gd band-seeds it and reads only "
              "the rotation"))
    for key, (x, y, rot) in sorted(poses.items()):
        entry = raw_by_key[key]
        entry["at_mm"] = [x, y]
        value: dict = {"at_mm": [x, y]}
        if key not in authored_rot and rot % 360:
            entry["rotation_deg"] = rot
            value["rotation_deg"] = rot
        sec["filled"].append(_row(f"parts[{key[0]}].at_mm", value, why))


def _board_warning(raw_by_key: dict, sec: dict) -> None:
    filled = {r["field"].split("[", 1)[1].split("]", 1)[0] for r in sec["filled"]}
    no_board = sorted(r for r in filled
                      if not any(p.get("pcb_at_mm") is not None
                                 for (ref, _u), p in raw_by_key.items() if ref == r))
    if no_board:
        sec["warnings"].append(
            f"seed poses change the BOARD: {len(no_board)} part(s) have no pcb_at_mm, and "
            "at_mm is their board position — with the parts no longer stacked on the "
            "default point the board placer (SR-1794) no longer runs for them, so the "
            "footprints are emitted at these schematic coordinates; rotation_deg also "
            "turns a footprint with no pcb_rotation_deg (SR-3276). Parts: "
            + ", ".join(no_board))
