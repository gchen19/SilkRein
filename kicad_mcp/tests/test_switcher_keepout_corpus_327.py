"""``_generate_switcher_keepout_zones`` returns what it returned before #327.

The byte corpus (``switcher_keepout_corpus_327``) is the gate for the stage
extraction: 110 specs, 84 direct calls each, the full return value hashed per
spec. Measured on the function before its first edit, the corpus executes 211
of its 219 statements and kills 18 of 21 hand-made mutants (a constant nudged,
a sign flipped, a guard dropped). The eight statements and the two live
mutants it cannot reach are pinned on hand-built inputs in
``test_switcher_keepout_branches_327``; the third surviving mutant (dropping
the "recipe entry with no victims" skip) is equivalent, because a keep-out
with no victim nets resolves to no geometry.
"""
from __future__ import annotations

import json

import pytest

from tests import switcher_keepout_corpus_327 as corpus
from tests.conftest import seeded_footprints, shipped_footprints


@pytest.fixture(scope="module")
def cases() -> dict[str, dict[str, dict]]:
    with shipped_footprints():  # an earlier module may have left one behind (#604)
        return {name: corpus.spec_cases(name, spec)
                for name, spec in corpus.corpus_specs()}


def test_every_spec_returns_what_the_manifest_recorded(cases):
    want = json.loads(corpus.MANIFEST.read_text())
    got = {name: corpus._sha(by_case) for name, by_case in cases.items()}
    moved = sorted(k for k in set(got) | set(want) if got.get(k) != want.get(k))
    assert not moved, f"switcher keep-out output moved for: {moved}"


def test_the_corpus_is_not_a_pile_of_empty_answers(cases):
    """A corpus of ``([], [])`` would pin nothing: every spec makes a zone under
    some variant, most calls make one, and no call is a pinned exception."""
    flat = [case for by_case in cases.values() for case in by_case.values()]
    assert len(cases) == 110
    assert len(flat) == 110 * len(corpus.POSES) * len(corpus.VARIANTS) == 9240
    assert not [c for c in flat if "raised" in c]
    assert all(any(c["zones"] for c in by_case.values()) for by_case in cases.values())
    assert sum(bool(c["zones"]) for c in flat) > len(flat) // 2


def test_a_scatter_pose_is_a_function_of_its_key_only():
    name, spec = "syn_buck", corpus.SYNTHETIC_SPECS["syn_buck"]
    pose = ("near-3", 6.0, 3)
    first = corpus.posed_circuit(name, spec, pose)
    again = corpus.posed_circuit(name, spec, pose)
    other = corpus.posed_circuit(name, spec, ("near-4", 6.0, 4))
    at = [(p.ref, p.pcb_at_mm, p.pcb_rotation_deg) for p in first.parts]
    assert at == [(p.ref, p.pcb_at_mm, p.pcb_rotation_deg) for p in again.parts]
    assert at != [(p.ref, p.pcb_at_mm, p.pcb_rotation_deg) for p in other.parts]
    assert all(94.0 <= x <= 106.0 and 94.0 <= y <= 106.0 and rot in (0.0, 90.0, 180.0, 270.0)
               for _ref, (x, y), rot in at)


def test_a_footprint_an_earlier_module_registered_does_not_reach_the_corpus():
    """#604: a leaked ``RWL0009A`` gave ``tps61235`` a land and moved its digest."""
    from kicad_mcp.authoring import pcb_writer

    catalog = pcb_writer.FOOTPRINT_CATALOG
    with seeded_footprints("RWL0009A"):
        leaked = catalog["RWL0009A"] = dict(catalog["SOIC-8"])
        with shipped_footprints():
            assert "RWL0009A" not in catalog
        assert catalog["RWL0009A"] is leaked
