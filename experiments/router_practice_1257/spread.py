"""The same rules in two forms (#1257): on each object, or where KiCad keeps them.

``spread`` takes the ready distances out of a problem file and puts the rules they were made of
back in their own places: net classes in a table, the board's minima and its mask margin once,
and at a pad only what that pad sets differently. ``resolve`` works the ready distances out
again from that form alone; ``same`` compares, so nothing may be lost on the way.
"""
from __future__ import annotations

import copy
import math
from collections import Counter

SIZES = ("track_width", "clearance", "via_diameter", "via_drill")
READY = ("keep", "keep_inner", "via_keep", "via_hole_keep")
CHORD_MM = 0.01
EPS = 2e-4

RULES = (
    "what KiCad holds copper to; every rule applies by itself, so the largest distance wins. "
    "classes {name: track_width, clearance, via_diameter, via_drill}: a net has its class. "
    "Between copper of two nets the larger of their two clearances holds; a pad with a clearance "
    "of its own has that in place of its class's, and between a track or via and such a pad the "
    "pad's holds alone. mask_margin: on an outer layer, copper of another net nearer to a pad "
    "than this is a solder-mask error, also where the clearance is smaller; a pad where it is "
    "different has its own mask_margin. vias_open_in_mask: whether that holds round a new via "
    "too. minima.min_hole_clearance: from the wall of any hole (of a pad, a bare hole, a via) to "
    "copper of another net. minima.min_copper_edge_clearance: from the outline, cutouts, "
    "edge_lines, and from a bare hole that is not round; arcs of the outline are given as chords, "
    f"which lie up to {CHORD_MM} mm off. minima.via_hole_to_hole: wall to wall, also within a "
    "net. class_of_no_net: for copper in existing that has no net. Not here: custom rules, and "
    "openings that the mask has besides those of pads and new vias")


def spread(p: dict, v) -> dict:
    """``p`` with its rules where KiCad has them. ``v``: the view that ``p`` was made from."""
    out = copy.deepcopy(p)
    names: dict[tuple, str] = {}

    def label(net: str) -> str:
        """The class of ``net``; one name for each set of sizes."""
        key = (v.class_name(net), *(_up(v.of(net)[k]) for k in SIZES))
        if key not in names:
            n = sum(k[0] == key[0] for k in names)
            names[key] = key[0] if not n else f"{key[0]} ({n + 1})"
        return names[key]
    none = label("")
    for net in out["nets"]:
        for k in (*SIZES, *READY):
            net.pop(k, None)
        net["class"] = label(net["name"])
    margins = Counter(q.get("mask_margin", 0.0) for q in p["pads"] if q["layers"])
    usual = margins.most_common(1)[0][0] if margins else 0.0
    # The pads of the view, then the bare holes: the order of ``problem.problem``.
    for q, pad in zip(out["pads"], [*v.pads, *(h for h in v.placed.pads
                                               if not h.layers and h.drill_mm)], strict=True):
        for k in READY:
            q.pop(k, None)
        own = q.pop("mask_margin", 0.0)
        if q["layers"] and own != usual:
            q["mask_margin"] = own
        if q["layers"] and q["net"] < 0 and label(pad.net) != none:
            q["class"] = label(pad.net)
    out.pop("keep_no_net"), out.pop("keep_edge")
    out["rules"] = {
        "classes": {n: dict(zip(SIZES, key[1:], strict=True)) for key, n in names.items()},
        "class_of_no_net": none, "mask_margin": usual,
        "vias_open_in_mask": v.via_mask > 0, "minima": out.pop("minima")}
    if v.via_mask > 0 and _up(v.via_mask) != usual:
        out["rules"]["mask_margin_of_vias"] = _up(v.via_mask)
    f = out["fields"]
    f.pop("keep")
    out["fields"] = {"rules": RULES, **f, "minima": "in rules: " + f["minima"],
                     "net": "an index into nets; -1 is no net, or on a pad also a net of that pad "
                            "alone, whose class is class_of_no_net or the class given there",
                     "pads": f["pads"].replace(
                         "mask_margin (on an outer layer, copper of another net nearer than this "
                         "is a solder-mask error, also where the clearance is smaller), keep, "
                         "keep_inner", "mask_margin (where it is not the one of rules)")}
    out["fields"]["cutouts"] = f["cutouts"].replace("min_copper", "minima.min_copper")
    if "keep_inner" in str(out["fields"]["pads"]):
        raise ValueError
    return out


def _up(v: float) -> float:
    return math.ceil(float(v) * 10000 - 1e-6) / 10000


def resolve(p: dict) -> dict:
    """The ready distances, from the spread form alone, as its ``fields`` say it."""
    r, m = p["rules"], p["rules"]["minima"]
    hole, edge = m["min_hole_clearance"], m["min_copper_edge_clearance"]
    of = {k: c for k, c in r["classes"].items()}
    via_mask = r.get("mask_margin_of_vias", r["mask_margin"]) if r["vias_open_in_mask"] else 0.0
    nets = []
    for n in p["nets"]:
        c = of[n["class"]]
        wall = hole - (c["via_diameter"] - c["via_drill"]) / 2
        nets.append({"keep": c["clearance"], "via_keep": max(c["clearance"], wall, via_mask),
                     "wall": wall})
    pads = []
    for q in p["pads"]:
        round_ = "drill" in q and abs(q["drill"][0] - q["drill"][1]) < 1e-6
        slot = "drill" in q and not q["plated"] and not round_
        if not q["layers"]:
            pads.append({"keep": max(q.get("clearance", 0.0), hole, edge if slot else 0.0)})
            continue
        name = p["nets"][q["net"]]["class"] if q["net"] >= 0 else q.get(
            "class", r["class_of_no_net"])
        inner = q.get("clearance") or of[name]["clearance"]
        if "drill" in q:
            need = max(hole, edge if slot else 0.0)
            for c in (q["copper"], *q.get("copper_on", {}).values()):
                off = math.dist(q["at"], c["centre"])
                for w, s in zip(sorted(q["drill"]), sorted(c["size"]), strict=True):
                    inner = max(inner, min(need, need - (s - w) / 2 + off))
        pads.append({"keep": max(inner, q.get("mask_margin", r["mask_margin"])), "inner": inner})
    return {"nets": nets, "pads": pads, "keep_edge": edge + CHORD_MM,
            "keep_no_net": of[r["class_of_no_net"]]["clearance"]}


def same(ready: dict, form: dict) -> list[str]:
    """Where the two forms ask for different distances; empty when they say the same."""
    got, bad = resolve(form), []

    def held(what: str, a: float, b: float) -> None:
        if abs(a - b) > EPS:
            bad.append(f"{what}: {a} on the object, {b:.4f} from the rules")
    held("edge", ready["keep_edge"], got["keep_edge"])
    held("no net", ready["keep_no_net"], got["keep_no_net"])
    for k, (a, b) in enumerate(zip(ready["nets"], got["nets"], strict=True)):
        held(f"net {k}", a["keep"], b["keep"])
        held(f"via of net {k}", a["via_keep"], b["via_keep"])
        if "via_hole_keep" in a:
            held(f"via hole of net {k}", a["via_hole_keep"], b["wall"])
    for k, (a, b) in enumerate(zip(ready["pads"], got["pads"], strict=True)):
        held(f"pad {k}", a["keep"], b["keep"])
        if "keep_inner" in a:
            held(f"pad {k} inside", a["keep_inner"], b["inner"])
    if len(ready["connections"]) != len(form["connections"]) or [
            (q["at"], q["copper"]) for q in ready["pads"]] != [
            (q["at"], q["copper"]) for q in form["pads"]]:
        bad.append("the boards differ")
    return bad
