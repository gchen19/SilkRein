"""SR-2032 — the placer's pad-collision labels judge the pads KiCad sees.

1. ``pads_short`` by interpenetration compared the pads' BOUNDING RECTANGLES,
   so a round through-hole land whose square met a chip pad's corner was
   "shorted pads" on a board KiCad DRC passes. It now uses the
   :mod:`pad_clash` shapes the SR-2009 touching test already used.
2. :func:`pad_clash.pad_gap` returned ``-(ra + rb)`` for two pads whose cores
   overlap, whatever the depth — so two square-cornered (radius 0) pads stacked
   on each other were TOUCHING, not sharing copper.
3. The courtyard comparison called an overlap at 0.001 mm; KiCad reports one at
   0.01 mm (measured below, and pinned against ``kicad-cli pcb drc``).
"""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from kicad_mcp.authoring.pcb import pad_clash
from kicad_mcp.authoring.pcb.board_emit import build_pcb
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from tests._pads_only_footprint import PADS_ONLY_0603_KEY, pads_only_library_0603

# SR-2085: the catalog ``"0603"`` carries a courtyard now, and two of them this
# close are a ``courtyards_overlap`` before any pad is compared. The pad verdicts
# are held on a library pass-through with the same lands — pads (±0.825, 0)
# 0.9 x 1.0 mm, roundrect 0.25 — and no courtyard.
_PAD_ONLY = PADS_ONLY_0603_KEY
_LIB = "Capacitor_SMD:C_0603_1608Metric"          # F.CrtYd (-1.48, -0.73)-(1.48, 0.73)
_HDR = "Connector_PinHeader_2.54mm:PinHeader_1x06_P2.54mm_Vertical"

_APART_NETS = [{"name": n, "nodes": [[r, p]]}
               for n, r, p in (("A", "C1", "1"), ("B", "C1", "2"), ("C", "C2", "1"),
                               ("D", "C2", "2"))]


@pytest.fixture(scope="module", autouse=True)
def _pads_only_footprint(tmp_path_factory):
    with pads_only_library_0603(tmp_path_factory.mktemp("pads_only_2032s")):
        yield


def _spec(poses, nets, footprint, size=(30, 30)) -> dict:
    fp = footprint if isinstance(footprint, dict) else dict.fromkeys(poses, footprint)
    spec = {"board": {"layers": 2, "size_mm": list(size)},
            "parts": [{"ref": r, "value": "100n", "footprint": fp[r]} for r in poses],
            "nets": nets}
    try:
        parse_spec(spec)
    except Exception as e:                    # KiCad footprint libraries not installed
        pytest.skip(f"library footprints not resolvable here: {e}")
    return spec


def _placed(tmp_path, poses, nets, footprint) -> dict:
    pcb = tmp_path / "b.kicad_pcb"
    pcb.with_suffix(".constraints.json").write_text(json.dumps({"version": 1, "fixed": [
        {"ref": r, "x_mm": x, "y_mm": y, "lock": True} for r, (x, y) in poses.items()]}))
    return build_pcb(_spec(poses, nets, footprint), pcb, place_board=True)


def _notes(placement) -> dict:
    return {"/".join(v["refs"]): v.get("kicad")
            for v in placement["board_score"]["violations"]["constraint_violations"]
            if "overlap" in v["kind"]}


def _drc_errors(tmp_path) -> set:
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH")
    out = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(out), str(tmp_path / "b.kicad_pcb")],
                   capture_output=True, check=False)
    return {v["type"] for v in json.loads(out.read_text()).get("violations", [])
            if v["severity"] == "error"}


# ── 2. the signed gap ────────────────────────────────────────────────────────

def test_square_cornered_pads_stacked_share_copper_not_just_touch():
    rect = ((0.0, 0.0, 1.7, 1.7), 0.0)                  # a pin-1 land: radius 0
    assert pad_clash.pad_gap(rect, ((0.5, 0.2, 2.2, 1.9), 0.0)) == pytest.approx(-1.2)
    assert pad_clash.pad_contact(rect, ((0.5, 0.2, 2.2, 1.9), 0.0)) \
        == pad_clash.INTERPENETRATING
    assert pad_clash.pad_contact(rect, rect) == pad_clash.INTERPENETRATING
    # butted and apart are unchanged
    assert pad_clash.pad_contact(rect, ((1.7, 0.0, 3.4, 1.7), 0.0)) == pad_clash.TOUCHING
    assert pad_clash.pad_contact(rect, ((1.8, 0.0, 3.5, 1.7), 0.0)) == pad_clash.APART


def test_the_gap_is_the_shallower_overlap_less_both_radii():
    a = ((0.0, 0.0, 1.0, 1.0), 0.1)
    b = ((0.8, 0.5, 1.8, 1.5), 0.2)                     # cores overlap 0.2 in x, 0.5 in y
    assert pad_clash.pad_gap(a, b) == pytest.approx(-0.2 - 0.3)
    assert pad_clash.pad_gap(a, b) == pytest.approx(pad_clash.pad_gap(b, a))


# ── 1. the interpenetration short judges the rounded pad ────────────────────

# J1 pad 2 is a 1.7 mm round land at (10, 12.54): its square is
# (9.15, 11.69)-(10.85, 13.39). C1 at (12.075, 13.84) puts its pad 1 —
# 0.9 x 1.0 roundrect, square (10.8, 13.34)-(11.7, 14.34) — 0.05 mm into that
# square's corner. The copper is 0.37 mm apart.
_HDR_CORNER = {"J1": (10.0, 10.0), "C1": (12.075, 13.84)}
_HDR_NETS = [{"name": "A", "nodes": [["J1", "2"]]}, {"name": "B", "nodes": [["C1", "1"]]},
             {"name": "C", "nodes": [["C1", "2"]]}]


def test_a_round_land_whose_square_meets_a_chip_pad_is_not_a_short(tmp_path):
    p = _placed(tmp_path, _HDR_CORNER, _HDR_NETS,
                {"J1": _HDR, "C1": _PAD_ONLY})["placement"]
    assert p["locked_collisions"] == []
    assert p["legal"] is True
    assert _notes(p) == {"C1/J1": "spacing_only"} or _notes(p) == {"J1/C1": "spacing_only"}


def test_kicad_passes_the_round_land_beside_the_chip_pad(tmp_path):
    _placed(tmp_path, _HDR_CORNER, _HDR_NETS, {"J1": _HDR, "C1": _PAD_ONLY})
    assert _drc_errors(tmp_path) == set()


def test_rounded_chip_pads_whose_squares_overlap_are_not_a_short(tmp_path):
    """Two pad-only 0603s, C2 pad 1's square 0.05 x 0.05 mm into C1 pad 2's
    corner: the rounded copper is 0.12 mm apart (KiCad calls that a
    ``clearance`` error under its 0.2 mm rule, not a short — SR-2031's case)."""
    poses = {"C1": (10.0, 10.0), "C2": (12.5, 10.95)}
    p = _placed(tmp_path, poses, _APART_NETS, _PAD_ONLY)["placement"]
    assert [h["kind"] for h in p["locked_collisions"]] != ["pads_short"]
    assert "shorting_items" not in _drc_errors(tmp_path)


def test_a_real_overlap_of_rounded_pads_is_still_a_short(tmp_path):
    poses = {"C1": (10.0, 10.0), "C2": (11.65, 10.8)}  # C2.1 0.2 mm onto C1.2
    p = _placed(tmp_path, poses, _APART_NETS, _PAD_ONLY)["placement"]
    assert p["locked_collisions"] == [
        {"refs": ["C1", "C2"], "kind": "pads_short", "pads": [["2", "1"]]}]
    assert "shorting_items" in _drc_errors(tmp_path)


# ── 3. KiCad's courtyard threshold ───────────────────────────────────────────

@pytest.mark.parametrize("overlap, kicad", [(0.005, False), (0.0099, False), (0.01, True),
                                            (0.05, True)])
def test_courtyards_overlap_at_kicads_threshold(tmp_path, overlap, kicad):
    """Two library 0603s one courtyard height apart, less ``overlap``. Pads
    0.5 mm apart: only the courtyards can collide."""
    poses = {"C1": (10.0, 10.0), "C2": (10.0, round(10.0 + 1.46 - overlap, 6))}
    p = _placed(tmp_path, poses, _APART_NETS, _LIB)["placement"]
    kinds = [h["kind"] for h in p["locked_collisions"]]
    assert kinds == (["courtyards_overlap"] if kicad else [])


@pytest.mark.parametrize("overlap, kicad", [(0.0099, False), (0.01, True)])
def test_kicad_courtyard_threshold_is_what_the_label_uses(tmp_path, overlap, kicad):
    poses = {"C1": (10.0, 10.0), "C2": (10.0, round(10.0 + 1.46 - overlap, 6))}
    _placed(tmp_path, poses, _APART_NETS, _LIB)
    assert ("courtyards_overlap" in _drc_errors(tmp_path)) is kicad


# ── 3b. a library pad is judged by its own shape ─────────────────────────────

_SW = "Button_Switch_SMD:SW_SPST_TL3342"      # four `smd rect` lands
_D = "Diode_SMD:D_SMA"                         # `roundrect` (roundrect_rratio 0.138889)


def _shapes(footprints) -> dict:
    spec = _spec(dict.fromkeys(footprints, (10.0, 10.0)), [], dict(footprints))
    for part in spec["parts"]:
        part["pcb_at_mm"] = [10.0, 10.0]
    return {p.ref: {n: r for n, _core, r in pad_clash.pad_shapes_world(p)}
            for p in parse_spec(spec).parts}


def test_a_library_rect_pad_has_square_corners():
    """The census's tactile switch: assumed a 0.25 roundrect, it left board at
    the corners that the switch's square lands do not (×0.5 census: 10 of 5 657
    nearby pad pairs judged APART that the written copper makes touch)."""
    got = _shapes({"SW1": _SW, "D1": _D, "C1": _PAD_ONLY})
    assert set(got["SW1"].values()) == {0.0}
    w, h = 2.5, 1.8                                    # D_SMA lands
    assert list(got["D1"].values()) == pytest.approx([0.1388888889 * min(w, h)] * 2)
    # a catalog family is emitted as roundrect 0.25 and judged so
    assert list(got["C1"].values()) == pytest.approx([0.225, 0.225])


def test_the_catalog_records_the_library_pad_shape():
    from kicad_mcp.authoring.pcb.footprint_registry import catalog_entry
    spec = _spec({"SW1": (10.0, 10.0)}, [], _SW)
    entry = catalog_entry(parse_spec(spec).parts[0])
    assert {tuple(v) for v in entry["pad_shapes"].values()} == {("rect", None)}


# ── 1b. butted pads of two nets are a short ahead of the courtyards ─────────

def test_library_pads_of_two_nets_butted_are_a_short_not_a_courtyard_overlap(tmp_path):
    """Library 0603 lands are 0.95 mm tall: two of them 0.95 mm apart in y butt
    edge to edge. KiCad reports ``shorting_items`` (and ``courtyards_overlap``);
    the touching test used to run only after the courtyards, so the label was
    ``courtyards_overlap``. (×0.5 census: D1/J2, a round land 0.0009 mm into a
    diode's pad — inside the 0.001 mm a shared edge is allowed.)"""
    poses = {"C1": (10.0, 10.0), "C2": (10.0, 10.95)}
    p = _placed(tmp_path, poses, _APART_NETS, _LIB)["placement"]
    assert p["locked_collisions"] == [
        {"refs": ["C1", "C2"], "kind": "pads_short", "pads": [["1", "1"], ["2", "2"]]}]
    assert {"shorting_items", "courtyards_overlap"} <= _drc_errors(tmp_path)
