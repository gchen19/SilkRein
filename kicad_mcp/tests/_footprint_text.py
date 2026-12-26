"""Small ``.kicad_mod`` / ``.kicad_sym`` texts for the footprint checks (#575)."""
from __future__ import annotations

from pathlib import Path

SMD = '"F.Cu" "F.Mask" "F.Paste"'
THT = '"*.Cu" "*.Mask"'


def pad(number: str, x: float, y: float, w: float, h: float, *, angle: float = 0,
        kind: str = "smd rect", layers: str = SMD, extra: str = "") -> str:
    turn = f" {angle}" if angle else ""
    return (f'(pad "{number}" {kind} (at {x:g} {y:g}{turn}) (size {w:g} {h:g}) '
            f'(layers {layers}) {extra})')


def box(layer: str, w: float, h: float, *, dx: float = 0) -> str:
    return (f'(fp_rect (start {dx - w / 2:g} {-h / 2:g}) (end {dx + w / 2:g} {h / 2:g}) '
            f'(stroke (width 0.05) (type solid)) (fill no) (layer "{layer}"))')


def footprint(name: str, pads: list[str], *drawn: str, attr: str = "smd") -> str:
    return "\n".join([f'(footprint "{name}" (version 20241229) (generator "test")',
                      f'(layer "F.Cu") (attr {attr})', *pads, *drawn, ")"])


def dual_row(name: str, pins: int, pitch: float, span: float, land: tuple[float, float],
             body: tuple[float, float], *, numbers: dict[int, str] | None = None,
             body_dx: float = 0, layers: str = SMD, kind: str = "smd rect",
             drill: float | None = None, more: tuple[str, ...] = (),
             leave_out: frozenset[int] = frozenset(), angle: float = 0) -> str:
    """A two-row package seen from above, pin 1 top left, counting anticlockwise."""
    half = pins // 2
    extra = f"(drill {drill:g})" if drill else ""
    pads = []
    for i in range(1, pins + 1):
        row = i - 1 if i <= half else pins - i
        x = -span / 2 if i <= half else span / 2
        if i not in leave_out:
            pads.append(pad((numbers or {}).get(i, str(i)), x, (row - (half - 1) / 2) * pitch,
                            *land, angle=angle, layers=layers, kind=kind, extra=extra))
    w, h = body
    return footprint(name, [*pads, *more], box("F.Fab", w, h, dx=body_dx),
                     box("F.CrtYd", span + land[0] + 0.5, h + 0.5),
                     attr="through_hole" if drill else "smd")


SOIC8 = "SOIC-8_3.9x4.9mm_P1.27mm"
DIP8 = "DIP-8_W7.62mm"


def soic8(name: str = SOIC8, **change: object) -> str:
    args = {"pins": 8, "pitch": 1.27, "span": 4.95, "land": (1.95, 0.6), "body": (3.9, 4.9),
            **change}
    return dual_row(name, **args)


def dip8(name: str = DIP8, **change: object) -> str:
    args = {"pins": 8, "pitch": 2.54, "span": 7.62, "land": (1.6, 1.6), "body": (6.35, 9.27),
            "layers": THT, "kind": "thru_hole circle", "drill": 0.8, **change}
    return dual_row(name, **args)


def symbol(path: Path, pins: list[str], *, types: dict[str, str] | None = None) -> Path:
    """A symbol library whose pins carry the given numbers."""
    drawn = "\n".join(
        f'(pin {(types or {}).get(n, "passive")} line (at 0 {-2.54 * i:g} 0) (length 2.54) '
        f'(name "P{n}" (effects (font (size 1.27 1.27)))) '
        f'(number "{n}" (effects (font (size 1.27 1.27)))))' for i, n in enumerate(pins))
    path.write_text('(kicad_symbol_lib (version 20241209) (generator "test")\n'
                    f'(symbol "X" (property "Reference" "U" (at 0 0 0))\n'
                    f'(symbol "X_1_1"\n{drawn})))')
    return path


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path
