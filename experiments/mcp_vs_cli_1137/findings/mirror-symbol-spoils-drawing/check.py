"""mirror_symbol on a hand-made sheet: a two-pin connector, a capacitor beside it, a supply and a ground symbol.

Two edits, each on a fresh copy: J1 mirrored left to right, C1 mirrored left to right. Both keep the netlist. The
drawing is judged by SilkRein's own score_schematic (lens "eyeball") before and after, only new lethal or hard
findings count, and by the wires in the file: none may touch the box of J1 or run across the arrow of +3V3. A
warning alone does not pass: lex_delta says "regressed" already, and the file is written all the same.
"""
import re
from collections import Counter

TITLE = "mirror_symbol draws a wire along the part's own box and through a supply arrow, and prints its value over the next part"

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
    _lib("Device:C", f"(polyline (pts (xy -2.032 0.762) (xy 2.032 0.762)) {LINE}) (polyline (pts (xy -2.032 -0.762) (xy 2.032 -0.762)) {LINE})",
         _pin("passive", 0, 3.81, 270, 2.794, 1) + _pin("passive", 0, -3.81, 90, 2.794, 2)),
    _lib("Connector_Generic:Conn_01x02", f"(rectangle (start -1.27 1.27) (end 1.27 -3.81) {LINE})",
         _pin("passive", -5.08, 0, 0, 3.81, 1) + _pin("passive", -5.08, -2.54, 0, 3.81, 2)),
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

    def part(self, lib, ref, value, x, y, rot, value_at, ref_at=None, mirror=""):
        level = -rot % 180  # KiCad adds the angle of the symbol to that of its texts
        just = f"(justify {'right' if mirror else 'left'})" if ref_at else ""  # a mirrored symbol mirrors its texts
        ref_text = f"(at {ref_at[0]} {ref_at[1]} {level}) (effects (font (size 1.27 1.27)) {just})" if ref_at else f"(at {x} {y} 0) {HIDE}"
        val = (f"(at {value_at[0]} {value_at[1]} {level}) (effects (font (size 1.27 1.27)) {just})" if value_at else f"(at {x} {y} 0) {HIDE}")
        self.items.append(
            f'(symbol (lib_id "{lib}") (at {x} {y} {rot}) {mirror} (unit 1) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no) {self._id()} '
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


def _sheet(gap):
    """``gap``: mm from the pins of the connector to the capacitor."""
    x = 44.45 + gap
    s = Sheet()
    s.part("Connector_Generic:Conn_01x02", "J1", "VIN 8-24V", 39.37, 95.25, 0, (38.1, 91.44), (38.1, 88.9), "(mirror y)")
    s.part("Device:C", "C1", "100uF 35V", x, 99.06, 0, (x + 3.175, 97.79), (x + 3.175, 100.33))
    s.part("power:+3V3", "#PWR02", "+3V3", x, 95.25, 0, (x, 91.44))
    s.part("power:GND", "#PWR01", "GND", x, 102.87, 0, None)
    s.wire(44.45, 95.25, x, 95.25)
    s.wire(44.45, 97.79, 46.99, 97.79).wire(46.99, 97.79, 46.99, 102.87).wire(46.99, 102.87, x, 102.87)
    return s


def _defects(run, path):
    got = run.tool("score_schematic", {"sch_path": str(path), "lens": "eyeball"})
    return Counter(v["kind"] for tier in ("lethal", "hard") for v in got["violations"][tier])


def _wires_on_symbols(text, gap):
    """Wires that touch the box of J1 (the same mirrored or not) or run over the arrow of +3V3 past its pin."""
    x = 44.45 + gap
    symbols = {"box of J1": (38.1, 93.98, 40.64, 99.06), "arrow of +3V3": (x - 0.7, 92.8, x + 0.7, 95.15)}
    wires = [tuple(map(float, m)) for m in re.findall(
        r"\(wire\s+\(pts\s+\(xy ([\d.-]+) ([\d.-]+)\)\s*\(xy ([\d.-]+) ([\d.-]+)\)", text)]
    return [name for name, (x0, y0, x1, y1) in symbols.items() for a, b, c, d in wires
            if min(a, c) <= x1 and max(a, c) >= x0 and min(b, d) <= y1 and max(b, d) >= y0]


def _mirror(run, name, ref, axis, gap):
    path = run.tmp / f"{name}.kicad_sch"
    path.write_text(_sheet(gap).text())
    before = _defects(run, path)
    if before or _wires_on_symbols(path.read_text(), gap):
        raise RuntimeError(f"the sheet is not clean before the edit: {before}")
    got = run.tool("mirror_symbol", {"sch_path": str(path), "ref": ref, "axis": axis})
    if got.get("error_type") == "internal":  # a crash leaves the sheet as it was; that is no refusal
        raise RuntimeError(f"mirror_symbol crashed: {got.get('error')}")
    new = _defects(run, path) - before
    on = _wires_on_symbols(path.read_text(), gap)
    refused = got.get("ok") is False and not got.get("written")
    return {"ok": got.get("ok"), "written": bool(got.get("written")), "new_defects": dict(new), "wires_on": on,
            "warnings": got.get("warnings"), "good": refused or (got.get("ok") is True and not new and not on)}


def _judge(rows):
    return {"fixed": all(r["good"] for r in rows.values()), "measured": rows,
            "want": "no new lethal or hard finding and no wire on a symbol after the edit, or the tool refuses the edit"}


def check(run):
    return _judge({"J1": _mirror(run, "j1", "J1", "y", 7.62), "C1": _mirror(run, "c1", "C1", "y", 7.62)})


def control(run):
    # the same capacitor with 25 mm of clear paper on its left
    got = _judge({"C1": _mirror(run, "c1", "C1", "y", 38.1)})
    got["fixed"] = got["fixed"] and got["measured"]["C1"]["written"]  # nothing is in the way, so it must be done
    return got
