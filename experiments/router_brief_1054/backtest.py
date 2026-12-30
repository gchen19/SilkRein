"""Do the figures of a router brief say something true? The human routing is the check (#1054).

``measure`` strips each board, computes the figures, and only then opens the routed file.
``report`` tests each figure against a naive baseline, on the development half and the
held-out half of the boards (split by the hash of the source file, before anything was fitted).

    cd kicad_mcp
    B=../experiments/router_brief_1054/backtest.py
    .venv/bin/python $B measure --boards ../experiments/router_brief_1054/corpus.json \
        --out rows.jsonl --jobs 8
    .venv/bin/python $B report rows.jsonl
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "kicad_mcp"), str(REPO / "kicad_mcp/scripts")]

from silkrein.core import sexpr
from silkrein.core.analysis.pdn_parse import _net_tables, _parse_pcb
from silkrein.core.escape_plan import BoardUnreadable
from silkrein.layout.authoring.pcb.board_craft_copper import read_copper
from silkrein.layout.authoring.pcb.router_brief import (
    access,
    cuts,
    export_router_brief,
    sets,
    window,
)
from silkrein.layout.authoring.pcb.router_brief.view import read_view
from silkrein.route.autorouter.tools import strip_tracks_and_vias

TOL = 0.002


def half(sha: str) -> str:
    return "dev" if int(sha[:8], 16) % 2 == 0 else "held"


def drop_teardrops(pcb: Path) -> None:
    """A teardrop is a zone at a pad or via where a track arrived, so it shows the tracks."""
    out, block = [], []
    for line in pcb.read_text().splitlines(keepends=True):
        if block or line.startswith(("\t(zone", "  (zone")):
            block.append(line)
            if line.rstrip() in ("\t)", "  )"):
                out += [] if any("(teardrop" in x for x in block) else block
                block = []
        else:
            out.append(line)
    pcb.write_text("".join([*out, *block]))


def stripped_view(pcb: Path, tmp: Path):
    bare = tmp / "bare.kicad_pcb"
    strip_tracks_and_vias(pcb, bare)
    drop_teardrops(bare)
    shutil.copy(pcb.with_suffix(".kicad_pro"), bare.with_suffix(".kicad_pro"))
    raw = _parse_pcb(bare)
    assert not raw["tracks"], "the stripped board still has tracks"
    assert not any(z.teardrop for z in raw["zones"]), "the stripped board still has teardrops"
    assert not raw["vias"], "the stripped board still has vias"
    return read_view(bare)


def human(pcb: Path, v):
    doc = sexpr.load(pcb)
    segs, vias, _ = read_copper(doc, v.placed, *_net_tables(doc))
    return segs, vias


def auc(pos: list[float], neg: list[float]) -> float | None:
    """The chance that a ``pos`` value is above a ``neg`` one; ties count half."""
    if not pos or not neg:
        return None
    p, n = np.array(pos)[:, None], np.array(neg)[None, :]
    return float((p > n).mean() + 0.5 * (p == n).mean())


def ranks(x) -> np.ndarray:
    x = np.asarray(x, float)
    _, inv, cnt = np.unique(x, return_inverse=True, return_counts=True)
    return (np.cumsum(cnt) - (cnt - 1) / 2)[inv]


def spearman(a, b) -> float | None:
    if len(a) < 4 or np.ptp(a) == 0 or np.ptp(b) == 0:
        return None
    return float(np.corrcoef(ranks(a), ranks(b))[0, 1])


def check_rules(v, segs, vias) -> dict:
    """Is the net's class width what the person drew?"""
    total = at = under = floor = 0.0
    low = v.project["rules"]["min_track_width"]
    for s in segs:
        if s.net not in v.signals:
            continue
        w = v.of(s.net)["track_width"]
        total += s.length
        at += s.length * (abs(s.width - w) <= TOL)
        under += s.length * (s.width < w - TOL)
        floor += s.length * (s.width < low - TOL)
    d = [abs(x.size - v.of(x.net)["via_diameter"]) <= TOL for x in vias if x.net in v.nets]
    return {"mm": total, "at_class": at, "under_class": under, "under_minimum": floor,
            "vias": len(d), "vias_at_class": sum(d)}


def check_planes(v, segs) -> dict:
    """Do signals stay off the layers called planes, and use the others?"""
    mm: Counter = Counter()
    for s in segs:
        if s.net in v.signals:
            mm[s.layer] += s.length
    inner = [ly for ly in v.placed.copper_layers if ly not in ("F.Cu", "B.Cu")]
    return {"by_layer": {ly: round(mm[ly], 1) for ly in v.placed.copper_layers},
            "planes": sorted(v.planes), "inner": inner, "reason": v.plane_reason,
            "ground": sorted(ly for ly, nets in v.planes.items() if any(map(is_ground, nets)))}


def is_ground(net: str) -> bool:
    return "GND" in net.upper() or net.upper().endswith("VSS")


def _gets_clear(pad, mine, box) -> bool:
    """Does the person's track on the pad's own layer reach the outside of ``box``?"""
    x0, y0, x1, y1 = pad.rect
    todo = [s for s in mine if any(x0 <= e[0] <= x1 and y0 <= e[1] <= y1 for e in (s.a, s.b))]
    seen = set(map(id, todo))
    while todo:
        s = todo.pop()
        if any(not (box[0] < e[0] < box[2] and box[1] < e[1] < box[3]) for e in (s.a, s.b)):
            return True
        for o in mine:
            if id(o) not in seen and any(math.dist(e, f) < 0.01 for e in (s.a, s.b)
                                         for f in (o.a, o.b)):
                seen.add(id(o))
                todo.append(o)
    return False


def _leaves(pad, segs_by, vias_by, v) -> tuple[bool, float | None]:
    """``(a via of its net is in the pad, the narrowest track that starts in it)``."""
    x0, y0, x1, y1 = pad.rect
    def on(p) -> bool:
        return x0 - TOL <= p[0] <= x1 + TOL and y0 - TOL <= p[1] <= y1 + TOL
    via = any(on(q.at) for q in vias_by.get(pad.net, []))
    widths = [s.width for s in segs_by.get(pad.net, [])
              if s.layer in pad.layers and (on(s.a) or on(s.b))]
    return via, min(widths) if widths else None


def _passes(part, pitch, segs, v) -> int:
    """Foreign tracks the person drew between two neighbouring pads of ``part``."""
    pads = [p for p in part.pads if p.layers and not p.through]
    n = 0
    x0, y0, x1, y1 = part.copper_rect
    near = [s for s in segs if min(s.a[0], s.b[0]) < x1 and max(s.a[0], s.b[0]) > x0
            and min(s.a[1], s.b[1]) < y1 and max(s.a[1], s.b[1]) > y0]
    for i, a in enumerate(pads):
        for b in pads[:i]:
            if a.num == b.num or math.dist(a.at, b.at) > pitch * 1.05:
                continue
            for s in near:
                if s.layer in a.layers and s.net not in (a.net, b.net) and _cross(
                        s.a, s.b, a.at, b.at):
                    n += 1
    return n


def _cross(p, q, a, b) -> bool:
    def side(u, w, x):
        return (w[0] - u[0]) * (x[1] - u[1]) - (w[1] - u[1]) * (x[0] - u[0])
    return side(p, q, a) * side(p, q, b) < 0 and side(a, b, p) * side(a, b, q) < 0


def check_escape(v, segs, vias) -> dict:
    """Per exit kind: pads, vias in the pad, tracks under the class width at the pad."""
    segs_by, vias_by = {}, {}
    for s in segs:
        segs_by.setdefault(s.net, []).append(s)
    for x in vias:
        vias_by.setdefault(x.net, []).append(x)
    kinds: dict[str, Counter] = {}
    neck: Counter = Counter()           # the one-line rule: a pad slimmer than its track
    closed = {"parts": 0, "gaps_used": 0}
    opened = {"parts": 0, "gaps_used": 0}
    for part, pitch, _ in access.dense_parts(v):
        exits = access.pad_exits(v, part, pitch)
        rects = [p.rect for p in part.pads if p.layers]
        box = (*(min(q[k] for q in rects) - window.MARGIN_MM for k in (0, 1)),
               *(max(q[k] for q in rects) + window.MARGIN_MM for k in (2, 3)))
        for pad, way in exits:
            via, width = _leaves(pad, segs_by, vias_by, v)
            c = kinds.setdefault(way, Counter())
            c["pads"] += 1
            c["via_in_pad"] += via
            c["has_track"] += width is not None
            c["got_clear"] += _gets_clear(pad, [s for s in segs_by.get(pad.net, [])
                                                if s.layer in pad.layers], box)
            necked = width is not None and width < v.of(pad.net)["track_width"] - TOL
            c["necked"] += necked
            if width is not None:
                slim = min(pad.local_size) < v.of(pad.net)["track_width"] - TOL
                neck[f"{'necked' if necked else 'full'}, pad {'slim' if slim else 'wide'}"] += 1
        net = Counter((v.of(p.net)["track_width"], v.of(p.net)["clearance"])
                      for p in part.pads if p.net in v.nets).most_common(1)[0][0]
        fit = access.tracks_that_fit(access._between(v, part, pitch) - 2 * net[1], *net)
        into = opened if fit >= 1 else closed
        into["parts"] += 1
        into["gaps_used"] += _passes(part, pitch, segs, v)
    return {"kinds": {k: dict(c) for k, c in kinds.items()}, "no_track_fits": closed,
            "a_track_fits": opened, "one_line_rule": dict(neck)}


def _human_map(v, segs, xs, ys) -> np.ndarray:
    out = np.zeros((len(ys) - 1, len(xs) - 1))
    for s in segs:
        if s.net not in v.signals or s.layer not in v.signal_layers:
            continue
        n = max(1, int(s.length / 0.25))
        t = (np.arange(n) + 0.5) / n
        i = np.clip(np.searchsorted(ys, s.a[1] + t * (s.b[1] - s.a[1])) - 1, 0, len(ys) - 2)
        j = np.clip(np.searchsorted(xs, s.a[0] + t * (s.b[0] - s.a[0])) - 1, 0, len(xs) - 2)
        np.add.at(out, (i, j), s.length / n)
    return out


def check_congestion(v, segs) -> dict:
    """Where the person's tracks are, against the map, pad copper, and the cuts."""
    xs, ys = cuts.cell_axes(v)
    real = _human_map(v, segs, xs, ys).ravel()
    demand, pads = (f(v, xs, ys).ravel() for f in (cuts.demand_map, cuts.pad_map))
    count = np.zeros((len(ys) - 1, len(xs) - 1))
    for ps in v.signals.values():
        for p in ps:
            count[cuts._where(ys, p.at[1]), cuts._where(xs, p.at[0])] += 1
    rows = []
    for c in cuts.cuts(v):
        axis, at = "xy".index(c["line"][0]), float(c["line"][2:])
        every = [s for s in segs if s.net in v.signals
                 and min(s.a[axis], s.b[axis]) <= at <= max(s.a[axis], s.b[axis])]
        over = [s for s in every if s.layer in v.signal_layers
                and (s.a[axis] < at) != (s.b[axis] < at)]
        rows.append((len({s.net for s in every}), len(over), c["nets_that_must_cross"],
                     c["tree_connections_across"], c["tracks_that_fit"]))
    q = np.array(rows, float)
    hot = lambda x: float(real[np.argsort(-x, kind="stable")[:max(1, len(x) // 5)]].sum()
                          / max(real.sum(), 1e-9))
    return {"map": spearman(demand, real), "map_pad_copper": spearman(pads, real),
            "map_pad_count": spearman(count.ravel(), real),
            "top_fifth": hot(demand), "top_fifth_pad_count": hot(count.ravel()),
            "top_fifth_best": hot(real), "cut_nets": spearman(q[:, 3], q[:, 1]),
            "cut_bound_broken": int((q[:, 0] < q[:, 2]).sum()),
            "cut_capacity_broken": int((q[:, 1] > q[:, 4]).sum()), "cuts": len(q),
            "human_fill_max": float((q[:, 1] / np.maximum(q[:, 4], 1)).max())}


def check_order(v, vias) -> dict:
    """Are the nets whose trees are crossed the ones the person gave a via?"""
    total, per = sets.tree_crossings(v)
    length = {n: sum(e[2] for e in t) for n, t in v.trees.items()}
    two = {n for n, p in v.signals.items() if not any(x.through for x in p)}
    has = {x.net for x in vias}
    a, b = [n for n in two if n in has], [n for n in two if n not in has]
    return {"crossings": total, "surface_nets": len(two), "with_via": len(a),
            "auc_crossed": auc([per[n] for n in a], [per[n] for n in b]),
            "auc_length": auc([length[n] for n in a], [length[n] for n in b])}


def _beside(sa, sb, reach: float) -> float:
    """Share of the length of ``sa`` with copper of ``sb`` on its layer within ``reach``."""
    total = near = 0.0
    for s in sa:
        n = max(1, int(s.length / 0.5))
        t = (np.arange(n) + 0.5) / n
        p = np.stack([s.a[0] + t * (s.b[0] - s.a[0]), s.a[1] + t * (s.b[1] - s.a[1])], 1)
        best = np.full(n, 1e9)
        for o in sb:
            if o.layer != s.layer:
                continue
            u, w = np.array(o.a), np.array(o.b) - np.array(o.a)
            k = np.clip(((p - u) @ w) / max(w @ w, 1e-12), 0, 1)
            best = np.minimum(best, np.hypot(*(p - u - k[:, None] * w).T) - o.width / 2)
        total += s.length
        near += s.length * float((best <= reach + s.width / 2).mean())
    return near / total if total else 0.0


def check_pairs(v, segs) -> dict:
    """Are nets named as a pair drawn side by side, more than other nets of the same parts?"""
    by: dict[str, list] = {}
    for s in segs:
        by.setdefault(s.net, []).append(s)
    refs = {n: {p.ref for p in ps} for n, ps in v.signals.items()}
    paired = {n for pair in v.pairs for n in pair}
    out, control, shared = [], [], []
    for a, b in v.pairs:
        if a not in by or b not in by or a not in refs:
            continue
        reach = 2.5 * v.of(a)["clearance"]
        out.append(_beside(by[a], by[b], reach))
        shared.append(len(refs[a] & refs.get(b, set())))
        others = [n for n in sorted(refs) if n not in paired and n in by
                  and len(refs[n] & refs[a]) >= 2]
        control += [_beside(by[a], by[n], reach) for n in others[:4]]
    return {"pairs": [round(x, 3) for x in out], "control": [round(x, 3) for x in control],
            "shared": shared}


def measure(job: tuple[str, str]) -> dict:
    board, sha = job
    pcb, t0 = Path(board), time.time()
    outside = pcb.parent.parent.name == "outside"
    row: dict = {"board": pcb.parent.name, "half": "outside" if outside else half(sha)}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            v = stripped_view(pcb, Path(tmp))
            nets, full = sets.nets_set(v, 0), cuts.congestion_set(v, 1)
            row |= {k: nets[k] for k in ("parts", "pads", "area_mm2", "signal_nets", "tree_mm",
                                         "connections", "signal_connections")}
            row |= {"layers": len(v.placed.copper_layers), "signal_layers": len(v.signal_layers),
                    "board_fill": full["board_fill"], "cut_fill": full["fullest_cuts"][0]["fill"],
                    "to_pours": sets.planes_set(v)["vias_or_tracks_to_pours"]}
            row["mask_wide"] = sets.rules_set(v)["mask"]["pads_that_need_more_than_clearance"]
            t1 = time.time()
            assert export_router_brief(v.pcb, out_dir=tmp)["ok"]
            row["export_s"] = round(time.time() - t1, 2)
            segs, vias = human(pcb, v)
        row["human"] = {
            "signal_mm": sum(s.length for s in segs if s.net in v.signals),
            "signal_vias": sum(x.net in v.signals for x in vias),
            "pour_vias": sum(x.net in v.poured for x in vias),
            "pour_mm": sum(s.length for s in segs if s.net in v.poured)}
        row |= {"rules": check_rules(v, segs, vias), "planes": check_planes(v, segs),
                "escape": check_escape(v, segs, vias), "congestion": check_congestion(v, segs),
                "order": check_order(v, vias), "pairs": check_pairs(v, segs)}
    except (BoardUnreadable, ArithmeticError, AssertionError, LookupError, TypeError,
            ValueError) as exc:
        row["error"] = f"{type(exc).__name__}: {exc}"[:200]
    row["s"] = round(time.time() - t0, 1)
    return row


def board_files(manifest: Path) -> list[tuple[str, str]]:
    """``(file in the cache, hash of the source)`` of each board, the largest first."""
    import router_bench_corpus as corpus
    root = corpus.cache_root()
    jobs = [(str(root / ("kicad10-4l" if "pcbench" in b else "outside")
                 / b.get("pcbench", b.get("id")) / "board.kicad_pcb"), b["sha256"])
            for b in json.loads(manifest.read_text())["boards"]]
    return sorted(jobs, key=lambda j: -Path(j[0]).stat().st_size)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    me = sub.add_parser("measure")
    me.add_argument("--boards", type=Path, required=True)
    me.add_argument("--out", type=Path, required=True)
    me.add_argument("--jobs", type=int, default=8)
    me.add_argument("--half", choices=("dev", "held", "all"), default="all")
    sub.add_parser("report").add_argument("rows", type=Path)
    a = ap.parse_args()
    if a.cmd == "report":
        import backtest_report
        return backtest_report.report([json.loads(x) for x in a.rows.read_text().splitlines()])
    jobs = [j for j in board_files(a.boards) if a.half in ("all", half(j[1]))]
    with ProcessPoolExecutor(a.jobs) as ex, a.out.open("w") as f:
        for row in ex.map(measure, jobs):
            f.write(json.dumps(row) + "\n")
            f.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
