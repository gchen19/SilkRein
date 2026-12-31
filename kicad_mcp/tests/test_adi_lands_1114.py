"""#1114: the LT8640's UDCF land, held to Analog Devices' data sheet by pin number, name
and position.

Every number here is typed from the LT8640/LT8640-1 data sheet, Rev. G (08/24), not from
the builder: the pin table of "Pin Configuration" (page 2) and the land of "Package
Description", UDCF Package, Reference LTC DWG # 05-08-1617 Rev 0 (page 28). The boxes are
written as edges, the way the drawing dimensions them, so a land built from a centre and a
size is checked by a different sum.
"""
from __future__ import annotations

import pytest
from silkrein.parts.footprints import qfn18_udcf, qfn18_udcf_05081617, save_to_pretty
from silkrein.parts.footprints.parse import parse_kicad_mod

#: Page 2, top view, counter-clockwise from the top of the left column. 5 and 12 are
#: "removed"; 21 and 22 are the exposed pad, "SW, should be soldered to PCB".
PINS = {
    "1": "BIAS", "2": "INTVCC", "3": "BST", "4": "VIN1", "6": "GND1",
    "7": "GND1", "8": "SW", "9": "SW", "10": "GND2",
    "11": "GND2", "13": "VIN2", "14": "EN/UV", "15": "RT", "16": "TR/SS",
    "17": "SYNC/MODE", "18": "GND", "19": "PG", "20": "FB",
    "21": "SW", "22": "SW",
}

# Page 28. Across the 3 mm side the lands' outer ends are 3.50 apart and their inner ends
# 2.10; across the 4 mm side, 4.50 and 3.10. A land is 0.25 wide on a 0.50 pitch.
COLUMN = (1.05, 1.75)           # |x| of a column land's inner and outer end
ROW = (1.55, 2.25)              # |y| of a row land's inner and outer end
HALF = 0.125                    # half of 0.25

#: The side of each lead and its place along that side, in pitches from the side's middle:
#: six places over 2.50 REF on the long sides, four over 1.50 REF on the short ones.
LEFT = {"1": -2.5, "2": -1.5, "3": -0.5, "4": 0.5, "6": 2.5}
RIGHT = {"16": -2.5, "15": -1.5, "14": -0.5, "13": 0.5, "11": 2.5}
BOTTOM = {"7": -1.5, "8": -0.5, "9": 0.5, "10": 1.5}
TOP = {"20": -1.5, "19": -0.5, "18": 0.5, "17": 1.5}


def _want() -> dict[str, tuple[float, float, float, float]]:
    """``{pin: (x0, y0, x1, y1)}`` in mm, +y down, pin 1 at the top left."""
    box = {}
    for n, k in LEFT.items():
        box[n] = (-COLUMN[1], k * 0.5 - HALF, -COLUMN[0], k * 0.5 + HALF)
    for n, k in RIGHT.items():
        box[n] = (COLUMN[0], k * 0.5 - HALF, COLUMN[1], k * 0.5 + HALF)
    for n, k in BOTTOM.items():
        box[n] = (k * 0.5 - HALF, ROW[0], k * 0.5 + HALF, ROW[1])
    for n, k in TOP.items():
        box[n] = (k * 0.5 - HALF, -ROW[1], k * 0.5 + HALF, -ROW[0])
    # The exposed lands are 0.220 across, on the long centre line. The outline page puts
    # the first one's near edge 2.127 from the pin-1 end of the 4.00 body, and it is 0.356
    # long. The second is 0.400 long, its centre 0.770 from the first's.
    near = 2.127 - 4.00 / 2
    first = near + 0.356 / 2
    box["22"] = (-0.110, near, 0.110, near + 0.356)
    box["21"] = (-0.110, first + 0.770 - 0.200, 0.110, first + 0.770 + 0.200)
    return box


def _built(tmp_path, make) -> dict[str, tuple[float, float, float, float]]:
    pads = parse_kicad_mod(save_to_pretty(make(), tmp_path, "x")).pads
    out = {}
    for p in pads:
        if p.number:
            (x, y), (w, h) = p.position_mm, p.size_mm
            assert p.number not in out, f"pin {p.number} has two lands"
            out[p.number] = (x - w / 2, y - h / 2, x + w / 2, y + h / 2)
    return out


@pytest.mark.parametrize("make", [qfn18_udcf_05081617, qfn18_udcf], ids=lambda f: f.__name__)
def test_every_land_is_where_the_drawing_puts_it(tmp_path, make):
    built, want = _built(tmp_path, make), _want()
    assert sorted(built, key=int) == sorted(PINS, key=int)      # no 5, no 12
    for n in PINS:
        assert built[n] == pytest.approx(want[n], abs=1e-6), (n, PINS[n])


def test_the_exposed_lands_are_the_two_sw_pads_and_the_larger_is_21(tmp_path):
    built = _built(tmp_path, qfn18_udcf_05081617)
    length = {n: built[n][3] - built[n][1] for n in ("21", "22")}
    assert length == pytest.approx({"21": 0.400, "22": 0.356})
    assert built["22"][1] > 0 and built["21"][1] > built["22"][3]   # both past the middle
    assert PINS["21"] == PINS["22"] == "SW"


def test_no_two_lands_touch(tmp_path):
    built = _built(tmp_path, qfn18_udcf_05081617)
    names = sorted(built, key=int)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            ax0, ay0, ax1, ay1 = built[a]
            bx0, by0, bx1, by1 = built[b]
            gap = max(bx0 - ax1, ax0 - bx1, by0 - ay1, ay0 - by1)
            assert gap >= 0.17, (a, b, gap)     # corner leads: 0.175 each way


def test_the_old_name_returns_the_same_land_under_its_own_name(tmp_path):
    assert qfn18_udcf().name == "QFN18_UDCF"
    assert _built(tmp_path / "a", qfn18_udcf) == _built(tmp_path / "b", qfn18_udcf_05081617)


def test_the_pin_1_mark_shows_beside_the_part(tmp_path):
    """At pin 1's corner and outside the 3 x 4 mm body, so the placed part does not cover
    it; inside the courtyard, so a neighbour set courtyard to courtyard does not either;
    off every land and off the body's own silk lines."""
    from silkrein.parts.footprints.writer import Circle, Line

    fp = qfn18_udcf_05081617()
    (mark,) = [c for c in fp.of(Circle) if c.layer == "F.SilkS"]
    cx, cy = mark.center.x, mark.center.y
    r = mark.radius + mark.width / 2
    assert cx < 0 and cy < 0                                  # pin 1's corner
    assert cx + r <= -1.5 or cy + r <= -2.0                   # outside the body
    # The courtyard is the copper and the body, 0.25 mm out: 2.00 and 2.50 here.
    assert abs(cx) + r <= 2.00 + 1e-9 and abs(cy) + r <= 2.50
    for n, (x0, y0, x1, y1) in _built(tmp_path, qfn18_udcf_05081617).items():
        assert max(x0 - cx, cx - x1, y0 - cy, cy - y1) - r >= 0.15, n
    silk = [ln for ln in fp.of(Line) if ln.layer == "F.SilkS"]
    assert silk
    for ln in silk:
        x0, x1 = sorted((ln.start.x, ln.end.x))
        y0, y1 = sorted((ln.start.y, ln.end.y))
        dx, dy = max(x0 - cx, cx - x1, 0.0), max(y0 - cy, cy - y1, 0.0)
        assert (dx * dx + dy * dy) ** 0.5 >= r + ln.width / 2, (ln.start, ln.end)
