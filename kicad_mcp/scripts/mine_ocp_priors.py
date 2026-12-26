"""SR-2297 — mine OCP production boards' manufacturing outputs into placement priors.

Offline miner, not product code and not run in CI. It writes the two committed
artefacts under ``tests/datasets/ocp_production_priors/``:

* ``priors.json`` — derived statistics only (component density per area by
  refdes class, decap-to-IC distances, layer count vs thickness, test-point
  density), with per-file provenance (repo, pinned SHA, path, sha256);
* ``revision_diff_lv_card.json`` — what changed between the Zaius LV card's EVT
  and DVT Gerber sets (``--revision-diff``).

**No upstream file is committed.** The OCP repos are under the OWF CLA (a
copyright grant with an attribution condition, §2.2), not a permissive code
licence, so raw files are fetched at pinned SHAs into
``~/.cache/silkroute/third_party/<repo>/<sha>/`` and sha256-recorded; only the
numbers derived from them land in the tree. Downloaded files are parsed as data
— nothing in them is executed.

Run (needs ``gh`` auth for the tree listing and network for the fetch):

    kicad_mcp/.venv/bin/python -I kicad_mcp/scripts/mine_ocp_priors.py \
        --xls-python <python with xlrd>          # the .xls stackups
    kicad_mcp/.venv/bin/python -I kicad_mcp/scripts/mine_ocp_priors.py --revision-diff

``xlrd`` is deliberately not a product dependency: ``.xls`` stackups are read by
a subprocess on ``--xls-python`` (a scratch venv with ``pip install xlrd``).
Without it the stackup falls back to the filename (``<n>L_<t>mm_<material>``),
which every OCP stackup file carries, and the record says so.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import math
import re
import statistics
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

ORG = "opencomputeproject"
PINS = {
    "ocp-server-catalina-compute-tray": "890a6fdc9c4ace7e1de69aad83ba53e93da56e5d",
    "ocp-server-rmc-tray": "c80e25586eed69d9a328a2b8f653dd002ce13c70",
    "zaius-barreleye-g2": "125c5c264c26f97550da8c19539becb71cf7dc6c",
}
LICENSE = {
    "ocp-server-catalina-compute-tray": "OWF CLA 0.9 Copyright Grant (LICENSE.md at the pinned SHA)",
    "ocp-server-rmc-tray": "OWF CLA 0.9 Copyright Grant (LICENSE.md at the pinned SHA)",
    "zaius-barreleye-g2": "OCPHL Permissive 1.0 (license.md at the pinned SHA)",
}
CACHE = Path.home() / ".cache" / "silkroute" / "third_party"
REPO_ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = REPO_ROOT / "tests" / "datasets" / "ocp_production_priors"
MIL_TO_MM = 0.0254

# Zaius LV (LOM/VGA) card: the one board with two Gerber spins small enough to
# fetch casually (1.9 + 2.1 MB; the MB zip is 162 MB).
LV_CARD_SPINS = {
    "EVT": "HW/EE/GBR/EVT/LOM_VGA Card/Zaius-EVT-LAYOUT-LV_Card-GBR-X00-20160824-Final.zip",
    "DVT": "HW/EE/GBR/Zaius-DVT-LAYOUT-LV_Card-GBR-X01-20170411-Final.zip",
}


# --------------------------------------------------------------------- fetch
def _tree(repo: str) -> list[dict]:
    out = subprocess.check_output(
        ["gh", "api", f"repos/{ORG}/{repo}/git/trees/{PINS[repo]}?recursive=1"]
    )
    return [t for t in json.loads(out)["tree"] if t["type"] == "blob"]


def _lfs_resolve(repo: str, pointer: bytes) -> bytes:
    fields = dict(
        line.split(" ", 1) for line in pointer.decode().splitlines() if " " in line
    )
    oid = fields["oid"].split(":", 1)[1]
    size = int(fields["size"])
    req = urllib.request.Request(
        f"https://github.com/{ORG}/{repo}.git/info/lfs/objects/batch",
        data=json.dumps(
            {"operation": "download", "transfers": ["basic"],
             "objects": [{"oid": oid, "size": size}]}
        ).encode(),
        headers={"Accept": "application/vnd.git-lfs+json",
                 "Content-Type": "application/vnd.git-lfs+json"},
    )
    obj = json.loads(urllib.request.urlopen(req, timeout=60).read())["objects"][0]
    data = urllib.request.urlopen(obj["actions"]["download"]["href"], timeout=600).read()
    if hashlib.sha256(data).hexdigest() != oid:
        raise RuntimeError(f"LFS object {oid} failed its sha256 check")
    return data


def fetch(repo: str, path: str) -> tuple[Path, str]:
    """Cache-or-download ``path`` at the pinned SHA; return (file, sha256)."""
    dst = CACHE / repo / PINS[repo] / path
    if not dst.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        url = (f"https://raw.githubusercontent.com/{ORG}/{repo}/{PINS[repo]}/"
               + urllib.parse.quote(path))
        data = urllib.request.urlopen(url, timeout=300).read()
        if data.startswith(b"version https://git-lfs.github.com/spec/v1"):
            data = _lfs_resolve(repo, data)
        dst.write_bytes(data)
    return dst, hashlib.sha256(dst.read_bytes()).hexdigest()


# ------------------------------------------------------------------- parsers
_COMP_COLS = ["REFDES", "COMP_DEVICE_TYPE", "COMP_VALUE", "COMP_TOL",
              "COMP_PACKAGE", "SYM_X", "SYM_Y", "SYM_ROTATE", "SYM_MIRROR"]


def parse_component_report(path: Path) -> list[dict]:
    """Allegro "Component Report" (csv or htm export); coordinates in mils."""
    text = path.read_text(errors="replace")
    rows: list[list[str]] = []
    if path.suffix.lower() in (".htm", ".html"):
        for tr in re.findall(r"<tr>(.*?)</tr>", text, re.S | re.I):
            cells = [html.unescape(re.sub(r"<[^>]+>", "", c)).replace("\xa0", " ").strip()
                     for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S | re.I)]
            rows.append(cells)
    else:
        rows = [line.split(",") for line in text.splitlines()]
    hdr = next(i for i, r in enumerate(rows) if r[:1] == ["REFDES"])
    if rows[hdr][:9] != _COMP_COLS:
        raise ValueError(f"{path.name}: unexpected columns {rows[hdr]}")
    comps = []
    for r in rows[hdr + 1:]:
        if len(r) < 9 or not r[0]:
            continue
        # COMP_DEVICE_TYPE can itself hold a comma in the csv; anchor on the tail.
        refdes, value, pkg = r[0], r[-7], r[-5]
        x, y, rot, mirror = r[-4], r[-3], r[-2], r[-1]
        comps.append({
            "refdes": refdes, "value": value.strip(), "package": pkg.strip(),
            "x_mm": float(x) * MIL_TO_MM, "y_mm": float(y) * MIL_TO_MM,
            "rot": float(rot), "side": "bottom" if mirror.strip() == "YES" else "top",
        })
    return comps


_TP_ROW = re.compile(
    r"^\s*(\S+)\s+(\S+)\s+(TOP|BOTTOM)\s+(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)\s*$")
_TP_BIN = re.compile(r"Total Test points with distance (.+?) = (\d+) within (\d+) pairs")


def parse_tp_report(path: Path) -> dict:
    """Allegro testprep distance report: TESTPIN table (mil & mm) + spacing bins."""
    text = path.read_text(errors="replace")
    table = text.split("TESTPIN", 1)[1] if "TESTPIN" in text else ""
    pins = []
    for line in table.splitlines():
        m = _TP_ROW.match(line)
        if m:
            pins.append({"padstack": m[1], "net": m[2], "side": m[3].lower(),
                         "x_mm": float(m[6]), "y_mm": float(m[7])})
    total = re.search(r"TOTAL\s+TESTPIN\s*:\s*(\d+)", text)
    bins = {m[1].strip(): {"test_points": int(m[2]), "pairs": int(m[3])}
            for m in _TP_BIN.finditer(text)}
    return {"pins": pins, "declared_total": int(total[1]) if total else None,
            "spacing_bins_mil": bins}


_XLSX_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _xlsx_rows(path: Path) -> list[list[str]]:
    z = zipfile.ZipFile(path)
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall(f"{_XLSX_NS}si"):
            shared.append("".join(t.text or "" for t in si.iter(f"{_XLSX_NS}t")))
    rows = []
    for name in sorted(n for n in z.namelist() if n.startswith("xl/worksheets/sheet")):
        for row in ET.fromstring(z.read(name)).iter(f"{_XLSX_NS}row"):
            out = []
            for c in row.findall(f"{_XLSX_NS}c"):
                v = c.find(f"{_XLSX_NS}v")
                if v is None:
                    out.append("".join(t.text or "" for t in c.iter(f"{_XLSX_NS}t")))
                else:
                    out.append(shared[int(v.text)] if c.get("t") == "s" else v.text or "")
            rows.append(out)
    return rows


_XLS_DUMP = (
    "import json,sys,xlrd\n"
    "b=xlrd.open_workbook(sys.argv[1])\n"
    "print(json.dumps([[str(c.value) for c in s.row(r)] for s in b.sheets() for r in range(s.nrows)]))\n"
)


def _xls_rows(path: Path, xls_python: str | None) -> list[list[str]] | None:
    if not xls_python:
        return None
    out = subprocess.check_output([xls_python, "-I", "-c", _XLS_DUMP, str(path)])
    return json.loads(out)


_STACK_NAME = re.compile(r"_(\d+)L_(\d+)(?:p(\d+))?mm_([A-Za-z0-9-]+)", re.I)


def parse_stackup(path: Path, xls_python: str | None) -> dict:
    m = _STACK_NAME.search(path.name)
    rec: dict = {"file": path.name}
    if m:
        rec.update(name_layers=int(m[1]), name_thickness_mm=float(f"{m[2]}.{m[3] or 0}"),
                   name_material=m[4])
    rows = (_xls_rows(path, xls_python) if path.suffix.lower() == ".xls"
            else _xlsx_rows(path))
    if rows is None:
        rec["sheet"] = "skipped (.xls and no --xls-python)"
        return rec
    layers, total_mil = [], None
    for r in rows:
        cells = [c.strip() for c in r if str(c).strip()]
        if not cells:
            continue
        if cells[0].lower() == "total" and len(cells) > 1:
            try:
                total_mil = float(cells[1])
            except ValueError:
                pass
            continue
        try:
            n = float(cells[0])
        except ValueError:
            continue
        if n.is_integer() and len(cells) >= 3 and re.match(r"[A-Za-z]", cells[1]):
            layers.append({"n": int(n), "name": cells[1], "copper": cells[2]})
    rec["sheet"] = "parsed"
    rec["sheet_layers"] = len(layers)
    rec["layer_names"] = [l["name"] for l in layers]
    rec["sheet_total_mil"] = total_mil
    rec["sheet_total_mm"] = round(total_mil * MIL_TO_MM, 3) if total_mil else None
    rec["plane_layers"] = sum(1 for l in layers if re.match(r"(GND|VCC|PWR)", l["name"], re.I))
    return rec


# ---------------------------------------------------------------- geometry
_COORD = re.compile(r"([XYIJ])([+-]?\d+)")


def _outline_segments(text: str, param: str = "") -> list[list[tuple[float, float]]]:
    """Tolerant RS-274X / Allegro "Gerber 6x00" outline reader → mm polylines.

    Some Allegro films are not self-contained RS-274X (no ``%FS``/``%AD``; the
    format lives in ``art_param.txt`` and the apertures in ``art_aper.txt``), so
    gerbonara refuses them. An outline only needs the path, so this reads the
    draw/move/arc stream directly. Leading-zero suppression, absolute coords.
    """
    fs = re.search(r"%FS[LT]A?X(\d)(\d)Y\d\d", text)
    if fs:
        dec = int(fs[2])
    else:
        m = re.search(r"FORMAT\s+(\d)\.(\d)", param)
        dec = int(m[2]) if m else 5
    inch = ("%MOMM" not in text) and not re.search(r"OUTPUT-UNITS\s+(MM|METRIC)", param)
    scale = (25.4 if inch else 1.0) / 10 ** dec
    single_q = "G74" in text and "G75" not in text
    x = y = 0.0
    mode = 1
    segs = []
    for blk in re.split(r"[*\n]", text):
        blk = blk.strip()
        if not blk or blk.startswith(("%", "G04")):
            continue
        g = re.findall(r"G0?([123])(?!\d)", blk)
        if g:
            mode = int(g[-1])
        vals = {k: int(v) * scale for k, v in _COORD.findall(blk)}
        nx, ny = vals.get("X", x), vals.get("Y", y)
        d = re.search(r"D0?([123])(?!\d)", blk)
        op = int(d[1]) if d else (1 if ("X" in vals or "Y" in vals) else None)
        if op == 1:
            if mode == 1:
                segs.append([(x, y), (nx, ny)])
            else:
                i, j = vals.get("I", 0.0), vals.get("J", 0.0)
                cands = [(i, j)] if not single_q else [(si * i, sj * j) for si in (1, -1) for sj in (1, -1)]
                ci, cj = min(cands, key=lambda c: abs(math.hypot(c[0], c[1])
                                                     - math.hypot(nx - x - c[0], ny - y - c[1])))
                cx, cy = x + ci, y + cj
                r = math.hypot(x - cx, y - cy)
                a0 = math.atan2(y - cy, x - cx)
                a1 = math.atan2(ny - cy, nx - cx)
                cw = mode == 2
                sweep = (a0 - a1) if cw else (a1 - a0)
                sweep %= 2 * math.pi
                if sweep < 1e-9:
                    sweep = 2 * math.pi
                n = max(4, int(sweep / (math.pi / 36)))
                sgn = -1 if cw else 1
                pts = [(cx + r * math.cos(a0 + sgn * sweep * k / n),
                        cy + r * math.sin(a0 + sgn * sweep * k / n)) for k in range(n + 1)]
                pts[-1] = (nx, ny)
                segs.append(pts)
        if op in (1, 2) or "X" in vals or "Y" in vals:
            x, y = nx, ny
    return segs


def _chain_loops(segs, tol=0.01) -> list[list[tuple[float, float]]]:
    segs = [list(s) for s in segs]
    loops = []
    while segs:
        cur = segs.pop(0)
        grown = True
        while grown and math.dist(cur[0], cur[-1]) > tol:
            grown = False
            for i, s in enumerate(segs):
                if math.dist(cur[-1], s[0]) <= tol:
                    cur += s[1:]
                elif math.dist(cur[-1], s[-1]) <= tol:
                    cur += s[-2::-1]
                else:
                    continue
                segs.pop(i)
                grown = True
                break
        if math.dist(cur[0], cur[-1]) <= tol and len(cur) > 3:
            loops.append(cur)
    return loops


def _shoelace(pts) -> float:
    return abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]))) / 2


def outline_from_artwork(zpath: Path) -> dict | None:
    """Board outline (Allegro ``outline.art`` film) → bbox + polygon area in mm."""
    z = zipfile.ZipFile(zpath)
    names = [n for n in z.namelist() if n.lower().endswith("outline.art")]
    if not names:
        return None
    params = [n for n in z.namelist() if n.lower().endswith("art_param.txt")]
    segs = _outline_segments(z.read(names[0]).decode(errors="replace"),
                             z.read(params[0]).decode(errors="replace") if params else "")
    if not segs:
        return None
    xs = [x for s in segs for x, _ in s]
    ys = [y for s in segs for _, y in s]
    loops = sorted(_chain_loops(segs), key=_shoelace, reverse=True)
    rec = {"bbox_mm": [round(min(xs), 3), round(min(ys), 3), round(max(xs), 3), round(max(ys), 3)],
           "bbox_area_mm2": round((max(xs) - min(xs)) * (max(ys) - min(ys)), 1),
           "segments": len(segs), "closed_loops": len(loops)}
    if loops:
        outer = _shoelace(loops[0])
        # The outer loop must span the film's bbox, or the chaining failed and
        # the "outer" is really a cutout; fall back to the bbox then.
        lx = [p[0] for p in loops[0]]
        ly = [p[1] for p in loops[0]]
        spans = (max(lx) - min(lx)) * (max(ly) - min(ly)) >= 0.98 * rec["bbox_area_mm2"]
        rec["outer_loop_spans_bbox"] = spans
        if spans:
            # Inner loops (CUTOUT on the same film) are subtracted. A loop of
            # ~the outer's own area is the outline drawn twice (BSM's film has
            # it), not a cutout.
            inner = [_shoelace(l) for l in loops[1:] if _shoelace(l) < 0.9 * outer]
            rec["duplicate_outer_loops"] = len(loops) - 1 - len(inner)
            rec["outline_area_mm2"] = round(outer - sum(inner), 1)
            rec["cutout_area_mm2"] = round(sum(inner), 1)
    return rec


# ------------------------------------------------------------------- stats
def refdes_prefix(refdes: str) -> str:
    m = re.match(r"[A-Za-z_]+", refdes)
    return m[0].upper().rstrip("_") if m else "?"


# These designs (Quanta-style) prefix the power section's parts with P — PC,
# PR, PU, PQ, PL, PD, PJ are a power-stage C, R, U, Q, L, D, J. Folded into
# the base class; the raw prefixes stay in ``components_by_prefix``.
_POWER_PREFIX = {"PC": "C", "PR": "R", "PU": "U", "PQ": "Q", "PL": "L", "PD": "D", "PJ": "J"}


def refdes_class(refdes: str) -> str:
    p = refdes_prefix(refdes)
    return _POWER_PREFIX.get(p, p)


_CAP = re.compile(r"^\s*([\d.]+)\s*([PNU])F?\b", re.I)


def cap_value_f(value: str) -> float | None:
    m = _CAP.match(value.replace("μ", "U").replace("µ", "U"))
    if not m:
        return None
    try:
        return float(m[1]) * {"P": 1e-12, "N": 1e-9, "U": 1e-6}[m[2].upper()]
    except ValueError:
        return None


DECAP_MIN_F, DECAP_MAX_F = 1e-9, 1e-6
DIST_BINS_MM = [0, 1, 2, 3, 5, 7.5, 10, 15, 20, 30, 50]


def _dist(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    v = sorted(values)
    q = lambda p: round(v[min(len(v) - 1, int(p * (len(v) - 1) + 0.5))], 2)
    hist = Counter()
    for x in v:
        lo = max(b for b in DIST_BINS_MM if b <= x)
        hist[lo] += 1
    return {"n": len(v), "mean": round(statistics.fmean(v), 2), "p10": q(.10), "p25": q(.25),
            "p50": q(.5), "p75": q(.75), "p90": q(.90), "max": round(v[-1], 2),
            "hist_mm_lower_edge": {str(b): hist.get(b, 0) for b in DIST_BINS_MM}}


def decap_distances(comps: list[dict]) -> dict:
    ics = [c for c in comps if refdes_class(c["refdes"]) == "U"]
    caps = [c for c in comps if refdes_class(c["refdes"]) == "C"
            and (f := cap_value_f(c["value"])) is not None and DECAP_MIN_F <= f <= DECAP_MAX_F]
    any_side, same_side, opposite = [], [], 0
    for c in caps:
        if not ics:
            break
        near = min(ics, key=lambda u: math.dist((c["x_mm"], c["y_mm"]), (u["x_mm"], u["y_mm"])))
        any_side.append(math.dist((c["x_mm"], c["y_mm"]), (near["x_mm"], near["y_mm"])))
        opposite += near["side"] != c["side"]
        same = [u for u in ics if u["side"] == c["side"]]
        if same:
            same_side.append(min(math.dist((c["x_mm"], c["y_mm"]), (u["x_mm"], u["y_mm"]))
                                 for u in same))
    return {"n_ics": len(ics), "n_decap_candidates": len(caps),
            "nearest_ic_any_side_mm": _dist(any_side),
            "nearest_ic_same_side_mm": _dist(same_side),
            "nearest_ic_on_opposite_side": opposite}


def board_stats(comps, area_mm2, tp) -> dict:
    cm2 = area_mm2 / 100.0
    by_cls = Counter(refdes_class(c["refdes"]) for c in comps)
    by_side = Counter(c["side"] for c in comps)
    rec = {
        "components": len(comps),
        "components_by_side": dict(by_side),
        "components_by_class": dict(by_cls.most_common()),
        "components_by_prefix": dict(Counter(refdes_prefix(c["refdes"]) for c in comps).most_common()),
        "density_per_cm2": round(len(comps) / cm2, 3),
        "density_per_cm2_by_class": {k: round(v / cm2, 4) for k, v in by_cls.most_common()},
        "decap_to_ic": decap_distances(comps),
    }
    if tp is not None:
        pins = tp["pins"]
        rec["test_points"] = {
            "n": len(pins), "declared_total": tp["declared_total"],
            "by_side": dict(Counter(p["side"] for p in pins)),
            "per_cm2": round(len(pins) / cm2, 4),
            "per_component": round(len(pins) / len(comps), 4) if comps else None,
            "padstacks": dict(Counter(p["padstack"] for p in pins).most_common(5)),
            "spacing_bins_mil": tp["spacing_bins_mil"],
        }
    return rec


# ------------------------------------------------------------------ boards
_BOARD_KEYS = {
    "component_report": "04_Manufacturing Files/02_Pick and Place/",
    "tp_report": "04_Manufacturing Files/03_Test Point",
    "stackup": "04_Manufacturing Files/07_Stack Up/",
    "artwork": "04_Manufacturing Files/01_PCB manufacturing files/",
}


def discover_boards(repo: str) -> dict[str, dict[str, str]]:
    boards: dict[str, dict[str, str]] = defaultdict(dict)
    for t in _tree(repo):
        p = t["path"]
        if "/01_Electricals/" not in p or p.lower().endswith((".docx", ".pdf")):
            continue
        board = p.split("/01_Electricals/")[0]
        for key, marker in _BOARD_KEYS.items():
            if marker in p:
                if key == "component_report" and not p.lower().endswith((".csv", ".htm")):
                    continue
                if key == "artwork" and not p.lower().endswith(".zip"):
                    continue
                boards[board].setdefault(key, p)
    return {b: f for b, f in boards.items() if "component_report" in f}


def _is_ipc356_netlist(name: str) -> bool:
    """Is this artwork member the IPC-D-356A netlist (``…ipc356a.net``)?"""
    path = Path(name.lower())
    return path.suffix == ".net" and path.stem.endswith("ipc356a")


def mine(xls_python: str | None) -> dict:
    boards_out, seen = [], {}
    for repo in ("ocp-server-catalina-compute-tray", "ocp-server-rmc-tray"):
        for board, files in sorted(discover_boards(repo).items()):
            prov, local = {}, {}
            for key, path in files.items():
                f, digest = fetch(repo, path)
                prov[key] = {"path": path, "sha256": digest}
                local[key] = f
            dedupe_key = prov["component_report"]["sha256"]
            rec = {"id": f"{repo.replace('ocp-server-', '')}:{board}", "repo": repo,
                   "sha": PINS[repo], "board_dir": board, "sources": prov}
            if dedupe_key in seen:
                rec["duplicate_of"] = seen[dedupe_key]
                boards_out.append(rec)
                print(f"[dup ] {rec['id']} == {seen[dedupe_key]}", file=sys.stderr)
                continue
            seen[dedupe_key] = rec["id"]
            comps = parse_component_report(local["component_report"])
            tp = parse_tp_report(local["tp_report"]) if "tp_report" in local else None
            outline = outline_from_artwork(local["artwork"]) if "artwork" in local else None
            if outline:
                # Unit sanity: the component report has no unit header; mils are
                # inferred, and the placements must then land inside the outline.
                ob = outline["bbox_mm"]
                on = [c for c in comps if ob[0] - 1 <= c["x_mm"] <= ob[2] + 1
                      and ob[1] - 1 <= c["y_mm"] <= ob[3] + 1]
                rec["placements_inside_outline_bbox"] = [len(on), len(comps)]
                if len(on) >= 0.5 * len(comps):
                    # Parts parked off the board (unplaced, fixtures, logos) are
                    # in the report but not on the board: they leave the stats.
                    rec["off_board_excluded"] = sorted(
                        c["refdes"] for c in comps if c not in on)
                    comps = on
                else:
                    rec["outline_alignment"] = (
                        "outline film not in the placement frame (offset origin); "
                        "outline area used, no off-board filtering")
            xs = [c["x_mm"] for c in comps]
            ys = [c["y_mm"] for c in comps]
            place_bbox = [min(xs), min(ys), max(xs), max(ys)]
            if outline and "outline_area_mm2" in outline:
                area, area_src = outline["outline_area_mm2"], "outline.art polygon (cutouts subtracted)"
            elif outline:
                area, area_src = outline["bbox_area_mm2"], "outline.art bbox"
            else:
                area = (place_bbox[2] - place_bbox[0]) * (place_bbox[3] - place_bbox[1])
                area_src = "placement bbox (no outline film)"
            rec.update({
                "outline": outline, "area_mm2": round(area, 1), "area_source": area_src,
                "placement_bbox_mm": [round(v, 2) for v in place_bbox],
                "stackup": parse_stackup(local["stackup"], xls_python) if "stackup" in local else None,
                "ipc356_netlist_in_artwork": bool(
                    "artwork" in local and any(_is_ipc356_netlist(n)
                                               for n in zipfile.ZipFile(local["artwork"]).namelist())),
                "stats": board_stats(comps, area, tp),
            })
            boards_out.append(rec)
            print(f"[ok  ] {rec['id']}: {len(comps)} comps, {area:.0f} mm² ({area_src})",
                  file=sys.stderr)
    return {"boards": boards_out, "pooled": pooled(boards_out)}


def pooled(boards: list[dict]) -> dict:
    uniq = [b for b in boards if "duplicate_of" not in b]
    area_cm2 = sum(b["area_mm2"] for b in uniq) / 100
    cls = Counter()
    for b in uniq:
        cls.update(b["stats"]["components_by_class"])
    dens = sorted(b["stats"]["density_per_cm2"] for b in uniq)
    # Pool the per-cap distances back from each board's histogram is lossy, so
    # pool the medians instead and say so; the per-board distributions are exact.
    medians = [b["stats"]["decap_to_ic"]["nearest_ic_any_side_mm"].get("p50") for b in uniq]
    medians = [m for m in medians if m is not None]
    tps = [b["stats"].get("test_points", {}) for b in uniq]
    stack = sorted(
        {(b["stackup"].get("name_layers"), b["stackup"].get("name_thickness_mm"),
          b["stackup"].get("name_material"), b["stackup"].get("sheet_total_mm"),
          b["stackup"].get("plane_layers"), b["id"]) for b in uniq if b.get("stackup")},
        key=lambda r: (r[0] or 0, r[1] or 0))
    return {
        "n_boards": len(uniq), "n_duplicates_dropped": len(boards) - len(uniq),
        "total_components": sum(cls.values()), "total_area_cm2": round(area_cm2, 1),
        "density_per_cm2_pooled": round(sum(cls.values()) / area_cm2, 3),
        "density_per_cm2_per_board": {"min": dens[0], "median": statistics.median(dens), "max": dens[-1]},
        "density_per_cm2_by_class_pooled": {k: round(v / area_cm2, 4) for k, v in cls.most_common()},
        "decap_to_ic_median_of_board_medians_mm": round(statistics.median(medians), 2) if medians else None,
        "decap_to_ic_board_medians_mm": sorted(medians),
        "decap_candidates_total": sum(b["stats"]["decap_to_ic"]["n_decap_candidates"] for b in uniq),
        "test_points_total": sum(t.get("n", 0) for t in tps),
        "test_points_per_cm2_pooled": round(sum(t.get("n", 0) for t in tps) / area_cm2, 4),
        "layer_count_vs_thickness": [
            {"layers": r[0], "thickness_mm_nominal": r[1], "material": r[2],
             "sheet_total_mm": r[3], "plane_layers": r[4], "board": r[5]} for r in stack],
    }


# ------------------------------------------------------------ revision diff
def _film_summary(path: Path) -> dict:
    import warnings

    from gerbonara import GerberFile

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        g = GerberFile.open(path)
    bb = g.bounding_box("mm") if g.objects else None
    kinds = Counter(type(o).__name__ for o in g.objects)
    return {"objects": len(g.objects), "objects_by_kind": dict(sorted(kinds.items())),
            "apertures": len({id(getattr(o, "aperture", None)) for o in g.objects} - {id(None)}),
            "bbox_mm": [round(v, 3) for v in (bb[0] + bb[1])] if bb else None}


_NCT_TOOL = re.compile(
    r"^;T(\d+) Holesize \S+ = ([\d.]+) Tolerance = \S+ (PLATED|NON_PLATED) (MILS|MM)"
    r"(?: Quantity = (\d+))?", re.M)


def _drill_table(path: Path) -> dict:
    """Allegro NC-drill tape header: tool → (diameter, plating, quantity)."""
    tools = {}
    for m in _NCT_TOOL.finditer(path.read_text(errors="replace")):
        d_mm = float(m[2]) * (MIL_TO_MM if m[4] == "MILS" else 1.0)
        key = f"{d_mm:.3f}mm_{'pth' if m[3] == 'PLATED' else 'npth'}"
        tools[key] = tools.get(key, 0) + int(m[5] or 0)
    return dict(sorted(tools.items()))


def _cad_components(path: Path) -> dict[str, dict]:
    """Allegro extract (``.cad``, ``!``-separated): sections, each opened by an
    ``A!`` header row; the component section is the one with ``SYM_X``."""
    lines = path.read_text(errors="replace").splitlines()
    unit = MIL_TO_MM if "!mils!" in lines[1] else 1.0
    comps, cols = {}, []
    for line in lines:
        f = line.split("!")
        if f[0] == "A":
            cols = f[1:]
            continue
        if f[0] != "S" or "SYM_X" not in cols or "REFDES" not in cols:
            continue
        r = dict(zip(cols, f[1:]))
        comps[r["REFDES"]] = {"sym": r.get("SYM_NAME", ""), "pn": r.get("COMP_PART_NUMBER", ""),
                              "bottom": r.get("SYM_MIRROR") == "YES",
                              "rot": float(r.get("SYM_ROTATE") or 0),
                              "x_mm": float(r["SYM_X"]) * unit, "y_mm": float(r["SYM_Y"]) * unit}
    return comps


def _ipc356_nets(path: Path) -> dict[str, int]:
    """IPC-D-356: net name (cols 4-17) → feature count, from 317/327 records."""
    nets = Counter()
    for line in path.read_text(errors="replace").splitlines():
        if line[:3] in ("317", "327", "017", "027"):
            nets[line[3:17].strip()] += 1
    return dict(nets)


def _extract_flat(zp: Path, out: Path) -> None:
    """Unpack ``zp`` and any zip nested in it into ``out`` — names flattened,
    so no archive path can escape ``out``."""
    with zipfile.ZipFile(zp) as z:
        for info in z.infolist():
            name = Path(info.filename).name
            if info.is_dir() or not name:
                continue
            data = z.read(info)
            if name.lower().endswith(".zip"):
                with tempfile.TemporaryDirectory() as td:
                    inner = Path(td) / name
                    inner.write_bytes(data)
                    _extract_flat(inner, out)
            else:
                (out / name).write_bytes(data)


def _film_key(name: str) -> str:
    # EVT: LV_Card-CMP.art; DVT: LV_Card-CMP.ART — same film.
    return name.split("-", 1)[-1].lower()


def revision_diff() -> dict:
    from kicad_mcp.gerber_inspect import inspect_gerbers

    repo = "zaius-barreleye-g2"
    spins = {}
    for spin, path in LV_CARD_SPINS.items():
        zp, digest = fetch(repo, path)
        out = CACHE / repo / PINS[repo] / "_extracted" / spin
        if not out.exists():
            out.mkdir(parents=True)
            _extract_flat(zp, out)
        by_ext = {f.suffix.lower(): f for f in out.iterdir()}
        films = {_film_key(f.name): _film_summary(f)
                 for f in sorted(out.iterdir()) if f.suffix.lower() == ".art"}
        insp = inspect_gerbers(out).to_dict()
        spins[spin] = {
            "source": {"path": path, "sha256": digest},
            "files": sorted(f.name for f in out.iterdir()),
            "films": films,
            "drill_tools": _drill_table(by_ext[".nct"]) if ".nct" in by_ext else None,
            "components": _cad_components(by_ext[".cad"]) if ".cad" in by_ext else {},
            "nets": _ipc356_nets(by_ext[".ipc"]) if ".ipc" in by_ext else {},
            "inspect_gerbers": {
                "copper_layer_count": insp.get("copper_layer_count"),
                "board_outline": insp.get("board_outline"),
                "layers": [{k: l.get(k) for k in ("name", "side", "use", "path")}
                           for l in insp.get("layers", [])],
                "errors": insp.get("errors"), "warnings": insp.get("warnings"),
            },
        }
    a, b = spins["EVT"], spins["DVT"]
    ca, cb = a["components"], b["components"]
    moved, rotated, flipped, repartnumbered, resymboled = [], [], [], [], []
    for r in sorted(set(ca) & set(cb)):
        p, q = ca[r], cb[r]
        d = math.dist((p["x_mm"], p["y_mm"]), (q["x_mm"], q["y_mm"]))
        if d > 0.01:
            moved.append({"refdes": r, "mm": round(d, 3)})
        if p["rot"] != q["rot"]:
            rotated.append(r)
        if p["bottom"] != q["bottom"]:
            flipped.append(r)
        if p["pn"] != q["pn"]:
            repartnumbered.append({"refdes": r, "evt": p["pn"], "dvt": q["pn"]})
        if p["sym"] != q["sym"]:
            resymboled.append({"refdes": r, "evt": p["sym"], "dvt": q["sym"]})
    na, nb = set(a["nets"]), set(b["nets"])
    film_changes = {k: {f: [a["films"][k][f], b["films"][k][f]]
                        for f in ("objects", "apertures", "bbox_mm") if a["films"][k][f] != b["films"][k][f]}
                    for k in sorted(set(a["films"]) & set(b["films"]))}
    diff = {
        "components": {
            "evt": len(ca), "dvt": len(cb),
            "added": sorted(set(cb) - set(ca)), "removed": sorted(set(ca) - set(cb)),
            "moved_gt_0p01mm": sorted(moved, key=lambda m: -m["mm"]),
            "rotated": rotated, "side_flipped": flipped,
            "part_number_changed": repartnumbered, "footprint_changed": resymboled,
        },
        "nets": {"evt": len(na), "dvt": len(nb), "added": sorted(nb - na), "removed": sorted(na - nb)},
        "drill_tools": {"evt": a["drill_tools"], "dvt": b["drill_tools"]},
        "films": {"only_in_evt": sorted(set(a["films"]) - set(b["films"])),
                  "only_in_dvt": sorted(set(b["films"]) - set(a["films"])),
                  "changed": {k: v for k, v in film_changes.items() if v}},
    }
    for spin in spins.values():  # the per-part tables are big; the diff carries them
        spin["n_components"] = len(spin.pop("components"))
        spin["n_nets"] = len(spin.pop("nets"))
    return {"board": "Zaius LV (LOM/VGA) card", "repo": repo, "sha": PINS[repo],
            "license": LICENSE[repo], "spins": spins, "diff_EVT_to_DVT": diff}


# ---------------------------------------------------------------------- main
def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--xls-python", help="python with xlrd, for the .xls stackups")
    ap.add_argument("--revision-diff", action="store_true")
    args = ap.parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if args.revision_diff:
        sys.path.insert(0, str(REPO_ROOT))
        out = OUT_DIR / "revision_diff_lv_card.json"
        text = json.dumps(revision_diff(), indent=1, sort_keys=True)
        out.write_text(text.replace(str(CACHE), "<cache>") + "\n")
        print(out)
        return
    data = mine(args.xls_python)
    data["provenance"] = {
        "generator": "kicad_mcp/scripts/mine_ocp_priors.py",
        "issue": 2297,
        "repos": {r: {"url": f"https://github.com/{ORG}/{r}", "sha": PINS[r], "license": LICENSE[r]}
                  for r in PINS if r != "zaius-barreleye-g2"},
        "attribution": ("Derived from Open Compute Project contributions: OCP Server Catalina "
                        "Compute Tray (ocp-server-catalina-compute-tray @ 890a6fd) and OCP Server "
                        "RMC Tray (ocp-server-rmc-tray @ c80e255), per OWF CLA §2.2."),
        "raw_files_vendored": False,
        "units": "mm; Allegro component reports are in mils (no unit header — inferred, then "
                 "checked against the outline film: placements_inside_outline_bbox)",
        "xls_reader": "xlrd via --xls-python subprocess" if args.xls_python else "none (filename only)",
        "decap_rule": (f"C refdes with a parsed value in [{DECAP_MIN_F:g}, {DECAP_MAX_F:g}] F; distance "
                       "is centre-to-centre to the nearest U refdes"),
    }
    out = OUT_DIR / "priors.json"
    out.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    print(out)


if __name__ == "__main__":
    main()
