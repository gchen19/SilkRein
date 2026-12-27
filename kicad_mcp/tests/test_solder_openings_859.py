"""#859 (BF-10): a pad under the solder mask, and a pad with no paste, are findings.

Nothing reported an MCU whose 20 pads had lost ``F.Mask``: KiCad's DRC does not, and
no row of ``design_review`` read the paste check. What must stay quiet is KiCad's own way
of drawing a thermal pad (copper with no mask layer, opened by a smaller pad of the same
number, its vias under the mask) and paste windows drawn as graphics.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from silkrein.analysis.analysis import stencil
from silkrein.server import design_review as dr

REPO = Path(__file__).resolve().parents[2]
SEEDS = REPO / "evals/fixtures/planted_defects"
MCU = SEEDS / "mcu_blink_swd/project/mcu_blink.kicad_pcb"
SOLAR = REPO / "solar_charger/solar_charger.kicad_pcb"
BOARDS = [*sorted(SEEDS.glob("*/project/*.kicad_pcb")), SOLAR]


def _without(layer: str, tmp_path: Path) -> Path:
    text = MCU.read_text()
    fp = next(f for f in re.findall(r"(?ms)^\t\(footprint .*?^\t\)\n", text)
              if '"Reference" "U1"' in f)
    out = tmp_path / "b.kicad_pcb"
    out.write_text(text.replace(fp, fp.replace(f' "{layer}"', "")))
    return out


@pytest.mark.parametrize(("layer", "kind"), [
    ("F.Mask", "pad_without_mask_opening"), ("F.Paste", "paste_layer_missing")])
def test_an_ic_with_no_opening_is_a_finding_in_design_review(tmp_path, layer, kind):
    pcb = _without(layer, tmp_path)
    (found,) = [f for f in stencil.review_stencil_paste(pcb)["findings"]
                if f["severity"] == "error"]
    assert (found["kind"], found["ref"], len(found["pads"])) == (kind, "U1", 20)
    got = dr.run(dr.Review(sch=None, pcb=pcb))["checks"]["solder_openings"]
    assert got["status"] == "findings"
    assert got["worst"] == [{"ref": "U1", "check": kind, "pads": 20}]


def test_the_mask_message_says_what_happens_and_what_to_do(tmp_path):
    (found,) = [f for f in stencil.review_stencil_paste(_without("F.Mask", tmp_path))[
        "findings"] if f["severity"] == "error"]
    assert "20 of 20 pads have no F.Mask opening" in found["message"]
    assert "Add F.Mask" in found["message"]


@pytest.mark.parametrize("pcb", BOARDS, ids=lambda p: p.stem)
def test_no_false_finding_on_a_real_board(pcb):
    """Among them a PowerPAD with tented vias (buck), test points, and thermal pads whose
    paste is ``fp_poly`` on F.Paste (solar_charger)."""
    got = dr.run(dr.Review(sch=None, pcb=pcb))["checks"]["solder_openings"]
    assert (got["status"], got["findings"]) == ("pass", 0)


def test_no_board_is_not_assessed():
    got = dr.run(dr.Review(sch=None, pcb=None))["checks"]["solder_openings"]
    assert got["status"] == "not_assessed"


def test_a_board_with_no_part_is_not_a_pass(tmp_path):
    pcb = tmp_path / "e.kicad_pcb"
    pcb.write_text('(kicad_pcb (version 20241229) (layers (0 "F.Cu" signal)))')
    got = dr.run(dr.Review(sch=None, pcb=pcb))["checks"]["solder_openings"]
    assert got["status"] == "not_assessed"


# --- what counts as an opening ------------------------------------------------------------

def _errors(tmp_path: Path, body: str, *, extra: str = "", board: str = "") -> list:
    pcb = tmp_path / "p.kicad_pcb"
    pcb.write_text(f"""(kicad_pcb (version 20241229) (generator "t")
 (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (1 "F.Mask" user) (3 "B.Mask" user)
  (13 "F.Paste" user))
 (net 0 "") (net 1 "N")
 (footprint "X:Y" (layer "F.Cu") (at 50 50) (property "Reference" "U1" (at 0 0)) {extra}
  {body}) {board})""")
    return [(f["kind"], f["pads"]) for f in stencil.review_stencil_paste(pcb)["findings"]
            if f["severity"] == "error"]


def _pad(number: str, layers: str, *, at="0 0", size="2 2", kind="smd rect", net=True,
         rest="") -> str:
    on_net = '(net 1 "N")' if net else ""
    return (f'(pad "{number}" {kind} (at {at}) (size {size}) (layers {layers}) '
            f'{rest} {on_net})')


COVERED = _pad("1", '"F.Cu" "F.Paste"')
MASK = [("pad_without_mask_opening", ["1"])]


def test_a_covered_pad_is_an_error(tmp_path):
    assert _errors(tmp_path, COVERED) == MASK


@pytest.mark.parametrize("opened_by", [
    _pad("", '"F.Mask"', size="1 1", net=False),
    '(fp_rect (start -1 -1) (end 1 1) (stroke (width 0)) (fill yes) (layer "F.Mask"))',
    _pad("1", '"F.Cu" "F.Mask" "F.Paste"', size="1.5 1.5"),
])
def test_another_pad_or_a_graphic_opens_it(tmp_path, opened_by):
    assert _errors(tmp_path, COVERED + opened_by) == []


def test_a_board_graphic_opens_it(tmp_path):
    rect = ('(gr_rect (start 49 49) (end 51 51) (stroke (width 0)) (fill yes) '
            '(layer "F.Mask"))')
    assert _errors(tmp_path, COVERED, board=rect) == []


def test_an_opening_beside_the_pad_or_on_the_other_side_does_not(tmp_path):
    beside = _pad("", '"F.Mask"', at="2.2 0", net=False)
    back = _pad("", '"B.Mask"', net=False)
    assert _errors(tmp_path, COVERED + beside + back) == MASK


def test_a_through_hole_pad_needs_one_side_open(tmp_path):
    drill = {"kind": "thru_hole circle", "rest": "(drill 1)"}
    assert _errors(tmp_path, _pad("1", '"*.Cu"', **drill)) == MASK
    assert _errors(tmp_path, _pad("1", '"*.Cu" "B.Mask"', **drill)) == []


def test_a_net_tie_a_test_point_and_a_part_with_no_net_are_left_alone(tmp_path):
    bare = _pad("1", '"F.Cu"')
    assert ("pad_without_mask_opening", ["1"]) in _errors(tmp_path, bare)
    assert _errors(tmp_path, bare, extra="(attr exclude_from_pos_files)") == []
    tie = _errors(tmp_path, bare, extra='(net_tie_pad_groups "1")')
    assert "pad_without_mask_opening" not in [k for k, _ in tie]
    no_net = _errors(tmp_path, _pad("1", '"F.Cu"', net=False))
    assert "pad_without_mask_opening" not in [k for k, _ in no_net]


def test_paste_drawn_as_a_graphic_or_an_aperture_pad_counts(tmp_path):
    land = _pad("1", '"F.Cu" "F.Mask"')
    assert _errors(tmp_path, land) == [("paste_layer_missing", ["1"])]
    window = '(fp_poly (pts (xy .2 .2) (xy .8 .2) (xy .8 .8)) (fill yes) (layer "F.Paste"))'
    assert _errors(tmp_path, land + window) == []
    assert _errors(tmp_path, land + _pad("", '"F.Paste"', size=".5 .5", net=False)) == []


def test_one_land_of_a_number_without_paste_is_still_found(tmp_path):
    """A SOT-223's tab carries the number of a lead: the lead's paste is not the tab's."""
    lead = _pad("2", '"F.Cu" "F.Mask" "F.Paste"', at="-5 0")
    assert _errors(tmp_path, lead + _pad("2", '"F.Cu" "F.Mask"')) == [
        ("paste_layer_missing", ["2"])]
