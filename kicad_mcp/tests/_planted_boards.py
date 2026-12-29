"""The clean boards of the planted-fault table (#857), and the plants that spoil one item.

Two are committed projects (``evals/fixtures/planted_defects``); ``package`` is one of them with
its fab files, exported once by KiCad. The others are drawn here, two pads and the copper
between them, so that the right answer can be worked out by hand; their fills are written out.
A plant is a function of the project folder.
"""
from __future__ import annotations

import functools
import re
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path

SEEDS = Path(__file__).resolve().parents[2] / "evals/fixtures/planted_defects"

NETS = {"SIG": 1, "GND": 2, "VCC": 3, "USB_DP": 4, "USB_DN": 5}
FULL = (1, 1, 59, 39)


# --- the drawn boards: 60 x 40 mm, 35 um copper, 0.2 mm of FR4 (er 4.4) -------------------------

def seg(x0: float, y0: float, x1: float, y1: float, width: float = 0.375, net: str = "SIG",
        layer: str = "F.Cu") -> str:
    return (f'\t(segment (start {x0} {y0}) (end {x1} {y1}) (width {width}) (layer "{layer}") '
            f'(net {NETS[net]}))\n')


def pour(net: str, *points: tuple[float, float], layer: str = "B.Cu") -> str:
    pts = " ".join(f"(xy {x} {y})" for x, y in points)
    return (f'\t(zone (net {NETS[net]}) (net_name "{net}") (layer "{layer}") (connect_pads yes '
            f"(clearance 0.2)) (min_thickness 0.2) (fill yes) (polygon (pts {pts})) "
            f'(filled_polygon (layer "{layer}") (pts {pts})))\n')


def box(x0: float, y0: float, x1: float, y1: float) -> list[tuple[float, float]]:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def pads(ref: str, x: float, *nets: tuple[str, float]) -> str:
    body = "".join(f'(pad "{i}" smd rect (at 0 {y - 20}) (size 0.3 0.3) (layers "F.Cu") '
                   f'(net {NETS[net]} "{net}"))' for i, (net, y) in enumerate(nets, 1))
    return (f'\t(footprint "t:{ref}" (layer "F.Cu") (at {x} 20) (property "Reference" "{ref}" '
            f'(at 0 -2 0) (layer "F.SilkS")) {body})\n')


def _drawn(*items: str) -> Callable[[Path], None]:
    def make(folder: Path) -> None:
        folder.mkdir(parents=True)
        nets = "".join(f'\t(net {i} "{n}")\n' for n, i in NETS.items())
        (folder / "b.kicad_pcb").write_text(
            '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6)) (paper "A4")\n'
            '\t(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))\n'
            '\t(setup (stackup (layer "F.Cu" (type "copper") (thickness 0.035)) (layer '
            '"dielectric 1" (type "core") (thickness 0.2) (material "FR4") (epsilon_r 4.4) '
            '(loss_tangent 0.02)) (layer "B.Cu" (type "copper") (thickness 0.035))))\n'
            f'\t(net 0 "")\n{nets}{"".join(items)}'
            '\t(gr_rect (start 0 0) (end 60 40) (stroke (width 0.05) (type default)) (fill no) '
            '(layer "Edge.Cuts"))\n)\n')
        (folder / "b.kicad_pro").write_text('{"meta": {"filename": "b.kicad_pro", "version": 3}}')
    return make


empty = _drawn()


def _neck(half: float) -> str:
    """Two 26 x 20 mm sheets of VCC joined by 4 mm of copper, ``2 * half`` wide."""
    a, b = 20 - half, 20 + half
    return pour("VCC", (2, 10), (28, 10), (28, a), (32, a), (32, 10), (58, 10), (58, 30), (32, 30),
                (32, b), (28, b), (28, 30), (2, 30), layer="F.Cu")


_ENDS = pads("J1", 5, ("SIG", 20)) + pads("U1", 55, ("SIG", 20))
_RAIL = pads("J1", 5, ("VCC", 20)) + pads("U1", 55, ("VCC", 20))
_PAIR = pads("J1", 5, ("USB_DP", 19.8), ("USB_DN", 20.2)) + pads(
    "U1", 55, ("USB_DP", 19.8), ("USB_DN", 20.2))
_DP, _DN = seg(5, 19.8, 55, 19.8, 0.2, "USB_DP"), seg(5, 20.2, 55, 20.2, 0.2, "USB_DN")
_GND = pour("GND", *box(*FULL))


def _seed(name: str) -> Callable[[Path], None]:
    return lambda folder: shutil.copytree(SEEDS / name / "project", folder)


def _mcu_with_paste(folder: Path) -> None:
    """The seed board's layer table has no paste layers, a finding of its own; here it has."""
    _seed("mcu_blink_swd")(folder)
    edit(folder, '\t\t(3 "B.Mask" user)\n',
         '\t\t(3 "B.Mask" user)\n\t\t(13 "F.Paste" user)\n\t\t(15 "B.Paste" user)\n')


@functools.cache
def _exported() -> Path:
    from silkrein.fab.manufacturing import export_fab_package
    folder = Path(tempfile.mkdtemp(prefix="planted_package_")) / "p"
    _mcu_with_paste(folder)
    got = export_fab_package(folder, folder / "fab", include_3d=False,
                             bom_variants=["raw", "jlcpcb"], pos_variants=["jlcpcb"])
    assert got.errors == []
    return folder


BOARDS: dict[str, Callable[[Path], None]] = {
    "mcu": _mcu_with_paste,
    "package": lambda folder: shutil.copytree(_exported(), folder),    # mcu, and its fab files
    "buck": _seed("buck_5v_2a"),
    "line": _drawn(_ENDS, seg(5, 20, 55, 20), _GND),            # 50 ohm over a whole plane
    "rail": _drawn(_RAIL, _neck(9), seg(5, 20, 6, 20, 2, "VCC")),   # a pour, and a short stub
    "pair": _drawn(_PAIR, _DP, _DN, _GND),
}


# --- reading and changing a board ---------------------------------------------------------------

def pcb_of(folder: Path) -> Path:
    return next(folder.glob("*.kicad_pcb"))


def edit(folder: Path, old: str, new: str, *, suffix: str = "kicad_pcb") -> None:
    path = next(folder.glob(f"*.{suffix}"))
    text = path.read_text()
    assert text.count(old) == 1, f"{text.count(old)} times in {path.name}: {old[:80]!r}"
    path.write_text(text.replace(old, new))


def items(text: str) -> list[str]:
    """The top-level items of a board, as KiCad or :func:`_drawn` writes them."""
    return re.findall(r"(?ms)^\t\([^\n]*\)\n|^\t\(.*?^\t\)\n", text)


def label(item: str) -> str:
    """What an item is, for the check that a plant changed this and nothing else."""
    kind = re.match(r"\t\((\w+)", item)[1]
    ref = re.search(r'"Reference" "([^"]+)"', item)
    net = re.search(r'\(net_name "([^"]+)"\)|\(net "([^"]+)"\)|\(net (\d+)\)', item)
    if ref:
        return f"{kind} {ref[1]}"
    if not net:
        return kind
    names = {str(i): n for n, i in NETS.items()}
    return f"{kind} {net[1] or net[2] or names[net[3]]}"


def changed(before: Path, after: Path) -> set[str]:
    """The items of the board that differ, and the names of the other files that do."""
    out: set[str] = set()
    for path in {p.relative_to(d) for d in (before, after) for p in d.rglob("*") if p.is_file()}:
        old, new = (d / path for d in (before, after))
        if old.exists() and new.exists() and old.read_bytes() == new.read_bytes():
            continue
        if path.suffix != ".kicad_pcb" or not (old.exists() and new.exists()):
            out.add(path.name)
            continue
        a, b = items(old.read_text()), items(new.read_text())
        rest_a, rest_b = (re.sub(r"\s", "", t) for t in (
            _without(old.read_text(), a), _without(new.read_text(), b)))
        assert rest_a == rest_b, "a plant changed the board outside its top-level items"
        out |= {label(i) for i in a if i not in b} | {label(i) for i in b if i not in a}
    return out


def _without(text: str, parts: list[str]) -> str:
    for part in parts:
        text = text.replace(part, "", 1)
    return text


def on_item(want: str, change: Callable[[str], str]) -> Callable[[Path], None]:
    """A plant that rewrites every item labelled ``want``; an empty result deletes it."""
    def plant(folder: Path) -> None:
        text = pcb_of(folder).read_text()
        hit = [i for i in items(text) if label(i) == want]
        assert hit, f"no {want}"
        for item in hit:
            text = text.replace(item, change(item))
        pcb_of(folder).write_text(text)
    return plant


def put(old: str, *new: str) -> Callable[[Path], None]:
    """A plant that puts other copper in the place of one drawn item."""
    return lambda folder: edit(folder, old, "".join(new))


def swap_nets(a: str, b: str) -> Callable[[Path], None]:
    """Two nets exchanged over the whole board: it stays right by itself, and is not the
    schematic's any more."""
    def plant(folder: Path) -> None:
        other = {a: b, b: a}
        text, n = re.subn(rf'\(net "({a}|{b})"\)', lambda m: f'(net "{other[m[1]]}")',
                          pcb_of(folder).read_text())
        assert n
        pcb_of(folder).write_text(text)
    return plant


def turn_silk(*, y: bool) -> Callable[[str], str]:
    """A footprint's silkscreen turned by half a turn; with ``y=False`` mirrored left to right."""
    def point(m: re.Match) -> str:
        return f"({m[1]} {-float(m[2]):g} {-float(m[3]) if y else float(m[3]):g})"

    def graphic(m: re.Match) -> str:
        return re.sub(r"\((start|end|mid|xy|center) (\S+) ([^)]+)\)", point, m[0]
                      ) if "SilkS" in m[0] else m[0]
    return lambda item: re.sub(r"(?ms)^\t\t\(fp_\w+.*?^\t\t\)\n", graphic, item)
