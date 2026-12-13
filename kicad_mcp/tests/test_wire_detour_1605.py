"""SR-1605 — a drawn net that leaves its subsystem frame, or detours far past the
shortest route around the part bodies (max38641's ``{}`` sheet). Reporter-only SOFT."""
from __future__ import annotations

import inspect
from itertools import pairwise

from kicad_mcp.authoring.sch import wire_detour as WD
from kicad_mcp.authoring.sch.boundary_score import Tier, ViolationKind, score_schematic
from kicad_mcp.authoring.sch.obstacle_pool import (
    Kind,
    Mutability,
    Obstacle,
    ObstaclePool,
    make_body_obstacle,
    make_pin_tip_obstacle,
    make_wire_obstacle,
)

FRAME = (100.0, 100.0, 160.0, 160.0)


def _frame() -> Obstacle:
    return Obstacle(uuid="frame", kind=Kind.SUBSYSTEM_REGION, name="cluster_U1",
                    anchor=(FRAME[0], FRAME[1]), bbox=FRAME, mutability=Mutability.RIGID)


def _pool(*obs) -> ObstaclePool:
    p = ObstaclePool()
    for ob in obs:
        p.add(ob)
    return p


def _path(prefix, pts):
    return [make_wire_obstacle(f"{prefix}{i}", "", a, b)
            for i, (a, b) in enumerate(pairwise(pts))]


def _tips(*pts):
    return [make_pin_tip_obstacle(uuid=f"t{i}", ref=f"R{i}", pin_number="1", tip=p)
            for i, p in enumerate(pts)]


def _kinds(pool):
    return sorted(v.kind.value for v in WD.detect_wire_detours(pool))


def test_run_looping_out_of_its_frame_is_soft():
    a, b = (120.0, 158.0), (140.0, 158.0)
    pool = _pool(_frame(), *_tips(a, b), *_path("w", [a, (120.0, 162.0), (140.0, 162.0), b]))
    vs = WD.detect_wire_detours(pool)
    assert [(v.tier, v.kind) for v in vs] == [
        (Tier.SOFT, ViolationKind.WIRE_LEAVES_SUBSYSTEM_FRAME)]


def test_run_reaching_a_terminal_outside_the_frame_is_named():
    """max38641's R2: the part sits outside the frame, so the run reaching it does too."""
    a, b = (150.0, 150.0), (175.0, 120.0)
    pool = _pool(_frame(), *_tips(a, b), *_path("w", [a, (175.0, 150.0), b]))
    (v,) = WD.detect_wire_detours(pool)
    assert v.kind is ViolationKind.WIRE_LEAVES_SUBSYSTEM_FRAME
    assert "1 of its 2 terminals sit outside every frame" in v.description


def test_rail_glyph_on_the_frame_line_is_not_a_leave():
    tip = (110.0, 101.0)
    rail = Obstacle(uuid="vcc", kind=Kind.POWER_SYMBOL, name="VCC", anchor=(110.0, 99.2),
                    bbox=(108.5, 95.0, 111.5, 99.2), mutability=Mutability.ANCHOR_LOCKED)
    pool = _pool(_frame(), rail, *_tips(tip), *_path("w", [tip, (110.0, 99.2)]))
    assert _kinds(pool) == []


def test_hop_between_two_frames_is_cross_cluster_not_this():
    other = Obstacle(uuid="frame2", kind=Kind.SUBSYSTEM_REGION, name="cluster_U2",
                     anchor=(170.0, 100.0), bbox=(170.0, 100.0, 230.0, 160.0),
                     mutability=Mutability.RIGID)
    a, b = (150.0, 130.0), (190.0, 130.0)
    assert _kinds(_pool(_frame(), other, *_tips(a, b), *_path("w", [a, b]))) == []


def test_detour_is_measured_against_the_route_around_the_bodies():
    """An op-amp feedback run must go round the body: the maze reference, not the
    terminals' Manhattan distance, is what it is compared with."""
    body = make_body_obstacle(uuid="U1", ref="U1", bbox=(125.0, 110.0, 135.0, 150.0),
                              anchor=(130.0, 130.0))
    a, b = (124.0, 130.0), (136.0, 130.0)
    around = [a, (122.0, 130.0), (122.0, 152.0), (138.0, 152.0), (138.0, 130.0), b]
    assert _kinds(_pool(_frame(), body, *_tips(a, b), *_path("w", around))) == []
    lap = [a, (110.0, 130.0), (110.0, 158.0), (150.0, 158.0), (150.0, 130.0), b]
    assert _kinds(_pool(_frame(), body, *_tips(a, b), *_path("w", lap))) == ["wire_detour"]


def test_straight_run_is_clean():
    a, b = (110.0, 120.0), (150.0, 120.0)
    assert _kinds(_pool(_frame(), *_tips(a, b), *_path("w", [a, b]))) == []


def test_reporter_only_flag_shape():
    from kicad_mcp.schematic_inspect import EYEBALL_SCORE_KWARGS
    assert inspect.signature(score_schematic).parameters["detect_wire_detours"].default is False
    assert EYEBALL_SCORE_KWARGS["detect_wire_detours"] is True


def test_diagnose_pinned_frame_turns_it_off(monkeypatch):
    """Every emission-deciding diagnose call passes ink_overlaps=False; that frame
    must not carry the reporter kinds."""
    from kicad_mcp.authoring.sch import boundary_score as BS
    from kicad_mcp.authoring.sch_gd.verification import corpus_render
    seen = []
    monkeypatch.setattr(BS, "score_schematic",
                        lambda *a, **kw: seen.append(kw) or BS.BoundaryScore())
    corpus_render.diagnose("x.kicad_sch", None, ink_overlaps=False)
    corpus_render.diagnose("x.kicad_sch", None)
    assert [kw["detect_wire_detours"] for kw in seen] == [False, True]
