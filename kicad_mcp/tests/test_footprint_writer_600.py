"""Our own footprint writer, in place of a GPL library (#600)."""
from __future__ import annotations

import ast
import re
import shutil
import subprocess
import sys

import pytest
import tomllib
from silkroute.core import sexpr
from silkroute.parts.footprints.parse import parse_kicad_mod
from silkroute.parts.footprints.writer import (
    Circle,
    Footprint,
    Line,
    Pad,
    Polygon,
    Text,
    number,
    pad_row,
    poly_lines,
    rect_lines,
)

from tests.util.product_tree import REPO, product_files

#: Libraries whose licence would cover the whole program if it imported them. The second is
#: used, by a program of its own.
COPYLEFT = {"KicadModTree", "easyeda2kicad"}
OWN_PROGRAM = "footprints/easyeda_process.py"

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not installed")


def _smd(label: str = "1", **more) -> Pad:
    return Pad(**{"number": label, "type": Pad.TYPE_SMT, "shape": Pad.SHAPE_RECT, "at": [1, 2],
                  "size": [0.6, 1.2], "layers": Pad.LAYERS_SMT, **more})


def _everything() -> Footprint:
    fp = Footprint('odd "name"', description='a \\ and a "quote"', tags="x y", attribute="smd")
    fp.append(Text("reference", "REF**", [0, -3], "F.SilkS"))
    fp.append(Text("value", "v", [0, 3], "F.Fab"))
    fp.append(Text("user", "${REFERENCE}", [0, 0], "F.Fab", 90, [0.5, 0.5], 0.08))
    fp.extend(rect_lines([-2, -2], [2, 2], layer="F.CrtYd", width=0.05))
    fp.extend(poly_lines([(0, 0), (1, 0), (1, 1)], layer="F.Fab", width=0.1))
    fp.append(Polygon([(0, 0), (1, 0), (1, 1)], "F.SilkS", 0.12))
    fp.append(Circle([1, 2], 0.1, "F.SilkS", 0.12))
    fp.append(_smd(shape="roundrect", kicad_property="pad_prop_heatsink"))
    fp.append(_smd("1E10", shape="circle", size=0.4, at=[3, 0], solder_mask_margin=-0.05))
    fp.append(_smd("7", shape="custom", size=[0.2, 0.2], at=[5, 5],
                   primitives=[Polygon([(0, 0), (1, 0), (1, 1)])]))
    fp.append(Pad("SH", Pad.TYPE_THT, "oval", [0, 5], [1, 2], Pad.LAYERS_THT, drill=[0.5, 1.5]))
    fp.append(Pad("", Pad.TYPE_NPTH, "circle", [0, 8], 1, Pad.LAYERS_THT, drill=1))
    fp.zones.append('(zone (layers "F.Cu") (name "k") (hatch full 0.508) (connect_pads '
                    "(clearance 0)) (min_thickness 0.254) (keepout (tracks not_allowed) "
                    "(vias allowed) (pads allowed) (copperpour allowed) (footprints allowed)) "
                    "(polygon (pts (xy 0 0) (xy 1 0) (xy 1 1))))")
    return fp


def _pads(path) -> list[tuple]:
    return sorted((p.number, p.pad_type, p.shape, p.position_mm, p.size_mm, p.drill_mm or 0.0,
                   tuple(sorted(p.layers))) for p in parse_kicad_mod(path).pads)


def test_the_file_reads_back(tmp_path):
    path = _everything().write(tmp_path / "x.kicad_mod")
    pads = {p.number: p for p in parse_kicad_mod(path).pads}
    assert set(pads) == {"1", "1E10", "7", "SH", ""}
    assert pads["1"].size_mm == (0.6, 1.2)
    tree = sexpr.loads(path.read_text(encoding="utf-8"))
    assert str(tree[1]) == 'odd "name"'
    assert sexpr.value_of(tree, "descr") == 'a \\ and a "quote"'


def test_one_part_always_gives_the_same_file():
    assert _everything().text() == _everything().text()
    assert "uuid" not in _everything().text()


@needs_cli
def test_kicad_loads_all_of_it_and_moves_nothing(tmp_path):
    lib = tmp_path / "a.pretty"
    lib.mkdir()
    path = _everything().write(lib / "x.kicad_mod")
    before = _pads(path)
    done = subprocess.run(["kicad-cli", "fp", "upgrade", "--force", str(lib)],
                          capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    saved = path.read_text(encoding="utf-8")
    assert '(generator "pcbnew")' in saved
    assert _pads(path) == before
    kept = {"fp_line": 6, "fp_circle": 1, "fp_poly": 1, "gr_poly": 1, "zone": 1, "fp_text": 1,
            "drill oval": 1, "pad_prop_heatsink": 1, "solder_mask_margin -0.05": 1}
    assert {word: len(re.findall(rf"\({word}\b|property {word}\b", saved)) for word in kept} == kept


@pytest.mark.parametrize(("value", "text"), [
    (0, "0"), (-0.0, "0"), (-1e-9, "0"), (1.5, "1.5"), (10, "10"), (1.123456789, "1.123457"),
    (-2.54, "-2.54"), (100.0, "100"), (1e-5, "0.00001")])
def test_numbers_as_kicad_writes_them(value, text):
    assert number(value) == text


@pytest.mark.parametrize(("size", "ratio"), [
    ([1.0, 2.0], "0.25"), ([0.6, 0.8], "0.25"), ([2.0, 3.0], "0.125")])
def test_a_corner_is_at_most_a_quarter_millimetre(size, ratio):
    assert f"(roundrect_rratio {ratio})" in _smd(shape="roundrect", size=size).text()


@pytest.mark.parametrize("wrong", [
    {"size": [0, 1]}, {"shape": "blob"}, {"drill": 0.5}, {"type": Pad.TYPE_THT}])
def test_a_pad_that_cannot_be_made_is_refused(wrong):
    with pytest.raises(ValueError, match="pad '1'"):
        _smd(**wrong)


def test_a_square_oval_is_a_circle():
    assert _smd(shape="oval", size=[1, 1]).shape == "circle"
    assert _smd(shape="oval", size=[1, 2]).shape == "oval"


@pytest.mark.parametrize(("kind", "first", "shapes"), [
    (Pad.TYPE_THT, 1, ["roundrect", "circle", "circle"]),
    (Pad.TYPE_THT, 2, ["circle"] * 3), (Pad.TYPE_SMT, 1, ["circle"] * 3)])
def test_a_row_of_pads(kind, first, shapes):
    drill = {"drill": 0.6} if kind == Pad.TYPE_THT else {}
    row = pad_row(3, first, start=[1, 0], step=[0, 2.54], shape="circle", type=kind,
                  size=[1, 1], layers=["*.Cu"], **drill)
    assert [p.shape for p in row] == shapes
    assert [p.number for p in row] == [str(first + i) for i in range(3)]
    assert [tuple(p.at) for p in row] == [(1, 0), (1, 2.54), (1, 5.08)]


def test_a_rectangle_is_four_lines_that_close():
    lines = rect_lines([0, 0], [2, 1], layer="F.Fab", width=0.1)
    assert all(isinstance(n, Line) for n in lines)
    assert len(lines) == 4
    assert all(a.end == b.start for a, b in zip(lines, [*lines[1:], lines[0]], strict=True))


def _imports(source: str) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found.add(node.module.split(".")[0])
    return found


def test_product_code_imports_no_copyleft_library():
    files = product_files()
    assert OWN_PROGRAM in files
    found = {name: sorted(bad) for name, path in files.items() if name != OWN_PROGRAM
             and (bad := _imports(path.read_text(encoding="utf-8")) & COPYLEFT)}
    assert not found


def test_the_easyeda_program_stands_alone():
    """It shares no code with SilkRoute, and no module of SilkRoute loads it."""
    files = product_files()
    source = files[OWN_PROGRAM].read_text(encoding="utf-8")
    assert _imports(source) <= {*sys.stdlib_module_names, "easyeda2kicad"}
    assert "from ." not in source
    loads = re.compile(r"^\s*(from|import)\b.*\beasyeda_process\b", re.MULTILINE)
    assert not [name for name, path in files.items()
                if loads.search(path.read_text(encoding="utf-8"))]


def test_no_install_needs_a_copyleft_library():
    """Only the optional ``lcsc`` extra brings one."""
    needed = set()
    for path in [REPO / "kicad_mcp/pyproject.toml", *REPO.glob("packages/*/pyproject.toml")]:
        needed |= {re.split(r"[\s<>=!~;\[]", r, maxsplit=1)[0].lower() for r in
                   tomllib.loads(path.read_text(encoding="utf-8"))["project"]["dependencies"]}
    assert "networkx" in needed
    assert not needed & {name.lower() for name in COPYLEFT}
