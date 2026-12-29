"""A spec's ``placement`` block: place the circuit by the brief instead of the cascade.

Everything a project already says about where parts go is read into the one brief, so all of it is
solved together and reported together: the block itself, ``pcb_at_mm`` and the
``.constraints.json`` sidecar (poses, edges, regions, ``relative_to``), a part's ``edge``,
``placement_prefs.keep_together`` and the board's keepouts, cutouts and holes.
"""

from __future__ import annotations

import math
from dataclasses import fields, replace

from silkrein.parts.authoring.pcb.spec_parse import footprint_parts

from .. import footprint_geom as geom
from ..board_score import score_board
from ..decap_infer import _pin_info
from ..decap_supply import guessed_pairs, unresolved, with_supply_pins
from ..explicit_pose_hold import hold_explicit_poses
from ..placer_constraints import _edge_connector_constraints
from ..placer_types import BoardPlacement, BoardPlacerConfig
from .brief import Brief, BriefError
from .problem import Pad, Part, Problem, is_ground
from .solve import solve

_TURNS = 16


def problem_from_circuit(circuit) -> Problem:
    board = circuit.board
    if board is None or (board.size_mm is None and board.outline_polygon is None):
        raise BriefError(["a placement block needs board.size_mm or board.outline_polygon"])
    back = sorted(p.ref for p in circuit.parts if p.layer == "B.Cu")
    if back:
        raise BriefError(
            [f"a placement block places the front side only; on B.Cu: {', '.join(back)}"]
        )
    if board.outline_polygon is not None:
        outline = [tuple(p) for p in board.outline_polygon]
    else:
        (x, y), (w, h) = board.origin_mm, board.size_mm
        outline = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    net_of = {(str(r), str(num)): n.name for n in circuit.nets for r, num in n.nodes}
    keep = [_box(k.rect_mm) for k in board.keepouts if k.footprints != "allowed"]
    keep += [
        _circle(m.at_mm, max(m.diameter_mm + 0.5, m.blocked_diameter_mm))
        for m in board.mounting_holes
    ]
    rules = board.design_rules
    pitch = (getattr(rules, "min_track_width_mm", None) or 0.2) + (
        getattr(rules, "min_clearance_mm", None) or 0.2
    )
    return Problem(
        [_part(p, net_of) for p in circuit.parts],
        outline,
        [list(c.polygon) for c in board.cutouts],
        keep,
        frozenset(n.name for n in circuit.nets if is_ground(n.name)),
        board.layers,
        track_pitch=max(0.25, pitch),
    )


def _part(spec, net_of) -> Part:
    through = geom._is_through_hole(geom.catalog_entry(spec))
    pads = []
    for num, (x, y) in geom.pad_world_positions(spec, at=(0.0, 0.0), rot_deg=0.0).items():
        kind, name = _pin_info(spec.symbol or "", num)
        w, h = geom.pad_local_size(spec.footprint, num) or (0.5, 0.5)
        pads.append(Pad(num, net_of.get((spec.ref, num), ""), x, y, w, h, through, kind, name))
    rot = spec.pcb_rotation_deg if spec.pcb_rotation_deg is not None else spec.rotation_deg
    return Part(
        spec.ref,
        spec.footprint,
        pads,
        geom.courtyard_offset_rect(spec, rot_deg=0.0),
        tuple(spec.pcb_at_mm or (0.0, 0.0)),
        float(rot) % 360,
        "F",
        str(spec.value or ""),
        geom._drawn_courtyard_bbox(spec.footprint) or geom.emitted_courtyard_local(spec),
    )


def _box(r):
    return [(r[0], r[1]), (r[2], r[1]), (r[2], r[3]), (r[0], r[3])]


def _circle(at, across):
    return [
        (
            at[0] + across / 2 * math.cos(2 * math.pi * k / _TURNS),
            at[1] + across / 2 * math.sin(2 * math.pi * k / _TURNS),
        )
        for k in range(_TURNS)
    ]


def whole_brief(circuit, constraints, problem) -> Brief:
    """The block, plus what the spec and the sidecar say of parts the block does not name."""
    own = Brief.from_dict(circuit.placement)
    x0, y0 = problem.rect[:2]
    fixed, edges, regions, near = {}, {}, [], []
    for ref, c in _edge_connector_constraints(circuit).items():
        edges[ref] = c.edge
    for ref, c in sorted((constraints.fixed if constraints is not None else {}).items()):
        if ref not in problem.by_ref:
            raise BriefError([f"constraints.json: no part {ref!r} on the board"])
        if c.x_mm is not None and c.y_mm is not None:
            fixed[ref] = {"at_mm": [c.x_mm - x0, c.y_mm - y0]}
            if c.rotation_deg is not None:
                fixed[ref]["rotation_deg"] = c.rotation_deg
        elif c.edge:
            edges[ref] = c.edge
        if c.region:
            a, b, d, e = c.region
            regions.append(
                {"refs": [ref], "rect_mm": [a - x0, b - y0, d - x0, e - y0], "why": c.reason or ""}
            )
        if c.relative_to and c.max_dist_mm:
            pin = f"{c.relative_to}.{c.relative_pin}" if c.relative_pin else c.relative_to
            near.append({"a": ref, "b": pin, "max_mm": c.max_dist_mm})
    said = {*own.fixed, *own.edges}
    fixed = {r: v for r, v in fixed.items() if r not in said}
    edges = {r: v for r, v in edges.items() if r not in said and r not in fixed}
    prefs = circuit.placement_prefs
    together = [{"refs": list(g)} for g in (prefs.keep_together if prefs else ())]
    return replace(
        own,
        fixed={**fixed, **own.fixed},
        edges={**edges, **own.edges},
        regions=[*regions, *own.regions],
        near=[*near, *own.near],
        group=[*together, *own.group],
    )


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


def not_applied(constraints) -> list[str]:
    """What the ``.constraints.json`` sidecar says that the brief has no place for."""
    out = []
    for ref, c in sorted((constraints.fixed if constraints is not None else {}).items()):
        posed = c.x_mm is not None and c.y_mm is not None
        if c.edge and not posed and c.edge_pos is not None:
            out.append(f"{ref}: edge_pos {c.edge_pos:g} (the part slides along the {c.edge} edge)")
        if c.relative_to and not c.max_dist_mm:
            out.append(f"{ref}: relative_to {c.relative_to} without max_dist_mm")
        if c.relative_to and c.relative_offset_mm is not None:
            out.append(f"{ref}: relative_offset_mm")
        if c.rotation_deg is not None and not posed:
            out.append(f"{ref}: rotation_deg without a position")
        if posed and not c.lock:
            out.append(f"{ref}: lock false (it is held where it is given)")
        out += [
            f"{ref}: {name} {value}"
            for name, plain in _NO_PLACE.items()
            if (value := getattr(c, name)) and value != plain
        ]
    return out


def brief_warnings(report: dict) -> list[str]:
    """The build warnings of a board placed by a brief: what it asked for and did not get."""
    broken = [r for r in report.get("constraints") or () if not r["met"]]
    left = report.get("constraints_not_applied") or ()
    unused = report.get("options_not_used") or ()
    out = []
    if broken:
        rows = "; ".join(f"{r['constraint']} (by {r['broken_by_mm']:g} mm)" for r in broken)
        out.append(f"placement constraints not met: {rows}")
    if left:
        rows = "; ".join(left)
        out.append(f"constraints.json entries the placement block does not apply: {rows}")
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
    names = ("density", "silk_room", "group_by", "reseat_decouplers")
    out += [f"placement_prefs.{k}" for k in names if prefs is not None and getattr(prefs, k)]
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
    report["decouples_guessed"] = guessed_pairs(chosen, parts, nets)
    parts = [replace(p, decouples=chosen.get(p.ref, p.decouples)) for p in parts]
    report["decouplers_snapped"] = sorted(p.ref for p in parts if p.decouples)
    annotate_decoupler_distances(report, parts, got.positions, got.rotations, nets, (), config)


def place_by_brief(circuit, constraints=None, config=None, **others) -> BoardPlacement:
    """:func:`~..placer_cascade.place_board` for a circuit with a ``placement`` block. ``others``
    are its other options, which mean nothing here and are named when they are given."""
    circuit = replace(circuit, parts=footprint_parts(circuit.parts))
    # ``build_pcb`` has done this already; the ``place_board`` tool has not
    constraints, _ = hold_explicit_poses(
        circuit, place_board=True, extra_constraints=constraints, out_path=""
    )
    problem = problem_from_circuit(circuit)
    brief = whole_brief(circuit, constraints, problem)
    parts, resolved = with_supply_pins(circuit.parts, circuit.nets)
    declared = {p.ref: str(p.decouples) for p in parts if p.decouples}
    got = solve(problem, brief, declared=declared, variant=brief.variant)
    box = problem.rect
    score = score_board(
        circuit.parts,
        got.positions,
        got.rotations,
        box,
        nets=circuit.nets,
        locked_refs=frozenset(brief.fixed),
    )
    report = {
        "strategy": "floorplan",
        "locked_anchors": sorted(brief.fixed),
        "constraints_not_applied": not_applied(constraints),
        "options_not_used": _not_used(circuit, config, others),
        **got.report,
        "decouples_resolved": resolved,
        "decouples_unresolved": unresolved(parts, resolved),
    }
    _measure_decouplers(report, replace(circuit, parts=parts), got, config or BoardPlacerConfig())
    return BoardPlacement(got.positions, got.rotations, box, score, report)
