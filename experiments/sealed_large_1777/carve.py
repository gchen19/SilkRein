"""SR-1777 — carve candidate large-sheet fixtures from real hand-drawn designs.

For every sheet INSTANCE of every source project:

* parts  = the sheet file's placed symbols on that instance path (reference and
  unit read from the symbol's ``(instances …)`` entry for the path), power
  symbols and parts with no connected pin dropped;
* nets   = kicad-cli's netlist (the ground truth: hierarchy, buses, global
  labels) restricted to those parts — a net keeps every in-carve node, and a
  net that reaches outside the carve keeps even a single node (it is an
  interface pin, and the emitter gives it a label);
* symbols = the sheet file's own inlined ``lib_symbols`` blocks.

A sheet with 9..40 parts is a whole-sheet candidate. A bigger sheet is carved
into the designer's own blocks: single-linkage clusters of the placed symbols'
extents (bbox gap <= GAP_MM), cut so no cluster exceeds 40 parts; clusters of
9..40 parts are candidates. Only one instance of a multiply-instanced sheet
file is taken.

Nothing here builds or renders a pipeline emit — that is ``parity.py``.

    python carve.py --out candidates/        # writes <name>/spec.json + provenance.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

from kicad_mcp import sexpr
from kicad_mcp.authoring.sch_extractor import (
    _extract_lib_symbol_blocks, _parse_lib_symbol_pins, _rotate_2d)

REPO = Path(__file__).resolve().parents[2]
KICAD_CLI = "kicad-cli"
MIN_PARTS, MAX_PARTS = 9, 40
GAP_MM = 20.0

# (project .kicad_pro path relative to REPO, note). Excluded on purpose, because
# tests or corpus fixtures already derive from them: ecc83 + pic_programmer
# (demo_regen canary), sonde xilinx + interf_u + kit-dev-coldfire (pin-role /
# usb_front_end / debug_header tests). solar_charger's two sheets are corpus
# fixtures only in the LARGE tier, which no placement experiment emitted.
SOURCES = [
    "kicad_demos/vme-wren/vme-wren.kicad_pro",
    "kicad_demos/RoyalBlue54L-Feather/RoyalBlue54L-Feather.kicad_pro",
    "kicad_demos/royalblue54L_feather/RoyalBlue54L-Feather.kicad_pro",
    "kicad_demos/cm5_minima/CM5_MINIMA_3.kicad_pro",
    "kicad_demos/video/video.kicad_pro",
    "kicad_demos/multichannel/multichannel_mixer.kicad_pro",
    "kicad_demos/complex_hierarchy/complex_hierarchy.kicad_pro",
    "kicad_demos/tiny_tapeout/tinytapeout-demo.kicad_pro",
    "kicad_demos/jetson-agx-thor-baseboard/jetson-agx-thor-baseboard.kicad_pro",
    "kicad_demos/openair-max/One-Air-Max.kicad_pro",
    "kicad_demos/stickhub/StickHub.kicad_pro",
    "solar_charger/solar_charger.kicad_pro",
]


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")


def netlist(pro: Path, cache: Path) -> ET.ElementTree:
    cache.mkdir(parents=True, exist_ok=True)
    xml = cache / f"{slug(pro.stem)}.xml"
    if not xml.exists():
        subprocess.run([KICAD_CLI, "sch", "export", "netlist", "--format", "kicadxml",
                        "-o", str(xml), str(pro.with_suffix(".kicad_sch"))],
                       check=True, capture_output=True, timeout=600)
    return ET.parse(xml)


def _lit(node, tag):
    n = sexpr.first(node, tag)
    if n is None:
        return None
    vals = [v for v in n[1:] if not isinstance(v, list)]
    return vals


def placed_symbols(sch_path: Path, inst_path: str) -> list[dict]:
    """Placed symbols of ``sch_path`` on sheet instance ``inst_path``
    (netlist ``tstamps`` form, ``/uuid/uuid/``)."""
    tree = sexpr.load(sch_path)
    want = inst_path.rstrip("/")
    out = []
    for sym in tree[1:]:
        if not isinstance(sym, list) or sexpr.tag_of(sym) != "symbol":
            continue
        inst = sexpr.first(sym, "instances")
        if inst is None:
            continue
        lib_id = str(_lit(sym, "lib_id")[0])
        at = _lit(sym, "at")
        x, y = float(at[0]), float(at[1])
        rot = float(at[2]) if len(at) > 2 else 0.0
        mir = _lit(sym, "mirror")
        unit = int(_lit(sym, "unit")[0]) if _lit(sym, "unit") else 1
        ref = None
        for proj in inst[1:]:
            if not isinstance(proj, list) or sexpr.tag_of(proj) != "project":
                continue
            for p in proj[1:]:
                if isinstance(p, list) and sexpr.tag_of(p) == "path":
                    # the file prefixes the ROOT sheet's uuid; the netlist omits it
                    fp = str(p[1]).rstrip("/")
                    if fp.count("/") == want.count("/") + 1 and fp.endswith(want):
                        ref = str(_lit(p, "reference")[0])
                        if _lit(p, "unit"):
                            unit = int(_lit(p, "unit")[0])
        if ref is None or ref.startswith("#"):
            continue
        out.append(dict(ref=ref, lib_id=lib_id, unit=unit, x=x, y=y, rot=rot,
                        mirror=str(mir[0]) if mir else None))
    return out


def extents(sym: dict, lib_pins: dict) -> tuple[float, float, float, float]:
    pins = lib_pins.get(sym["lib_id"]) or []
    xs, ys = [0.0], [0.0]
    for p in pins:
        lx, ly = p["x_local"], -p["y_local"]
        if sym["mirror"] == "y":
            lx = -lx
        elif sym["mirror"] == "x":
            ly = -ly
        rx, ry = _rotate_2d(lx, ly, sym["rot"])
        xs.append(rx)
        ys.append(ry)
    return (sym["x"] + min(xs) - 1.27, sym["y"] + min(ys) - 1.27,
            sym["x"] + max(xs) + 1.27, sym["y"] + max(ys) + 1.27)


def gap(a, b) -> float:
    dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
    return math.hypot(dx, dy)


def carve_clusters(refs: list[str], box: dict) -> list[list[str]]:
    """Single linkage, merged in increasing gap order up to GAP_MM, refusing any
    merge that would exceed MAX_PARTS (the dendrogram cut at <= MAX_PARTS)."""
    parent = {r: r for r in refs}
    size = {r: 1 for r in refs}

    def find(r):
        while parent[r] != r:
            parent[r] = parent[parent[r]]
            r = parent[r]
        return r
    edges = sorted((gap(box[a], box[b]), a, b)
                   for i, a in enumerate(refs) for b in refs[i + 1:])
    for g, a, b in edges:
        if g > GAP_MM:
            break
        ra, rb = find(a), find(b)
        if ra == rb or size[ra] + size[rb] > MAX_PARTS:
            continue
        parent[rb] = ra
        size[ra] += size[rb]
    groups: dict[str, list[str]] = {}
    for r in refs:
        groups.setdefault(find(r), []).append(r)
    return sorted((sorted(g) for g in groups.values()), key=lambda g: g[0])


def local_name(name: str) -> str:
    if name.startswith(("Net-(", "unconnected-")):
        return name
    return name.rsplit("/", 1)[-1] or name


def make_spec(refs: set[str], syms: list[dict], comps: dict, nets_xml, lib_blocks: dict,
              comment: str) -> dict | None:
    by_ref: dict[str, list[dict]] = {}
    for s in syms:
        if s["ref"] in refs:
            by_ref.setdefault(s["ref"], []).append(s)
    nets, used = [], set()
    seen_names: dict[str, int] = {}
    for n in nets_xml:
        nodes = [(nd.get("ref"), nd.get("pin")) for nd in n.findall("node")]
        inside = sorted({nd for nd in nodes if nd[0] in refs})
        if not inside:
            continue
        outside = any(nd[0] not in refs and not nd[0].startswith("#") for nd in nodes)
        name = n.get("name")
        named = not name.startswith(("Net-(", "unconnected-"))
        if len(inside) < 2 and not (outside or named):
            continue
        ln = local_name(name)
        k = seen_names.get(ln, 0)
        seen_names[ln] = k + 1
        if k:
            ln = f"{ln}_{k}"
        nets.append({"name": ln, "nodes": [list(x) for x in inside]})
        used.update(r for r, _ in inside)
    parts = []
    for ref in sorted(by_ref, key=lambda r: (re.sub(r"\d+", "", r), int(re.sub(r"\D", "", r) or 0))):
        if ref not in used:
            continue
        c = comps[ref]
        units = sorted({s["unit"] for s in by_ref[ref]})
        for u in units:
            lib_id = by_ref[ref][0]["lib_id"]
            p = {"ref": ref, "value": c["value"], "footprint": c["footprint"], "symbol": lib_id}
            if len(units) > 1 or u != 1:
                p["unit"] = u
            parts.append(p)
    if len({p["ref"] for p in parts}) < MIN_PARTS:
        return None
    libs = {p["symbol"]: lib_blocks[p["symbol"]] for p in parts if p["symbol"] in lib_blocks}
    return {"_comment": comment, "_lib_symbols": libs, "parts": parts, "nets": nets}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--src-root", type=Path, default=REPO,
                    help="checkout holding the local-only kicad_demos/ tree")
    ap.add_argument("--netlists", type=Path, default=Path(__file__).parent / "data" / "netlists")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    rows = []
    for rel in SOURCES:
        pro = a.src_root / rel
        if not pro.exists():
            continue
        t = netlist(pro, a.netlists)
        comps = {}
        by_path: dict[str, set[str]] = {}
        for c in t.findall(".//components/comp"):
            ref = c.get("ref")
            comps[ref] = {"value": (c.findtext("value") or ""),
                          "footprint": (c.findtext("footprint") or "")}
            sp = c.find("sheetpath")
            by_path.setdefault(sp.get("tstamps"), set()).add(ref)
        nets_xml = t.findall(".//nets/net")
        seen_files = set()
        for sh in t.findall(".//design/sheet"):
            src = sh.find("title_block").findtext("source")
            if src in seen_files:
                continue
            seen_files.add(src)
            sch = pro.parent / src
            if not sch.exists():
                hits = sorted(pro.parent.rglob(Path(src).name), key=lambda q: len(q.parts))
                if not hits:
                    print(f"!! {rel}: sheet file {src} not found")
                    continue
                sch = hits[0]
            path = sh.get("tstamps")
            syms = placed_symbols(sch, path if path != "/" else "")
            refs = sorted({s["ref"] for s in syms} & by_path.get(path, set()))
            if len(refs) < MIN_PARTS:
                continue
            raw = sch.read_text()
            blocks = _extract_lib_symbol_blocks(raw)
            lib_pins = _parse_lib_symbol_pins(sexpr.first(sexpr.load(sch), "lib_symbols"))
            if len(refs) <= MAX_PARTS:
                groups = [("sheet", refs)]
            else:
                box = {}
                for s in syms:
                    if s["ref"] in refs:
                        e = extents(s, lib_pins)
                        b = box.get(s["ref"])
                        box[s["ref"]] = e if b is None else (
                            min(b[0], e[0]), min(b[1], e[1]), max(b[2], e[2]), max(b[3], e[3]))
                groups = [(f"blk{i}", g) for i, g in
                          enumerate(carve_clusters(refs, box)) if len(g) >= MIN_PARTS]
            for tag, g in groups:
                name = slug(f"{pro.stem}__{sh.get('name').strip('/') or 'root'}__{tag}")[:80]
                prov = {"project": rel, "sheet_file": str(sch.relative_to(a.src_root)),
                        "sheet_name": sh.get("name"), "instance_path": path,
                        "carve": tag, "refs": g, "gap_mm": GAP_MM}
                spec = make_spec(set(g), syms, comps, nets_xml, blocks,
                                 f"SR-1777 sealed-large candidate: {rel} sheet "
                                 f"{sh.get('name')} ({tag}), {len(g)} parts; nets from "
                                 f"kicad-cli netlist, symbols from the sheet's lib_symbols.")
                if spec is None:
                    continue
                missing = sorted({p["symbol"] for p in spec["parts"]} - set(spec["_lib_symbols"]))
                prov["missing_symbols"] = missing
                d = a.out / name
                d.mkdir(parents=True, exist_ok=True)
                body = json.dumps(spec, indent=1, sort_keys=True)
                (d / "spec.json").write_text(body)
                prov["spec_sha256"] = hashlib.sha256(body.encode()).hexdigest()
                (d / "provenance.json").write_text(json.dumps(prov, indent=1))
                n_parts = len({p["ref"] for p in spec["parts"]})
                n_pins = sum(len(n["nodes"]) for n in spec["nets"])
                rows.append((name, n_parts, n_pins, len(missing)))
                print(f"{name:72s} parts={n_parts:3d} pins={n_pins:4d} missing_sym={len(missing)}")
    print(len(rows), "candidates")


if __name__ == "__main__":
    main()
