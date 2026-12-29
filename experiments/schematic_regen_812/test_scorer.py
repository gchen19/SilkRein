"""Tests of scorer.py on small sheets written here by hand (no fixture from anyone else).

    python -m pytest test_scorer.py

The pure geometry tests need nothing. Those marked `needs_kicad` run `kicad-cli` and are skipped
where it is not installed. Coordinates are chosen so that the right answer can be read off the numbers.
"""
from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scorer as sc

CLI = next((c for c in (sc.shutil.which("kicad-cli"), sc.MAC_CLI) if c and Path(c).exists()), None)
needs_kicad = pytest.mark.skipif(CLI is None, reason="kicad-cli is not installed")
ROOT = "00000000-0000-4000-8000-00000000aaaa"
FONT = "(font (size 1.27 1.27))"
HALF = 0.0762  # half of KiCad's default pen, 6 mil


# ---------------------------------------------------------------- a small sheet language

def lib(name: str, graphics: str, pins: str, more: str = "", units: str = "") -> str:
    fields = "".join(f'(property "{f}" "{v}" (at 0 0 0) (effects {FONT}))' for f, v in (("Reference", "U"), ("Value", name)))
    return (f'(symbol "T:{name}" {more} (exclude_from_sim no) (in_bom yes) (on_board yes) {fields}'
            f' (symbol "{name}_0_1" {graphics}) (symbol "{name}_1_1" {pins}) {units})')


def pin(number: str, x: float, y: float, angle: int, kind: str = "passive") -> str:
    return (f'(pin {kind} line (at {x} {y} {angle}) (length 1.27) (name "~" (effects {FONT}))'
            f' (number "{number}" (effects {FONT})))')


def rect(x1: float, y1: float, x2: float, y2: float) -> str:
    return f"(rectangle (start {x1} {y1}) (end {x2} {y2}) (stroke (width 0) (type default)) (fill (type none)))"


R = lib("R", rect(-1, -2.54, 1, 2.54), pin("1", 0, 3.81, 270) + pin("2", 0, -3.81, 90))
# not symmetric in any direction: x 0..5, y 0..2 upwards
A = lib("A", rect(0, 0, 5, 2), pin("1", -1.27, 1, 0))
IN = lib("IN", rect(-1, -1, 1, 1), pin("1", -2.27, 0, 0, "input"))
OUT = lib("OUT", rect(-1, -1, 1, 1), pin("1", 2.27, 0, 180, "output"))
VCC = lib("VCC", "(polyline (pts (xy -0.8 1.27) (xy 0 2.54) (xy 0.8 1.27)) (stroke (width 0)) (fill (type none)))",
          pin("1", 0, 0, 90, "power_in"), "(power)")


class Sheet:
    """Collects nodes and writes them as one KiCad 9 sheet."""

    def __init__(self, name: str = "t", root: str = ROOT, path: str = "/" + ROOT) -> None:
        self.name, self.root, self.path = name, root, path
        self.nodes: list[str] = []
        self.count = 0

    def uuid(self) -> str:
        self.count += 1
        return f"{self.root[-4:]}0000-0000-4000-8000-{self.count:012d}"

    def add(self, node: str) -> Sheet:
        self.nodes.append(node.replace("UUID", self.uuid()))
        return self

    def symbol(self, name: str, ref: str, x: float, y: float, angle: int = 0, mirror: str = "", unit: int = 1,
               value: str = "1k", more: str = "", fields: str | None = None) -> Sheet:
        """Reference and value go far to the right unless `fields` gives them."""
        if fields is None:
            fields = field("Reference", ref, x + 40, y) + field("Value", value, x + 60, y)
        mirrored = f"(mirror {mirror})" if mirror else ""
        return self.add(f'(symbol (lib_id "T:{name}") (at {x} {y} {angle}) {mirrored} (unit {unit}) {more} (in_bom yes)'
                        f' (on_board yes) (dnp no) (uuid "UUID") {fields} (instances (project "{self.name}"'
                        f' (path "{self.path}" (reference "{ref}") (unit {unit})))))')

    def wire(self, *numbers: float) -> Sheet:
        points = " ".join(f"(xy {x} {y})" for x, y in zip(numbers[::2], numbers[1::2], strict=True))
        return self.add(f'(wire (pts {points}) (stroke (width 0) (type default)) (uuid "UUID"))')

    def dot(self, x: float, y: float) -> Sheet:
        return self.add(f'(junction (at {x} {y}) (diameter 0) (color 0 0 0 0) (uuid "UUID"))')

    def label(self, text: str, x: float, y: float, angle: int = 0, justify: str = "left bottom",
              kind: str = "label", shape: str = "") -> Sheet:
        shaped = f"(shape {shape})" if shape else ""
        return self.add(f'({kind} "{text}" {shaped} (at {x} {y} {angle}) (effects {FONT} (justify {justify})) (uuid "UUID"))')

    def text(self, text: str, x: float, y: float, angle: int = 0, justify: str = "left bottom") -> Sheet:
        return self.add(f'(text "{text}" (exclude_from_sim no) (at {x} {y} {angle}) (effects {FONT} (justify {justify}))'
                        ' (uuid "UUID"))')

    def write(self, folder: Path, *libs: str) -> Path:
        path = folder / f"{self.name}.kicad_sch"
        path.write_text(f'(kicad_sch (version 20250114) (generator "test") (generator_version "9.0") (uuid "{self.root}")'
                        f' (paper "A4") (lib_symbols {" ".join(libs or (R, A, OUT, VCC))}) {" ".join(self.nodes)}'
                        ' (sheet_instances (path "/" (page "1"))))', encoding="utf-8")
        return path


def field(name: str, value: str, x: float, y: float, angle: int = 0, justify: str = "left", hide: bool = False) -> str:
    hidden = "(hide yes)" if hide else ""
    return f'(property "{name}" "{value}" (at {x} {y} {angle}) (effects {FONT} (justify {justify}) {hidden}))'


@pytest.fixture
def kicad(tmp_path: Path) -> sc.KiCad:
    (tmp_path / "scratch").mkdir()
    return sc.KiCad(CLI or "", 60, tmp_path / "scratch")


def drawing(kicad: sc.KiCad, sheet: Sheet, folder: Path, *libs: str) -> sc.Drawing:
    return next(iter(sc.read_drawings(kicad, sc.load_project(sheet.write(folder, *libs))).values()))


def counts(kicad: sc.KiCad, sheet: Sheet, folder: Path, *libs: str) -> dict[str, int]:
    """Only the kinds that are not zero."""
    result = sc.score_drawing(kicad, sc.load_project(sheet.write(folder, *libs)))
    assert len(result["detail"]) == sum(result[k] for k in (*sc.KINDS, "sheet_block"))
    return {k: result[k] for k in (*sc.KINDS, "sheet_block") if result[k]}


def lines(*segments: tuple[float, float, float, float], dots: tuple = (), names: tuple = ()) -> dict[str, int]:
    """Counts on bare wires, without KiCad."""
    d = sc.Drawing(segments=[((a, b), (c, e)) for a, b, c, e in segments], junctions=list(dots), names=list(names))
    out: dict[str, int] = {}
    for item in sc.score_sheet(d, "s"):
        out[item["kind"]] = out.get(item["kind"], 0) + 1
    return out


# ---------------------------------------------------------------- reader

def test_parser_strings_and_escapes() -> None:
    tree = sc.parse_sexpr('(a "x (y) \\"z\\" \\\\n" (b 1 -2.5) "l1\\nl2")')
    assert tree == ["a", 'x (y) "z" \\n', ["b", "1", "-2.5"], "l1\nl2"]


@pytest.mark.parametrize("text", ["(a (b)", "(a))", "", "a", "(a) (b)"])
def test_parser_refuses_half_a_file(text: str) -> None:
    with pytest.raises(sc.NotCheckedError):
        sc.parse_sexpr(text)


def test_flags_old_and_new() -> None:
    assert sc.flag(["effects", ["font"], "hide"], "hide")
    assert sc.flag(["effects", ["hide", "yes"]], "hide")
    assert not sc.flag(["effects", ["hide", "no"]], "hide")
    assert not sc.flag(["effects"], "hide")


# ---------------------------------------------------------------- shapes

def test_arc_box_reaches_its_bulge() -> None:
    assert sc.box_of(sc.arc_points((0, 5), (5, 0), (0, -5))) == pytest.approx((0, -5, 5, 5))
    assert sc.box_of(sc.arc_points((0, -5), (5, 0), (0, 5))) == pytest.approx((0, -5, 5, 5))
    # three quarters of a circle about (0, 0): all but the lower right
    assert sc.box_of(sc.arc_points((5, 0), (-3.5355, 3.5355), (0, -5))) == pytest.approx((-5, -5, 5, 5), abs=1e-3)


def test_circle_and_bezier() -> None:
    assert sc.box_of(sc.graphic_points(["circle", ["center", "1", "2"], ["radius", "3"]])) == (-2, -1, 4, 5)
    curve = ["bezier", ["pts", *(["xy", x, y] for x, y in (("0", "0"), ("0", "4"), ("4", "4"), ("4", "0")))]]
    assert sc.box_of(sc.graphic_points(curve)) == pytest.approx((0, 0, 4, 3))


@pytest.mark.parametrize(("angle", "mirror", "want"), [  # body x 0..5, y 0..2 up; symbol at (100, 100)
    (0, "", (100, 98, 105, 100)), (90, "", (98, 95, 100, 100)),
    (180, "", (95, 100, 100, 102)), (270, "", (100, 100, 102, 105)),
    (0, "x", (100, 100, 105, 102)), (0, "y", (95, 98, 100, 100)),
    (90, "x", (98, 100, 100, 105)), (90, "y", (100, 95, 102, 100)),
    (270, "x", (100, 95, 102, 100)), (270, "y", (98, 100, 100, 105)),
])
def test_body_turned_and_mirrored(angle: int, mirror: str, want: tuple, tmp_path: Path) -> None:
    path = Sheet().symbol("A", "U1", 100, 100, angle, mirror).write(tmp_path)
    project = sc.load_project(path)
    body = sc.SheetReader(sc.KiCad("", 1, tmp_path), project, project.root).read().bodies[0]
    assert body.box == pytest.approx(sc.grown(want, HALF)), "with the width of the pen, as plotted"


def test_units_styles_and_extends(tmp_path: Path) -> None:
    more = "".join(f'(symbol "M_{u}_{s}" {rect(0, 0, w, 1)})' for u, s, w in ((1, 2, 7), (2, 1, 9)))
    multi = lib("M", "", rect(0, 0, 3, 1), units=more).replace('"M_0_1" ', f'"M_0_0" {rect(0, 0, 1, 4)}')
    child = '(symbol "T:C" (extends "M") (property "Reference" "U" (at 0 0 0)) (property "Value" "C" (at 0 0 0)))'
    sheet = (Sheet().symbol("M", "U1", 0, 10).symbol("M", "U1", 0, 20, unit=2).symbol("M", "U2", 0, 30, more="(convert 2)")
             .symbol("M", "U3", 0, 40, more="(body_style 2)").symbol("C", "U4", 0, 50))
    project = sc.load_project(sheet.write(tmp_path, multi, child))
    bodies = sc.SheetReader(sc.KiCad("", 1, tmp_path), project, project.root).read().bodies
    assert [(b.name, round(b.box[2] - HALF, 6), round(b.box[1] - y + HALF, 6))
            for b, y in zip(bodies, (10, 20, 30, 40, 50), strict=True)] == [
        ("U1A", 3, -4), ("U1B", 9, -4), ("U2A", 7, -4), ("U3A", 7, -4), ("U4A", 3, -4)]


def test_width_of_the_pen(tmp_path: Path) -> None:
    def right(width: float, project: str = "{}") -> float:
        thick = lib("W", rect(0, 0, 5, 2).replace("(width 0)", f"(width {width})"), pin("1", -1.27, 1, 0))
        path = Sheet().symbol("W", "U1", 0, 10).write(tmp_path, thick)
        path.with_suffix(".kicad_pro").write_text(project, encoding="utf-8")
        loaded = sc.load_project(path)
        return sc.SheetReader(sc.KiCad("", 1, tmp_path), loaded, loaded.root).read().bodies[0].box[2]

    assert right(0) == pytest.approx(5 + HALF)
    assert right(0.5) == pytest.approx(5.25)
    assert right(-25.4) == pytest.approx(5), "no outline"
    assert right(0, '{"schematic": {"drawing": {"default_line_thickness": 20}}}') == pytest.approx(5.254)


# ---------------------------------------------------------------- wires

def test_crossing_needs_both_wires_to_pass() -> None:
    assert lines((0, 5, 10, 5), (5, 0, 5, 10)) == {"crossings": 1}
    assert lines((0, 5, 10, 5), (5, 0, 5, 10), dots=((5, 5),)) == {}
    assert lines((0, 5, 10, 5), (5, 0, 5, 5)) == {}, "a tee, with or without a dot"
    assert lines((0, 0, 5, 0), (5, 0, 5, 5)) == {}, "a corner"
    assert lines((0, 0, 10, 10), (0, 10, 10, 0)) == {"crossings": 1}, "slanted wires"


def test_crossing_is_not_changed_by_splitting() -> None:
    assert lines((0, 5, 3, 5), (3, 5, 10, 5), (5, 0, 5, 10)) == {"crossings": 1}
    assert lines((0, 5, 5, 5), (5, 5, 10, 5), (5, 0, 5, 10)) == {"crossings": 1}, "split at the crossing"
    assert lines((0, 5, 5, 5), (5, 5, 10, 5), (5, 0, 5, 5), (5, 5, 5, 10)) == {"crossings": 1}


def test_three_crossings_and_one_point_counted_once() -> None:
    assert lines((0, 5, 10, 5), *((x, 0, x, 10) for x in (2, 4, 6))) == {"crossings": 3}
    assert lines((0, 5, 10, 5), (5, 0, 5, 10), (0, 0, 10, 10)) == {"crossings": 1}


def test_wire_overlap_only_between_nets() -> None:
    assert lines((0, 0, 10, 0), (4, 0, 14, 0)) == {"wire_overlap": 1}
    assert lines((0, 0, 10, 0), (9.8, 0, 14, 0)) == {}, "0.2 mm is allowed"
    assert lines((0, 0, 10, 0), (0, 0, 14, 0)) == {}, "a shared end makes one net"
    assert lines((0, 0, 10, 0), (4, 0, 14, 0), dots=((6, 0),)) == {}
    assert lines((0, 0, 10, 0), (4, 0, 14, 0), names=(("A", (1, 0), False), ("A", (13, 0), False))) == {}
    assert lines((0, 0, 10, 0), (4, 0, 14, 0), names=(("A", (1, 0), False), ("B", (13, 0), False))) == {
        "wire_overlap": 1}
    assert lines((0, 0, 10, 0), (4, 0.5, 14, 0.5)) == {}, "side by side"


@needs_kicad
@pytest.mark.parametrize("other", ["label", "global_label", "hierarchical_label", "power"])
def test_equal_names_are_one_net_whatever_carries_them(other: str, kicad: sc.KiCad, tmp_path: Path) -> None:
    def sheet(name: str) -> Sheet:
        s = Sheet().symbol("R", "R1", 50, 50).symbol("R", "R2", 100, 50).wire(50, 46.19, 80, 46.19).wire(70, 46.19, 100, 46.19)
        s.label(name, 60, 46.19, 90)
        return s.symbol("VCC", "#PWR1", 100, 46.19, value="VCC") if other == "power" else s.label(
            "VCC", 95, 46.19, 90, "left bottom", other, "" if other == "label" else "input")

    for name, joined in (("VCC", True), ("VDD", False)):
        project = sc.load_project(sheet(name).write(tmp_path))
        nets = sc.read_netlist(kicad, kicad.stage(project, neutral=False), project).nets
        assert any(pins == {"R1.1", "R2.1"} for _, pins in nets) == joined, "KiCad"
        assert sc.score_drawing(kicad, project)["wire_overlap"] == (not joined)


def test_wire_through_box() -> None:
    box = (0.0, 0.0, 10.0, 2.0)
    assert sc.goes_through(sc.Run((5, -5), (5, 5), 0), box) == pytest.approx((5, 1))
    assert sc.goes_through(sc.Run((-5, 0), (15, 0), 0), box) is None, "along the edge"
    assert sc.goes_through(sc.Run((-5, 0.2), (15, 0.2), 0), box) is None
    assert sc.goes_through(sc.Run((-5, 0.3), (15, 0.3), 0), box)
    assert sc.goes_through(sc.Run((-5, 1), (0.2, 1), 0), box) is None, "0.2 mm deep"
    assert sc.goes_through(sc.Run((-5, 1), (0.3, 1), 0), box)
    assert sc.goes_through(sc.Run((-1, 1), (1, -1), 0), box) is None, "past the corner"


def test_shared_box_needs_both_directions() -> None:
    assert sc.shared_box((0, 0, 1, 1), (0.7, 0.7, 2, 2))
    assert sc.shared_box((0, 0, 1, 1), (0.75, 0, 2, 1)) is None
    assert sc.shared_box((0, 0, 1, 1), (0.8, 0, 2, 1)) is None


# ---------------------------------------------------------------- texts, against KiCad's own plot

def plotted(path: Path, folder: Path) -> dict[str, sc.Box]:
    """Text -> box of its strokes in KiCad's SVG, the pen (KiCad's default) included."""
    folder.mkdir()
    subprocess.run([CLI, "sch", "export", "svg", "-e", "-o", str(folder), str(path)], check=True, capture_output=True)
    svg = (folder / f"{path.stem}.svg").read_text(encoding="utf-8")
    out = {}
    pattern = r'<text [^>]*>([^<]*)</text>\s*(?:</g>\s*)?<g class="stroked-text">(.*?)</g>'
    for text, strokes in re.findall(pattern, svg, re.DOTALL):
        out[text] = sc.grown(sc.box_of([(float(a), float(b)) for a, b in re.findall(
            r"(-?[\d.]+) (-?[\d.]+)", strokes)]), HALF)
    return out


@needs_kicad
def test_letters_are_where_kicad_plots_them(kicad: sc.KiCad, tmp_path: Path) -> None:
    sheet, n = Sheet(), 0
    for i, (angle, justify) in enumerate((a, j) for a in (0, 90, 180, 270) for j in ("left", "right", "left bottom", "right top")):
        x, y = 30 + 20 * i, 40
        sheet.text(f"Tg{i}", x, y, angle, justify)
        sheet.label(f"Lg{i}", x, y + 30, angle, justify)
        for k, shape in enumerate(("input", "output", "bidirectional", "tri_state", "passive")):
            sheet.label(f"Gg{i}{k}", x, y + 60 + 30 * k, angle, justify, "global_label", shape)
        sheet.label(f"Hg{i}", x, y + 210, angle, justify, "hierarchical_label", "input")
    for turn in (0, 90, 180, 270):
        for mirror in ("", "x", "y"):
            x, n = 30 + 25 * n, n + 1
            fields = (field("Reference", f"U{n}", x, 290) + field("Value", f"Vg{n}", x, 300, 0, "right top")
                      + field("P", f"Pg{n}", x, 310, 90, "left bottom") + field("Q", f"Qg{n}", x, 320, 90, "right"))
            sheet.symbol("A", f"U{n}", x, 280, turn, mirror, fields=fields)
    path = sheet.write(tmp_path)
    want = plotted(path, tmp_path / "svg")
    found = {ast.literal_eval(t.name): t.letters for t in drawing(kicad, sheet, tmp_path).texts}
    assert len(found) == 16 * 8 + 12 * 4
    for text, box in found.items():
        assert box == pytest.approx(want[text], abs=0.005), text


@needs_kicad
def test_letters_with_another_pen(kicad: sc.KiCad, tmp_path: Path) -> None:
    """Small, bold and thick texts: KiCad's own padding goes with the pen, not with the size."""
    fonts = ("(font (size 0.5 0.5))", "(font (size 1.27 1.27) (bold yes))", "(font (size 2.54 2.54) (thickness 0.4))")
    sheet = Sheet()
    for i, font in enumerate(fonts):
        fields = field("Reference", f"U{i}", 60 + 20 * i, 90) + "".join(
            field(f"F{k}", f"P{i}{k}", 60 + 20 * i, 40 + 10 * k, 90 * (k % 2), justify)
            for k, justify in enumerate(("left", "right", "left top", "right bottom")))
        sheet.symbol("A", f"U{i}", 60 + 20 * i, 100, 0, "", fields=fields.replace(FONT, font))
        for justify in ("left", "right"):
            sheet.text(f"t{i}{justify}", 270, 40 + 10 * i, 0, justify)
            sheet.nodes[-1] = sheet.nodes[-1].replace(FONT, font)
            for kind, x in (("label", 150), ("global_label", 190), ("hierarchical_label", 230)):
                sheet.label(f"{kind[0]}{i}{justify}", x, 40 + 10 * i, 0, justify, kind, "" if kind == "label" else "input")
                sheet.nodes[-1] = sheet.nodes[-1].replace(FONT, font)
    path = sheet.write(tmp_path)
    middle = plotted(path, tmp_path / "svg")
    pens = (0.125, 0.254, 0.4)
    for t in drawing(kicad, sheet, tmp_path).texts:
        text = ast.literal_eval(t.name)
        pen = pens[int(re.findall(r"\d", text)[0])]
        assert t.letters == pytest.approx(sc.grown(middle[text], pen / 2 - HALF), abs=0.005), text


@needs_kicad
def test_label_outlines(kicad: sc.KiCad, tmp_path: Path) -> None:
    sheet = Sheet().label("GGG", 50, 50, 0, "left", "global_label", "input").label("H", 50, 60, 180, "right", "hierarchical_label", "output")
    sheet.add('(netclass_flag "" (length 2.54) (shape round) (at 50 80 0) (effects (font (size 1.27 1.27))'
              ' (justify left bottom)) (uuid "UUID"))')
    flag, wide, back = sorted((t.box for t in drawing(kicad, sheet, tmp_path).texts), key=lambda b: (-b[1], b[0]))[0:3]
    assert flag == pytest.approx((49.492, 76.952, 50.508, 80), abs=1e-3)
    assert back == pytest.approx(sc.grown((50, 48.7296, 56.2554, 51.2704), HALF), abs=2e-3)
    assert wide[2] == pytest.approx(50 + HALF)
    assert wide[1] == pytest.approx(59.3095 - HALF, abs=1e-3), "the letters stand 0.06 mm above the outline"


@needs_kicad
def test_boxes_command_prints_what_is_counted_with(kicad: sc.KiCad, tmp_path: Path) -> None:
    fields = field("Reference", "R1", 60, 50)
    sheet = Sheet().symbol("R", "R1", 50, 50, fields=fields).label("GG", 20, 20, 0, "left", "global_label", "input")
    listed = sc.boxes(kicad, sheet.write(tmp_path))
    assert [(b["kind"], b["owner"], b["text"]) for b in listed] == [
        ("body", "R1", None), ("text", "R1", "R1"), ("text", None, "GG")]
    d = drawing(kicad, sheet, tmp_path)
    assert [b["outer"] for b in listed] == [[round(v, 4) for v in i.box] for i in (*d.bodies, *d.texts)]
    assert listed[2]["outer"][2] > listed[2]["box"][2] > listed[2]["box"][0] > listed[2]["outer"][0]
    assert not sc.boxes(kicad, tmp_path / "none.kicad_sch")["boxes"]["checked"]


@needs_kicad
def test_multi_line_hidden_and_variables(kicad: sc.KiCad, tmp_path: Path) -> None:
    fields = (field("Reference", "R1", 60, 50) + field("Value", "secret", 60, 60, hide=True)
              + field("Note", "${REFERENCE} of ${SHEETNAME}", 60, 70) + field("Odd", "${NO_SUCH}", 60, 80))
    d = drawing(kicad, Sheet().symbol("R", "R1", 50, 50, fields=fields).text("one\\ntwo\\nthree", 100, 100, 0, "left top"), tmp_path)
    assert {t.name for t in d.texts} == {"'R1'", "'R1 of Root'", "'${NO_SUCH}'", r"'one\ntwo\nthree'"}
    assert len(d.notes) == 1
    three = next(t.box for t in d.texts if "three" in t.name)
    assert three[3] - three[1] == pytest.approx(2 * 1.61 * 1.27 + 1.27, abs=0.45)


# ---------------------------------------------------------------- overlaps

@needs_kicad
def test_each_overlap_kind(kicad: sc.KiCad, tmp_path: Path) -> None:
    def count(sheet: Sheet) -> dict[str, int]:
        return counts(kicad, sheet, tmp_path)

    two = Sheet().symbol("R", "R1", 50, 50)
    assert count(two) == {}
    assert count(Sheet().symbol("R", "R1", 50, 50).symbol("R", "R2", 51, 54)) == {"body_body": 1}
    assert count(Sheet().symbol("R", "R1", 50, 50).symbol("R", "R2", 52, 54)) == {}, "edges touch"
    assert count(Sheet().symbol("R", "R1", 50, 50).text("Hello", 48, 50.5)) == {"text_body": 1}
    own = field("Reference", "R1", 49, 50) + field("Value", "1k", 70, 50)
    assert count(Sheet().symbol("R", "R1", 50, 50, fields=own)) == {}, "a part's own text on its body"
    assert count(Sheet().text("Hello", 50, 50).text("World", 52, 50.4)) == {"text_text": 1}
    assert count(Sheet().text("Hello", 50, 50).wire(52, 40, 52, 60)) == {"wire_text": 1}
    assert count(Sheet().text("Hello", 50, 50).wire(52, 40, 52, 45).wire(52, 45, 52, 60)) == {"wire_text": 1}
    assert count(Sheet().text("Hello", 50, 50).wire(40, 50.2, 60, 50.2)) == {}, "underlined"
    assert count(Sheet().symbol("R", "R1", 50, 50).wire(40, 50, 60, 50)) == {"wire_body": 1}
    assert count(Sheet().symbol("R", "R1", 50, 50).wire(50, 40, 50, 46.19)) == {}, "up to its pin"


@needs_kicad
def test_two_texts_half_a_millimetre_apart(kicad: sc.KiCad, tmp_path: Path) -> None:
    first = drawing(kicad, Sheet().text("Hello", 50, 50), tmp_path).texts[0].box
    assert counts(kicad, Sheet().text("Hello", 50, 50).text("Hello", first[2] + 0.5, 50), tmp_path) == {}
    assert counts(kicad, Sheet().text("Hello", 50, 50).text("Hello", 50, 50 + first[3] - first[1] + 0.5), tmp_path) == {}


@needs_kicad
def test_label_and_its_own_wire(kicad: sc.KiCad, tmp_path: Path) -> None:
    def count(kind: str, *wire: float) -> dict[str, int]:
        shape = "" if kind == "label" else "input"
        return counts(kicad, Sheet().label("DATA_gy", 50, 50, 0, "left bottom" if kind == "label" else "left", kind, shape)
                      .wire(*wire), tmp_path)

    for kind in ("label", "global_label", "hierarchical_label"):
        assert count(kind, 40, 50, 50, 50) == {}, kind
        assert count(kind, 50, 40, 50, 60) == {}, kind
        assert count(kind, 53, 40, 53, 60) == {"wire_text": 1}, kind
    assert count("label", 40, 50, 70, 50) == {}, "a local label stands on its wire"
    assert count("global_label", 40, 50, 70, 50) == {"wire_text": 1}, "its wire runs on through the letters"


@needs_kicad
def test_pin_that_ends_inside_the_box(kicad: sc.KiCad, tmp_path: Path) -> None:
    led = lib("D", rect(-1, -1, 1, 1) + rect(2, 1.5, 4, 3), pin("1", 3, 0, 180))  # the box reaches over the pin
    def count(*wire: float, angle: int = 0, mirror: str = "") -> dict[str, int]:
        return counts(kicad, Sheet().symbol("D", "D1", 50, 50, angle, mirror).wire(*wire), tmp_path, led)

    assert count(53, 50, 60, 50) == {}, "straight out of the pin: no way round the box"
    assert count(50, 47, 50, 40, angle=90) == {}
    assert count(47, 50, 40, 50, mirror="y") == {}
    assert count(53, 50, 40, 50) == {"wire_body": 1}, "back through the part"
    assert count(53, 50, 53, 60) == {"wire_body": 1}, "sideways, 1 mm through the box"
    assert count(53, 40, 53, 60) == {"wire_body": 1}, "the same line, not from the pin"
    assert count(53.1, 50, 60, 50) == {"wire_body": 1}, "not from the pin"


@needs_kicad
def test_sheet_blocks_and_repeated_sheet(kicad: sc.KiCad, tmp_path: Path) -> None:
    child = "00000000-0000-4000-8000-00000000bbbb"
    Sheet("child", child, f"/{ROOT}/BLOCK1").symbol("R", "R1", 50, 50).symbol("R", "R2", 50.5, 50).write(tmp_path)
    text = (tmp_path / "child.kicad_sch").read_text(encoding="utf-8")
    second = re.sub(r'\(path "/[^"]*/BLOCK1" \(reference "R(\d)"\) \(unit 1\)\)',
                    lambda m: m[0] + f'(path "/{ROOT}/BLOCK2" (reference "R1{m[1]}") (unit 1))', text)
    (tmp_path / "child.kicad_sch").write_text(second, encoding="utf-8")
    root = Sheet().wire(40, 25, 50, 25).text("Hello", 59, 30)
    for i, x in ((1, 50), (2, 90)):
        root.add(f'(sheet (at {x} 20) (size 20 15) (stroke (width 0.1)) (fill (color 0 0 0 0)) (uuid "BLOCK{i}")'
                 + field("Sheetname", f"part{i}", x, 19, 0, "left bottom") + field("Sheetfile", "child.kicad_sch", x, 36, 0, "left top")
                 + f'(pin "IN" input (at {x} 25 180) (uuid "UUID") (effects {FONT} (justify left)))'
                 f' (instances (project "t" (path "/{ROOT}" (page "{i + 1}")))))')
    path = root.write(tmp_path)
    result = sc.score_drawing(kicad, sc.load_project(path))
    assert (result["sheets"], result["symbols"], result["body_body"], result["sheet_block"]) == (2, 2, 1, 1)
    assert result["wire_text"] == 0, "the wire that ends at the sheet pin"
    assert result["text_text"] == 2, "references and values of the two parts in the child, once"
    assert next(i for i in result["detail"] if i["kind"] == "body_body")["a"] == "body R1"


@needs_kicad
def test_bus_is_no_wire(kicad: sc.KiCad, tmp_path: Path) -> None:
    sheet = Sheet().wire(40, 50, 60, 50).add('(bus (pts (xy 50 40) (xy 50 60)) (stroke (width 0) (type default)) (uuid "UUID"))')
    assert counts(kicad, sheet, tmp_path) == {}


# ---------------------------------------------------------------- circuit

def net(*groups: str, values: dict[str, str] | None = None) -> sc.Netlist:
    """`net("A: R1.1 R2.1", ...)`"""
    nets = [(g.split(":")[0], frozenset(g.split(":")[1].split())) for g in groups]
    parts = {p.split(".")[0] for _, pins in nets for p in pins}
    return sc.Netlist(sc.Counter(parts), {p: (values or {}).get(p, "1k") for p in parts}, nets)


BASE = ("A: R1.1 R2.1", "B: R1.2 R3.1", "C: R2.2", "D: R3.2")


@pytest.mark.parametrize(("groups", "want"), [
    (BASE, {"shorts": 0, "opens": 0, "equivalent": True, "net_names_changed": 0}),
    (("X: R1.1 R2.1", *BASE[1:]), {"equivalent": True, "net_names_changed": 1}),
    (("A: R1.1 R2.1 R1.2 R3.1", *BASE[2:]), {"shorts": 1, "opens": 0, "equivalent": False}),
    (("A: R1.1", "E: R2.1", *BASE[1:]), {"shorts": 0, "opens": 1, "equivalent": False}),
    ((*BASE[:2], "C: R2.2 R3.2"), {"shorts": 1, "opens": 0, "equivalent": False}),
    (("A: R1.2 R2.1", "B: R1.1 R3.1", *BASE[2:]), {"shorts": 2, "opens": 2, "equivalent": False}),
    (BASE[:3], {"pins_missing": ["R3.2"], "shorts": 0, "opens": 0, "equivalent": False}),
    ((*BASE, "E: R4.1"), {"parts_extra": ["R4"], "pins_extra": ["R4.1"], "equivalent": False}),
])
def test_netlist_partition(groups: tuple[str, ...], want: dict) -> None:
    result = sc.compare_netlists(net(*BASE), net(*groups))
    assert {k: result[k] for k in want} == want


def test_value_change_and_repeated_pin_number() -> None:
    changed = sc.compare_netlists(net(*BASE), net(*BASE, values={"R2": "2k"}))
    assert changed["equivalent"]
    assert changed["values_changed"] == ["R2"]
    twice = net("A: U1.1 R1.1", "B: U1.1 R2.1")
    assert sc.compare_netlists(twice, twice)["equivalent"]
    assert sc.compare_netlists(twice, net("A: U1.1 R1.1", "B: R2.1"))["opens"] == 1
    assert sc.compare_netlists(twice, net("A: U1.1 R1.1 R2.1"))["shorts"] == 1


def test_repeated_pin_number_hides_nothing() -> None:
    def ask(old: tuple[str, ...], new: tuple[str, ...]) -> tuple[int, int, bool]:
        result = sc.compare_netlists(net(*old), net(*new))
        return result["shorts"], result["opens"], result["equivalent"]

    joined, apart = ("A: J1.S R1.1", "B: R1.2"), ("A: J1.S R1.1", "B: R1.2", "C: J1.S")
    assert ask(joined, joined) == ask(apart, apart) == (0, 0, True)
    assert ask(apart, joined) == (1, 0, False), "an open pin joined to a net"
    assert ask(joined, apart) == (0, 1, False)
    assert ask(("A: J1.S",), ("A: J1.S", "B: J1.S")) == (0, 1, False), "the two pins were wired to each other"
    pairs = ("zz: J1.S J1.T", "u1: J1.S", "u2: J1.T")
    assert ask(pairs, pairs[::-1]) == (0, 0, True)
    assert not ask(pairs, ("a: J1.S", "b: J1.S", "c: J1.T", "d: J1.T"))[2]
    swapped = ("A: J1.S R1.1", "B: J1.S R2.1", "C: J1.S R3.1")
    assert ask(swapped, tuple(reversed(swapped))) == (0, 0, True)
    assert ask(swapped, ("A: J1.S R1.1", "B: J1.S R2.1 R3.1", "C: J1.S"))[2] is False
    assert net("X: R1.1").key() == net("Net-(R1-Pad1)_1: R1.1").key(), "KiCad makes names up anew in each run"


@needs_kicad
def test_second_symbol_of_one_reference_is_an_extra_part(tmp_path: Path) -> None:
    def sheet(folder: str, *more: tuple) -> Path:
        (tmp_path / folder).mkdir()
        s = Sheet().symbol("R", "R1", 50, 50).symbol("R", "R2", 80, 50).wire(50, 46.19, 80, 46.19)
        for x, value in more:
            s.symbol("R", "R1", x, 50, value=value).wire(80, 46.19, x, 46.19)
        return s.write(tmp_path / folder)

    one = sheet("a")
    code, two = run_cli("compare", one, sheet("b", (110, "47k")))
    assert (code, two["netlist"]["parts_extra"], two["netlist"]["equivalent"]) == (0, ["R1"], False)
    double = lib("Q", "", rect(-1, -1, 1, 1) + pin("1", 0, 3, 270), units=f'(symbol "Q_2_1" {pin("2", 0, 3, 270)})')
    units = Sheet().symbol("Q", "U1", 50, 50).symbol("Q", "U1", 80, 50, unit=2)
    assert run_cli("measure", units.write(tmp_path, double.replace('"Q_0_1" ', '"Q_0_0" ')))[1]["netlist"]["parts"] == 1


def erc(*runs: list[tuple[str, str]]) -> dict:
    """ERC readings whose items name one pin each."""
    made = [[{"type": t, "severity": "error", "sheet": "/", "says": "", "items": [p], "at": [0, 0], "names": [("pin", p)]}
             for t, p in run] for run in runs]
    return {"runs": made, "kept": made[0], "types": {}, "left_out": {}, "ignored": [], "unstable": []}


def test_erc_matching_by_net_and_over_runs() -> None:
    n = net(*BASE)

    def new(old: dict, candidate: dict) -> tuple[int, int]:
        result = sc.compare_erc(old, candidate, n, n)
        return result["new_errors"], result["fixed_errors"]

    here, partner, other = ("undriven", "R1.1"), ("undriven", "R2.1"), ("undriven", "R3.1")
    assert new(erc([here]), erc([here])) == (0, 0)
    assert new(erc([here]), erc([partner])) == (0, 0), "another pin of the same net"
    assert new(erc([here]), erc([other])) == (1, 1)
    assert new(erc([here]), erc([here, partner])) == (1, 0), "one to one"
    assert new(erc([here], [], [here]), erc([here], [here], [here])) == (0, 0), "KiCad left it out once"
    assert new(erc([], [], []), erc([here], [], [here])) == (1, 0)
    assert new(erc([], [], []), erc([here], [], [])) == (0, 0), "not in most runs"


IC = lib("IC", rect(-2, -2, 2, 2), pin("1", -3.81, 0, 0, "power_in"))
SAME = "00000000-0000-4000-8000-00000000cccc"


def erc_delta(old: Path, new: Path) -> dict[str, int]:
    """New and fixed items of a comparison whose circuits agree and whose checks were all made."""
    code, result = run_cli("compare", old, new)
    assert (code, result["netlist"]["equivalent"]) == (0, True)
    return {k: result["erc"][k] for k in ("new_errors", "new_warnings", "fixed_errors", "fixed_warnings") if result["erc"][k]}


def test_moved_shifts_the_sheet_only() -> None:
    text = '(kicad_sch (lib_symbols (symbol "a) (at 1 1" (at 1 2 0))) (text "(at 5 5) \\"(xy 1 1)" (at 5 6 90)) (pts (xy -1.5 2)))'
    assert sc.moved(text, 2.54) == (
        '(kicad_sch (lib_symbols (symbol "a) (at 1 1" (at 1 2 0))) (text "(at 5 5) \\"(xy 1 1)" (at 7.540000 6 90))'
        ' (pts (xy 1.040000 2)))')


REPO = Path(sc.__file__).resolve().parents[2]
#: Reports as KiCad wrote them, beside the sheet each is about. 10.0.1 gave hundredths and called them mm.
RECORDED = {
    ("kicad_mcp/examples/phase_4b_1/voltage_divider", "voltage_divider.erc.json"): ("10.0.1", 100),
    ("kicad_mcp/examples/phase_8/two_stage_lpf", "two_stage_lpf.erc.json"): ("10.0.1", 100),
    ("design/motif_gap_review/tow_thomas_biquad/tow_thomas_biquad", "erc.json"): ("10.0.9", 1),
    ("design/motif_gap_review/howland_current_pump/howland_current_pump", "erc.json"): ("10.0.9", 1)}


@pytest.mark.parametrize(("where", "is_"), RECORDED.items(), ids=lambda v: v[0].split("/")[-1])
def test_unit_of_a_recorded_erc_report(where: tuple[str, str], is_: tuple[str, int]) -> None:
    sheet = REPO / f"{where[0]}.kicad_sch"
    report = json.loads((sheet.parent / where[1]).read_text(encoding="utf-8"))
    assert (report["kicad_version"], report["coordinate_units"]) == (is_[0], "mm")
    said = [sc.place_said(i) for s in report["sheets"] for v in s["violations"] for i in v["items"]]
    known = sc.anchors(sc.load_project(sheet))
    assert said
    assert sc.erc_unit(said, known, 0) == is_[1]
    for by in (2.54, 10.16):
        assert sc.erc_unit([(x + by / is_[1], y) for x, y in said], known, by) == is_[1]


def test_unit_that_fits_nothing_is_not_guessed() -> None:
    known = [(50.0, 50.0), (90.0, 50.0)]
    assert sc.erc_unit([(50, 53.81)], known, 0) == 1
    assert sc.erc_unit([(0.5, 0.5381)], known, 0) == 100
    assert sc.erc_unit([], known, 0) == sc.erc_unit([(0, 0)], known, 0) == 1, "no place, nothing to scale"
    for said in ((50 / 0.0254, 53.81 / 0.0254), (0.05, 0.05381), (500000, 538100)):  # mil, m, 100 nm
        with pytest.raises(sc.NotCheckedError, match="unit"):
            sc.erc_unit([said], known, 0)
    with pytest.raises(sc.NotCheckedError, match="nothing is drawn"):
        sc.erc_unit([(50, 50)], [], 0)


@pytest.fixture(params=[1, 100], ids=["millimetres", "hundredths"])
def erc_in(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The installed KiCad, with its ERC places in the unit of 10.0.9 or in that of 10.0.1.

    The sheets of these tests stand further than 12 mm from the corner, so the numbers tell which it was.
    """
    script = tmp_path / "kicad-cli"
    script.write_text(f"""#!{sys.executable}
import json, subprocess, sys
done = subprocess.run([{str(CLI)!r}, *sys.argv[1:]])
if done.returncode == 0 and sys.argv[1:3] == ["sch", "erc"]:
    out = sys.argv[sys.argv.index("-o") + 1]
    report = json.load(open(out, encoding="utf-8"))
    places = [i["pos"] for s in report["sheets"] for v in s["violations"] for i in v["items"]]
    is_ = 1 if max((max(p.values()) for p in places), default=0) > 12 else 100
    for p in places:
        p.update({{k: v * is_ / {request.param} for k, v in p.items()}})
    json.dump(report, open(out, "w", encoding="utf-8"))
sys.exit(done.returncode)
""", encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("KICAD_CLI", str(script))


@needs_kicad
@pytest.mark.usefixtures("erc_in")
def test_erc_item_that_kicad_loses_at_one_place(tmp_path: Path) -> None:
    """KiCad 10.0.1 says nothing about the open supply pin of a part that stands at x = y."""
    def at(x: float) -> Path:
        folder = tmp_path / f"x{x:g}"
        folder.mkdir()
        return Sheet().symbol("IC", "U1", x, 76.2).symbol("R", "R1", x - 3.81, 80.01).write(folder, IC, R)

    free, diagonal = at(63.5), at(76.2)
    assert erc_delta(free, diagonal) == erc_delta(diagonal, free) == {}
    result = run_cli("measure", diagonal)[1]["erc"]
    assert result["types"]["power_pin_not_driven"] == 1
    assert {tuple(i["at"]) for i in result["detail"] if i["type"] == "power_pin_not_driven"} == {(72.39, 76.2)}
    assert all(50 < v < 100 for i in result["detail"] for v in i["at"]), "places are given on the sheet as it is"


@needs_kicad
@pytest.mark.usefixtures("erc_in")
def test_power_symbols_are_known_without_uuids_of_pins(tmp_path: Path) -> None:
    def sheet(folder: str, more: str, ref: str) -> Path:
        (tmp_path / folder).mkdir()
        s = Sheet().symbol("R", "R1", 50, 50)
        for i, (x, y, value) in enumerate(((50, 46.19, "VCC"), (90, 50, "VDD"))):
            s.symbol("VCC", ref.format(i), x, y, value=value, more=more.replace("PIN", s.uuid()))
        return s.write(tmp_path / folder)

    known = sheet("a", '(pin "1" (uuid "PIN"))', "#PWR0{}")
    assert erc_delta(known, sheet("b", "", "#PWR1{}")) == {}
    assert erc_delta(known, sheet("c", "", "#PWR01")) == {}, "one reference for all"
    assert erc_delta(known, sheet("d", f'(pin "1" (uuid "{SAME}"))', "#PWR01")) == {}, "and one uuid"


@needs_kicad
def test_stacked_pins(tmp_path: Path) -> None:
    def sheet(folder: str, *numbers: str) -> Path:
        (tmp_path / folder).mkdir()
        ic = lib("IC", rect(-2, -2, 2, 2), "".join(pin(n, -3.81, 0, 0, "power_in") for n in numbers))
        return Sheet().symbol("IC", "U1", 60, 50).symbol("R", "R1", 56.19, 53.81).write(tmp_path / folder, ic, R)

    stacked, single = sheet("a", "[1-3]"), sheet("b", "3", "2", "1")
    assert erc_delta(stacked, single) == erc_delta(single, stacked) == {}
    assert erc_delta(stacked, sheet("c", "[1,2-3]")) == {}


@needs_kicad
def test_sheet_file_used_twice_against_two_files(tmp_path: Path) -> None:
    """KiCad's ERC names U2 on both uses of the shared file."""
    block = "00000000-0000-4000-8000-00000000ddd"

    def project(folder: str, files: tuple[str, str]) -> Path:
        (tmp_path / folder).mkdir()
        root = Sheet()
        for i, file in enumerate(files):
            root.add(f'(sheet (at {50 + 40 * i} 20) (size 20 15) (uuid "{block}{i}") ' + field("Sheetname", f"s{i}", 0, 0)
                     + field("Sheetfile", f"{file}.kicad_sch", 0, 0) + f' (instances (project "t" (path "/{ROOT}" (page "{i + 2}")))))')
            uses = [k for k in (0, 1) if files[k] == file]
            path = Sheet(file, f"00000000-0000-4000-8000-00000000bbb{uses[0]}").symbol("IN", "U9", 50, 60).write(
                tmp_path / folder, IN)
            here = " ".join(f'(path "/{ROOT}/{block}{k}" (reference "U{k + 1}") (unit 1))' for k in uses)
            path.write_text(re.sub(r'\(project "[^"]*" \(path "[^"]*" \(reference "U9"\) \(unit 1\)\)', f'(project "t" {here}',
                                   path.read_text(encoding="utf-8")), encoding="utf-8")
        return root.write(tmp_path / folder)

    twice, apart = project("a", ("c", "c")), project("b", ("c", "d"))
    assert erc_delta(twice, apart) == erc_delta(apart, twice) == {}
    named = [i["items"][0].split()[1] for i in run_cli("measure", twice)[1]["erc"]["detail"] if i["type"] == "pin_not_driven"]
    assert sorted(named) == ["U1", "U2"]


@needs_kicad
def test_one_uuid_for_all_symbols_hides_no_text(kicad: sc.KiCad, tmp_path: Path) -> None:
    s = Sheet().symbol("R", "R1", 50, 50).symbol("R", "R2", 80, 50, fields=field("Reference", "R2", 49, 50))
    assert counts(kicad, s, tmp_path) == {"text_body": 1}
    s.nodes = [re.sub(r'\(uuid "[^"]*"\)', f'(uuid "{SAME}")', n) for n in s.nodes]
    assert counts(kicad, s, tmp_path) == {"text_body": 1}


def run_cli(*args: object) -> tuple[int, dict]:
    done = subprocess.run([sys.executable, sc.__file__, *map(str, args)], capture_output=True, text=True, check=False)
    return done.returncode, json.loads(done.stdout)


def divider(folder: Path, name: str = "t", lower: str = "OUT", extra: bool = False) -> Path:
    """R1 over R2, joined by two labels; the outer pins are open."""
    folder.mkdir(exist_ok=True)
    sheet = Sheet(name).symbol("R", "R1", 50, 50).symbol("R", "R2", 80, 50)
    sheet.wire(50, 53.81, 60, 53.81).label("OUT", 55, 53.81).wire(80, 46.19, 90, 46.19).label(lower, 85, 46.19)
    if extra:
        sheet.symbol("OUT", "U1", 20, 80).symbol("OUT", "U2", 20, 90).wire(22.27, 80, 22.27, 90)
    return sheet.write(folder)


@needs_kicad
def test_compare_end_to_end(tmp_path: Path) -> None:
    good = divider(tmp_path / "a")
    (tmp_path / "a" / "t.kicad_pro").write_text(json.dumps({"erc": {"rule_severities": {"pin_not_connected": "ignore"}}}))
    before = sorted(p.name for p in (tmp_path / "a").iterdir())
    code, same = run_cli("compare", good, good)
    assert code == 0
    assert same["netlist"]["equivalent"]
    assert same["erc"]["original"]["pin_not_connected"] == 2, "a silenced rule must still be seen"
    assert same["erc"]["new_errors"] == same["erc"]["new_warnings"] == 0
    assert not any(same["drawing"]["delta"].values())
    assert before == sorted(p.name for p in (tmp_path / "a").iterdir()), "nothing dropped beside the input"
    code, cut = run_cli("compare", good, divider(tmp_path / "b", lower="OTHER"))
    assert (code, cut["netlist"]["opens"], cut["netlist"]["equivalent"]) == (0, 1, False)
    code, clash = run_cli("compare", good, divider(tmp_path / "c", extra=True))
    assert clash["netlist"]["parts_extra"] == ["U1", "U2"]
    assert clash["erc"]["new_errors"] >= 1
    code, named = run_cli("compare", good, divider(tmp_path / "d", name="other"))
    assert (code, named["netlist"]["equivalent"]) == (0, True), "the project's name does not matter"


@needs_kicad
def test_hierarchy_and_split_wire_against_kicad(kicad: sc.KiCad, tmp_path: Path) -> None:
    """A wire end on the middle of a wire is open in KiCad and two nets here; a dot joins both."""
    for dotted in (False, True):
        sheet = Sheet().symbol("R", "R1", 50, 50).symbol("R", "R2", 80, 50).symbol("R", "R3", 65, 40)
        sheet.wire(50, 46.19, 80, 46.19).wire(65, 43.81, 65, 46.19)
        if dotted:
            sheet.dot(65, 46.19)
        project = sc.load_project(sheet.write(tmp_path))
        nets = sc.read_netlist(kicad, kicad.stage(project, neutral=False), project).nets
        assert any(pins == {"R1.1", "R2.1", "R3.2"} for _, pins in nets) == dotted
        runs = sc.wire_runs(next(iter(sc.read_drawings(kicad, project).values())))
        assert (len({r.net for r in runs}) == 1) == dotted


# ---------------------------------------------------------------- a check that cannot be made

def all_unchecked(result: dict) -> bool:
    return all(not part["checked"] and part["why"] and len(part) == 2 for part in result.values())


@needs_kicad
@pytest.mark.parametrize("damage", ["cut", "missing", "no_child", "other"])
def test_broken_candidate_is_never_zero(damage: str, tmp_path: Path) -> None:
    good, bad = divider(tmp_path / "a"), divider(tmp_path / "b")
    text = bad.read_text(encoding="utf-8")
    if damage == "cut":
        bad.write_text(text[: len(text) // 2], encoding="utf-8")
    elif damage == "missing":
        bad.unlink()
    elif damage == "other":
        bad.write_text("(kicad_pcb)", encoding="utf-8")
    else:
        Sheet().add('(sheet (at 50 20) (size 20 15) (uuid "UUID")' + field("Sheetname", "x", 0, 0)
                    + field("Sheetfile", "gone.kicad_sch", 0, 0) + ")").write(tmp_path / "b")
    code, result = run_cli("compare", good, bad)
    assert code != 0
    assert all_unchecked(result)


@needs_kicad
def test_sub_sheet_that_kicad_cannot_load(tmp_path: Path) -> None:
    """KiCad leaves the sheet out and exits with 0, even where no part goes missing with it."""
    child = Sheet("child", "00000000-0000-4000-8000-00000000bbbb", f"/{ROOT}/BLOCK").label("X", 50, 50).write(tmp_path)
    root = Sheet().symbol("R", "R1", 50, 50).add('(sheet (at 90 20) (size 20 15) (uuid "BLOCK")' + field("Sheetname", "x", 0, 0)
                                                 + field("Sheetfile", "child.kicad_sch", 0, 0) + ")").write(tmp_path)
    assert run_cli("compare", root, root)[0] == 0
    child.write_text(child.read_text(encoding="utf-8").replace("(paper", "(wibble 3) (paper"), encoding="utf-8")
    code, result = run_cli("compare", root, root)
    assert code != 0
    assert all_unchecked(result)
    assert "child.kicad_sch" in result["erc"]["why"]


@pytest.mark.parametrize(("script", "why"), [
    ("sleep 5", "timed out"), ("echo no good >&2; exit 3", "exit 3: no good"), ("exit 0", "exit 0")])
def test_failing_kicad_is_never_zero(script: str, why: str, tmp_path: Path) -> None:
    fake = tmp_path / "kicad-cli"
    fake.write_text(f"#!/bin/sh\n{script}\n")
    fake.chmod(0o755)
    sheet = divider(tmp_path / "a")
    code, result = run_cli("--kicad-cli", fake, "--timeout", 0.5, "compare", sheet, sheet)
    assert code != 0
    assert all_unchecked(result)
    assert why in result["netlist"]["why"]
    code, result = run_cli("--kicad-cli", tmp_path / "none", "measure", sheet)
    assert code != 0
    assert all_unchecked(result)
