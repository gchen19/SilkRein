"""A spec's ``placement`` block: place the circuit by the brief instead of the cascade.

Everything a project already says about where parts go is read into the one brief, so all of it is
solved together and reported together: the block itself, ``pcb_at_mm`` and the
``.constraints.json`` sidecar (poses, edges, regions, ``relative_to``), a part's ``edge``,
``placement_prefs.keep_together`` and the board's keepouts, cutouts and holes.
"""

from __future__ import annotations

import math
from collections import OrderedDict
from copy import deepcopy
from dataclasses import fields, replace
from hashlib import sha256
from threading import Lock

from silkrein.parts.authoring.pcb.spec_parse import footprint_parts

from .. import clearance_rules
from ..board_features import _board_keepout_layers
from ..board_score import score_board
from ..board_walls import circle_outline
from ..decap_supply import (
    guess_report,
    instead_of_no_pad,
    on_pads,
    unresolved,
    with_supply_pins,
)
from ..explicit_pose_hold import hold_explicit_poses
from ..placer_constraints import UNNAMED_EDGE, _edge_connector_constraints
from ..placer_types import BoardPlacement, BoardPlacerConfig
from . import cost
from .brief import EDGES, Brief, BriefError, corners, fits
from .cost import isolation
from .drawn import HOLE_MM
from .edge_room import without_room
from .problem import Problem, is_ground
from .solve import Annealer, Solution, solve
from .spec_part import part_of
from .verdict import Placed

#: How often a board is placed again for a clearance of a hole wider than KiCad's own.
AGAIN = 3


class NoTimeError(Exception):
    """The board has to be searched again, and the build's budget does not cover it (#1271)."""


def problem_from_circuit(circuit, placed: bool = False, wide=()) -> Problem:
    """``placed``: the parts are where they are, so one may be on the back; ``wide``: the refs, and
    the numbers of the mounting holes, that get the room of the board's own clearance of a hole."""
    board = circuit.board
    if board is None or (board.size_mm is None and board.outline_polygon is None):
        raise BriefError(["a placement block needs board.size_mm or board.outline_polygon"])
    back = sorted(p.ref for p in circuit.parts if p.layer == "B.Cu")
    if back and not placed:
        raise BriefError(
            [f"a placement block places the front side only; on B.Cu: {', '.join(back)}"]
        )
    if board.outline_polygon is not None:
        outline = [tuple(p) for p in board.outline_polygon]
    else:
        (x, y), (w, h) = board.origin_mm, board.size_mm
        outline = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    net_of = {(str(r), str(num)): n.name for n in circuit.nets for r, num in n.nodes}
    keep = [
        corners(k.rect_mm)
        for k in board.keepouts
        if k.footprints != "allowed" and "F.Cu" in _board_keepout_layers(k, board.layers)
    ]
    rule = clearance_rules.hole_mm(board)
    rooms = [rule if n in wide else HOLE_MM for n in range(len(board.mounting_holes))]
    keep += [
        circle_outline(m.at_mm, max(m.diameter_mm + 2 * room, m.blocked_diameter_mm))
        for m, room in zip(board.mounting_holes, rooms, strict=True)
    ]
    # what bars both sides is there for the leads of a part and its courtyard on the back
    # and a lead has the room there that KiCad's own clearance of a hole asks for
    behind = [
        circle_outline(
            m.at_mm, max(m.diameter_mm + 2 * (room - HOLE_MM), m.blocked_diameter_mm)
        )
        for m, room in zip(board.mounting_holes, rooms, strict=True)
    ]
    behind += [
        corners(k.rect_mm)
        for k in board.keepouts
        if k.footprints != "allowed"
        and {"F.Cu", "B.Cu"} <= set(_board_keepout_layers(k, board.layers))
    ]
    rules = board.design_rules
    pitch = (getattr(rules, "min_track_width_mm", None) or 0.2) + (
        getattr(rules, "min_clearance_mm", None) or 0.2
    )
    return Problem(
        [part_of(p, net_of, rule if p.ref in wide else HOLE_MM) for p in circuit.parts],
        outline,
        [list(c.polygon) for c in board.cutouts],
        keep,
        frozenset(n.name for n in circuit.nets if is_ground(n.name)),
        board.layers,
        track_pitch=max(0.25, pitch),
        art={"B": behind},
        screws=[(*m.at_mm, m.blocked_diameter_mm / 2) for m in board.mounting_holes],
        drawn=dict(circuit.decoupling),
    )


def _spec_and_sidecar(circuit, constraints, problem, size):
    """``(fixed, edges, regions, near)`` of a brief, from the spec's edge connectors and the
    sidecar's entries."""
    x0, y0 = problem.rect[:2]
    fixed, edges, regions, near = {}, {}, [], []
    own_edges = _edge_connector_constraints(circuit)
    for ref, c in own_edges.items():
        edges[ref] = c.edge
    for ref, c in sorted((constraints.fixed if constraints is not None else {}).items()):
        if ref not in problem.by_ref:  # :func:`not_applied` says so
            continue
        if c.x_mm is not None and c.y_mm is not None:
            fixed[ref] = {"at_mm": [c.x_mm - x0, c.y_mm - y0]}
            if c.rotation_deg is not None:
                fixed[ref]["rotation_deg"] = c.rotation_deg
        elif c.edge:
            edges[ref] = c.edge
        if c.region:
            a, b, d, e = c.region
            rect = [a - x0, b - y0, d - x0, e - y0]
            regions.append({"refs": [ref], "rect_mm": rect, "why": c.reason or ""})
            # an edge nobody named gives way to an area somebody did
            unnamed = ref in own_edges and own_edges[ref].reason == UNNAMED_EDGE and not c.edge
            if unnamed and not _touches(rect, edges.get(ref), size):
                edges.pop(ref, None)
        if c.relative_to in problem.by_ref and c.max_dist_mm:
            pin = f"{c.relative_to}.{c.relative_pin}" if c.relative_pin else c.relative_to
            # as the board score measures it: from the nearest pad, not the part's origin
            near.append({"a": f"{ref}.*", "b": pin, "max_mm": c.max_dist_mm})
    return fixed, edges, regions, near


def whole_brief(circuit, constraints, problem) -> tuple[Brief, dict[str, str]]:
    """The block, plus what the spec and the sidecar say that the block does not contradict;
    and ``{part: what was dropped}`` where it does: the block wins."""
    own = Brief.from_dict(circuit.placement)
    if bad := own._names(problem):
        raise BriefError(bad)
    x0, y0 = problem.rect[:2]
    size = problem.rect[2] - x0, problem.rect[3] - y0
    fixed, edges, regions, near = _spec_and_sidecar(circuit, constraints, problem, size)
    lost: dict[str, str] = {}
    said = {*own.fixed, *own.edges}
    told = {r: row["rect_mm"] for row in own.regions for r in row["refs"]}
    for ref in [r for r in fixed if r in said or not _holds(told.get(r), fixed[r]["at_mm"])]:
        lost[ref] = "position"
        del fixed[ref]
    edges = {r: v for r, v in edges.items() if r not in fixed}
    for ref in [r for r in edges if r in said or not _touches(told.get(r), edges[r], size)]:
        if own.edges.get(ref) != edges[ref]:
            lost[ref] = f"edge {edges[ref]}"
        del edges[ref]
    kept = []
    for row in regions:
        (ref,), rect = row["refs"], Brief(regions=[row]).regions[0]["rect_mm"]
        ok = _holds(rect, own.fixed[ref]["at_mm"]) if ref in own.fixed else True
        ok = ok and _touches(rect, own.edges.get(ref), size)
        if ok and ref in told:
            a, b = rect, told[ref]
            both = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
            ok = both[0] < both[2] and both[1] < both[3] and fits(problem.by_ref[ref], both)
        if ok:
            kept.append(row)
        else:
            lost[ref] = "region"
    pairs = {_pair(row) for row in own.near}
    for row in [r for r in near if _pair(r) in pairs]:
        near.remove(row)
        lost[row["a"].partition(".")[0]] = f"distance to {row['b']}"
    fixed, edges = {**fixed, **own.fixed}, {**edges, **own.edges}
    edges |= dict.fromkeys(without_room(
        problem, edges, _unnamed(circuit, constraints, own), fixed, own.keepouts), "any")
    prefs = circuit.placement_prefs
    together = [{"refs": list(g)} for g in (prefs.keep_together if prefs else ())]
    return replace(
        own,
        fixed=fixed,
        edges=edges,
        regions=[*kept, *own.regions],
        near=[*near, *own.near],
        group=[*together, *own.group],
    ), lost


def _unnamed(circuit, constraints, own) -> list[str]:
    """The edge connectors that are on the left edge by default only: neither the part nor the
    sidecar nor the block names an edge or a place for them (#1170)."""
    sidecar = constraints.fixed if constraints is not None else {}
    return [
        ref
        for ref, c in _edge_connector_constraints(circuit).items()
        if c.reason == UNNAMED_EDGE
        and ref not in own.edges
        and ref not in own.fixed
        and not (ref in sidecar and (sidecar[ref].edge or sidecar[ref].x_mm is not None))
    ]


def _pair(row) -> frozenset:
    return frozenset(row[k].removesuffix(".*") for k in "ab")


def _holds(rect, at) -> bool:
    """Whether ``at`` is in ``rect``; without a rectangle there is nothing to contradict."""
    return rect is None or (rect[0] <= at[0] <= rect[2] and rect[1] <= at[1] <= rect[3])


def _touches(rect, edge, size) -> bool:
    """Whether a part at ``edge`` can be inside ``rect``: the two come within a millimetre."""
    if rect is None or edge not in EDGES:
        return True
    gap = {
        "left": rect[0],
        "top": rect[1],
        "right": size[0] - rect[2],
        "bottom": size[1] - rect[3],
    }
    return gap[edge] <= 1.0


#: Sidecar fields a brief has no place for, with the value that asks for nothing.
_NO_PLACE = {
    "layer": "F.Cu",
    "side": "near",
    "orient": False,
    "face_pad": None,
    "relative_pin2": None,
    "face_pad2": None,
    "relative_order": 0,
    "side_hint": None,
}


def not_applied(constraints, brief, problem) -> list[str]:
    """What the ``.constraints.json`` sidecar and the layout recipes say that the brief has no
    place for."""
    out, hints = [], []
    for ref, c in sorted((constraints.fixed if constraints is not None else {}).items()):
        if (c.reason or "").startswith(("recipe: ", "datasheet: ")):
            hints.append(ref)
            continue
        posed = c.x_mm is not None and c.y_mm is not None
        if ref not in problem.by_ref:
            if posed or c.edge or c.region or c.relative_to:
                out.append(f"{ref}: there is no such part")
            continue
        if c.relative_to and c.relative_to not in problem.by_ref:
            out.append(f"{ref}: relative_to {c.relative_to}, there is no such part")
        if c.edge and not posed and c.edge_pos is not None:
            out.append(f"{ref}: edge_pos {c.edge_pos:g} (the part slides along the {c.edge} edge)")
        if c.relative_to and not c.max_dist_mm:
            out.append(f"{ref}: relative_to {c.relative_to} without max_dist_mm")
        if c.relative_to and c.relative_offset_mm is not None:
            out.append(f"{ref}: relative_offset_mm")
        at = brief.fixed.get(ref)
        turned = at and at.get("rotation_deg", problem.by_ref[ref].rot) % 360 == (
            (c.rotation_deg or 0) % 360
        )
        if c.rotation_deg is not None and not posed and not turned:
            out.append(f"{ref}: rotation_deg without a position")
        if (posed or c.edge) and not c.lock:
            out.append(f"{ref}: lock false (it is held where it is given)")
        out += [
            f"{ref}: {name} {value}"
            for name, plain in _NO_PLACE.items()
            if (value := getattr(c, name)) and value != plain
        ]
    if hints:
        out.append(f"layout recipe: on which side of its chip it wants {', '.join(hints)}")
    return out


def _joined_warnings(gap: dict | None) -> list[str]:
    """One for each part, or set of parts, that joins the sides of couplers and transformers."""
    of: dict[tuple, list[str]] = {}
    for row in (gap or {}).get("joined", ()):
        of.setdefault(tuple(row["by"]), []).append(row["part"])
    return [
        f"isolation: {', '.join(parts)} {'is' if len(parts) == 1 else 'are'} no barrier on this "
        f"board: the two sides are joined by {', '.join(by)}, so the placer keeps no room between "
        "them. If the board is to isolate there, change that connection, or ask for the distance "
        "with an `apart` rule"
        for by, parts in of.items()
    ]


def brief_warnings(report: dict) -> list[str]:
    """The build warnings of a board placed by a brief: what it asked for and did not get."""
    broken = [r for r in report.get("constraints") or () if not r["met"]]
    left = report.get("constraints_not_applied") or ()
    unused = report.get("options_not_used") or ()
    out = []
    if report.get("off_board"):
        refs = ", ".join(report["off_board"])
        out.append(f"PLACEMENT IS NOT LEGAL - no room on the board, or too near its edge: {refs}")
    if broken:
        rows = "; ".join(f"{r['constraint']} (by {r['broken_by_mm']:g} mm)" for r in broken)
        out.append(f"placement constraints not met: {rows}")
    gap = report.get("isolation")
    if gap and gap["met"] is False:
        out.append(
            f"isolation: {' and '.join(gap['between'])}, on two sides of the barrier, are "
            f"{gap['mm']:g} mm apart, and the placer aims at {gap['wanted_mm']:g} mm. Whether that "
            "is enough depends on the voltage: an `apart` rule makes the distance a condition"
        )
    out += _joined_warnings(gap)
    if left:
        rows = "; ".join(left)
        out.append(f"constraints the placement block does not apply: {rows}")
    if unused:
        out.append(f"placer options the placement block has no use for: {', '.join(unused)}")
    return out


def _not_used(circuit, config, others) -> list[str]:
    """The cascade's options that somebody set, and that mean nothing here."""
    plain, prefs = BoardPlacerConfig(), circuit.placement_prefs
    out = [
        f.name
        for f in fields(plain)
        if config is not None and getattr(config, f.name) != getattr(plain, f.name)
    ]
    out += [k for k, v in others.items() if v and k not in out]
    asked = {k: getattr(prefs, k, None) for k in ("silk_room", "group_by", "reseat_decouplers")}
    # a compact board is what the floorplan makes
    asked = {"density": getattr(prefs, "density", None) == "spaced", **asked}
    out += [f"placement_prefs.{k}" for k, v in asked.items() if v]
    return out + (["board.backside_decouplers"] if circuit.board.backside_decouplers else [])


def _measure_decouplers(report, circuit, got, config) -> None:
    """The cascade's own report on the capacitors (#1011, SR-2564), which the build's warnings
    and its docs promise whichever placer ran."""
    from ..placer_cascade import annotate_decoupler_distances

    parts, nets = circuit.parts, circuit.nets
    told = {p.ref for p in parts if p.decouples}
    chosen = {
        r["part"]: r["pin"]
        for r in report["links"]
        if r["kind"] == "decoupling" and r["part"] not in told
    }
    report["decouples_inferred"] = dict(sorted(chosen.items()))
    report.update(guess_report(chosen, circuit))
    parts = [replace(p, decouples=chosen.get(p.ref, p.decouples)) for p in parts]
    report["decouplers_snapped"] = sorted(p.ref for p in parts if p.decouples)
    annotate_decoupler_distances(report, parts, got.positions, got.rotations, nets, (), config)


def _regions(brief, box) -> dict[str, list[float]]:
    """``{part: [x0, y0, x1, y1]}`` on the board; the first rectangle of a part that has several."""
    out: dict[str, list[float]] = {}
    for row in brief.regions:
        rect = [round(v + box[k % 2], 3) for k, v in enumerate(row["rect_mm"])]
        for ref in row["refs"]:
            out.setdefault(ref, rect)
    return dict(sorted(out.items()))


def _held(circuit, constraints) -> tuple:
    """``(circuit, constraints)`` with the parts that have a footprint and the spec's own poses."""
    circuit = replace(circuit, parts=on_pads(footprint_parts(circuit.parts)))
    # ``build_pcb`` has done this already; the ``place_board`` tool has not
    constraints, _ = hold_explicit_poses(
        circuit, place_board=True, extra_constraints=constraints, out_path=""
    )
    return circuit, constraints


def unheld(circuit, constraints=None) -> list[str]:
    """What the spec and its sidecar ask for that a floorplan of this circuit would not hold."""
    circuit, constraints = _held(circuit, constraints)
    problem = problem_from_circuit(circuit)
    brief, _ = whole_brief(circuit, constraints, problem)
    return not_applied(constraints, brief, problem)


_SOLVED: OrderedDict[bytes, Solution] = OrderedDict()
_SOLVED_LOCK = Lock()
_SOLVED_MAX = 8


def _solved(problem, brief, declared, again=True) -> Solution:
    """:func:`~.solve.solve`, asked once: a build places its board up to three times (the outline
    verdict, the board before the sheet, the board after it), and a floorplan takes a while."""
    asked = problem, brief, sorted(declared.items()), sorted(cost.W.items()), again
    key = sha256(repr(asked).encode()).digest()  # pickle tells equal strings apart
    with _SOLVED_LOCK:
        got = _SOLVED.get(key)
    if got is None:
        got = solve(problem, brief, declared=declared, variant=brief.variant, again=again)
        with _SOLVED_LOCK:
            _SOLVED[key] = got
            while len(_SOLVED) > _SOLVED_MAX:
                _SOLVED.popitem(last=False)
    return deepcopy(got)


def _search(circuit, constraints, declared, floorplans=None):
    """The board placed with the room KiCad's own clearance of a hole asks for. Where that breaks a
    wider one of the board it is placed again, with the room of that one for the parts and mounting
    holes it was broken at, and no others: the room is round whole parts, where the clearance is
    one of copper, and it may be more than the board has. A placement that is worse in anything
    else is not taken (#1207). ``floorplans`` is how many searches there is time for: a board that
    needs one more raises :class:`NoTimeError`. They are counted, not timed, and a cached one counts
    as when it was made, so that every placement of a build comes out the same."""
    left = math.inf if floorplans is None else floorplans

    def placed_with(wide):
        nonlocal left
        problem = problem_from_circuit(circuit, wide=wide)
        brief, lost = whole_brief(circuit, constraints, problem)
        if left < 1:
            raise NoTimeError
        got = _solved(problem, brief, declared, again=left > 1)
        left -= got.searches
        if got.unfinished:
            raise NoTimeError
        placed = Placed(circuit, got.positions, got.rotations, got.report["overlaps"])
        return problem, brief, lost, got, placed

    def amiss(one):
        told = one[3].report
        unmet = sum(not c["met"] for c in told["constraints"])
        return one[4].faults, len(told["overlaps"]), len(told["off_board"]), unmet

    best = last = placed_with(frozenset())
    wide = frozenset()
    for _ in range(AGAIN):
        more = wide | last[4].short_of_room(HOLE_MM, last[1].fixed)
        if more == wide:
            break
        wide = more
        try:
            last = placed_with(wide)
        except BriefError:  # the fixed parts leave no room for it
            break
        now, before = amiss(last), amiss(best)
        if now[0] < before[0] and all(a <= b for a, b in zip(now, before, strict=True)):
            best = last
    return best


def place_by_brief(
    circuit, constraints=None, config=None, *, floorplans=None, **others
) -> BoardPlacement:
    """:func:`~..placer_cascade.place_board` for a circuit with a ``placement`` block. ``others``
    are its other options, which mean nothing here and are named when they are given.
    ``floorplans``: :func:`_search`."""
    circuit, constraints = _held(circuit, constraints)
    parts, resolved = with_supply_pins(circuit.parts, circuit.nets)
    declared = {p.ref: str(p.decouples) for p in parts if p.decouples}
    declared |= instead_of_no_pad(parts, circuit.nets)     # #1323: near the chip all the same
    problem, brief, lost, got, placed = _search(circuit, constraints, declared, floorplans)
    box = problem.rect
    score = score_board(
        circuit.parts,
        got.positions,
        got.rotations,
        box,
        nets=circuit.nets,
        locked_refs=frozenset(brief.fixed),
        shapes=placed,
    )
    report = {
        "strategy": "floorplan",
        # these three as the cascade reports them
        "locked_anchors": {r: [round(v, 3) for v in got.positions[r]] for r in sorted(brief.fixed)},
        "regions": _regions(brief, box),
        "connector_arrangement": {"mode": "edges", "edges": got.report["edge_parts"]},
        "constraints_not_applied": [
            *(f"{r}: {what} (the block says otherwise)" for r, what in sorted(lost.items())),
            *not_applied(constraints, brief, problem),
        ],
        "constraints_overridden": sorted(lost),
        "options_not_used": _not_used(circuit, config, others),
        **got.report,
        "decouples_resolved": resolved,
        "decouples_unresolved": unresolved(parts, resolved),
    }
    _measure_decouplers(report, replace(circuit, parts=parts), got, config or BoardPlacerConfig())
    return BoardPlacement(got.positions, got.rotations, box, score, report)


def rows_at(circuit, constraints=None) -> tuple[list[dict], list[str], dict | None]:
    """The constraint rows of a circuit's block for the poses its parts have now, the parts
    whose other constraints the block overrides, and how close the sides of an isolation barrier
    are: a placement plan somebody has edited is asked again, not placed again."""
    circuit = replace(circuit, parts=footprint_parts(circuit.parts))
    problem = problem_from_circuit(circuit, placed=True)
    brief, lost = whole_brief(circuit, constraints, problem)
    run = Annealer(problem, brief, edge_parts="")
    poses = {
        run.s.index[p.ref]: (*p.pcb_at_mm, float(p.pcb_rotation_deg or 0) % 360)
        for p in circuit.parts
        if p.pcb_at_mm
    }
    run.s.held = set(range(run.s.n))
    if poses:
        run.s.try_move(poses)
    return run.rows(), sorted(lost), isolation(run.s)
