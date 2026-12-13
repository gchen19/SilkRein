"""SR-1353 — the E2 under-IC via-field gate was passing on a shorting via.

`test_via_stitch_ground_truth_is_green` went red on `main` and was undeclared.
Bisected clean, two points:

    dedfd6d7  (parent)                      1 passed
    cf8af0ab  SR-1324, PR SR-1334               1 failed

SR-1324 gave the via generators a geometric guard for the short
`kicad-cli pcb drc --severity-all` cannot see — a via drilled through an SMD pad
of another net. On bq25622 that guard correctly drops one of the two under-IC
field vias, because it was drilled through **pad U1.1 on the BTST net**. What
was left could not satisfy the rubric:

    under_ic_via_field   status=FAIL
      dc_return_resistance_mohm:            1.0781
      dc_return_resistance_single_via_mohm: 1.0781      <- equal: n == 1

The gate read `n >= 2 and r_field < r_single`, so it had been demanding a
parallel-barrel improvement that **only the shorting via bought**. That is the
SR-1310 shape with the arm genuinely moved: re-deriving the floor is correct here,
where re-recording to hide a correctness fix would not be.

Softening `<` to `<=` alone would leave the gate asserting nothing, so the
improvement claim is kept where the package can honour it (>= 2 barrels) and the
gate now asserts, at every count, the property SR-1324 showed was silently
violated: no field via lands on a foreign-net pad.

These tests pin the parts that can be checked without a two-minute board build:
the shared rule, its bbox scoping, and that the gate is not vacuous.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb.via_pad_shorts import via_pad_shorts

_RUBRIC = (Path(__file__).parent.parent.parent
           / "design/ground_truth_rubrics_2026-06-08/bq25622.json")


def _e2_check() -> dict:
    if not _RUBRIC.exists():
        pytest.skip("rubric not present")
    d = json.loads(_RUBRIC.read_text())
    return next(c for c in d["checks"] if c["id"] == "under_ic_via_field")


# --- the rule is shared, not duplicated -------------------------------------

def test_the_test_util_delegates_to_the_product_rule():
    """SR-1324 shipped this checker under `tests/util/`; the rubric handler needs
    the SAME rule. A candidate filter and a board audit that disagree about what
    counts as a short would let exactly SR-1324's defect slip between them, so the
    shim must re-export the product function rather than hold a second copy."""
    from tests.util import via_pad_shorts as shim
    assert shim._pad_shorts is via_pad_shorts


def test_the_audit_can_be_scoped_to_one_structure(tmp_path):
    """`within` exists so grading the E2 field is not failed by a short another
    generator put elsewhere. Two vias, both shorting; the box selects one."""
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(_BOARD)
    every = via_pad_shorts(pcb)
    assert len(every) == 2, every
    near = via_pad_shorts(pcb, within=(99.0, 99.0, 101.0, 101.0))
    assert len(near) == 1, near
    assert near[0][0] == "U1.1"
    none = via_pad_shorts(pcb, within=(0.0, 0.0, 1.0, 1.0))
    assert none == []


def test_a_via_on_its_OWN_net_pad_is_never_a_short(tmp_path):
    """The null control. Same geometry, the via on the pad's own net — that is
    how a thermal via ties an exposed pad to the plane, and it must not flag,
    or the guard would gut every legitimate field."""
    pcb = tmp_path / "same.kicad_pcb"
    pcb.write_text(_BOARD.replace('(layers "F.Cu" "B.Cu") (net 2 "GND"))',
                                  '(layers "F.Cu" "B.Cu") (net 1 "BTST"))', 1))
    assert [s for s in via_pad_shorts(pcb) if s[0] == "U1.1"] == []


# --- the re-derived rubric --------------------------------------------------

def test_the_count_floor_is_the_short_free_one():
    """1, not 2 — and the trail is recorded so the next reader does not restore
    a floor that was measuring a short."""
    c = _e2_check()
    assert c["threshold"]["via_field_count_min"] == 1
    assert "SR-1324" in c["notes"] and "BTST" in c["notes"]
    assert "via_on_foreign_pad" in c["metric_keys"]


def test_the_gate_still_asserts_something():
    """⚠ Anti-vacuity. Relaxing `r_field < r_single` to `<=` at n == 1 makes that
    term always true, so if it were the only change the gate would pass on any
    board. The foreign-pad term is what carries the weight now, and the
    assertion string must say so — this is the check that fails if someone
    'simplifies' the gate back to a tautology."""
    import inspect

    from kicad_mcp.authoring.recipes import ground_truth_runner as gtr

    src = inspect.getsource(gtr.h_under_ic_via_field)
    assert "via_pad_shorts" in src, "the gate no longer audits for shorts"
    assert "not shorts" in src, "the short audit is computed but not gated on"
    c = _e2_check()
    assert "another net" in c["assertion"]


_BOARD = '''(kicad_pcb
\t(version 20241229)
\t(generator "test")
\t(general (thickness 1.6))
\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal))
\t(net 0 "")
\t(net 1 "BTST")
\t(net 2 "GND")
\t(footprint "U"
\t\t(at 100.0 100.0 0)
\t\t(property "Reference" "U1" (at 0 0 0))
\t\t(pad "1" smd rect (at 0.0 0.0) (size 0.5 0.5)
\t\t\t(layers "F.Cu") (net 1 "BTST"))
\t\t(pad "2" smd rect (at 10.0 0.0) (size 0.5 0.5)
\t\t\t(layers "F.Cu") (net 1 "BTST"))
\t)
\t(via (at 100.0 100.0) (size 0.6) (drill 0.3)
\t\t(layers "F.Cu" "B.Cu") (net 2 "GND"))
\t(via (at 110.0 100.0) (size 0.6) (drill 0.3)
\t\t(layers "F.Cu" "B.Cu") (net 2 "GND"))
)
'''
