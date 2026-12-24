"""What a drawn sheet does with its parts and nets, measured from the file (#719 item 5b, 5c).

    RULE_TREE=<#366 checkout> python human_groups.py DIR [--sheet human.kicad_sch] > data/x.jsonl

For each ``DIR/<id>/`` with ``spec.json`` and the sheet:

* **visual groups**: parts clustered by single linkage on the blank gap between their bodies,
  at several gaps (5.08, 10.16, 20.32 mm; 20.32 is the headline: bodies exclude pins, so
  two parts wired pin to pin already stand 5 to 15 mm apart). Also the drawn rectangles
  (``rectangle``, closed 4-side ``polyline``) and free texts, and the parts inside each rectangle.
* **wire islands**: parts joined by drawn wire that carries no power symbol (a rail drawn as a
  wire to a ground symbol does not join two islands); the groups a reader follows by wire.
* **how each net is joined**: a spec net of two or more pins is ``wired`` when one drawn wire
  piece holds all its pins, else ``power`` when a power symbol names it, else ``label`` when a
  label does, else ``open`` (not joined on the sheet as read). Also ``mixed_wire``: pins in more
  than one piece, at least one piece wiring two or more pins. Span: the largest distance between
  two of its pins, in mm. ``between_groups``: its pins lie in more than one visual group.
* **partition around each chip** (5c, spec only, no geometry): every part with three or more
  joined pins is a seed; a two-pin part joins the seed that shares most of its signal nets
  (supply and ground nets count only when the part has no signal net with a seed; ties go to
  the seed with fewer pins on that net, then the name). Parts with no seed on any net stand
  alone. Agreement with the visual groups (20.32 mm) and with the wire islands: pair precision and recall (two parts in
  one block / in one group), the adjusted Rand index, and the share of blocks lying wholly
  inside one group.
"""
from __future__ import annotations

import argparse
import collections
import itertools
import json
import math
from pathlib import Path

import _env

_env.setup()
from silkrein.core import sexpr
from silkrein.core.sexpr import tag_of
from silkrein.schematic.authoring.sch import composition_sheet as CS

GAPS = (5.08, 10.16, 20.32)
HEAD = 20.32


def _clusters(boxes: dict[str, tuple], gap: float) -> list[set[str]]:
    refs = sorted(boxes)
    parent = {r: r for r in refs}

    def find(r):
        while parent[r] != r:
            parent[r] = parent[parent[r]]
            r = parent[r]
        return r
    for a, b in itertools.combinations(refs, 2):
        if CS.gap(boxes[a], boxes[b]) <= gap:
            parent[find(a)] = find(b)
    out = collections.defaultdict(set)
    for r in refs:
        out[find(r)].add(r)
    return sorted(out.values(), key=lambda s: (-len(s), min(s)))


def _xy(node, tag):
    n = sexpr.first(node, tag)
    return (float(n[1]), float(n[2])) if n else None


def _frames_and_texts(tree) -> tuple[list[tuple], int]:
    frames, texts = [], 0
    for node in tree[1:] if tag_of(tree) == "kicad_sch" else tree:
        t = tag_of(node)
        if t == "rectangle":
            a, b = _xy(node, "start"), _xy(node, "end")
            if a and b:
                frames.append((min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])))
        elif t == "polyline":
            pts = sexpr.first(node, "pts")
            xy = [(float(p[1]), float(p[2])) for p in (pts or [])[1:] if tag_of(p) == "xy"]
            if len(xy) == 5 and xy[0] == xy[-1] and len({x for x, _ in xy}) == 2 \
                    and len({y for _, y in xy}) == 2:
                xs, ys = [x for x, _ in xy], [y for _, y in xy]
                frames.append((min(xs), min(ys), max(xs), max(ys)))
        elif t in ("text", "text_box"):
            texts += 1
    return [f for f in frames if (f[2] - f[0]) > 10 and (f[3] - f[1]) > 10], texts


def _inside(box, frame, slack=1.0) -> bool:
    return (box[0] >= frame[0] - slack and box[1] >= frame[1] - slack
            and box[2] <= frame[2] + slack and box[3] <= frame[3] + slack)


def partition(spec: dict) -> list[set[str]]:
    """Blocks around each chip, from the spec alone (see the module text)."""
    pins = collections.defaultdict(set)
    nets = {}
    for n in spec["nets"]:
        nodes = [(str(r), str(p)) for r, p in n["nodes"]]
        if len(nodes) > 1:
            nets[n["name"]] = nodes
            for r, p in nodes:
                pins[r].add(p)
    refs = sorted({str(p["ref"]) for p in spec["parts"]})
    seeds = {r for r in refs if len(pins[r]) >= 3}
    rail = {name for name, nodes in nets.items() if CS.is_ground_name(name)
            or len({r for r, _ in nodes}) >= max(4, len(refs) // 3)}
    block = {s: {s} for s in seeds}
    alone = []
    for r in refs:
        if r in seeds:
            continue
        mine = [name for name, nodes in nets.items() if any(x == r for x, _ in nodes)]
        best = None
        for pool in ([m for m in mine if m not in rail], mine):
            score = collections.Counter()
            size = {}
            for m in pool:
                for s in {x for x, _ in nets[m]} & seeds:
                    score[s] += 1
                    size[s] = min(size.get(s, 99), sum(1 for x, _ in nets[m] if x == s))
            if score:
                best = min(score, key=lambda s: (-score[s], size[s], s))
                break
        if best:
            block[best].add(r)
        else:
            alone.append({r})
    return sorted([*block.values(), *alone], key=lambda s: (-len(s), min(s)))


def _pairs(groups) -> set[frozenset]:
    return {frozenset(p) for g in groups for p in itertools.combinations(sorted(g), 2)}


def _ari(a: list[set], b: list[set], refs: list[str]) -> float | None:
    la = {r: i for i, g in enumerate(a) for r in g}
    lb = {r: i for i, g in enumerate(b) for r in g}
    refs = [r for r in refs if r in la and r in lb]
    n = len(refs)
    if n < 2:
        return None
    table = collections.Counter((la[r], lb[r]) for r in refs)
    ca, cb = collections.Counter(la[r] for r in refs), collections.Counter(lb[r] for r in refs)
    c2 = lambda k: k * (k - 1) / 2
    idx = sum(c2(v) for v in table.values())
    sa, sb = sum(c2(v) for v in ca.values()), sum(c2(v) for v in cb.values())
    exp = sa * sb / c2(n)
    top = (sa + sb) / 2
    return None if top == exp else round((idx - exp) / (top - exp), 3)


def measure(folder: Path, sheet_name: str) -> dict:
    spec = json.loads((folder / "spec.json").read_text())
    tree = CS.load_tree(folder / sheet_name)
    sh = CS.build_sheet(tree)
    boxes = {}
    for ref, part in sh.parts.items():
        if part.bodies and not ref.startswith("#"):
            boxes[ref] = part.bbox
    out = {"id": folder.name, "parts": len({str(p["ref"]) for p in spec["parts"]}),
           "parts_on_sheet": len(boxes)}
    groups = {g: _clusters(boxes, g) for g in GAPS}
    out["groups"] = {str(g): sorted(len(s) for s in v) for g, v in groups.items()}
    frames, texts = _frames_and_texts(tree)
    out["frames"] = len(frames)
    out["texts"] = texts
    out["framed_parts"] = sorted(len([r for r, b in boxes.items() if _inside(b, f)]) for f in frames)
    head = groups[HEAD]
    group_of = {r: i for i, g in enumerate(head) for r in g}
    # nets
    pin_at = {}
    for ref, part in sh.parts.items():
        for p in part.pins:
            pin_at[(ref, p.number)] = p
    nets = []
    for n in spec["nets"]:
        nodes = [(str(r), str(p)) for r, p in n["nodes"]]
        if len(nodes) < 2:
            continue
        found = [pin_at[q] for q in nodes if q in pin_at]
        if len(found) < 2:
            nets.append({"net": n["name"], "pins": len(nodes), "how": "unread"})
            continue
        comps = collections.Counter(p.comp for p in found)
        net_ix = {sh.comp_net.get(p.comp) for p in found}
        named = [sh.nets[i] for i in net_ix if i is not None]
        glyph = any(x.glyph_names for x in named)
        label = any(x.label_names for x in named)
        if len(comps) == 1:
            how = "wired"
        elif glyph:
            how = "power"
        elif label:
            how = "label"
        else:
            how = "open"
        span = max(math.dist(a.xy, b.xy) for a, b in itertools.combinations(found, 2))
        refs = {p.ref for p in found}
        nets.append({"net": n["name"], "pins": len(nodes), "how": how,
                     "mixed_wire": len(comps) > 1 and max(comps.values()) > 1,
                     "pieces": len(comps), "span_mm": round(span, 1),
                     "ground": CS.is_ground_name(n["name"]),
                     "between_groups": len({group_of.get(r) for r in refs if r in group_of}) > 1})
    out["nets"] = nets
    # wire islands: parts that share a wire piece with no power symbol on it
    powered = {c for _g, c in sh.glyphs}
    parent = {r: r for r in boxes}

    def find(r):
        while parent[r] != r:
            r = parent[r]
        return r
    by_comp = collections.defaultdict(set)
    for ref in boxes:
        for p in sh.parts[ref].pins:
            if p.comp >= 0 and p.comp not in powered:
                by_comp[p.comp].add(ref)
    for refs_on in by_comp.values():
        first, *rest = sorted(refs_on)
        for r in rest:
            parent[find(r)] = find(first)
    isl = collections.defaultdict(set)
    for r in boxes:
        isl[find(r)].add(r)
    islands = list(isl.values())
    # partition around each chip vs the visual groups
    blocks = partition(spec)
    refs = sorted(boxes)
    hp, bp = _pairs(head), _pairs(blocks)
    hp = {p for p in hp if p <= set(refs)}
    bp = {p for p in bp if p <= set(refs)}
    out["blocks"] = sorted(len(b) for b in blocks)
    out["islands"] = sorted(len(g) for g in islands)
    ip = {p for p in _pairs(islands) if p <= set(refs)}
    island_of = {r: i for i, g in enumerate(islands) for r in g}
    out["agreement_islands"] = {
        "pair_precision": round(len(ip & bp) / len(bp), 3) if bp else None,
        "pair_recall": round(len(ip & bp) / len(ip), 3) if ip else None,
        "ari": _ari(blocks, islands, refs),
        "blocks_in_one_island": [sum(1 for b in blocks if len(b) > 1
                                     and len({island_of.get(r) for r in b if r in island_of}) == 1),
                                 sum(1 for b in blocks if len(b) > 1)],
    }
    out["agreement"] = {
        "pair_precision": round(len(hp & bp) / len(bp), 3) if bp else None,
        "pair_recall": round(len(hp & bp) / len(hp), 3) if hp else None,
        "ari": _ari(blocks, head, refs),
        "blocks_in_one_group": [sum(1 for b in blocks if len(b) > 1
                                    and len({group_of.get(r) for r in b if r in group_of}) == 1),
                                sum(1 for b in blocks if len(b) > 1)],
    }
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("circuits", type=Path)
    p.add_argument("--sheet", default="human.kicad_sch")
    p.add_argument("--only", nargs="+")
    a = p.parse_args()
    for f in sorted(q.parent for q in a.circuits.glob(f"*/{a.sheet}")):
        if f.name.startswith("test") or (a.only and f.name not in a.only):
            continue
        if not (f / "spec.json").is_file():
            continue
        try:
            print(json.dumps(measure(f, a.sheet)), flush=True)
        except Exception as e:  # noqa: BLE001
            print(json.dumps({"id": f.name, "error": f"{type(e).__name__}: {e}"[:300]}), flush=True)


if __name__ == "__main__":
    main()
