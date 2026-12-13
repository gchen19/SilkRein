"""SR-1842 — ``_annotation_overrides``' defensive branches the 1,094-case byte corpus never takes.

``corpus_1669`` (the SR-1842 byte gate) plus the existing annotation tests reach 163 of the
function's 167 statements. These pin the other four, on real inputs (the ``ams1117`` golden's
own parts / catalog / geometry), and pass on the function before its extraction and after:

* a malformed comb hint and a hint for an unknown ref are skipped, never block the rest;
* a failing multi-unit lookup (SR-717) falls back to the part's union body box;
* the faithful Reference escape returns its input unchanged when no clear spot exists.

The serializer calls this inside a bare ``try/except`` that falls back to ``{}``, so a
defect here would not raise at the seam — it would silently drop every override. Direct
calls see the exception.
"""
from __future__ import annotations

import copy
import hashlib

import pytest

from kicad_mcp.authoring.sch import geometry as sch_geometry
from kicad_mcp.authoring.sch_gd import glue
from kicad_mcp.authoring.sch_gd.serialize_annotations import _annotation_overrides
from kicad_mcp.authoring.sch_gd.verification.golden import load_spec


@pytest.fixture(scope="module")
def ams():
    res = glue._run_once(load_spec("ams1117"))
    return res.parts, res.catalog, res.geometry


def test_comb_hints_skip_an_unknown_ref_and_a_malformed_hint(ams):
    parts, catalog, geom = ams
    base = _annotation_overrides(parts, catalog, geom, [])
    g = copy.copy(geom)
    g.annotation_hints = {"C1": ((1.0, -2.0, "left"), (3.0, 4.0, "right")),
                          "ZZ9": ((0.0, 0.0, "left"), (0.0, 0.0, "left")),
                          "C2": "not a hint"}
    got = _annotation_overrides(parts, catalog, g, [])
    ax, ay = parts["C1"].at_mm
    assert got["C1"] == ((ax + 1.0, ay - 2.0, "left"), (ax + 3.0, ay + 4.0, "right"))
    assert "ZZ9" not in got
    assert got["C2"] == base["C2"] and got["U1"] == base["U1"]


def test_a_failing_multi_unit_lookup_falls_back_to_the_union_body(ams, monkeypatch):
    parts, catalog, geom = ams
    base = _annotation_overrides(parts, catalog, geom, [])

    def boom(*a, **k):
        raise RuntimeError
    monkeypatch.setattr(sch_geometry, "unit_body_world_bboxes", boom)
    assert _annotation_overrides(parts, catalog, geom, []) == base


def test_the_reference_escape_leaves_it_put_when_nothing_is_clear(ams, monkeypatch):
    """C2's body blown up to cover the sheet makes every other Reference foreign-body dirty,
    and a sheet-sized title box makes every escape candidate a no-fly: the escape must
    return its input unchanged. Pinned on the unmodified function (sha of the result)."""
    parts, catalog, geom = ams
    real = sch_geometry.body_world_bbox
    monkeypatch.setattr(sch_geometry, "body_world_bbox",
                        lambda p, lib, cat: ((0.0, 0.0, 400.0, 300.0) if p.ref == "C2"
                                             else real(p, lib, cat)))
    got = _annotation_overrides(parts, catalog, geom, [(0.0, 0.0, 400.0, 300.0)])
    assert sorted(got) == ["C1", "C2", "U1"]
    assert hashlib.sha256(repr(sorted(got.items())).encode()).hexdigest()[:16] == PINNED


PINNED = "bb5428ec7306de10"
