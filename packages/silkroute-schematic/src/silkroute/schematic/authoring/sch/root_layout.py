"""SR-2435 — the root page as a table of contents: page order, grid, captions, wires.

:func:`hierarchy._build_root_sch` used to draw the root as a 3×2 *category*
grid (power top-left, MCU top-centre, …) on A3, with each ``(sheet …)`` box
carrying only its name and file. That grammar was written for authored
sheets; on an auto-split build every page of one authored sheet is
categorised on its own, so six of nine ``rp2040_min`` pages landed in one
slot as a 1,200 px column while two columns of the A3 page stayed empty, and
the pages were numbered alphabetically (``flash_debug_p1`` before ``mcu_p1``).

This module owns the replacement, and nothing else: it decides

* **page order** — :func:`order_sub_sheets`: spec order of first appearance
  of each ``sheet`` (author intent), then category (power → mcu → peripheral
  → connector → test), then name; an authored sheet's ``_pN`` pages stay
  adjacent and in page order whatever each page's own category is;
* **the grid** — :func:`plan_root_layout`: row-major, 2 columns for ≤ 4
  sheets and 3 for more, on the smallest paper the extent fits (A4 landscape
  for ≤ 6 small boxes), with the sheet box sized by part count as before;
* **captions** — :func:`caption_lines`: two ``(text …)`` lines under each
  box naming the page's lead ICs and the nets it shares with other pages;
* **inter-box wires** — :func:`route_root_wire`: when the hierarchical-pin
  path fires (``net_style="hierarchical"``) the wire between two sheet pins
  runs orthogonally through the column gutter (and a bus band above the
  grid when the pins sit in different columns) instead of as a diagonal.

Everything here is pure geometry on plain dicts; the S-expression emission
stays in ``hierarchy.py``. Sub-sheet files are never touched.
"""
from __future__ import annotations

import re
from itertools import pairwise

from .constants import PLACEMENT_GRID, WIRE_GRID
from .geometry import snap

# Category vocabulary + reading order. ``partition.categorize_sheet`` returns
# one of these keys; the rank is the tiebreak AFTER spec order, so it only
# decides between sheets whose spec order is unknown or equal.
CATEGORY_ORDER: dict[str, int] = {
    "power": 0,
    "mcu": 1,
    "peripheral": 2,
    "connector": 3,
    "test_debug": 4,
    "default": 5,
}

# ``cluster_sheet_planner`` names an authored sheet's pages ``<base>_p<N>``.
SPLIT_PAGE_RE = re.compile(r"^(.*)_p(\d+)$")

# Landscape paper sizes, smallest first. ``(paper "A4")`` with no
# ``portrait`` keyword is landscape in KiCad.
PAPER_SIZES_MM: tuple[tuple[str, float, float], ...] = (
    ("A4", 297.0, 210.0),
    ("A3", 420.0, 297.0),
    ("A2", 594.0, 420.0),
    ("A1", 841.0, 594.0),
    ("A0", 1189.0, 841.0),
)

ROOT_MARGIN = 20.32            # 16 × wire grid — left / top page margin
TITLE_BLOCK_CLEARANCE = 38.1   # bottom strip KiCad's title block occupies
BOX_GAP_X = 12.7               # column gutter when no hierarchical lanes
ROW_GAP = 12.7                 # box bottom → next box top: file line + 2 caption lines + name
CAPTION_FONT_MM = 1.27
CAPTION_CHAR_MM = 1.1          # stroke-font advance at 1.27 mm, measured generously
CAPTION_LINE_PITCH = 2 * WIRE_GRID
LANE_PITCH = 2 * WIRE_GRID     # one hierarchical net per lane in the gutter / bus band
LEAD_ROLES: tuple[str, ...] = ("mcu", "power_mgmt", "connector")


def split_page_suffix(name: str) -> tuple[str, int | None]:
    """``"mcu_p2"`` → ``("mcu", 2)``; ``"gpio_headers"`` → ``("gpio_headers", None)``."""
    m = SPLIT_PAGE_RE.match(name)
    if not m:
        return name, None
    return m.group(1), int(m.group(2))


def order_sub_sheets(sub_sheets: list[dict]) -> list[dict]:
    """Page order for the root: author intent first, then category, then name.

    Each info dict may carry ``spec_order`` (index of the first part in the
    spec that names this sheet) and ``category``. Pages of one authored
    sheet (``X_p1``, ``X_p2``, …) form a group keyed by the group's earliest
    spec order and best category, so they stay adjacent and numbered in
    page order even when ``X_p2`` is categorised differently from ``X_p1``.
    A missing ``spec_order`` sorts after every known one, which is what a
    caller that never saw the spec (tests driving the emitter directly) gets.
    """
    groups: dict[str, list[dict]] = {}
    for sub in sub_sheets:
        base, _page = split_page_suffix(sub["name"])
        groups.setdefault(base, []).append(sub)

    def group_key(item: tuple[str, list[dict]]):
        base, members = item
        orders = [m.get("spec_order") for m in members if m.get("spec_order") is not None]
        ranks = [CATEGORY_ORDER.get(m.get("category") or "default", CATEGORY_ORDER["default"])
                 for m in members]
        return (min(orders) if orders else float("inf"), min(ranks), base)

    ordered: list[dict] = []
    for _base, members in sorted(groups.items(), key=group_key):
        members.sort(key=lambda m: (split_page_suffix(m["name"])[1] or 0, m["name"]))
        ordered.extend(members)
    return ordered


def box_size_for(sub: dict) -> tuple[float, float]:
    """Sheet-box size: width grows with part count, height with pin count.

    Same formula R17 used (``test_root_sheet_box_sized_by_part_count``
    measures it): ~0.6 mm per part on top of 38.1, clamped at 90 so a
    50-part sheet does not blow the page; 12 mm plus two wire grids per
    hierarchical pin tall, at least 25.4. Both snapped to the wire grid.
    """
    part_count = max(1, int(sub.get("part_count", 1) or 1))
    pin_count = len(sub.get("pins", []))
    box_w = min(90.0, max(38.1, 38.1 + part_count * 0.6))
    box_h = max(25.4, 12.0 + max(1, pin_count) * 2 * WIRE_GRID)
    return snap(box_w, WIRE_GRID), snap(box_h, WIRE_GRID)


def columns_for(n: int) -> int:
    """2 columns for ≤ 4 sheets, 3 for more (1 for a lone sheet)."""
    if n <= 1:
        return 1
    return 2 if n <= 4 else 3


def lead_parts(parts: list[dict], limit: int = 3) -> list[dict]:
    """The parts a reader looks for: MCUs, then power managers, then
    connectors, in that order; a page with none of those shows its first two
    parts in spec order."""
    leads = [p for role in LEAD_ROLES for p in parts if p.get("role") == role]
    if not leads:
        leads = list(parts[:2])
    return leads[:limit]


def _fit_list(prefix: str, items: list[str], max_chars: int) -> str:
    """``prefix`` + as many comma-separated ``items`` as fit, then ``+N``."""
    if not items:
        return prefix + "none"
    shown: list[str] = []
    for i, item in enumerate(items):
        rest = len(items) - (i + 1)
        candidate = prefix + ", ".join([*shown, item]) + (f" +{rest}" if rest else "")
        if shown and len(candidate) > max_chars:
            return prefix + ", ".join(shown) + f" +{len(items) - len(shown)}"
        shown.append(item)
    return prefix + ", ".join(shown)


def caption_lines(sub: dict, box_w: float, *, overflow_mm: float = 7.62) -> list[str]:
    """Two caption lines for a sheet box.

    Line 1: part count and the lead parts (``12 parts: U1 RP2040, J1 USB_C``).
    Line 2: the nets this page shares with other pages — cross-sheet signal
    nets (the global / hierarchical labels it exports) followed by the power
    rails it draws — so the root answers "what connects page 3 to page 5".
    Lists are cut with ``+N`` to the box width plus ``overflow_mm`` of gutter
    at the stroke font's advance, so a caption never runs under its neighbour.
    """
    max_chars = max(20, int((box_w + overflow_mm) / CAPTION_CHAR_MM))
    parts = list(sub.get("parts") or [])
    part_count = int(sub.get("part_count") or len(parts) or 0)
    leads = []
    for p in lead_parts(parts):
        value = str(p.get("value") or "").strip()
        leads.append(f"{p['ref']} {value[:14]}".strip())
    line1 = _fit_list(f"{part_count} part{'s' if part_count != 1 else ''}: ", leads, max_chars)
    shared = list(sub.get("cross_sheet_nets") or [])
    rails = [n for n in (sub.get("power_nets") or []) if n not in shared]
    line2 = _fit_list("nets: ", shared + rails, max_chars)
    return [line1, line2]


def choose_paper(extent_w: float, extent_h: float) -> str:
    """Smallest landscape paper whose printable area holds the layout extent
    (measured from the page origin, so it includes the top-left margin), with
    the bottom strip left for the title block. A0 when nothing fits."""
    for name, pw, ph in PAPER_SIZES_MM:
        if extent_w + ROOT_MARGIN <= pw and extent_h + TITLE_BLOCK_CLEARANCE <= ph:
            return name
    return PAPER_SIZES_MM[-1][0]


def plan_root_layout(sub_sheets: list[dict], *, lane_count: int = 0) -> dict:
    """Place the (already ordered) sheet boxes on a row-major grid.

    Returns ``{"paper", "columns", "boxes", "col_right", "bus_y0",
    "lane_count"}`` where each box is the input dict plus ``at``, ``box_w``,
    ``box_h``, ``col``, ``row``, ``caption`` (list of lines) and
    ``caption_at`` (one ``(x, y)`` per line, top-left anchored).

    ``lane_count`` is the number of hierarchical nets on the root; each gets
    a 2.54 mm lane in every column gutter and in a bus band above row 0, so
    :func:`route_root_wire` has a channel that crosses no box.
    """
    boxes: list[dict] = []
    for sub in sub_sheets:
        w, h = box_size_for(sub)
        boxes.append({**sub, "box_w": w, "box_h": h})

    n = len(boxes)
    ncols = columns_for(n)
    for i, b in enumerate(boxes):
        b["col"], b["row"] = i % ncols, i // ncols
    nrows = (n + ncols - 1) // ncols if n else 0

    gap_x = max(BOX_GAP_X, 5.08 + (lane_count + 1) * LANE_PITCH)
    col_w = [max((b["box_w"] for b in boxes if b["col"] == c), default=0.0)
             for c in range(ncols)]
    row_h = [max((b["box_h"] for b in boxes if b["row"] == r), default=0.0)
             for r in range(nrows)]

    # Bus band (hierarchical wires between columns) sits above row 0; the
    # Sheetname label of row 0 needs ~2.5 mm above its box on top of that.
    bus_y0 = ROOT_MARGIN
    top = ROOT_MARGIN + (lane_count * LANE_PITCH + 2 * PLACEMENT_GRID if lane_count else 0.0)
    top = snap(top, WIRE_GRID)

    col_x: list[float] = []
    x = ROOT_MARGIN
    for c in range(ncols):
        col_x.append(x)
        x += col_w[c] + gap_x
    row_y: list[float] = []
    y = top
    for r in range(nrows):
        row_y.append(y)
        y += row_h[r] + ROW_GAP

    # The caption may spill into the gutter only when no wire lane runs there.
    overflow = 0.0 if lane_count else BOX_GAP_X - 5.08
    for b in boxes:
        bx, by = snap(col_x[b["col"]], WIRE_GRID), snap(row_y[b["row"]], WIRE_GRID)
        b["at"] = (bx, by)
        b["caption"] = caption_lines(b, b["box_w"], overflow_mm=overflow)
        first = by + b["box_h"] + 2 * WIRE_GRID
        b["caption_at"] = [
            (bx, snap(first + k * CAPTION_LINE_PITCH, WIRE_GRID))
            for k in range(len(b["caption"]))
        ]

    extent_w = max((b["at"][0] + b["box_w"] for b in boxes), default=ROOT_MARGIN)
    extent_w += gap_x if lane_count else 0.0          # the last column's lanes
    extent_h = max((b["at"][1] + b["box_h"] + ROW_GAP for b in boxes), default=ROOT_MARGIN)
    return {
        "paper": choose_paper(extent_w, extent_h),
        "columns": ncols,
        "boxes": boxes,
        "col_right": [snap(col_x[c] + col_w[c], WIRE_GRID) for c in range(ncols)],
        "bus_y0": snap(bus_y0, WIRE_GRID),
        "lane_count": lane_count,
    }


def pin_y(box_at_y: float, slot: int) -> float:
    """Y of the ``slot``-th hierarchical pin on a sheet box's right edge —
    the same formula ``_emit_root_sheet_block`` writes into the file."""
    return snap(box_at_y + PLACEMENT_GRID + slot * 2 * WIRE_GRID, WIRE_GRID)


def route_root_wire(
    layout: dict, a: dict, b: dict, lane: int,
) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """Orthogonal polyline between the ``lane``-th pin of boxes ``a`` and ``b``.

    Pins sit on the right edge of their box. The wire leaves the pin
    horizontally into its column's gutter lane (``col_right + 2.54 + lane ×
    2.54``), runs vertically there, and — when the two boxes sit in different
    columns — crosses on the bus band above row 0 (``bus_y0 + lane × 2.54``)
    before dropping down the other column's lane to the target pin. Every
    segment is axis-aligned and none of them crosses a sheet box; the only
    crossings are with other nets' stubs, which KiCad does not join without a
    junction. Zero-length segments are dropped.
    """
    def lane_x(col: int) -> float:
        return snap(layout["col_right"][col] + LANE_PITCH + lane * LANE_PITCH, WIRE_GRID)

    pa = (a["at"][0] + a["box_w"], pin_y(a["at"][1], lane))
    pb = (b["at"][0] + b["box_w"], pin_y(b["at"][1], lane))
    la, lb = lane_x(a["col"]), lane_x(b["col"])
    if a["col"] == b["col"]:
        pts = [pa, (la, pa[1]), (la, pb[1]), pb]
    else:
        bus_y = snap(layout["bus_y0"] + lane * LANE_PITCH, WIRE_GRID)
        pts = [pa, (la, pa[1]), (la, bus_y), (lb, bus_y), (lb, pb[1]), pb]
    segments = []
    for p, q in pairwise(pts):
        if p != q:
            segments.append((p, q))
    return segments
