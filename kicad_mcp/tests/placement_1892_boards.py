"""Shared board builders for the SR-1892 placement-tool tests.

Two sources, both real:

* the six agent placements recorded by SR-1883
  (``experiments/placement_oracle_1883/data/arms/*/final.place.json``) built
  through the MCP's own path — every part a locked ``fixed`` entry in
  ``.constraints.json``, ``build_project(schematic=False, place_board=True,
  generate_pours=True)``, exactly what ``build_board.py`` does;
* a hand-written toy board in BOTH net dialects (our emitter's ``(net N
  "name")`` table and KiCad 10's table-less ``(net "name")`` pads), small
  enough that every finding is one line of arithmetic.

Builds are cached per process: three test files share them.
"""
from __future__ import annotations

import functools
import json
import tempfile
import warnings
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SPEC_PATH = Path(__file__).parent / "fixtures" / "placement_1899" / "rp2040_min.json"
ARMS_DIR = REPO / "experiments" / "placement_oracle_1883" / "data" / "arms"
ARMS = ("blind_1", "blind_2", "blind_3", "oracle_1", "oracle_2", "oracle_3")


def spec() -> dict:
    return json.loads(SPEC_PATH.read_text())


def placement(arm: str) -> dict:
    return json.loads((ARMS_DIR / arm / "final.place.json").read_text())


@functools.cache
def _root() -> Path:
    return Path(tempfile.mkdtemp(prefix="placement_1892_"))


def build(place: dict, name: str) -> Path:
    """Build ``place`` (``{"board_mm", "parts": {ref: [x, y, rot]}}``) into an
    unrouted board and return the ``.kicad_pcb`` path."""
    from kicad_mcp.authoring import build_project
    out = _root() / name
    pcb = out / "rp2040_min.kicad_pcb"
    if pcb.exists():
        return pcb
    out.mkdir(parents=True, exist_ok=True)
    s = spec()
    s.setdefault("board", {})["size_mm"] = list(place["board_mm"])
    (out / "rp2040_min.constraints.json").write_text(json.dumps({
        "version": 1,
        "fixed": [{"ref": r, "x_mm": float(x), "y_mm": float(y), "rotation_deg": float(rot),
                   "lock": True} for r, (x, y, rot) in place["parts"].items()]}))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        build_project(s, out, project_name="rp2040_min", schematic=False, place_board=True,
                      place_intent=False, generate_pours=True)
    assert pcb.exists(), f"build of {name} wrote no board"
    return pcb


@functools.cache
def arm_board(arm: str) -> Path:
    return build(placement(arm), arm)


@functools.cache
def moved_board(arm: str, moves: tuple) -> Path:
    """``arm`` with ``moves`` = ``((ref, x, y, rot), ...)`` applied."""
    place = placement(arm)
    for ref, x, y, rot in moves:
        place["parts"][ref] = [x, y, rot]
    tag = "_".join(f"{r}{x:g}_{y:g}_{rot:g}" for r, x, y, rot in moves).replace(".", "p")
    return build(place, f"{arm}__{tag}")


@functools.cache
def tool_board() -> Path:
    """``place_board``'s SHELF-PACKED placement of the same circuit at the same
    64 x 36 outline — no agent, no constraints. This is the gross reference the
    SR-1892 checks were calibrated on (586 crossings), so it is built with
    ``pin_order="off"``: since SR-1917 the default arranges this board around
    U1's pin order and it no longer trips them (``test_pin_order_1917``). And
    with ``infer_decouples=False`` (SR-2866): since SR-2709 the default infers the
    U1 caps' ``decouples`` and seats them at U1, which is not the gross
    reference either."""
    from kicad_mcp.authoring import build_project
    from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig
    out = _root() / "tool"
    s = spec()
    s.setdefault("board", {})["size_mm"] = [64, 36]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        build_project(s, out, project_name="rp2040_min", schematic=False, place_board=True,
                      place_intent=False, generate_pours=True,
                      placer=BoardPlacerConfig(pin_order="off", infer_decouples=False))
    pcb = out / "rp2040_min.kicad_pcb"
    assert pcb.exists(), "place_board build wrote no board"
    return pcb


# --- the toy board --------------------------------------------------------

def _pad(num, x, y, w, h, net, dialect, ids, *, drill=None, rot=0.0):
    net_s = "" if not net else (f'(net {ids[net]} "{net}")' if dialect == "table"
                                else f'(net "{net}")')
    if drill:
        return (f'(pad "{num}" thru_hole circle (at {x} {y} {rot}) (size {w} {h}) '
                f'(drill {drill}) (layers "*.Cu" "*.Mask") {net_s})')
    return (f'(pad "{num}" smd rect (at {x} {y} {rot}) (size {w} {h}) '
            f'(layers "F.Cu" "F.Mask" "F.Paste") {net_s})')


def toy_board(parts: list[dict], *, dialect: str = "table", outline=(0, 0, 30, 20),
              zone_net: str | None = None) -> str:
    """A ``.kicad_pcb`` text. ``parts``: ``{"ref", "at": (x, y, rot), "crt": (x0, y0, x1,
    y1) local, "pads": [(num, x, y, w, h, net[, drill])]}``. ``dialect`` is
    ``"table"`` (net table + ids) or ``"kicad10"`` (name-only, no table)."""
    nets = sorted({p[5] for part in parts for p in part["pads"] if p[5]}
                  | ({zone_net} if zone_net else set()))
    ids = {n: i + 1 for i, n in enumerate(nets)}
    layers = ('(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user) '
              '(31 "F.CrtYd" user))')
    lines = ['(kicad_pcb (version 20241229) (generator "test")', layers]
    if dialect == "table":
        lines.append('(net 0 "")')
        lines.extend(f'(net {i} "{n}")' for n, i in ids.items())
    for part in parts:
        x, y, rot = part["at"]
        lines.append(f'(footprint "Toy:{part["ref"]}" (layer "F.Cu") (at {x} {y} {rot})')
        lines.append(f'(property "Reference" "{part["ref"]}" (at 0 0 0) (layer "F.SilkS"))')
        if part.get("crt"):
            c = part["crt"]
            lines.append(f'(fp_rect (start {c[0]} {c[1]}) (end {c[2]} {c[3]}) '
                         '(stroke (width 0.05) (type solid)) (layer "F.CrtYd"))')
        # SR-2779: a drawn outline as fp_line segments (a list of (x0, y0, x1, y1))
        for x0, y0, x1, y1 in part.get("crt_lines") or ():
            lines.append(f'(fp_line (start {x0} {y0}) (end {x1} {y1}) '
                         '(stroke (width 0.05) (type solid)) (layer "F.CrtYd"))')
        if part.get("crt_poly"):
            xy = " ".join(f"(xy {x} {y})" for x, y in part["crt_poly"])
            lines.append(f'(fp_poly (pts {xy}) (stroke (width 0.05) (type solid)) '
                         '(fill no) (layer "F.CrtYd"))')
        for pad in part["pads"]:
            num, px, py, w, h, net = pad[:6]
            lines.append(_pad(num, px, py, w, h, net, dialect, ids,
                              drill=pad[6] if len(pad) > 6 else None, rot=rot))
        lines.append(")")
    if outline is not None:
        lines.append(f'(gr_rect (start {outline[0]} {outline[1]}) (end {outline[2]} '
                     f'{outline[3]}) (stroke (width 0.1) (type solid)) (layer "Edge.Cuts"))')
    if zone_net:
        net_s = (f'(net {ids[zone_net]}) (net_name "{zone_net}")' if dialect == "table"
                 else f'(net "{zone_net}")')
        lines.append(f'(zone {net_s} (layer "B.Cu") (polygon (pts (xy 0 0) (xy 30 0) '
                     '(xy 30 20) (xy 0 20))))')
    lines.append(")")
    return "\n".join(lines) + "\n"


def chip(ref, x, y, rot=0.0, nets=("A", "B")) -> dict:
    """An 0603-like two-pad part: pads 0.9 x 0.95 at +-0.775, courtyard +-1.48 x +-0.73."""
    return {"ref": ref, "at": (x, y, rot), "crt": (-1.48, -0.73, 1.48, 0.73),
            "pads": [("1", -0.775, 0, 0.9, 0.95, nets[0]), ("2", 0.775, 0, 0.9, 0.95, nets[1])]}
