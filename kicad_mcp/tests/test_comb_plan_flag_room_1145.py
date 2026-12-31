"""#1145 — the comb planner keeps the room a driver flag takes at its mark.

#915 gives a driver PWR_FLAG a place of its own when the sheet is written: last, in the
room that is left. ``side_comb`` plans on the written sheet, and with the flag already gone
it took that room. On lt3045 the flag no longer counted in U1.11's pin-name reach, the comb
was planned one lane shallower, and the sheet that shipped struck PG through with its wire.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from silkrein.core import sexpr
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.schematic.authoring.sch_gd import open_lanes, side_comb
from silkrein.schematic.authoring.sch_gd.verification import golden
from silkrein.schematic.authoring.sch_gd.verification.emit_cache import cached_run_once


def _recorded(fixture: str) -> dict:
    return json.loads(golden._combo_path(fixture).read_text())["combo"]


def _anchors(text: str) -> tuple[list, set]:
    """``(anchors of the PWR_FLAGs, anchors of every other power symbol)``."""
    flags, others = [], set()
    for sym in sexpr.find_all(sexpr.loads(text), "symbol"):
        lib = (sexpr.first(sym, "lib_id") or (None, ""))[1]     # a lib_symbols entry has none
        if lib.startswith("power:"):
            at = tuple(float(v) for v in sexpr.first(sym, "at")[1:3])
            if lib == "power:PWR_FLAG":
                flags.append(at)
            else:
                others.add(at)
    return flags, others


@pytest.mark.parametrize("fixture", ["lt3045", "tlv70033"])
def test_the_flag_leaves_its_mark_on_the_shipped_sheet_only(fixture):
    spec, combo = golden.load_spec(fixture), _recorded(fixture)

    def written(**kw):
        return _anchors(golden._serialize(
            golden.shipped_build(spec, cached_run_once(spec, combo), combo), **kw))
    flags, marks = written(flags_own_place=False)
    assert flags and set(flags) <= marks
    flags, marks = written()
    assert flags and not set(flags) & marks


def test_lt3045_comb_is_planned_at_its_recorded_depth():
    """The plan itself, in seconds; the whole selection is the slow golden's."""
    spec = golden.load_spec("lt3045")
    circuit = parse_spec(spec, strict=False)
    lanes = {"open_lanes": "0"}
    sheet = side_comb._Sheet(open_lanes.shipped(spec, lanes), circuit)
    assert sheet.name_reach()["U1.11"] == pytest.approx(11.62, abs=0.01)
    hub, side, rows = next(s for s in sheet.sides()
                           if any(net in sheet.on_labels for _y, _x, _p, net in s[2]))
    ctx = SimpleNamespace(spec=spec, circuit=circuit)
    plan = side_comb._offered(ctx, sheet, hub, side, rows, set(), lanes)[0]
    trial = side_comb._trial_combo(sheet, lanes, plan)
    assert trial["pin_pose"] == _recorded("lt3045")["pin_pose"]
