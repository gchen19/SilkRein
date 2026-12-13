"""SR-762 (epic SR-758): assembly-orientation silkscreen audit.

The issue's three acceptance cases:
  * an electrolytic/LED whose mark lands under a neighbour's body reports
    ``obscured``; moving it clear passes;
  * a polarized part whose footprint has no mark at all reports
    ``no_mark_in_footprint`` — a DISTINCT class, because the fix is the
    footprint rather than the placement;
  * a board of all-unpolarized passives produces an EMPTY report, not noise.

Plus the two geometry traps this lane hit: a bbox test invents silk-over-pad
findings on a clean bracket-shaped footprint, and inflating a rectangular pad
to ``max(w, h)`` on both axes does the same.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring import build_pcb
from kicad_mcp.authoring.pcb.orientation_audit import audit_orientation_marks
from kicad_mcp.authoring.pcb.orientation_silk import (
    asymmetric_points,
    has_orientation_mark,
    is_polarized,
    segment_hits_rect,
)

LED = "LED_SMD:LED_0805_2012Metric"
RES = "Resistor_SMD:R_0805_2012Metric"
CAP = "Capacitor_SMD:C_0805_2012Metric"
SOIC = "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"


def _audit(path: Path, types: dict[str, str]):
    return audit_orientation_marks(path, part_types=types).to_dict()


# --- mark detection (unit) -------------------------------------------------

def test_symmetric_silk_means_no_mark():
    """A 180°-invariant outline cannot say which way round the part goes."""
    square = [(-1, -1), (1, -1), (1, 1), (-1, 1)]
    assert not has_orientation_mark(square)
    assert asymmetric_points(square) == []


def test_asymmetric_silk_is_a_mark():
    bracket = [(-1.685, -0.96), (-1.685, 0.96), (1.0, 0.96), (1.0, -0.96)]
    assert has_orientation_mark(bracket)


def test_empty_silk_is_not_a_mark():
    assert not has_orientation_mark([])


def test_sub_legibility_asymmetry_is_not_a_mark():
    """A mark has to be READABLE, not merely measurable.

    solar_charger's ``BQ25622RYKR:WQFN-HR18`` draws two side brackets whose
    widths differ by 0.05 mm. That is a drawing artefact, not a pin-1
    indicator — nobody and no AOI camera can act on it. The symmetry threshold
    is the fab's minimum printable silk stroke for exactly this reason, so an
    asymmetry thinner than one stroke does not count.
    """
    brackets = [(-1.676, -1.422), (-1.458, -1.422), (-1.458, 1.422),
                (-1.676, 1.422), (1.408, -1.422), (1.676, -1.422),
                (1.676, 1.422), (1.408, 1.422)]
    assert not has_orientation_mark(brackets)


def test_a_real_mark_clears_the_legibility_floor():
    """The counter-case: a genuine cathode bar is whole millimetres off."""
    bar = [(-1.685, -0.96), (-1.685, 0.96), (1.0, 0.96), (1.0, -0.96)]
    assert has_orientation_mark(bar)


@pytest.mark.parametrize(("fp_id", "expect_mark"), [
    (LED, True),      # cathode bracket
    ("Diode_SMD:D_SOD-123", True),
    ("Capacitor_SMD:CP_Elec_5x5.3", True),   # electrolytic polarity marking
    (SOIC, True),     # pin-1 notch
    (RES, False),     # genuinely unpolarized
    (CAP, False),
])
def test_detector_against_stock_kicad_footprints(fp_id: str, expect_mark: bool):
    """The rule must hold on the real library, not just synthetic points."""
    from kicad_mcp import sexpr
    from kicad_mcp.authoring import library_footprint as lf
    from kicad_mcp.authoring.pcb.orientation_audit import (
        _GFX_TAGS,
        _graphic_segments,
        _layer_of,
    )

    path, _ = lf.resolve_library_footprint_path(fp_id)
    if path is None:
        pytest.skip(f"{fp_id} not in the local KiCad library")
    root = sexpr.loads(path.read_text())
    pts = [p for ch in root[1:]
           if isinstance(ch, list) and sexpr.tag_of(ch) in _GFX_TAGS
           and _layer_of(sexpr, ch) == "F.SilkS"
           for seg in _graphic_segments(sexpr, ch) for p in seg]
    assert has_orientation_mark(pts) is expect_mark


# --- polarity, from symbol/pin semantics (never the footprint name) --------

def test_cathode_pin_names_imply_polarity():
    assert is_polarized(ref="X9", pin_names={"A", "K"}, pad_count=2)
    assert is_polarized(ref="X9", pin_names={"+", "-"}, pad_count=2)


def test_collector_pin_name_is_not_a_cathode():
    """`C` is a BJT collector as often as a cathode — it must not trigger."""
    assert not is_polarized(ref="X9", part_type="resistor",
                            pin_names={"C", "E"}, pad_count=2)


def test_declared_type_beats_ref_prefix():
    assert is_polarized(ref="X1", part_type="led", pad_count=2)
    assert not is_polarized(ref="D1", part_type="resistor", pad_count=2)


def test_plain_passives_are_not_polarized():
    for ref in ("R1", "C1", "L1"):
        assert not is_polarized(ref=ref, pin_names={"1", "2"}, pad_count=2)


def test_two_pad_u_is_not_treated_as_a_keyed_ic():
    assert not is_polarized(ref="U1", pad_count=2)
    assert is_polarized(ref="U1", pad_count=8)


# --- the segment/rect primitive -------------------------------------------

def test_segment_hits_rect_basics():
    rect = (0.0, 0.0, 2.0, 2.0)
    assert segment_hits_rect(((-1, 1), (3, 1)), rect)      # straight through
    assert segment_hits_rect(((1, 1), (1.5, 1.5)), rect)   # fully inside
    assert not segment_hits_rect(((-1, 3), (3, 3)), rect)  # clean miss
    assert not segment_hits_rect(((-1, -1), (-1, 3)), rect)  # parallel, outside


def test_bracket_silk_does_not_count_as_over_its_own_pads(tmp_path: Path):
    """Regression: the bbox of a 3-sided bracket encloses both pads.

    A bounding-box test reports silk-over-pad on a stock LED whose strokes
    clear the pads by 0.26 mm. Only a stroke-level test gets this right.
    """
    spec = {
        "parts": [
            {"ref": "D1", "value": "RED", "footprint": LED,
             "at_mm": [20, 20], "type": "led"},
            {"ref": "R1", "value": "1k", "footprint": RES,
             "at_mm": [40, 20], "type": "resistor"},
        ],
        "nets": [{"name": "A", "nodes": [["D1", "1"], ["R1", "1"]]},
                 {"name": "GND", "nodes": [["D1", "2"], ["R1", "2"]]}],
        "board": {"layers": 2, "size_mm": [60, 40]},
    }
    out = tmp_path / "clean.kicad_pcb"
    build_pcb(spec, out)
    res = _audit(out, {"D1": "led", "R1": "resistor"})
    assert res["ok"] is True, res["findings"]
    assert res["checked"] == ["D1"]


# --- acceptance 1: obscured by a neighbour's body --------------------------

def _obscure_spec(d1_at: list[float]) -> dict:
    return {
        "parts": [
            {"ref": "D1", "value": "RED", "footprint": LED,
             "at_mm": d1_at, "type": "led"},
            {"ref": "U1", "value": "OPA", "footprint": SOIC,
             "at_mm": [30, 20], "type": "ic"},
            {"ref": "R1", "value": "1k", "footprint": RES,
             "at_mm": [50, 32], "type": "resistor"},
        ],
        "nets": [{"name": "VIN", "nodes": [["D1", "1"], ["U1", "1"]]},
                 {"name": "OUT", "nodes": [["D1", "2"], ["R1", "1"]]},
                 {"name": "GND", "nodes": [["U1", "4"], ["R1", "2"]]}],
        "board": {"layers": 2, "size_mm": [70, 45]},
    }


def test_mark_under_a_neighbour_body_is_reported(tmp_path: Path):
    """Issue acceptance 1a. D1's cathode bar lands on U1's pad-free centre."""
    out = tmp_path / "obscured.kicad_pcb"
    build_pcb(_obscure_spec([31.685, 20]), out)
    res = _audit(out, {"D1": "led", "U1": "ic", "R1": "resistor"})
    found = [f for f in res["findings"] if f["ref"] == "D1"]
    assert len(found) == 1
    assert found[0]["status"] == "obscured"
    assert found[0]["obscured_by"] == "U1"


def test_moving_the_part_clear_passes(tmp_path: Path):
    """Issue acceptance 1b — the same board with D1 moved away is clean."""
    out = tmp_path / "clear.kicad_pcb"
    build_pcb(_obscure_spec([31.685, 34]), out)
    res = _audit(out, {"D1": "led", "U1": "ic", "R1": "resistor"})
    assert res["ok"] is True, res["findings"]


def test_mark_across_a_pad_is_a_distinct_class(tmp_path: Path):
    """Silk over a mask opening is clipped at fab — a different failure."""
    spec = {
        "parts": [
            {"ref": "D1", "value": "RED", "footprint": LED,
             "at_mm": [20, 20], "type": "led"},
            {"ref": "R1", "value": "1k", "footprint": RES,
             "at_mm": [17.0, 20], "type": "resistor"},
        ],
        "nets": [{"name": "A", "nodes": [["D1", "1"], ["R1", "1"]]},
                 {"name": "GND", "nodes": [["D1", "2"], ["R1", "2"]]}],
        "board": {"layers": 2, "size_mm": [50, 40]},
    }
    out = tmp_path / "overpad.kicad_pcb"
    build_pcb(spec, out)
    res = _audit(out, {"D1": "led", "R1": "resistor"})
    assert res["by_status"].get("silk_over_pad") == 1


# --- acceptance 2: no mark in the footprint at all -------------------------

def test_polarized_part_with_markless_footprint(tmp_path: Path):
    """Issue acceptance 2 — distinct class; the fix is the FOOTPRINT."""
    spec = {
        "parts": [
            {"ref": "D1", "value": "RED", "footprint": "0603",
             "at_mm": [20, 20], "type": "led"},
            {"ref": "R1", "value": "1k", "footprint": "0603",
             "at_mm": [30, 20], "type": "resistor"},
        ],
        "nets": [{"name": "A", "nodes": [["D1", "1"], ["R1", "1"]]},
                 {"name": "GND", "nodes": [["D1", "2"], ["R1", "2"]]}],
        "board": {"layers": 2, "size_mm": [40, 40]},
    }
    out = tmp_path / "nomark.kicad_pcb"
    build_pcb(spec, out)
    res = _audit(out, {"D1": "led", "R1": "resistor"})
    assert res["by_status"] == {"no_mark_in_footprint": 1}
    assert res["findings"][0]["ref"] == "D1"
    assert "FOOTPRINT" in res["findings"][0]["detail"]


# --- acceptance 3: no noise on unpolarized boards --------------------------

def test_all_passive_board_reports_nothing(tmp_path: Path):
    """Issue acceptance 3 — an empty report, not noise."""
    spec = {
        "parts": [
            {"ref": "R1", "value": "1k", "footprint": RES,
             "at_mm": [15, 20], "type": "resistor"},
            {"ref": "R2", "value": "2k", "footprint": RES,
             "at_mm": [25, 20], "type": "resistor"},
            {"ref": "C1", "value": "1u", "footprint": CAP,
             "at_mm": [35, 20], "type": "capacitor"},
        ],
        "nets": [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]},
                 {"name": "B", "nodes": [["R1", "2"], ["C1", "1"]]},
                 {"name": "GND", "nodes": [["R2", "2"], ["C1", "2"]]}],
        "board": {"layers": 2, "size_mm": [50, 40]},
    }
    out = tmp_path / "passive.kicad_pcb"
    build_pcb(spec, out)
    res = _audit(out, {"R1": "resistor", "R2": "resistor", "C1": "capacitor"})
    assert res["ok"] is True
    assert res["finding_count"] == 0
    assert res["checked"] == []
    assert res["skipped_unpolarized"] == ["C1", "R1", "R2"]


# --- robustness + MCP surface ---------------------------------------------

def test_audit_never_raises_on_a_bad_file(tmp_path: Path):
    bad = tmp_path / "bad.kicad_pcb"
    bad.write_text("(kicad_pcb (this is not")
    res = audit_orientation_marks(bad).to_dict()
    assert res["ok"] is False
    assert res["findings"][0]["status"] == "unreadable"


def test_mcp_tool_reads_pin_names_from_the_spec(tmp_path: Path):
    """The tool must derive polarity from pin semantics, not the ref prefix."""
    from kicad_mcp.tools import fab

    spec = {
        "parts": [
            # No `type`, and an X-prefix ref the fallback would call passive —
            # only the A/K pin names reveal that this is polarized.
            {"ref": "X1", "value": "RED", "footprint": "0603",
             "at_mm": [20, 20]},
            {"ref": "R1", "value": "1k", "footprint": "0603",
             "at_mm": [30, 20], "type": "resistor"},
        ],
        "nets": [{"name": "A", "nodes": [["X1", "A"], ["R1", "1"]]},
                 {"name": "GND", "nodes": [["X1", "K"], ["R1", "2"]]}],
        "board": {"layers": 2, "size_mm": [40, 40]},
    }
    out = tmp_path / "pins.kicad_pcb"
    build_pcb(spec, out)
    res = fab.audit_assembly_marks(str(out), spec)
    assert res["checked"] == ["X1"]
    assert res["by_status"] == {"no_mark_in_footprint": 1}
