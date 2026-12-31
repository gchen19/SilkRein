"""Run the eight routers of the pilot on other boards, and again with one fact changed (#1054).

    run.py lay <work> <chosen.json>                      the boards, stripped and graded bare
    run.py go  <work> <rows.jsonl> --form given [--jobs 8] [--only rows.json]

``work/routers/<w1..w8>`` holds the agents' folders as the pilot left them, ``work/key.json`` who
had which sets. No router is changed: a form changes only what the files tell it.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from shapely.geometry import LineString, Point, Polygon

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "pilot"),
                str(HERE.parents[2] / "kicad_mcp/scripts")]

SECONDS = 120


def _asked(p: dict, q: dict) -> float:
    """The clearance a pad has without its mask: its own, else its net's, else the Default's."""
    if own := q.get("clearance"):
        return own
    if q["net"] >= 0:
        return p["nets"][q["net"]]["clearance"]
    return next((n["clearance"] for n in p["nets"] if n["class"] == "Default"), 0.0)


def given(p: dict, raw: dict) -> dict:
    """The files as the agents had them: the rule is somewhere in them, not at the object."""
    p = copy.deepcopy(p)
    layers = [x["name"] for x in p["layers"]]
    for q in p["pads"]:
        q.pop("mask_margin", None), q.pop("pour", None), q.pop("copper_on", None)
        if not q["layers"]:
            q["layers"] = layers
            q.pop("clearance", None)
    for n in p["nets"]:
        n["via_diameter"] = raw["via_diameter"][n["name"]]
    for z in p["zones"]:
        for k in ("min_thickness", "thermal_gap", "spoke_width", "holes"):
            z.pop(k, None)
    for k in p["keepouts"]:
        k.pop("holes", None)
    for k in ("fields", "edge_lines", "outline_is_closed", "custom_rules_not_in_this_file"):
        p.pop(k, None)
    p["existing"].pop("graphics", None)
    name = [[q["ref"], q["pad"]] for q in p["pads"]]
    p["connections"] = [[n, name[i], name[j], mm] for n, i, j, mm in p["connections"]]
    return p


def mask(p: dict, full: dict) -> None:
    """Each pad's clearance is at least its own mask margin."""
    for q, f in zip(p["pads"], full["pads"], strict=True):
        if f.get("mask_margin", 0) > _asked(p, q):
            q["clearance"] = f["mask_margin"]


def ring(p: dict, full: dict) -> None:
    """The via of each net is as wide as the board's minimum ring makes it."""
    for n, f in zip(p["nets"], full["nets"], strict=True):
        n["via_diameter"] = f["via_diameter"]


def hole(p: dict, full: dict) -> None:
    """Pads with a hole ask for what its wall asks for, and vias get a land that covers it."""
    need = full["minima"]["min_hole_clearance"]
    for q, f in zip(p["pads"], full["pads"], strict=True):
        if not f.get("drill"):
            continue
        if not f["layers"]:
            q["clearance"] = max(need, f.get("clearance") or 0.0)
        else:
            land = (min(f["copper"]["size"]) - min(f["drill"])) / 2
            if (wall := round(need - land, 4)) > _asked(p, q):
                q["clearance"] = wall
    for n in p["nets"]:
        n["via_diameter"] = max(n["via_diameter"],
                                round(n["via_drill"] + 2 * (need - n["clearance"]), 4))


# --- found while reading the failures, after the first run ---

def exact(p: dict, full: dict) -> None:
    """The board's minima rounded up, not to the nearest: 0.19812 became 0.1981."""
    for k, x in full["project_minima"].items():
        if k in p["minima"]:
            p["minima"][k] = max(p["minima"][k], math.ceil(x * 1e4 - 1e-6) / 1e4)


def floor(p: dict, full: dict) -> None:
    """A least track width of 0 says nothing: the narrowest class of the board instead."""
    if p["minima"]["min_track_width"] == 0:
        p["minima"]["min_track_width"] = min(n["track_width"] for n in p["nets"])


def drawn(p: dict, full: dict) -> None:
    """Copper that is drawn, as logos and texts are, is in the file: here as pads."""
    for g in full["existing"]["graphics"]:
        q = Polygon(g["outline"]) if g["solid"] and len(g["outline"]) > 2 else LineString(
            g["outline"]) if len(g["outline"]) > 1 else Point(g["outline"][0])
        q = q.buffer(max(g["width"] / 2, 1e-3), quad_segs=4)
        for part in getattr(q, "geoms", [q]):
            x0, y0, x1, y1 = part.bounds
            mid = [round((x0 + x1) / 2, 4), round((y0 + y1) / 2, 4)]
            p["pads"].append({"ref": "", "pad": "", "net": g["net"], "at": mid, "copper": {
                "shape": "custom", "centre": mid, "size": [round(x1 - x0, 4), round(y1 - y0, 4)],
                "angle": 0.0, "corner_radius": 0.0, "polygons": [
                    [[round(x, 4), round(y, 4)] for x, y in part.exterior.coords[:-1]]]},
                "layers": g["layers"]})


#: what the custom rules of the boards say of all tracks and vias, read by hand
CUSTOM = {"f3-backplane": {"min_track_width": 0.127, "min_hole_clearance": 0.33,
                           "min_copper_edge_clearance": 0.3}}


def custom(p: dict, full: dict) -> None:
    """The numbers of the custom rules are among the minima."""
    for k, x in CUSTOM.get(full["source"], {}).items():
        p["minima"][k] = max(p["minima"][k], x)


def edge(p: dict, full: dict) -> None:
    """A slot is an edge, and the chords of a round edge lie a little off it."""
    m = p["minima"]["min_copper_edge_clearance"]
    p["minima"]["min_copper_edge_clearance"] = round(m + 0.01, 4)
    for q, f in zip(p["pads"], full["pads"], strict=False):
        if not f["layers"] and f["drill"][0] != f["drill"][1]:
            q["clearance"] = max(m, q.get("clearance") or 0.0)


def fill(p: dict, full: dict) -> None:
    """How each pour fills is with the pour."""
    for z, f in zip(p["zones"], full["zones"], strict=True):
        z |= {k: f[k] for k in ("min_thickness", "thermal_gap", "spoke_width")}


#: what each form changes in the files as given
FORMS = {"given": (), "mask": (mask,), "ring": (ring,), "hole": (hole,),
         "all": (mask, ring, hole),
         "exact": (exact,), "floor": (floor,), "drawn": (drawn,), "custom": (custom,),
         "edge": (edge,), "fill": (fill,),
         "every": (custom, exact, floor, mask, ring, hole, edge, fill, drawn)}
#: the same files under another name: a second run, and one with more time (--seconds)
FORMS |= {"repeat": FORMS["given"], "more": FORMS["every"]}


def lay(job: tuple[str, str, str]) -> str:
    """The board without its tracks, in the forms the pilot used, and KiCad's count of it."""
    import backtest as bt
    import final
    import grade
    import kit
    from router_bench import census
    from silkrein.route.explain_errors import class_values, classes_of
    name, source, work = job[0], Path(job[1]), Path(job[2])
    folder = work / "boards" / name
    if (folder / "strict.json").exists():
        return name
    folder.mkdir(parents=True, exist_ok=True)
    v = bt.stripped_view(source, folder)
    for ext in ("kicad_pcb", "kicad_pro"):
        shutil.move(folder / f"bare.{ext}", folder / f"board.{ext}")
    if (rules := source.with_suffix(".kicad_dru")).exists():
        shutil.copy(rules, folder / "board.kicad_dru")
    v.pcb = folder / "board.kicad_pcb"
    low = v.project["rules"]
    def via(net: str) -> float:
        c = class_values(classes_of(net, v.rules), v.rules)
        return max(c["via_diameter"], low["min_via_diameter"])
    raw = {"via_diameter": {n: round(via(n), 4) for n in v.nets}, "pairs": v.pairs}
    (folder / "raw.json").write_text(json.dumps(raw))
    (folder / "full.json").write_text(json.dumps(kit.geometry(v)))
    widest = max((v.mask_margin(p) for p in v.pads), default=0.0)
    more = any(v.mask_margin(p) > (p.own_clearance_mm or v.of(p.net)["clearance"])
               for p in v.pads if p.net in v.nets)
    for arm, names in kit.ARMS.items():
        f = json.loads(kit.figures(v, names, 0))
        if "rules" in f["sets"]:
            f["sets"]["rules"]["mask"] = {"widest_margin": round(widest, 3),
                                          "needs_more_than_clearance": more}
        (folder / f"figures.{arm}.json").write_text(json.dumps(f))
    (folder / "base.json").write_text(json.dumps(census(grade.drc(folder / "board.kicad_pcb"))))
    final.strict_base(folder)
    return name


def case(work: Path, cell: str, board: str, form: str) -> Path:
    """The folder one run reads."""
    source, arm = work / "boards" / board, json.loads(
        (work / "key.json").read_text())[cell].split("-")[1]
    folder = work / "cases" / cell / f"{board}.{form}"
    folder.mkdir(parents=True, exist_ok=True)
    full = json.loads((source / "full.json").read_text())
    p = given(full, json.loads((source / "raw.json").read_text()))
    rules = json.loads((source / "board.kicad_pro").read_text())["board"]["design_settings"]
    full["project_minima"] = {k: x for k, x in rules["rules"].items() if k.startswith("min_")
                              and isinstance(x, float) and 0 < x < 25}
    full["source"] = {b["name"]: b["board"] for b in json.loads(
        (HERE / "chosen.json").read_text())["boards"]}[board]
    for change in FORMS[form]:
        change(p, full)
    f = json.loads((source / f"figures.{arm}.json").read_text())
    if mask in FORMS[form] and "rules" in f["sets"]:
        f["sets"]["rules"]["mask"] = {"widest_margin": 0.0, "needs_more_than_clearance": False}
    (folder / "problem.json").write_text(json.dumps(p))
    (folder / "figures.json").write_text(json.dumps(f))
    for name in ("board.kicad_pcb", "board.kicad_pro", "board.kicad_dru", "base.json",
                 "strict.json"):
        link = folder / name
        if (source / name).exists() and not link.exists():
            os.link(source / name, link)
    return folder


def one(job: tuple[str, str, str, str, int]) -> dict:
    import final
    work, cell, board, form, final.SECONDS = Path(job[0]), *job[1:]
    folder = case(work, cell, board, form)
    name = json.loads((work / "key.json").read_text())[cell]
    row = final.one((str(work / "routers" / cell), str(folder), name, name.split("-")[1]))
    return row | {"router": cell, "board": board, "form": form}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="what", required=True)
    p = sub.add_parser("lay")
    p.add_argument("work", type=Path), p.add_argument("chosen", type=Path)
    p.add_argument("--jobs", type=int, default=6)
    p = sub.add_parser("go")
    p.add_argument("work", type=Path), p.add_argument("rows", type=Path)
    p.add_argument("--form", choices=FORMS, default="given")
    p.add_argument("--only", type=Path, help="a JSON list of [router, board]")
    p.add_argument("--jobs", type=int, default=8)
    p.add_argument("--seconds", type=int, default=SECONDS, help="CPU time of one run")
    a = ap.parse_args()
    work = a.work.resolve()
    if a.what == "lay":
        import router_bench_corpus as corpus
        root = corpus.cache_root()
        jobs = [(b["name"], str(root / b["list"] / b["board"] / "board.kicad_pcb"), str(work))
                for b in json.loads(a.chosen.read_text())["boards"]]
        with ProcessPoolExecutor(a.jobs) as pool:
            for f in as_completed([pool.submit(lay, j) for j in jobs]):
                print(f.result(), flush=True)
        return 0
    boards = sorted(x.name for x in (work / "boards").iterdir() if (x / "strict.json").exists())
    pairs = (json.loads(a.only.read_text()) if a.only else
             [[c, b] for b in boards for c in json.loads((work / "key.json").read_text())])
    done = {(r["router"], r["board"], r["form"]) for r in
            map(json.loads, a.rows.read_text().splitlines())} if a.rows.exists() else set()
    jobs = [(str(work), c, b, a.form, a.seconds) for c, b in pairs
            if (c, b, a.form) not in done]
    with ProcessPoolExecutor(a.jobs, max_tasks_per_child=1) as pool, a.rows.open("a") as out:
        for f in as_completed([pool.submit(one, j) for j in jobs]):
            out.write(json.dumps(f.result()) + "\n")
            out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
