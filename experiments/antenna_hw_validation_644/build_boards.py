#!/usr/bin/env python3
"""Write the four boards of the antenna-gate hardware validation (#644).

    PYTHONPATH=... python build_boards.py        # writes boards/

Three inverted-F antennas on one outline and one stackup, and one calibration
board on the same outline and stackup:

* ``ifa_a_tuned``   the tuned board of docs/demos/antenna
* ``ifa_b_mid``     the arithmetic midpoint of A and C in every dimension that differs
* ``ifa_c_untuned`` the first-guess board of docs/demos/antenna, which the gate refuses
* ``cal_oslt``      open, short, load and thru behind the same launch

A and C are first emitted without the launch, by the product's own emitter from
the dimensions in the demo transcript, and must reproduce the SHA-256 the
transcript recorded. The launch is then added behind the gate's port plane; no
antenna copper is touched. B is not looked at here: its dimensions come from
those of A and C, before any solve.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from pathlib import Path

from silkrein.authoring.project_file import ensure_project_file
from silkrein.core.analysis.mask_declared import mask_of
from silkrein.em.openems.ifa_geometry import _feed_width_mm, _ifa_layout, emit_ifa_board
from silkrein.em.openems.ifa_sim import _resolved_dims
from silkrein.parts.authoring.library_footprint import resolve_library_footprint_path

HERE = Path(__file__).resolve().parent
OUT = HERE / "boards"
TRANSCRIPT = HERE.parents[1] / "docs/demos/antenna/transcript.jsonl"

F0_HZ, EPS_R, TAN_D, H_MM = 2.44e9, 4.4, 0.02, 0.8
HEIGHT_MM, TRACE_MM, GND_W_MM, GND_L_MM = 5.0, 0.6, 40.0, 30.0
MASK = {"thickness_mm": 0.01524, "epsilon_r": 3.8, "over_laminate_mm": 0.03048}
PORT_Y = 15.0            # the gate's port plane, mid ground plane
CAL_OFFSET_MM = 5.0      # port plane -> calibration plane, on every structure

NS = uuid.UUID("6b7e4c0e-0000-4644-8644-000000000644")


def uid(tag: str) -> str:
    return str(uuid.uuid5(NS, tag))


# --- the antennas -------------------------------------------------------------

def demo_dims() -> dict:
    """Arm, tap and board hash of the two demo boards, from the transcript."""
    rows = [json.loads(line) for line in TRANSCRIPT.read_text().splitlines()]
    gates = [r["result"] for r in rows if r["tool"] == "openems_antenna_gate"]
    synth = [r["result"] for r in rows if r["tool"] == "openems_synthesize_ifa"]
    return {key: {"arm_mm": s["dims"]["arm_mm"], "feed_offset_mm": s["dims"]["feed_offset_mm"],
                  "sha256": g["pcb_sha256"], "demo_passed": g["passed"]}
            for key, s, g in zip(("c", "a"), synth, gates, strict=True)}


def emit_bare(arm_mm: float, feed_offset_mm: float, path: Path) -> dict:
    """The antenna as the synthesizer emits it, without a launch."""
    dims = _resolved_dims(f0_hz=F0_HZ, eps_r=EPS_R, h_mm=H_MM, height_mm=HEIGHT_MM,
                          trace_width_mm=TRACE_MM, feed_frac=0.25, arm_mm=arm_mm,
                          feed_arc_mm=feed_offset_mm)
    width = _feed_width_mm(50.0, H_MM, EPS_R, mask=mask_of(MASK))
    layout = _ifa_layout(dims, gnd_len_mm=GND_L_MM, gnd_width_mm=GND_W_MM,
                         feed_width_mm=width, edge_gap_mm=1.0)
    return emit_ifa_board({"layout": layout, "dims": dims, "loss_model": {"loss_tangent": TAN_D},
                           "setup": {"eps_r": EPS_R, "h_mm": H_MM, "f0_hz": F0_HZ,
                                     "solder_mask": MASK}}, path)


# --- footprints and copper added to them --------------------------------------

def place(lib: str, ref: str, value: str, at: tuple, angle: float, nets: dict,
          props: dict | None = None) -> str:
    """A library footprint as a board item. Pad angles are absolute in a board file."""
    lib_dir = {"U.FL": "Connector_Coaxial", "R_04": "Resistor_SMD"}[lib[:4]]
    text = resolve_library_footprint_path(f"{lib_dir}:{lib}")[0].read_text()
    text = text.replace(f'(footprint "{lib}"', f'(footprint "{lib_dir}:{lib}"', 1)
    text = re.sub(r'\n\t\((version|generator|generator_version) [^\n]*\)', "", text)
    text = re.sub(r'\(layer "F.Cu"\)', f'(layer "F.Cu")\n\t(uuid "{uid(ref)}")\n'
                  f'\t(at {at[0]:g} {at[1]:g} {angle:g})', text, count=1)
    n = iter(range(10_000))
    text = re.sub(rf'\(uuid "(?!{uid(ref)})[0-9a-f-]+"\)',
                  lambda _: f'(uuid "{uid(f"{ref}/{next(n)}")}")', text)
    text = text.replace('"Reference" "REF**"', f'"Reference" "{ref}"')
    text = re.sub(r'"Value" "[^"]*"', f'"Value" "{value}"', text, count=1)
    if props:
        extra = "".join(
            f'\t(property "{k}" "{v}" (at 0 0 0) (layer "F.Fab") (hide yes) '
            f'(uuid "{uid(f"{ref}/{k}")}") (effects (font (size 1 1) (thickness 0.15))))\n'
            for k, v in props.items())
        text = text.replace("\t(attr smd)", extra + "\t(attr smd)", 1)

    def pad(m: re.Match) -> str:
        net, name = nets[m.group(1)]
        body = re.sub(r"\(at (\S+) (\S+)\)", rf"(at \1 \2 {angle:g})", m.group(0), count=1)
        return body.replace("(size", f'(net {net} "{name}")\n\t\t(size', 1)
    text = re.sub(r'\(pad "(\d+)" smd.*?\n\t\)', pad, text, flags=re.DOTALL)
    if lib.startswith("R_"):                      # the LOAD label names the structure
        text = re.sub(r'("Reference" "[^"]*"\s*\(at [^)]*\)\s*\(layer )"F.SilkS"\)',
                      r'\1"F.Fab")', text)
    if angle:                                     # keepout polygons are board coordinates
        text = re.sub(r"(\t\(zone\n.*?\n\t\)\n)", "", text, flags=re.DOTALL)
        text = re.sub(r'\(fp_text user "\$\{REFERENCE\}"\s*\(at 0 0 90\)',
                      f'(fp_text user "${{REFERENCE}}" (at 0 0 {angle:g})', text)
    return "\n".join("\t" + ln if ln else ln for ln in text.rstrip().splitlines())


def rect(x1, y1, x2, y2, net: int, tag: str) -> str:
    pts = " ".join(f"(xy {round(x, 6):g} {round(y, 6):g})"
                   for x, y in ((x1, y1), (x2, y1), (x2, y2), (x1, y2)))
    return (f'\t(gr_poly (pts {pts}) (stroke (width 0) (type solid)) (fill yes) '
            f'(layer "F.Cu") (net {net}) (uuid "{uid(tag)}"))')


def via(x, y, tag: str, net: int = 2) -> str:
    return (f'\t(via (at {round(x, 6):g} {round(y, 6):g}) (size 0.6) (drill 0.3) '
            f'(layers "F.Cu" "B.Cu") (net {net}) (uuid "{uid(tag)}"))')


def label(text: str, x, y, tag: str, size: float = 1.0) -> str:
    return (f'\t(gr_text "{text}" (at {x:g} {y:g} 0) (layer "F.SilkS") (uuid "{uid(tag)}") '
            f'(effects (font (size {size:g} {size:g}) (thickness {0.15 * size:g})) (justify left)))')


def launch(x: float, ref: str, *, y_port: float = PORT_Y, sign: int = 1,
           net: tuple = (1, "RF_ANT")) -> list[str]:
    """A U.FL with its signal pad centred on the port plane, pointing along ``sign``·y.

    The connector stands behind the plane, over the ground plane. Each ground pad
    reaches the plane through two vias just outside it.

    Copper is drawn over every pad and a little past it. The gate gives each pad a
    solder-mask coat, and openEMS drops a coat that the pad's own mask opening
    removes completely; the gate then refuses the run as a bad rig (see
    PREREGISTRATION.md). Pads inside larger copper get no coat of their own.
    """
    yc = y_port - sign * 1.525
    fp = place("U.FL_Hirose_U.FL-R-SMT-1_Vertical", ref, "U.FL-R-SMT-1", (x, yc),
               90 if sign > 0 else 270, {"1": net, "2": (2, "GND")},
               {"MPN": "U.FL-R-SMT-1(10)", "Manufacturer": "Hirose"})
    y_back, y_front = sorted((y_port - sign * 0.575, y_port + sign * 1.0))
    rows = [fp, rect(x - 0.55, y_back, x + 0.55, y_front, net[0], f"{ref}/signal")]
    for side in (-1, 1):
        a, b = sorted((x + side * 0.95, x + side * 2.75))
        rows.append(rect(a, yc - 1.15, b, yc + 1.15, 2, f"{ref}/gnd{side}"))
        rows += [via(x + side * 2.45, yc + dy, f"{ref}/via{side}{dy}") for dy in (-0.7, 0.7)]
    return rows


# --- boards -------------------------------------------------------------------

#: Layers the bare antenna file does not list, in KiCad's order.
B_CU, EDGE = '\t\t(31 "B.Cu" signal)\n', '\t\t(44 "Edge.Cuts" user)\n'
AFTER_B_CU = '\t\t(35 "F.Paste" user)\n\t\t(37 "F.SilkS" user)\n'
AROUND_EDGE = ('\t\t(40 "Dwgs.User" user)\n', '\t\t(47 "F.CrtYd" user)\n\t\t(49 "F.Fab" user)\n')


def with_items(text: str, items: list[str]) -> str:
    text = text.replace(B_CU, B_CU + AFTER_B_CU, 1)
    text = text.replace(EDGE, AROUND_EDGE[0] + EDGE + AROUND_EDGE[1], 1)
    # AE1's own reference and value sit outside the outline: keep them off the silk.
    text = re.sub(r'("Reference" "AE1" \(at [^)]*\) \(layer )"F.SilkS"\)', r'\1"F.Fab")', text)
    assert text.rstrip().endswith(")")
    return text.rstrip()[:-1] + "\n".join(items) + "\n)\n"


def antenna_board(name: str, title: str, dims: dict) -> dict:
    bare = OUT / f"{name}.bare.tmp"
    board = emit_bare(dims["arm_mm"], dims["feed_offset_mm"], bare)
    text = bare.read_text()
    digest = hashlib.sha256(text.encode()).hexdigest()
    bare.unlink()
    if dims.get("sha256") and digest != dims["sha256"]:
        msg = f"{name}: emitted {digest}, the demo transcript has {dims['sha256']}"
        raise SystemExit(msg)
    x = board["port"]["at"][0]
    items = launch(x, "J1")
    items += [label("SilkRein #644", 14, 5, f"{name}/t1"), label(title, 14, 7, f"{name}/t2", 1.5),
              label("UNIT", 14, 10, f"{name}/t3"), label("JLCJLCJLCJLC", 14, 26, f"{name}/t4")]
    (OUT / f"{name}.kicad_pcb").write_text(with_items(text, items))
    return {"dims_mm": {k: dims[k] for k in ("arm_mm", "feed_offset_mm")}, "port": board["port"],
            "bare_sha256": digest, "bare_matches_demo": bool(dims.get("sha256"))}


def cal_board(name: str, donor: Path) -> dict:
    """Open, short, load and thru: the antenna boards' launch, then 5.0 mm of the
    same line to the calibration plane. The ground runs under all of it."""
    text = donor.read_text()
    head = text[:text.index("\t(footprint ")]
    edges = "\n".join(ln for ln in text.splitlines() if "Edge.Cuts\") (uuid" in ln)
    zone = text[text.index('\t(zone (net 2)'):text.index('\t(zone (net 0)')]
    zone = zone.replace("39.5 30.0", "39.5 35.8").replace("0.5 30.0", "0.5 35.8")
    head = head.replace('\t(net 1 "RF_ANT")', '\t(net 1 "OPEN")').replace(
        '\t(net 2 "GND")\n', '\t(net 2 "GND")\n\t(net 3 "LOAD")\n\t(net 4 "THRU")\n')
    w = _feed_width_mm(50.0, H_MM, EPS_R, mask=mask_of(MASK)) / 2
    y0, y1 = PORT_Y, PORT_Y + CAL_OFFSET_MM
    xo, xs, xl, xt = 5.0, 14.0, 23.5, 33.5
    items = [*launch(xo, "J1", net=(1, "OPEN")), rect(xo - w, y0, xo + w, y1, 1, "open/line"),
             # The short's line is GND copper; its vias' near edge stands on the plane.
             *launch(xs, "J2", net=(2, "GND")), rect(xs - w, y0, xs + w, y1, 2, "short/line"),
             rect(xs - 1.2, y1, xs + 1.2, y1 + 0.75, 2, "short/bar"),
             *(via(xs + dx, y1 + 0.35, f"short/via{dx}") for dx in (-0.8, 0.0, 0.8)),
             *launch(xl, "J3", net=(3, "LOAD")), rect(xl - w, y0, xl + w, y1 + 0.31, 3, "load/line"),
             # Two 100 ohm to ground, one on each side, centred on the plane.
             *launch(xt, "J4", net=(4, "THRU")),
             rect(xt - w, y0, xt + w, y1 + CAL_OFFSET_MM, 4, "thru/line"),
             *launch(xt, "J5", y_port=y1 + CAL_OFFSET_MM, sign=-1, net=(4, "THRU"))]
    for side, ref in ((-1, "R1"), (1, "R2")):
        xr = xl + side * (w + 0.51)
        nets = {"1": (3, "LOAD"), "2": (2, "GND")}
        items.append(place("R_0402_1005Metric", ref, "100R 1%", (xr, y1), 0 if side > 0 else 180,
                           nets, {"MPN": "100R 1% 0402"}))
        xv = xr + side * 1.25
        a, b = sorted((xr + side * 0.51, xv + side * 0.3))
        items.append(rect(a, y1 - 0.31, b, y1 + 0.31, 2, f"{ref}/gnd"))
        items.append(via(xv, y1, f"{ref}/via"))
    items += [label(t, x, y1 + dy, f"cal/{t}") for t, x, dy in
              (("OPEN", xo - 1.6, 3), ("SHORT", xs - 2, 3), ("LOAD", xl - 1.6, 3))]
    items += [label("THRU", 28, y1, "cal/thru"), label("SilkRein #644 CAL", 3, 5, "cal/t1"),
              label("UNIT", 3, 7.5, "cal/t2"), label("JLCJLCJLCJLC", 3, 31, "cal/t3")]
    body = head + zone + edges + "\n)\n"
    (OUT / f"{name}.kicad_pcb").write_text(with_items(body, items))
    return {"line_width_mm": round(2 * w, 6), "cal_plane_offset_mm": CAL_OFFSET_MM,
            "structures": {"OPEN": "J1", "SHORT": "J2", "LOAD": "J3", "THRU": "J4-J5"}}


def main() -> None:
    OUT.mkdir(exist_ok=True)
    demo = demo_dims()
    a, c = demo["a"], demo["c"]
    mid = {k: round((a[k] + c[k]) / 2, 4) for k in ("arm_mm", "feed_offset_mm")}
    record = {"ifa_a_tuned": antenna_board("ifa_a_tuned", "A tuned", a),
              "ifa_b_mid": antenna_board("ifa_b_mid", "B mid", mid),
              "ifa_c_untuned": antenna_board("ifa_c_untuned", "C untuned", c)}
    record["cal_oslt"] = cal_board("cal_oslt", OUT / "ifa_a_tuned.kicad_pcb")
    for name, row in record.items():
        pcb = OUT / f"{name}.kicad_pcb"
        ensure_project_file(pcb, fab_profile="jlcpcb_2layer")
        row["sha256"] = hashlib.sha256(pcb.read_bytes()).hexdigest()
    (OUT / "boards.json").write_text(json.dumps(record, indent=1) + "\n")
    print(json.dumps(record, indent=1))


if __name__ == "__main__":
    main()
