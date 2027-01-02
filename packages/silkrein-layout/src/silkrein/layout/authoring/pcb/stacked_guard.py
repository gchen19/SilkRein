"""SR-1794 — a board whose parts have no position must not ship as one stack.

``build_pcb`` emits each footprint at its board pose, falling back to the
schematic ``at_mm`` — and ``at_mm`` itself defaults to ``(100, 50)``. So a spec
that carries no position hints, built with the default ``place_board=False``,
put EVERY footprint on the same point: 59 ``shorting_items`` on a 10-part buck,
``ok: true``, and not one warning. The agent calling the tool the obvious way
got the worst board the tool can produce, silently.

The guard is geometric, not provenance-based: two different refs on the same
board side at the identical origin are a stack whether the coordinate was
defaulted or typed. That keeps it byte-neutral for every caller that gives its
parts distinct positions (no pair coincides ⇒ nothing here runs), and for
``place_board=True`` (the guard is skipped — the placer already runs).

``place_board`` is tri-state for this reason. ``None`` — the default, "the
caller did not choose" — is where the guard acts. An explicit ``False`` is a
deliberate "emit exactly these coordinates" (a fixture that WANTS a stack, a
re-emit of a perturbed board): the coordinates are honoured, but the stack is
still named in ``warnings``, so it is never silent.

What it does when it finds a stack:

* **every part is stacked** (the no-hints spec): switch the build to the
  ordinary ``place_board`` path. The board is then byte-identical to what
  ``place_board=True`` emits — the cascade placer is deterministic and costs
  ~0.2 s on a 10-part board — and the result says so in ``warnings`` and in
  ``placement["auto_placed"]``.
* **some parts carry a distinct position** (a mixed spec): those are handed to
  the placer as hard anchors at exactly the pose the spec gave them, and only
  the stacked parts are arranged around them.

A board of a ``placement`` block, or of a plan made from one, may have two parts on
one point that do not touch there, as their shapes say (a frame round a part).
Those are no stack. Parts that do touch, as an edited plan can put them, stay as
well, since the placer that would part them knows nothing of the block. They are
in ``warnings``, and the build is not ``ok`` when they short or their courtyards
overlap, as for any two parts of a plan (#1207, :func:`fail_plan`).

Either way the caller is told which refs had no position and what was done.
"""
from __future__ import annotations

from itertools import combinations
from pathlib import Path

from silkrein.core.constraints import Constraint, Constraints
from silkrein.core.unrun_check import mark

from .emit_geom import _effective_pose
from .outline_fit import _BUILD_FATAL, _collisions_by_kind, placement_collisions

# Two origins closer than this are the same point. The emitter prints poses at
# 4 decimals, so anything tighter is indistinguishable in the file anyway.
_COINCIDENT_MM = 1e-4

_MAX_REFS_IN_WARNING = 24


def _side(part) -> str:
    return "B" if str(getattr(part, "layer", "F.Cu")).startswith("B") else "F"


def find_stacks(parts) -> list[list[str]]:
    """Groups of ≥2 distinct refs whose footprint origins coincide on one board
    side, each group in spec order, groups in order of first appearance.

    A multi-unit part is several ``PartSpec`` rows sharing one ``ref`` and one
    footprint; only its first row counts.
    """
    seen: set[str] = set()
    groups: dict[tuple, list[str]] = {}
    for p in parts:
        if p.ref in seen:
            continue
        seen.add(p.ref)
        x, y, _rot = _effective_pose(p)
        key = (_side(p), round(x / _COINCIDENT_MM), round(y / _COINCIDENT_MM))
        groups.setdefault(key, []).append(p.ref)
    return [refs for refs in groups.values() if len(refs) > 1]


def _ref_list(refs: list[str]) -> str:
    if len(refs) <= _MAX_REFS_IN_WARNING:
        return ", ".join(refs)
    more = len(refs) - _MAX_REFS_IN_WARNING
    return ", ".join(refs[:_MAX_REFS_IN_WARNING]) + f", … (+{more} more)"


def _meeting(circuit, stacks) -> list[list[str]]:
    """#162: the parts of the ``stacks`` that touch another one there, where the real shapes are
    known; else all."""
    from .floorplan.verdict import by_shape
    shapes = by_shape(circuit) if stacks else None
    return touching(stacks, shapes)


def touching(stacks, shapes) -> list[list[str]]:
    """Of each of the ``stacks`` the parts that touch another one there; all without ``shapes``."""
    if shapes is None:
        return stacks
    met = [{r for p in combinations(g, 2) if shapes.touch(*p) for r in p} for g in stacks]
    return [[r for r in g if r in m] for g, m in zip(stacks, met, strict=True) if m]


#: What :func:`fail_plan` says of them.
ON_HOLE = "part(s) are on a mounting hole of the board"


def fail_plan(fit: dict, circuit, nets, shapes, warnings_out: list, report=None) -> None:
    """#1207: what fails the build of a plan that did not ask for its coordinates as they are
    (``place_board=False``): two parts in each other, or a part on a mounting hole.
    ``report``: the placer's, when it ran; what it left on a hole has a warning."""
    if shapes is None or not circuit.by_shape:
        return
    if report is None:
        fit["as_planned"] = True
    _fail_overlaps(fit, circuit, nets, shapes, warnings_out)
    on = shapes.at_holes(touching=True)
    if on:
        fit.update(ok=False, severity="error", parts_on_mounting_holes=on)
        told = (report or {}).get("footprints_in_keepout") or ()
        if any(row.get("kind") == "mounting_hole" for row in told):
            return
        warnings_out.append(
            f"{len(on)} {ON_HOLE}: "
            f"{', '.join(r['ref'] + ' on ' + r['hole'] for r in on)}. Move them in the placement "
            "plan, or move the hole.")


def _fail_overlaps(fit: dict, circuit, nets, shapes, warnings_out: list) -> None:
    """Two parts that short or whose courtyards overlap, on one point or not. ``fit``, the
    ``outline_fit`` of the build, has them as :func:`~.outline_fit.apply_placement_verdict` names
    what the placer could not part. Those that are no stack, which has a warning, get one here."""
    had = fit.get("placement_collisions") or []
    refs = fit.get("placement_overlap_refs") or []
    told = {frozenset(p) for p in refs}
    pairs = [list(p) for p in shapes.met if frozenset(p) not in told]
    hits = shapes.collisions(pairs, placement_collisions(circuit.parts, nets, pairs, drawn=False))
    hits = [h for h in hits if h["kind"] in _BUILD_FATAL]
    if not hits:
        return
    fit.update(ok=False, severity="error", placement_collisions=had + hits,
               placement_courtyard_overlaps=len(refs) + len(hits),
               placement_overlap_refs=refs + [h["refs"] for h in hits])
    stacks = [set(g) for g in find_stacks(circuit.parts)]
    rest = [h for h in hits if not any(g.issuperset(h["refs"]) for g in stacks)]
    if rest:
        warnings_out.append(
            f"{len(rest)} pair(s) of parts are in each other: "
            f"{'; '.join(_collisions_by_kind(rest))}. Move one of each pair in the placement plan, "
            "or give the board more room if the placer put them there.")


def with_sidecar(circuit, anchors: dict, sidecar: dict) -> dict:
    """The recipe's and the held ``anchors`` with the ``sidecar`` over them, but for the parts of
    :func:`_planned`."""
    keep = _planned(circuit) & anchors.keys()
    return {**anchors, **{ref: c for ref, c in sidecar.items() if ref not in keep}}


def _planned(circuit) -> set[str]:
    """#1207: the parts of a plan of a ``placement`` block that have a pose in it. When the default
    placer runs for parts the plan does not name, no recipe and no sidecar moves the others: they
    do not when the plan names all."""
    return {p.ref for p in circuit.parts if circuit.by_shape and p.pcb_at_mm is not None}


def resolve_stacked_default(
    circuit,
    *,
    place_board: bool | None,
    extra_constraints: Constraints | None,
    out_path,
    warnings_out: list,
) -> tuple:
    """Decide what an un-placed build does about stacked parts.

    Returns ``(place_board, extra_constraints, info)``. With no stack — or with
    ``place_board`` already on — the inputs come back untouched and ``info`` is
    ``None``, so the build is byte-identical to before. A spec with a ``placement``
    block is placed by it unless ``place_board=False``, stacked or not. An explicit
    ``place_board=False`` keeps the stack (same bytes as before) but appends
    the warning. Otherwise (``place_board=None``, the default)
    ``place_board`` comes back ``True``, the positioned parts (if any) are added
    to ``extra_constraints`` as hard anchors, a warning naming the stacked refs
    is appended to ``warnings_out``, and ``info`` describes the decision for
    ``result["placement"]["auto_placed"]``.
    """
    if place_board:
        return place_board, extra_constraints, None
    if circuit.placement is not None:      # #162: the block asks for the placement itself
        if place_board is None:
            return True, extra_constraints, None
        warnings_out.append(
            "the spec's placement block was not used: place_board=False was passed. Omit "
            "place_board (or pass True) to have the board placed by it.")
    stacks = find_stacks(circuit.parts)
    if stacks and (circuit.by_shape or circuit.placement is not None):
        # #162: the block may put two parts on one point; what is posed is not placed again
        posed = {p.ref for p in circuit.parts if p.pcb_at_mm is not None}
        made = _meeting(circuit, [g for g in stacks if posed.issuperset(g)])
        stacks = [g for g in stacks if not posed.issuperset(g)]
        if place_board is False:
            stacks += made
        elif made:
            refs = [r for g in made for r in g]
            warnings_out.append(
                f"{len(refs)} part(s) are STACKED on one point and touch there: "
                f"{_ref_list(refs)}. They are where their pcb_at_mm puts them: the default "
                "placer does not know the placement block they come from. Correct the plan, or "
                "place the spec with its block again.")
    if not stacks:
        return place_board, extra_constraints, None

    stacked = [r for g in stacks for r in g]
    if place_board is False:
        warnings_out.append(
            f"{len(stacked)} part(s) are STACKED on one point — a board of "
            f"shorts: {_ref_list(stacked)}. They were left there because "
            "place_board=False was passed explicitly. Omit place_board (or "
            "pass True) to have them placed, or give every part at_mm / "
            "pcb_at_mm.")
        return place_board, extra_constraints, None
    planned = _planned(circuit)            # #1207: one that shares its point with the unposed stays
    stacked = [r for r in stacked if r not in planned]
    stacked_set = set(stacked)
    held: list[str] = []
    anchors: dict[str, Constraint] = {}
    for p in circuit.parts:
        if p.ref in stacked_set or p.ref in anchors:
            continue
        x, y, rot = _effective_pose(p)
        anchors[p.ref] = Constraint(
            ref=p.ref, x_mm=x, y_mm=y, rotation_deg=rot,
            reason="position given by the spec; held while the "
                   "unpositioned parts are placed around it")
        held.append(p.ref)

    if anchors:
        merged = dict(anchors)
        if extra_constraints is not None:
            # A recipe-compiled anchor is more specific than "where the spec
            # happened to put it" — it wins for the same ref.
            merged.update(extra_constraints.fixed)
            merged.update({r: anchors[r] for r in planned})
        extra_constraints = Constraints(
            version=extra_constraints.version if extra_constraints is not None else 1,
            path=(extra_constraints.path if extra_constraints is not None
                  else Path(str(out_path))),
            fixed=merged)

    msg = (
        f"{len(stacked)} part(s) had no usable board position and would have "
        f"been emitted STACKED on one point — a board of shorts: "
        f"{_ref_list(stacked)}. place_board was not set; the board placer "
        f"was run for them")
    if held:
        msg += (f"; the {len(held)} part(s) with a distinct position "
                f"({_ref_list(held)}) were held where the spec put them")
    msg += (". Pass place_board=True to make this explicit, give every part "
            "at_mm / pcb_at_mm to pin the layout yourself, or pass "
            "place_board=False to emit the raw coordinates as they are.")
    warnings_out.append(msg)

    info = {
        "reason": "stacked_default_position",
        "stacked_refs": stacked,
        "held_refs": held,
        "mode": "anchored" if held else "full",
    }
    return True, extra_constraints, info


def place_stacked(place_fn, info: dict, *, circuit, warnings_out: list,
                  extra_constraints, **place_kw) -> tuple:
    """Run the placer for a stacked board; returns ``(placement_report, circuit,
    place_board)``.

    The un-placed build never called the placer, so it could never fail in it.
    If the placer refuses this circuit, fall back to exactly what the build did
    before — the stacked board — rather than turning a build that used to
    complete into an exception; but say, loudly, that the board is stacked. The
    guard must never report a fix it did not deliver.
    """
    try:
        report, placed = place_fn(
            place_board=True, circuit=circuit, warnings_out=warnings_out,
            extra_constraints=extra_constraints, **place_kw)
    except Exception as exc:  # any placer failure ⇒ old behaviour, flagged
        info["residual_stacked_refs"] = list(info["stacked_refs"])
        info["placer_error"] = f"{type(exc).__name__}: {exc}"
        warnings_out.append(
            "the board placer FAILED on this circuit "
            f"({info['placer_error']}), so the parts named above are still "
            "STACKED on one point — this board is not usable as emitted. Give "
            "them at_mm / pcb_at_mm positions.")
        # SR-3354: the placer refuses a circuit with a ValueError; anything else is a defect
        warnings_out += mark(info, exc, expected=(ValueError,), what="board placer")
        return {"auto_placed": info}, circuit, False
    left = _meeting(placed, find_stacks(placed.parts))
    info["residual_stacked_refs"] = [r for g in left for r in g]
    if left:
        warnings_out.append(
            "the board placer left parts STACKED on one point — this board is "
            "not usable as emitted: " + _ref_list(info["residual_stacked_refs"]))
    return dict(report or {}, auto_placed=info), placed, True
