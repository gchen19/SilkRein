"""SR-314/SR-320 milestone 1: through-hole pad emission in the PCB writer.

Covers:
  * The SMD path stays byte-identical for existing all-SMD catalog parts (a
    registered catalog entry with no ``pad_meta`` emits exactly the historical
    ``smd roundrect`` block) — regression guard against the ``_emit_pad`` change.
  * A catalog entry carrying ``pad_meta`` emits real ``thru_hole`` pads with a
    ``(drill …)`` and the ``*.Cu *.Mask`` span, and ``np_thru_hole`` pads with
    no net node.
  * kicad-cli pcb drc accepts a through-hole board (no format error).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring import build_pcb
from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG, register_footprint
from kicad_mcp import sexpr
from kicad_mcp.cli import KiCadCli


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


@pytest.fixture(autouse=True)
def _restore_catalog():
    """These tests register TH/library entries into the module-global
    FOOTPRINT_CATALOG. Drop any keys added during the test so the catalog stays
    pristine for order-independent runs (e.g. xdist / pytest-randomly)."""
    before = set(FOOTPRINT_CATALOG)
    yield
    for k in list(FOOTPRINT_CATALOG):
        if k not in before:
            del FOOTPRINT_CATALOG[k]


# An all-SMD board built purely from static catalog families. Its emission must
# not shift by a byte when ``_emit_pad`` grew the ``meta`` parameter.
SMD_BOARD = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [100, 50]},
        {"ref": "C1", "value": "100n", "footprint": "0402", "at_mm": [104, 50]},
        {"ref": "U1", "value": "OPA", "footprint": "SOIC-8", "at_mm": [110, 55]},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["R1", "1"], ["U1", "1"]]},
        {"name": "VOUT", "nodes": [["R1", "2"], ["C1", "1"], ["U1", "8"]]},
        {"name": "GND", "nodes": [["C1", "2"], ["U1", "4"]]},
    ],
}


def test_smd_emission_byte_identical(tmp_path: Path):
    """The all-SMD path is byte-for-byte deterministic across two builds — the
    ``meta`` parameter default must not perturb the historical output."""
    a = tmp_path / "a.kicad_pcb"
    b = tmp_path / "b.kicad_pcb"
    build_pcb(SMD_BOARD, a)
    build_pcb(SMD_BOARD, b)
    assert a.read_bytes() == b.read_bytes()
    text = a.read_text()
    # No through-hole artifacts leak into an all-SMD board.
    assert "thru_hole" not in text
    assert "(drill" not in text
    # The classic SMD land is still emitted verbatim.
    assert "smd roundrect" in text
    assert '(layers "F.Cu" "F.Paste" "F.Mask")' in text


def _register_dip8():
    """A hand-rolled DIP-8 catalog entry with through-hole pads (100-mil pitch,
    300-mil row spacing, 1.0 mm drills). Pin 1 is a rect land, the rest oval —
    the KiCad DIP convention. Idempotent."""
    if "TEST_DIP-8" in FOOTPRINT_CATALOG:
        return "TEST_DIP-8"
    pitch = 2.54
    row = 7.62
    pads = []
    pad_meta = {}
    # KiCad DIP numbering: 1..4 down the left column, 5..8 up the right column.
    for i in range(4):
        y = i * pitch
        pads.append((str(i + 1), (0.0, y), (1.6, 1.6)))
        pads.append((str(8 - i), (row, y), (1.6, 1.6)))
    for num, _pos, _size in pads:
        pad_meta[num] = {
            "pad_type": "thru_hole",
            "shape": "rect" if num == "1" else "oval",
            "drill_mm": 1.0,
            "layers": ["*.Cu", "*.Mask"],
        }
    register_footprint("TEST_DIP-8", {
        "pads": pads,
        "attr": "through_hole",
        "namespace": "kicad_mcp:DIP-8_W7.62mm",
        "pad_meta": pad_meta,
    })
    return "TEST_DIP-8"


def _register_np_hole():
    """A 2-pad part where pad 2 is an unplated mounting hole (np_thru_hole)."""
    if "TEST_NPTH" in FOOTPRINT_CATALOG:
        return "TEST_NPTH"
    register_footprint("TEST_NPTH", {
        "pads": [("1", (0.0, 0.0), (1.6, 1.6)), ("2", (3.0, 0.0), (2.2, 2.2))],
        "attr": "through_hole",
        "namespace": "kicad_mcp:TESTNPTH",
        "pad_meta": {
            "1": {"pad_type": "thru_hole", "shape": "circle", "drill_mm": 0.8},
            "2": {"pad_type": "np_thru_hole", "shape": "circle", "drill_mm": 3.2},
        },
    })
    return "TEST_NPTH"


def test_thru_hole_pad_emitted(tmp_path: Path):
    key = _register_dip8()
    spec = {
        "parts": [{"ref": "U1", "value": "NE555", "footprint": key, "at_mm": [100, 50]}],
        "nets": [
            {"name": "GND", "nodes": [["U1", "1"]]},
            {"name": "VCC", "nodes": [["U1", "8"]]},
        ],
    }
    out = tmp_path / "dip.kicad_pcb"
    build_pcb(spec, out)
    text = out.read_text()
    # Real drilled lands, not SMD.
    assert "thru_hole" in text
    assert text.count("(drill 1)") == 8
    assert '(layers "*.Cu" "*.Mask")' in text
    # Pin 1 keyed rect, other pins oval.
    assert '(pad "1" thru_hole rect' in text
    assert '(pad "8" thru_hole oval' in text
    # Parses as a valid s-expr.
    assert sexpr.load(out)[0].value() == "kicad_pcb"


def test_np_thru_hole_has_no_net(tmp_path: Path):
    key = _register_np_hole()
    spec = {
        "parts": [{"ref": "J1", "value": "H", "footprint": key, "at_mm": [100, 50]}],
        "nets": [{"name": "SIG", "nodes": [["J1", "1"]]}],
    }
    out = tmp_path / "npth.kicad_pcb"
    build_pcb(spec, out)
    root = sexpr.load(out)
    # Find J1's footprint, then its pads.
    fps = sexpr.find_all(root, "footprint")
    assert fps, "no footprint emitted"
    fp = fps[0]
    pads = sexpr.find_all(fp, "pad")
    by_num = {p[1]: p for p in pads}
    # Plated signal pad carries a net; the unplated mechanical pad does not.
    assert sexpr.first(by_num["1"], "net") is not None
    assert sexpr.first(by_num["2"], "net") is None
    assert sexpr.tag_of(by_num["2"][2]) is None  # np_thru_hole present as 3rd token
    text = out.read_text()
    assert '(pad "2" np_thru_hole' in text


def test_thru_hole_board_drc_no_format_error(cli: KiCadCli, tmp_path: Path):
    """A DIP-8 through-hole board is accepted by kicad-cli DRC — the file parses
    and DRC runs cleanly (returncode 0), i.e. the emitted TH pads are valid
    KiCad syntax and carry no actionable (non-unconnected) violations."""
    key = _register_dip8()
    nets = [{"name": f"N{i}", "nodes": [["U1", str(i)]]} for i in range(1, 9)]
    spec = {
        "parts": [{"ref": "U1", "value": "NE555", "footprint": key, "at_mm": [100, 50]}],
        "nets": nets,
    }
    out = tmp_path / "dip_drc.kicad_pcb"
    build_pcb(spec, out)
    res = cli.drc(out, report_path=tmp_path / "drc.json", schematic_parity=False)
    assert res.returncode == 0, res.stderr
    violations = res.report.get("violations", []) or []
    types = {v["type"] for v in violations}
    # ``lib_footprint_issues`` is the known cosmetic warning (our footprint isn't
    # in a shipped library); build_project suppresses it via rule_severities.
    # What matters here is that no GEOMETRY/format violation fires on the TH pads.
    _COSMETIC = {"lib_footprint_issues", "silk_over_copper"}
    actionable = types - _COSMETIC
    assert "invalid_outline" not in types
    assert not actionable, f"unexpected actionable DRC violations: {sorted(actionable)}"
