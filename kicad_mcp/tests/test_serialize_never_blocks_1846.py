"""SR-1846 — ``serialize``'s five "never block emission" arms, pinned before its extraction.

The SR-1846 byte gate (``corpus_1669``) and the existing document-layer / multi-unit /
cross-sheet tests reach 116 of ``serialize``'s 121 statements. The other five are the
``except`` arms that keep an emit alive when a cosmetic actor raises. Each is pinned the
same way, on the ``ams1117`` golden: with the actor RAISING, the emitted text must equal
the text with the actor patched to a NO-OP (``{}`` where it returns one) — the arm
swallows the failure and nothing else changes. They pass on the function before its
extraction and after (every actor is looked up in ``serialize_emit``'s globals, where
both the old body and the new stage methods resolve it).
"""
from __future__ import annotations

import copy

import pytest

from kicad_mcp.authoring.sch_gd import glue, serialize_emit
from kicad_mcp.authoring.sch_gd.verification.golden import load_spec


@pytest.fixture(scope="module")
def ams():
    return glue._run_once(load_spec("ams1117"))


def _emit(res, **kw):
    return serialize_emit.serialize(copy.deepcopy(res.geometry), copy.deepcopy(res.parts),
                                    res.catalog, **kw)


def _boom(*a, **k):
    raise RuntimeError


@pytest.mark.parametrize("actor, noop, kw", [
    ("_relocate_crossing_stubs", None, {"relocate_crossing_stubs": True}),
    ("_expanded_subsystem_boxes", {}, {}),
    ("_joint_relocate_boxed_ics", None, {}),
    ("_relocate_pierced_glyphs", 0, {}),
    ("_annotation_overrides", {}, {}),
])
def test_a_raising_actor_is_swallowed_and_changes_nothing_else(ams, monkeypatch, actor, noop,
                                                               kw):
    monkeypatch.setattr(serialize_emit, actor, lambda *a, **k: noop)
    quiet = _emit(ams, **kw)
    monkeypatch.setattr(serialize_emit, actor, _boom)
    loud = _emit(ams, **kw)
    assert loud.startswith("(kicad_sch") and loud == quiet


def test_the_rail_less_glyph_warning_names_serializes_caller():
    """A warning's source location is behaviour too: the default filter de-duplicates on
    it (moved one frame deeper, the lm2662 corpus case printed 2 of its 22 warnings), and it
    is what a reader of stderr is pointed at. stacklevel must name serialize's CALLER:
    on lm2662 that is glue's scoring-frame emits (glue.py / its glue_* siblings),
    never serialize_emit.py itself."""
    import os
    import warnings

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        # lm2662 under its golden combo, as corpus_1669 runs it
        glue._run_once(load_spec("lm2662"), comb_planner=True, port_labels=True)
    hits = [w for w in caught if "has no recognised rail glyph" in str(w.message)]
    where = {os.path.basename(w.filename) for w in hits}
    assert hits and all(n.startswith("glue") for n in where), where
