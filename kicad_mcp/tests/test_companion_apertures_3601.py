"""SR-3601 — ``placement_suite.extract_poses`` measures a multi-aperture companion
pad at every one of its apertures.

The companion side went through ``footprint_geom.pad_rect_world`` with the ONE
world position ``_parse_pads`` keeps for a pad number and the catalog size of
its SMALLEST aperture (``lead_apertures``), so a pad number with several
apertures was boxed as one aperture's size at another's place. Measured on
``main`` before the fix (worst ``|nearest_gap - file gap|``, front / back, mm):
TTT167 pad 4 5.90 / 5.90, PEC12R-N SH 4.64 / 5.12, USB4085 3.53 / 2.68,
SOT-223 tab 0.84 / 0.84 — after it, 0.00 everywhere. SR-2826 had fixed the IC
pin's side only.

The oracle is the board file itself: the gap between the two pads' boxes as
``iter_file_pad_rects`` reads them, nearest of the companion's pads to IC pin 1.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from silkroute.core.pad_rect import iter_file_pad_rects

from kicad_mcp import sexpr
from kicad_mcp.authoring.library_footprint import resolve_library_footprint_path
from kicad_mcp.authoring.pcb.footprint_geom import rect_gap
from kicad_mcp.authoring.pcb_writer import build_pcb
from kicad_mcp.authoring.recipes import placement_suite as ps

ROTATIONS = (0, 90, 180, 270, 30)

# (footprint, its multi-aperture pad number). "SOT-223" is the static catalog
# land (no KiCad library needed); the others are stock footprints.
CASES = [
    ("SOT-223", "2"),
    ("Package_TO_SOT_SMD:SOT-223-3_TabPin2", "2"),
    ("Connector_USB:USB_C_Receptacle_GCT_USB4085", None),
    ("RF_Mini-Circuits:Mini-Circuits_TTT167_LandPatternPL-079", "4"),
    ("Rotary_Encoder:RotaryEncoder_Bourns_Horizontal_PEC12R-2x17F-Nxxxx", "SH"),
]


def _ref_of(fp) -> str:
    return next(str(pr[2]) for pr in sexpr.find_all(fp, "property")
                if len(pr) >= 3 and str(pr[1]) == "Reference")


def _file_boxes(pcb) -> dict[str, list[tuple[str, tuple]]]:
    """ref -> [(pad number, the file's box of that pad)] for every numbered pad."""
    out: dict[str, list[tuple[str, tuple]]] = {}
    for fp, pad, rect in iter_file_pad_rects(sexpr.load(pcb)):
        if str(pad[1]):
            out.setdefault(_ref_of(fp), []).append((str(pad[1]), rect.aabb()))
    return out


def _board(tmp_path, fp_id: str, side: str):
    parts = []
    for i, rot in enumerate(ROTATIONS):
        parts.append({"ref": f"U{i + 1}", "value": "X", "footprint": "SOIC-8",
                      "layer": "F.Cu", "at_mm": [100 + i * 60, 100], "rotation_deg": 0})
        parts.append({"ref": f"C{i + 1}", "value": "X", "footprint": fp_id,
                      "layer": "B.Cu" if side == "back" else "F.Cu",
                      "at_mm": [90 + i * 60, 97], "rotation_deg": rot})
    spec = {"parts": parts, "nets": []}
    pcb = tmp_path / f"gap_{side}.kicad_pcb"
    build_pcb(spec, pcb, place_board=False, center_on_page=False)
    return pcb, spec


@pytest.mark.parametrize("side", ["front", "back"])
@pytest.mark.parametrize(("fp_id", "multi"), CASES, ids=[c[0] for c in CASES])
def test_nearest_gap_is_the_file_gap_for_a_multi_aperture_companion(
        tmp_path, fp_id, multi, side):
    if ":" in fp_id and resolve_library_footprint_path(fp_id)[0] is None:
        pytest.skip(f"KiCad stock library has no {fp_id} on this box")
    pcb, spec = _board(tmp_path, fp_id, side)
    boxes = _file_boxes(pcb)
    numbers = [n for n, _ in boxes["C1"]]
    # the fixture is what it claims: some pad number has several apertures
    assert any(numbers.count(n) > 1 for n in set(numbers)), numbers
    if multi is not None:
        assert numbers.count(multi) > 1, numbers
    errs = {}
    for i, rot in enumerate(ROTATIONS):
        ic, comp = f"U{i + 1}", f"C{i + 1}"
        bound = SimpleNamespace(ic_ref=ic, companions=[SimpleNamespace(
            ref=comp, net_role="VIN", role="input", ic_pin="1", order=0)])
        pose = ps.extract_poses(pcb, bound, spec).poses[comp]
        (pin,) = [b for n, b in boxes[ic] if n == "1"]
        want = min(rect_gap(b, pin) for _, b in boxes[comp])
        errs[rot] = abs(pose.nearest_gap - want)
    assert max(errs.values()) < 1e-6, errs


def test_every_aperture_of_a_companion_pad_counts(tmp_path):
    """Per pad number: the gap of the multi-aperture number is the nearest of
    ITS apertures — not the smallest aperture's size at the last one's place."""
    pcb, spec = _board(tmp_path, "SOT-223", "front")
    boxes = _file_boxes(pcb)
    bound = SimpleNamespace(ic_ref="U1", companions=[SimpleNamespace(
        ref="C1", net_role="VIN", role="input", ic_pin="2", order=0)])
    spec["nets"] = [{"name": "VIN", "nodes": [["U1", "2"], ["C1", "2"]]}]
    pose = ps.extract_poses(pcb, bound, spec).poses["C1"]
    (pin,) = [b for n, b in boxes["U1"] if n == "2"]
    tab_and_lead = [b for n, b in boxes["C1"] if n == "2"]
    assert len(tab_and_lead) == 2
    assert pose.active_pad == "2"
    assert pose.active_gap == pytest.approx(min(rect_gap(b, pin) for b in tab_and_lead),
                                            abs=1e-9)
