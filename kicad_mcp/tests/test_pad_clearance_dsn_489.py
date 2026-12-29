"""#489: a pad's clearance override reaches Freerouting as a pin clearance class."""
from __future__ import annotations

import itertools
import re
from pathlib import Path

import pytest
from silkrein.route.autorouter import pad_clearance_dsn as pcd
from silkrein.route.autorouter.freerouting import FreeroutingJarBackend

DSN = '''(pcb x
  (resolution um 10)
  (unit um)
  (structure
    (rule
      (width 150)
      (clearance 150)
      (clearance 37.5 (type smd_smd))
    )
  )
  (placement
    (component Lib:R
      (place R1 1000 -1000 front 0 (PN R))
      (place R2 5000 -1000 front 0 (PN R))
    )
    (component "Lib:J(x)"
      (place J1 9000 -1000 back 90 (PN "J(LF)(SN)"))
    )
  )
  (library
    (image Lib:R
      (pin Rect[T]Pad_900x900_um 1 -500 0)
      (pin Rect[T]Pad_900x900_um 2 500 0)
    )
    (image "Lib:J(x)"
      (pin Rect[T]Pad_900x900_um (rotate 90) 1 0 0)
      (pin Rect[T]Pad_900x900_um 1@1 0 900)
      (pin Rect[T]Pad_900x900_um "@1" 0 1800)
    )
  )
  (network
    (net A
      (pins R1-1 R2-1 J1-1 J1-1@1)
    )
    (net "B(1)"
      (pins R1-2 R2-2)
    )
    (class kicad_default A
      (circuit
        (use_via V)
      )
      (rule
        (width 150)
        (clearance 150)
      )
    )
    (class "Wide" "B(1)"
      (rule
        (width 300)
        (clearance 400)
      )
    )
  )
  (wiring
  )
)
'''


def _board(pads: str, fp_extra: str = "") -> str:
    return f'''(kicad_pcb (version 20241229)
  (footprint "Lib:R" (layer "F.Cu") {fp_extra}
    (property "Reference" "R1" (at 0 0))
    {pads}
  )
)
'''


def test_pad_and_footprint_overrides_are_read():
    text = _board('(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (clearance 0.21))\n'
                  '    (pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu" "F.Mask"))\n'
                  '    (pad "" smd rect (at 2 0) (size 1 1) (layers "F.Cu") (clearance 0.3))'
                  )
    assert pcd.pad_overrides(text) == {("R1", "1"): 0.21, ("R1", ""): 0.3}
    fp = _board('(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (clearance 0.5))\n'
                '    (pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu"))', "(clearance 0.25)")
    assert pcd.pad_overrides(fp) == {("R1", "1"): 0.5, ("R1", "2"): 0.25}


def test_no_override_is_byte_identical(tmp_path):
    assert pcd.augment_text(DSN, {}) == (DSN, {"pins": 0, "classes": {}, "skipped_not_wider": 0})
    dsn, pcb = tmp_path / "b.dsn", tmp_path / "b.kicad_pcb"
    dsn.write_text(DSN)
    pcb.write_text(_board('(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))'))
    before = dsn.stat().st_mtime_ns
    assert pcd.apply(dsn, pcb)["pins"] == 0 and dsn.stat().st_mtime_ns == before


def test_pins_get_a_class_and_every_net_class_a_pair():
    out, info = pcd.augment_text(DSN, {("R1", "1"): 0.21, ("J1", "1"): 0.52, ("J1", ""): 0.21})
    assert info == {"pins": 4, "classes": {"padclr210": 210.0, "padclr520": 520.0},
                    "skipped_not_wider": 0}
    assert "(place R1 1000 -1000 front 0 (PN R) (pin 1 (clearance_class padclr210)))" in out
    assert "(place R2 5000 -1000 front 0 (PN R))" in out
    # a quoted part number holding parentheses; both DSN pins of pad "1"; the unnumbered pad
    assert ('(place J1 9000 -1000 back 90 (PN "J(LF)(SN)") (pin "@1" (clearance_class padclr210))'
            ' (pin 1 (clearance_class padclr520)) (pin "1@1" (clearance_class padclr520)))') in out
    # the pair is never under the other class's own clearance
    assert "(class_class (classes padclr210 kicad_default)\n      (rule (clearance 210))" in out
    assert "(class_class (classes padclr210 Wide)\n      (rule (clearance 400))" in out
    assert "(class_class (classes padclr520 Wide)\n      (rule (clearance 520))" in out
    assert out.count("(") == out.count(")") and out.index("(class padclr210") < out.index("(wiring")


def test_an_override_no_wider_than_the_class_is_not_carried():
    out, info = pcd.augment_text(DSN, {("R1", "1"): 0.15, ("R1", "2"): 0.3, ("R2", "2"): 0.41})
    # R1-2 and R2-2 are on net B(1), class Wide (0.4 mm)
    assert info["skipped_not_wider"] == 2 and info["pins"] == 1
    assert "(place R2 5000 -1000 front 0 (PN R) (pin 2 (clearance_class padclr410)))" in out


def test_the_switch_turns_it_off(tmp_path, monkeypatch):
    dsn, pcb = tmp_path / "b.dsn", tmp_path / "b.kicad_pcb"
    dsn.write_text(DSN)
    pcb.write_text(_board(
        '(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (clearance 0.21))'))
    monkeypatch.setenv("SILKREIN_PAD_CLEARANCE_DSN", "off")
    assert pcd.apply(dsn, pcb)["off"] and dsn.read_text() == DSN
    monkeypatch.delenv("SILKREIN_PAD_CLEARANCE_DSN")
    assert pcd.apply(dsn, pcb)["pins"] == 1 and "padclr210" in dsn.read_text()


# --- #491: an unplated hole is a keep-out, not a pin -------------------------

_PEG = '(pad "" np_thru_hole circle (at {}) (size 3 3) (drill 3) (layers "*.Cu"){})'


def _with_hole(at="", pad_x=9000) -> str:
    """``DSN`` with a 3 mm hole in ``Lib:R`` as pcbnew writes it for a 0.25 mm rule, and the
    footprint's one pad ``pad_x`` um from the origin. R1 lies at (1, 1) mm, R2 at (5, 1)."""
    return DSN.replace("      (pin Rect[T]Pad_900x900_um 1 -500 0)\n",
                       f"      (pin Rect[T]Pad_900x900_um 1 {pad_x} 0)\n"
                       f'      (keepout "" (circle F.Cu 3500{at}))\n'
                       f'      (keepout "" (circle B.Cu 3500{at}))\n').replace(
        "      (pin Rect[T]Pad_900x900_um 2 500 0)\n", "").replace(
        "  (library\n", "  (library\n    (padstack Rect[T]Pad_900x900_um"
                         " (shape (rect F.Cu -450 -450 450 450)))\n", 1).replace(
        "(place J1 9000 -1000", "(place J1 90000 -90000")


@pytest.mark.parametrize(("fp", "want"), [
    ("", None), ("(clearance 1.27)", 1.27)])
def test_the_holes_that_state_a_clearance_are_read_where_they_lie(fp, want):
    text = _board(_PEG.format("3 -4", ""), "(at 10 20 90) " + fp)
    got = pcd.hole_overrides(text)
    assert got == ([] if want is None else [(pytest.approx(6), pytest.approx(17), 3, want)])
    own = _board(_PEG.format("3 -4 90", " (clearance 1)"), "(at 10 20 90) " + fp)
    assert pcd.hole_overrides(own) == [(pytest.approx(6), pytest.approx(17), 3, 1)]


@pytest.mark.parametrize("image", ["R", '"R"'])
def test_a_hole_gets_a_distance_of_its_own_in_the_place_that_asks(image):
    """R1 and R2 share the image. The keep-out reaches 0.25 mm past the hole already, so
    1.02 mm more make 1.27; the net class ``Wide`` keeps its 0.4 mm and adds nothing."""
    dsn = _with_hole().replace("Lib:R", image)
    out, info = pcd.augment_text(dsn, {}, [(1.0, 1.0, 3.0, 1.27)])
    assert info == {"pins": 0, "classes": {"padclr1020": 1020.0}, "skipped_not_wider": 0,
                    "holes": 1, "holes_crowded": 0}
    assert ("(place R1 1000 -1000 front 0 (PN R)"
            " (keepout hole0 (clearance_class padclr1020)))") in out
    assert "(place R2 5000 -1000 front 0 (PN R))" in out
    assert out.count('(keepout "hole0" (circle') == 2 and "Cu 3500))" in out
    assert "(class_class (classes padclr1020 Wide)\n      (rule (clearance 1020))" in out


def test_no_keep_out_of_the_image_stays_without_a_name():
    """One blank name, and Freerouting 2.6.0 renames them all: the class is lost silently."""
    last = '      (keepout "" (circle B'
    dsn = _with_hole().replace(last, '      (keepout "" (rect F.Cu 1 1 2 2))\n'
                                     '      (via_keepout "" (rect F.Cu 1 1 2 2))\n' + last)
    out, info = pcd.augment_text(dsn, {}, [(1.0, 1.0, 3.0, 1.27)])
    assert info["holes"] == 1 and 'keepout ""' not in out
    assert '(keepout "area1" (rect' in out and '(via_keepout "area2" (rect' in out
    assert 'keepout ""' in pcd.augment_text(dsn, {}, [(9.0, 9.0, 3.0, 1.27)])[0]


@pytest.mark.parametrize(("side", "turn", "at"), [
    ("front", 0, (4, 5)), ("front", 90, (5, -2)), ("back", 0, (-2, 5))])
def test_the_hole_is_found_where_its_place_puts_it(side, turn, at):
    """Of two holes as far from the origin, the one that asks."""
    dsn = _with_hole(" 3000 -4000", 30000).replace(
        "      (keepout", '      (keepout "" (circle F.Cu 3500 -3000 4000))\n      (keepout', 1
        ).replace("(place R1 1000 -1000 front 0", f"(place R1 1000 -1000 {side} {turn}")
    out, info = pcd.augment_text(dsn, {}, [(*at, 3.0, 1.27)])
    assert info["holes"] == 1
    name = re.search(r"\(place R1.*\(keepout (hole\d) ", out)[1]
    assert f'(keepout "{name}" (circle F.Cu 3500 3000 -4000))' in out


@pytest.mark.parametrize("hole", [(1.0, 1.0, 3.0, 0.4), (2.0, 1.0, 3.0, 1.27)])
def test_a_hole_that_asks_no_more_or_lies_elsewhere_changes_no_place(hole):
    out, info = pcd.augment_text(_with_hole(), {}, [hole])
    assert info["holes"] == 0 and "clearance_class" not in out


@pytest.mark.parametrize(("pad_x", "holes"), [(3200, 0), (3230, 2)])
def test_a_hole_with_a_pad_nearer_than_it_asks_is_left_as_it_was(pad_x, holes):
    """1.5 + 1.27 + 0.45 = 3.22 mm: nearer, its own net could not reach the pad."""
    dsn = _with_hole("", pad_x).replace("place R2 5000", "place R2 50000")
    info = pcd.augment_text(dsn, {}, [(1.0, 1.0, 3.0, 1.27), (50.0, 1.0, 3.0, 1.27)])[1]
    assert (info["holes"], info["holes_crowded"]) == (holes, 2 - holes)


@pytest.mark.parametrize(("pad_x", "holes"), [(4250, 0), (4280, 2)])
def test_a_round_pad_is_measured_to_its_copper(pad_x, holes):
    """1.5 + 1.27 + 1.5 = 4.27 mm; a figure drawn round the pad reaches 0.03 mm farther."""
    dsn = _with_hole("", pad_x).replace("place R2 5000", "place R2 50000").replace(
        "(rect F.Cu -450 -450 450 450)", "(circle F.Cu 3000)")
    info = pcd.augment_text(dsn, {}, [(1.0, 1.0, 3.0, 1.27), (50.0, 1.0, 3.0, 1.27)])[1]
    assert (info["holes"], info["holes_crowded"]) == (holes, 2 - holes)


@pytest.mark.parametrize("order", [1, -1])
def test_of_two_holes_at_one_place_the_one_that_asks_more_counts(order):
    holes = [(1.0, 1.0, 3.0, 0.3), (1.0, 1.0, 3.0, 1.27)][::order]
    assert pcd.augment_text(_with_hole(), {}, holes)[1]["classes"] == {"padclr1020": 1020.0}


def test_a_pad_without_a_number_does_not_take_the_clearance_of_the_hole_beside_it():
    """Both are ``""`` in the file. A hole with a copper ring is a pin and keeps its entry."""
    tab = '(pad "" smd rect (at 5 0) (size 1 1) (layers "F.Cu"))'
    peg = _PEG.format("0 0", " (clearance 1.27)")
    assert pcd.pad_overrides(_board(peg + tab)) == {}
    assert pcd.pad_overrides(_board(peg.replace("(size 3 3)", "(size 3.4 3.4)"))) == {
        ("R1", ""): 1.27}


@pytest.mark.parametrize("ref", ['(property "Reference" "R1" (at 0 0))',
                                 '(fp_text reference "R1" (at 0 0) (layer "F.SilkS"))',
                                 "(fp_text reference R1 (at 0 0) (layer F.SilkS))"])
def test_an_older_board_carries_both_too(tmp_path, ref):
    dsn, pcb = tmp_path / "b.dsn", tmp_path / "b.kicad_pcb"
    dsn.write_text(_with_hole())
    pcb.write_text(_board(_PEG.format("0 0", " (clearance 1.27)")
                          + ' (pad "1" smd rect (at 9 0) (size 1 1) (layers "F.Cu")'
                            " (clearance 0.21))", "(at 1 1)").replace(
        '(property "Reference" "R1" (at 0 0))', ref))
    info = pcd.apply(dsn, pcb)
    assert info["holes"] == 1 and info["pins"] == 1
    assert "(keepout hole0 (clearance_class padclr1020))" in dsn.read_text()


@pytest.mark.parametrize(("pads", "said"), [
    (_PEG.format("0 0", " (clearance 1.27)"), None),
    (_PEG.format("0 0", " (clearance 1.27)").replace("(drill 3)", "(drill oval 3 2)"),
     {"pad_too_near": 0, "slots": 1}),
    (_PEG.format("0 0", "").replace("(drill 3)", "(drill oval 3 2)"), None),
    (_PEG.format("0 0", " (clearance 8)"), {"pad_too_near": 1, "slots": 0}),
])
def test_a_hole_freerouting_is_not_told_of_is_named(tmp_path, pads, said):
    dsn, pcb = tmp_path / "b.dsn", tmp_path / "b.kicad_pcb"
    dsn.write_text(_with_hole())
    pcb.write_text(_board(pads, "(at 1 1)"))
    result = {"warnings": ["first"]}
    pcd.stamp_untold_holes(result, pcd.apply(dsn, pcb))
    assert result.get("hole_clearance_not_told") == said
    assert len(result["warnings"]) == 1 + bool(said)


def test_a_near_pad_does_not_matter_to_a_hole_that_asks_no_more():
    dsn = _with_hole("", 1500)
    assert pcd.augment_text(dsn, {}, [(1.0, 1.0, 3.0, 0.2)])[1]["holes_crowded"] == 0


# --- live: Freerouting keeps the distance ------------------------------------

#: A 12 x 6 mm board. Net A joins two pads 10 mm apart; a through pad of net B
#: (``X1``, 1 mm square, both layers) sits on the straight line between them.
ROUND_TRIP_DSN = '''(pcb rt
  (parser
    (string_quote ")
    (space_in_quoted_tokens on)
    (host_cad "KiCad's Pcbnew")
    (host_version "10.0.9")
  )
  (resolution um 10)
  (unit um)
  (structure
    (layer F.Cu (type signal) (property (index 0)))
    (layer B.Cu (type signal) (property (index 1)))
    (boundary (path pcb 0  0 0  12000 0  12000 -6000  0 -6000  0 0))
    (via "Via[0-1]_600:300_um")
    (rule
      (width 150)
      (clearance 150)
    )
  )
  (placement
    (component Lib:P
      (place P1 1000 -3000 front 0 (PN P))
      (place P2 11000 -3000 front 0 (PN P))
    )
    (component Lib:X
      (place X1 6000 -3000 front 0 (PN X))
    )
  )
  (library
    (image Lib:P
      (pin Rect[T]Pad_600x600_um 1 0 0)
    )
    (image Lib:X
      (pin Rect[A]Pad_1000x1000_um 1 0 0)
    )
    (padstack Rect[T]Pad_600x600_um
      (shape (rect F.Cu -300 -300 300 300))
      (attach off)
    )
    (padstack Rect[A]Pad_1000x1000_um
      (shape (rect F.Cu -500 -500 500 500))
      (shape (rect B.Cu -500 -500 500 500))
      (attach off)
    )
    (padstack "Via[0-1]_600:300_um"
      (shape (circle F.Cu 600))
      (shape (circle B.Cu 600))
      (attach off)
    )
  )
  (network
    (net A
      (pins P1-1 P2-1)
    )
    (net B
      (pins X1-1)
    )
    (class kicad_default A B
      (circuit
        (use_via "Via[0-1]_600:300_um")
      )
      (rule
        (width 150)
        (clearance 150)
      )
    )
  )
  (wiring
  )
)
'''


def _gap_to_blocker_um(ses: str) -> float:
    """Smallest copper gap between a routed track and X1's pad (a 1 mm square
    centred on (6000, -3000) um), from the session file."""
    res = re.search(r"\(resolution\s+um\s+(\d+)", ses)
    scale = 1.0 / float(res.group(1)) if res else 1.0
    best = float("inf")
    for width, body in re.findall(r"\(path\s+\S+\s+([\d.]+)\s+([^()]+)\)", ses):
        xy = [float(v) * scale for v in body.split()]
        pts = list(zip(xy[0::2], xy[1::2], strict=True))
        for (x1, y1), (x2, y2) in itertools.pairwise(pts):
            for i in range(201):                      # 10 mm at most: 50 um steps or finer
                x, y = x1 + (x2 - x1) * i / 200, y1 + (y2 - y1) * i / 200
                dx, dy = max(abs(x - 6000) - 500, 0.0), max(abs(y + 3000) - 500, 0.0)
                best = min(best, (dx * dx + dy * dy) ** 0.5 - float(width) * scale / 2)
    return best


@pytest.mark.freerouting
def test_freerouting_keeps_the_pads_own_clearance(tmp_path):
    be = FreeroutingJarBackend()
    ok, why = be.available()
    if not ok:
        pytest.skip(f"Freerouting not available: {why}")
    gaps = {}
    for arm, overrides in (("plain", {}), ("pin", {("X1", "1"): 1.0})):
        dsn = tmp_path / f"{arm}.dsn"
        text, info = pcd.augment_text(ROUND_TRIP_DSN, overrides)
        assert info["pins"] == len(overrides)
        dsn.write_text(text)
        res = be.route(dsn, tmp_path / arm, options={"passes": 10}, timeout_s=300)
        assert res.ok, f"{arm} route failed: {res.reason}"
        ses = Path(res.ses_path).read_text()
        assert "(path" in ses, f"{arm}: net A was not routed"
        gaps[arm] = _gap_to_blocker_um(ses)
    # without the class the track passes the pad at about the 150 um class rule
    assert gaps["plain"] < 600, gaps
    assert gaps["pin"] >= 1000 - 5, gaps


def test_a_missing_board_leaves_the_dsn_alone(tmp_path):
    dsn = tmp_path / "b.dsn"
    dsn.write_text("(pcb x)")
    info = pcd.apply(dsn, tmp_path / "absent.kicad_pcb")
    assert info["pins"] == 0
    assert dsn.read_text() == "(pcb x)"
