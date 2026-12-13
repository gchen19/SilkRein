import re, sys, json
W = re.compile(r'\(wire\s*\(pts\s*\(xy ([\d.\-]+) ([\d.\-]+)\)\s*\(xy ([\d.\-]+) ([\d.\-]+)\)')
def check(path, pin_xy):
    t = open(path).read()
    segs = [tuple(map(float, m)) for m in W.findall(t)]
    def on(x, y):
        if (round(x, 3), round(y, 3)) in pin_xy: return "pin"
        for a, b, c, d in segs:
            if abs(a - c) < 1e-3 and abs(x - a) < 1e-3 and min(b, d) - 1e-3 <= y <= max(b, d) + 1e-3: return "wire"
            if abs(b - d) < 1e-3 and abs(y - b) < 1e-3 and min(a, c) - 1e-3 <= x <= max(a, c) + 1e-3: return "wire"
        return None
    bad = []
    for m in re.finditer(r'\(label "([^"]+)"\s*\(at ([\d.\-]+) ([\d.\-]+)', t):
        if not on(float(m.group(2)), float(m.group(3))): bad.append(("label", m.group(1), m.group(2), m.group(3)))
    for m in re.finditer(r'\(lib_id "power:(?!PWR_FLAG)[^"]+"\)\s*\(at ([\d.\-]+) ([\d.\-]+)[^\n]*\n(?:.*\n){0,8}?\s*\(property "Value" "([^"]+)"', t):
        if not on(float(m.group(1)), float(m.group(2))): bad.append(("glyph", m.group(3), m.group(1), m.group(2)))
    return bad
if __name__ == "__main__":
    d = sys.argv[1]
    prob = json.load(open(d + "/problem.json"))
    pin_xy = {(round(p["x"] * 12.7, 3), round(-p["y"] * 12.7, 3)) for c in prob["chips"] for p in c["pins"]}
    for b in check(d + "/ts.kicad_sch", pin_xy): print(b)
