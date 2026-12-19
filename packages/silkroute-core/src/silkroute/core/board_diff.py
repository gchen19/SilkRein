"""Structural diff of two ``.kicad_pcb`` files (#250), offline.

The body of :func:`silkroute.core.queries.diff_boards`. Every section carries
``checked: True`` and the result lists what is ``not_compared``, so a zero count
means "compared and equal" and nothing else. Copper is compared by net NAME
(SR-1931): an id means nothing across two boards, and a KiCad-10-saved board
writes none.
"""
from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from collections.abc import Callable, Hashable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import sexpr
from .analysis.pdn_parse import _declared_nets, _net_name_of

#: Rows listed per added / removed / changed list; the counts are complete.
LIST_CAP = 50

#: What two boards can differ in without a section below saying so.
NOT_COMPARED = (
    "footprint silkscreen, courtyard and fab drawings, text placement and 3D models",
    "pad mask, paste, thermal and clearance overrides",
    "pad shapes of a footprint that changed side",
    "via padstacks, tenting and teardrop settings",
    "lock flags and uuids",
    "net classes and design rules (they live in the .kicad_pro / .kicad_dru)",
)

#: Top-level items the sections cover, or that carry no design content. Any other
#: kind that differs is named in ``other_changed``.
_COVERED = frozenset({
    "footprint", "segment", "arc", "via", "zone", "net", "version", "generator",
    "generator_version", "embedded_fonts",
})

_IDENTITY = frozenset({"uuid", "tstamp", "locked"})
#: The same fill, written by different KiCad versions.
_FILL_WORDS = {"none": "no", "solid": "yes"}


def _plain(node: Any) -> Any:
    """A hashable copy of a parsed item without its uuid or lock."""
    if not isinstance(node, list):
        if isinstance(node, (int, float)) and not isinstance(node, bool):
            return float(node)      # ``22`` and ``22.0`` also print the same
        return sexpr._sym(node) or node
    tag = sexpr.tag_of(node)
    if tag == "layers":             # a set; KiCad re-orders it on save
        return ("layers", *sorted(map(str, node[1:])))
    if tag == "fill" and len(node) == 2:
        word = _plain(node[1])
        return ("fill", _FILL_WORDS.get(word, word))
    return tuple(_plain(c) for c in node
                 if not (isinstance(c, list) and sexpr.tag_of(c) in _IDENTITY)
                 and sexpr._sym(c) != "locked")


def _children(node: list, *tags: str) -> list[list]:
    return [c for c in node if isinstance(c, list) and sexpr.tag_of(c) in tags]


def _xy(node: list, tag: str) -> tuple | None:
    at = sexpr.first(node, tag)
    return tuple(at[1:3]) if at is not None else None


def _layers(node: list) -> tuple[str, ...]:
    spec = sexpr.first(node, "layers") or sexpr.first(node, "layer") or []
    return tuple(str(x) for x in spec[1:])


# --- reading one board ----------------------------------------------------------


@dataclass
class _Footprint:
    uuid: str | None
    ref: str
    layer: Any
    at: tuple | None                    # as written
    pads: Counter                       # (pad number, net name)
    attributes: dict[str, Any]          # compared one by one in ``changed``
    shapes: dict[str, Any]              # compared only when the side is the same

    @property
    def pose(self) -> tuple:
        x, y, rot = (*(self.at or (None, None)), 0)[:3]
        return self.layer, x, y, rot % 360


@dataclass
class _Zone:
    uuid: str | None
    fields: dict[str, Any]
    fills: dict[str, list]

    @property
    def kind(self) -> tuple:
        """What pairs two zones that share no uuid."""
        return tuple(self.fields[k] for k in ("net", "layers", "name", "keepout"))


@dataclass
class _Board:
    footprints: list[_Footprint] = field(default_factory=list)
    segments: Counter = field(default_factory=Counter)
    arcs: Counter = field(default_factory=Counter)
    vias: Counter = field(default_factory=Counter)
    zones: list[_Zone] = field(default_factory=list)
    outline: Counter = field(default_factory=Counter)
    graphics: Counter = field(default_factory=Counter)
    other: dict[str, Counter] = field(default_factory=dict)


def _attr_tokens(fp: list) -> tuple[str, ...]:
    return tuple(sorted(sexpr._sym(t) or str(t)
                        for t in (sexpr.first(fp, "attr") or [])[1:]))


def _read_footprint(fp: list, net_of: Callable[[list], str]) -> _Footprint:
    props = {str(p[1]): str(p[2]) for p in _children(fp, "property") if len(p) >= 3}
    at = sexpr.first(fp, "at")
    rot = float(at[3]) if at is not None and len(at) > 3 else 0.0
    pads, shapes = Counter(), []
    for pad in _children(fp, "pad"):
        number = str(pad[1])
        pads[number, net_of(pad)] += 1
        pad_at = (sexpr.first(pad, "at") or ["at", 0, 0])[1:]
        # A pad's angle in the file includes its footprint's.
        angle = ((float(pad_at[2]) if len(pad_at) > 2 else 0.0) - rot) % 360
        shapes.append((number, tuple(_plain(t) for t in pad[2:4]), tuple(pad_at[:2]),
                       round(angle, 4) % 360, *(_plain(c) for c in _children(
                           pad, "size", "drill", "layers", "roundrect_rratio",
                           "chamfer_ratio", "chamfer", "rect_delta", "options",
                           "primitives"))))
    drawn = [_plain(g) for g in _children(
        fp, "fp_line", "fp_rect", "fp_arc", "fp_circle", "fp_poly", "fp_curve")
        if any(name == "Edge.Cuts" or name.endswith(".Cu") for name in _layers(g))]
    skip = {"Reference", "Value"}
    uuid = sexpr.value_of(fp, "uuid") or sexpr.value_of(fp, "tstamp")
    return _Footprint(
        uuid=str(uuid) if uuid else None,
        ref=props.get("Reference", ""),
        layer=sexpr.value_of(fp, "layer"),
        at=tuple(at[1:]) if at is not None else None,
        pads=pads,
        attributes={"footprint": str(fp[1]) if len(fp) > 1 else "",
                    "value": props.get("Value", ""),
                    "attributes": _attr_tokens(fp),
                    # KiCad adds an empty Datasheet / Description on save.
                    "properties": {k: v for k, v in props.items()
                                   if v and k not in skip}},
        shapes={"pad_shapes": Counter(shapes), "copper_and_edge_drawings": Counter(drawn)},
    )


def _read_zone(zone: list, net_of: Callable[[list], str]) -> _Zone:
    import numpy as np

    points = tuple(tuple(_plain(p) for p in (sexpr.first(poly, "pts") or [])[1:])
                   for poly in _children(zone, "polygon"))
    fills: dict[str, list] = defaultdict(list)
    for poly in _children(zone, "filled_polygon"):
        pts = [p[1:3] for p in (sexpr.first(poly, "pts") or [])[1:]
               if sexpr.tag_of(p) == "xy"]
        if len(pts) >= 3:
            fills[str(sexpr.value_of(poly, "layer"))].append(np.array(pts, dtype=float))
    fill = _plain(sexpr.first(zone, "fill") or [])
    uuid = sexpr.value_of(zone, "uuid") or sexpr.value_of(zone, "tstamp")
    return _Zone(
        uuid=str(uuid) if uuid else None,
        fields={
            "net": net_of(zone),
            "layers": tuple(sorted(_layers(zone))),
            "name": str(sexpr.value_of(zone, "name") or ""),
            "priority": sexpr.value_of(zone, "priority") or 0,
            "outline": {"points": sum(map(len, points)),
                        "sha1": hashlib.sha1(repr(points).encode(),
                                             usedforsecurity=False).hexdigest()[:12]},
            "connect_pads": _plain(sexpr.first(zone, "connect_pads") or [])[1:],
            "min_thickness": sexpr.value_of(zone, "min_thickness"),
            # ``(fill yes …)`` only says the zone was filled (compared below), and
            # island mode 0 is the default KiCad 10 writes out.
            "fill_settings": tuple(t for t in fill[1:] if t not in
                                   ("yes", ("island_removal_mode", 0))),
            "keepout": _plain(sexpr.first(zone, "keepout") or [])[1:],
        },
        fills=dict(fills),
    )


def _read_board(path: Path) -> _Board:
    root = sexpr.load(path)
    id_to_name = _declared_nets(root)

    def net_of(node: list) -> str:
        name = _net_name_of(node, id_to_name)
        raw = sexpr.value_of(node, "net")
        # An id the board declares nowhere still tells two nets apart.
        return f"<id {raw}>" if not name and isinstance(raw, int) and raw else name

    board = _Board()
    board.footprints = [_read_footprint(fp, net_of)
                        for fp in sexpr.find_all(root, "footprint")]
    board.zones = [_read_zone(z, net_of) for z in sexpr.find_all(root, "zone")]
    for tag, into in (("segment", board.segments), ("arc", board.arcs)):
        for item in _children(root, tag):
            # One piece of copper whichever end it was drawn from.
            ends = sorted((_xy(item, "start"), _xy(item, "end")))
            into[_layers(item), ends[0], _xy(item, "mid"), ends[1],
                 sexpr.value_of(item, "width"), net_of(item)] += 1
    for via in _children(root, "via"):
        kind = next((w for w in map(sexpr._sym, via[1:]) if w and w != "locked"), "through")
        board.vias[_xy(via, "at"), sexpr.value_of(via, "size"),
                   sexpr.value_of(via, "drill"), net_of(via), kind, _layers(via)] += 1
    for item in root[1:]:
        tag = sexpr.tag_of(item)
        if tag is None or tag in _COVERED:
            continue
        if tag.startswith("gr_"):
            plain = tuple(("net", net_of(item)) if isinstance(c, tuple) and c[:1] == ("net",)
                          else c for c in _plain(item)
                          if c != ("fill", "no"))      # the default, often left out
            into = board.outline if "Edge.Cuts" in _layers(item) else board.graphics
            into[plain] += 1
        else:
            board.other.setdefault(tag, Counter())[_plain(item)] += 1
    return board


# --- pairing and comparing --------------------------------------------------------


def _pair(a: list, b: list, *keys: Callable[[Any], Hashable | None]) -> tuple[list, list, list]:
    """``(pairs, only in a, only in b)``, tried key by key.

    The first key pairs only items whose key is unique on both sides (a copied
    footprint keeps its uuid); a later one pairs duplicates in file order."""
    pairs = []
    for rank, key in enumerate(keys):
        left, right = defaultdict(list), defaultdict(list)
        for items, into in ((a, left), (b, right)):
            for item in items:
                if (k := key(item)) is not None:
                    into[k].append(item)
        for k, mine in left.items():
            theirs = right.get(k, [])
            if rank == 0 and (len(mine), len(theirs)) != (1, 1):
                continue
            pairs += zip(mine, theirs, strict=False)
        done = {id(x) for pair in pairs for x in pair}
        a = [x for x in a if id(x) not in done]
        b = [x for x in b if id(x) not in done]
    return pairs, a, b


def _section(**lists: list) -> dict:
    """``{<name>_count, …, <name>: rows}`` with each list capped."""
    return {"checked": True, **{f"{k}_count": len(v) for k, v in lists.items()},
            **{k: v[:LIST_CAP] for k, v in lists.items()}}


def _counter_section(a: Counter, b: Counter, row: Callable[[Any], dict]) -> dict:
    def rows(c: Counter) -> list[dict]:
        return [row(k) for k in sorted(c.elements(), key=repr)]
    return _section(added=rows(b - a), removed=rows(a - b))


def _track_row(key: tuple) -> dict:
    layers, start, mid, end, width, net = key
    out = {"layer": layers[0] if layers else None, "start": start, "end": end,
           "width": width, "net": net}
    return out if mid is None else {**out, "mid": mid}


def _via_row(key: tuple) -> dict:
    at, size, drill, net, kind, layers = key
    return {"position": at, "size": size, "drill": drill, "net": net,
            "type": kind, "layers": layers}


def _graphic_row(key: tuple) -> dict:
    """``{kind, layer, <child>: value…}`` of one drawing."""
    out: dict[str, Any] = {"kind": key[0]}
    values = [c for c in key[1:] if not isinstance(c, tuple)]
    if values:
        out["text"] = values[0] if len(values) == 1 else values
    for child in key[1:]:
        if isinstance(child, tuple) and len(child) > 1:
            if child[0] == "pts":
                out["points"] = len(child) - 1
            else:
                out[str(child[0])] = child[1] if len(child) == 2 else child[1:]
    return out


def _field_changes(a: dict[str, Any], b: dict[str, Any]) -> dict[str, dict]:
    return {k: {"before": a[k], "after": b[k]} for k in a if a[k] != b[k]}


def _pad_rows(ref: str, a: Counter, b: Counter) -> Iterable[dict]:
    """One row per pad number whose net changed, and per pad added or removed."""
    for number in sorted({n for n, _ in (a - b) + (b - a)}):
        before = sorted(net for (n, net), k in a.items() if n == number for _ in range(k))
        after = sorted(net for (n, net), k in b.items() if n == number for _ in range(k))
        if len(before) == len(after) == 1:
            yield {"ref": ref, "pad": number, "before": before[0], "after": after[0]}
        else:
            yield {"ref": ref, "pad": number, "before": before, "after": after}


def _shape_change(name: str, a: Counter, b: Counter) -> dict:
    return {"before": f"{sum((a - b).values())} differ of {sum(a.values())}",
            "after": f"{sum((b - a).values())} differ of {sum(b.values())}"}


def _footprint_sections(a: _Board, b: _Board) -> tuple[dict, dict]:
    pairs, removed, added = _pair(a.footprints, b.footprints,
                                  lambda f: f.uuid, lambda f: f.ref)
    moved, renamed, changed, pads = [], [], [], []
    for x, y in sorted(pairs, key=lambda p: (p[1].ref, str(p[1].uuid))):
        if x.ref != y.ref:
            renamed.append({"before": x.ref, "after": y.ref, "uuid": y.uuid})
        if x.pose != y.pose:
            moved.append({"ref": y.ref, "before": {"layer": x.layer, "at": x.at},
                          "after": {"layer": y.layer, "at": y.at}})
        fields = _field_changes(x.attributes, y.attributes)
        if "properties" in fields:
            p, q = x.attributes["properties"], y.attributes["properties"]
            fields["properties"] = {
                k: {"before": p.get(k), "after": q.get(k)}
                for k in sorted(p.keys() | q.keys()) if p.get(k) != q.get(k)}
        if x.layer == y.layer:
            fields |= {k: _shape_change(k, x.shapes[k], y.shapes[k])
                       for k in x.shapes if x.shapes[k] != y.shapes[k]}
        if fields:
            changed.append({"ref": y.ref, "fields": fields})
        pads += _pad_rows(y.ref, x.pads, y.pads)
    fps = {"checked": True,
           "added_count": len(added), "removed_count": len(removed),
           "moved_count": len(moved), "renamed_count": len(renamed),
           "changed_count": len(changed),
           "added": sorted(f.ref for f in added), "removed": sorted(f.ref for f in removed),
           "moved": moved, "renamed": renamed, "changed": changed[:LIST_CAP]}
    return fps, _section(changed=pads)


def _zone_label(z: _Zone) -> dict:
    out = {"id": z.uuid, "net": z.fields["net"], "layers": z.fields["layers"]}
    if z.fields["name"]:
        out["name"] = z.fields["name"]
    if z.fields["keepout"]:
        out["rule_area"] = True
    return out


def _zone_section(a: _Board, b: _Board) -> dict:
    """Settings of the paired zones, then their fills through
    :func:`~silkroute.core.zone_fill_diff.compare_zone_fills`, so that filler
    jitter on an untouched pour is ``jitter`` and not a change."""
    from .zone_fill_diff import compare_zone_fills

    pairs, removed, added = _pair(
        a.zones, b.zones, lambda z: z.uuid,
        lambda z: (z.kind, repr(z.fields["outline"])), lambda z: z.kind)
    changed = [{**_zone_label(y), "fields": fields} for x, y in pairs
               if (fields := _field_changes(x.fields, y.fields))]
    fills = compare_zone_fills(*(
        {str(i): {"net": p[side].fields["net"], "fills": p[side].fills}
         for i, p in enumerate(pairs)} for side in (0, 1)))
    for row in (*fills["jitter"], *fills["changed"]):
        row["zone"] = pairs[int(row["zone"])][1].uuid
    return {**_section(added=[_zone_label(z) for z in added],
                       removed=[_zone_label(z) for z in removed], changed=changed),
            "fill": {"changed_count": len(fills["changed"]),
                     "jitter_count": len(fills["jitter"]),
                     "identical_count": len(fills["identical"]),
                     "changed": fills["changed"][:LIST_CAP],
                     "jitter": fills["jitter"][:LIST_CAP],
                     "tolerance": fills["tolerance"]}}


_CHANGE_COUNTS = ("added_count", "removed_count", "moved_count", "renamed_count",
                  "changed_count")


def diff_board_files(pcb_a: str | Path, pcb_b: str | Path) -> dict:
    """See :func:`silkroute.core.queries.diff_boards`."""
    a, b = _read_board(Path(pcb_a)), _read_board(Path(pcb_b))
    footprints, pads = _footprint_sections(a, b)
    sections = {
        "footprints": footprints,
        "pads": pads,
        "tracks": _counter_section(a.segments, b.segments, _track_row),
        "arcs": _counter_section(a.arcs, b.arcs, _track_row),
        "vias": _counter_section(a.vias, b.vias, _via_row),
        "zones": _zone_section(a, b),
        "outline": _counter_section(a.outline, b.outline, _graphic_row),
        "graphics": _counter_section(a.graphics, b.graphics, _graphic_row),
    }
    other = sorted(t for t in a.other.keys() | b.other.keys()
                   if a.other.get(t) != b.other.get(t))
    differs = [name for name, s in sections.items()
               if any(s.get(k) for k in _CHANGE_COUNTS)
               or s.get("fill", {}).get("changed_count")]
    return {
        "ok": True,
        "a": str(pcb_a),
        "b": str(pcb_b),
        "changed_sections": differs,
        **sections,
        "other_changed": other,
        "not_compared": list(NOT_COMPARED),
    }


__all__ = ["LIST_CAP", "NOT_COMPARED", "diff_board_files"]
