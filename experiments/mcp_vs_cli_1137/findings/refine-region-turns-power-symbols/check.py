"""refine_region on a small hand-made sheet: two resistors, a supply and a ground symbol, one net label.

The ground symbol under R1 has 1.27 mm of clear paper below it, and the name of the +3V3 symbol above R1 touches
a net label. KiCad draws a power symbol's name at (angle of the text + angle of the symbol), so a tool
that turns the symbol has to turn and move the name as well. On both sheets a label lies on a third part, far
from the two symbols: the tool has to go on turning that one, so a refine_region that does nothing does not pass.
"""
import re

TITLE = "refine_region turns ground symbols sideways and lays rail names on their side, and reports it as an improvement"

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


def _glyphs(text):
    """Of every power symbol: (net, angle, angle its visible name is drawn at, how far the name is along the arrow)."""
    out = []
    for m in re.finditer(r'\(symbol\s+\(lib_id\s+"power:([^"]+)"\)\s*\(at\s+([\d.-]+)\s+([\d.-]+)\s*([\d.-]*)\)', text):
        value = re.compile(r'\(property\s+"Value"\s+"[^"]*"\s*\(at\s+([\d.-]+)\s+([\d.-]+)\s*([\d.-]*)\)').search(text, m.end())
        rot = float(m.group(4) or 0) % 360
        ax, ay = {0: (0, -1), 90: (-1, 0), 180: (0, 1), 270: (1, 0)}[int(rot)]  # where a supply arrow points
        along = (float(value.group(1)) - float(m.group(2))) * ax + (float(value.group(2)) - float(m.group(3))) * ay
        out.append({"net": m.group(1), "at": [float(m.group(2)), float(m.group(3))], "rot": rot,
                    "name_angle": (float(value.group(3) or 0) + rot) % 180, "name_along": round(along, 2)})
    return out


def _judge(run, sheet):
    path = run.tmp / "sheet.kicad_sch"
    path.write_text(sheet.text())
    before = run.tool("score_schematic", {"sch_path": str(path), "lens": "eyeball"})
    got = run.tool("refine_region", {"sch_path": str(path), "x0": 0, "y0": 0, "x1": 297, "y1": 210})
    glyphs = _glyphs(path.read_text())
    ground = [g for g in glyphs if g["net"] == "GND"]
    rails = [g for g in glyphs if g["net"] != "GND"]
    turned = [m["name"] for m in got.get("moves", []) if m["kind"] == "label"]
    ok = (got.get("ok") is True and len(ground) == 1 and len(rails) == 1 and ground[0]["rot"] == 0
          and all(g["name_angle"] == 0 and g["name_along"] > 2.54 for g in rails) and "STRAY" in turned)
    return {"fixed": ok,
            "measured": {"score_before": before.get("lex"), "ground_angle": [g["rot"] for g in ground],
                         "rail_angle": [g["rot"] for g in rails],
                         "rail_name_angle": [g["name_angle"] for g in rails], "rail_name_mm_along_arrow": [g["name_along"] for g in rails],
                         "cost": [got.get("before", {}).get("cost"), got.get("after", {}).get("cost")],
                         "moves": [f"{m['kind']} {m['name']} {m['rotation']}" for m in got.get("moves", [])]},
            "want": "the ground symbol still points down (angle 0), the rail's name is drawn level beyond the tip of its arrow, and "
                    "the label STRAY, which lies on a part, is turned"}


def _sheet(gap, label_x):
    s = Sheet()
    # a rail on a resistor to ground, and the box of a second part ``gap`` mm below the point of the ground symbol
    s.part("Device:R", "R1", "10k", 101.6, 76.2, 0, (104.14, 77.47), (104.14, 74.93))
    s.part("power:+3V3", "#PWR02", "+3V3", 101.6, 72.39, 0, (101.6, 68.58))
    s.part("power:GND", "#PWR01", "GND", 101.6, 80.01, 0, None)
    s.part("Device:R", "R2", "10k", 101.6, 80.01 + 2.54 + gap + 1.016, 90, (107.95, 85.09), (107.95, 82.55))
    s.label("SENSE", label_x, 69.4, 0, "left bottom")
    # a net label that is drawn over a third part: something the tool has to turn
    s.part("Device:R", "R3", "10k", 129.54, 76.2, 0, (132.08, 78.74), (132.08, 80.01))
    s.label("STRAY", 127.0, 76.2, 0, "left")
    return s


def check(run):
    # 1.27 mm of clear paper under the ground symbol (as on the drawn sheet of the b2_sensor brief); the first
    # letter of SENSE touches the last of +3V3, so the tool may move the rail, but its name has to stay level
    return _judge(run, _sheet(1.27, 103.2))


def control(run):
    # the same parts with room around both symbols
    return _judge(run, _sheet(12.7, 106.68))
