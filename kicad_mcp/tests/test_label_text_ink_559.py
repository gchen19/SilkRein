"""#559 — label text is priced where KiCad draws it, and a two-pin lead is an obstacle.

``c1_over_vbus`` is U2 and C1 of the #455 spec's sheet, cut out: C1's plate is drawn over
the V of U2's ``VBUS`` label and its lower lead through U2's ``VBUS`` flag. Before #559 no
lens reported either.
"""
from __future__ import annotations

import html
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from silkroute.schematic.authoring.sch.boundary_score_api import _label_text_zone
from silkroute.schematic.authoring.sch.label_body_ink import (
    count_label_inside_body,
    count_label_text_past_box,
)
from silkroute.schematic.authoring.sch.label_text_ink import (
    drawn_text,
    ink_span,
    label_ink_zone,
)
from silkroute.schematic.schematic_inspect import LENSES, score_schematic_report

from kicad_mcp.authoring.sch.boundary_score import Tier, ViolationKind, score_pool, score_schematic
from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch

SHEET = Path(__file__).parent / "data" / "label_ink_559" / "c1_over_vbus.kicad_sch"


def _moved(tmp_path, dx: float) -> Path:
    """The sheet with C1, its label, its wire and its GND ``dx`` mm along x."""
    out = tmp_path / "moved.kicad_sch"
    out.write_text(re.sub(r"\((at|xy) 109\.2200 ",
                          lambda m: f"({m[1]} {109.22 + dx:.4f} ", SHEET.read_text()))
    return out


def _of_kind(path, lens, kind):
    return [v for v in score_schematic_report(str(path), lens=lens)["violations"]["hard"]
            if v["kind"] == kind]


@pytest.mark.parametrize("lens", LENSES)
def test_a_capacitor_plate_over_a_label_is_found_in_both_lenses(lens):
    hits = _of_kind(SHEET, lens, "label_inside_body")
    assert [v["location"] for v in hits] == [[pytest.approx(110.97, abs=0.01),
                                              pytest.approx(89.94, abs=0.01)]]
    assert "'VBUS' overlaps body 'Device:C' (0.60 mm" in hits[0]["description"]


@pytest.mark.parametrize("lens", LENSES)
def test_a_capacitor_clear_of_the_drawn_text_is_not(tmp_path, lens):
    assert _of_kind(_moved(tmp_path, -1.27), lens, "label_inside_body") == []


def test_the_pool_box_misses_it_and_the_counts_see_it():
    pool = build_pool_from_sch(SHEET)
    lab = next(o for o in pool.iter_kind(Kind.LABEL) if o.anchor == (115.57, 90.17))
    c1 = next(o for o in pool.iter_kind(Kind.BODY) if o.name == "Device:C")
    assert _label_text_zone(lab)[0] == pytest.approx(c1.bbox[2])      # the boxes touch
    assert label_ink_zone(lab)[0] == pytest.approx(110.69, abs=0.005)  # the text does not stop
    assert count_label_text_past_box(pool) == count_label_inside_body(pool) == 1


def test_the_ink_ruler_off_frame_is_unchanged():
    """The selector's frame (``detect_ink_overlaps=False``) neither prices nor lists it."""
    pool = build_pool_from_sch(SHEET)
    assert not any(v.kind is ViolationKind.LABEL_INSIDE_BODY for v in score_pool(pool).all())
    on = score_schematic(SHEET)
    assert [v.kind for v in on.hard] == [ViolationKind.LABEL_INSIDE_BODY]
    assert on.hard[0].tier is Tier.HARD


def test_markup_is_measured_as_drawn():
    assert drawn_text("A{slash}B") == "A/B"
    assert drawn_text("~{RESET}") == "RESET"
    assert ink_span("~{RESET}") == ink_span("RESET")
    # narrow and wide letters are not one width
    assert ink_span("ILIM")[2] < 4 * 0.85 * 1.27 < ink_span("VBUS")[2]


_NAMES = ["VBUS", "ILIM", "UART_TX", "TPS25810_CHG_EN", "USB_D+", "3V3", "WWW", "iii",
          "A{slash}B", "abcdefghijklm", "nopqrstuvwxyz", "ABCDEFGHIJKLM", "NOPQRSTUVWXYZ",
          "0123456789", "#$%&*-.:;<=>?@[]^_|"]


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
def test_the_zone_is_where_kicad_draws_the_text(tmp_path):
    """Every name in all four poses, both reading-axis edges within 0.02 mm of the SVG."""
    poses = [(0, "left"), (180, "right"), (90, "left"), (270, "right")]
    rows, n = [], 0
    for i, name in enumerate(_NAMES):
        for j, (rot, just) in enumerate(poses):
            n += 1
            rows.append(f'\t(label "{name}" (at {101.6 + 76.2 * j} {50.8 + 50.8 * i} {rot}) '
                        f'(effects (font (size 1.27 1.27)) (justify {just})) '
                        f'(uuid "00000000-0000-4000-8000-{n:012d}"))')
    sch = tmp_path / "names.kicad_sch"
    sch.write_text('(kicad_sch (version 20250114) (generator "eeschema") '
                   '(uuid "00000000-0000-4000-8000-000000000000") (paper "A0") (lib_symbols)\n'
                   + "\n".join(rows) + "\n)\n")
    subprocess.run(["kicad-cli", "sch", "export", "svg", "--exclude-drawing-sheet",
                    "-o", str(tmp_path), str(sch)], check=True, capture_output=True)
    drawn = []
    for text, group in re.findall(r'<g class="stroked-text"><desc>(.*?)</desc>(.*?)</g>',
                                  (tmp_path / "names.svg").read_text(), re.DOTALL):
        nums = [float(v) for d in re.findall(r' d="([^"]*)"', group)
                for v in re.findall(r"-?\d+(?:\.\d+)?", d)]
        drawn.append((html.unescape(text), min(nums[::2]), min(nums[1::2]),
                      max(nums[::2]), max(nums[1::2])))
    labels = list(build_pool_from_sch(sch).iter_kind(Kind.LABEL))
    assert len(labels) == len(_NAMES) * len(poses)
    for lab in labels:
        zone, flat = label_ink_zone(lab), lab.rotation_deg % 180 == 0
        near = [d for d in drawn if d[0] == drawn_text(lab.name)
                and d[1] - 3 < lab.anchor[0] < d[3] + 3 and d[2] - 3 < lab.anchor[1] < d[4] + 3]
        assert len(near) == 1, (lab.name, lab.anchor, near)
        got = (zone[0], zone[2]) if flat else (zone[1], zone[3])
        want = (near[0][1], near[0][3]) if flat else (near[0][2], near[0][4])
        assert got == pytest.approx(want, abs=0.02), (lab.name, lab.rotation_deg)
