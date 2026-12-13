"""SR-3508 — the exposed pad is read from EVERY aperture of its pad number, and
a connector's shield lugs are not one.

``_parse_pads`` keeps one aperture per pad number, the last in the file. Read
through it, ``exposed_pad_extent`` returned one piece of a split land — the
LT8640S's pad 25 is eight pieces over 3.995 x 3.995 mm and came back as one
1.125 mm square, which is what the thermal via field then gridded (one via) —
and ``exposed_pad_of`` voted on one arbitrary rectangle per number.

Two separate things are pinned here:

1. **Apertures are kept.** The vote sums every aperture of a number (the rule
   ``classify_thermal_source`` documents) and the extent is the bounding box of
   the pieces of ONE land: the largest SMD copper aperture plus whatever lies
   within ``SPLIT_LAND_GAP_MM`` of it. Same-numbered copper further away is not
   that land — a SOT-223's middle lead is numbered like its tab.
2. **A land is SMD copper.** Through-hole lugs (USB-C ``SH`` / ``S1``, a
   D-sub's pad ``0``), mounting holes and paste-only windows win the area vote
   and are not an exposed pad.

Measured over the 186 committed boards (5,279 parts), before -> after:
106 parts exposed both ways (21 of them with a larger extent), 68 no longer
exposed (all through-hole or unplated: 50 USB-C, 9 mounting holes, 6 single-pin
headers, 3 D-subs), 87 newly exposed (82 SOT-223 tabs, 4 RWL0009A bars, one
PowerPAD-8 with thermal vias), 5,018 exposed neither way.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp import sexpr
from kicad_mcp.analysis.pdn import _parse_pads
from kicad_mcp.analysis.pdn_parse import _parse_pad_apertures
from kicad_mcp.analysis.thermal_geometry import (
    SPLIT_LAND_GAP_MM,
    exposed_pad_extent,
    exposed_pad_of,
)

REPO = Path(__file__).resolve().parents[2]
REFS = Path(__file__).parent / "datasets" / "hand_authored_references"
LT8640S = REFS / "lt8640s" / "good_placement.kicad_pcb"
AMS1117 = REFS / "ams1117" / "good_placement.kicad_pcb"
USB_UART = (REPO / "evals/fixtures/planted_defects/connector_constrained/"
            "project/usb_uart.kicad_pcb")
KIT_N3 = REPO / "renders/router_comparison-2026-06-20/n3_fixture/kit_n3.kicad_pcb"


def _ap(x, y, w, h, *, kind="smd", rot=0.0, layers=("F.Cu",), offset=(0.0, 0.0)):
    return SimpleNamespace(world_at=(x, y), size_mm=(w, h), rot_deg=rot,
                           kind=kind, layers=list(layers), shape_offset_mm=offset)


def _leads(n=8, size=(0.3, 0.8)):
    return {("U1", str(i)): [_ap(i * 0.65, 5.0, *size)] for i in range(1, n + 1)}


def _dims(ext):
    return (round(ext[2] - ext[0], 3), round(ext[3] - ext[1], 3))


# --- 1. apertures are kept --------------------------------------------------

def test_lt8640s_split_pad_is_the_whole_land():
    """The reproduction. Eight pieces of pad 25: four 1.125 mm squares 0.195 mm
    apart and four 0.375 mm corner pieces 0.4 mm off them diagonally."""
    doc = sexpr.load(LT8640S)
    apertures = _parse_pad_apertures(doc)
    assert len(apertures[("U1", "25")]) == 8
    ext = exposed_pad_extent(apertures, "U1")
    assert _dims(ext) == (3.995, 3.995)
    # centred on the package: the land sits under the body
    xs = [p.world_at[0] for (r, _n), aps in apertures.items() if r == "U1"
          for p in aps]
    ys = [p.world_at[1] for (r, _n), aps in apertures.items() if r == "U1"
          for p in aps]
    assert (ext[0] + ext[2]) / 2 == pytest.approx((min(xs) + max(xs)) / 2, abs=1e-3)
    assert (ext[1] + ext[3]) / 2 == pytest.approx((min(ys) + max(ys)) / 2, abs=1e-3)
    # what the one-aperture-per-number mapping still gives, and why the
    # generator and the grader no longer read it
    assert _dims(exposed_pad_extent(_parse_pads(doc), "U1")) == (1.125, 1.125)


def test_each_piece_is_read_at_its_own_angle():
    """Two 3 x 1 mm pieces of one land, one of them stored at 90°: that one
    spans 1 mm in x and 3 mm in y on the board (SR-3460)."""
    pads = _leads()
    pads[("U1", "9")] = [_ap(0.0, 0.0, 3.0, 1.0),
                         _ap(2.1, 0.0, 3.0, 1.0, rot=90.0)]
    assert exposed_pad_extent(pads, "U1") == pytest.approx((-1.5, -1.5, 2.6, 1.5))


def test_a_piece_is_read_where_its_copper_is_not_where_its_pad_is():
    """With SR-3503 a pad's copper can sit off its position (the drill
    ``(offset …)``). Both the "is it the same land" gap and the extent are
    taken on the copper: the second piece's POSITION is 1.0 mm from the first
    (not one land), its copper 0.2 mm (one land)."""
    pads = _leads()
    pads[("U1", "9")] = [_ap(0.0, 0.0, 2.0, 2.0),
                         _ap(3.0, 0.0, 2.0, 2.0, offset=(-0.8, 0.0))]
    assert exposed_pad_extent(pads, "U1") == pytest.approx((-1.0, -1.0, 3.2, 1.0))
    pads[("U1", "9")][1] = _ap(3.0, 0.0, 2.0, 2.0)
    assert exposed_pad_extent(pads, "U1") == pytest.approx((-1.0, -1.0, 1.0, 1.0))


def test_the_vote_sums_the_pieces():
    """Four 0.6 mm squares are 0.36 mm2 each — under the 0.8 mm2 floor one at a
    time, 1.44 mm2 together and 6x the leads."""
    pads = _leads()
    pads[("U1", "9")] = [_ap(x, y, 0.6, 0.6) for x in (0.0, 0.8) for y in (0.0, 0.8)]
    assert exposed_pad_extent(pads, "U1") == pytest.approx((-0.3, -0.3, 1.1, 1.1))
    one_piece = dict(pads)
    one_piece[("U1", "9")] = pads[("U1", "9")][-1]
    assert exposed_pad_of(one_piece, "U1") is None


def test_same_numbered_copper_far_away_is_not_the_land():
    """SOT-223 on the ams1117 reference: pad 2 is the tab (3.8 x 2.0 mm) and the
    middle lead, 4.5 mm apart. The pair wins the vote; the land is the tab. The
    span of both (3.8 x 8.3 mm) is mostly package body."""
    apertures = _parse_pad_apertures(sexpr.load(AMS1117))
    assert len(apertures[("U1", "2")]) == 2
    assert _dims(exposed_pad_extent(apertures, "U1")) == (3.8, 2.0)
    assert exposed_pad_of(apertures, "U1").size_mm == (2.0, 3.8)


def test_the_gap_that_joins_pieces_is_bounded():
    pads = _leads()
    near = SPLIT_LAND_GAP_MM - 0.01
    far = SPLIT_LAND_GAP_MM + 0.01
    pads[("U1", "9")] = [_ap(0.0, 0.0, 2.0, 2.0), _ap(2.0 + near, 0.0, 2.0, 2.0)]
    assert _dims(exposed_pad_extent(pads, "U1")) == (round(4.0 + near, 3), 2.0)
    pads[("U1", "9")] = [_ap(0.0, 0.0, 2.0, 2.0), _ap(2.0 + far, 0.0, 2.0, 2.0)]
    assert _dims(exposed_pad_extent(pads, "U1")) == (2.0, 2.0)


@pytest.mark.skipif(not KIT_N3.exists(), reason="kit_n3 fixture not present")
def test_to263_tab_without_its_lead():
    """VR201 (TO-263-5, tab = pin 3): six apertures — the tab land, four paste
    sub-lands on it, and lead 3 itself 2.15 mm below. Was one 5.25 x 4.55 mm
    paste sub-land."""
    apertures = _parse_pad_apertures(sexpr.load(KIT_N3))
    assert _dims(exposed_pad_extent(apertures, "VR201")) == (10.8, 9.4)


# --- 2. a land is SMD copper ------------------------------------------------

def test_usb_c_shield_lugs_are_not_an_exposed_pad():
    """The reproduction: J1's four ``SH`` lugs are its largest pad by area."""
    doc = sexpr.load(USB_UART)
    apertures = _parse_pad_apertures(doc)
    lugs = apertures[("J1", "SH")]
    assert len(lugs) == 4 and {p.kind for p in lugs} == {"thru_hole"}
    assert exposed_pad_of(apertures, "J1") is None
    assert exposed_pad_extent(apertures, "J1") is None
    # the one-per-number mapping carries the pad type too
    assert exposed_pad_extent(_parse_pads(doc), "J1") is None


@pytest.mark.skipif(not KIT_N3.exists(), reason="kit_n3 fixture not present")
def test_dsub_mounting_lugs_are_not_an_exposed_pad():
    apertures = _parse_pad_apertures(sexpr.load(KIT_N3))
    assert len(apertures[("UARTCAN201", "0")]) == 2
    assert exposed_pad_extent(apertures, "UARTCAN201") is None


@pytest.mark.parametrize("kind", ["thru_hole", "np_thru_hole"])
def test_a_hole_is_not_a_land(kind):
    pads = _leads()
    pads[("U1", "MP")] = [_ap(0.0, 0.0, 2.0, 2.0, kind=kind, layers=["*.Cu"])]
    assert exposed_pad_of(pads, "U1") is None


def test_thermal_vias_inside_an_smd_land_keep_it():
    """KiCad's ``_ThermalVias`` footprints: pad 9 is an SMD land on each side
    plus the vias through it, and an unnumbered paste window on no copper
    layer. The land is the SMD copper; the vias do not disqualify it and the
    paste window is not it."""
    pads = _leads()
    pads[("U1", "9")] = (
        [_ap(x, y, 0.6, 0.6, kind="thru_hole", layers=["*.Cu"])
         for x in (-0.65, 0.65) for y in (-1.9, 0.0, 1.9)]
        + [_ap(0.0, 0.0, 2.95, 4.9), _ap(0.0, 0.0, 2.95, 4.9, layers=["B.Cu"])])
    pads[("U1", "")] = [_ap(0.0, 0.0, 2.6, 3.1, layers=[])]
    assert exposed_pad_extent(pads, "U1") == pytest.approx(
        (-1.475, -2.45, 1.475, 2.45))
    assert exposed_pad_of(pads, "U1").size_mm == (2.95, 4.9)
    # the paste window alone is not a pad at all
    del pads[("U1", "9")]
    assert exposed_pad_of(pads, "U1") is None


def test_a_pad_with_no_type_is_still_judged_by_area():
    """A mapping built by hand (no ``kind``, no ``layers``) keeps the area
    rule, as before."""
    pads = {("U1", str(i)): SimpleNamespace(world_at=(i, 5.0), size_mm=(0.3, 0.8))
            for i in range(1, 9)}
    pads[("U1", "9")] = SimpleNamespace(world_at=(0.0, 0.0), size_mm=(3.0, 3.0))
    assert exposed_pad_extent(pads, "U1") == (-1.5, -1.5, 1.5, 1.5)


# --- the two readers get the apertures --------------------------------------

def test_the_generator_grids_the_whole_split_land(monkeypatch):
    """``generate_thermal_via_field`` on the lt8640s reference: the candidates
    it hands the DRC filter span the 3.995 mm land (was one via position on one
    piece). The filter itself is KiCad and is not run here."""
    from kicad_mcp.authoring.recipes import hot_loop_thermal as HT

    seen = {}

    def _keep_all(_pcb, cands, _cli, **_kw):
        seen["cands"] = list(cands)
        return list(cands)

    monkeypatch.setattr(HT, "_drc_filter_return_vias", _keep_all)
    circuit = SimpleNamespace(board=None, nets=[SimpleNamespace(
        name="GND", nodes=[("U1", "25"), ("C3", "2")])])
    field = HT.generate_thermal_via_field(
        SimpleNamespace(ic_ref="U1"), circuit, LT8640S, cli=object())
    xs = [v.at_mm[0] for v in field]
    ys = [v.at_mm[1] for v in field]
    assert (round(max(xs) - min(xs), 3), round(max(ys) - min(ys), 3)) == (3.995, 3.995)
    assert len(field) == 25          # 0.8 mm fab pitch: 4 spans -> a 5 x 5 grid


def test_the_grader_counts_vias_on_the_whole_split_land():
    """``_grade_thermal`` with the aperture mapping: vias on four different
    pieces of the land all count."""
    from kicad_mcp.authoring.recipes.considerations_grader import _grade_thermal

    pads = _leads()
    pads[("U1", "9")] = [_ap(x, y, 1.0, 1.0) for x in (0.0, 1.2) for y in (0.0, 1.2)]
    vias = {"GND": [(0.0, 0.0), (1.2, 0.0), (0.0, 1.2), (1.2, 1.2), (9.0, 9.0)]}
    score = SimpleNamespace(checks=[])
    lc = SimpleNamespace(rule=5, type="thermal", cite="p1", derived="", weight=None)
    circuit = SimpleNamespace(nets=[SimpleNamespace(name="GND", nodes=[("U1", "9")])])
    _grade_thermal(score, lc, SimpleNamespace(ic_ref="U1"), circuit, pads, vias,
                   True, SimpleNamespace(thermal_via_floor=4), lambda _lc: 1.0,
                   lambda *a, **k: pytest.fail("N/A on a part with an exposed pad"))
    (chk,) = score.checks
    assert chk.measured == 4 and chk.satisfied is True
