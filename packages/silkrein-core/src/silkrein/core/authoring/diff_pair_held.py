"""SR-2555 — a differential target on a stackup that does not move: width AND gap.

``board.impedance_solve: "width"`` holds the stackup as published
(:mod:`.impedance_width`). A pair on it has two unknowns, so a declared
differential ``impedance_targets`` entry is solved by one stated rule
(:data:`GAP_RULE`):

* **width** (the default): the gap is held and the width solved. The gap is the
  entry's ``gap_mm`` when it gives one, else the fab's minimum clearance
  rounded up to :data:`GAP_GRID_MM`. When that width is below the track floor
  and the gap was NOT the caller's, the gap is widened one grid step at a time
  (a wider gap couples less, so the same Zdiff takes a wider trace) until the
  width fits; a caller's gap is never moved.
* **gap**: the entry gives ``width_mm`` and no ``gap_mm`` (or says
  ``"solve": "gap"``), the width is held and the gap solved, bounded below by
  the clearance floor.

A target the rule cannot meet is a record with ``feasible: False``, a
``status`` (``below_width_floor`` | ``below_gap_floor`` |
``outside_model_range`` | ``unreachable`` | ``invalid_target`` |
``no_geometry``), the ``closest`` achievable pair and no ``width_mm``: the
class keeps its template geometry, no solved width or gap is written to it and
no ``.kicad_dru`` rule records the target. Nothing is clamped to a floor and
called a match.

The models are :mod:`..analysis.line_models`' (through :mod:`..analysis.tline`),
called and not edited; the figure is the line's impedance — under the solder
mask where the stackup declares one. Cost: at most :data:`MAX_WIDTH_SOLVES`
width solve per target (about 2 s each on a loaded box, SR-3148) plus at most
:data:`MAX_EVALUATIONS` single evaluations of the pair model.

Without ``impedance_solve: "width"``, and for a class's built-in default target
that no entry declares, :mod:`.diff_pair_impedance` solves as it did — until
that solve lands below a floor (SR-3161): then the target comes here too
(:func:`bounded_class_target`), starting from the class's template gap.
"""
from __future__ import annotations

import math

#: The grid a defaulted or widened gap sits on (mm): about one mil.
GAP_GRID_MM = 0.025
#: Past this many dielectric heights of gap the two traces no longer couple,
#: so widening further cannot raise the width any more.
MAX_GAP_HEIGHTS = 5.0
#: Bounds on the work one target costs (module docstring).
MAX_WIDTH_SOLVES = 1
MAX_EVALUATIONS = 24
#: A solved pair must read within this of its target (as the SR-2641 solve).
_MATCH_TOL = 0.02
_EPS = 1e-9

GAP_RULE = (
    "width solve (default): the gap is held at the entry's gap_mm, else at the "
    f"fab's minimum clearance rounded up to a {GAP_GRID_MM:g} mm grid, and the "
    "width is solved; a width below the track floor widens a gap the caller did "
    f"not give, one {GAP_GRID_MM:g} mm step at a time up to {MAX_GAP_HEIGHTS:g} "
    "dielectric heights, and is refused when no gap fits (a caller's gap is "
    "never moved). gap solve (width_mm without gap_mm, or solve: 'gap'): the "
    "width is held and the gap solved, no tighter than the clearance floor")

SOLVE_KEYS = ("width", "gap")


def pair_floors(board, design_rules=None) -> dict:
    """``{track_mm, track_source, gap_mm, gap_source}`` — the stricter of the
    fab profile's minimum and the board's own rule, per field, as the net-class
    floor clamp (:func:`.impedance_width.width_floor`)."""
    from .board_spec_fabs import get_fab_profile
    from .board_spec_rules import resolve_design_rules
    from .impedance_width import width_floor
    dr = design_rules or resolve_design_rules(board)
    track, track_source = width_floor(board, dr)
    profile = get_fab_profile(board.fab_profile)
    if dr.min_clearance_mm > profile.min_clearance_mm:
        gap, gap_source = dr.min_clearance_mm, "board.design_rules.min_clearance_mm"
    else:
        gap, gap_source = (profile.min_clearance_mm,
                           f"fab profile {profile.key} min_clearance_mm")
    return {"track_mm": track, "track_source": track_source,
            "gap_mm": gap, "gap_source": gap_source}


def default_gap(gap_floor_mm: float) -> float:
    """The clearance floor rounded UP to :data:`GAP_GRID_MM`."""
    return round(math.ceil(gap_floor_mm / GAP_GRID_MM - 1e-6) * GAP_GRID_MM, 4)


def solve_mode(entry: dict) -> tuple[str | None, str | None]:
    """``(mode, error)`` for one ``impedance_targets`` entry: ``"width"`` or
    ``"gap"``, or ``None`` with what is wrong."""
    mode = entry.get("solve")
    if mode is None:
        mode = "gap" if (entry.get("width_mm") is not None
                         and entry.get("gap_mm") is None) else "width"
    if mode not in SOLVE_KEYS:
        return None, f"'solve' must be one of {list(SOLVE_KEYS)}, got {mode!r}"
    if mode == "gap" and entry.get("width_mm") is None:
        return None, "solve 'gap' holds the width: it needs 'width_mm'"
    for key in ("width_mm", "gap_mm"):
        if entry.get(key) is not None:
            try:
                ok = 0.0 < float(entry[key]) < float("inf")
            except (TypeError, ValueError):
                ok = False
            if not ok:
                return None, f"{key!r} must be a positive number, got {entry[key]!r}"
    return str(mode), None


class _Pair:
    """The pair model on one layer geometry, counting what it is asked."""

    def __init__(self, geo: dict):
        self.geo, self.evaluations, self.width_solves = geo, 0, 0

    def z(self, width: float, gap: float) -> float | None:
        """The line's Zdiff; ``None`` outside the model's validated range."""
        from ..analysis.tline import OutsideModelRange, line_zdiff_for
        self.evaluations += 1
        try:
            return float(line_zdiff_for(self.geo, width, gap))
        except OutsideModelRange:
            return None

    def width_for(self, zdiff: float, gap: float) -> float:
        from ..analysis.tline import solve_width_for_geometry
        self.width_solves += 1
        return float(solve_width_for_geometry(self.geo, zdiff, gap))

    def why_not(self, width: float, gap: float) -> str:
        from ..analysis.tline import geometry_out_of_range
        return "; ".join(geometry_out_of_range(self.geo, width, gap)) or (
            "the pair model returned no figure")

    def height(self) -> float:
        """Dielectric height to the nearest reference plane."""
        return float(min(self.geo.get("heights_mm") or (self.geo["height_mm"],)))

    def widest_gap(self, width: float) -> float:
        """The widest gap worth trying, on the grid: still inside the model's
        range (``s/w``, ``s/h``) and no more than :data:`MAX_GAP_HEIGHTS`."""
        from ..analysis.line_models import LIMITS, MICROSTRIP_MODEL
        lim = LIMITS[MICROSTRIP_MODEL]
        top = min(MAX_GAP_HEIGHTS * self.height(), lim["s/w"][1] * width,
                  lim["s/h"][1] * self.height())
        return round(math.floor(top / GAP_GRID_MM + 1e-6) * GAP_GRID_MM, 4)


def _widen(pair: _Pair, zdiff: float, width: float,
           gap: float) -> tuple[float | None, dict | None]:
    """The first grid gap past ``gap`` at which a ``width`` pair reads at least
    ``zdiff`` (so the solved width is at least ``width``); ``None`` and the
    widest pair tried (``None`` when there is no wider gap to try) when no gap
    does. Zdiff rises with the gap, so the grid is bisected."""
    top = pair.widest_gap(width)
    steps = round((top - gap) / GAP_GRID_MM)
    z_top = pair.z(width, top) if steps >= 1 else None
    if z_top is None:
        return None, None
    closest = {"width_mm": width, "gap_mm": top, "zdiff_ohm": round(z_top, 2)}
    if z_top < zdiff:
        return None, closest
    lo, hi = 0, steps                     # lo fails, hi fits
    while hi - lo > 1:
        mid = (lo + hi) // 2
        z = pair.z(width, round(gap + mid * GAP_GRID_MM, 4))
        if z is not None and z >= zdiff:
            hi = mid
        else:
            lo = mid
    return round(gap + hi * GAP_GRID_MM, 4), closest


def _basis(geo: dict) -> str:
    from ..analysis.tline import BASIS_BARE, impedance_basis
    return impedance_basis(geo) or BASIS_BARE


def _base(pair: _Pair, zdiff: float, floors: dict, mode: str) -> dict:
    from ..analysis.tline import geometry_model
    return {"kind": pair.geo["kind"], "solved": mode, "target_ohm": zdiff,
            "basis": _basis(pair.geo),
            "width_floor_mm": floors["track_mm"],
            "width_floor_source": floors["track_source"],
            "gap_floor_mm": floors["gap_mm"], "gap_floor_source": floors["gap_source"],
            "model": geometry_model(pair.geo, differential=True), "rule": GAP_RULE}


def _cost(pair: _Pair) -> dict:
    return {"width_solves": pair.width_solves, "evaluations": pair.evaluations}


def _no(base: dict, pair: _Pair | None, status: str, reason: str, **extra) -> dict:
    return {**base, "feasible": False, "status": status, "reason": reason,
            "achieved_ohm": None, **extra, **(_cost(pair) if pair else {})}


def _solved(base: dict, pair: _Pair, width: float, gap: float, zdiff: float,
            **extra) -> dict:
    """The verdict on a candidate pair: solved, or why it is not a match."""
    got = pair.z(width, gap)
    if got is None:
        return _no(base, pair, "outside_model_range", (
            f"{zdiff:g} ohm would be about {width:g} mm at a {gap:g} mm gap, but "
            f"{pair.why_not(width, gap)}"), **extra)
    if abs(got / zdiff - 1.0) > _MATCH_TOL:
        return _no(base, pair, "unreachable", (
            f"no pair the solve can reach gives {zdiff:g} ohm: the nearest is "
            f"{width:g} mm at a {gap:g} mm gap, {got:.1f} ohm"),
            closest={"width_mm": width, "gap_mm": gap, "zdiff_ohm": round(got, 2)}, **extra)
    return {**base, "feasible": True, "status": "solved", "width_mm": width,
            "gap_mm": gap, "achieved_ohm": round(got, 2),
            "error_pct": round(100.0 * (got / zdiff - 1.0), 3), **extra, **_cost(pair)}


def _solve_width(pair: _Pair, base: dict, zdiff: float, floors: dict,
                 gap_mm: float | None, start_gap_mm: float | None = None) -> dict:
    w_floor, g_floor = floors["track_mm"], floors["gap_mm"]
    held = gap_mm is not None
    if held:
        gap, source = float(gap_mm), "caller"
    elif start_gap_mm is not None and float(start_gap_mm) >= g_floor - _EPS:
        gap, source = float(start_gap_mm), "class_template"
    else:
        gap, source = default_gap(g_floor), "fab_min_clearance"
    if gap < g_floor - _EPS:
        return _no(base, pair, "below_gap_floor", (
            f"gap_mm {gap:g} is below the {g_floor:g} mm clearance floor "
            f"({floors['gap_source']})"), gap_source=source, requested_gap_mm=gap,
            closest=None)
    at_floor = pair.z(w_floor, gap)
    if at_floor is None:
        return _no(base, pair, "outside_model_range", (
            f"a {w_floor:g} mm pair at a {gap:g} mm gap cannot be read: "
            f"{pair.why_not(w_floor, gap)}"), gap_source=source)
    extra: dict = {"gap_source": source}
    if at_floor < zdiff:        # the target needs a trace narrower than the floor
        fits, widest = _widen(pair, zdiff, w_floor, gap)
        if held or fits is None:
            need = round(pair.width_for(zdiff, gap), 3)
            closest = {"width_mm": w_floor, "gap_mm": gap, "zdiff_ohm": round(at_floor, 2)}
            if held:
                why = ("gap_mm is the caller's and is not moved"
                       + (f" (a {fits:g} mm gap would fit)" if fits else ""))
            elif widest is None:
                why = "there is no wider gap inside the pair model's range to try"
            else:
                why, closest = f"no gap up to {widest['gap_mm']:g} mm fits either", widest
            return _no(base, pair, "below_width_floor", (
                f"{zdiff:g} ohm at a {gap:g} mm gap needs a {need:g} mm trace, below "
                f"the {w_floor:g} mm floor ({floors['track_source']}); {why}. The "
                f"closest pair on the floor is {closest['width_mm']:g} mm at a "
                f"{closest['gap_mm']:g} mm gap, {closest['zdiff_ohm']:g} ohm"),
                gap_source=source, requested_gap_mm=gap, required_width_mm=need,
                zdiff_at_floor_ohm=round(at_floor, 2), closest=closest,
                **({"fits_at_gap_mm": fits} if fits else {}))
        extra = {"gap_source": "widened", "gap_widened_from_mm": gap,
                 "zdiff_at_floor_ohm": round(at_floor, 2),
                 **({"gap_widened_from": source} if source == "class_template" else {})}
        gap = fits
    # max(): 1 um rounding across a floor that is off that grid
    width = max(round(pair.width_for(zdiff, gap), 3), w_floor)
    return _solved(base, pair, width, gap, zdiff, width_source="solved", **extra)


def _solve_gap(pair: _Pair, base: dict, zdiff: float, floors: dict,
               width_mm: float) -> dict:
    from ..analysis.line_models import solve_monotone
    w_floor, g_floor = floors["track_mm"], floors["gap_mm"]
    width = float(width_mm)
    extra = {"width_source": "caller", "gap_source": "solved"}
    if width < w_floor - _EPS:
        return _no(base, pair, "below_width_floor", (
            f"width_mm {width:g} is below the {w_floor:g} mm track floor "
            f"({floors['track_source']})"), requested_width_mm=width, closest=None, **extra)
    tight = pair.z(width, g_floor)
    if tight is None:
        return _no(base, pair, "outside_model_range", (
            f"a {width:g} mm pair at the {g_floor:g} mm clearance floor cannot be "
            f"read: {pair.why_not(width, g_floor)}"), **extra)
    if tight > zdiff:
        return _no(base, pair, "below_gap_floor", (
            f"{zdiff:g} ohm at {width:g} mm needs a gap tighter than the {g_floor:g} mm "
            f"clearance floor ({floors['gap_source']}): at the floor the pair is "
            f"{tight:.1f} ohm, the lowest this width reaches. Widen the trace"),
            requested_width_mm=width, zdiff_at_floor_ohm=round(tight, 2),
            closest={"width_mm": width, "gap_mm": g_floor, "zdiff_ohm": round(tight, 2)},
            **extra)
    top = max(pair.widest_gap(width), g_floor)
    loose = pair.z(width, top) if top > g_floor else tight
    if loose is None or loose < zdiff:
        z_txt = "no figure" if loose is None else f"{loose:.1f} ohm"
        return _no(base, pair, "unreachable", (
            f"{zdiff:g} ohm is above what a {width:g} mm pair reaches at any gap up "
            f"to {top:g} mm ({z_txt}). Narrow the trace"), requested_width_mm=width,
            closest={"width_mm": width, "gap_mm": top,
                     "zdiff_ohm": None if loose is None else round(loose, 2)}, **extra)

    def z(gap: float) -> float:
        got = pair.z(width, gap)
        if got is None:         # both ends are inside the range, so the span is
            raise ValueError(pair.why_not(width, gap))
        return got

    gap = g_floor if tight == zdiff else max(g_floor, round(
        solve_monotone(z, zdiff, g_floor, top, tol=1e-4, max_iter=12), 3))
    return _solved(base, pair, width, gap, zdiff, **extra)


def solve_pair(geo: dict | None, zdiff: float | None, floors: dict, *,
               gap_mm: float | None = None, width_mm: float | None = None,
               solve: str | None = None, layer: str = "F.Cu",
               start_gap_mm: float | None = None) -> dict:
    """One differential target on one :func:`..analysis.tline.layer_geometry`.

    Returns ``{feasible, status, solved: "width" | "gap", target_ohm,
    achieved_ohm, basis: "masked" | "bare_copper", width_floor_mm, gap_floor_mm,
    model, rule, width_solves, evaluations, …}`` and, when solved, ``width_mm``,
    ``gap_mm``, ``width_source`` / ``gap_source`` and ``error_pct``. A refusal
    has a ``reason``, no ``width_mm`` and, where one exists, the ``closest``
    pair on the floor (module docstring).

    ``start_gap_mm`` (SR-3161) is the gap a width solve starts from when the
    caller gave none — a net class's template gap — instead of the clearance
    floor's grid default; it is still widened (it is not the caller's), and a
    start below the clearance floor falls back to that default."""
    entry = {"gap_mm": gap_mm, "width_mm": width_mm, "solve": solve}
    mode, wrong = solve_mode(entry)
    try:
        zdiff = float(zdiff)
    except (TypeError, ValueError):
        zdiff = None
    stub = {"solved": mode, "target_ohm": zdiff, "rule": GAP_RULE}
    if wrong or zdiff is None or not 0.0 < zdiff < float("inf"):
        return _no(stub, None, "invalid_target", wrong or "it has no positive 'zdiff'")
    if geo is None:
        return _no(stub, None, "no_geometry", (
            f"layer {layer!r} is not a copper layer of the stackup with a reference "
            f"plane, or a dielectric beside it has no height or dielectric constant"))
    pair = _Pair(geo)
    base = _base(pair, zdiff, floors, mode)
    try:
        if mode == "gap":
            return _solve_gap(pair, base, zdiff, floors, width_mm)
        return _solve_width(pair, base, zdiff, floors, gap_mm, start_gap_mm)
    except ValueError as exc:       # OutsideModelRange inside a solve
        return _no(base, pair, "outside_model_range", str(exc))


def solve_declared_target(board, tgt: dict, entry: dict, cls: dict | None = None,
                          floors: dict | None = None,
                          start_gap_mm: float | None = None) -> dict:
    """The build-side record for one declared target on ``board``'s held
    stackup: :func:`solve_pair` plus the SR-2641 record keys (``netclass``,
    ``zdiff_ohm``, ``layer``, ``source``, ``achieved_zdiff_ohm``, the
    ``template_*`` figures and, on an outer layer, ``solved_for`` with both the
    bare and the masked figure). A refusal carries the ``warning`` the build
    prints. ``cls`` is the class dict (read, not written)."""
    from ..analysis.tline import layer_geometry
    from .board_spec_mask import analysis_stack
    from .diff_pair_impedance import _r2, _solved_for, zdiff_of
    geo = layer_geometry(analysis_stack(board), tgt["layer"])
    got = solve_pair(geo, tgt["zdiff_ohm"], floors or pair_floors(board),
                     gap_mm=entry.get("gap_mm"), width_mm=entry.get("width_mm"),
                     solve=entry.get("solve"), layer=tgt["layer"],
                     start_gap_mm=start_gap_mm)
    head = {k: tgt[k] for k in ("netclass", "zdiff_ohm", "layer", "source")}
    if not got["feasible"]:
        return {**head, **got, "warning": (
            f"differential target for {tgt['netclass']!r} is NOT met: "
            f"{tgt['zdiff_ohm']:g} ohm on {tgt['layer']}: {got['status']} - "
            f"{got['reason']}. No width or gap was written for it: the class keeps "
            f"its template geometry and no rule records the target")}
    width, gap = got["width_mm"], got["gap_mm"]
    rec = {**head, **got, "achieved_zdiff_ohm": got["achieved_ohm"],
           **_solved_for(geo, width, gap)}
    if cls is not None:
        old_w = float(cls.get("diff_pair_width") or cls.get("track_width"))
        old_gap = float(cls["diff_pair_gap"])
        rec.update(template_width_mm=old_w, template_gap_mm=old_gap,
                   template_zdiff_ohm=_r2(zdiff_of(geo, old_w, old_gap)))
    notes = []
    if got.get("gap_source") == "widened":
        start = "class template" if got.get("gap_widened_from") else "default"
        notes.append(
            f"net class {tgt['netclass']!r}: {tgt['zdiff_ohm']:g} ohm at the "
            f"{got['gap_widened_from_mm']:g} mm {start} gap needs a trace below the "
            f"{got['width_floor_mm']:g} mm floor, so the gap was widened to {gap:g} mm "
            f"({width:g} mm trace)")
    asked = entry.get("width_mm")
    if got["solved"] == "width" and asked is not None and abs(float(asked) - width) > 5e-4:
        notes.append(
            f"net class {tgt['netclass']!r}: width_mm {float(asked):g} is not used "
            f"(the gap is held and the width solved: {width:g} mm); drop gap_mm or "
            f"say solve: 'gap' to hold the width")
    if notes:
        rec["notes"] = notes
    return rec


def apply_declared_target(board, tgt: dict, entry: dict, cls: dict) -> dict:
    """:func:`solve_declared_target`, and on a solved target the class's
    ``diff_pair_width`` / ``track_width`` / ``diff_pair_gap`` written IN PLACE.
    A refused target leaves ``cls`` exactly as it was."""
    rec = solve_declared_target(board, tgt, entry, cls)
    if rec["feasible"]:
        cls["diff_pair_width"] = cls["track_width"] = rec["width_mm"]
        cls["diff_pair_gap"] = rec["gap_mm"]
    return rec


def bounded_class_target(board, tgt: dict, entry: dict | None, cls: dict,
                         floors: dict) -> dict:
    """SR-3161 — a target the unbounded solve (:mod:`.diff_pair_impedance`: the
    width at the class gap, written whatever comes out) put below the fab's
    track or clearance floor: re-solved by :data:`GAP_RULE` and written IN
    PLACE when it fits, refused (``cls`` untouched) when it does not.

    Always a width solve: the gap is the entry's ``gap_mm`` when it gives one
    (held, never moved: below the clearance floor it is ``below_gap_floor``),
    else the class's template gap, widened like any gap the caller did not
    give. The record says ``floor_bounded: True``."""
    gap = (entry or {}).get("gap_mm")
    rec = solve_declared_target(
        board, tgt, {"gap_mm": gap}, cls, floors,
        start_gap_mm=float(cls["diff_pair_gap"]))
    rec["floor_bounded"] = True
    if rec["feasible"]:
        cls["diff_pair_width"] = cls["track_width"] = rec["width_mm"]
        cls["diff_pair_gap"] = rec["gap_mm"]
    return rec


def fab_pair_warnings(board) -> list[dict]:
    """SR-3161 — ``validate_against_fab`` items: one per DECLARED differential
    ``impedance_targets`` entry the fab's floors refuse on ``board``'s stackup
    (held or back-solved), the twin of :func:`.impedance_width.fab_warnings`.

    The board spec has no net classes, so a class's built-in default target
    (``DiffPair_USB`` = 90 ohm) is not seen here, and an entry without
    ``gap_mm`` starts from the clearance floor's grid gap rather than the class
    template's (the verdict on the width floor does not depend on where the
    widening starts). The build's own record is the authority."""
    if not getattr(board, "controlled_impedance", False):
        return []
    from ..analysis.tline import layer_geometry
    from .board_spec_mask import analysis_stack
    from .diff_pair_impedance import is_differential_target, target_zdiff
    from .impedance_width import holds_stackup
    entries = [t for t in getattr(board, "impedance_targets", None) or ()
               if is_differential_target(t) and target_zdiff(t) is not None]
    if not entries:
        return []
    stack, floors, held = analysis_stack(board), pair_floors(board), holds_stackup(board)
    out = []
    for t in entries:
        layer = str(t.get("layer") or "F.Cu")
        # the height path is always a width solve at the entry's gap (SR-2641)
        kw = ({"width_mm": t.get("width_mm"), "solve": t.get("solve")} if held else {})
        got = solve_pair(layer_geometry(stack, layer), target_zdiff(t), floors,
                         gap_mm=t.get("gap_mm"), layer=layer, **kw)
        if got["feasible"]:
            continue
        name = t.get("netclass") or "/".join(str(n) for n in t.get("pair") or ())
        out.append({"rule": "impedance differential", "severity": "warning",
                    "net": name, "requested": target_zdiff(t), "minimum": None,
                    "status": got["status"], "closest": got.get("closest"),
                    "message": (f"differential impedance target {name!r} "
                                f"({target_zdiff(t):g} ohm on {layer}) is NOT met: "
                                f"{got['reason']}")})
    return out
