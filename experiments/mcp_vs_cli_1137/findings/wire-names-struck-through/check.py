"""build_project with sch_gd_levers {"wire_net_names": true}, which writes the net's name on each drawn wire.

Five parts, one signal through two resistors. KiCad writes a label with "(justify left)" centred on its own wire and
one with "(justify left bottom)" above it, so a name in the middle of a wire needs the second form (or, for a flag,
a place at the end of the wire). Lengths: KiCad draws a letter 1.04 mm wide at the 1.27 mm size (SVG export).
Two builds: the default, where one name of each net becomes a flag, and single_sheet_global_labels=False, where all
stay plain labels. In the second the names come from the lever alone (without it none of the three nets has its
name), so a repair that ignores the lever does not pass.
"""
import re
import xml.etree.ElementTree as ET

TITLE = "wire_net_names writes each net name onto its wire, so the wire strikes the name through"

FONT = "(effects (font (size 1.27 1.27)))"
HIDE = "(effects (font (size 1.27 1.27)) (hide yes))"
LINE = "(stroke (width 0) (type default)) (fill (type none))"


def _pin(kind, x, y, angle, length, number, hidden=""):
    return f'(pin {kind} line (at {x} {y} {angle}) (length {length}) {hidden} (name "~" {FONT}) (number "{number}" {FONT}))'


def _lib(name, body, pins, power=False):
    short = name.split(":")[1]
    return (f'(symbol "{name}" {"(power)" if power else ""} (pin_numbers (hide yes)) (pin_names (offset 0) (hide yes)) '
            f'(exclude_from_sim no) (in_bom yes) (on_board yes) (property "Reference" "X" (at 0 0 0) {HIDE}) '
            f'(property "Value" "{short}" (at 0 0 0) {FONT}) (symbol "{short}_0_1" {body}) (symbol "{short}_1_1" {pins}))')


LIB = "".join([
    _lib("Device:R", f"(rectangle (start -1.016 -2.54) (end 1.016 2.54) {LINE})",
         _pin("passive", 0, 3.81, 270, 1.27, 1) + _pin("passive", 0, -3.81, 90, 1.27, 2)),
    _lib("power:GND", f"(polyline (pts (xy 0 0) (xy 0 -1.27) (xy 1.27 -1.27) (xy 0 -2.54) (xy -1.27 -1.27) (xy 0 -1.27)) {LINE})",
         _pin("power_in", 0, 0, 270, 0, 1), True),
    _lib("power:+3V3", f"(polyline (pts (xy -0.762 1.27) (xy 0 2.54)) {LINE}) (polyline (pts (xy 0 0) (xy 0 2.54)) {LINE}) "
         f"(polyline (pts (xy 0 2.54) (xy 0.762 1.27)) {LINE})", _pin("power_in", 0, 0, 90, 0, 1), True)])


class Sheet:
    def __init__(self):
        self.items, self.n = [], 0

    def _id(self):
        self.n += 1
        return f'(uuid "00000000-0000-4000-8000-{self.n:012d}")'

    def part(self, lib, ref, value, x, y, rot, value_at, ref_at=None):
        level = -rot % 180  # KiCad adds the angle of the symbol to that of its texts
        ref_text = f"(at {ref_at[0]} {ref_at[1]} {level}) (effects (font (size 1.27 1.27)) (justify left))" if ref_at else f"(at {x} {y} 0) {HIDE}"
        just = "(justify left)" if ref_at else ""
        val = (f"(at {value_at[0]} {value_at[1]} {level}) (effects (font (size 1.27 1.27)) {just})" if value_at else f"(at {x} {y} 0) {HIDE}")
        self.items.append(
            f'(symbol (lib_id "{lib}") (at {x} {y} {rot}) (unit 1) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no) {self._id()} '
            f'(property "Reference" "{ref}" {ref_text}) (property "Value" "{value}" {val}) '
            f'(instances (project "" (path "/00000000-0000-4000-8000-00000000ffff" (reference "{ref}") (unit 1)))))')
        return self

    def wire(self, x0, y0, x1, y1):
        self.items.append(f"(wire (pts (xy {x0} {y0}) (xy {x1} {y1})) (stroke (width 0) (type default)) {self._id()})")
        return self

    def label(self, name, x, y, angle, justify):
        self.items.append(f'(label "{name}" (at {x} {y} {angle}) (effects (font (size 1.27 1.27)) (justify {justify})) {self._id()})')
        return self

    def text(self):
        return ('(kicad_sch (version 20250114) (generator "eeschema") (generator_version "9.0") (uuid "00000000-0000-4000-8000-00000000ffff") '
                f'(paper "A4") (lib_symbols {LIB}) {" ".join(self.items)} (sheet_instances (path "/" (page "1"))) (embedded_fonts no))\n')


def _struck(text):
    """Labels whose letters have a wire of the sheet running through more than half of their length."""
    wires = [tuple(map(float, m.groups())) for m in re.finditer(
        r"\(wire\s+\(pts\s+\(xy ([\d.-]+) ([\d.-]+)\)\s*\(xy ([\d.-]+) ([\d.-]+)\)", text)]
    out, names = [], []
    for m in re.finditer(r'\((label|global_label|hierarchical_label)\s+"([^"]+)"(.*?)\(uuid', text, re.DOTALL):
        kind, name, body = m.groups()
        x, y, angle = map(float, re.search(r"\(at ([\d.-]+) ([\d.-]+) ([\d.-]+)\)", body).groups())
        justify = (re.search(r"\(justify ([^)]*)\)", body) or re.match("()", "")).group(1).split()
        names.append(name)
        if kind == "label" and ("bottom" in justify or "top" in justify):
            continue  # written beside the wire
        left = "left" in justify or ("right" not in justify and angle in (0, 90))
        level = angle % 180 == 0
        length = 1.04 * len(name)
        sign = 1 if left == level else -1  # level text runs right from "left"; upright text runs up (y falls)
        a = x if level else y
        lo, hi = sorted((a, a + sign * length))
        covered = 0.0
        for x0, y0, x1, y1 in wires:
            along, across = ((x0, x1), (y0, y1)) if level else ((y0, y1), (x0, x1))
            if across[0] == across[1] and abs(across[0] - (y if level else x)) < 0.05:
                covered += max(0.0, min(hi, max(along)) - max(lo, min(along)))
        if covered > length / 2:
            out.append(f"{kind} {name}: {covered:.1f} of {length:.1f} mm")
    return out, names


def _judge(run, path, wanted):
    struck, _names = _struck(path.read_text())
    net = run.tmp / "net.xml"
    run.kicad("sch", "export", "netlist", "--format", "kicadxml", "-o", net, path)
    nets = {n.get("name").lstrip("/") for n in ET.parse(net).getroot().iter("net")}
    lost = sorted(set(wanted) - nets)
    return {"fixed": not struck and not lost, "measured": {"struck_through": struck, "names_not_on_the_sheet": lost},
            "want": "every net keeps its name and no name has its own wire running through it"}


SPEC = {
    "parts": [
        {"ref": "J1", "value": "IN", "symbol": "Connector_Generic:Conn_01x02", "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"},
        {"ref": "R1", "value": "10k", "symbol": "Device:R", "footprint": "Resistor_SMD:R_0603_1608Metric"},
        {"ref": "R2", "value": "10k", "symbol": "Device:R", "footprint": "Resistor_SMD:R_0603_1608Metric"},
        {"ref": "C1", "value": "100nF", "symbol": "Device:C", "footprint": "Capacitor_SMD:C_0603_1608Metric"},
        {"ref": "J2", "value": "OUT", "symbol": "Connector_Generic:Conn_01x02", "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"}],
    "nets": [{"name": "SIG_IN", "nodes": [["J1", "1"], ["R1", "1"]]},
             {"name": "SIG_MID", "nodes": [["R1", "2"], ["R2", "1"], ["C1", "1"]]},
             {"name": "SIG_OUT", "nodes": [["R2", "2"], ["J2", "1"]]},
             {"name": "GND", "nodes": [["J1", "2"], ["C1", "2"], ["J2", "2"]]}]}


def check(run):
    rows = {}
    for name, more in (("with_flags", {}), ("plain_labels", {"single_sheet_global_labels": False})):
        got = run.tool("build_project", {"spec": SPEC, "out_dir": str(run.tmp / name), "project_name": "named",
                                         "sch_gd_levers": {"wire_net_names": True}, **more})
        path = run.tmp / name / "named.kicad_sch"
        if not path.exists():
            raise RuntimeError(f"no schematic: {str(got)[:500]}")
        rows[name] = _judge(run, path, ["SIG_IN", "SIG_MID", "SIG_OUT", "GND"])
    return {"fixed": all(r["fixed"] for r in rows.values()), "measured": {n: r["measured"] for n, r in rows.items()},
            "want": rows["with_flags"]["want"]}


def control(run):
    # by hand: two resistors in line, the name of the net between them above its wire
    s = Sheet()
    s.part("Device:R", "R1", "10k", 101.6, 76.2, 90, (101.6, 72.39), (101.6, 69.85))
    s.part("Device:R", "R2", "10k", 129.54, 76.2, 90, (129.54, 72.39), (129.54, 69.85))
    s.wire(105.41, 76.2, 125.73, 76.2)
    s.label("SIG_MID", 111.76, 76.2, 0, "left bottom")
    path = run.tmp / "hand.kicad_sch"
    path.write_text(s.text())
    return _judge(run, path, ["SIG_MID"])
