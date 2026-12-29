"""SR-2589 — the assembly drawing and the fabrication drawing.

A fab bundle carried a picture of every layer and nothing an assembler or a
board shop reads first. This module makes the two drawings as PDF:

``assembly``
    One page per POPULATED side — ``assembly_top.pdf`` / ``assembly_bottom.pdf``
    (the bottom mirrored, i.e. seen from the bottom): the side's Fab layer
    (component outlines, pin-1 marks), every reference designator, pad
    outlines with their numbers, and the board outline. Do-not-populate
    parts are crossed out and listed.
``fab``
    ``fab_drawing.pdf``: the board outline with overall dimensions, every
    hole at true size, the drill table, the stackup, the surface finish and
    the as-designed minimums; with ``fab_profile`` named, that fab's floors
    beside them.

**KiCad draws both.** The board is copied to a scratch directory, the copy
is annotated (:func:`annotate_for_assembly`, :func:`annotate_for_fab`) and
``kicad-cli pcb export pdf`` plots it. The numbers on the fab drawing are
KiCad's too: board size, minimums and the drill table come from ``kicad-cli
pcb export stats``, hole positions from the Excellon file ``kicad-cli pcb
export drill`` writes. The source board is never written to.

Two things the copy changes, and why:

* **A footprint that shows no reference on its Fab layer gets one.** KiCad's
  library footprints carry a ``${REFERENCE}`` text on ``F.Fab``, and since
  SR-2608 so does every footprint ``build_project`` emits
  (:mod:`kicad_mcp.authoring.pcb.fab_layer`); boards emitted before that, or
  drawn elsewhere, may name no part on Fab. ``refs_added`` lists the
  footprints that needed it — empty on a freshly built board.
* **DNP is the union of the board's and the schematic's.** ``kicad-cli pcb
  export pos --exclude-dnp`` reads the FOOTPRINT's ``dnp`` attribute and the
  BOM reads the SYMBOL's; a board that was not updated from its schematic
  disagrees with it silently. A part either source calls DNP is crossed out
  here, and ``dnp["disagree"]`` names the parts the two sources differ on.

Each drawing is checked from a second, SVG plot of the same annotated board
(KiCad writes every text as a ``<desc>``): on an assembly side every
footprint's reference must appear, and a populated part's exactly once.
"""
from __future__ import annotations

import csv
import json
import math
import re
import shutil
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from silkrein.core import sexpr
from silkrein.core.arc_geometry import arc_circle
from silkrein.core.cli import KiCadCli
from silkrein.core.rendering import _FP_AT, _FP_PT, _FP_REF, _FP_SIZE, _sexpr_children
from silkrein.core.unrun_check import TOOL_FAILURES, mark

KINDS: tuple[str, ...] = ("assembly", "fab")

_SIDES = {"top": "F", "bottom": "B"}
_NOTE_LAYER = "Cmts.User"
_NOTE_LAYER_DECL = '\t\t(19 "Cmts.User" user "User.Comments")\n'
_HIDDEN = re.compile(r"\(hide\s+yes\)|\shide[\s)]")
_ATTR = re.compile(r"\(attr\b([^)]*)\)")
_LAYER = re.compile(r'\(layer\s+"([^"]+)"')
_STR = r'"((?:[^"\\]|\\.)*)"'
_FP_USER_TEXT = re.compile(r"\(fp_text\s+user\s+" + _STR)
_DESC = re.compile(r"<desc>([^<]*)</desc>")


_q = sexpr.quote                # the shared KiCad string writer (SR-3518)


def _f(v: float) -> str:
    return f"{v:.4f}".rstrip("0").rstrip(".")


# --- reading the board -------------------------------------------------------


def _top(text: str):
    return _sexpr_children(text, text.index("("), len(text))


def read_footprints(text: str) -> list[dict]:
    """Per footprint of a ``.kicad_pcb``: ``ref``, ``side`` (``"F"``/``"B"``),
    its text span, ``(x, y, rot)``, whether it is DNP, whether its Fab layer
    shows the reference, and the local-frame box of its Fab art (pads when it
    has none)."""
    out = []
    for head, a, b in _top(text):
        if head != "footprint":
            continue
        own_layer = _LAYER.search(text, a, b)
        side = "B" if own_layer and own_layer.group(1) == "B.Cu" else "F"
        fab = f"{side}.Fab"
        at = _FP_AT.search(text, a, b)
        ref = _FP_REF.search(text, a, b)
        shown, dnp, attr_span = False, False, None
        fab_pts: list[tuple[float, float]] = []
        pad_pts: list[tuple[float, float]] = []
        for h, c, d in _sexpr_children(text, a, b):
            item = text[c:d]
            if h == "attr":
                attr_span = (c, d)
                dnp = "dnp" in re.findall(r"[\w]+", item)[1:]
            elif h == "property" and item.startswith('(property "Reference"'):
                lay = _LAYER.search(item)
                shown |= bool(lay and lay.group(1) == fab
                              and not _HIDDEN.search(item))
            elif h == "fp_text":
                m = _FP_USER_TEXT.match(item)
                lay = _LAYER.search(item)
                shown |= bool(m and "${REFERENCE}" in m.group(1) and lay
                              and lay.group(1) == fab and not _HIDDEN.search(item))
            elif h.startswith("fp_") and f'"{fab}"' in item:
                fab_pts += [(float(x), float(y)) for x, y in _FP_PT.findall(item)]
            elif h == "pad":
                pa, sz = _FP_AT.search(item), _FP_SIZE.search(item)
                if pa and sz:
                    px, py = float(pa.group(1)), float(pa.group(2))
                    hw, hh = float(sz.group(1)) / 2, float(sz.group(2)) / 2
                    pad_pts += [(px - hw, py - hh), (px + hw, py + hh)]
        pts = fab_pts or pad_pts or [(-0.5, -0.5), (0.5, 0.5)]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        out.append({
            "ref": ref.group(1) if ref else "",
            "side": side, "span": (a, b), "attr_span": attr_span,
            "at": (float(at.group(1)), float(at.group(2)),
                   float(at.group(3) or 0)) if at else (0.0, 0.0, 0.0),
            "dnp": dnp, "ref_on_fab": shown, "fab_art": bool(fab_pts),
            "pads": len(pad_pts) // 2,
            "box": (min(xs), min(ys), max(xs), max(ys)),
        })
    return out


def _arc_box(s, m, e) -> list[tuple[float, float]]:
    """Points bounding the arc through start ``s``, mid ``m``, end ``e``: the
    three given plus every axis extreme of its circle that lies on the arc."""
    arc = arc_circle(s, m, e)
    if arc is None:
        return [s, m, e]
    # start == end is the whole circle (SR-3346): all four extremes are on it
    return [s, m, e, *arc.axis_extremes()]


def _graphic_points(item: str, head: str) -> list[tuple[float, float]]:
    named = {m.group(1): (float(m.group(2)), float(m.group(3))) for m in re.finditer(
        r"\((start|end|center|mid)\s+(-?[\d.]+)\s+(-?[\d.]+)\)", item)}
    kind = head.split("_", 1)[1]
    if kind == "circle" and {"center", "end"} <= set(named):
        (cx, cy), (ex, ey) = named["center"], named["end"]
        r = math.hypot(ex - cx, ey - cy)
        return [(cx - r, cy - r), (cx + r, cy + r)]
    if kind == "arc" and {"start", "mid", "end"} <= set(named):
        return _arc_box(named["start"], named["mid"], named["end"])
    return [(float(x), float(y)) for x, y in _FP_PT.findall(item)]


def outline_box(text: str) -> tuple[float, float, float, float] | None:
    """Board-frame bounding box (mm) of everything on ``Edge.Cuts`` — board
    graphics and footprint graphics — or ``None`` for a board with no outline."""
    pts: list[tuple[float, float]] = []
    for head, a, b in _top(text):
        if head.startswith("gr_") and '"Edge.Cuts"' in text[a:b]:
            pts += _graphic_points(text[a:b], head)
        elif head == "footprint" and '"Edge.Cuts"' in text[a:b]:
            at = _FP_AT.search(text, a, b)
            fx, fy, rot = (float(at.group(1)), float(at.group(2)),
                           float(at.group(3) or 0)) if at else (0.0, 0.0, 0.0)
            co, si = math.cos(math.radians(rot)), math.sin(math.radians(rot))
            for h, c, d in _sexpr_children(text, a, b):
                if h.startswith("fp_") and '"Edge.Cuts"' in text[c:d]:
                    pts += [(fx + x * co + y * si, fy - x * si + y * co)
                            for x, y in _graphic_points(text[c:d], h)]
    if not pts:
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _content_box(text: str, fps: list[dict]) -> tuple[float, float, float, float]:
    """The outline box grown to cover every footprint's Fab art (a connector
    may overhang the board edge); footprints alone when there is no outline."""
    xs: list[float] = []
    ys: list[float] = []
    box = outline_box(text)
    if box:
        xs += [box[0], box[2]]
        ys += [box[1], box[3]]
    for f in fps:
        fx, fy, rot = f["at"]
        co, si = math.cos(math.radians(rot)), math.sin(math.radians(rot))
        x0, y0, x1, y1 = f["box"]
        for x, y in ((x0, y0), (x0, y1), (x1, y0), (x1, y1)):
            xs.append(fx + x * co + y * si)
            ys.append(fy - x * si + y * co)
    if not xs:
        return 0.0, 0.0, 100.0, 100.0
    return min(xs), min(ys), max(xs), max(ys)


def read_stackup(text: str) -> dict:
    """The board's stored stackup: ``layers`` (name, type, material,
    thickness_mm), ``copper_finish``, ``copper_layers`` and
    ``thickness_mm`` from ``(general (thickness …))``."""
    out: dict[str, Any] = {"layers": [], "copper_finish": None,
                           "copper_layers": 0, "thickness_mm": None}
    for head, a, b in _top(text):
        if head == "general":
            m = re.search(r"\(thickness\s+(-?[\d.]+)\)", text[a:b])
            out["thickness_mm"] = float(m.group(1)) if m else None
        elif head == "layers":
            out["copper_layers"] = len(re.findall(r'"[^"]*\.Cu"', text[a:b]))
        elif head == "setup":
            for h, c, d in _sexpr_children(text, a, b):
                if h != "stackup":
                    continue
                for h2, e, f in _sexpr_children(text, c, d):
                    item = text[e:f]
                    if h2 == "copper_finish":
                        m = re.match(r"\(copper_finish\s+" + _STR, item)
                        finish = m.group(1) if m else None
                        out["copper_finish"] = (
                            finish if finish and finish.lower() != "none" else None)
                    elif h2 == "layer":
                        def val(key, _item=item):
                            m = re.search(r"\(" + key + r"\s+(?:" + _STR
                                          + r"|(-?[\d.]+))", _item)
                            return (m.group(1) or m.group(2)) if m else None
                        name = re.match(r"\(layer\s+" + _STR, item)
                        th = val("thickness")
                        out["layers"].append({
                            "name": name.group(1) if name else "?",
                            "type": val("type"), "material": val("material"),
                            "thickness_mm": float(th) if th else None})
    return out


def read_excellon(path: Path) -> list[dict]:
    """Hits of a KiCad Excellon file (metric, decimal, absolute) in BOARD
    coordinates: ``{d, x, y}`` for a round hole, plus ``x2, y2`` for a slot."""
    tools: dict[str, float] = {}
    hits: list[dict] = []
    cur, x, y = None, 0.0, 0.0
    num = r"(-?\d*\.?\d+)"
    for raw in path.read_text(errors="replace").splitlines():
        line = raw.strip()
        m = re.match(r"(T\d+)C" + num, line)
        if m:
            tools[m.group(1)] = float(m.group(2))
            continue
        if re.fullmatch(r"T\d+", line):
            cur = line
            continue
        if cur not in tools or not line.startswith(("X", "Y")):
            continue
        ends = []
        for part in line.split("G85"):
            mx, my = re.search("X" + num, part), re.search("Y" + num, part)
            x = float(mx.group(1)) if mx else x
            y = float(my.group(1)) if my else y
            ends.append((x, -y))
        hit = {"d": tools[cur], "x": ends[0][0], "y": ends[0][1]}
        if len(ends) > 1:
            hit.update(x2=ends[1][0], y2=ends[1][1])
        hits.append(hit)
    return hits


# --- writing the annotated copy ---------------------------------------------


def _text(s: str, x: float, y: float, h: float, *, layer: str = _NOTE_LAYER,
          mirror: bool = False, justify: str = "left") -> str:
    just = " ".join(j for j in (justify, "top", "mirror" if mirror else "") if j)
    return (f"\t(gr_text {_q(s)}\n\t\t(at {_f(x)} {_f(y)} 0)\n"
            f'\t\t(layer "{layer}")\n'
            f"\t\t(effects (font (size {_f(h)} {_f(h)}) (thickness {_f(h * 0.14)}))"
            f" (justify {just}))\n\t)\n")


def _line(x1, y1, x2, y2, w: float = 0.1, layer: str = _NOTE_LAYER) -> str:
    return (f"\t(gr_line (start {_f(x1)} {_f(y1)}) (end {_f(x2)} {_f(y2)})"
            f" (stroke (width {_f(w)}) (type solid)) (layer \"{layer}\"))\n")


def _circle(x, y, r, w: float = 0.05, layer: str = _NOTE_LAYER) -> str:
    return (f"\t(gr_circle (center {_f(x)} {_f(y)}) (end {_f(x + r)} {_f(y)})"
            f" (stroke (width {_f(w)}) (type solid)) (fill no)"
            f" (layer \"{layer}\"))\n")


def _with_additions(text: str, additions: str) -> str:
    """``text`` with ``additions`` appended as top-level items and the note
    layer declared when the board's layer table lacks it."""
    for head, a, b in _top(text):
        if head == "layers" and f'"{_NOTE_LAYER}"' not in text[a:b]:
            close = text.rindex(")", a, b)
            line_start = text.rfind("\n", a, close) + 1
            text = text[:line_start] + _NOTE_LAYER_DECL + text[line_start:]
            break
    end = text.rstrip().rfind(")")
    return text[:end] + additions + ")\n"


def _text_height(box: tuple[float, float, float, float]) -> float:
    span = max(box[2] - box[0], box[3] - box[1])
    return min(4.0, max(1.2, span / 45.0))


def annotate_for_assembly(text: str, side: str, name: str,
                          dnp_refs: Iterable[str]) -> tuple[str, dict]:
    """The board text prepared for one side's assembly plot (``side`` is
    ``"F"`` or ``"B"``): references added to footprints whose Fab layer shows
    none, ``dnp`` set on every footprint in ``dnp_refs``, a title and a
    legend under the board. Returns ``(text, {refs, refs_added, dnp})``."""
    dnp_refs = set(dnp_refs)
    fps = read_footprints(text)
    fab = f"{side}.Fab"
    edits: list[tuple[int, int, str]] = []
    added: list[str] = []
    for fp in fps:
        a, b = fp["span"]
        if fp["ref"] in dnp_refs and not fp["dnp"]:
            if fp["attr_span"]:
                c = fp["attr_span"][1] - 1
                edits.append((c, c, " dnp"))
            else:
                edits.append((b - 1, b - 1, "\t(attr dnp)\n\t"))
        if fp["side"] != side or fp["ref_on_fab"] or not fp["ref"]:
            continue
        x0, y0, x1, y1 = fp["box"]
        w, h = x1 - x0, y1 - y0
        tall = h > w
        long_, short = max(w, h), min(w, h)
        size = max(0.3, min(1.0, short * 0.6,
                            long_ / (0.85 * max(len(fp["ref"]), 2))))
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if fp["fab_art"] or fp["pads"] > 2:
            angle = (fp["at"][2] + (90 if tall else 0)) % 360
        else:
            # A two-pad part with no body outline: the box is the two pads,
            # which the plot sketches with their numbers. Put the reference
            # beside them rather than across them.
            size = max(size, 0.6)
            angle = fp["at"][2] % 360
            cy = y0 - 0.9 * size
        mirror = " (justify mirror)" if side == "B" else ""
        edits.append((b - 1, b - 1, (
            f'\t(fp_text user "${{REFERENCE}}"\n'
            f"\t\t\t(at {_f(cx)} {_f(cy)} {_f(angle)})\n"
            f'\t\t\t(layer "{fab}")\n'
            f"\t\t\t(effects (font (size {_f(size)} {_f(size)})"
            f" (thickness {_f(size * 0.15)})){mirror})\n\t\t)\n\t")))
        added.append(fp["ref"])
    for a, b, new in sorted(edits, reverse=True):
        text = text[:a] + new + text[b:]

    on_side = [f for f in fps if f["side"] == side and f["ref"]]
    dnp_here = sorted({f["ref"] for f in on_side
                       if f["dnp"] or f["ref"] in dnp_refs}, key=_ref_key)
    box = _content_box(text, fps)
    t = _text_height(box)
    # ~0.75 em per stroke-font character: wrap the legend to the board's width
    chars = max(40, int((box[2] - box[0]) / (0.8 * t * 0.75)))
    view = ("TOP SIDE — viewed from the top" if side == "F"
            else "BOTTOM SIDE — viewed from the bottom (mirrored)")
    count = (f"{len(on_side)} components on this side, "
             f"{len(on_side) - len(dnp_here)} to populate. "
             "Pad outlines carry pad numbers; pad 1 marks pin 1 / cathode.")
    lines = [f"{name} — ASSEMBLY DRAWING — {view}", count,
             ("DO NOT POPULATE (crossed out): " + ", ".join(dnp_here))
             if dnp_here else "No do-not-populate parts on this side."]
    # A mirrored plot flips X about the page: anchor at the right edge with
    # mirrored text so the block reads left to right under the board.
    x = box[2] if side == "B" else box[0]
    notes, y = "", box[3] + 1.5 * t
    for s in lines:
        wrapped = _wrap(s, chars)
        notes += _text(wrapped, x, y, t * 0.8, mirror=side == "B")
        y += (wrapped.count("\n") + 1) * 1.4 * t + 0.5 * t
    return _with_additions(text, notes), {
        "refs": sorted((f["ref"] for f in on_side), key=_ref_key),
        "refs_added": sorted(added, key=_ref_key), "dnp": dnp_here}


def _wrap(s: str, width: int) -> str:
    out, line = [], ""
    for word in s.split(" "):
        if line and len(line) + 1 + len(word) > width:
            out.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    return "\n".join([*out, line])


def _ref_key(ref: str):
    m = re.match(r"([^\d]*)(\d*)(.*)", ref)
    return (m.group(1), int(m.group(2) or 0), m.group(3))


def _mm(value: Any) -> float | None:
    """``"0.3000 mm"`` → ``0.3``. KiCad reports a minimum it has nothing to
    take over (min drill of a board with no holes) as INT_MAX nanometres,
    2147.48 mm; that is ``None`` here, not a dimension."""
    m = re.match(r"\s*(-?[\d.]+)", str(value))
    v = float(m.group(1)) if m else None
    return None if v is None or v >= 2147.0 else v


def fab_notes(stats: dict, stackup: dict, profile: Any | None) -> dict:
    """Everything the fab drawing states, as data: board size and thickness,
    the drill table (KiCad's), the stackup, the finish, the as-designed
    minimums and — with a fab profile — that fab's floors and which minimums
    sit under them."""
    board = stats.get("board", {})
    drill = [{
        "count": int(row.get("count", 0)), "shape": row.get("shape"),
        "x_mm": _mm(row.get("x_size")), "y_mm": _mm(row.get("y_size")),
        "plated": bool(row.get("plated")), "source": row.get("source"),
        "start_layer": row.get("start_layer"), "stop_layer": row.get("stop_layer"),
    } for row in stats.get("drill_holes", [])]
    mins = {"track_width_mm": _mm(board.get("min_track_width")),
            "clearance_mm": _mm(board.get("min_track_clearance")),
            "drill_mm": _mm(board.get("min_drill_diameter"))}
    out: dict[str, Any] = {
        "width_mm": _mm(board.get("width")), "height_mm": _mm(board.get("height")),
        "thickness_mm": _mm(board.get("board_thickness")) or stackup["thickness_mm"],
        "copper_layers": stackup["copper_layers"],
        "copper_finish": stackup["copper_finish"],
        "stackup": stackup["layers"], "minimums": mins,
        "drill_table": drill, "hole_count": sum(r["count"] for r in drill),
        "fab_profile": None, "below_fab_floor": [],
    }
    if profile is not None:
        floors = {"track_width_mm": profile.min_track_width_mm,
                  "clearance_mm": profile.min_clearance_mm,
                  "drill_mm": min(profile.min_via_drill_mm, profile.min_hole_mm)}
        out["fab_profile"] = {"key": profile.key, "name": profile.display_name,
                              "floors": floors,
                              "min_annular_ring_mm": profile.min_annular_ring_mm,
                              "min_pth_annular_ring_mm": profile.min_pth_annular_ring_mm,
                              "copper_weight_oz": profile.copper_weight_oz}
        out["below_fab_floor"] = [
            f"{k.removesuffix('_mm').replace('_', ' ')} {mins[k]:g} mm is under "
            f"{profile.display_name}'s {floors[k]:g} mm"
            for k in floors if mins[k] is not None and mins[k] < floors[k] - 1e-9]
    return out


def annotate_for_fab(text: str, name: str, notes: dict,
                     holes: list[dict]) -> tuple[str, list[str]]:
    """The board text prepared for the fab-drawing plot: overall dimensions on
    the outline, every hole at true size, and under the board the drill table,
    the stackup and the notes. Returns ``(text, strings)`` where ``strings``
    are texts the plot must contain (the title and both dimensions)."""
    box = outline_box(text) or _content_box(text, read_footprints(text))
    x0, y0, x1, y1 = box
    t = _text_height(box)
    w_mm = notes["width_mm"] if notes["width_mm"] is not None else x1 - x0
    h_mm = notes["height_mm"] if notes["height_mm"] is not None else y1 - y0
    w_txt, h_txt = f"{w_mm:.2f} mm", f"{h_mm:.2f} mm"
    # holes, true size
    add: list[str] = [
        _line(hit["x"], hit["y"], hit["x2"], hit["y2"], hit["d"]) if "x2" in hit
        else _circle(hit["x"], hit["y"], hit["d"] / 2) for hit in holes]
    add += _dimension_graphics(box, t, w_txt, h_txt)

    # under the board: drill table with the notes beneath it, stackup beside
    row = 1.7 * t
    top = y1 + 2.5 * t
    title = f"{name} — FABRICATION DRAWING"
    add.append(_text(title, x0, top, 1.2 * t))
    top += 2.6 * t

    def table(x: float, heading: str, cols: list[tuple[str, float]],
              rows: list[list[str]]) -> tuple[float, float]:
        """Draw a table at ``x``; returns its right edge and its bottom."""
        add.append(_text(heading, x, top, t))
        yy = top + row * 1.2
        cx = x
        for label, width in cols:
            add.append(_text(label, cx, yy, 0.8 * t))
            cx += width * t
        add.append(_line(x, yy + row * 0.85, cx, yy + row * 0.85))
        for i, r in enumerate(rows):
            cx = x
            for cell, (_, width) in zip(r, cols, strict=True):
                add.append(_text(cell, cx, yy + row * (i + 1.1), 0.8 * t))
                cx += width * t
        return cx, yy + row * (len(rows) + 1.1)

    def size(r: dict) -> str:
        if r["shape"] == "Round" or r["x_mm"] == r["y_mm"]:
            return f"{r['x_mm']:.3f}"
        return f"{r['x_mm']:.3f} x {r['y_mm']:.3f}"

    drill_rows = [[str(r["count"]), str(r["shape"]), size(r),
                   "PTH" if r["plated"] else "NPTH", str(r["source"]),
                   f"{r['start_layer']} - {r['stop_layer']}"]
                  for r in notes["drill_table"]]
    drill_rows.append([str(notes["hole_count"]), "total", "", "", "", ""])
    right, bottom = table(x0, "DRILL TABLE (finished sizes, mm)",
                          [("Count", 6), ("Shape", 6), ("Size", 12),
                           ("Plating", 7), ("Type", 5), ("Layers", 11)],
                          drill_rows)
    if notes["stackup"]:
        stack_rows = [[s["name"], str(s["type"] or ""), str(s["material"] or ""),
                       f"{s['thickness_mm']:.3f}" if s["thickness_mm"] is not None
                       else ""] for s in notes["stackup"]]
    else:
        stack_rows = [["(no stackup stored in the board file)", "", "", ""]]
    table(right + 4 * t, f"STACKUP ({notes['copper_layers']} copper layers)",
          [("Layer", 11), ("Type", 14), ("Material", 8), ("mm", 5)], stack_rows)

    yy = bottom + row
    add.append(_text("NOTES", x0, yy, t))
    yy += row * 1.2
    for s in _note_lines(notes, w_txt, h_txt):
        wrapped = _wrap(s, 72)
        add.append(_text(wrapped, x0, yy, 0.8 * t))
        yy += row * (wrapped.count("\n") + 1) * 0.95 + 0.3 * t
    return _with_additions(text, "".join(add)), [title, w_txt, h_txt]


def _dimension_graphics(box, t: float, w_txt: str, h_txt: str) -> list[str]:
    """Overall dimensions: width above the outline box, height to its left."""
    x0, y0, x1, y1 = box
    gap, arrow = 2.2 * t, 0.6 * t
    dy, dx = y0 - gap, x0 - gap
    return [_line(x0, y0 - 0.3 * t, x0, dy - 0.5 * t),
            _line(x1, y0 - 0.3 * t, x1, dy - 0.5 * t),
            _line(x0, dy, x1, dy),
            _line(x0, dy, x0 + arrow, dy - arrow / 3),
            _line(x0, dy, x0 + arrow, dy + arrow / 3),
            _line(x1, dy, x1 - arrow, dy - arrow / 3),
            _line(x1, dy, x1 - arrow, dy + arrow / 3),
            _text(w_txt, (x0 + x1) / 2, dy - 1.3 * t, t, justify=""),
            _line(x0 - 0.3 * t, y0, dx - 0.5 * t, y0),
            _line(x0 - 0.3 * t, y1, dx - 0.5 * t, y1),
            _line(dx, y0, dx, y1),
            _line(dx, y0, dx - arrow / 3, y0 + arrow),
            _line(dx, y0, dx + arrow / 3, y0 + arrow),
            _line(dx, y1, dx - arrow / 3, y1 - arrow),
            _line(dx, y1, dx + arrow / 3, y1 - arrow),
            _text(h_txt, dx - 0.6 * t, (y0 + y1) / 2 - t / 2, t, justify="right")]


def _note_lines(notes: dict, w_txt: str, h_txt: str) -> list[str]:
    """The numbered notes of the fab drawing."""
    mins = notes["minimums"]

    def mm(v) -> str:
        return "n/a" if v is None else f"{v:.3f} mm"

    finish = (notes["copper_finish"]
              or "not stored in the board file — state it on the order")
    outline = (f"1. Board outline {w_txt} x {h_txt}; finished thickness "
               f"{mm(notes['thickness_mm'])}.")
    designed = (f"3. As designed: min track {mm(mins['track_width_mm'])}, min "
                f"clearance {mm(mins['clearance_mm'])}, min drill "
                f"{mm(mins['drill_mm'])}.")
    lines = [outline, f"2. Surface finish: {finish}.", designed]
    prof = notes["fab_profile"]
    if prof:
        fl = prof["floors"]
        pth = prof.get("min_pth_annular_ring_mm")
        pth = f" ({mm(pth)} round a component hole)" if pth else ""
        lines.append(
            f"4. Fabricator: {prof['name']} — floors: track "
            f"{mm(fl['track_width_mm'])}, clearance {mm(fl['clearance_mm'])}, "
            f"drill {mm(fl['drill_mm'])}, annular ring "
            f"{mm(prof['min_annular_ring_mm'])}{pth}; {prof['copper_weight_oz']:g} oz copper.")
        lines += [f"   UNDER THE FLOOR: {s}." for s in notes["below_fab_floor"]]
    else:
        lines.append("4. No fabricator profile named for this drawing.")
    lines.append("5. Circles on the outline are the holes at true size. "
                 "Not to scale; dimensions in mm.")
    return lines


# --- plotting ----------------------------------------------------------------


def _stage(pcb: Path, work: Path, tag: str, text: str) -> Path:
    d = work / tag
    d.mkdir(parents=True, exist_ok=True)
    dst = d / pcb.name
    dst.write_text(text, encoding="utf-8")
    pro = pcb.with_suffix(".kicad_pro")
    if pro.is_file():
        shutil.copy(pro, d / pro.name)
    return dst


def _plot_error(fmt: str, res) -> str:
    return (f"kicad-cli pcb export {fmt} failed (rc={res.returncode}): "
            f"{res.stderr.strip()[:300]}")


def _plot(cli: KiCadCli, board: Path, out_pdf: Path, layers: str,
          *flags: str, pdf_only: tuple[str, ...] = ()) -> tuple[bool, str, list[str]]:
    """Plot ``board`` to ``out_pdf`` and, with the same flags, to an SVG whose
    ``<desc>`` texts are returned. ``(ok, error, texts)``. ``pdf_only`` flags
    are ones ``kicad-cli pcb export svg`` does not have."""
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    common = ["--mode-single", "--layers", layers, "--black-and-white", *flags]
    res = cli._run("pcb", "export", "pdf", str(board), "-o", str(out_pdf),
                   "--scale", "0", *pdf_only, *common)
    if not res.ok or not out_pdf.is_file():
        return False, _plot_error("pdf", res), []
    svg = board.with_suffix(".check.svg")
    res = cli._run("pcb", "export", "svg", str(board), "-o", str(svg),
                   "--exclude-drawing-sheet", "--fit-page-to-board", *common)
    if not res.ok or not svg.is_file():
        return False, _plot_error("svg", res), []
    return True, "", _DESC.findall(svg.read_text(errors="replace"))


def schematic_dnp(cli: KiCadCli, sch: Path | None, work: Path) -> list[str] | None:
    """References the schematic marks DNP, via ``kicad-cli sch export bom`` —
    the source the fab bundle's BOM uses. ``None`` when it cannot be read."""
    if sch is None or not Path(sch).is_file():
        return None
    out = work / "dnp.csv"
    res = cli._run("sch", "export", "bom", str(sch), "-o", str(out),
                   "--fields", "Reference,${DNP}", "--labels", "Ref,DNP")
    if not res.ok or not out.is_file():
        return None
    with out.open(newline="") as fh:
        rows = list(csv.reader(fh))
    return sorted({r[0] for r in rows[1:] if len(r) > 1 and r[1].strip()},
                  key=_ref_key)


def assembly_drawing(cli: KiCadCli, pcb: Path | str, sch: Path | str | None,
                     out_dir: Path | str, *, stem: str = "assembly",
                     name: str | None = None) -> dict:
    """Write ``<stem>_top.pdf`` / ``<stem>_bottom.pdf`` for each populated
    side of ``pcb``. See the module docstring for what the pages show and the
    checks behind ``ok``."""
    pcb, out_dir = Path(pcb), Path(out_dir)
    name = name or pcb.stem
    text = pcb.read_text(encoding="utf-8")
    fps = read_footprints(text)
    result: dict[str, Any] = {"ok": True, "files": [], "sides": {},
                              "warnings": [], "errors": []}
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_drawings_") as tmp:
        work = Path(tmp)
        board_dnp = sorted({f["ref"] for f in fps if f["dnp"] and f["ref"]},
                           key=_ref_key)
        sch_dnp = schematic_dnp(cli, Path(sch) if sch else None, work)
        on_board = {f["ref"] for f in fps}
        union = set(board_dnp) | (set(sch_dnp or ()) & on_board)
        disagree = sorted(set(board_dnp) ^ (set(sch_dnp) & on_board), key=_ref_key) \
            if sch_dnp is not None else []
        result["dnp"] = {"board": board_dnp, "schematic": sch_dnp,
                         "disagree": disagree}
        if sch_dnp is None:
            result["warnings"].append(
                "schematic DNP flags could not be read; only the board's "
                "footprint `dnp` attribute was used")
        if disagree:
            result["warnings"].append(
                f"board and schematic disagree on DNP for {', '.join(disagree)} "
                f"(board: {board_dnp or 'none'}, schematic: {sch_dnp or 'none'}) — "
                "crossed out here, but the pick-and-place file follows the "
                "board and the BOM follows the schematic")
        for side_name, side in _SIDES.items():
            if not any(f["side"] == side and f["ref"] for f in fps):
                result["sides"][side_name] = {"populated": False}
                continue
            annotated, info = annotate_for_assembly(text, side, name, union)
            board = _stage(pcb, work, side_name, annotated)
            pdf = out_dir / f"{stem}_{side_name}.pdf"
            flags = ["--sketch-pads-on-fab-layers",
                     "--crossout-DNP-footprints-on-fab-layers"]
            if side == "B":
                flags.append("--mirror")
            # The check SVG keeps the value texts (svg has no --exclude-value);
            # a value spelled like a reference would count as that reference.
            ok, err, texts = _plot(cli, board, pdf,
                                   f"{side}.Fab,Edge.Cuts,{_NOTE_LAYER}", *flags,
                                   pdf_only=("--exclude-value",))
            rec: dict[str, Any] = {"populated": True, "file": pdf.name,
                                   "components": len(info["refs"]),
                                   "dnp": info["dnp"],
                                   "refs_added": info["refs_added"]}
            if not ok:
                result["errors"].append(f"assembly {side_name}: {err}")
            else:
                result["files"].append(str(pdf))
                counts = {r: texts.count(r) for r in info["refs"]}
                dnp_here = set(info["dnp"])
                rec["missing"] = [r for r, n in counts.items() if n == 0]
                rec["repeated"] = {r: n for r, n in counts.items()
                                   if n > 1 and r not in dnp_here}
                other = {f["ref"] for f in fps if f["side"] != side and f["ref"]}
                rec["wrong_side"] = sorted(
                    (r for r in other - set(info["refs"]) if r in texts),
                    key=_ref_key)
                if rec["missing"]:
                    result["errors"].append(
                        f"assembly {side_name}: no reference drawn for "
                        f"{', '.join(rec['missing'])}")
                if rec["repeated"]:
                    result["warnings"].append(
                        f"assembly {side_name}: reference drawn more than once "
                        f"for {', '.join(rec['repeated'])}")
            result["sides"][side_name] = rec
    result["ok"] = not result["errors"]
    return result


def _kicad_numbers(cli: KiCadCli, pcb: Path, work: Path,
                   warnings: list[str]) -> tuple[dict, list[dict]]:
    """KiCad's own statistics report and the Excellon hits of ``pcb``."""
    stats_file = work / "stats.json"
    res = cli._run("pcb", "export", "stats", str(pcb), "-o", str(stats_file),
                   "--format", "json")
    try:
        stats = json.loads(stats_file.read_text()) if res.ok else {}
    except (OSError, ValueError):
        stats = {}
    if not stats:
        warnings.append(
            "kicad-cli pcb export stats gave no report; board size and the "
            "drill table are missing from the drawing")
    holes: list[dict] = []
    res = cli.export_drill(pcb, work / "drill")
    if res.ok:
        for drl in sorted((work / "drill").glob("*.drl")):
            holes += read_excellon(drl)
    else:
        warnings.append("drill export failed; no holes drawn")
    return stats, holes


def fab_drawing(cli: KiCadCli, pcb: Path | str, out_dir: Path | str, *,
                filename: str = "fab_drawing.pdf", name: str | None = None,
                fab_profile: str | None = None) -> dict:
    """Write the fabrication drawing of ``pcb`` to ``out_dir/filename``. See
    the module docstring; ``fab_profile`` is a ``list_fab_profiles`` key."""
    pcb, out_dir = Path(pcb), Path(out_dir)
    name = name or pcb.stem
    text = pcb.read_text(encoding="utf-8")
    result: dict[str, Any] = {"ok": True, "files": [], "warnings": [], "errors": []}
    profile = None
    if fab_profile is not None:
        from silkrein.core.authoring.board_spec import get_fab_profile
        try:
            from silkrein.core.authoring.fab_profile_name import board_copper_layers
            profile = get_fab_profile(fab_profile, layers=board_copper_layers(pcb))
        except ValueError as exc:
            result["warnings"].append(f"{exc}; drawn without fabricator floors")
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_drawings_") as tmp:
        work = Path(tmp)
        stats, holes = _kicad_numbers(cli, pcb, work, result["warnings"])
        notes = fab_notes(stats, read_stackup(text), profile)
        box = outline_box(text)
        if box is None:
            result["errors"].append("the board has no Edge.Cuts outline")
        elif notes["width_mm"] is not None and (
                abs((box[2] - box[0]) - notes["width_mm"]) > 0.05
                or abs((box[3] - box[1]) - notes["height_mm"]) > 0.05):
            result["warnings"].append(
                f"outline box read from the board ({box[2] - box[0]:.2f} x "
                f"{box[3] - box[1]:.2f} mm) differs from KiCad's board size "
                f"({notes['width_mm']:.2f} x {notes['height_mm']:.2f} mm); the "
                "dimension TEXT is KiCad's, the dimension lines follow the box")
        if stats and notes["hole_count"] != len(holes):
            result["warnings"].append(
                f"drill table counts {notes['hole_count']} holes but the "
                f"Excellon file has {len(holes)} hits")
        result["warnings"] += [f"under the fab floor: {s}"
                               for s in notes["below_fab_floor"]]
        annotated, must_show = annotate_for_fab(text, name, notes, holes)
        board = _stage(pcb, work, "fab", annotated)
        pdf = out_dir / filename
        layers = ",".join(
            lay for lay in ("Edge.Cuts", "Dwgs.User", _NOTE_LAYER)
            if lay != "Dwgs.User" or '"Dwgs.User"' in text)
        ok, err, texts = _plot(cli, board, pdf, layers, "--drill-shape-opt", "0")
        if not ok:
            result["errors"].append(f"fab drawing: {err}")
        else:
            result["files"].append(str(pdf))
            flat = [" ".join(s.split()) for s in texts]
            absent = [s for s in must_show if s not in flat]
            if absent:
                result["errors"].append(
                    f"fab drawing: plotted without {absent}")
        result.update(file=pdf.name, holes_drawn=len(holes), **notes)
    result["ok"] = not result["errors"]
    return result


# --- the fab bundle ----------------------------------------------------------


def add_to_package(pkg, cli: KiCadCli, pcb: Path, sch: Path | None, out: Path,
                   kinds: Iterable[str], *, name: str,
                   fab_profile: str | None = None) -> None:
    """``export_fab_package(drawings=[...])``: write the requested drawings
    into the bundle, hash them under the ``drawings`` category and record the
    results on ``pkg.drawings``."""
    from silkrein.fab.manufacturing import _record

    requested = list(dict.fromkeys(kinds))
    unknown = [k for k in requested if k not in KINDS]
    if unknown:
        pkg.warnings.append(
            f"unknown drawings {unknown}; supported: {list(KINDS)}")
    summary: dict[str, dict] = {}
    for kind in KINDS:
        if kind not in requested:
            continue
        try:
            if kind == "assembly":
                res = assembly_drawing(cli, pcb, sch, out, name=name)
            else:
                res = fab_drawing(cli, pcb, out, name=name, fab_profile=fab_profile)
        except Exception as exc:   # reported, never swallowed
            pkg.errors.append(
                f"{kind}_drawing: could not be produced "
                f"({type(exc).__name__}: {exc})")
            pkg.errors += mark({}, exc, expected=TOOL_FAILURES, what=f"{kind}_drawing")
            continue
        for path in res.pop("files"):
            _record(pkg, Path(path), "drawings")
        pkg.warnings += [f"{kind}_drawing: {w}" for w in res.pop("warnings")]
        pkg.errors += [f"{kind}_drawing: {e}" for e in res.pop("errors")]
        summary[kind] = res
    if summary:
        pkg.drawings = summary
