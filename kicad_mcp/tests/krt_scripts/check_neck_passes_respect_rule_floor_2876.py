"""The other necks never narrow a track below the net's design-rule minimum
either (SR-2876).

Each asks the net's track_width minimum on the SEGMENT's layer:

* the diff-pair partner neck (`_neck_pair_partner_grazes`) and the graze
  prune's soft-joint neck (`prune_grazing_segments`) asked for a custom
  (.kicad_dru) minimum only, so under ``--escalation board`` they went below
  the Board Setup minimum that policy holds;
* the terminal neck (`_neck_terminal_grazes`) and the pour-launch weld test
  that predicts it asked with no layer: a `(layer ...)` rule was missed under
  ``board``, and bound on every other layer under ``fab``. A terminal welded to
  the net's own narrower stub (KRT#1546) went below any rule, to the stub's width;
* the widths a pair that does not fit is narrowed to (`narrow_pair_rungs`,
  KRT#1742) missed a `(layer ...)` rule the same way: a pair held at 0.3 mm on
  F.Cu was drawn there at 0.2174;
* the routing-time neck-down (`_neck_width_for_net`) holds it already.

KRT has this itself since 0.25.2 (KRT#2288); before that it was a patch of ours.
Two cases differ, both on the safe side: a rule now binds over a floor the caller
gives, and a pair's connector takes its layer's minimum where it is drawn
(`_leg_width`), not in the narrowed config.
"""
import contextlib
import io
import unittest
from types import SimpleNamespace

import fab_tiers
import single_ended_routing as ser
from diff_pair_loop import narrow_pair_rungs, narrowed_pair_config, pair_width_floors
from diff_pair_routing import _leg_width, _neck_pair_partner_grazes
from pcb_modification import prune_grazing_segments
from routing_config import GridCoord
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

RULE = 0.35


class TestPairPartnerNeck(EscalationBoard):
    def _neck(self, **rules):
        # 0.4 wide members 0.45 apart: a 0.05 gap at a 0.15 clearance
        p, n = seg(0, 0, 5, 0, 0.4), seg(0, 0.45, 5, 0.45, 0.4, FOREIGN)
        pcb = board()
        _n, hard = _neck_pair_partner_grazes([p], [n], config(pcb, **rules), pcb)
        return p.width, n.width, len(hard)

    def test_no_rule_necks_clear(self):
        self.assertEqual(self._neck(), (0.1996, 0.4, 0))

    def test_custom_min_floors_both_and_the_pair_is_refused(self):
        dru = width_rule(RULE, OWN) + width_rule(RULE, FOREIGN)
        self.assertEqual(self._neck(dru=dru), (RULE, RULE, 1))

    def test_board_setup_min_floors_both(self):
        self.assertEqual(self._neck(board_min=RULE), (RULE, RULE, 1))    # was 0.1996
        fab_tiers.set_escalation_policy('fab')                           # soft there
        self.assertEqual(self._neck(board_min=RULE), (0.1996, 0.4, 0))


class TestTerminalNeck(EscalationBoard):
    def _neck(self, stub=None, floor=None, **rules):
        # a foreign pad's edge 0.25 from the centreline: clear at 0.1998
        s = seg(0, 0, 1, 0, 0.4)
        pcb = board([pad('U1', 0.5, 0.5)], [seg(-1, 0, 0, 0, stub)] if stub else [])
        ser._neck_terminal_grazes([s], [(0.0, 0.0)], pcb, OWN, config(pcb, **rules),
                                  floor=floor)
        return s.width

    def test_no_rule_necks_clear(self):
        self.assertEqual(self._neck(), 0.1998)

    def test_layer_scoped_rule_is_the_floor_on_its_layer(self):
        self.assertEqual(self._neck(dru=width_rule(RULE, OWN, 'F.Cu')), RULE)  # was 0.1998

    def test_rule_on_another_layer_does_not_bind(self):
        for policy in ('board', 'fab'):                                  # fab: was 0.35
            with self.subTest(policy):
                fab_tiers.set_escalation_policy(policy)
                self.assertEqual(self._neck(dru=width_rule(RULE, OWN, 'B.Cu')), 0.1998)

    def test_a_narrower_stub_does_not_take_it_below_the_rule(self):
        for rules in ({'dru': width_rule(RULE, OWN)}, {'board_min': RULE},
                      {'dru': width_rule(RULE, OWN, 'F.Cu')}):
            with self.subTest(**rules):
                self.assertEqual(self._neck(stub=0.2, **rules), RULE)    # was 0.2

    def test_a_stub_below_the_fab_floor_is_still_followed(self):
        # KRT#1546 as it was, where no rule binds: 0.12 is under the 0.127 fab floor
        s = seg(0, 0, 1, 0, 0.4)
        pcb = board([pad('U1', 0.5, 0.46)], [seg(-1, 0, 0, 0, 0.12)])
        ser._neck_terminal_grazes([s], [(0.0, 0.0)], pcb, OWN, config(pcb))
        self.assertEqual(s.width, 0.12)

    def test_a_rule_binds_over_a_floor_the_caller_gives(self):
        self.assertEqual(self._neck(floor=0.1), 0.1998)
        self.assertEqual(self._neck(floor=0.1, dru=width_rule(RULE, OWN)), RULE)


class TestLaunchWeldTest(EscalationBoard):
    def _ok(self, **rules):
        # the terminal piece at (0, 0) has room for 0.1998 beside the pad
        pcb = board([pad('U1', 0.0, 0.5)])
        cfg = config(pcb, **rules)
        test = ser._launch_weld_test(pcb, OWN, cfg, GridCoord(cfg.grid_step),
                                     cfg.layers, ())
        return bool(test(0.0, 0.0, 0))

    def test_no_weld_where_the_neck_may_not_clear(self):
        self.assertTrue(self._ok())
        self.assertFalse(self._ok(dru=width_rule(RULE, OWN)))
        self.assertFalse(self._ok(dru=width_rule(RULE, OWN, 'F.Cu')))    # was True
        self.assertTrue(self._ok(dru=width_rule(RULE, OWN, 'B.Cu')))


class TestGrazePruneNeck(EscalationBoard):
    def _neck(self, **rules):
        # A 0.4 wide jog whose neighbours' end caps overlap, on a loop: its
        # removal would leave a soft joint, so it is necked clear of the pad.
        jog = seg(-0.05, 0, 0.05, 0, 0.4)
        segs = [jog, seg(-3, 0, -0.05, 0, 0.2), seg(0.05, 0, 3, 0, 0.2),
                seg(-3, 0, -3, -3, 0.2), seg(-3, -3, 3, -3, 0.2), seg(3, -3, 3, 0, 0.2)]
        pcb = board([pad('A', -3, 0, OWN), pad('B', 3, 0, OWN), pad('U1', 0, 0.5)], segs)
        with contextlib.redirect_stdout(io.StringIO()):
            removed = prune_grazing_segments(
                [{'new_segments': list(segs)}], pcb, {OWN}, clearance=0.15,
                check_foreign_segments=True, config=config(pcb, **rules))[0]
        return removed, jog.width

    def test_no_rule_necks_clear(self):
        self.assertEqual(self._neck(), (0, 0.1998))

    def test_rule_min_is_the_floor(self):
        self.assertGreaterEqual(self._neck(dru=width_rule(RULE, OWN))[1], RULE)
        self.assertGreaterEqual(self._neck(board_min=RULE)[1], RULE)     # was 0.1998


class TestNarrowedPairWidths(EscalationBoard):
    def _narrowest(self, **rules):
        pcb = board()
        cfg = config(pcb, layer_widths={'F.Cu': 0.4, 'B.Cu': 0.4}, grid_step=0.05,
                     **rules)
        return min(narrow_pair_rungs(cfg, pcb, SimpleNamespace(p_net_id=OWN,
                                                               n_net_id=FOREIGN)))

    def test_no_rule_goes_to_the_fab_floor(self):
        self.assertEqual(self._narrowest(), 0.127)

    def test_rule_min_of_either_member_is_the_floor(self):
        for net in (OWN, FOREIGN):
            with self.subTest(net=net):
                self.assertEqual(self._narrowest(dru=width_rule(0.3, net, None)), 0.3)
        self.assertEqual(self._narrowest(board_min=0.3), 0.3)

    def test_a_layer_rule_holds_its_layer_and_leaves_the_other_free(self):
        for net in (OWN, FOREIGN):
            for layer, other in (('F.Cu', 'B.Cu'), ('B.Cu', 'F.Cu')):
                with self.subTest(net=net, layer=layer):
                    pcb = board()
                    cfg = config(pcb, layer_widths={'F.Cu': 0.4, 'B.Cu': 0.4},
                                 grid_step=0.05, dru=width_rule(0.3, net, layer))
                    pair = SimpleNamespace(p_net_id=OWN, n_net_id=FOREIGN)
                    low = min(narrow_pair_rungs(cfg, pcb, pair))
                    self.assertEqual(low, 0.127)
                    got = narrowed_pair_config(
                        cfg, low, floors=pair_width_floors(cfg, pcb, pair))
                    self.assertEqual(got.layer_widths[layer], 0.3)     # was 0.127
                    self.assertEqual(got.layer_widths[other], 0.127)

    def test_the_connectors_keep_a_layer_minimum(self):
        pcb = board()
        pair = SimpleNamespace(p_net_id=OWN, n_net_id=FOREIGN)
        for rule in (0.15, 0.3):
            with self.subTest(rule=rule):
                cfg = config(pcb, layer_widths={'F.Cu': 0.4, 'B.Cu': 0.4},
                             track_width=0.2, dru=width_rule(rule, OWN, 'B.Cu'))
                got = narrowed_pair_config(
                    cfg, 0.127, floors=pair_width_floors(cfg, pcb, pair))
                self.assertEqual(_leg_width(got, OWN, 'B.Cu'), rule)
                self.assertEqual(_leg_width(got, OWN, 'F.Cu'), 0.127)


class TestNeckWidthForNet(EscalationBoard):
    def test_neck_down_holds_the_rule(self):
        for rules, want in (({}, 0.2), ({'dru': width_rule(0.266, OWN)}, 0.266),
                            ({'dru': width_rule(0.266, OWN, 'F.Cu')}, 0.266),
                            ({'dru': width_rule(0.1, OWN)}, 0.2),
                            ({'board_min': 0.266}, 0.266)):
            with self.subTest(**rules):
                self.assertAlmostEqual(
                    ser._neck_width_for_net(config(board(), **rules), OWN, 'F.Cu'), want)


if __name__ == '__main__':
    unittest.main(warnings='ignore')
