"""SR-3140 — a wire crossing where one wire is split AT the crossing point is a crossing.

tps56a37 shipped PG drawn across the feedback divider's R2 lead: the lead was two
segments meeting on the PG wire's interior, no junction, so the WIRE x WIRE test
("strictly interior to BOTH segments") saw two wire ENDS and no crossing — in any
lens, at any tier. kicad-cli says the nets are separate (SR-1531: a split X does not
bond), so a reader is told: SOFT ``split_wire_crossing``, COSMETIC
``same_net_wire_crossing`` inside one net.

REPORTER-ONLY (owner's decision on SR-3140, after two measured rounds): in the
pairwise verdict it moved a selection at either tier and a blind judge preferred
main's sheet both times. So ``score_schematic(detect_split_wire_crossings=True)``
— the eyeball lens, ``diagnose``'s ink frame — reports it, and ``score_pool`` and
every ranking frame cannot see it. ``split_crossing.py`` has the full story.
"""
from __future__ import annotations

import inspect

import pytest

from kicad_mcp.authoring.sch import one_global_label as OGL
from kicad_mcp.authoring.sch.boundary_score import (
    Kind,
    Tier,
    ViolationKind,
    score_pool,
    score_schematic,
)
from kicad_mcp.authoring.sch.incremental_score import IncrementalScorer
from kicad_mcp.authoring.sch.obstacle_pool import (
    Mutability,
    Obstacle,
    ObstaclePool,
    make_pin_tip_obstacle,
    make_wire_obstacle,
)
from kicad_mcp.authoring.sch.split_crossing import detect_split_wire_crossings
from kicad_mcp.schematic_inspect import EYEBALL_SCORE_KWARGS, _lens_kwargs

_FLAG = "detect_split_wire_crossings"
_KIND = ViolationKind.SPLIT_WIRE_CROSSING
_CROSSINGS = (ViolationKind.INTER_NET_WIRE_CROSSING, ViolationKind.SAME_NET_WIRE_CROSSING,
              _KIND)
_SPLIT = [(Tier.SOFT, _KIND)]


def _pool(*obstacles) -> ObstaclePool:
    p = ObstaclePool()
    for ob in obstacles:
        p.add(ob)
    return p


def _label(uuid, name, anchor):
    return Obstacle(uuid=uuid, kind=Kind.LABEL, name=name,
                    bbox=(anchor[0] - 0.5, anchor[1] - 0.5, anchor[0] + 0.5, anchor[1] + 0.5),
                    anchor=anchor, mutability=Mutability.ANCHOR_LOCKED)


def _crossings(score):
    return [(v.tier, v.kind) for v in score.all() if v.kind in _CROSSINGS]


def _reported(pool):
    """What the reporter says about ``pool``."""
    return [(v.tier, v.kind) for v in detect_split_wire_crossings(pool)]


# The shipped tps56a37 geometry: PG runs left-right, the FB lead top-bottom.
_PG = ((123.19, 109.22), (128.27, 109.22))
_LEAD_TOP, _CROSS, _LEAD_BOTTOM = (127.0, 107.95), (127.0, 109.22), (127.0, 110.49)


def _split(*, halves=("upper", "lower")):
    """The PG wire and the FB lead drawn as two halves meeting on it."""
    obs = [make_wire_obstacle("pg", "", *_PG)]
    if "upper" in halves:
        obs.append(make_wire_obstacle("lead-upper", "", _LEAD_TOP, _CROSS))
    if "lower" in halves:
        obs.append(make_wire_obstacle("lead-lower", "", _CROSS, _LEAD_BOTTOM))
    return obs


def _unsplit():
    return [make_wire_obstacle("pg", "", *_PG),
            make_wire_obstacle("lead", "", _LEAD_TOP, _LEAD_BOTTOM)]


def _sheet(tmp_path, *wires, junctions=()):
    """A bare .kicad_sch of wires (and junction dots) for the file-level lenses."""
    rows = [f'  (wire (pts (xy {a[0]} {a[1]}) (xy {b[0]} {b[1]})) '
            f'(stroke (width 0) (type default)) (uuid "00000000-0000-0000-0000-{i:012d}"))'
            for i, (a, b) in enumerate(wires, 1)]
    rows += [f'  (junction (at {x} {y}) (diameter 0) (color 0 0 0 0) '
             f'(uuid "00000000-0000-0000-0001-{i:012d}"))'
             for i, (x, y) in enumerate(junctions, 1)]
    sch = tmp_path / "split.kicad_sch"
    sch.write_text('(kicad_sch (version 20250114) (generator "eeschema") '
                   '(uuid "00000000-0000-0000-0000-000000000000") (paper "A4")\n'
                   + "\n".join(rows) + "\n)\n")
    return sch


_SPLIT_WIRES = (_PG, (_LEAD_TOP, _CROSS), (_CROSS, _LEAD_BOTTOM))


# ---- what the reporter says ------------------------------------------------


def test_a_split_crossing_is_one_soft_finding():
    got = detect_split_wire_crossings(_pool(*_split()))
    assert [(v.tier, v.kind) for v in got] == _SPLIT
    assert got[0].location == pytest.approx(_CROSS, abs=0.06)
    assert "(127.0, 109.22)" in got[0].description
    assert set(got[0].items) <= {"pg", "lead-upper", "lead-lower"}


def test_the_finding_does_not_depend_on_which_half_or_which_wire_comes_first():
    """Three wires, two pairs that both see the point — still exactly one finding in
    every insertion order, and the vertical-through / horizontal-split mirror too."""
    pg, upper, lower = _split()
    for order in ((pg, upper, lower), (lower, upper, pg), (upper, pg, lower)):
        assert _reported(_pool(*order)) == _SPLIT
    mirror = _pool(make_wire_obstacle("thru", "", (40.0, 30.0), (40.0, 70.0)),
                   make_wire_obstacle("w", "", (10.0, 50.0), (40.0, 50.0)),
                   make_wire_obstacle("e", "", (40.0, 50.0), (60.0, 50.0)))
    assert _reported(mirror) == _SPLIT


def test_an_unsplit_crossing_is_the_pairwise_kind_s_and_not_reported_twice():
    """One segment across another is ``inter_net_wire_crossing``'s; the reporter
    adds nothing to it."""
    assert _reported(_pool(*_unsplit())) == []
    assert _crossings(score_pool(_pool(*_unsplit()))) == [
        (Tier.SOFT, ViolationKind.INTER_NET_WIRE_CROSSING)]


def test_a_split_crossing_inside_one_named_net_is_the_cosmetic_same_net_kind():
    """Inside one net it is the unsplit case's COSMETIC kind (SR-1458)."""
    pool = _pool(_label("l1", "VOUT", _PG[0]), _label("l2", "VOUT", _LEAD_TOP), *_split())
    assert _reported(pool) == [(Tier.COSMETIC, ViolationKind.SAME_NET_WIRE_CROSSING)]


# ---- reporter-only: who sees it, and who cannot ------------------------------


@pytest.mark.parametrize("lethal_frame", [False, True])
def test_score_pool_and_the_ranking_frames_do_not_see_it(lethal_frame):
    """The in-pipeline scorer is blind to the split crossing in the default frame
    and in the selection / emission frame, and so is the incremental scorer the
    refine descents rank with: the lex is what it is on main."""
    pool = _pool(*_split())
    score = score_pool(pool, detect_wire_body_lethal=lethal_frame, detect_net_merge=True)
    assert _crossings(score) == []
    assert score.lex_tuple()[:3] == (0, 0, 0)
    assert IncrementalScorer(pool).current()[0] == score_pool(
        pool, detect_net_merge=True).lex_tuple()


def test_reporter_only_flag_shape():
    """OFF in ``score_schematic``'s default, ON in the eyeball lens, absent from
    ``score_pool`` (no refine or selection frame can even ask for it), in neither
    the legibility floor's nor the rescue ladder's kind set, and not a name any
    static tier map or count gate keys on."""
    from kicad_mcp.authoring.sch.boundary_score_api import VISUAL_SHORT_KINDS
    from kicad_mcp.authoring.sch_gd.verification.legibility_floor import (
        KIND_TIER,
        LEGIBILITY_KINDS,
        RESCUE_KINDS,
    )
    assert inspect.signature(score_schematic).parameters[_FLAG].default is False
    assert EYEBALL_SCORE_KWARGS[_FLAG] is True
    assert _FLAG not in inspect.signature(score_pool).parameters
    assert _KIND.value == "split_wire_crossing"
    assert _KIND.value not in LEGIBILITY_KINDS | RESCUE_KINDS | set(KIND_TIER)
    assert _KIND not in VISUAL_SHORT_KINDS


def test_the_file_lenses_report_it_and_the_selection_lens_does_not(tmp_path):
    """``score_schematic``: silent by default (the production / selection lens),
    one SOFT with the flag and in the eyeball lens."""
    sch = _sheet(tmp_path, *_SPLIT_WIRES)
    assert _crossings(score_schematic(sch)) == []
    assert _crossings(score_schematic(sch, **{_FLAG: True})) == _SPLIT
    assert _crossings(score_schematic(sch, **EYEBALL_SCORE_KWARGS)) == _SPLIT
    production = _lens_kwargs("production", detect_net_merge=True,
                              detect_annotation_stack=False)
    assert _crossings(score_schematic(sch, **production)) == []
    off, on = score_schematic(sch).lex_tuple(), score_schematic(sch, **{_FLAG: True}).lex_tuple()
    assert on == (off[0], off[1], off[2] + 1, off[3])


def test_diagnose_reports_it_in_the_ink_frame_only(tmp_path):
    """``corpus_render.diagnose``: the default (ink) frame a reader gets carries
    it; the ``ink_overlaps=False`` frame the rescue ladder, the floors and the
    ship guard's selector clause read does not."""
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    sch = _sheet(tmp_path, *_SPLIT_WIRES)

    def kinds(ink):
        return [(v["tier"], v["kind"]) for v in diagnose(sch, None, ink_overlaps=ink)
                ["violations"] if v["kind"].endswith("wire_crossing")]

    assert kinds(True) == [("soft", "split_wire_crossing")]
    assert kinds(False) == []


def test_the_emission_actors_that_read_the_eyeball_lex_hold_it_out(tmp_path):
    """Two emit-time actors compare the WHOLE eyeball lex: ``one_global_label``
    (which flag to promote) and the ship step's ``label_uncross`` keep rule. Both
    score with the reporter OFF, so neither can move on it. The SR-126 guard's ink
    clause compares ``(lethal, hard)`` only — a SOFT is outside it."""
    from kicad_mcp.authoring.sch_gd import label_uncross, ship_guard

    assert OGL.REPORT_ONLY_KWARGS[_FLAG] is False
    assert f'"{_FLAG}": False' in inspect.getsource(label_uncross)
    assert ship_guard.GUARD_TIERS == 2
    sch = _sheet(tmp_path, *_SPLIT_WIRES)
    kw = _lens_kwargs("eyeball", detect_net_merge=True, detect_annotation_stack=False)
    with_kind = score_schematic(sch, **kw).lex_tuple()
    as_ogl_scores = score_schematic(sch, **{**kw, **OGL.REPORT_ONLY_KWARGS}).lex_tuple()
    assert with_kind[2] == as_ogl_scores[2] + 1


# ---- what must stay silent -------------------------------------------------


def test_a_junction_dot_at_the_point_is_a_drawn_node_not_a_crossing():
    """A dot where the two halves meet the through wire is a real 4-way junction —
    the drawing says "connected". Whether that merges two nets is the net-merge
    detectors' question; the crossing detector has nothing to add."""
    pool = _pool(*_split())
    pool.add_junction(_CROSS)
    assert _reported(pool) == []
    # ...and a dot elsewhere on the sheet does not excuse this crossing.
    other = _pool(*_split())
    other.add_junction(_LEAD_TOP)
    assert len(_reported(other)) == 1


@pytest.mark.parametrize("half", ["upper", "lower"])
def test_a_wire_that_only_ends_on_another_is_a_t_not_a_crossing(half):
    """One half alone: a dotless T. Nothing runs on past the through wire, so
    nothing crosses it (``unconnected_wire_endpoint`` owns a dangling end)."""
    pool = _pool(*_split(halves=(half,)))
    assert _reported(pool) == []


def test_a_wire_ending_on_a_pin_that_sits_on_another_wire_is_not_a_crossing():
    """The lead ends on a pin tip lying on the through wire. That is
    ``wire_through_foreign_pin``'s case; with no second half there is no crossing."""
    pool = _pool(*_split(halves=("upper",)),
                 make_pin_tip_obstacle("tip", "R2", "1", _CROSS))
    assert _reported(pool) == []


def test_a_same_net_t_is_not_a_crossing():
    """A tap drawn as a T onto its own net's trunk, with the trunk continuing: the
    branch ENDS on the trunk, both on VOUT. Not a crossing of any kind."""
    pool = _pool(_label("l1", "VOUT", (10.0, 50.0)),
                 make_wire_obstacle("trunk", "", (10.0, 50.0), (60.0, 50.0)),
                 _label("l2", "VOUT", (40.0, 30.0)),
                 make_wire_obstacle("branch", "", (40.0, 30.0), (40.0, 50.0)))
    assert _reported(pool) == []


def test_a_corner_on_another_wire_is_not_a_crossing():
    """An L whose corner sits on the through wire: the second leg runs ALONG that
    wire (the collinear-overlap family), it does not cross it."""
    pool = _pool(make_wire_obstacle("pg", "", *_PG),
                 make_wire_obstacle("down", "", _LEAD_TOP, _CROSS),
                 make_wire_obstacle("along", "", _CROSS, (125.73, 109.22)))
    assert _reported(pool) == []


def test_two_wires_meeting_end_to_end_stay_a_vertex():
    """All four ends at one point (both wires split there) is a shared vertex —
    KiCad bonds it, the endpoint union-find sees it, and it was never a crossing."""
    pool = _pool(make_wire_obstacle("w", "", (123.19, 109.22), _CROSS),
                 make_wire_obstacle("e", "", _CROSS, (128.27, 109.22)),
                 make_wire_obstacle("n", "", _LEAD_TOP, _CROSS),
                 make_wire_obstacle("s", "", _CROSS, _LEAD_BOTTOM))
    assert _reported(pool) == []


def test_a_junction_dot_silences_it_in_the_file_lens_too(tmp_path):
    sch = _sheet(tmp_path, *_SPLIT_WIRES, junctions=(_CROSS,))
    assert _KIND not in [v.kind for v in score_schematic(sch, **EYEBALL_SCORE_KWARGS).all()]
