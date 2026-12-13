"""SR-1861 — a pose's occupancy check models only the pads a multi-unit part's
unit actually renders.

``_part_tips`` iterated ``catalog.pin_numbers(symbol)`` — every unit's pads —
at one unit's pose. On a per-unit MCP6004 that put gate D's IN- (pad 13) on
gate B's IN- (pad 6), so a chain ending ``to`` U1#u2.6 found a "foreign pin
tip" on its own endpoint and always declined; the supply unit's V+/V- (4/11)
sat above and below every gate too. SR-1810 Fable daq_node E had to move its
whole feedback row to dodge them.

The fixture is the draw corpus's ``to_gate_unit_pin_1861``: declined on main,
posed here. Its netlist is checked with kicad-cli because the in-process tier
cannot read a per-unit spec (it fails on this spec without ``draw`` too).
"""
from __future__ import annotations

import json
from pathlib import Path

_FX = Path(__file__).parent / "datasets" / "draw_corpus" / "to_gate_unit_pin_1861"


def _spec():
    return json.loads((_FX / "spec.json").read_text())


def test_part_tips_are_the_units_own_pads():
    from types import SimpleNamespace

    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.layer2_templates.user_pose import _part_tips

    spec = _spec()
    spec.pop("draw")
    res = _run_once(spec)
    ctx = SimpleNamespace(catalog=res.catalog, part_at=dict(res.parts))  # all it reads
    pads = {u: sorted(p for p, _xy in _part_tips(ctx, f"U1#u{u}")) for u in range(1, 6)}
    assert pads == {1: ["1", "2", "3"], 2: ["5", "6", "7"], 3: ["10", "8", "9"],
                    4: ["12", "13", "14"], 5: ["11", "4"]}, pads


def test_to_into_a_gate_unit_pin_poses_and_is_netlist_exact(tmp_path):
    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.verification import netlist as N

    spec = _spec()
    diag = Diagnostics()
    res = _run_once(spec, diag=diag)
    last = {r.subject: r for r in diag.records if r.component == "user_pose"}
    assert last["draw[1]"].decision == "posed", last["draw[1]"].rationale
    assert "U1#u2" in (last["draw[1]"].features or {}).get("adopted", {})
    nl, _meta = N.emitted_netlist_kicadcli(res, tmp_path, "t", with_pro=True)
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, diff
