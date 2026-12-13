import re, sys, math, json
def load(path):
    s = open(path).read()
    out = {}
    # split footprints
    idx = [m.start() for m in re.finditer(r'\n\t\(footprint ', s)] + [len(s)]
    for a, b in zip(idx, idx[1:]):
        blk = s[a:b]
        m = re.search(r'\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)', blk)
        fx, fy, fr = float(m.group(1)), float(m.group(2)), float(m.group(3) or 0)
        ref = re.search(r'\(property "Reference" "([^"]+)"', blk).group(1)
        pads = []
        for pm in re.finditer(r'\(pad "([^"]*)" (\w+) (\w+)\s*\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)\s*\(size ([-\d.]+) ([-\d.]+)\)(.*?)(?=\n\t\t\(pad |\n\t\t\(model|\n\t\t\(embedded|\n\t\)$|\Z)', blk, re.S):
            n, typ, shape, px, py, pr, sx, sy, rest = pm.groups()
            px, py = float(px), float(py)
            t = math.radians(fr)
            wx = fx + px*math.cos(t) + py*math.sin(t); wy = fy - px*math.sin(t) + py*math.cos(t)
            net = re.search(r'\(net \d+ "([^"]*)"\)', rest)
            pads.append((n, round(wx, 3), round(wy, 3), net.group(1) if net else None, float(sx), float(sy)))
        out[ref] = {"at": (fx, fy, fr), "pads": pads}
    return out
if __name__ == "__main__":
    d = load(sys.argv[1]); OX, OY = 100.0, 80.0
    for ref in sys.argv[2:] or sorted(d):
        f = d[ref]; print(ref, f["at"], " ".join(f"{n}:{net}@({x-OX:.2f},{y-OY:.2f})" for n, x, y, net, sx, sy in f["pads"]))
