"""Which catalog ceramic antenna a board should carry, and what the board makes of it (#1086).

:mod:`.chip_element` solves a part on the caller's own ground. Where the model missed the
vendor's own board, that miss may be the part's, and then it comes along to any other board, or
that one board's, and then it does not. The few parts published on several grounds do not
settle it (:func:`two_ground_error`), so the answer takes half of the miss along and its range
spans both readings.
"""
from __future__ import annotations

import math
from itertools import permutations
from typing import Any

from . import chip_element as ce

__all__ = ["compare_ceramic_antennas", "two_ground_error"]

_MAX_SOLVES = 12
#: Efficiency no small board reaches; the moved figure is held under it.
_TOP_PCT = 95.0


def _moved_db(model_pct: float, miss_db: float) -> tuple[float, float]:
    """The two readings in dB of 100 %: the model alone, and with the vendor board's miss
    taken off."""
    own = 10 * math.log10(max(model_pct, 0.05) / 100)
    return own, own - miss_db


def two_ground_error() -> dict[str, Any]:
    """How the answer would have done where one part was published on two grounds, each ground
    foretold from the other: ``error_db`` of the figure and ``outside_db``, the most the
    published one lay outside the two readings; ceramics apart from the metal test box."""
    out: dict[str, Any] = {}
    for a, b in permutations(ce.bench_rows(), 2):
        if (a["id"], a["band_mhz"]) != (b["id"], b["band_mhz"]) or None in (
                a["error_db"], b["error_db"]):
            continue
        two = _moved_db(b["model_pct"], a["error_db"])
        said = 10 * math.log10(b["published_pct"] / 100)
        row = out.setdefault("test_box" if a["reference_only"] else "ceramic",
                             {"n": 0, "error_db": 0.0, "outside_db": 0.0})
        row["n"] += 1
        row["error_db"] = max(row["error_db"], round(abs(sum(two) / 2 - said), 2))
        row["outside_db"] = max(row["outside_db"],
                                round(max(min(two) - said, said - max(two)), 2))
    return out


def compare_ceramic_antennas(
    board_mm: list, band_hz: list, antenna_depth_mm: float, parts: list | None = None,
    substrate: str | dict = "fr4", clear_width_mm: float | None = None,
    place: str | None = None, ground_lengths_mm: list | None = None, max_solves: int = 4,
    edge_positions_mm: list | None = None,
) -> dict:
    """Compare the catalog's ceramic antennas on your own board: which fit, and what efficiency
    each keeps there.

    A small ceramic drives the board's ground, which radiates: the same part gives 44 % on a
    120 mm board and 18 % on a 60 mm one. So a datasheet figure holds only for the vendor's
    board. This solves each part on yours, 1-3 min each.

    ``board_mm`` ``[width, length]``; the part sits in a strip ``antenna_depth_mm`` deep at the
    far end of the length, with ground on both layers up to it. ``clear_width_mm``: only that
    much of the strip, from one corner, is free of copper. ``band_hz`` ``[low, high]``.
    ``parts``: catalog ids or part numbers, else every one whose band covers yours. ``place``
    "corner" or "centre" of the strip, else as on the vendor's board.

    ``ground_lengths_mm`` solves the surest part again on longer or shorter grounds, and
    ``edge_positions_mm`` with its near end that far from the board's corner, up to the middle of
    that edge (for the long edge turn ``board_mm`` round).

    ``max_solves``: one for each of those; the rest for the parts, best published figure first.
    ``max_solves=0`` lists what fits and the vendors' figures, at once.

    Returns ``{ok, ranked, not_fitting, not_modelled, not_solved, solves_failed, ground_sweep,
    edge_sweep, ..., error, notes, next}``. A ranked row: ``expected_efficiency_pct`` on your
    board with ``range_pct``, from ``model_efficiency_pct`` and what the model missed the vendor's
    figure by; ``q``; ``s11_worst_db``, what two matching parts can hold over the band;
    ``bandwidth_10db_mhz``; ``vendor_match``, the vendor's network from line to antenna;
    ``needs_trace``: a printed trace on its far pad belongs to it. ``close_to_best`` marks parts
    the method cannot tell apart.

    NOT a verdict. The vendor's network holds on the vendor's board: start there, settle it with
    a VNA and ``tune_antenna_match``. Needs EMerge (.github/provision_emerge.py).
    """
    try:
        ask = _request(board_mm, band_hz, antenna_depth_mm, substrate, clear_width_mm, place,
                       ground_lengths_mm, max_solves, edge_positions_mm)
        rows, out = _screen(ask, parts)
        _solve_all(ask, rows, out)
    except (ValueError, TypeError) as exc:
        return {"ok": False, "error": str(exc)}
    return _answer(ask, rows, out)


# --- the request -------------------------------------------------------------------


def _number(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _pair(name: str, v: Any, lo: float, hi: float) -> list[float]:
    if (not isinstance(v, (list, tuple)) or len(v) != 2
            or not all(_number(x) and lo <= x <= hi for x in v)):
        msg = f"{name} must be two numbers from {lo:g} to {hi:g}, got {v!r}"
        raise ValueError(msg)
    return [float(x) for x in v]


def _request(board: Any, band: Any, depth: Any, substrate: Any, clear: Any, place: Any,
             lengths: Any, max_solves: Any, positions: Any = None) -> dict:
    from .planar_antenna import resolve_substrate
    width, length = _pair("board_mm", board, 8, 400)
    lo, hi = _pair("band_hz", band, 3e8, 8e9)
    if not lo < hi or hi > 1.5 * lo:
        msg = f"band_hz must be [low, high], at most half an octave wide, got {band!r}"
        raise ValueError(msg)
    if not _number(depth) or not 2 <= depth <= length - 8:
        msg = (f"antenna_depth_mm must be 2 or more and leave 8 mm of ground on a {length:g} mm "
               f"long board, got {depth!r}")
        raise ValueError(msg)
    if clear is not None and (not _number(clear) or not 2 <= clear <= width):
        msg = f"clear_width_mm must be 2 to the board's {width:g}, got {clear!r}"
        raise ValueError(msg)
    if place not in (None, "corner", "centre"):
        msg = f"place must be 'corner' or 'centre', got {place!r}"
        raise ValueError(msg)
    more = [] if lengths is None else lengths
    if not isinstance(more, (list, tuple)) or not all(_number(v) and 8 <= v <= 400 for v in more):
        msg = f"ground_lengths_mm must be a list of 8 to 400, got {lengths!r}"
        raise ValueError(msg)
    spots = [] if positions is None else positions
    if not isinstance(spots, (list, tuple)) or not all(
            _number(v) and 0 <= v < width / 2 for v in spots):
        msg = (f"edge_positions_mm must be a list of 0 to {width / 2:g}, the middle of the edge "
               f"(the other half mirrors it), got {positions!r}")
        raise ValueError(msg)
    if not isinstance(max_solves, int) or isinstance(max_solves, bool) or not (
            0 <= max_solves <= _MAX_SOLVES):
        msg = f"max_solves must be 0 to {_MAX_SOLVES}, got {max_solves!r}"
        raise ValueError(msg)
    if max_solves:
        from .antenna_estimate import emerge_status
        status = emerge_status()
        if not status["available"]:
            msg = f"{status['why']}; max_solves=0 lists what fits without the solver"
            raise ValueError(msg)
    sub = resolve_substrate(substrate)
    return {"width": width, "depth": float(depth), "ground": length - depth, "band": [lo, hi],
            "clear": None if clear is None else float(clear), "place": place,
            "lengths": [float(v) for v in more], "max_solves": max_solves,
            "positions": [float(v) for v in spots],
            "laminate": {k: sub[k] for k in ("thickness_mm", "eps_r", "loss_tangent")}}


# --- which parts --------------------------------------------------------------------


def _model(ask: dict, rig: dict, ground: float | None = None, at: float | None = None) -> dict:
    """The part on the caller's board; ``at`` is its near end's distance from the corner."""
    middle = (ask["width"] - rig["body_mm"][1 if rig["feed"] == "along" else 0]) / 2
    if at is not None and at > middle + 0.01:
        msg = f"the part is in the middle of the edge at {middle:g} mm; beyond that is the mirror"
        raise ValueError(msg)
    return ce.element_model(
        [ground or ask["ground"], ask["width"]], ask["depth"], rig["body_mm"],
        place=ask["place"] or rig["place"], clear_mm=ask["clear"], at_mm=at, feed=rig["feed"],
        edge_mm=rig["edge_mm"], out_mm=rig.get("out_mm"), stub=rig.get("stub"),
        laminate=ask["laminate"])


def _vendor(rig: dict, band: list) -> dict | None:
    """The vendor's figure for a band that holds the middle of this one, and the model's on that
    same board."""
    mid = sum(band) / 2e6
    for r in ce.bench_rows():
        if (r["id"], r["variant"]) == (rig.get("same_as") or rig["id"], rig.get("variant")) and (
                r["band_mhz"][0] <= mid <= r["band_mhz"][1]):
            case = next((c for c in rig["cases"] if c["band_mhz"] == r["band_mhz"]), {})
            return {**r, "published_pct": case.get("efficiency_pct"), "match": case.get("match")}
    return None


def _nearest(id_: str, ground: float) -> dict | None:
    """The vendor board of a part whose ground is nearest in length to this one, among those
    with a published efficiency where there are any."""
    return min((r for r in ce.load_rigs() if r["id"] == id_), default=None,
               key=lambda r: (all(c["efficiency_pct"] is None for c in r["cases"]),
                              abs(math.log(r["ground_mm"][0] / ground))))


def _screen(ask: dict, parts: list | None) -> tuple[list[dict], dict]:
    """The parts that cover the band and fit, best published figure first; and the rest."""
    from silkrein.parts.footprints.antenna_catalog import find_antennas
    lo, hi = (v / 1e6 for v in ask["band"])
    want = None if parts is None else [str(p).lower() for p in parts]
    if want is not None and (not isinstance(parts, (list, tuple)) or not want):
        msg = f"parts must be a list of catalog ids or part numbers, got {parts!r}"
        raise ValueError(msg)
    found = {m["id"]: m for m in find_antennas(antenna_type="chip", limit=1000)["matches"]}
    if want:
        def named(m: dict, w: str) -> bool:
            return w == m["id"].lower() or w in m["mpn"].lower() or any(
                w in a.lower() for a in m.get("aliases") or [])
        if missing := [w for w in want if not any(named(m, w) for m in found.values())]:
            msg = f"parts: not in the catalog: {missing}; find_antennas lists it"
            raise ValueError(msg)
        found = {k: m for k, m in found.items() if any(named(m, w) for w in want)}
    out: dict[str, list] = {"not_fitting": [], "not_modelled": [], "not_solved": []}
    rows = []
    for id_, m in found.items():
        cover = [b for b in m["bands"]
                 if b["f_low_mhz"] <= lo + 0.5 and b["f_high_mhz"] >= hi - 0.5]
        if not cover:
            if want:
                spans = ", ".join(f"{b['f_low_mhz']:g}-{b['f_high_mhz']:g}" for b in m["bands"])
                out["not_fitting"].append({"id": id_, "mpn": m["mpn"],
                                           "why": f"made for {spans} MHz"})
            continue
        said = max((b["efficiency_pct"] or 0 for b in cover), default=0) or None
        row = {"id": id_, "mpn": m["mpn"], "vendor_efficiency_pct": said}
        if (rig := _nearest(id_, ask["ground"])) is None:
            out["not_modelled"].append({**row, "why": ce.not_drawn(id_)})
            continue
        vendor = _vendor(rig, ask["band"])
        if vendor is None:
            out["not_modelled"].append({**row, "why": "the model was never checked on this part "
                                                      "in this band"})
            continue
        try:
            _model(ask, rig)
        except ValueError as exc:
            out["not_fitting"].append({"id": id_, "mpn": m["mpn"], "why": str(exc)})
            continue
        if vendor["published_pct"]:
            row["vendor_efficiency_pct"] = vendor["published_pct"]
        rows.append({**row, "vendor_ground_mm": rig["ground_mm"],
                     "vendor_band_mhz": vendor["band_mhz"], "rig": rig, "vendor": vendor,
                     "vendor_strip_mm": rig["strip_mm"], "vendor_match": vendor["match"],
                     "needs_trace": "stub" in rig})
    rows.sort(key=lambda r: (-(r["vendor_efficiency_pct"] or 0), r["id"]))
    return rows, out


# --- the solves ----------------------------------------------------------------------


def _solve(ask: dict, rig: dict, ground: float | None = None, at: float | None = None) -> dict:
    from .antenna_estimate import emerge_solve
    r = emerge_solve(_model(ask, rig, ground, at), f0_hz=sum(ask["band"]) / 2)
    if not r.get("ok"):
        return {"solve_error": r.get("error") or "the solve failed"}
    fig = ce.figures(r, ask["band"])
    return {"model_efficiency_pct": fig.pop("efficiency_pct"), **fig,
            "bandwidth_10db_mhz": round(ce.bandwidth_hz(r, ask["band"], -10.0) / 1e6, 1)}


def _expected(ask: dict, row: dict, fig: dict) -> dict:
    """The efficiency on this board and its range, from the solve and the vendor board's miss."""
    vendor, own = row["vendor"], fig["model_efficiency_pct"]
    if vendor["published_pct"]:
        two = _moved_db(own, 10 * math.log10(vendor["model_pct"] / vendor["published_pct"]))
        basis = "the model, with half of what it missed on the vendor's board taken off"
    else:                                    # its miss could be any of the parts' of this band
        err = ce.bench_error_db(sum(ask["band"]) / 2)
        two = tuple(_moved_db(own, err[k] or 0.0)[1] for k in ("low", "high"))
        basis = "the model alone: the vendor publishes no efficiency"
    out = max((r["outside_db"] for r in two_ground_error().values()), default=0.0)
    low, high = min(two) - out, max(two) + out
    mid = sum(two) / 2 if vendor["published_pct"] else _moved_db(own, 0.0)[0]
    pct = [round(min(100 * 10 ** (v / 10), _TOP_PCT), 1) for v in (mid, low, high)]
    return {"expected_efficiency_pct": pct[0], "range_pct": pct[1:], "basis": basis}


def _solve_all(ask: dict, rows: list[dict], out: dict) -> None:
    left, seen = ask["max_solves"], {}
    kept, done = len(ask["lengths"]) + len(ask["positions"]), False   # once a part has solved
    for row in rows:
        rig = row["rig"]
        same = repr([rig.get(k) for k in ("body_mm", "place", "feed", "edge_mm", "out_mm", "stub")])
        if same not in seen:
            if left <= (kept if done else 0):
                continue
            left -= 1
            seen[same] = _solve(ask, rig)
            done = done or "solve_error" not in seen[same]
        fig = seen[same]
        row.update(fig if "solve_error" in fig else {**_expected(ask, row, fig), **fig})
    out["solves_failed"] = sum("solve_error" in f for f in seen.values())
    _sweeps(ask, _surest(rows), left, out)


_SWEPT = ("expected_efficiency_pct", "q", "s11_worst_db", "bandwidth_10db_mhz")


def _sweeps(ask: dict, best: dict | None, left: int, out: dict) -> None:
    """The surest part on the other grounds, then at the other places of the edge."""
    used = f"max_solves={ask['max_solves']} was used up"
    for kind, key, values in (("ground", "ground_length_mm", ask["lengths"]),
                              ("edge", "edge_position_mm", ask["positions"])):
        swept: list[dict] = []
        skipped: list[dict] = []
        out[f"{kind}_sweep"], out[f"{kind}_not_solved"] = swept, skipped
        for value in values:
            if best is None or not left:
                why = "no part solved" if best is None and ask["max_solves"] else used
                skipped.append({key: value, "why": why})
                continue
            rig = _nearest(best["id"], value) if kind == "ground" else best["rig"]
            try:
                fig = _solve(ask, rig, **{"ground" if kind == "ground" else "at": value})
            except ValueError as exc:                        # no place for the part there
                skipped.append({key: value, "why": str(exc)})
                continue
            left -= 1
            if "solve_error" in fig:
                out["solves_failed"] += 1
                skipped.append({key: value, "why": fig["solve_error"]})
                continue
            fig |= _expected(ask, {"vendor": _vendor(rig, ask["band"])}, fig)
            swept.append({key: value, "mpn": best["mpn"], **{k: fig[k] for k in _SWEPT}})
        if swept:
            here = ask["ground"] if kind == "ground" else _place_of(ask, best["rig"])
            swept.append({key: round(here, 2), "mpn": best["mpn"],
                          **{k: best[k] for k in _SWEPT}})
            swept.sort(key=lambda r: r[key])


def _place_of(ask: dict, rig: dict) -> float:
    """How far from the corner the part's near end lies when no place is asked for."""
    return _model(ask, rig)["bodies"][0]["y_mm"][0]


def _surest(rows: list[dict]) -> dict | None:
    """The solved part whose range starts highest: of parts that cannot be told apart, one with
    a published figure before one the model alone speaks for."""
    return max((r for r in rows if "range_pct" in r), key=lambda r: r["range_pct"][0],
               default=None)


def _answer(ask: dict, rows: list[dict], out: dict) -> dict:
    ranked, notes = [], []
    done = sorted((r for r in rows if "expected_efficiency_pct" in r),
                  key=lambda r: -r["expected_efficiency_pct"])
    top = done[0]["range_pct"][0] if done else None
    for r in done:
        own = {k: v for k, v in r.items() if k not in ("rig", "vendor")}
        ranked.append({**own, "close_to_best": r["range_pct"][1] >= top})
        if ask["depth"] < r["vendor_strip_mm"] - 0.01:
            notes.append(f"{r['mpn']}: the vendor clears {r['vendor_strip_mm']:g} mm under it, "
                         f"this board {ask['depth']:g}")
        if r["needs_trace"]:
            notes.append(f"{r['mpn']}: the vendor's printed trace on its far pad is in the model; "
                         "openems_emit_chip_antenna_board does not draw it, so copy it from the "
                         "datasheet")
    for r in rows:
        if "expected_efficiency_pct" not in r:
            out["not_solved"].append({
                **{k: r[k] for k in ("id", "mpn", "vendor_efficiency_pct", "vendor_ground_mm")},
                "why": r.get("solve_error") or f"max_solves={ask['max_solves']} was used up"})
    if out["solves_failed"] and not done:
        notes.append("NOTHING WAS COMPARED: every solve failed; the reasons are in not_solved")
    mid, two = sum(ask["band"]) / 2, two_ground_error()
    if not rows:
        notes.append("no modelled part covers the band and fits: a deeper strip, or a trace "
                     "antenna (plan_antenna)")
    if done and done[0]["s11_worst_db"] > -6:
        notes.append(f"even the best holds only {done[0]['s11_worst_db']:g} dB over this band "
                     "behind two matching parts: a longer ground, a narrower band, or a "
                     "switched match")
    near = _surest(done) or (rows[0] if rows else None)
    place = None if near is None else ask["place"] or near["rig"]["place"]
    todo = [] if near is None else [
        (f"openems_emit_chip_antenna_board(mpn={near['mpn']!r}, out_pcb=..., board_mm="
         f"{[ask['ground'] + ask['depth'], ask['width']]}, matching=False, position="
         f"{'corner' if place == 'corner' else 'end'!r}): the vendor's arrangement as a board; "
         "draw the vendor's matching network in"),
        "tune_antenna_match(antenna='measured.s1p', bands_hz=...): the values, from a VNA"]
    return {"ok": True, "is_verdict": False, "ranked": ranked, **out,
            "ground_mm": [round(ask["ground"], 2), ask["width"]], "band_hz": ask["band"],
            "error": {"model_db": ce.bench_error_db(mid), "from_one_ground_to_another": two,
                      "width_over_vendors": ce.bench_width(mid),
                      "reference": "the vendors' own figures on their evaluation boards; those "
                                   "of the metal test box are from web search excerpts"},
            "notes": notes, "next": todo}
