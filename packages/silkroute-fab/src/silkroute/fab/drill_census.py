"""Hole census of a ``.kicad_pcb`` and the drill-count check against its
Excellon output (#253).

``diff_gerbers_vs_pcb`` used to count a board's holes with a regex that could
not cross the ``)`` closing a pad's ``(at …)`` line, so it counted vias only
(solar_charger: 266, its via count, against KiCad's 301 holes), and it passed
the drill check on any single hit. An all-through-hole board with no vias read
0 holes and passed with no drill file at all.

This module counts holes with the S-expression parser — vias plus every pad
that carries a ``(drill …)``, split plated / non-plated, slots counted once —
and compares that census with the drill files per plating kind and per drill
size. KiCad writes one Excellon hit per hole (a slot is one ``G85`` line or one
routed ``G00 … M15 … M16`` stroke), so the counts must be EQUAL, not merely
non-zero.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

#: Drill sizes closer than this are the same tool (Excellon writes 3 decimals).
_SIZE_TOL_MM = 1e-3


def _word(x: Any) -> str:
    return x.value() if hasattr(x, "value") and callable(x.value) else str(x)


def _size_key(d: float) -> str:
    return f"{round(float(d), 4):g}mm"


def pcb_hole_census(pcb: str | Path) -> dict:
    """Every drilled hole on ``pcb``, by kind and by drill size.

    ``plated`` = vias + ``thru_hole`` pads with a drill; ``nonplated`` =
    ``np_thru_hole`` pads. A slot (``(drill oval w h)``) is one hole, keyed by
    its smaller dimension (the tool KiCad drills it with). ``by_size`` merges
    both kinds, like ``drill_summary.by_size`` does.
    """
    from silkroute.core import sexpr

    root = sexpr.load(Path(pcb))
    by_size: dict[str, int] = {}

    def add(d: float) -> None:
        k = _size_key(d)
        by_size[k] = by_size.get(k, 0) + 1

    vias = 0
    for via in sexpr.find_all(root, "via"):
        if sexpr.first(via, "at") is None:   # the (vias …) rule block in (setup …)
            continue
        vias += 1
        d = sexpr.value_of(via, "drill")
        if isinstance(d, (int, float)):
            add(d)

    plated_pads = npth_pads = plated_slots = npth_slots = 0
    for pad in sexpr.find_all(root, "pad"):
        drill = sexpr.first(pad, "drill")
        if drill is None or len(pad) < 3:
            continue
        dims = [float(x) for x in drill[1:] if isinstance(x, (int, float))]
        if not dims or min(dims) <= 0:
            continue
        kind = _word(pad[2])
        slot = any(_word(x) == "oval" for x in drill[1:]
                   if not isinstance(x, (int, float, list)))
        if kind == "np_thru_hole":
            npth_pads += 1
            npth_slots += slot
        elif kind == "thru_hole":
            plated_pads += 1
            plated_slots += slot
        else:
            continue
        add(min(dims))

    plated = vias + plated_pads
    return {
        "vias": vias,
        "plated_pads": plated_pads,
        "npth_pads": npth_pads,
        "plated_slots": plated_slots,
        "npth_slots": npth_slots,
        "plated": plated,
        "nonplated": npth_pads,
        "total": plated + npth_pads,
        "by_size": dict(sorted(by_size.items())),
    }


_TOOL_DEF = re.compile(r"^T(\d+)C([\d.]+)")
_TOOL_SEL = re.compile(r"T(\d+)")
_APER = re.compile(r"TA\.AperFunction,\s*(Plated|NonPlated)", re.IGNORECASE)
_FILE_FN = re.compile(r"TF\.FileFunction,\s*(Plated|NonPlated|MixedPlating)", re.IGNORECASE)
#: A hit: a coordinate line (drill or ``G85`` slot) or a routed slot's ``G00``
#: plunge — one per hole either way.
_HIT = re.compile(r"^(?:[XY]-?[\d.]|G00X)")


def excellon_plating(path: str | Path) -> dict:
    """Hits per plating kind of one Excellon file, from its X2 attributes.

    A KiCad drill file declares plating per tool (``; #@! TA.AperFunction,
    Plated|NonPlated,…`` before ``T<n>C<dia>``) and per file
    (``TF.FileFunction``); a merged ``MixedPlating`` file has only the former.
    Falls back to the ``-PTH`` / ``-NPTH`` filename. Hits whose plating none of
    these name are ``unknown``.
    """
    p = Path(path)
    txt = p.read_text(errors="replace")
    m = _FILE_FN.search(txt)
    file_kind = m.group(1).lower() if m else None
    if file_kind not in ("plated", "nonplated"):
        name = p.name.upper()
        file_kind = ("nonplated" if "-NPTH" in name
                     else "plated" if "-PTH" in name else None)
    tool_kind: dict[str, str] = {}
    pending: str | None = None
    cur: str | None = None
    counts = {"plated": 0, "nonplated": 0, "unknown": 0}
    in_header = True
    for raw in txt.splitlines():
        line = raw.strip()
        if in_header:
            a = _APER.search(line)
            if a:
                pending = a.group(1).lower()
                continue
            t = _TOOL_DEF.match(line)
            if t:
                tool_kind[t.group(1)] = pending or file_kind or "unknown"
                pending = None
                continue
            if line == "%":
                in_header = False
            continue
        sel = _TOOL_SEL.fullmatch(line)
        if sel:
            cur = sel.group(1)
            continue
        if _HIT.match(line):
            counts[tool_kind.get(cur or "", file_kind or "unknown")] += 1
    return {"file": p.name, "plated_hits": counts["plated"],
            "nonplated_hits": counts["nonplated"],
            "unknown_plating_hits": counts["unknown"]}


def _size_diff(pcb_sizes: dict[str, int], gerber_sizes: dict[str, int],
               tol_mm: float = _SIZE_TOL_MM) -> list[dict]:
    """Drill sizes whose hit count differs between board and drill files."""
    def mm(k: str) -> float:
        return float(k.removesuffix("mm"))

    g = {mm(k): n for k, n in gerber_sizes.items() if k != "unknown"}
    out: list[dict] = []
    seen: set[float] = set()
    for k, n in pcb_sizes.items():
        d = mm(k)
        match = next((gd for gd in g if abs(gd - d) <= tol_mm), None)
        got = g.get(match, 0) if match is not None else 0
        if match is not None:
            seen.add(match)
        if got != n:
            out.append({"size": k, "pcb": n, "gerber": got})
    out.extend({"size": _size_key(gd), "pcb": 0, "gerber": n}
               for gd, n in g.items() if gd not in seen)
    return out


def drill_check(census: dict, drills: list[dict], drill_summary: dict,
                size_tol_mm: float = _SIZE_TOL_MM) -> dict:
    """The ``drill_count_consistent`` check: per kind and per size, equal.

    Fails when the board has holes and no drill file carries hits for them —
    a missing PTH file, a missing NPTH file, or a short/extra hit count — and
    names the reason(s) in ``detail.problems``. A hole-free board with no drill
    file passes; a hole-free board WITH drill hits fails (wrong drill set).
    ``size_tol_mm`` is the files' size rounding (an inch file writes 0.25 mm as
    0.0098 in). Where the holes are is :mod:`silkroute.fab.drill_positions`.
    """
    plated = sum(int(dr.get("plated_hits") or 0) for dr in drills)
    nonplated = sum(int(dr.get("nonplated_hits") or 0) for dr in drills)
    total = int(drill_summary.get("total_hits", 0) or 0)
    unknown = max(0, total - plated - nonplated)
    problems: list[str] = []
    if census["total"] and not drills:
        problems.append(f"board has {census['total']} holes but no drill file was found")
    if unknown == 0:
        if plated != census["plated"]:
            problems.append(f"plated hits {plated} != board's {census['plated']} "
                            "plated holes (vias + PTH pads)")
        if nonplated != census["nonplated"]:
            problems.append(f"non-plated hits {nonplated} != board's "
                            f"{census['nonplated']} NPTH holes")
    elif total != census["total"]:
        problems.append(f"{total} drill hits ({unknown} of unknown plating) != "
                        f"board's {census['total']} holes")
    sizes = _size_diff(census["by_size"], drill_summary.get("by_size") or {},
                       size_tol_mm)
    if sizes:
        problems.append(f"{len(sizes)} drill size(s) differ in hit count")
    if drill_summary.get("incomplete"):
        problems.append("a drill file could not be counted (drill_summary.incomplete)")
    return {
        "name": "drill_count_consistent",
        "ok": not problems,
        "detail": {
            "pcb_holes": census,
            "gerber_drill_hits": total,
            "gerber_plated_hits": plated,
            "gerber_nonplated_hits": nonplated,
            "gerber_unknown_plating_hits": unknown,
            "drill_files": [dr.get("file") for dr in drills],
            "size_mismatches": sizes,
            "problems": problems,
        },
    }
