"""SR-3459 — a back-side footprint's pads are where the board file says they are.

A ``.kicad_pcb`` stores a flipped footprint's pads ALREADY mirrored: the pad
centre is ``(fx, fy) + R(-F) · (px, py)`` on ``B.Cu`` exactly as on ``F.Cu``.
``recipes.ground_truth_runner.pad_world_poly`` negated the local x of a
back-side pad first, so the E-rubric's pad polygon sat twice that x away from
the copper: the exposed-pad polygon behind ``in_pad_count``, the IC box behind
``via_field_count``, and the cap ground-pad centre behind the per-cap
return-via count.

The oracle is KiCad 10 itself. ``kicad-cli pcb drc`` reports the position of
every pad it names in a violation; ``_KICAD_POS`` is that position for one pad
at local (1.2, 0.3) in footprints at 0 / 90 / 180 / 270 / 45 / 30 on both sides
(a via at each footprint ORIGIN under a 4 mm clearance rule makes DRC name the
pad — the via says nothing about where the pad is). The same numbers come back
after ``kicad-cli pcb upgrade`` rewrites the file with KiCad's own writer;
``test_kicad_drc_still_reports_these_positions`` re-measures both when
kicad-cli is present.

A second, independent reading is ``solar_charger`` — a board drawn in KiCad
with 63 footprints on the back: its B.Cu tracks end on the back-side pads only
under the un-negated reading (196 of 201 pads, against 10 of 201).
"""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.authoring.recipes.ground_truth_runner import (
    FAIL,
    PASS,
    _cap_ground_pad_world,
    courtyard_bbox,
    h_per_cap_return_vias,
    h_under_ic_via_field,
    pad_world_poly,
    parse_pcb,
    point_in_poly,
)

_PAD_AT = (1.2, 0.3)          # footprint-local, in every probe below
_PAD_SIZE = (0.6, 1.6)

#: ``(side, footprint rotation, footprint at) -> pad position`` as KiCad 10.0.0
#: ``kicad-cli pcb drc --format json`` reports it (``items[].pos``, mm). The
#: pad's own angle is the footprint's, as KiCad and our emitter write it.
_KICAD_POS = {
    ("B", 0, (20, 20)): (21.2, 20.3),
    ("B", 90, (32, 20)): (32.3, 18.8),
    ("B", 180, (44, 20)): (42.8, 19.7),
    ("B", 270, (56, 20)): (55.7, 21.2),
    ("B", 45, (68, 20)): (69.0607, 19.3636),
    ("B", 30, (80, 20)): (81.1892, 19.6598),
    ("F", 0, (20, 32)): (21.2, 32.3),
    ("F", 90, (32, 32)): (32.3, 30.8),
    ("F", 180, (44, 32)): (42.8, 31.7),
    ("F", 270, (56, 32)): (55.7, 33.2),
    ("F", 45, (68, 32)): (69.0607, 31.3636),
    ("F", 30, (80, 32)): (81.1892, 31.6598),
}
_IDS = [f"{s}-rot{r}" for s, r, _at in _KICAD_POS]


def _footprint(ref: str, at, frot: float, *, side: str, net: str = '2 "C"',
               pad_at=_PAD_AT, size=_PAD_SIZE, num: str = "1") -> str:
    fat = f"{at[0]} {at[1]}" + (f" {frot:g}" if frot else "")
    pat = f"{pad_at[0]} {pad_at[1]}" + (f" {frot:g}" if frot else "")
    return (f'  (footprint "t:P" (layer "{side}.Cu") (at {fat})\n'
            f'    (property "Reference" "{ref}" (at 0 0) (layer "{side}.SilkS")\n'
            f'      (effects (font (size 1 1) (thickness 0.15))))\n'
            f'    (pad "{num}" smd rect (at {pat}) (size {size[0]} {size[1]})'
            f' (layers "{side}.Cu" "{side}.Mask") (net {net})))')


def _via(x: float, y: float, net_id: int = 1) -> str:
    return (f'  (via (at {x} {y}) (size 0.6) (drill 0.3)'
            f' (layers "F.Cu" "B.Cu") (net {net_id}))')


def _board(footprints: list[str], vias: list[str] = (),
           nets: str = '(net 0 "") (net 1 "A") (net 2 "C")') -> str:
    return ('(kicad_pcb (version 20241229) (generator "test")\n'
            f'  {nets}\n' + "\n".join(footprints) + "\n" + "\n".join(vias) + "\n)\n")


def _centre(poly):
    return (sum(x for x, _y in poly) / len(poly), sum(y for _x, y in poly) / len(poly))


def _runner_centre(side, frot, at):
    fp = parse_pcb(_board([_footprint("Q1", at, frot, side=side)]))["footprints"]["Q1"]
    assert fp["side"] == side
    return _centre(pad_world_poly(fp, fp["pads"][0]))


# ---- the reading against the oracle ------------------------------------------

@pytest.mark.parametrize("key", list(_KICAD_POS), ids=_IDS)
def test_the_runner_puts_the_pad_where_kicad_does(key):
    """Front and back alike: KiCad prints four decimals."""
    assert _runner_centre(*key) == pytest.approx(_KICAD_POS[key], abs=1e-4)


@pytest.mark.parametrize("key", [k for k in _KICAD_POS if k[0] == "B"],
                         ids=[i for i in _IDS if i.startswith("B")])
def test_negating_the_local_x_of_a_back_side_pad_is_twice_that_x_off(key):
    """The reading this issue removes, against the same measurement."""
    _side, frot, (fx, fy) = key
    t = math.radians(-frot)
    nx, ny = -_PAD_AT[0], _PAD_AT[1]
    negated = (fx + nx * math.cos(t) - ny * math.sin(t),
               fy + nx * math.sin(t) + ny * math.cos(t))
    assert math.dist(negated, _KICAD_POS[key]) == pytest.approx(2 * _PAD_AT[0], abs=2e-4)
    assert math.dist(_runner_centre(*key), negated) == pytest.approx(2 * _PAD_AT[0], abs=1e-6)


def test_a_back_side_pad_reads_the_same_as_a_front_side_one():
    """The side does not enter the transform at all."""
    for frot in (0, 90, 180, 270, 45, 30):
        assert _runner_centre("B", frot, (50, 50)) == pytest.approx(
            _runner_centre("F", frot, (50, 50)), abs=1e-12)


def _drc_pad_positions(cli: str, pcb: Path) -> dict[str, tuple[float, float]]:
    pcb.with_suffix(".kicad_pro").write_text("{}")
    pcb.with_suffix(".kicad_dru").write_text(
        "(version 1)\n(rule wide (constraint clearance (min 4mm)))\n")
    report = pcb.with_suffix(".drc.json")
    subprocess.run([cli, "pcb", "drc", "--format", "json", "--severity-all",
                    "--units", "mm", "-o", str(report), str(pcb)],
                   capture_output=True, check=False, timeout=300)
    if not report.exists():
        pytest.skip("kicad-cli could not load the probe board")
    pos = {}
    for v in json.loads(report.read_text())["violations"]:
        for item in v["items"]:
            m = re.search(r"^Pad 1 .* of (Q\d+)", item["description"])
            if m:
                pos[m.group(1)] = (item["pos"]["x"], item["pos"]["y"])
    return pos


def test_kicad_drc_still_reports_these_positions(tmp_path):
    """Live re-measurement of ``_KICAD_POS`` and of the runner against it, on
    the file as written here and as rewritten by KiCad's own writer. Skips
    without kicad-cli."""
    from kicad_mcp.cli import find_kicad_cli
    try:
        cli = find_kicad_cli()
    except (OSError, RuntimeError):
        pytest.skip("kicad-cli not found — the DRC oracle is unavailable")
    keys = dict(zip((f"Q{n}" for n in range(len(_KICAD_POS))), _KICAD_POS, strict=True))
    text = _board([_footprint(ref, at, frot, side=side)
                   for ref, (side, frot, at) in keys.items()],
                  [_via(at[0], at[1]) for _s, _r, at in keys.values()])
    hand = tmp_path / "hand.kicad_pcb"
    hand.write_text(text)
    boards = [hand]
    rewritten = tmp_path / "rewritten.kicad_pcb"
    shutil.copy(hand, rewritten)
    up = subprocess.run([cli, "pcb", "upgrade", "--force", str(rewritten)],
                        capture_output=True, check=False, timeout=300)
    if up.returncode == 0:
        boards.append(rewritten)
    for pcb in boards:
        pos = _drc_pad_positions(cli, pcb)
        assert set(pos) == set(keys), pcb.name
        fps = parse_pcb(pcb.read_text())["footprints"]
        for ref, key in keys.items():
            assert pos[ref] == pytest.approx(_KICAD_POS[key], abs=1e-4), (pcb.name, ref)
            fp = fps[ref]
            assert fp["side"] == key[0]
            assert _centre(pad_world_poly(fp, fp["pads"][0])) == pytest.approx(
                pos[ref], abs=1e-4), (pcb.name, ref)


# ---- the rubric rows that read a pad -----------------------------------------
#
# One back-side part with its ground pad OFF the footprint's x axis centre, so
# the two readings land 2.4 mm apart, and two GND vias at the pad KiCad reports.

_GND_NETS = '(net 0 "") (net 1 "GND") (net 2 "C")'


def test_per_cap_return_vias_are_counted_at_the_back_side_pad():
    """E4 measures 'at each cap's ground pad' within 1.5 mm. The vias are at
    KiCad's pad (81.2, 44.3); the negated reading looked round (78.8, 44.3),
    2.4 mm away, and counted none."""
    cap = _footprint("C1", (80, 44), 0, side="B", net='1 "GND"')
    pcb = parse_pcb(_board([cap], [_via(81.2, 44.0), _via(81.2, 44.6)], _GND_NETS))
    assert _cap_ground_pad_world(pcb["footprints"]["C1"]) == pytest.approx((81.2, 44.3))
    check = {"threshold": {"return_vias_per_cap_min": 2, "within_mm": 1.5}}
    status, measured, _ = h_per_cap_return_vias(check, pcb, None)
    assert (status, measured["vias_per_cap"]) == (PASS, {"C1": 2})
    # ... and vias at the mirror image are not at this cap's pad
    pcb = parse_pcb(_board([cap], [_via(78.8, 44.0), _via(78.8, 44.6)], _GND_NETS))
    status, measured, _ = h_per_cap_return_vias(check, pcb, None)
    assert (status, measured["vias_per_cap"]) == (FAIL, {"C1": 0})


@pytest.mark.parametrize("frot, pad_centre", [(0, (81.2, 44.3)), (90, (80.3, 42.8)),
                                              (270, (79.7, 45.2))])
def test_under_ic_field_and_in_pad_count_on_a_back_side_ic(frot, pad_centre):
    """E2: the IC box (``via_field_count``) and the exposed-pad polygon
    (``in_pad_count``) both come from the pad polygons. A 2 x 2 mm ground pad
    at local (1.2, 0.3) on a back-side IC, two vias in the pad."""
    ic = _footprint("U1", (80, 44), frot, side="B", net='1 "GND"', size=(2.0, 2.0))
    cx, cy = pad_centre
    vias = [_via(round(cx - 0.5, 4), cy), _via(round(cx + 0.5, 4), cy)]
    pcb = parse_pcb(_board([ic], vias, _GND_NETS))
    fp = pcb["footprints"]["U1"]
    bb = courtyard_bbox(fp, clearance=0.0)
    assert bb == pytest.approx((cx - 1, cy - 1, cx + 1, cy + 1))
    assert point_in_poly(pad_centre, pad_world_poly(fp, fp["pads"][0]))
    check = {"threshold": {"via_field_count_min": 2}}
    status, measured, _ = h_under_ic_via_field(check, pcb, None)
    assert status == PASS, measured
    assert (measured["via_field_count"], measured["in_pad_count"]) == (2, 2)
    assert measured["via_on_foreign_pad"] == 0


# ---- a board drawn in KiCad --------------------------------------------------

_SOLAR = Path(__file__).resolve().parents[2] / "solar_charger/solar_charger.kicad_pcb"


@pytest.mark.skipif(not _SOLAR.exists(), reason="solar_charger board not present")
def test_solar_chargers_back_side_tracks_end_on_its_back_side_pads():
    """63 footprints on the back of a KiCad-drawn board. A routed pad has a
    same-net track end or via inside it. Measured: 196 of the 201 back-side
    pads whose net has B.Cu tracks or vias are reached under this reading (the
    rest connect through a zone or a track that stops short); negating the
    local x reaches 10."""
    text = _SOLAR.read_text()
    pcb = parse_pcb(text)
    points: dict[str, list[tuple[float, float]]] = {}
    for m in re.finditer(r'\(segment\s+\(start ([-\d.]+) ([-\d.]+)\)\s+\(end ([-\d.]+) ([-\d.]+)\)'
                         r'\s+\(width [\d.]+\)\s+\(layer "B\.Cu"\)\s+\(net (\d+)\)', text):
        x0, y0, x1, y1 = map(float, m.group(1, 2, 3, 4))
        points.setdefault(m.group(5), []).extend([(x0, y0), (x1, y1)])
    id_of = {name: num for num, name in re.findall(r'\(net (\d+) "([^"]+)"\)', text)}
    for via in pcb["vias"]:
        points.setdefault(id_of.get(via["net"], ""), []).append((via["x"], via["y"]))
    routed = reached = 0
    for fp in pcb["footprints"].values():
        if fp["side"] != "B":
            continue
        for pad in fp["pads"]:
            near = points.get(id_of.get(pad["net"] or "", ""), [])
            if not near:
                continue
            poly = pad_world_poly(fp, pad)
            routed += 1
            reached += any(point_in_poly(p, poly) for p in near)
    assert routed >= 150, routed
    assert reached >= 0.9 * routed, (reached, routed)
