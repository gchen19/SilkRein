"""SR-2125 — refine may not slide a label's text into a part body it cannot see.

Without the slide-0 stub (SR-2125), tps546c23's refine pass 2 slid ``VOUT`` 7.62 mm
along its pin axis into C8: the refine frame (ink ruler OFF, SR-1548) demotes a
label on any body's pin axis to a COSMETIC ``structural_pin_label``, while
``diagnose`` (ink ON) prices it ``label_inside_body`` HARD. ``count_label_inside_body``
prices that one kind with the ink rule, and refine's gates never let it rise.

Driven on dual_ldo_power_tree's recorded build, with its two LDOs on header strips as
they were before #366: C3's ``VDD_3V3`` label is walked down its own pin axis into C3.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.boundary_score import ViolationKind, score_pool
from kicad_mcp.authoring.sch.label_body_ink import count_label_inside_body
from kicad_mcp.authoring.sch.obstacle_pool_from_geometry import build_pool_from_geometry
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once

_FX = "dual_ldo_power_tree"
_STRIP = Path(__file__).parent / "datasets" / "strip_symbols_366" / f"{_FX}.spec.json"
_PIN = (107.95, 129.54)   # C3's VDD_3V3 pin tip, where its label sits (moved by #366)


@pytest.fixture
def build():
    combo = json.loads(gh._combo_path(_FX).read_text())["combo"]
    return cached_run_once(json.loads(_STRIP.read_text()), combo)


def _label_at_pin(res):
    hits = [lab for lab in res.geometry.labels
            if lab.net == "VDD_3V3" and lab.at == pytest.approx(_PIN, abs=1e-6)]
    assert len(hits) == 1, "fixture drift: C3's VDD_3V3 label moved"
    return hits[0]


def _pool(res):
    return build_pool_from_geometry(res.geometry, res.parts, res.catalog,
                                    driven_power_nets=res.driven_power_nets,
                                    destack=False)


def test_label_at_its_pin_is_not_counted(build):
    _label_at_pin(build)
    assert count_label_inside_body(_pool(build)) == 0


@pytest.mark.parametrize("rot", [0.0, 90.0, 180.0, 270.0])
def test_label_slid_into_the_cap_is_counted_where_the_refine_frame_is_blind(build, rot):
    lab = _label_at_pin(build)
    lab.at, lab.rotation = (_PIN[0], _PIN[1] + 5.08), rot
    pool = _pool(build)
    assert count_label_inside_body(pool) == 1
    # The blind spot this counter exists for: the refine frame prices it free.
    sc = score_pool(pool)
    assert not any(v.kind is ViolationKind.LABEL_INSIDE_BODY
                   for t in ("lethal", "hard", "soft") for v in getattr(sc, t))
