"""SR-2182 — a later Layer-2 motif that MOVES a part an earlier motif placed
withdraws the earlier motif's wires on that part's nets.

``position_overrides`` let the later motif win the pose, but the earlier
motif's wires were drawn to the old pose and merged as-is. On ne555_astable
rc_lowpass drew R2/C1's TIMING junction, timer_555 then stacked R2/C1
elsewhere, and a dangling TIMING stub shipped (ERC unconnected_wire_endpoint;
covered end to end by ``test_templates_ne555.py::test_template_builds_erc_clean``).
"""
from __future__ import annotations

from kicad_mcp.authoring.sch_gd.ir import LocalLayout
from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import _reposed_by


def _local(**placed) -> LocalLayout:
    return LocalLayout(placed_parts={r: (xy, rot) for r, (xy, rot) in placed.items()})


def test_a_part_moved_off_an_earlier_pose_is_reposed():
    earlier = _local(R2=((124.46, 110.49), 0.0), C1=((118.11, 114.3), 90.0))
    later = _local(R2=((133.35, 110.49), 90.0), C1=((133.35, 118.11), 0.0))
    assert _reposed_by(later, [("rc_lowpass", earlier)]) == {"R2", "C1"}


def test_a_re_place_at_the_same_pose_leaves_nothing_stale():
    earlier = _local(R2=((124.46, 110.49), 0.0))
    later = _local(R2=((124.46, 110.49), 360.0), U1=((150.0, 100.0), 0.0))
    assert _reposed_by(later, [("rc_lowpass", earlier)]) == set()


def test_an_adopted_part_is_frozen_not_moved():
    earlier = _local(R2=((124.46, 110.49), 0.0))
    later = LocalLayout(placed_parts={"R2": ((133.35, 110.49), 0.0)},
                        adopted_parts=frozenset({"R2"}))
    assert _reposed_by(later, [("rc_lowpass", earlier)]) == set()


def test_a_part_no_earlier_motif_placed_is_not_reposed():
    assert _reposed_by(_local(R9=((1.0, 2.0), 0.0)), [("x", _local())]) == set()
