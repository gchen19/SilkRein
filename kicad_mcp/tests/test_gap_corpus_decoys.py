"""Gap-corpus DECOY specificity locks (Tier 4 lock-in).

The gap corpus carries three deliberate decoys — fixtures where a heuristic MUST
withhold. These are the specificity guarantees no prior fixture could prove, and the
class of regression the A–E integration kept hitting (a trigger firing one fixture
too eagerly). They are SPECIFICITY tests, NOT floor ratchets (the decoys' own layouts
are intentionally crowded; we lock the TRIGGER decision, not a defect count), per the
gap-corpus doc §2.

  - ``bus_with_third_consumer`` — E (coupled mirror) must NOT fire: the J1 tap makes
    each Di net a 3-member net, so E1's "no third consumer on the bus" rejects.
  - ``indicator_not_anchored`` — B (stat_fanout / indicator) must NOT fire: the R+LED
    touch no IC pin, so the indicator motif is absent.
  - ``same_net_doubled_wire`` — neither coupled-pair / indicator / FB-divider applies.

Also guards the newer detectors against drift: the #6 FB-divider trigger
(``_has_fb_divider``) must withhold on every decoy too.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd.glue import (
    _coupled_pair_for_mirror, _has_indicator_motif, _has_fb_divider)

_FX = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"
_DECOYS = ["bus_with_third_consumer", "indicator_not_anchored", "same_net_doubled_wire"]


def _ctx(name):
    p = _FX / name / "spec.json"
    if not p.exists():
        pytest.skip(f"decoy {name} not present")
    spec = json.loads(p.read_text())
    circuit = parse_spec(spec, strict=False)
    return spec, circuit, {pp.ref: pp for pp in circuit.parts}


def test_e_withholds_on_bus_with_third_consumer():
    """E1's STRICT trigger rejects a bus whose nets carry a third consumer."""
    _spec, circuit, parts = _ctx("bus_with_third_consumer")
    assert _coupled_pair_for_mirror(circuit, parts) is None


def test_b_withholds_on_indicator_not_anchored():
    """The indicator motif is absent when the R+LED touch no IC pin."""
    spec, _circuit, _parts = _ctx("indicator_not_anchored")
    assert _has_indicator_motif(spec) is False


@pytest.mark.parametrize("name", _DECOYS)
def test_all_triggers_withhold_on_every_decoy(name):
    """No decoy trips E (coupled pair), B (indicator), or the #6 FB-divider trigger —
    the full specificity lock against any of the placement heuristics firing eagerly."""
    spec, circuit, parts = _ctx(name)
    assert _coupled_pair_for_mirror(circuit, parts) is None, f"{name}: E fired"
    assert _has_indicator_motif(spec) is False, f"{name}: B fired"
    assert _has_fb_divider(circuit, parts) is False, f"{name}: FB-divider fired"
