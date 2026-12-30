"""#870 — "Mid X" / "Mid Y" of a through-hole part are its middle, not pin 1.

Expected values are worked out by hand from each footprint's ``(at …)`` and
pads; KiCad's own CSV of the same board is the input, so its frame is real.
"""
from __future__ import annotations

import csv
import shutil
from pathlib import Path

import pytest
from silkrein.core import sexpr
from silkrein.fab import fab_completeness as fc
from silkrein.fab import fab_placement as fp
from silkrein.fab import fab_placement_middle as mid

from kicad_mcp.cli import KiCadCli

needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
FIXTURE = (Path(__file__).parents[2] / "evals" / "fixtures" / "planted_defects"
           / "ne555_pwm_tht" / "project")

#: pads of a KiCad footprint at rotation 0, front side: name, x, y
DIP8 = [(str(i + 1), 0.0, 2.54 * i) for i in range(4)] + [
    (str(i + 5), 7.62, 7.62 - 2.54 * i) for i in range(4)]
RADIAL = [("1", 0.0, 0.0), ("2", 5.0, 0.0)]
CHIP = [("1", -0.8, 0.0), ("2", 0.8, 0.0)]
ONE_SIDED = [("1", -0.5, -3.0), ("2", 0.5, -3.0)]
#: ref, attr, pads, side, x, y, rotation
PARTS = [
    ("C1", "through_hole", RADIAL, "F", 100, 50, 0),
    ("C2", "through_hole", RADIAL, "F", 120, 50, 90),
    ("C3", "through_hole", RADIAL, "B", 140, 50, 90),
    ("U1", "through_hole", DIP8, "F", 100, 80, 0),
    ("U2", "through_hole", DIP8, "F", 120, 80, 270),
    ("U3", "through_hole", DIP8, "B", 140, 80, 0),
    ("U4", "through_hole", DIP8, "B", 160, 80, 180),
    ("R1", "smd", CHIP, "F", 100, 110, 0),
    ("R2", "smd", CHIP, "B", 120, 110, 45),
    ("J1", "smd", ONE_SIDED, "F", 140, 110, 0),
    ("X1", None, RADIAL, "F", 160, 110, 180),
]
#: ref -> Mid X, Mid Y (Y up). Rotation is counter-clockwise on the screen, and a
#: back-side footprint is stored with its pads' Y negated, then turned the same way.
MID = {
    "C1": (102.5, -50), "C2": (120, -47.5), "C3": (140, -47.5),
    "U1": (103.81, -83.81), "U2": (116.19, -83.81),
    "U3": (143.81, -76.19), "U4": (156.19, -83.81),
    "R1": (100, -110), "R2": (120, -110), "J1": (140, -110), "X1": (157.5, -110),
}


def _footprint(i: int, ref: str, attr: str | None, pads, s: str, x, y, a) -> str:
    kind = "smd rect" if attr == "smd" else "thru_hole circle"
    tail = (f'(layers "{s}.Cu" "{s}.Mask" "{s}.Paste")' if attr == "smd"
            else '(drill 0.8) (layers "*.Cu" "*.Mask")')
    sign = -1 if s == "B" else 1
    body = "".join(f'(pad "{n}" {kind} (at {px} {sign * py} {a}) (size 1.6 1.6) {tail})'
                   for n, px, py in pads)
    return (f'(footprint "lib:{ref}" (layer "{s}.Cu") '
            f'(uuid "00000000-0000-4000-8000-0000000000{i:02d}") (at {x} {y} {a})'
            f' (property "Reference" "{ref}" (at 0 0 {a}) (layer "{s}.Fab"))'
            f' (property "Value" "v" (at 0 1 {a}) (layer "{s}.Fab"))'
            f' {f"(attr {attr})" if attr else ""} {body})\n')


def _package(tmp_path: Path) -> tuple[Path, Path]:
    pcb, out, cli = tmp_path / "b.kicad_pcb", tmp_path / "fab", KiCadCli()
    body = "".join(_footprint(i, *p) for i, p in enumerate(PARTS))
    pcb.write_text(
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6)) (paper "A4")\n'
        '(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (13 "F.Paste" user) (15 "B.Paste" user) '
        '(1 "F.Mask" user) (3 "B.Mask" user) (25 "Edge.Cuts" user) (35 "F.Fab" user) '
        f'(33 "B.Fab" user))\n(setup) (net 0 "")\n{body}'
        '(gr_rect (start 80 30) (end 180 130) (stroke (width 0.1) (type default)) (fill no) '
        '(layer "Edge.Cuts") (uuid "00000000-0000-4000-8000-0000000000ab")))\n')
    assert cli.export_gerbers(pcb, out / "gerbers").ok
    assert cli.export_drill(pcb, out / "drill").ok
    assert cli.export_pos(pcb, out / "pick_and_place.csv").ok
    return pcb, out


def _mids(path: Path) -> dict[str, tuple[float, float]]:
    with path.open(newline="", encoding="utf-8") as fh:
        return {r["Designator"]: (float(r["Mid X"]), float(r["Mid Y"]))
                for r in csv.DictReader(fh)}


@needs_kicad
def test_each_part_is_at_its_middle_turned_and_on_the_back(tmp_path):
    pcb, out = _package(tmp_path)
    kicad = (out / "pick_and_place.csv").read_bytes()
    path, report = fp.write_vendor(pcb, out / "pick_and_place.csv", "jlcpcb")
    assert _mids(path) == {r: pytest.approx(xy, abs=1e-3) for r, xy in MID.items()}
    # KiCad's own file keeps KiCad's origins, and both pass the package check
    assert (out / "pick_and_place.csv").read_bytes() == kicad
    checks = {c["name"]: c for c in fc.check_fab_package(pcb, out)["checks"]}
    assert checks["pnp_vs_board"]["ok"] is True
    assert checks["pnp_jlcpcb_vs_board"]["ok"] is True

    moved = {m["ref"]: (m["dx_mm"], m["dy_mm"]) for m in report["moved_to_middle"]}
    assert set(moved) == {"C1", "C2", "C3", "U1", "U2", "U3", "U4", "X1"}
    assert moved["C1"] == (2.5, 0.0) and moved["U1"] == (3.81, -3.81)
    [kept] = report["kept_at_origin"]
    assert (kept["ref"], kept["dx_mm"], kept["dy_mm"]) == ("J1", 0.0, 3.0)

    for_moved, for_kept = mid.warnings(path.name, "jlcpcb", report)
    assert "8 part(s)" in for_moved and "C1 +2.50, +0.00 mm" in for_moved
    assert "J1 +0.00, +3.00 mm" in for_kept and "R1" not in for_kept


@needs_kicad
def test_a_vendor_file_with_pin_1_in_it_fails_the_package_check(tmp_path):
    pcb, out = _package(tmp_path)
    path, _ = fp.write_vendor(pcb, out / "pick_and_place.csv", "jlcpcb")
    path.write_text(path.read_text().replace("C1,102.5000", "C1,100.0000"))
    checks = {c["name"]: c for c in fc.check_fab_package(pcb, out)["checks"]}
    assert checks["pnp_jlcpcb_vs_board"]["mismatched"] == ["C1"]


@needs_kicad
def test_the_555_example_is_placed_at_its_middles_and_says_so(tmp_path):
    from kicad_mcp.manufacturing import export_fab_package
    proj = tmp_path / "p"
    shutil.copytree(FIXTURE, proj)
    pkg = export_fab_package(next(proj.glob("*.kicad_pro")), tmp_path / "out",
                             include_3d=False, pos_variants=["jlcpcb"])
    kicad = {r["ref"]: (r["x"], r["y"]) for r in fp.read_pos(tmp_path / "out/pick_and_place.csv")}
    got = _mids(tmp_path / "out" / "pick_and_place.jlcpcb.csv")
    step = {r: (round(got[r][0] - x, 3), round(got[r][1] - y, 3)) for r, (x, y) in kicad.items()}
    assert (step["C1"], step["D1"], step["U1"]) == ((2.5, 0), (3.81, 0), (3.81, -3.81))
    [said] = [w for w in pkg.warnings if "moved to the middle" in w]
    assert "C1 +2.50, +0.00 mm" in said


@pytest.mark.parametrize(("pads", "middle"), [
    ("", (0, 0)),
    # unplated pegs count: 4 mm to the right of the only plated pad
    (('(pad "1" thru_hole circle (at 0 0) (size 2 2) (drill 1))'
      '(pad "" np_thru_hole circle (at 4 0) (size 2 2) (drill 2))'), (2, 0)),
    # a round pad at 45 degrees is no wider than at 0
    (('(pad "1" thru_hole circle (at 0 0 45) (size 4 4) (drill 1))'
      '(pad "2" thru_hole rect (at 10 0) (size 2 2) (drill 1))'), (4.5, 0)),
    # the copper is off the hole by the drill offset
    ('(pad "1" thru_hole rect (at 0 0) (size 2 2) (drill 1 (offset 1 0)))', (1, 0)),
])
def test_the_box_is_round_the_pads_copper(pads, middle):
    [node] = sexpr.find_all(sexpr.loads(f'(kicad_pcb (footprint "a:b" (at 5 5 0) {pads}))'),
                            "footprint")
    assert mid.pads_middle(node) == pytest.approx(middle)
