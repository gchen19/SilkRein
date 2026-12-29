"""Today's placer on a placed board: its geometry becomes a catalog, its nets a CircuitSpec."""

from __future__ import annotations

import pathlib
import tempfile
from collections import defaultdict

import silkrein.parts.authoring.library_footprint as LF
from silkrein.core.authoring.board_spec_parse import parse_board_spec
from silkrein.core.authoring.pcb.spec_model import CircuitSpec, NetSpec, PartSpec
from silkrein.core.constraints import Constraint, Constraints
from silkrein.layout.authoring.pcb.placement_board import read_placed_board
from silkrein.layout.authoring.pcb.placer_cascade import place_board
from silkrein.parts.authoring.pcb.footprint_registry import register_footprint


def _kicad_mod(key: str, part) -> str:
    """The part's own pads and courtyard as a footprint file."""
    kind = "through_hole" if part.through_hole else "smd"
    rows = [
        f'(footprint "{key}" (version 20241229) (generator "bench") (layer "F.Cu") (attr {kind})'
    ]
    for q in part.pads:
        if not q.num:
            continue
        (x, y), (w, h) = q.local_at, q.local_size
        if q.kind in ("thru_hole", "np_thru_hole"):
            tail = f'(drill {q.drill_mm or 0.3}) (layers "*.Cu" "*.Mask"))'
            rows.append(f'(pad "{q.num}" {q.kind} rect (at {x} {y}) (size {w} {h}) {tail}')
        else:
            rows.append(
                f'(pad "{q.num}" smd rect (at {x} {y}) (size {w} {h}) (layers "F.Cu" "F.Mask" "F.Paste"))'
            )
    x0, y0, x1, y1 = part.courtyard_local
    rows.append(
        f"(fp_rect (start {x0} {y0}) (end {x1} {y1}) (stroke (width 0.05) (type solid)) "
        f'(fill no) (layer "F.CrtYd")))'
    )
    return "\n".join(rows)


def bridge(path):
    """``(board, circuit)``: no roles, no decoupling intent and no pin types, a rectangular outline."""
    board, parts, nets = read_placed_board(path), [], defaultdict(list)
    folder = pathlib.Path(tempfile.mkdtemp())
    for i, (ref, part) in enumerate(board.parts.items()):
        if not any(q.num for q in part.pads):
            continue
        key = f"CORPUS_{i}"
        file = folder / f"{key}.kicad_mod"
        file.write_text(_kicad_mod(key, part))
        register_footprint(key, LF.build_catalog_entry(key, file))
        parts.append(PartSpec(ref=ref, value=ref, footprint=key, properties={}))
        for num, net in dict.fromkeys((q.num, q.net) for q in part.pads if q.num):
            if net:
                nets[net].append((ref, num))
    x0, y0, x1, y1 = board.outline
    shape = parse_board_spec(
        {"size_mm": [round(x1 - x0, 2), round(y1 - y0, 2)], "layers": len(board.copper_layers)},
        validate_fab=False,
    )
    joined = [NetSpec(name=n, nodes=at) for n, at in sorted(nets.items()) if len(at) > 1]
    return board, CircuitSpec(parts=parts, nets=joined, board=shape)


def cascade_poses(src, held, *, refine=False):
    board, circuit = bridge(src)
    x0, y0 = board.outline[:2]
    pins = {
        r: Constraint(
            ref=r,
            x_mm=round(p.at[0] - x0, 4),
            y_mm=round(p.at[1] - y0, 4),
            rotation_deg=p.rot % 360,
        )
        for r, p in board.parts.items()
        if r in held and any(q.num for q in p.pads)
    }
    got = place_board(
        circuit,
        constraints=Constraints(version=1, path=pathlib.Path("x"), fixed=pins),
        refine=refine,
    )
    return {
        r: [round(x + x0, 4), round(y + y0, 4), got.rotations.get(r, 0.0)]
        for r, (x, y) in got.positions.items()
        if r not in held
    }
