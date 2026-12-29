"""A plane pad's tap necks to the fab minimum raised to the net's design-rule
track_width minimum, no lower (SR-2898, SR-2909).

`route_planes._neck_plane_segments` necks a tap to a flat 0.1 mm: below the
2-layer fab floor (0.127 mm) and blind to the net's rules. It ships nothing:
`create_plane` draws no taps, so it only ever sees an empty list, which the last
test holds. The tap of a plane pad is laid by the route step and necked by
`_neck_terminal_grazes`; the floor is tested there.

KRT has the floor itself since 0.25.2 (KRT#2288); before that it was a patch of ours.
"""
import inspect
import unittest

import fab_tiers
import route_planes
import single_ended_routing as ser
from rule_floor_fixture import (
    FOREIGN,
    OWN,
    EscalationBoard,
    board,
    config,
    pad,
    seg,
    width_rule,
)

FOUR = ('F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu')


class TestPlaneTapNeckFloor(EscalationBoard):
    # The foreign pad's edge is 0.19 mm from the tap: at a 0.15 clearance the
    # tap may be only 0.0798 wide, so every neck ends on its floor.
    def _neck(self, copper=('F.Cu', 'B.Cu'), width=0.4, **rules):
        s = seg(0, 0, 5, 0, width)
        pcb = board([pad('U1', 2.5, 0.44)], copper=copper)
        ser._neck_terminal_grazes([s], [(0.0, 0.0)], pcb, OWN,
                                  config(pcb, track_width=0.4, **rules))
        return s.width

    def test_unruled_net_floors_at_the_fab_minimum(self):
        self.assertEqual(self._neck(), 0.127)
        self.assertEqual(self._neck(FOUR), 0.0889)

    def test_rule_min_is_the_floor(self):
        self.assertEqual(self._neck(dru=width_rule(0.25, OWN)), 0.25)
        self.assertEqual(self._neck(board_min=0.25), 0.25)

    def test_layer_scoped_rule_binds_on_its_layer_only(self):
        self.assertEqual(self._neck(dru=width_rule(0.3, OWN, 'F.Cu')), 0.3)
        self.assertEqual(self._neck(dru=width_rule(0.3, OWN, 'B.Cu')), 0.127)

    def test_another_nets_rule_does_not_bind(self):
        self.assertEqual(self._neck(dru=width_rule(0.3, FOREIGN)), 0.127)

    def test_neck_never_widens_a_narrow_tap(self):
        self.assertEqual(self._neck(width=0.2, dru=width_rule(0.25, OWN)), 0.2)

    def test_fab_escalation_waives_the_board_setup_min_only(self):
        fab_tiers.set_escalation_policy('fab')
        self.assertEqual(self._neck(board_min=0.25), 0.127)
        self.assertEqual(self._neck(dru=width_rule(0.25, OWN)), 0.25)


class TestCreatePlaneDrawsNoTaps(unittest.TestCase):
    def test_the_tap_list_is_only_extended_by_an_empty_one(self):
        """If tap drawing comes back to create_plane this goes red: neck those
        taps at the floor above before `_neck_plane_segments` ships them."""
        src = inspect.getsource(route_planes.create_plane)
        self.assertEqual(src.count('all_new_segments.extend('), 1)
        self.assertEqual(src.count('all_new_segments.append('), 0)
        self.assertEqual(src.count('new_segments.append('), 0)


if __name__ == '__main__':
    unittest.main(warnings='ignore')
