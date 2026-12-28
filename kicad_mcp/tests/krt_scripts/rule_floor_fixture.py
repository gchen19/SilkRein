"""Boards and design rules for the track-width floor tests (SR-2860, SR-2876, SR-2898).

The rules are read by the real resolver (`design_rules.install_design_rules`)
from a `.kicad_dru` / `.kicad_pro` written beside the board, never mocked: what
is under test is which of the resolver's answers each neck asks for.
"""
import contextlib
import io
import json
import os
import tempfile
import unittest
from types import SimpleNamespace

import fab_tiers
from design_rules import install_design_rules
from kicad_parser import BoardInfo, Net, Pad, PCBData, Segment
from routing_config import GridRouteConfig

OWN, FOREIGN = 1, 2
NAMES = {OWN: '/USB_D+', FOREIGN: '/USB_D-'}


def seg(x0, y0, x1, y1, width, net=OWN, layer='F.Cu'):
    return Segment(start_x=x0, start_y=y0, end_x=x1, end_y=y1,
                   width=width, layer=layer, net_id=net)


def pad(ref, x, y, net=FOREIGN, size=0.5):
    return Pad(ref, '1', x, y, 0.0, 0.0, size, size, 'rect', ['F.Cu'], net,
               NAMES[net], pad_type='smd')


def board(pads=(), segments=(), copper=('F.Cu', 'B.Cu')):
    by_net = {}
    for p in pads:
        by_net.setdefault(p.net_id, []).append(p)
    return PCBData(
        board_info=BoardInfo(layers=dict(enumerate(copper)), copper_layers=list(copper),
                             board_bounds=(-20.0, -20.0, 20.0, 20.0)),
        nets={i: Net(i, n) for i, n in NAMES.items()},
        footprints={p.component_ref: SimpleNamespace(reference=p.component_ref, pads=[p])
                    for p in pads},
        vias=[], segments=list(segments), pads_by_net=by_net)


def width_rule(minimum, net=None, layer=None):
    """One .kicad_dru track_width rule, for a net and / or a layer."""
    where = f'(layer "{layer}") ' if layer else ''
    whose = f"(condition \"A.NetName == '{NAMES[net]}'\") " if net else ''
    return f'(rule "w{minimum:g}" {where}{whose}(constraint track_width (min {minimum:g}mm)))\n'


def config(pcb, dru='', board_min=None, **sizes):
    """A run's config on `pcb`, with the rules files' rules installed."""
    cfg = GridRouteConfig(**{'track_width': 0.2, 'clearance': 0.15,
                             'layers': list(pcb.board_info.copper_layers), **sizes})
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, 'b.kicad_pcb')
        if dru:
            with open(path[:-len('pcb')] + 'dru', 'w', encoding='utf-8') as f:
                f.write('(version 1)\n' + dru)
        with open(path[:-len('pcb')] + 'pro', 'w', encoding='utf-8') as f:
            json.dump({'board': {'design_settings': {'rules': (
                {'min_track_width': board_min} if board_min else {})}}}, f)
        with contextlib.redirect_stdout(io.StringIO()):
            install_design_rules(cfg, path, pcb)
    assert cfg.rules is not None, 'the design rules did not resolve'
    return cfg


class EscalationBoard(unittest.TestCase):
    """Under ``--escalation board``, where every minimum the board declares
    holds (the CLI's own default is ``fab``, where a Board Setup minimum is
    soft and only a .kicad_dru one holds)."""

    def setUp(self):
        prev = fab_tiers.get_escalation_policy()
        self.addCleanup(lambda: fab_tiers.set_escalation_policy(*prev))
        fab_tiers.set_escalation_policy('board')
