"""Does ``keep`` say what KiCad says? (#1054, trial)

    check_keep.py <board name> ...        boards of trial/boards.json or causes/chosen.json

A short track of another net is laid beside each pad and hole that has room, once a hair further
off than ``keep`` and once a hair nearer. KiCad must find nothing at the first and something at
the second. Prints one line for each board.
"""
from __future__ import annotations

import json
import math
import re
import shutil
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "pilot")]

import backtest as bt
import grade
import router_bench_corpus as corpus
from shapely import STRtree
from shapely.geometry import LineString, Point, Polygon, box
from silkrein.layout.authoring.pcb.router_brief.problem import problem

HAIR, WIDE, MOST = 0.004, 0.1, 250
KINDS = {"clearance", "hole_clearance", "solder_mask_bridge", "copper_edge_clearance",
         "shorting_items", "tracks_crossing"}


def shape(q: dict):
    """The copper of a pad, or a bare hole, as the file describes it."""
    c = q["copper"]
    if q["layers"] and "polygons" in c:
        return Polygon(max(c["polygons"], key=len)).buffer(0)
    w, h = c["size"] if q["layers"] else q["drill"]
    r = min(w, h) / 2 if not q["layers"] or c["shape"] in ("circle", "oval") else c["corner_radius"]
    x, y = c["centre"] if q["layers"] else q["at"]
    r = min(r, w / 2, h / 2)
    line = box(-w / 2 + r, -h / 2 + r, w / 2 - r, h / 2 - r) if min(w, h) > 2 * r + 1e-9 else (
        LineString([(-w / 2 + r, 0), (w / 2 - r, 0)]) if w >= h else
        LineString([(0, -h / 2 + r), (0, h / 2 - r)])) if w != h else Point(0, 0)
    t = -math.radians(c["angle"])
    turned = __import__("shapely.affinity", fromlist=["a"]).affine_transform(
        line, [math.cos(t), -math.sin(t), math.sin(t), math.cos(t), x, y])
    return turned.buffer(r, quad_segs=32) if r else turned


def probes(p: dict, by: float) -> list[tuple]:
    """Tracks ``keep + by`` from as many pads as have room, far from all else."""
    shapes = [shape(q) for q in p["pads"]]
    tree = STRtree(shapes)
    edge = Polygon(p["outline"]).exterior
    outer = p["layers"][0]["name"], p["layers"][-1]["name"]
    drawn = [LineString(g["outline"]) if len(g["outline"]) > 1 else Point(g["outline"][0])
             for g in p["existing"]["graphics"]]
    out, laid = [], []
    for k, (q, s) in enumerate(zip(p["pads"], shapes, strict=True)):
        layer = next((ly for ly in outer if not q["layers"] or ly in q["layers"]), None)
        net = next(i for i in range(len(p["nets"])) if i != q["net"])
        if layer is None or len(out) >= MOST:
            continue
        keep = q["keep"] if "clearance" in q else max(q["keep"], p["nets"][net]["keep"])
        for turn in range(16):
            t = math.pi * turn / 8 + 0.01
            mid = s.centroid
            far = LineString([mid, (mid.x + 50 * math.cos(t), mid.y + 50 * math.sin(t))])
            need = keep + by + WIDE / 2
            ring = far.intersection(s.buffer(need, quad_segs=64).exterior)
            if ring.geom_type != "Point":
                continue
            dot = Point(ring.x, ring.y)
            room = 1.0 + need
            if any(j != k for j in tree.query(dot.buffer(room))) or edge.distance(dot) < 1.5 \
                    or any(d.distance(dot) < 2 for d in (*laid, *drawn)):
                continue
            laid.append(dot)
            out.append((k, net, layer, ring.x, ring.y))
            break
    return out


def one(name: str) -> str:
    rows = [b for f in (HERE / "boards.json", HERE.parent / "causes/chosen.json") if f.exists()
            for b in json.loads(f.read_text())["boards"]]
    b = next(b for b in rows if name in (b["name"], b["board"]))
    source = corpus.cache_root() / b["list"] / b["board"] / "board.kicad_pcb"
    said = []
    with tempfile.TemporaryDirectory() as tmp:
        v = bt.stripped_view(source, Path(tmp))
        p = problem(v)
        text = re.sub(r"\n\t\(zone\n.*?\n\t\)", "", v.pcb.read_text(), flags=re.DOTALL)
        for by in (HAIR, -HAIR):
            got = probes(p, by)
            pcb = Path(tmp) / "probe.kicad_pcb"
            nets = [n["name"] for n in p["nets"]]
            pcb.write_text(text.rstrip()[:-1] + "".join(
                f'\t(segment (start {x:.5f} {y:.5f}) (end {x + 1e-4:.5f} {y:.5f}) (width {WIDE}) '
                f'(layer "{ly}") (net {json.dumps(nets[n], ensure_ascii=False)}))\n'
                for _, n, ly, x, y in got) + ")\n")
            pro = json.loads(v.pcb.with_suffix(".kicad_pro").read_text())
            pro["board"]["design_settings"]["rules"]["min_track_width"] = 0.0
            pcb.with_suffix(".kicad_pro").write_text(json.dumps(pro))
            if (dru := source.with_suffix(".kicad_dru")).exists() and "--dru" in sys.argv:
                shutil.copy(dru, pcb.with_suffix(".kicad_dru"))
            hit = set()
            for e in grade.drc(pcb)["violations"]:
                if e["type"] in KINDS and e["severity"] == "error":
                    for it in e["items"]:
                        if it["description"].startswith("Track"):
                            hit |= {k for k, _, _, x, y in got
                                    if math.dist((x, y), (it["pos"]["x"], it["pos"]["y"])) < 0.01}
            said.append((len(got), hit, p))
    far, near = said
    wrong = [f'{p["pads"][k]["ref"]}.{p["pads"][k]["pad"]}' for k in list(far[1])[:6]]
    kind = [f'{p["pads"][k]["ref"]}.{p["pads"][k]["pad"]}' for k in
            [k for k, *_ in probes(p, -HAIR) if k not in near[1]][:6]]
    return (f"{name:10} further off: {len(far[1])} errors of {far[0]} {wrong} | "
            f"nearer: {len(near[1])} errors of {near[0]}, none at {kind}")


if __name__ == "__main__":
    names = [a for a in sys.argv[1:] if a != "--dru"]
    with ProcessPoolExecutor(4) as pool:
        for line in pool.map(one, names):
            print(line, flush=True)
