"""An :mod:`.antenna_kit_geometry` drawing as the ``.kicad_pcb`` that is solved and built.

One file for the quick solver, the openEMS gate and the fab, in the shape every synthesized
antenna here has: the radiator is footprint ``AE1`` (filled copper without a net, its pads
tied so that DRC does not call an inverted-F a short), the feed line and the ground are
board copper with nets, a rule area keeps every pour off the radiator, and the port the
antenna was solved at travels on the footprint.
"""
from __future__ import annotations

import uuid
from pathlib import Path

from silkrein.core import sexpr

from .antenna_kit_geometry import (
    DRILL_MM,
    GAP_MM,
    MIN_WIDTH_MM,
    VIA_MM,
    Drawing,
    Shape,
    stroke_outline,
)

__all__ = ["ANTENNA_REF", "write_kit_board"]

ANTENNA_REF = "AE1"
_NS = uuid.UUID("7c000000-0000-0000-0000-000000001085")
#: Ground under this area, a via's landing, is drawn as copper and not poured.
_POUR_MM2 = 20.0
_FEED, _GND = 1, 2
_NET = {"feed": (_FEED, "RF_ANT"), "ground": (_GND, "GND")}


def _u(tag: str) -> str:
    return str(uuid.uuid5(_NS, tag))


def _pts(pts: tuple) -> str:
    return " ".join(f"(xy {x:.7g} {y:.7g})" for x, y in pts)


def _box(r: tuple) -> tuple:
    x0, y0, x1, y1 = r
    return (x0, y0), (x1, y0), (x1, y1), (x0, y1)


def _area(s: Shape) -> float:
    e = zip(s.pts, (*s.pts[1:], s.pts[0]), strict=True)
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in e)) / 2


def _prop(name: str, value: str, at: str = "0 0 0", *, hide: bool = True) -> str:
    return (f'\t\t(property {sexpr.quote(name)} {sexpr.quote(value)} (at {at}) (layer "F.Fab")'
            + (" (hide yes)" if hide else "") + f' (uuid "{_u("prop/" + name)}") '
            "(effects (font (size 1 1) (thickness 0.15))))")


def _port_props(port: dict) -> list[tuple[str, str]]:
    if "gap_mm" in port:
        return [("Antenna_GapPort_At_mm", f"{port['at'][0]:.6g} {port['at'][1]:.6g}"),
                ("Antenna_GapPort_Gap_mm", f"{port['gap_mm']:g}"),
                ("Antenna_GapPort_Width_mm", f"{port['width_mm']:g}"),
                ("Antenna_GapPort_Direction", port["direction"])]
    from .ifa_result_view import port_properties
    return port_properties(port)


def _pads(d: Drawing) -> list[tuple[str, str]]:
    """``(number, line)`` of each pad. Every pad has a number of its own: the exporter leaves a
    second pad of one number out of the model. The first one to the feed is 1."""
    out: list[tuple[str, str]] = []
    joins = sorted(d.of("pad"), key=lambda p: p.net != "feed")
    for p in joins:
        x0, y0, x1, y1 = p.box
        n, (net_id, net) = len(out) + 1, _NET[p.net]
        out.append((str(n), (
            f'\t\t(pad {sexpr.quote(str(n))} smd rect (at {(x0 + x1) / 2:.6g} {(y0 + y1) / 2:.6g}) '
            f'(size {x1 - x0:.6g} {y1 - y0:.6g}) (layers "{p.layer}") '
            f'(net {net_id} {sexpr.quote(net)}) (zone_connect 2) (uuid "{_u(f"pad{n}")}"))')))
    for i, v in enumerate(v for v in d.vias if v["net"] == "radiator"):
        # each on its own net: copper without a net does not count as a connection
        n = len(out) + 1
        out.append((str(n), (
            f'\t\t(pad {sexpr.quote(str(n))} thru_hole circle '
            f'(at {v["at"][0]:.6g} {v["at"][1]:.6g}) (size {VIA_MM} {VIA_MM}) '
            f'(drill {DRILL_MM}) (layers "F.Cu" "B.Cu") '
            f'(net {3 + i} "ANT_{i + 1}") (uuid "{_u(f"pad{n}")}"))')))
    return out


def _radiator(d: Drawing) -> list[tuple[str, tuple]]:
    """``(layer, outline)`` of each piece: a path whole, where its legs make one outline."""
    out = []
    for item in dict.fromkeys(s.item for s in d.of("radiator")):
        legs = [s for s in d.of("radiator") if s.item == item]
        whole = stroke_outline(legs)
        out += [(legs[0].layer, whole)] if whole else [(s.layer, s.pts) for s in legs]
    return out


def _footprint(d: Drawing, f0_hz: float, name: str, source: str) -> list[str]:
    sub, (w, _l) = d.substrate, d.board_mm
    pads = _pads(d)
    tied = ",".join(n for n, _line in pads)
    props = [("Antenna_Structure", name), ("Antenna_Design_F0_Hz", f"{f0_hz:.0f}"),
             ("Antenna_Ref_Board_mm", f"{sub['thickness_mm'] + 2 * sub['copper_mm']:.4g}"),
             ("Antenna_Ref_Dielectric_mm", f"{sub['thickness_mm']:g}"),
             ("Antenna_Ref_Eps_R", f"{sub['eps_r']:g}"), ("Antenna_Ref_Stackup", "2-layer"),
             ("Antenna_Ref_Source", source), *_port_props(d.port)]
    return [
        f'\t(footprint "silkrein:Antenna_kit_{f0_hz / 1e6:.0f}MHz"', '\t\t(layer "F.Cu")',
        f'\t\t(uuid "{_u("antenna")}")', "\t\t(at 0 0)",
        "\t\t(attr exclude_from_pos_files exclude_from_bom allow_missing_courtyard)",
        *([f'\t\t(net_tie_pad_groups "{tied}")'] if tied else []),
        _prop("Reference", ANTENNA_REF, f"{w / 2:g} -1.5 0", hide=False),
        _prop("Value", f"{name} {f0_hz / 1e6:.0f} MHz", f"{w / 2:g} -3 0", hide=False),
        *[_prop(k, v) for k, v in props],
        *[(f'\t\t(fp_poly (pts {_pts(pts)}) (stroke (width 0) (type solid)) (fill yes) '
           f'(layer "{layer}") (uuid "{_u(f"poly{i}")}"))')
          for i, (layer, pts) in enumerate(_radiator(d))],
        *[line for _n, line in pads],
        (f'\t\t(fp_poly (pts {_pts(_box(d.keepout))}) (stroke (width 0.1) (type solid)) '
         f'(fill no) (layer "Dwgs.User") (uuid "{_u("hint")}"))'),
        "\t\t(embedded_fonts no)", "\t)"]


def _zone(s: Shape) -> list[str]:
    return [(f'\t(zone (net {_GND}) (net_name "GND") (layer "{s.layer}") '
             f'(uuid "{_u("gnd" + s.layer)}")'),
            "\t\t(hatch edge 0.5)", f"\t\t(connect_pads yes (clearance {GAP_MM:g}))",
            f"\t\t(min_thickness {MIN_WIDTH_MM:g})", "\t\t(filled_areas_thickness no)",
            ("\t\t(fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5) "
             "(island_removal_mode 1))"),
            f"\t\t(polygon (pts {_pts(s.pts)}))",
            f'\t\t(filled_polygon (layer "{s.layer}") (pts {_pts(s.pts)})))']


def _board_copper(d: Drawing) -> list[str]:
    """The feed and the ground: the largest piece of ground on a layer is its pour."""
    pours = [big for layer in ("F.Cu", "B.Cu") if (on := d.of("ground", layer))
             and _area(big := max(on, key=_area)) >= _POUR_MM2]
    flat = [(s, *_NET[s.role]) for s in d.shapes if s.role in _NET and s not in pours]
    return [
        *[(f'\t(gr_poly (pts {_pts(s.pts)}) (stroke (width 0) (type solid)) (fill yes) '
           f'(layer "{s.layer}") (net {n}) (uuid "{_u(f"cu{i}")}"))')
          for i, (s, n, _name) in enumerate(flat)],
        *[(f'\t(via (at {v["at"][0]:.6g} {v["at"][1]:.6g}) (size {VIA_MM}) (drill {DRILL_MM}) '
           f'(layers "F.Cu" "B.Cu") (net {_GND}) (uuid "{_u(f"via{i}")}"))')
          for i, v in enumerate(d.vias) if v["net"] == "ground"],
        *[line for s in pours for line in _zone(s)]]


def write_kit_board(d: Drawing, f0_hz: float, out_path: Path | str, *, name: str = "antenna",
                    tuned: bool = False) -> dict:
    """``d`` as a two-layer board; the same drawing gives the same bytes. Returns
    ``{path, antenna_ref, board_mm, port, keepout, solder_mask}``."""
    from .planar_antenna import _LAYERS, _stackup, sub_thickness
    w, length = d.board_mm
    source = "construct_antenna: " + ("tuned on this stackup" if tuned else
                                      "drawn for this stackup, not tuned")
    n_vias = sum(v["net"] == "radiator" for v in d.vias)
    lines = [
        "(kicad_pcb", "\t(version 20241229)", '\t(generator "silkrein_antenna_kit")',
        f"\t(general (thickness {round(sub_thickness(d.substrate), 4)}))", '\t(paper "A3")',
        "\t(layers", *[f'\t\t({n} "{layer}" {kind})' for n, layer, kind in _LAYERS], "\t)",
        *_stackup(d.substrate), '\t(net 0 "")', f'\t(net {_FEED} "RF_ANT")',
        f'\t(net {_GND} "GND")', *[f'\t(net {3 + i} "ANT_{i + 1}")' for i in range(n_vias)],
        *_footprint(d, f0_hz, name, source), *_board_copper(d),
        f'\t(zone (net 0) (net_name "") (layers "F.Cu" "B.Cu") (uuid "{_u("keepout")}")',
        "\t\t(hatch edge 0.5)",
        ("\t\t(keepout (tracks not_allowed) (vias not_allowed) (pads allowed) "
         "(copperpour not_allowed) (footprints allowed))"),
        f"\t\t(polygon (pts {_pts(_box(d.keepout))})))",
        (f'\t(gr_rect (start 0 0) (end {w:g} {length:g}) (stroke (width 0.1) (type solid)) '
         f'(fill no) (layer "Edge.Cuts") (uuid "{_u("edge")}"))'),
        ")"]
    out = Path(out_path)
    out.write_text("\n".join(lines) + "\n")
    return {"path": str(out), "antenna_ref": ANTENNA_REF, "board_mm": [w, length],
            "port": dict(d.port), "keepout": list(d.keepout),
            "solder_mask": d.substrate.get("coverlay")}
