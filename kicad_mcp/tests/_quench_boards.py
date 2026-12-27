"""Small boards written out by hand, for the placement repair tests (#908)."""
from __future__ import annotations

from pathlib import Path

SMD = '"F.Cu" "F.Paste" "F.Mask"'
THT = '"*.Cu" "*.Mask"'


def pad(n, x, y, net, *, size=0.6, angle=0.0, layers=SMD, drill=None):
    kind = "smd" if drill is None else "thru_hole"
    hole = "" if drill is None else f" (drill {drill})"
    turn = f" {angle:g}" if angle else ""
    return (f'\t\t(pad "{n}" {kind} rect (at {x} {y}{turn}) (size {size} {size}){hole}'
            f' (layers {layers}) (net "{net}"))\n')


def part(ref, x, y, nets, *, rot=0.0, name="lib:R", side="F", extra="", pads=None, body=(1.2, 0.6)):
    """Two pads 1.6 mm apart along the part's own x; a drawn courtyard ``body`` half-sizes."""
    pads = pads or [(-0.8, 0.0), (0.8, 0.0)]
    turn = f" {rot:g}" if rot else ""
    w, h = body
    text = "".join(pad(i + 1, px, py, net, angle=rot,
                        layers=SMD if side == "F" else SMD.replace("F.", "B."))
                   for i, ((px, py), net) in enumerate(zip(pads, nets, strict=True)))
    return (f'\t(footprint "{name}"\n\t\t(layer "{side}.Cu")\n\t\t(at {x} {y}{turn})\n'
            f'\t\t(property "Reference" "{ref}" (at 0 -1{turn}) (layer "{side}.SilkS"))\n'
            f'\t\t(fp_rect (start {-w} {-h}) (end {w} {h}) (stroke (width 0.05) (type solid))'
            f' (fill none) (layer "{side}.CrtYd"))\n{extra}{text}\t)\n')


def board(tmp_path: Path, *parts, size=(20, 20), extra="") -> Path:
    pcb = tmp_path / "b.kicad_pcb"
    w, h = size
    pcb.write_text(
        '(kicad_pcb\n\t(version 20241229)\n\t(generator "test")\n\t(general (thickness 1.6))\n'
        '\t(layers\n\t\t(0 "F.Cu" signal)\n\t\t(2 "B.Cu" signal)\n\t\t(25 "Edge.Cuts" user)\n\t)\n'
        f'\t(gr_rect (start 0 0) (end {w} {h}) (stroke (width 0.05) (type solid)) (fill none)'
        f' (layer "Edge.Cuts"))\n{extra}{"".join(parts)})\n')
    return pcb
