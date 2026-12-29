"""The width neck never narrows a track below its net's design-rule minimum
(SR-2860).

`neck_wide_segments_grazing_pads` narrowed a wide segment that grazes a foreign
pad to the LAYER width (the run's signal width). On an impedance board the
net's own `.kicad_dru` rule says `(constraint track_width (min 0.35mm))`, so
the neck traded a clearance graze for a KiCad `track_width` error. The neck
width is now the layer width raised to the net's rule minimum on the layer
(`_floored_neck_width`, what the routing-time neck-down uses); where that does
not clear, the graze stays for the DRC report, as before.

KRT has this itself since 0.25.2 (KRT#2288); before that it was a patch of ours.
One case differs. Where the track overlaps the pad and the minimum would end the
overlap but not reach the clearance, our patch necked it; KRT leaves it as drawn.
"""
import unittest

import fab_tiers
from pcb_modification import neck_wide_segments_grazing_pads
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


class TestWidthNeckRuleFloor(EscalationBoard):
    # A foreign pad whose edge is 0.3 mm from the track's centreline: 0.35 wide
    # the gap is 0.125 < 0.15, at the layer's 0.2 it is 0.2.
    def _neck(self, width=0.35, **rules):
        s = seg(0.0, 0.0, 10.0, 0.0, width)
        pcb = board([pad('U1', 5.0, 0.55)], [s])
        n = neck_wide_segments_grazing_pads([{'new_segments': [s]}], pcb,
                                            config(pcb, **rules))
        return n, round(s.width, 4)

    def test_no_rule_necks_to_the_layer_width(self):
        self.assertEqual(self._neck(), (1, 0.2))

    def test_rule_min_at_the_drawn_width_leaves_the_track_alone(self):
        self.assertEqual(self._neck(dru=width_rule(0.35, OWN)), (0, 0.35))   # was 0.2

    def test_rule_min_between_the_two_necks_to_the_min(self):
        self.assertEqual(self._neck(0.4, dru=width_rule(0.26, OWN)), (1, 0.26))  # was 0.2

    def test_an_overlap_the_minimum_cannot_clear_is_left_as_drawn(self):
        # drawn 0.7: its edge is 0.05 inside the pad; at the 0.35 minimum the gap
        # is 0.125, short of the 0.15 clearance. Our patch gave (1, 0.35) here.
        self.assertEqual(self._neck(0.7, dru=width_rule(0.35, OWN)), (0, 0.7))

    def test_rule_of_another_net_or_layer_does_not_bind(self):
        self.assertEqual(self._neck(dru=width_rule(0.35, FOREIGN)), (1, 0.2))
        self.assertEqual(self._neck(dru=width_rule(0.35, OWN, 'B.Cu')), (1, 0.2))

    def test_layer_scoped_rule_binds_on_its_layer(self):
        self.assertEqual(self._neck(dru=width_rule(0.35, OWN, 'F.Cu')), (0, 0.35))

    def test_custom_rule_holds_under_fab_escalation(self):
        fab_tiers.set_escalation_policy('fab')
        self.assertEqual(self._neck(dru=width_rule(0.35, OWN)), (0, 0.35))

    def test_board_setup_min_holds_under_board_escalation_only(self):
        self.assertEqual(self._neck(0.4, board_min=0.26), (1, 0.26))
        fab_tiers.set_escalation_policy('fab')
        self.assertEqual(self._neck(0.4, board_min=0.26), (1, 0.2))


if __name__ == '__main__':
    unittest.main(warnings='ignore')
