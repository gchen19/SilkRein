"""SR-1853 — the decoupler spread / pin-field eviction must not move a part a
``draw`` pose placed, and must say so loudly when it would have.

The 0-drift half is asserted for every corpus fixture by
``test_draw_corpus.py`` (``decap_posed_held_1853`` drifted 17.8 mm on main);
this file pins the report. A hold is always recorded; a posed cap whose body
lands ON another part (rp2040_min__E_opus C9/C10 sit inside the flash body)
is an anomaly — loud, never moved. The pose stage's own precheck declines a
body that covers a pin tip, but not body-on-body or a pin-stub graze.
"""
from __future__ import annotations

import json
from pathlib import Path

_FX = Path(__file__).parent / "datasets" / "draw_corpus" / "decap_posed_held_1853"


def _run(chain=None):
    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.glue import _run_once

    spec = json.loads((_FX / "spec.json").read_text())
    if chain is not None:
        spec["draw"] = [{"anchor": "U1.4", "chain": chain}]
    diag = Diagnostics()
    return spec, _run_once(spec, diag=diag), diag


def _holds(diag, ref):
    return [r for r in diag.records
            if r.component == "decoupler_decollide" and r.subject == ref]


def test_posed_cap_clear_of_others_is_held_quietly():
    _spec, res, diag = _run()
    posed = [r for r in diag.records
             if r.component == "user_pose" and r.decision == "posed"]
    assert posed, "fixture must pose"
    held_xy = (posed[-1].features or {})["placed"]["C1"][0]
    assert tuple(res.parts["C1"].at_mm) == tuple(held_xy)
    held = _holds(diag, "C1")
    assert [r.decision for r in held] == ["held"], held
    assert held[0] not in diag.anomalies()


def test_posed_cap_on_a_foreign_pin_is_held_and_flagged():
    """1.27 mm off the anchor the shunt cap grazes U1.3's pin stub — the
    precheck lets it pose; the decap pass must hold it AND flag it."""
    _spec, res, diag = _run([{"gap_mm": 1.27}, {"shunt_up": "C1"}])
    posed = [r for r in diag.records
             if r.component == "user_pose" and r.decision == "posed"]
    held_xy = (posed[-1].features or {})["placed"]["C1"][0]
    assert tuple(res.parts["C1"].at_mm) == tuple(held_xy)
    held = _holds(diag, "C1")
    assert [r.decision for r in held] == ["held_on_foreign"], held
    assert "U1.3" in held[0].rationale
    assert held[0] in diag.anomalies()


def test_unposed_caps_still_decollide():
    """Stripping ``draw`` restores the movers: C1 is a plain candidate again
    and no hold is recorded."""
    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.glue import _run_once

    spec = json.loads((_FX / "spec.json").read_text())
    spec.pop("draw")
    diag = Diagnostics()
    _run_once(spec, diag=diag)
    assert not [r for r in diag.records
                if r.component == "decoupler_decollide"
                and r.rule == "user_pose_frozen"]
