"""SR-2085 — every catalog-emitted footprint carries the placer's envelope as its
``*.CrtYd``, so KiCad's ``courtyards_overlap`` sees what the placer sized the
part by.

The catalog emitter wrote pads, Reference and Value and nothing else — for the
static families (``"0603"``, ``"SOIC-8"``) and for every ingested footprint.
KiCad compares two courtyards only when BOTH footprints draw one, so on those
boards the check could not fire: of four hand-built overlaps (SR-2080) it
reported none. ``check_placement`` did, from a rebuilt pads + 0.25 mm box — the
gap was in what KiCad, and anyone opening the board in KiCad, could see.

The emitted rectangle is :func:`footprint_geom.emitted_courtyard_local`:
pads ∪ drawn body / courtyard, + ``COURTYARD_CLEARANCE_MM``, footprint-local at
0°. KiCad applies the footprint's own ``(at … rot)``.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest

from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_emit import build_pcb
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from kicad_mcp.footprints.parse import parse_kicad_mod
from tests import _vendor_cad
from tests._pads_only_footprint import pads_only_library_0603
from tests.conftest import seeded_footprints

_REPO = Path(__file__).resolve().parents[2]
_TE_MOD = (_REPO / "solar_charger" / "2328702_6" / "KiCADv6" / "footprints.pretty"
           / "CONN6_2328702-6_TEC.kicad_mod")
_RWL_MOD = (Path(__file__).parent / "datasets" / "phase17_tps61235" / "footprints.pretty"
            / "RWL0009A.kicad_mod")
_TE, _RWL = "t2085:te", "t2085:rwl"
_VENDOR = {_TE: _TE_MOD, _RWL: _RWL_MOD}
_LIB = "Capacitor_SMD:C_0603_1608Metric"

_RECT = re.compile(
    r'\(fp_rect\s+\(start (\S+) (\S+)\)\s+\(end (\S+) (\S+)\)\s+'
    r'\(stroke \(width 0\.05\) \(type solid\)\)\s+\(fill no\)\s+\(layer "([FB])\.CrtYd"\)')


@pytest.fixture(scope="module", autouse=True)
def _ingested():
    """TE 2328702-6 (draws F.Fab + F.CrtYd) and TI RWL0009A (F.Fab only),
    ingested the way a fetched footprint is: a pad-list catalog entry."""
    with seeded_footprints(_TE, _RWL):
        for key, path in ((_TE, _TE_MOD), (_RWL, _RWL_MOD)):
            if path.exists():
                pcb_writer.FOOTPRINT_CATALOG[key] = footprint_to_catalog_entry(
                    parse_kicad_mod(path))[0]
        yield


def _spec(parts, size=(40, 45)) -> dict:
    """``parts``: ``[(ref, footprint, x, y[, rot[, layer]])]``, every pad on a
    net of its own — nothing here is a short or an unconnected pad."""
    _vendor_cad.require(*(_VENDOR[p[1]] for p in parts if p[1] in _VENDOR))
    rows, nets = [], []
    for ref, fp, x, y, *rest in parts:
        row = {"ref": ref, "value": "x", "footprint": fp, "pcb_at_mm": [x, y]}
        if rest:
            row["rotation_deg"] = rest[0]
        if len(rest) > 1:
            row["layer"] = rest[1]
        rows.append(row)
    spec = {"board": {"layers": 2, "size_mm": list(size)}, "parts": rows, "nets": []}
    try:
        circuit = parse_spec(spec)
    except Exception as e:                    # KiCad footprint libraries not installed
        pytest.skip(f"library footprints not resolvable here: {e}")
    for part in circuit.parts:
        pads = sorted({p[0] for p in pcb_writer.FOOTPRINT_CATALOG[part.footprint]["pads"]})
        nets.extend({"name": f"{part.ref}_{pad}", "nodes": [[part.ref, pad]]} for pad in pads)
    spec["nets"] = nets
    return spec


def _build(tmp_path, parts, **kw) -> Path:
    pcb = tmp_path / "b.kicad_pcb"
    build_pcb(_spec(parts, **kw), pcb, place_board=False)
    return pcb


def _drc(pcb: Path) -> Counter:
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH")
    out = pcb.with_suffix(".drc.json")
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(out), str(pcb)], capture_output=True, check=False)
    return Counter(v["type"] for v in json.loads(out.read_text()).get("violations", [])
                   if v["severity"] == "error")


def _rects(pcb: Path) -> list:
    return [(tuple(float(v) for v in m.groups()[:4]), m.group(5))
            for m in _RECT.finditer(pcb.read_text())]


# --- what is written ----------------------------------------------------------

@pytest.mark.parametrize("footprint", ["0402", "0603", "1206", "SOT-23-5", "SOT-223", "SOIC-8",
                                       "QFN-32", "TO-220", _TE, _RWL])
def test_the_emitted_courtyard_is_the_placers_envelope(tmp_path, footprint):
    pcb = _build(tmp_path, [("U1", footprint, 20, 20)])
    part = parse_spec(_spec([("U1", footprint, 20, 20)])).parts[0]
    (rect, side), = _rects(pcb)
    assert side == "F"
    assert rect == pytest.approx(geom.courtyard_offset_rect(part, rot_deg=0.0), abs=1e-4)
    assert rect == pytest.approx(geom.emitted_courtyard_local(part), abs=1e-4)
    assert geom.emits_courtyard(part)


def test_the_courtyard_is_footprint_local_at_any_rotation(tmp_path):
    """KiCad turns the rectangle with the footprint: the emitter must not."""
    flat = _rects(_build(tmp_path, [("U1", _RWL, 20, 20)]))
    (tmp_path / "r").mkdir()
    turned = _rects(_build(tmp_path / "r", [("U1", _RWL, 20, 20, 90)]))
    assert flat == turned
    part = parse_spec(_spec([("U1", _RWL, 20, 20, 90)])).parts[0]
    # ...and the predictor turns it the way KiCad will
    assert geom.library_courtyard_rects(part, 90.0) == [
        pytest.approx(geom.courtyard_offset_rect(part, rot_deg=90.0))]


def test_an_ingested_courtyard_covers_the_body_it_draws(tmp_path):
    """RWL0009A has no land on its top side: pads stop at y = -0.99, the body
    at -1.25. The courtyard is the body + clearance there, not the pads."""
    (rect, _side), = _rects(_build(tmp_path, [("U1", _RWL, 20, 20)]))
    assert rect[1] == pytest.approx(-1.25 - geom.COURTYARD_CLEARANCE_MM)


def test_a_back_side_part_draws_on_b_crtyd(tmp_path):
    (_rect, side), = _rects(_build(tmp_path, [("C1", "0603", 20, 20, 0, "B.Cu")]))
    assert side == "B"


def test_a_library_pass_through_keeps_its_own_graphics(tmp_path):
    """Not the catalog emitter's footprint: nothing is added to it."""
    pcb = _build(tmp_path, [("C1", _LIB, 20, 20)])
    assert _rects(pcb) == []
    assert '(layer "F.CrtYd")' in pcb.read_text()         # the library's own outline
    with pads_only_library_0603(tmp_path) as key:
        (tmp_path / "n").mkdir()
        bare = _build(tmp_path / "n", [("C1", key, 20, 20)])
        assert '.CrtYd")' not in bare.read_text().split("(footprint", 1)[1]
        part = parse_spec(_spec([("C1", key, 20, 20)])).parts[0]
        assert not geom.emits_courtyard(part)


# --- KiCad sees the overlap: the four SR-2080 cases and their controls ----------

_TE_BODY_H = 3.8354               # F.Fab body, y
_TE_CRTYD_H = 4.706188            # drawn F.CrtYd, y
_HAND = {
    # a chip in the middle of the connector's body; its pads clear every land
    "0603_in_te_body": [("J1", _TE, 20, 20), ("C1", "0603", 20, 20.6)],
    "two_te_bodies_overlap_0.3": [("J1", _TE, 20, 20),
                                  ("J2", _TE, 20, 20 + _TE_BODY_H - 0.3)],
    "two_te_courtyards_overlap_0.22": [("J1", _TE, 20, 20),
                                       ("J2", _TE, 20, 20 + _TE_CRTYD_H - 0.22)],
    # the chip's pads end 0.1 mm inside RWL0009A's body, 0.16 mm off its lands
    # (the nominal 2.5 mm body of the #445 footprint; was 20 - 1.7 on UL's 2.6)
    "0603_pad_0.1_into_rwl_body": [("U1", _RWL, 20, 20), ("C1", "0603", 20, 20 - 1.65)],
}
_CONTROL = {
    "te_control": [("J1", _TE, 20, 20), ("J2", _TE, 20, 32)],
    "rwl_control": [("U1", _RWL, 20, 20), ("C1", "0603", 20, 12)],
}


@pytest.mark.parametrize("case", sorted(_HAND))
def test_kicad_reports_each_2080_overlap(tmp_path, case):
    errors = _drc(_build(tmp_path, _HAND[case]))
    assert errors == {"courtyards_overlap": 1}, errors


@pytest.mark.parametrize("case", sorted(_CONTROL))
def test_kicad_is_clean_on_the_2080_controls(tmp_path, case):
    assert _drc(_build(tmp_path, _CONTROL[case])) == {}


@pytest.mark.parametrize("gap, overlap", [(-0.2, True), (-0.02, True), (0.0, False),
                                          (0.01, False)])
def test_kicad_agrees_with_the_envelope_at_its_edge(tmp_path, gap, overlap):
    """Two 0603s side by side, ``gap`` mm between their envelopes. Boxes that
    touch stay legal (``COURTYARD_BOX_NOTE``); an overlap is KiCad's error."""
    part = parse_spec(_spec([("C1", "0603", 0, 0)])).parts[0]
    x0, _y0, x1, _y1 = geom.courtyard_offset_rect(part, rot_deg=0.0)
    pcb = _build(tmp_path, [("C1", "0603", 15, 20), ("C2", "0603", 15 + (x1 - x0) + gap, 20)])
    assert (_drc(pcb) == {"courtyards_overlap": 1}) is overlap
    assert (_drc(pcb) == {}) is not overlap


def test_kicad_compares_a_catalog_part_with_a_library_part(tmp_path):
    """The common pair — the trial patch in SR-2085 left it invisible, because
    only the ingested side drew a courtyard."""
    assert _drc(_build(tmp_path, [("C1", "0603", 20, 20), ("C2", _LIB, 20, 21.3)])) == {
        "courtyards_overlap": 1}


# --- reading the board back ---------------------------------------------------

def test_the_reader_knows_the_envelope_from_a_drawn_courtyard(tmp_path):
    """``check_placement`` grows a library footprint's drawn courtyard by the
    placer's clearance to get the spacing box. The emitted rectangle already
    IS that box, and must not be grown a second time."""
    from kicad_mcp.authoring.pcb.placement_board import read_placed_board
    from kicad_mcp.authoring.pcb.placement_check import check_placement

    part = parse_spec(_spec([("C1", "0603", 0, 0)])).parts[0]
    env = geom.courtyard_offset_rect(part, rot_deg=0.0)
    probe = read_placed_board(_build(tmp_path, [("C1", "0603", 20, 20), ("C2", _LIB, 30, 20)]))
    assert probe.parts["C1"].courtyard_source == "envelope"
    assert probe.parts["C1"].courtyard_local == pytest.approx(env, abs=1e-4)
    assert probe.parts["C2"].courtyard_source == "file"
    ox, oy = probe.outline[0], probe.outline[1]
    # 0.1 mm of board between the envelope and the left edge: inside.
    (tmp_path / "in").mkdir()
    inside = _build(tmp_path / "in", [("C1", "0603", ox - env[0] + 0.1, oy + 20)])
    assert check_placement(inside, run_drc=False)["outside_outline"] == []
    # 0.1 mm past it: over the edge, by the envelope itself and nothing more.
    (tmp_path / "out").mkdir()
    over = _build(tmp_path / "out", [("C1", "0603", ox - env[0] - 0.1, oy + 20)])
    row, = check_placement(over, run_drc=False)["outside_outline"]
    assert row["finding"] == "courtyard_over_edge"
    assert row["sides"] == {"left": pytest.approx(0.1, abs=1e-3)}
