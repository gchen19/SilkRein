"""The MCP tool that says what antenna a product can have, before one is drawn (#1085).

Board, bands and the strip left for the antenna in; whether bands so wide have been held on
small boards, and the calls that build or compare the candidates out. Read off
:mod:`.antenna_strip`'s solved boards, so it answers at once.
"""
from __future__ import annotations

import math
from typing import Any

from .antenna_kit_starters import starter
from .antenna_kit_tool import _number, check_strip, read_bands
from .antenna_strip import band_error, strip_band
from .dual_band_tune import Band

__all__ = ["plan_antenna"]

FITS, CLOSE, NO = "fits", "too close to call", "does not fit"


def plan_antenna(board_mm: list, bands: list, antenna_depth_mm: float,
                 substrate: str | dict = "fr4") -> dict:
    """Plan an antenna from the product's limits: whether bands so wide can be held on a small
    board, and which antennas to build or compare.

    Call it first: it answers at once.
    ``board_mm`` ``[width, length]`` with the antenna in a strip ``antenna_depth_mm`` deep,
    without ground, at the far end of the length. ``bands``: ``[{"band_hz": [2.4e9, 2.4835e9],
    "s11_max_db": -10}, ...]``.

    Each band row: ``asked_pct``, the band's width, and ``holds_pct``, what an inverted-F holds at
    ``holds_at_db`` (your bar, but -10 to -6 only) on the average solved board, ``alone`` and
    ``with_parts`` (three ideal matching parts); and the call on each: ``shape_alone`` and
    ``shape_and_parts`` "fits", "too close to call" (single boards differ by more than that) or
    "does not fit". It is NOT worked out for this board: it cannot rank two outlines or say what
    a deeper strip adds. For that, solve both with ``construct_antenna``.

    ``options``: trace antennas and catalog ceramics that fit the strip, best first, each with
    the ``call`` that builds or solves it. ``ruled_out``: the others, with the reason.

    An estimate, NOT a verdict: ``method_error`` says how wrong it has been, as factors, on the
    boards that could be matched; ``unmatched_left_out`` more could not and are not in it. It
    knows nothing of a housing, a battery or a hand; they move the band and take power. For an
    antenna at an edge of a two-layer board; a patch over ground is not covered.
    """
    try:
        wanted = read_bands(bands)
        board = _board(board_mm, antenna_depth_mm)
        from .planar_antenna import resolve_substrate
        resolve_substrate(substrate)
        rows = [_band_row(b, board, float(antenna_depth_mm)) for b in wanted]
        options, out = _options(wanted, rows, board, float(antenna_depth_mm), substrate)
    except (ValueError, TypeError) as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "is_verdict": False, "bands": rows, "options": options,
            "ruled_out": out, "method_error": band_error(), "notes": _notes(rows),
            "next": [options[0]["call"]] if options else []}


def _board(board: Any, depth: Any) -> tuple[float, float]:
    if (not isinstance(board, (list, tuple)) or len(board) != 2
            or not all(_number(v) and 8 <= v <= 400 for v in board)):
        msg = f"board_mm must be [width, length], 8 to 400 mm each, got {board!r}"
        raise ValueError(msg)
    if not _number(depth) or not 2 <= depth <= board[1] - 8:
        msg = (f"antenna_depth_mm must be 2 or more and leave 8 mm of ground on a {board[1]:g} mm "
               f"long board, got {depth!r}")
        raise ValueError(msg)
    return float(board[0]), float(board[1])


# --- one band ----------------------------------------------------------------------


def _call(b: Band, got: dict, way: str, *, inside: bool) -> str:
    """The call on a band. At a bar stricter than the solved ones the boards can only rule it out,
    at an easier one only in."""
    holds, asked, error = got[way], _asked(b), got["error_factor"][way]
    if inside and holds >= asked * error and b.bar_db >= got["bar_db"]:
        return FITS
    return NO if inside and holds * error < asked and b.bar_db <= got["bar_db"] else CLOSE


def _asked(b: Band) -> float:
    return (b.hi_hz - b.lo_hz) / math.sqrt(b.lo_hz * b.hi_hz)


def _ways(b: Band, ground: list, depth: float) -> dict[str, Any]:
    got = strip_band(ground, depth, b.mid_hz, b.bar_db)
    return {**got, "calls": {
        says: _call(b, got, way, inside=got["inside"])
        for says, way in (("shape_alone", "alone"), ("shape_and_parts", "with_parts"))}}


def _band_row(b: Band, board: tuple, depth: float) -> dict[str, Any]:
    width, length = board
    ground = [length - depth, width]
    w, lam = _ways(b, ground, depth), 299_792_458e3 / b.mid_hz
    return {
        "band_hz": [b.lo_hz, b.hi_hz], "bar_db": b.bar_db, "asked_pct": round(100 * _asked(b), 1),
        "holds_pct": {k: round(100 * w[k], 1) for k in ("alone", "with_parts")},
        "holds_at_db": w["bar_db"], "error_factor": w["error_factor"], **w["calls"],
        "ground_over_wavelength": [round(v / lam, 3) for v in ground],
        "strip_over_wavelength": round(depth / lam, 3), "inside_solved_boards": w["inside"]}


# --- what to build -----------------------------------------------------------------


_RANK = {FITS: 0, CLOSE: 1, NO: 2}


def _worst(rows: list, way: str) -> str:
    return _worse(*(r[way] for r in rows))


def _worse(*says: str) -> str:
    return max(says, key=_RANK.__getitem__)


def _options(bands: list[Band], rows: list, board: tuple, depth: float,
             substrate: str | dict) -> tuple[list, list]:
    out, no = [], []
    if two := _dual_band(bands, rows, board, depth, substrate):
        (no if two.get("says") is None else out).append(two)
    alone, whole_says = _worst(rows, "shape_alone"), FITS
    likely = all(r["holds_pct"]["alone"] >= r["asked_pct"] for r in rows)
    if len(bands) > 1:                        # two that lie close are one to one resonance
        whole = Band(bands[0].lo_hz, bands[-1].hi_hz, min(b.bar_db for b in bands))
        w = _ways(whole, [board[1] - depth, board[0]], depth)
        # so wide a band has its middle where no board was solved; its width says enough
        whole_says = _call(whole, w, "alone", inside=True)
        likely = likely and w["alone"] >= _asked(whole)
    for name, goal in (("ifa", "s11"), ("loop", "s11"), ("ifa", "matched"),
                       ("inverted_l", "matched"), ("element", "matched")):
        if name == "ifa" and goal == "matched" and _worse(alone, whole_says) == FITS:
            continue                          # it needs no parts here
        way = "shape_alone" if goal == "s11" else "shape_and_parts"
        says = _worst(rows, way)
        if name != "ifa":
            says = _worse(says, CLOSE)        # the solved boards had an inverted-F on them
        if len(bands) > 1 and goal == "s11":
            says = _worse(says, whole_says)
        elif len(bands) > 1:
            says = _worse(says, CLOSE)        # each band alone is not both at once
        if says == NO:
            one = goal == "s11" and alone != NO
            no.append({"antenna": f"trace, starter {name!r}", "why": (
                "one resonance does not span all the bands: add a second arm to its drawing" if one
                else f"{way} does not fit: see bands")})
            continue
        try:
            check_strip(board[1], depth)
            starter(name, list(board), depth, bands[0].mid_hz, substrate)
        except ValueError as exc:
            no.append({"antenna": f"trace, starter {name!r}", "why": str(exc)})
            continue
        out.append({"antenna": f"trace, starter {name!r}", "says": says,
                    "parts": "none" if goal == "s11" else "a matching network",
                    "call": _construct(name, bands, board, depth, substrate, goal)})
    chips, chips_no = _ceramics(bands, rows, board, depth, substrate)
    # what fits first, and as good as that a trace without parts that likely holds it: its solve
    # says as well what parts would make of it
    def rank(o: dict) -> tuple:
        free = o["parts"] == "none"
        return _RANK[FITS if free and likely else o["says"]], not free, _RANK[o["says"]]
    return sorted([*out, *chips], key=rank), [*no, *chips_no]


def _construct(name: str, bands: list[Band], board: tuple, depth: float,
               substrate: str | dict, goal: str) -> str:
    spans = [{"band_hz": [b.lo_hz, b.hi_hz], "s11_max_db": b.bar_db} for b in bands]
    return (f"construct_antenna(out_pcb=..., bands={spans}, starter={name!r}, "
            f"board_mm={list(board)}, antenna_depth_mm={depth:g}, substrate={substrate!r}"
            + (", goal='matched')" if goal == "matched" else ")"))


def _dual_band(bands: list[Band], rows: list, board: tuple, depth: float,
               substrate: str | dict) -> dict | None:
    """The synthesizer made for 2.4 and 5 GHz, where that is what is asked."""
    if len(bands) != 2 or not (2.3e9 < bands[0].mid_hz < 2.6e9 and 5e9 < bands[1].mid_hz < 6e9):
        return None
    what, (lo, hi) = {"antenna": "one trace for 2.4 and 5 GHz"}, bands
    from .dual_band_tool import why_not
    if _worst(rows, "shape_alone") == NO:
        return {**what, "why": "it has no parts, and shape_alone does not fit: see bands"}
    if no := why_not(list(board), depth, bands, substrate):
        return {**what, "why": no}
    return {**what, "says": CLOSE, "parts": "none", "why": "made for this pair",
            "call": f"synthesize_dual_band_antenna(out_pcb=..., board_mm={list(board)}, "
                    f"antenna_depth_mm={depth:g}, low_band_hz={[lo.lo_hz, lo.hi_hz]}, "
                    f"high_band_hz={[hi.lo_hz, hi.hi_hz]}, low_max_db={lo.bar_db:g}, "
                    f"high_max_db={hi.bar_db:g}, substrate={substrate!r})"}


def _ceramics(bands: list[Band], rows: list, board: tuple, depth: float,
              substrate: str | dict) -> tuple[list, list]:
    """What the catalog has for each band, from the solver-free screen."""
    from .chip_compare import compare_ceramic_antennas
    out, no = [], []
    for b, row in zip(bands, rows, strict=True):
        span = [b.lo_hz, b.hi_hz]
        name = f"{b.lo_hz / 1e6:g}-{b.hi_hz / 1e6:g} MHz"
        if row["shape_and_parts"] == NO:     # a ceramic is a smaller antenna on the same ground
            no.append({"antenna": f"ceramic, {name}", "why": "shape_and_parts does not fit"})
            continue
        r = compare_ceramic_antennas(list(board), span, depth, substrate=substrate, max_solves=0)
        if not r["ok"]:
            no.append({"antenna": f"ceramic, {name}", "why": r["error"]})
            continue
        if fit := r["not_solved"]:
            out.append({
                "antenna": f"ceramic, {name}", "says": CLOSE, "parts": "a matching network",
                "fits_the_strip": [{k: p[k] for k in ("mpn", "vendor_efficiency_pct",
                                                      "vendor_ground_mm")} for p in fit],
                "why": "the vendors' figures hold on the vendors' boards: solve them on this one",
                "call": f"compare_ceramic_antennas(board_mm={list(board)}, band_hz={span}, "
                        f"antenna_depth_mm={depth:g}, substrate={substrate!r})"})
        elif more := r["not_modelled"]:
            no.append({"antenna": f"ceramic, {name}", "why": "in the catalog, not modelled: "
                       + ", ".join(p["mpn"] for p in more)})
        else:
            no.append({"antenna": f"ceramic, {name}",
                       "why": "no catalog part covers the band and fits the strip"})
    return out, no


def _notes(rows: list) -> list[str]:
    notes = []
    for r in rows:
        name = "-".join(f"{f / 1e6:g}" for f in r["band_hz"]) + " MHz"
        if not r["inside_solved_boards"]:
            notes.append(f"{name}: this ground or strip is outside the solved boards, so "
                         "this band by itself is not judged: solve it")
        if r["holds_at_db"] != r["bar_db"]:
            notes.append(f"{name}: no board was solved for {r['bar_db']:g} dB, so holds_pct is at "
                         f"{r['holds_at_db']:g} dB")
        if r["shape_and_parts"] == NO:
            notes.append(f"{name}: more band at {r['holds_at_db']:g} dB than small boards "
                         "hold. Lower the bar, or split the band with a switched match")
        elif r["shape_alone"] != FITS:
            notes.append(f"{name}: holds_pct is the average of the solved boards, whatever their "
                         "size. To see what a deeper strip or a longer ground adds here, solve "
                         "both sizes with construct_antenna")
    if len(rows) > 1:
        notes.append("each band is judged by itself; one antenna for all of them has less room")
    return notes
