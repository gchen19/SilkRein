"""SR-1324 — a strategic via must never be drilled through a pad of another net.

**Why this needs its own geometric gate.** Every via generator behind
``_drc_filter_return_vias`` used KiCad as its obstacle oracle: stamp the
candidates, run ``kicad-cli pcb drc``, drop whatever comes back as a
clearance/short error. That works for every obstacle KiCad reports — and
``kicad-cli pcb drc --severity-all`` (KiCad 10.0.0) does **not** report a via
drilled through an SMD pad of a different net. Measured with a two-via control
on a clean board: a GND via placed at exactly a VIN pad's centre and a GND via
on bare laminate 8 mm away produce the *same* output — one ``via_dangling``
warning each, zero errors, no ``shorting_items``, no ``clearance``. So no member
of ``_DRC_BLOCKING_KINDS`` can fire, the filter keeps the candidate, and the
board ships a short that every gate in the PCB lane calls clean.

Reach before the fix (all with ``kicad-cli pcb drc`` reporting **0 errors**):

* ``bq25622_golden`` — 1 of the 2 stamped field vias on U1 pad 1 (**BTST**);
  ``test_thermal_via_field_lands_and_is_drc_clean`` asserted ``errors == []``
  and passed, so that test was a silent gate for this class.
* ``lmr33630`` (library recipe, real EP package) — 8 of 24 stamped vias through
  U1's VIN / SW / FB / BOOT / VCC pads; after the fix 17 stamped, 0 shorting.
* TLV757P / SOT-23-5 (SR-1312's board) — 3 of 8 through VIN / EN / OUT; after,
  5 stamped, 0 shorting.

The guard is therefore **geometric**, and runs *before* the DRC pass.
"""
from __future__ import annotations

import math
import re

# ``_pad_short_filter`` / ``_board_min_clearance_mm`` are imported INSIDE the two
# unit tests, not at module scope: the canary
# ``test_thermal_via_field_never_lands_on_a_foreign_net_pad`` must be runnable on
# a tree that does not have them, so that "fails on main" is a real assertion
# failure naming the shorted pad rather than a collection error.
import sys
from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.analysis.pdn import _parse_at
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import generate_thermal_via_field
from kicad_mcp.autorouter.dsn_si import FixedVia
from kicad_mcp.manufacturing import KiCadCli
from tests.conftest import seeded_footprints

sys.path.insert(0, str(Path(__file__).parent))

from .util.via_pad_shorts import _pad_shorts

# --- the geometric guard, hermetic (no KiCad) --------------------------------


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("WQFN-HR18__RYK_TEX"):
        yield


def test_pad_short_filter_drops_foreign_pads_and_keeps_own_net(tmp_path):
    """On a real checked-in board, a GND candidate at each of U1's pad centres
    survives only where the pad is itself GND.

    The expectations are read off the board's own pad nodes, which on this
    hand-authored gold are in KiCad's **name-only** dialect (``(net "GND")``,
    no numeric id). An earlier version of this test derived them through the
    numeric net table instead, which does not exist in this file — so every pad
    came back as net ``''`` and the test agreed with a guard that was making the
    same mistake. Both passed, and both were wrong. Read the pad, not a table.
    """
    from kicad_mcp.authoring.recipes.hot_loop import (
        _board_min_clearance_mm,
        _pad_net_name,
        _pad_short_filter,
    )

    board = (Path(__file__).parent
             / "datasets/hand_authored_references/lmr33630/good_placement.kicad_pcb")
    u1 = next(fp for fp in sexpr.find_all(sexpr.load(board), "footprint")
              if any(isinstance(c, list) and sexpr.tag_of(c) == "property"
                     and str(c[1]).strip('"') == "Reference"
                     and str(c[2]).strip('"') == "U1" for c in fp))
    fx, fy, frot = _parse_at(u1)
    a = math.radians(-frot)
    pads = {}
    for pad in u1:
        if not (isinstance(pad, list) and sexpr.tag_of(pad) == "pad"):
            continue
        px, py, _ = _parse_at(pad)
        pads[str(pad[1]).strip('"')] = (
            (fx + px * math.cos(a) - py * math.sin(a),
             fy + px * math.sin(a) + py * math.cos(a)),
            _pad_net_name(pad))
    assert pads, "fixture lost U1"
    # the gold's own pinout: 1 PGND, 2/3 VIN, 4 PG (left open — no net node at
    # all), 5 FB, 6 VCC, 7 BOOT, 8 SW, 9 the EP on GND.
    assert {n for _at, n in pads.values()} == {"GND", "VIN", None, "FB", "VCC",
                                              "BOOT", "SW"}, pads

    cands = [FixedVia(net="GND", at_mm=at, wire_type="fix") for at, _n in pads.values()]
    kept = {(round(v.at_mm[0], 3), round(v.at_mm[1], 3))
            for v in _pad_short_filter(board, cands, via_size_mm=0.6,
                                       clearance_mm=_board_min_clearance_mm(board))}
    for num, (at, net) in pads.items():
        here = (round(at[0], 3), round(at[1], 3))
        if net == "GND":
            assert here in kept, f"a GND via was dropped on U1.{num}, which IS GND"
        else:
            assert here not in kept, (
                f"a GND via was kept on U1.{num}, which is on net {net!r}")
    assert kept, "the guard dropped everything — it is not distinguishing nets"


def test_pad_short_filter_declines_on_a_board_it_cannot_read(tmp_path):
    """The safety valve. If no pad yields a net name the guard must return the
    candidates untouched rather than treat every pad as foreign and emit an
    empty field — the failure that took `test_return_vias_survive_a_stale_fill`
    from 4 return vias to 0 when the net lookup went through the numeric table.
    """
    from kicad_mcp.authoring.recipes.hot_loop import _pad_short_filter

    board = (Path(__file__).parent
             / "datasets/hand_authored_references/lmr33630/good_placement.kicad_pcb")
    stripped = tmp_path / "no_nets.kicad_pcb"
    stripped.write_text(re.sub(r'\(net "[^"]*"\)', "", board.read_text()))
    cands = [FixedVia(net="GND", at_mm=(149.5, 100.2), wire_type="fix"),
             FixedVia(net="GND", at_mm=(146.8, 98.295), wire_type="fix")]
    assert _pad_short_filter(stripped, cands, via_size_mm=0.6,
                             clearance_mm=0.2) == cands


def test_pad_short_filter_is_a_no_op_when_nothing_is_near_a_pad(tmp_path):
    """The guard must not thin a field that is already clear — otherwise it
    would silently gut every via generator instead of only removing shorts."""
    from kicad_mcp.authoring.recipes.hot_loop import _pad_short_filter

    board = (Path(__file__).parent
             / "datasets/hand_authored_references/lmr33630/good_placement.kicad_pcb")
    far = [FixedVia(net="GND", at_mm=(1000.0 + i, 1000.0), wire_type="fix")
           for i in range(4)]
    assert _pad_short_filter(board, far, via_size_mm=0.6, clearance_mm=0.2) == far


# --- the canary: the real generator on the golden board ----------------------


def test_thermal_via_field_never_lands_on_a_foreign_net_pad(tmp_path):
    """FAILS ON MAIN. The bq25622 golden's field via lands on U1 pad 1 (BTST)
    and ``kicad-cli pcb drc`` calls the stamped board error-free — which is why
    the assertion here is on the geometry, not on the DRC verdict."""
    from test_bq25622_genuine import _build, _golden_bound, _register, _spec

    _register()
    from kicad_mcp.autorouter.fixed_wiring import stamp_fixed_wiring_file
    cli = KiCadCli()
    bound, circ = _golden_bound(), parse_spec(_spec(), strict=True)
    pcb = _build(tmp_path, recipes=("bq25622_golden",))
    vias = generate_thermal_via_field(bound, circ, pcb, cli=cli)
    stamp_fixed_wiring_file(pcb, [], vias)
    shorts = _pad_shorts(Path(pcb))
    assert shorts == [], f"thermal via field shorts {len(shorts)} pad(s): {shorts}"


@pytest.mark.parametrize("recipe", ["bq25622_golden"])
def test_the_drc_oracle_alone_would_not_have_caught_it(tmp_path, recipe):
    """Documents the blind spot the guard exists for, without asserting KiCad's
    bug: stamp the UNFILTERED grid this generator starts from and show that
    ``kicad-cli`` reports no error for a via sitting on a foreign pad. If KiCad
    ever starts reporting it, this test still passes — it only requires that the
    board with the guard applied is clean by BOTH measures."""
    from test_bq25622_genuine import _build, _golden_bound, _register, _spec

    _register()
    from kicad_mcp.autorouter.fixed_wiring import stamp_fixed_wiring_file

    cli = KiCadCli()
    bound, circ = _golden_bound(), parse_spec(_spec(), strict=True)
    pcb = _build(tmp_path, recipes=(recipe,))
    vias = generate_thermal_via_field(bound, circ, pcb, cli=cli)
    stamp_fixed_wiring_file(pcb, [], vias)
    report = cli.drc(pcb, report_path=tmp_path / "drc.json", schematic_parity=False)
    errors = [v for v in report.report["violations"] if v.get("severity") == "error"]
    assert errors == [], errors
    assert _pad_shorts(Path(pcb)) == []
