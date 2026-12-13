"""SR-193 — on-grid invariant over the emit-golden corpus.

Any placed anchor that drifts off the 1.27 mm connection grid rounds
differently from its companions at the downstream center-and-snap, jogging a
companion one grid off its target pin (the tlv70033 pull-up bug, fixed
narrowly by ``connector_ic_compact`` in PR SR-187). This locks the general,
lever-independent discipline corpus-wide: every committed golden must audit
clean — anchors and wire endpoints on-grid, rotations 90°-quantized, library
pin offsets on-grid — which together imply every placed pin is on-grid (see
``verification/on_grid.py`` for the soundness argument).

Static by design: the audit parses the golden TEXT, so it cannot share a bug
with the placement code it guards, and it re-fires on every golden re-record.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch_gd.verification import golden as gh
from kicad_mcp.authoring.sch_gd.verification.on_grid import (
    audit_sheet, audit_sheet_text, on_grid)

ALL_GOLDENS = sorted(p.name[:-len(".canon.sch")]
                     for p in gh.GOLDEN_DIR.glob("*.canon.sch"))


def test_corpus_is_nonempty():
    """The parametrized gate below is vacuous if the glob breaks."""
    assert len(ALL_GOLDENS) >= 17


@pytest.mark.parametrize("fx", ALL_GOLDENS)
def test_golden_pins_on_grid(fx):
    report = audit_sheet(gh.GOLDEN_DIR / f"{fx}.canon.sch")
    assert report.clean, f"{fx}: {report.summary()}"


# --- unit: the audit actually detects each violation class ------------------

_SHEET = """(kicad_sch
  (version 20250114)
  (lib_symbols
    (symbol "Device:R"
      (symbol "R_1_1"
        (pin passive line (at {pin_x} 3.81 270) (length 1.27)
          (name "~") (number "1")))))
  (symbol (lib_id "Device:R") (at {x} {y} {rot}))
  (wire (pts (xy 2.54 2.54) (xy {wx} 2.54)))
)"""


def _sheet(x="2.54", y="2.54", rot="0", wx="5.08", pin_x="0"):
    return _SHEET.format(x=x, y=y, rot=rot, wx=wx, pin_x=pin_x)


def test_on_grid_predicate():
    assert on_grid(2.54) and on_grid(-3.81) and on_grid(0.0)
    assert not on_grid(2.5) and not on_grid(1.0)


def test_clean_sheet_audits_clean():
    assert audit_sheet_text(_sheet()).clean


def test_flags_off_grid_anchor():
    report = audit_sheet_text(_sheet(x="2.5"))
    assert report.anchors == [("Device:R", 2.5, 2.54)]


def test_flags_non_quadrant_rotation():
    report = audit_sheet_text(_sheet(rot="45"))
    assert report.rotations == [("Device:R", 45.0)]


def test_flags_off_grid_wire_endpoint():
    report = audit_sheet_text(_sheet(wx="5.0"))
    assert report.wire_points == [(5.0, 2.54)]


def test_flags_off_grid_lib_pin():
    report = audit_sheet_text(_sheet(pin_x="0.635"))
    assert report.lib_pins == [("Device:R", "1", 0.635, 3.81)]
