"""SR-1802 — the drawn-ink oracle for a wire x caption pair.

``kicad-cli sch export svg`` draws every glyph as stroked <path> polylines inside
``<g class="stroked-text"><desc>TEXT</desc>...</g>``, and every wire as its own
2-point <path>; the enclosing ``<g style="...stroke-width:W...">`` carries the
pen width and linecap=round. So the real shared ink between a wire and a caption
is the area of (wire capsule) n (union of glyph capsules) -- measured, not
estimated from a keep-out box. Same technique as test_1742 / SR-1705's
pwr_flag_glyph_ink, generalised from an ink BBOX to an ink AREA.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import numpy as np

_G_OPEN = re.compile(r'<g style="([^"]*)"[^>]*>')
_STROKED = re.compile(r'<g class="stroked-text"><desc>(.*?)</desc>(.*?)</g>', re.DOTALL)
_PATH = re.compile(r"<path\b([^>]*?)/?>", re.DOTALL)
_RECT = re.compile(r"<rect\b([^>]*?)/?>", re.DOTALL)
_ATTR_STYLE = re.compile(r'style="([^"]*)"', re.DOTALL)
_ATTR_D = re.compile(r'd="([^"]*)"', re.DOTALL)
_NUM = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


def export_svg(sch: Path, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    svg = out_dir / f"{sch.stem}.svg"
    if not svg.is_file():
        subprocess.run(["kicad-cli", "sch", "export", "svg", "--no-background-color",
                        "-o", str(out_dir), str(sch)],
                       check=True, capture_output=True, text=True)
    assert svg.is_file(), svg
    return svg


def _polylines(d_text: str) -> list[np.ndarray]:
    """Every subpath of a KiCad SVG ``d`` as an (n,2) array of mm points."""
    out = []
    for chunk in re.split(r"(?=M)", d_text.strip()):
        if not chunk.strip():
            continue
        nums = [float(v) for v in _NUM.findall(chunk)]
        if len(nums) < 4:
            continue
        pts = np.asarray(nums[: len(nums) // 2 * 2], float).reshape(-1, 2)
        out.append(pts)
    return out


def _pen(style: str, fallback: tuple[float, str]) -> tuple[float, str]:
    """(width, colour) from a style string, falling back per property. KiCad
    puts the pen on the enclosing <g> for most geometry but writes it on the
    ELEMENT for symbol graphics that carry their own width (a Device:C plate is
    0.508 mm on the path, inside a 0.1524 mm group) -- ignoring the override
    under-reads those strokes by 3.3x."""
    w, col = fallback
    mw = re.search(r"stroke-width:([\d.]+)", style)
    mc = re.search(r"stroke:(#[0-9A-Fa-f]{6}|none)", style)
    return (float(mw.group(1)) if mw else w), (mc.group(1) if mc else col)


def parse_svg(svg: Path) -> dict:
    """``{"texts": [{"text", "segs", "w", "color", "bbox"}],
         "paths": [{"segs", "w", "color", "pts"}]}``

    ``segs`` is an (n,2,2) array of drawn line segments (start, end) in mm.
    Per-element ``style`` beats the enclosing ``<g style>``.
    """
    doc = svg.read_text()
    opens = [(m.start(), m.group(1)) for m in _G_OPEN.finditer(doc)]

    def group_style_at(pos: int) -> tuple[float, str]:
        w, col = 0.1524, ""
        for start, st in opens:
            if start > pos:
                break
            w, col = _pen(st, (0.0, ""))
        return w, col

    texts, spans = [], []
    for m in _STROKED.finditer(doc):
        g = group_style_at(m.start())
        by_pen: dict[tuple[float, str], list] = {}
        for pm in _PATH.finditer(m.group(2)):
            attrs = pm.group(1)
            sm = _ATTR_STYLE.search(attrs)
            key = _pen(sm.group(1), g) if sm else g
            dm = _ATTR_D.search(attrs)
            if not dm:
                continue
            for pl in _polylines(dm.group(1)):
                for i in range(len(pl) - 1):
                    by_pen.setdefault(key, []).append([pl[i], pl[i + 1]])
        if not by_pen:
            continue
        # A caption's glyphs are all drawn with one pen; keep the dominant one
        # and fold the rest in (KiCad never mixes pens inside one <desc>).
        key = max(by_pen, key=lambda k: len(by_pen[k]))
        segs = [s for v in by_pen.values() for s in v]
        a = np.asarray(segs, float)
        pts = a.reshape(-1, 2)
        texts.append({"text": m.group(1), "segs": a, "w": key[0], "color": key[1],
                      "pens": {str(k[0]): len(v) for k, v in by_pen.items()},
                      "bbox": (pts[:, 0].min(), pts[:, 1].min(),
                               pts[:, 0].max(), pts[:, 1].max())})
        spans.append((m.start(), m.end()))

    paths = []
    for rm in _RECT.finditer(doc):
        attrs = rm.group(1)
        nums = {k: float(v) for k, v in re.findall(
            r'(?<![a-zA-Z])(x|y|width|height)="([-\d.]+)"', attrs)}
        if len(nums) < 4:
            continue
        sm = _ATTR_STYLE.search(attrs)
        w, col = _pen(sm.group(1), group_style_at(rm.start())) if sm else group_style_at(rm.start())
        x, y, ww, hh = nums["x"], nums["y"], nums["width"], nums["height"]
        c = np.asarray([[x, y], [x + ww, y], [x + ww, y + hh], [x, y + hh], [x, y]], float)
        paths.append({"segs": np.asarray([[c[i], c[i + 1]] for i in range(4)], float),
                      "w": w, "color": col, "pts": c, "rect": True})
    for pm in _PATH.finditer(doc):
        if any(s <= pm.start() < e for s, e in spans):
            continue                                  # a glyph stroke
        attrs = pm.group(1)
        dm = _ATTR_D.search(attrs)
        if not dm:
            continue
        sm = _ATTR_STYLE.search(attrs)
        w, col = _pen(sm.group(1), group_style_at(pm.start())) if sm else group_style_at(pm.start())
        for pl in _polylines(dm.group(1)):
            if len(pl) < 2:
                continue
            segs = np.asarray([[pl[i], pl[i + 1]] for i in range(len(pl) - 1)], float)
            paths.append({"segs": segs, "w": w, "color": col, "pts": pl})
    return {"texts": texts, "paths": paths}


def _dist_to_segs(P: np.ndarray, segs: np.ndarray) -> np.ndarray:
    """Min distance from each of P (m,2) to the segment set segs (n,2,2)."""
    A, B = segs[:, 0, :], segs[:, 1, :]
    AB = B - A                                        # (n,2)
    L2 = (AB ** 2).sum(1)
    L2 = np.where(L2 <= 0, 1e-12, L2)
    out = np.full(len(P), np.inf)
    step = max(1, int(4e6 // max(1, len(segs))))
    for i in range(0, len(P), step):
        Q = P[i:i + step]                             # (k,2)
        AP = Q[:, None, :] - A[None, :, :]             # (k,n,2)
        t = np.clip((AP * AB[None, :, :]).sum(2) / L2[None, :], 0.0, 1.0)
        proj = A[None, :, :] + t[:, :, None] * AB[None, :, :]
        d = np.sqrt(((Q[:, None, :] - proj) ** 2).sum(2))
        out[i:i + step] = d.min(1)
    return out


def shared_ink(seg_a: np.ndarray, w_a: float, segs_b: np.ndarray, w_b: float,
               pitch: float = 0.004) -> dict:
    """Area (mm^2) of (capsules around seg_a, width w_a) n (capsules around
    segs_b, width w_b), plus the centreline-to-ink gap and the pen clearance."""
    ra, rb = w_a / 2.0, w_b / 2.0
    ab = np.concatenate([seg_a.reshape(-1, 2), segs_b.reshape(-1, 2)])
    del ab
    ax0 = min(seg_a[:, 0, 0].min(), seg_a[:, 1, 0].min()) - ra
    ax1 = max(seg_a[:, 0, 0].max(), seg_a[:, 1, 0].max()) + ra
    ay0 = min(seg_a[:, 0, 1].min(), seg_a[:, 1, 1].min()) - ra
    ay1 = max(seg_a[:, 0, 1].max(), seg_a[:, 1, 1].max()) + ra
    bp = segs_b.reshape(-1, 2)
    bx0, by0 = bp[:, 0].min() - rb, bp[:, 1].min() - rb
    bx1, by1 = bp[:, 0].max() + rb, bp[:, 1].max() + rb
    x0, y0 = max(ax0, bx0), max(ay0, by0)
    x1, y1 = min(ax1, bx1), min(ay1, by1)
    # gap between the two INK sets (negative-free): centreline distance
    pa = seg_a.reshape(-1, 2)
    d_centre = float(min(_dist_to_segs(pa, segs_b).min(),
                         _dist_to_segs(bp, seg_a).min()))
    # a finer probe of the true minimum: sample seg_a densely
    n = max(2, int(np.hypot(*(seg_a[0, 1] - seg_a[0, 0])) / 0.002))
    t = np.linspace(0, 1, n)[:, None]
    dense = seg_a[0, 0] + t * (seg_a[0, 1] - seg_a[0, 0])
    d_centre = min(d_centre, float(_dist_to_segs(dense, segs_b).min()))
    clearance = d_centre - ra - rb
    if x1 <= x0 or y1 <= y0:
        return {"ink_mm2": 0.0, "centreline_gap_mm": round(d_centre, 4),
                "pen_clearance_mm": round(clearance, 4), "boxes_disjoint": True}
    xs = np.arange(x0 + pitch / 2, x1, pitch)
    ys = np.arange(y0 + pitch / 2, y1, pitch)
    if len(xs) == 0 or len(ys) == 0:
        return {"ink_mm2": 0.0, "centreline_gap_mm": round(d_centre, 4),
                "pen_clearance_mm": round(clearance, 4), "boxes_disjoint": True}
    X, Y = np.meshgrid(xs, ys)
    P = np.column_stack([X.ravel(), Y.ravel()])
    in_a = _dist_to_segs(P, seg_a) <= ra
    if not in_a.any():
        return {"ink_mm2": 0.0, "centreline_gap_mm": round(d_centre, 4),
                "pen_clearance_mm": round(clearance, 4), "boxes_disjoint": False}
    Q = P[in_a]
    in_b = _dist_to_segs(Q, segs_b) <= rb
    return {"ink_mm2": round(float(in_b.sum()) * pitch * pitch, 5),
            "centreline_gap_mm": round(d_centre, 4),
            "pen_clearance_mm": round(clearance, 4),
            "boxes_disjoint": False,
            "wire_ink_in_window_mm2": round(float(in_a.sum()) * pitch * pitch, 5)}


def sch_wires(sch: Path) -> list[tuple[float, float, float, float]]:
    txt = sch.read_text()
    return [(float(a), float(b), float(c), float(d)) for a, b, c, d in re.findall(
        r"\(wire\s*\(pts\s*\(xy (-?[\d.]+) (-?[\d.]+)\)\s*\(xy (-?[\d.]+) (-?[\d.]+)\)",
        txt)]
