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

def _with_hole(at="", pin_at="-500 0") -> str:
    """``DSN`` with a 3 mm hole in ``Lib:R`` as pcbnew writes it for a 0.25 mm rule."""
    return DSN.replace("      (pin Rect[T]Pad_900x900_um 1 -500 0)\n",
                       f"      (pin Rect[T]Pad_900x900_um 1 {pin_at})\n"
                       f'      (keepout "" (circle F.Cu 3500{at}))\n'
                       f'      (keepout "" (circle B.Cu 3500{at}))\n').replace(
        "      (pin Rect[T]Pad_900x900_um 2 500 0)\n", "").replace(
        "  (network", "  (padstack Rect[T]Pad_900x900_um (shape (rect F.Cu -450 -450 450 450)))\n"
                      "  (network", 1)


def test_the_holes_that_state_a_clearance_are_read():
    pads = ('(pad "" np_thru_hole circle (at 3 -4) (size 3 3) (drill 3) (layers "*.Cu"){})\n'
            '    (pad "1" thru_hole circle (at 0 0) (size 3 3) (drill 1) (layers "*.Cu"))')
    assert pcd.hole_overrides(_board(pads.format(""))) == []
    assert pcd.hole_overrides(_board(pads.format(""), "(clearance 1.27)")) == [("R1", 5, 3, 1.27)]
    assert pcd.hole_overrides(_board(pads.format(" (clearance 1)"), "(clearance 1.27)")) == [
        ("R1", 5, 3, 1)]


@pytest.mark.parametrize("at", ["", " 3000 -4000", " -3000 -4000"])
def test_a_hole_that_asks_for_more_gets_a_wider_keep_out(at):
    """Freerouting adds its own 0.15 mm to a keep-out: 3 + 2 * (1.27 - 0.15) mm."""
    dsn, off = _with_hole(at, "9000 0"), 5.0 if at else 0.0
    out, info = pcd.widen_holes(dsn, [("R1", off, 3.0, 1.27), ("R2", off, 3.0, 0.5)])
    assert info == {"widened": 2, "not_widened": 0}
    assert out == dsn.replace("Cu 3500", "Cu 5240")
    # the rule the keep-out has already, a hole elsewhere, another footprint: nothing
    for hole in [("R1", off, 3.0, 0.4), ("R1", off + 1, 3.0, 1.27), ("J1", off, 3.0, 1.27)]:
        assert pcd.widen_holes(dsn, [hole]) == (dsn, {"widened": 0, "not_widened": 0})


def test_a_hole_beside_a_pad_of_its_own_footprint_is_left_as_it_was():
    """The pad would lie in the wider keep-out, and its own net could not reach it."""
    dsn = _with_hole("", "3000 0")
    assert pcd.widen_holes(dsn, [("R1", 0.0, 3.0, 1.27)]) == (dsn, {"widened": 0, "not_widened": 2})


def test_the_wider_keep_out_is_written_to_the_file(tmp_path):
    dsn, pcb = tmp_path / "b.dsn", tmp_path / "b.kicad_pcb"
    dsn.write_text(_with_hole("", "9000 0"))
    pcb.write_text(_board('(pad "" np_thru_hole circle (at 0 0) (size 3 3) (drill 3)'
                          ' (layers "*.Cu") (clearance 1.27))'))
    assert pcd.apply(dsn, pcb)["holes"] == {"widened": 2, "not_widened": 0}
    assert "(circle F.Cu 5240)" in dsn.read_text()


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
