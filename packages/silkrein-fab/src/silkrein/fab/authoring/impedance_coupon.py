"""Impedance test coupons — one TDR lane per controlled-impedance class (SR-2631).

A fab that builds a controlled-impedance board measures a COUPON, not the board: a
straight line of the class's width on its layer, over the same reference planes, long
enough for a TDR to settle, with a probe pad and a ground pad at each end. This module
emits that coupon as a standalone ``.kicad_pcb`` carrying the source board's own
``(stackup)``, so the fab can add it to the panel or build it alongside.

Per class there is one lane:

* **single-ended** — one straight track between two plated probe pads, a ground pad
  beside each at the probe pitch;
* **differential** — an edge-coupled pair at the class's width and gap, fanned out to
  a G-S-S-G row of probe pads at each end.

Every lane is referenced to the copper layers ADJACENT to its signal layer — the
planes :func:`kicad_mcp.analysis.impedance.layer_geometry` models, which is what the
board's own impedance numbers assume — poured as GND on the coupon. A lane's own
signal layer is kept free of pour (a rule area), so a microstrip stays a microstrip
and does not turn into a coplanar line.

**Where the classes come from.** A board's durable record of controlled impedance is
its project: ``build_project`` writes one ``Z<ohm>_<net>`` net class per
``board.impedance_targets`` entry (SR-544) and the derived ``DiffPair*`` classes with
their width and gap. :func:`declared_impedance_classes` reads those. A differential
class records its geometry but NOT a target impedance, so its coupon is labelled with
the impedance the stackup gives and says the target was not declared; pass ``classes``
to state one.

**Stackup dependency (SR-2552–SR-2555).** The stackup is read with
``analysis.impedance.parse_stackup`` — the accessor on main today. A board with no
``(stackup)`` block is refused rather than given an assumed substrate (SR-2554).
"""
from __future__ import annotations

import json
import math
import re
import uuid
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Any

from silkrein.analysis.analysis.impedance import (
    DEFAULT_TOLERANCE_PCT,
    geometry_out_of_range,
    layer_geometry,
    line_z0_for,
    line_zdiff_for,
    parse_stackup,
    solve_width_for_geometry,
)
from silkrein.core import sexpr
from silkrein.core.analysis.mask_material import mask_warning_keys, mask_warning_messages
from silkrein.core.authoring.impedance_width import dru_layer_clause
from silkrein.core.board_load_check import with_board_load
from silkrein.core.kicad_files import read_project
from silkrein.core.netclass_patterns import NetClasses, board_nets, named_net
from silkrein.core.unrun_check import check_error_warnings, mark
from silkrein.fab.authoring.panel_project import copy_rules_file

#: The common TDR coupon line length (IPC-2221 type-Z coupons run 150 mm / 6 in).
DEFAULT_LENGTH_MM = 150.0
#: 0.1 in — the pitch hand-held TDR probes are built to.
DEFAULT_PROBE_PITCH_MM = 2.54
DEFAULT_PAD_MM = 1.5
DEFAULT_DRILL_MM = 0.9

_FRAME_MM = 3.0          # board edge → lanes; carries the corner stitch pads
_LANE_MARGIN_MM = 1.0    # pad copper → lane boundary
_LABEL_BAND_MM = 1.8     # silk label strip at the top of each lane
_STUB_MM = 0.5           # straight run off a pad before a differential fan-in bends
_ORIGIN = (20.0, 20.0)
_NS = uuid.UUID("6f1d2b0e-2631-4c0a-9d51-5a17c0a0c0de")

_USER_LAYERS = """\t\t(13 "F.Paste" user)
\t\t(15 "B.Paste" user)
\t\t(5 "F.SilkS" user "F.Silkscreen")
\t\t(7 "B.SilkS" user "B.Silkscreen")
\t\t(1 "F.Mask" user)
\t\t(3 "B.Mask" user)
\t\t(25 "Edge.Cuts" user)
\t\t(27 "Margin" user)
\t\t(31 "F.CrtYd" user "F.Courtyard")
\t\t(29 "B.CrtYd" user "B.Courtyard")
\t\t(35 "F.Fab" user)
\t\t(33 "B.Fab" user)"""


@dataclass
class CouponClass:
    """One controlled-impedance class as the coupon draws it."""
    name: str
    kind: str                         # "single" | "differential"
    layer: str
    width_mm: float
    gap_mm: float | None = None
    target_ohm: float | None = None
    target_declared: bool = True
    width_source: str = "class"
    source: str = "argument"
    nets_on_board: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _uuid(seed: str) -> str:
    return str(uuid.uuid5(_NS, seed))


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_")


def _z(geo: dict, width: float, gap: float | None) -> float:
    """The impedance of the lane on ``geo``: Z0, or Zdiff when ``gap`` is given —
    the models ``analyze_impedance`` reads with (SR-3037). It is the LINE's
    impedance (SR-3120): on an outer layer whose stackup declares a solder mask,
    the masked figure — a coupon lane is under the mask, only its probe pads
    are open. Raises :class:`~kicad_mcp.analysis.line_models.OutsideModelRange`
    (a ``ValueError``) outside the models' validated range."""
    if gap is None:
        return line_z0_for(geo, width)
    return line_zdiff_for(geo, width, gap)


def _solve_width(geo: dict, target: float, gap: float | None) -> float:
    return solve_width_for_geometry(geo, target, gap)


def _out_of_range(resolved: list, stack: list) -> list[dict]:
    """One record per class whose lane no model can price: no coupon is drawn
    with a made-up figure on it."""
    out = []
    for cls in resolved:
        geo = layer_geometry(stack, cls.layer)
        bad = geometry_out_of_range(geo, cls.width_mm, cls.gap_mm) if geo else []
        if bad:
            out.append({"net_class": cls.name, "layer": cls.layer, "kind": cls.kind,
                        "width_mm": cls.width_mm, "gap_mm": cls.gap_mm,
                        "reason": "; ".join(bad)})
    return out


def _reference_layers(copper: list[str], layer: str) -> list[str]:
    i = copper.index(layer)
    if i == 0:
        return [copper[1]]
    if i == len(copper) - 1:
        return [copper[-2]]
    return [copper[i - 1], copper[i + 1]]


# --- what the board declares --------------------------------------------------------
def _routed_layers(pcb: Path) -> dict[str, str]:
    """``{net: dominant routed layer}`` — best effort, ``{}`` when unreadable."""
    from silkrein.analysis.analysis.impedance import analyze_impedance
    try:
        rep = analyze_impedance(pcb, include_power=True)
    except Exception:
        return {}
    return {str(n["net"]): str(n["layer"]) for n in rep.get("nets", []) if n.get("layer")}


def _recorded_layers(dru: Path) -> dict[str, str]:
    """``{net class or net: layer}`` the ``.kicad_dru``'s impedance rules record
    with a ``(layer …)`` clause (SR-3162): a ``zdiff`` rule by its class, a
    ``z<ohm>_<net>`` rule by its net. A rule with no clause is left out — F.Cu
    since SR-3162, but any layer in a DRU written before it."""
    from silkrein.analysis.analysis.layout_rules import impedance_rules_from_dru
    from silkrein.core.authoring.diff_pair_impedance import diff_layers_from_dru
    out = {r.net: r.layer for r in impedance_rules_from_dru(dru)}
    out.update(diff_layers_from_dru(dru))
    return {k: v for k, v in out.items() if dru_layer_clause(v)}


def _class_layer(cname: str, nets: list[str], recorded: dict[str, str],
                 routed: dict[str, str], dru_name: str) -> tuple[str, list[str]]:
    """The layer a class is read on, and its notes: the layer its target was
    solved for, recorded in the DRU rule (SR-3162); else where its nets are
    routed; else F.Cu, ASSUMED."""
    on_board = next((routed[n] for n in nets if n in routed), None)
    rec = recorded.get(cname) or next((recorded[n] for n in nets if n in recorded), None)
    if rec:
        if on_board and on_board != rec:
            return rec, [(f"the target was solved for {rec} ({dru_name}), but this "
                          f"class's nets are routed mostly on {on_board}")]
        return rec, []
    if on_board:
        return on_board, []
    return "F.Cu", [("none of this class's nets is routed on the board, so the layer "
                     "is ASSUMED F.Cu — pass classes=[{…, 'layer': …}] to state it")]


def _named_for(ns: dict) -> dict[str, list[str]]:
    """``{class: what the project names for it}``: net names and patterns, then the nets of
    ``netclass_assignments`` (#1309)."""
    out: dict[str, list[str]] = {}
    for pat in ns.get("netclass_patterns") or []:
        out.setdefault(str(pat.get("netclass")), []).append(named_net(str(pat.get("pattern"))))
    for net, classes in (ns.get("netclass_assignments") or {}).items():
        for cname in [classes] if isinstance(classes, str) else classes or ():
            out.setdefault(str(cname), []).append(net)
    return out


def _nets_on_board(pcb: Path, named: list[str], drawn_by) -> list[str]:
    """The nets of ``pcb`` whose lines ``drawn_by`` says the class draws, those it names
    first (#1266); ``named`` itself when the board file cannot be read."""
    try:
        nets = board_nets(pcb)
    except OSError:
        return named
    return [net for net in dict.fromkeys([*(n for n in named if n in nets), *sorted(nets)])
            if drawn_by(net)]


def declared_impedance_classes(pcb: Path | str) -> dict:
    """The controlled-impedance classes recorded in the project beside ``pcb``.

    Returns ``{"classes": [CouponClass …], "project": path | None, "notes": [...]}``.
    Single-ended classes are the ``Z<ohm>_<net>`` net classes ``build_project`` writes
    for ``board.impedance_targets`` (SR-544); differential classes are the non-Default
    classes that carry ``diff_pair_gap`` and have at least one net assigned, with
    the target the ``.kicad_dru``'s ``zdiff<ohm>_<class>`` rule records (SR-2641).
    """
    pcb = Path(pcb)
    pro = pcb.with_suffix(".kicad_pro")
    notes: list[str] = []
    if not pro.is_file():
        return {"classes": [], "project": None,
                "notes": [f"no {pro.name} beside the board — nothing is declared"]}
    try:
        ns = read_project(pro).get("net_settings") or {}
    except (OSError, ValueError) as exc:
        return {"classes": [], "project": str(pro), "notes": [f"unreadable project: {exc}"]}
    by_class, of = _named_for(ns), NetClasses(ns)
    routed = _routed_layers(pcb)
    from silkrein.core.authoring.diff_pair_impedance import diff_targets_from_dru
    dru = pcb.with_suffix(".kicad_dru")
    diff_targets = diff_targets_from_dru(dru)
    recorded = _recorded_layers(dru)
    out: list[CouponClass] = []
    for cls in ns.get("classes") or []:
        cname = str(cls.get("name", ""))
        named = by_class.get(cname, [])
        if cname == "Default" or not named:
            continue
        # a net of two classes has its lines from the first of them in KiCad's order
        figure = "diff_pair_gap" if cls.get("diff_pair_gap") else "track_width"
        nets = _nets_on_board(pcb, named, lambda net, c=cname, f=figure: of.stated_by(net, f) == c)
        layer, lnote = _class_layer(cname, nets, recorded, routed, dru.name)
        z0 = None
        for net in named:                  # the build names the class after the net it wrote
            tail = "_" + _safe(net)
            if cname.startswith("Z") and cname.endswith(tail):
                try:
                    z0 = float(cname[1:-len(tail)].replace("_", "."))
                except ValueError:
                    z0 = None
                break
        if z0 is not None and cls.get("track_width"):
            out.append(CouponClass(
                name=cname, kind="single", layer=layer,
                width_mm=float(cls["track_width"]), target_ohm=z0,
                source=f"{pro.name} net class {cname}", nets_on_board=nets, notes=lnote))
        elif cls.get("diff_pair_gap"):
            zdiff = diff_targets.get(cname)       # SR-2641: the DRU's zdiff rule
            out.append(CouponClass(
                name=cname, kind="differential", layer=layer,
                width_mm=float(cls.get("diff_pair_width") or cls.get("track_width")),
                gap_mm=float(cls["diff_pair_gap"]), target_ohm=zdiff,
                target_declared=zdiff is not None,
                source=f"{pro.name} net class {cname}"
                       + (f" + {dru.name} rule zdiff{zdiff:g}" if zdiff is not None else ""),
                nets_on_board=nets,
                notes=lnote if zdiff is not None else [
                    *lnote, ("the project records this class's width and gap but no "
                             "target impedance; the coupon is labelled with what the "
                             "stackup gives")]))
    if not out:
        notes.append(f"{pro.name} declares no controlled-impedance net class")
    return {"classes": out, "project": str(pro), "notes": notes}


def _class_from_dict(raw: dict, geo_for, default_gap: float) -> CouponClass:
    kind = str(raw.get("kind") or ("differential" if raw.get("gap_mm") else "single")).lower()
    if kind in ("diff", "differential", "edge_coupled"):
        kind = "differential"
    elif kind in ("single", "se", "single_ended", "single-ended"):
        kind = "single"
    else:
        msg = f"class kind must be 'single' or 'differential', got {kind!r}"
        raise ValueError(msg)
    layer = str(raw.get("layer") or "F.Cu")
    target = raw.get("z0_ohm", raw.get("z0", raw.get("target_ohm")))
    width = raw.get("width_mm")
    gap = raw.get("gap_mm")
    if kind == "differential" and gap is None:
        gap = default_gap
    if kind == "single":
        gap = None
    if width is None and target is None:
        msg = "a class needs z0_ohm (the width is then solved from the stackup) or width_mm"
        raise ValueError(msg)
    source = "class"
    if width is None:
        geo = geo_for(layer)
        width = round(_solve_width(geo, float(target), gap), 4)
        source = "solved from the board's stackup for the target"
    tag = "DIFF" if kind == "differential" else "SE"
    auto = (f"Z{float(target):g}_{tag}_{layer}" if target is not None
            else f"W{float(width):g}_{tag}_{layer}")
    name = str(raw.get("name") or auto)
    return CouponClass(name=name, kind=kind, layer=layer, width_mm=float(width),
                       gap_mm=float(gap) if gap is not None else None,
                       target_ohm=float(target) if target is not None else None,
                       target_declared=target is not None, width_source=source)


# --- drawing ----------------------------------------------------------------------
class _Board:
    """Accumulates the coupon's s-expression blocks and its net table."""

    def __init__(self, pad: float, drill: float):
        self.pad, self.drill = pad, drill
        self.nets: list[str] = ["", "GND"]
        self.blocks: list[str] = []
        self.n_pads = 0

    def net(self, name: str) -> int:
        if name not in self.nets:
            self.nets.append(name)
        return self.nets.index(name)

    def probe_pad(self, x: float, y: float, net: str) -> None:
        self.n_pads += 1
        ref = f"TP{self.n_pads}"
        seed = f"pad/{ref}"
        self.blocks.append(
            f'\t(footprint "kicad_mcp:TDR_Probe_Pad"\n'
            f'\t\t(layer "F.Cu")\n'
            f'\t\t(uuid "{_uuid(seed)}")\n'
            f"\t\t(at {x:.4f} {y:.4f})\n"
            f"\t\t(attr exclude_from_pos_files exclude_from_bom allow_missing_courtyard)\n"
            f'\t\t(property "Reference" "{sexpr.escape(ref)}"\n'
            f"\t\t\t(at 0 0 0)\n"
            f'\t\t\t(layer "F.Fab")\n'
            f"\t\t\t(hide yes)\n"
            f'\t\t\t(uuid "{_uuid(seed + "/ref")}")\n'
            f"\t\t\t(effects (font (size 0.5 0.5) (thickness 0.08)))\n"
            f"\t\t)\n"
            f'\t\t(pad "1" thru_hole circle\n'
            f"\t\t\t(at 0 0)\n"
            f"\t\t\t(size {self.pad:g} {self.pad:g})\n"
            f"\t\t\t(drill {self.drill:g})\n"
            f'\t\t\t(layers "*.Cu" "*.Mask")\n'
            f"\t\t\t(remove_unused_layers no)\n"
            f'\t\t\t(net {self.net(net)} "{net}")\n'
            f'\t\t\t(uuid "{_uuid(seed + "/pad")}")\n'
            f"\t\t)\n"
            f"\t\t(embedded_fonts no)\n"
            f"\t)")

    def track(self, pts: list[tuple[float, float]], width: float, layer: str, net: str) -> None:
        nid = self.net(net)
        for k, (a, b) in enumerate(pairwise(pts)):
            self.blocks.append(
                f"\t(segment\n\t\t(start {a[0]:.4f} {a[1]:.4f})\n\t\t(end {b[0]:.4f} {b[1]:.4f})\n"
                f'\t\t(width {width:.4f})\n\t\t(layer "{layer}")\n\t\t(net {nid})\n'
                f'\t\t(uuid "{_uuid(f"seg/{net}/{layer}/{k}/{a}/{b}")}")\n\t)')

    def zone(self, layer: str, rect: tuple[float, float, float, float], clearance: float) -> None:
        x0, y0, x1, y1 = rect
        self.blocks.append(
            f'\t(zone\n\t\t(net 1)\n\t\t(net_name "GND")\n\t\t(layer "{layer}")\n'
            f'\t\t(uuid "{_uuid(f"zone/{layer}")}")\n\t\t(name "coupon reference plane")\n'
            f"\t\t(hatch edge 0.5)\n"
            f"\t\t(connect_pads yes\n\t\t\t(clearance {clearance:g})\n\t\t)\n"
            f"\t\t(min_thickness 0.2)\n\t\t(filled_areas_thickness no)\n"
            f"\t\t(fill yes\n\t\t\t(thermal_gap 0.3)\n\t\t\t(thermal_bridge_width 0.3)\n\t\t)\n"
            f"\t\t(polygon\n\t\t\t(pts\n\t\t\t\t(xy {x0:.4f} {y0:.4f}) (xy {x1:.4f} {y0:.4f}) "
            f"(xy {x1:.4f} {y1:.4f}) (xy {x0:.4f} {y1:.4f})\n\t\t\t)\n\t\t)\n\t)")

    def no_pour(self, layer: str, rect: tuple[float, float, float, float], tag: str) -> None:
        x0, y0, x1, y1 = rect
        self.blocks.append(
            f'\t(zone\n\t\t(net 0)\n\t\t(net_name "")\n\t\t(layer "{layer}")\n'
            f'\t\t(uuid "{_uuid(f"nopour/{layer}/{tag}")}")\n'
            f'\t\t(name "coupon lane {tag}: no pour on the signal layer")\n'
            f"\t\t(hatch edge 0.5)\n\t\t(connect_pads\n\t\t\t(clearance 0)\n\t\t)\n"
            f"\t\t(min_thickness 0.2)\n\t\t(filled_areas_thickness no)\n"
            f"\t\t(keepout\n\t\t\t(tracks allowed)\n\t\t\t(vias allowed)\n\t\t\t(pads allowed)\n"
            f"\t\t\t(copperpour not_allowed)\n\t\t\t(footprints allowed)\n\t\t)\n"
            f"\t\t(fill\n\t\t\t(thermal_gap 0.5)\n\t\t\t(thermal_bridge_width 0.5)\n\t\t)\n"
            f"\t\t(polygon\n\t\t\t(pts\n\t\t\t\t(xy {x0:.4f} {y0:.4f}) (xy {x1:.4f} {y0:.4f}) "
            f"(xy {x1:.4f} {y1:.4f}) (xy {x0:.4f} {y1:.4f})\n\t\t\t)\n\t\t)\n\t)")

    def text(self, x: float, y: float, s: str, tag: str) -> None:
        esc = sexpr.escape(s)
        self.blocks.append(
            f'\t(gr_text "{esc}"\n\t\t(at {x:.4f} {y:.4f} 0)\n\t\t(layer "F.SilkS")\n'
            f'\t\t(uuid "{_uuid(f"text/{tag}")}")\n'
            f"\t\t(effects\n\t\t\t(font\n\t\t\t\t(size 1 1)\n\t\t\t\t(thickness 0.15)\n\t\t\t)\n"
            f"\t\t\t(justify left)\n\t\t)\n\t)")


def _lane_geometry(cls: CouponClass, length: float, pitch: float, pad: float,
                   clearance: float) -> dict:
    """Lane-local geometry: pad rows, track polylines, span and height."""
    w = cls.width_mm
    top = _LABEL_BAND_MM + _LANE_MARGIN_MM + pad / 2.0
    if cls.kind == "single":
        # Ground pad on the probe pitch, pushed out a whole pitch when the line is wide.
        k = max(1, math.ceil((w / 2.0 + clearance + pad / 2.0) / pitch - 1e-9))
        g = k * pitch
        return {"span": length, "height": top + g + pad / 2.0 + _LANE_MARGIN_MM,
                "signal": {"": [(0.0, top), (length, top)]},
                "pads": {"": [(0.0, top), (length, top)]},
                "ground": [(0.0, top + g), (length, top + g)],
                "ground_pitch_mm": g, "coupled_length_mm": None}
    gap = cls.gap_mm or 0.0
    half = (w + gap) / 2.0                      # trace centre off the pair axis
    axis = top + 1.5 * pitch
    run = pad / 2.0 + _STUB_MM
    dx = abs(pitch / 2.0 - half)
    span = length + 2.0 * (run + dx)
    sig, pads = {}, {}
    for suffix, sgn in (("_P", -1.0), ("_N", 1.0)):
        yp, yt = axis + sgn * pitch / 2.0, axis + sgn * half
        sig[suffix] = [(0.0, yp), (run, yp), (run + dx, yt), (run + dx + length, yt),
                       (run + 2 * dx + length, yp), (span, yp)]
        pads[suffix] = [(0.0, yp), (span, yp)]
    ground = [(x, axis + s * 1.5 * pitch) for x in (0.0, span) for s in (-1.0, 1.0)]
    return {"span": span, "height": top + 3.0 * pitch + pad / 2.0 + _LANE_MARGIN_MM,
            "signal": sig, "pads": pads, "ground": ground,
            "ground_pitch_mm": pitch, "coupled_length_mm": length}


def _layers_block(copper: list[str]) -> str:
    rows = []
    for k, name in enumerate(copper):
        num = 0 if k == 0 else 2 if k == len(copper) - 1 else 2 * k + 2
        rows.append(f'\t\t({num} "{name}" signal)')
    return "\t(layers\n" + "\n".join(rows) + "\n" + _USER_LAYERS + "\n\t)"


def _label(cls: CouponClass, expected: float, length: float) -> str:
    kind = "DIFF" if cls.kind == "differential" else "SE"
    ohm = (f"{cls.target_ohm:g} ohm" if cls.target_ohm is not None
           else f"{expected:.1f} ohm calc")
    geom = f"W={cls.width_mm:.3f}"
    if cls.gap_mm is not None:
        geom += f" S={cls.gap_mm:.3f}"
    return f"{cls.name}  {ohm} {kind}  {cls.layer}  {geom}  L={length:g}mm"


def render_coupon(source: Path, classes: list[CouponClass], *, length_mm: float,
                  probe_pitch_mm: float, pad_mm: float, drill_mm: float,
                  clearance_mm: float) -> tuple[str, list[dict], dict]:
    """The coupon board text, the per-lane records and the board record."""
    doc = sexpr.load(source)
    stack = parse_stackup(source)
    copper = [layer.name for layer in stack if layer.kind == "copper"]
    stackup_node = sexpr.first(sexpr.first(doc, "setup") or [], "stackup")
    general = sexpr.first(doc, "general")
    thickness = sexpr.value_of(general, "thickness", 1.6) if general else 1.6
    from silkrein.fab.authoring.panelize import dumps

    geos = [_lane_geometry(c, length_mm, probe_pitch_mm, pad_mm, clearance_mm) for c in classes]
    ox, oy = _ORIGIN
    inner_w = max(g["span"] for g in geos) + pad_mm + 2 * _LANE_MARGIN_MM
    lx0 = ox + _FRAME_MM
    lx1 = lx0 + inner_w
    board = _Board(pad_mm, drill_mm)
    refs_used: set[str] = set()
    lanes: list[dict] = []
    y = oy + _FRAME_MM
    for cls, g in zip(classes, geos, strict=True):
        px = lx0 + _LANE_MARGIN_MM + pad_mm / 2.0        # first pad column
        refs = _reference_layers(copper, cls.layer)
        refs_used.update(refs)
        nets = []
        for suffix, pts in g["signal"].items():
            # analyze_impedance pairs nets by swapping "_P" for "_N" everywhere in the
            # name, so the base must not contain one of its own.
            net = _safe(cls.name).replace("_P", "_p") + suffix
            nets.append(net)
            board.track([(px + x, y + yy) for x, yy in pts], cls.width_mm, cls.layer, net)
            for x, yy in g["pads"][suffix]:
                board.probe_pad(px + x, y + yy, net)
        for x, yy in g["ground"]:
            board.probe_pad(px + x, y + yy, "GND")
        geo = layer_geometry(stack, cls.layer) or {}
        expected = _z(geo, cls.width_mm, cls.gap_mm)
        board.text(lx0 + 0.5, y + _LABEL_BAND_MM / 2.0, _label(cls, expected, length_mm),
                   cls.name)
        lanes.append({"cls": cls, "nets": nets, "reference_layers": refs, "geo": geo,
                      "expected": expected,
                      "rect": (lx0, y, lx1, y + g["height"]),
                      "ground_pitch_mm": g["ground_pitch_mm"],
                      "pad_to_pad_mm": g["span"]})
        y += g["height"]
    width = inner_w + 2 * _FRAME_MM
    height = (y - oy) + _FRAME_MM
    outline = (ox, oy, ox + width, oy + height)
    # Corner stitch pads tie the reference planes of every layer into one GND net.
    for cx in (ox + _FRAME_MM / 2.0, ox + width - _FRAME_MM / 2.0):
        for cy in (oy + _FRAME_MM / 2.0, oy + height - _FRAME_MM / 2.0):
            board.probe_pad(cx, cy, "GND")
    plane_layers = [c for c in copper if c in refs_used]
    for layer in plane_layers:
        board.zone(layer, outline, clearance_mm)
    for lane in lanes:
        if lane["cls"].layer in plane_layers:
            board.no_pour(lane["cls"].layer, lane["rect"], lane["cls"].name)
    board.text(ox + _FRAME_MM + 0.5, oy + _FRAME_MM / 2.0,
               f"IMPEDANCE COUPON  {source.stem}  {len(copper)}L  {float(thickness):g}mm",
               "title")
    edge = (f"\t(gr_rect\n\t\t(start {outline[0]:.4f} {outline[1]:.4f})\n"
            f"\t\t(end {outline[2]:.4f} {outline[3]:.4f})\n"
            f"\t\t(stroke\n\t\t\t(width 0.1)\n\t\t\t(type default)\n\t\t)\n\t\t(fill no)\n"
            f'\t\t(layer "Edge.Cuts")\n\t\t(uuid "{_uuid("edge")}")\n\t)')
    paper = "A4" if width <= 250 else "A3" if width <= 380 else "A2"
    head = [
        "(kicad_pcb", "\t(version 20241229)", '\t(generator "kicad_mcp")',
        '\t(generator_version "9.0")',
        f"\t(general\n\t\t(thickness {float(thickness):g})\n\t\t(legacy_teardrops no)\n\t)",
        f'\t(paper "{sexpr.escape(paper)}")', _layers_block(copper),
        "\t(setup\n" + dumps(stackup_node, 2) + "\n\t\t(pad_to_mask_clearance 0)\n\t)",
    ]
    nets = [f'\t(net {k} "{sexpr.escape(name)}")' for k, name in enumerate(board.nets)]
    text = "\n".join([*head, *nets, *board.blocks, edge, ")"]) + "\n"
    rec = {"size_mm": [round(width, 3), round(height, 3)], "copper_layers": copper,
           "plane_layers": plane_layers, "probe_pads": board.n_pads,
           "thickness_mm": float(thickness)}
    return text, lanes, rec


# --- the project the coupon is graded under ------------------------------------------
def coupon_project(source: Path, lanes: list[dict], name: str) -> tuple[dict, list[str]]:
    """The coupon's ``.kicad_pro``: the board's own rules, with the coupon's nets
    assigned to classes that carry each lane's width and gap."""
    notes: list[str] = []
    pro = source.with_suffix(".kicad_pro")
    try:
        doc = read_project(pro)
    except (OSError, ValueError):
        doc = {}
        notes.append(f"no readable {pro.name} beside the board: the coupon is graded "
                     "under KiCad's built-in design rules")
    doc.setdefault("meta", {"version": 3})
    doc["meta"]["filename"] = f"{name}.kicad_pro"
    doc.pop("sheets", None)
    ds = doc.setdefault("board", {}).setdefault("design_settings", {})
    # The probe pads are drawn inline: there is no footprint library to diff against.
    ds.setdefault("rule_severities", {})["lib_footprint_issues"] = "ignore"
    ns = doc.setdefault("net_settings", {})
    # Without its schema version KiCad discards the classes and grades every net under
    # its built-in 0.2 mm Default (measured: a 0.15 mm pair gap then fails clearance).
    ns.setdefault("meta", {"version": 4})
    classes = [c for c in ns.get("classes") or [] if isinstance(c, dict)]
    default = next((c for c in classes if c.get("name") == "Default"), None)
    if default is None:
        default = {"name": "Default", "clearance": 0.2, "track_width": 0.2,
                   "via_diameter": 0.6, "via_drill": 0.3, "microvia_diameter": 0.3,
                   "microvia_drill": 0.1, "wire_width": 6, "bus_width": 12,
                   "line_style": 0, "priority": 2147483647,
                   "pcb_color": "rgba(0, 0, 0, 0.000)",
                   "schematic_color": "rgba(0, 0, 0, 0.000)"}
        classes.insert(0, default)
    by_name = {c.get("name"): c for c in classes}
    patterns = []
    for lane in lanes:
        cls: CouponClass = lane["cls"]
        base = dict(by_name.get(cls.name) or default)
        cname = f"Coupon_{_safe(cls.name)}"
        base.update({"name": cname, "track_width": round(cls.width_mm, 4), "priority": 1})
        if cls.gap_mm is not None:
            base.update({"diff_pair_width": round(cls.width_mm, 4),
                         "diff_pair_gap": round(cls.gap_mm, 4),
                         "diff_pair_via_gap": base.get("diff_pair_via_gap", cls.gap_mm),
                         "clearance": min(float(base.get("clearance", 0.2)), cls.gap_mm)})
        classes.append(base)
        patterns += [{"pattern": n, "netclass": cname} for n in lane["nets"]]
    ns["classes"] = classes
    ns["netclass_patterns"] = patterns
    return doc, notes


def default_clearance(source: Path) -> float:
    try:
        ns = read_project(source.with_suffix(".kicad_pro"))["net_settings"]
        return float(next(c for c in ns["classes"] if c.get("name") == "Default")["clearance"])
    except (OSError, ValueError, KeyError, StopIteration, TypeError):
        return 0.2


def default_diff_gap(source: Path) -> float:
    try:
        ns = read_project(source.with_suffix(".kicad_pro"))["net_settings"]
        return float(next(c for c in ns["classes"]
                          if c.get("name") == "Default")["diff_pair_gap"])
    except (OSError, ValueError, KeyError, StopIteration, TypeError):
        return 0.2


def resolve_classes(source: Path, classes: list[dict] | None, stack: list,
                    copper: list[str]) -> tuple[list[CouponClass], list[str], dict]:
    """Explicit ``classes`` when given, else what the project declares."""
    notes: list[str] = []
    declared: dict[str, Any] = {"project": None, "notes": []}

    def geo_for(layer: str) -> dict:
        geo = layer_geometry(stack, layer) if layer in copper else None
        if geo is None:
            msg = (f"layer {layer!r} is not a copper layer of the board's stackup "
                   f"({', '.join(copper)})")
            raise ValueError(msg)
        return geo

    if classes:
        gap = default_diff_gap(source)
        out = [_class_from_dict(dict(c), geo_for, gap) for c in classes]
    else:
        declared = declared_impedance_classes(source)
        out = list(declared["classes"])
        notes += declared["notes"]
    for cls in out:
        geo_for(cls.layer)
    notes += mask_warning_messages(stack)        # SR-3151: the lanes are read under this mask
    seen: set[str] = set()
    for cls in out:
        base, k = cls.name, 2
        while _safe(cls.name) in seen:
            cls.name = f"{base}_{k}"
            k += 1
        seen.add(_safe(cls.name))
    return out, notes, {"project": declared.get("project")}


def _verify(coupon: Path, lanes: list[dict], tolerance_pct: float) -> list[dict]:
    """Re-read the EMITTED coupon with the impedance analysis tool, lane by lane."""
    from silkrein.analysis.analysis.impedance import analyze_impedance

    out = []
    for lane in lanes:
        cls: CouponClass = lane["cls"]
        target = cls.target_ohm if cls.target_ohm is not None else lane["expected"]
        rep = analyze_impedance(
            coupon, targets=dict.fromkeys(lane["nets"], target), tolerance_pct=tolerance_pct,
            diff_spacing_mm=cls.gap_mm)
        by_net = {n["net"]: n for n in rep.get("nets", [])}
        first = by_net.get(lane["nets"][0], {})
        if cls.kind == "single":
            read, bare_key, masked_key = first, "z0_ohm", "z0_masked_ohm"
        else:
            read = next((p for p in rep.get("diff_pairs", [])
                         if set(p["pair"]) == set(lane["nets"])), {})
            bare_key, masked_key = "z0_diff_ohm", "z0_diff_masked_ohm"
        # SR-3120: the lane's impedance is the masked figure where the board
        # declares a mask; both are on the record, with which one was graded.
        basis = read.get("impedance_basis")
        z = read.get(masked_key) if basis == "masked" else read.get(bare_key)
        sides = ({} if basis is None else {"impedance_basis": basis,
                                           "bare_ohm": read.get(bare_key)})
        if masked_key in read:
            sides["masked_ohm"] = read.get(masked_key)
        dev = within = None
        if cls.target_ohm is not None:          # nothing to deviate from otherwise
            dev = round((z - target) / target * 100.0, 2) if z is not None else None
            within = dev is not None and abs(dev) <= tolerance_pct
        out.append({"analyzed_ohm": z, **sides,
                    "deviation_pct": dev, "within_tolerance": within,
                    "analyzed_layer": first.get("layer"), "analyzed_kind": first.get("kind"),
                    "analyzed_width_mm": first.get("width_mm"),
                    "analyzed_length_mm": first.get("length_mm")})
    return out


def _drc(coupon: Path, cli) -> dict:
    from silkrein.core.drc import DRC_COULD_NOT_RUN, run_drc
    from silkrein.core.unrun_check import unrun
    from silkrein.fab.fab_drc import summarize_drc_report

    try:
        res = run_drc(coupon, cli=cli, schematic_parity=False,
                      report_path=coupon.with_suffix(".drc.json"))
    except Exception as exc:
        return unrun(exc, expected=DRC_COULD_NOT_RUN, what="impedance coupon DRC")
    if not res.report:
        return {"checked": False, "reason": (res.stderr or res.stdout)[-300:]}
    rec = summarize_drc_report(res.report, coupon)
    rec["violation_count"] = len(res.report.get("violations") or [])
    rec["violations"] = [
        {"type": v.get("type"), "severity": v.get("severity"),
         "description": v.get("description")}
        for v in (res.report.get("violations") or [])[:20]]
    rec["report"] = str(coupon.with_suffix(".drc.json"))
    rec["design_rules"] = res.design_rules
    for key in ("parity_count", "parity_error_count", "parity_by_type",
                "parity_finding_count", "parity_renamed_count"):
        rec.pop(key, None)
    return rec


def _refusal(source: Path, out: Path, copper: list[str], length_mm: float, pad_mm: float,
             drill_mm: float, probe_pitch_mm: float) -> dict | None:
    err: dict | None = None
    if not source.is_file():
        err = {"error": "pcb_not_found", "pcb": str(source)}
    elif out.suffix != ".kicad_pcb" or out.resolve() == source.resolve():
        err = {"error": "bad_out_pcb",
               "reason": "out_pcb must be a .kicad_pcb path other than the board itself"}
    elif len(copper) < 2:
        err = {"error": "no_stackup", "pcb": str(source),
               "reason": "the board has no (stackup) block with two copper layers, so "
                         "there is no substrate to build a coupon on (no assumed "
                         "fallback). Build it with a `board` block, or set the stackup "
                         "in KiCad's Board Setup."}
    elif length_mm <= 0 or pad_mm <= drill_mm or probe_pitch_mm < pad_mm + 0.2:
        err = {"error": "bad_geometry",
               "reason": "need length_mm > 0, pad_mm > drill_mm and probe_pitch_mm >= "
                         "pad_mm + 0.2"}
    return {"ok": False, **err} if err else None


def emit_impedance_coupons(
    pcb: Path | str,
    out_pcb: Path | str,
    *,
    classes: list[dict] | None = None,
    length_mm: float = DEFAULT_LENGTH_MM,
    probe_pitch_mm: float = DEFAULT_PROBE_PITCH_MM,
    pad_mm: float = DEFAULT_PAD_MM,
    drill_mm: float = DEFAULT_DRILL_MM,
    tolerance_pct: float = DEFAULT_TOLERANCE_PCT,
    run_drc: bool = True,
    cli=None,
) -> dict:
    """Write a standalone impedance test coupon for ``pcb``'s controlled-impedance
    classes to ``out_pcb`` (with its own ``.kicad_pro``), fill its planes, DRC it and
    re-analyse its traces. ``pcb`` is only read."""
    source, out = Path(pcb), Path(out_pcb)
    stack = parse_stackup(source) if source.is_file() else []
    copper = [layer.name for layer in stack if layer.kind == "copper"]
    refusal = _refusal(source, out, copper, length_mm, pad_mm, drill_mm, probe_pitch_mm)
    if refusal:
        return refusal
    try:
        resolved, notes, src = resolve_classes(source, classes, stack, copper)
    except ValueError as exc:
        return {"ok": False, "error": "bad_class", "reason": str(exc)}
    if not resolved:
        return {"ok": False, "error": "no_impedance_classes", "pcb": str(source),
                "notes": notes,
                "reason": "the board declares no controlled-impedance class; pass "
                          "classes=[{'z0_ohm': 50, 'layer': 'F.Cu'}, …]"}
    refused = _out_of_range(resolved, stack)
    if refused:
        return {"ok": False, "error": "outside_model_range", "pcb": str(source),
                "classes": refused,
                "reason": "; ".join(
                    f"{r['net_class']} ({r['width_mm']:g} mm on {r['layer']}): "
                    f"{r['reason']}" for r in refused)
                + " — outside the range the impedance models were validated on, "
                  "so no coupon is drawn with an unvalidated figure"}
    warns = list(notes)
    clearance = default_clearance(source)
    text, lanes, board = render_coupon(
        source, resolved, length_mm=length_mm, probe_pitch_mm=probe_pitch_mm,
        pad_mm=pad_mm, drill_mm=drill_mm, clearance_mm=clearance)
    project, pnotes = coupon_project(source, lanes, out.stem)
    warns += pnotes
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text)
    out.with_suffix(".kicad_pro").write_text(json.dumps(project, indent=2) + "\n")
    copy_rules_file(source, out)              # with the record of which a build wrote

    drc: dict[str, Any] = {"checked": False, "reason": "run_drc=False"}
    filled = False
    if run_drc:
        from silkrein.core.cli import KiCadCli
        from silkrein.core.drc import DRC_COULD_NOT_RUN, run_refill_zones
        cli = cli or KiCadCli()
        try:
            filled = run_refill_zones(out, cli=cli).ok
            out.with_suffix(".refill.drc.json").unlink(missing_ok=True)
        except Exception as exc:
            warns.append(f"the coupon's planes could not be filled: {exc}"[:300])
            warns += mark({}, exc, expected=DRC_COULD_NOT_RUN, what="impedance coupon plane refill")
        drc = _drc(out, cli)
        warns += check_error_warnings(drc, "impedance coupon DRC")
        # kicad-cli drops its per-user local-settings file beside the board it opens
        out.with_suffix(".kicad_prl").unlink(missing_ok=True)
    if not filled:
        warns.append("the coupon's reference planes are NOT filled in the file; refill "
                     "before plotting (export_fab_package refills at plot time)")

    verified = _verify(out, lanes, tolerance_pct)
    rows = []
    for lane, ver in zip(lanes, verified, strict=True):
        cls: CouponClass = lane["cls"]
        geo = lane["geo"]
        if cls.target_ohm is not None and not ver["within_tolerance"]:
            warns.append(f"{cls.name}: the coupon analyses at {ver['analyzed_ohm']} ohm, "
                         f"{ver['deviation_pct']:+.1f} % from the {cls.target_ohm:g} ohm "
                         "target — the class's width does not make its target on this "
                         "stackup")
        warns += [f"{cls.name}: {n}" for n in cls.notes]
        x0, y0, x1, y1 = lane["rect"]
        rows.append({
            "name": cls.name, "kind": cls.kind, "layer": cls.layer,
            "model": geo.get("kind"), "reference_layers": lane["reference_layers"],
            "target_ohm": cls.target_ohm, "target_declared": cls.target_declared,
            "width_mm": cls.width_mm, "gap_mm": cls.gap_mm,
            "width_source": cls.width_source, "source": cls.source,
            "nets_on_board": cls.nets_on_board, "coupon_nets": lane["nets"],
            "line_length_mm": length_mm, "pad_to_pad_mm": round(lane["pad_to_pad_mm"], 3),
            "ground_pad_pitch_mm": lane["ground_pitch_mm"],
            "dielectric_height_mm": geo.get("height_mm"), "eps_r": geo.get("eps_r"),
            "lane_rect_mm": [round(v, 3) for v in (x0, y0, x1, y1)],
            **ver,
        })
    all_ok = all(bool(r["within_tolerance"]) for r in rows if r["target_declared"])
    # #107: KiCad's own answer to loading the coupon it is handed back.
    return with_board_load({
        "ok": True,
        "pcb": str(source),
        "coupon_pcb": str(out),
        "coupon_project": str(out.with_suffix(".kicad_pro")),
        "classes_from": "argument" if classes else (src.get("project") or "nothing"),
        "classes": rows,
        "all_within_tolerance": all_ok,
        "tolerance_pct": tolerance_pct,
        "length_mm": length_mm,
        "probe": {"pitch_mm": probe_pitch_mm, "pad_mm": pad_mm, "drill_mm": drill_mm,
                  "layout": "single-ended: S with G beside it; differential: G-S-S-G"},
        "board": board,
        "stackup_from": "the board's (setup (stackup …)) block, copied verbatim",
        "impedance_basis_note": (
            "analyzed_ohm is the lane's impedance: under the solder mask where the "
            "board's stackup declares one (impedance_basis 'masked', bare_ohm beside "
            "it), bare copper where it does not ('bare_copper')"),
        **mask_warning_keys(stack),
        "planes_filled": filled,
        "drc": drc,
        "panel": {"placed_on_panel_rail": False,
                  "reason": "standalone coupon; to put the same coupon on a panel rail "
                            "pass panelize_board(panel={…, 'coupons': {…}})"},
        "warnings": warns,
    }, out)


__all__ = ["DEFAULT_DRILL_MM", "DEFAULT_LENGTH_MM", "DEFAULT_PAD_MM", "DEFAULT_PROBE_PITCH_MM",
           "DEFAULT_TOLERANCE_PCT", "CouponClass", "coupon_project",
           "declared_impedance_classes", "default_clearance", "emit_impedance_coupons",
           "render_coupon", "resolve_classes"]
