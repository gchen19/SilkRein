"""SR-2125 — the third zero-length-wire source: ``_slide_labels_off_annotations``.

Its ``slide = 0.0`` step ("stay at the pin") snapped the pin, which lands one
ULP off an on-grid raw pin (106.67999999999999 vs 106.68), so ``anchor != pin``
held and a stub was drawn whose two ends WRITE identically. The guarded label
slide (``glue_stages_labels._stage_guarded_label_slide``) then scored that
frame — and every stage after it saw the phantom wire until wire hygiene
dropped it. On main 56d17c88 the 101 goldens' builds created 132 such stubs in
20 fixtures; none reached a shipped sheet.

Fixed with the SR-2104 pattern: at slide 0, keep the pin when the snap does not
move it in the written precision.
"""
from __future__ import annotations

import json

import pytest

from kicad_mcp.authoring.sch_gd import glue_stages_labels as gsl
from kicad_mcp.authoring.sch_gd.serialize_grid import _emits_as_point
from kicad_mcp.authoring.sch_gd.verification import golden as gh

# fixture -> stubs main created (measured at 56d17c88, recorded combo).
_CARRIERS = {"dual_ldo_power_tree": 1, "opamp_inverter": 1,
             "regulator_with_fb_and_indicator": 1}


@pytest.mark.parametrize("fx", sorted(_CARRIERS))
def test_label_slide_creates_no_point_stub(fx, monkeypatch):
    from kicad_mcp.authoring.sch_gd.glue import _run_once

    orig = gsl._slide_labels_off_annotations
    calls: list[int] = []
    created: list[tuple] = []

    def wrapped(labels, owner, occ, pin_outward, geometry, *a, **k):
        n0 = len(geometry.wires)
        out = orig(labels, owner, occ, pin_outward, geometry, *a, **k)
        calls.append(out[0])
        created.extend((w.net, w.a, w.b) for w in geometry.wires[n0:]
                       if _emits_as_point(w.a, w.b))
        return out

    monkeypatch.setattr(gsl, "_slide_labels_off_annotations", wrapped)
    combo = json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    # NOT cached_run_once: the memo would hand back a build the wrapper never saw.
    _run_once(gh.load_spec(fx), **combo)
    assert sum(calls) > 0, f"{fx}: the label slide moved nothing — the probe is vacuous"
    assert created == [], (
        f"{fx}: the label slide drew {len(created)} stub(s) whose ends write "
        f"identically (main drew {_CARRIERS[fx]}): {created}")
