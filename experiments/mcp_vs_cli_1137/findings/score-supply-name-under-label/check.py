"""score_schematic on a hand-made sheet where the name of a net is printed over the name of a supply symbol.

One resistor with a +3V3 symbol on top; KiCad draws "+3V3" centred at (101.6, 68.58), 1.27 mm high and about 5 mm
wide. The label "SENSE" is written at (99.5, 69.4), so its letters lie on those of the supply: neither can be read.
"""

TITLE = "score_schematic reports nothing when a net label is printed over the name of a supply symbol"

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


def _score(run, name, sheet):
    path = run.tmp / f"{name}.kicad_sch"
    path.write_text(sheet.text())
    got = run.tool("score_schematic", {"sch_path": str(path), "lens": "eyeball"})
    return {"lethal_hard_soft": (got.get("lex") or [None])[:3],
            "kinds": [v["kind"] for tier in ("lethal", "hard", "soft") for v in got.get("violations", {}).get(tier, [])]}


def _sheet(label_x, label_y):
    s = Sheet()
    s.part("Device:R", "R1", "10k", 101.6, 76.2, 0, (104.14, 77.47), (104.14, 74.93))
    s.part("power:+3V3", "#PWR02", "+3V3", 101.6, 72.39, 0, (101.6, 68.58))
    s.label("SENSE", label_x, label_y, 0, "left bottom")
    return s


def _judge(run, over):
    on, clear = _score(run, "over", _sheet(*over)), _score(run, "clear", _sheet(114.3, 69.4))
    beside = _score(run, "beside", _sheet(104.9, 69.4))  # starts 1 mm right of the last letter: two texts side by side
    return {"fixed": sum(on["lethal_hard_soft"]) > 0 and clear["lethal_hard_soft"] == beside["lethal_hard_soft"] == [0, 0, 0],
            "measured": {"label_over_text": on, "same_label_12_mm_away": clear, "same_label_beside_the_name": beside},
            "want": "at least one lethal, hard or soft finding for the overprinted label, none for the same label beside the name or in clear paper"}


def check(run):
    return _judge(run, (99.5, 69.4))


def control(run):
    # the same label, printed over the value of the resistor instead
    return _judge(run, (103.6, 78.3))
