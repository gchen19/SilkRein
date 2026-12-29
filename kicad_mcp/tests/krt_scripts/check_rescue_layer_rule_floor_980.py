"""A rescue or terminal-escalation rung never lays a net below its rule minimum
on the layer it is on.

`net_rescue._rescue_rungs` and `_size_escalation_ladder` read the net's track
floor on the run's first layer: a `.kicad_dru` track_width rule scoped to another
layer was missed, and a net joined there shipped at the fab minimum. The rungs
hold each layer's own minimum; a rule-free net's rungs carry no per-layer width,
as before.

KRT has this itself since 0.25.2 (KRT#2288); before that it was a patch of ours.
One case differs: under a rule above the width asked, KRT draws at the rule, where
our patch kept the width asked.
"""
import unittest

import fab_tiers
from net_rescue import _rescue_rungs, _size_escalation_ladder
from rule_floor_fixture import FOREIGN, OWN, EscalationBoard, board, config, width_rule

FAB = 0.127                                              # the 2-layer fab floor


class TestRescueLayerRuleFloor(EscalationBoard):
    def ladder(self, cfg, pcb):
        return _rescue_rungs(cfg, 0.025, pcb, OWN)

    def _floors(self, **rules):
        """The narrowest width any rung of `self.ladder` lays the net at, per layer."""
        pcb = board()
        cfg = config(pcb, track_width=0.25, **rules)
        rungs = self.ladder(cfg, pcb)
        self.assertGreater(len(rungs), 1)
        return {ly: min(r.get_net_track_width(OWN, ly) for r in rungs)
                for ly in cfg.layers}, rungs

    def test_a_rule_on_another_layer_than_the_first_holds_there_only(self):
        for policy in ('board', 'fab'):
            fab_tiers.set_escalation_policy(policy)
            for net in (None, OWN):
                got, _ = self._floors(dru=width_rule(0.2, net, 'B.Cu'))
                self.assertEqual(got, {'F.Cu': FAB, 'B.Cu': 0.2})

    def test_a_rule_above_the_width_asked_wins_on_its_layer(self):
        got, _ = self._floors(dru=width_rule(0.4, OWN, 'B.Cu'))
        self.assertEqual(got, {'F.Cu': FAB, 'B.Cu': 0.4})      # our patch: 0.25

    def test_no_rule_no_layer_width(self):
        for dru in ('', width_rule(0.2, FOREIGN, 'B.Cu')):
            got, rungs = self._floors(dru=dru)
            self.assertEqual(got, {'F.Cu': FAB, 'B.Cu': FAB})
            self.assertTrue(all(not r.layer_widths and not r.net_layer_widths for r in rungs))

    def test_a_rule_on_every_layer_is_the_floor_as_before(self):
        got, rungs = self._floors(dru=width_rule(0.2, OWN))
        self.assertEqual(got, {'F.Cu': 0.2, 'B.Cu': 0.2})
        self.assertTrue(all(not r.layer_widths and not r.net_layer_widths for r in rungs))


class TestTerminalEscalationLayerRuleFloor(TestRescueLayerRuleFloor):
    def ladder(self, cfg, pcb):
        return _size_escalation_ladder(cfg, pcb, OWN)


if __name__ == '__main__':
    unittest.main()
