#!/usr/bin/env python3
"""Generate afe4ch.kicad_sch by hand-placed coordinates (arm A)."""
import json, math, uuid, os, sys
from sx import Q, parse, dump, find, findall

HERE = os.path.dirname(os.path.abspath(__file__))
SYMROOT = "/home/user/.local/opt/AppDir/share/kicad/symbols"
SPEC = "/home/user/SilkRoute/experiments/authoring_ab_1792/specs/afe4ch.spec.json"
PROJECT = "afe4ch"
ROOT_UUID = "5b7e3d1a-4c2f-4e8a-9d61-afe400000001"

_u = [0]


def uid():
    _u[0] += 1
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "afe4ch-sch-%d" % _u[0]))


def r2(v):
    return round(v * 10000) / 10000.0


# ------------------------------------------------------------------ library
_libcache = {}


def load_raw(lib, name):
    p = os.path.join(SYMROOT, lib + ".kicad_symdir", name + ".kicad_sym")
    t = parse(open(p).read())
    return find(t, "symbol")


def load_sym(libid):
    """Return flattened lib symbol (renamed to libid) + pin table."""
    if libid in _libcache:
        return _libcache[libid]
    lib, name = libid.split(":")
    s = load_raw(lib, name)
    ext = find(s, "extends")
    if ext:
        parent = load_raw(lib, ext[1])
        pname = parent[1]
        # child's properties override parent's
        cprops = {p[1]: p for p in findall(s, "property")}
        out = [ "symbol", Q(libid)]
        for item in parent[2:]:
            if isinstance(item, list) and item[0] == "property":
                if item[1] in cprops:
                    out.append(cprops.pop(item[1]))
                else:
                    out.append(item)
            elif isinstance(item, list) and item[0] == "symbol":
                sub = list(item)
                sub[1] = Q(sub[1].replace(pname, name, 1))
                out.append(sub)
            elif isinstance(item, list) and item[0] == "embedded_fonts":
                pass
            else:
                out.append(item)
        # remaining child-only properties: insert after last property
        idx = max(i for i, x in enumerate(out) if isinstance(x, list) and x[0] == "property")
        for p in cprops.values():
            idx += 1
            out.insert(idx, p)
        out.append(["embedded_fonts", "no"])
        # ki_locked from parent isn't in child? keep parent's
        s = out
    else:
        s = list(s)
        s[1] = Q(libid)
    # pins per unit
    pins = {}
    bodies = {}
    for sub in findall(s, "symbol"):
        nm = sub[1]
        unit = int(nm.split("_")[-2])
        for p in findall(sub, "pin"):
            at = find(p, "at")
            num = find(p, "number")[1]
            ln = float(find(p, "length")[1])
            pins.setdefault(unit, {})[str(num)] = (float(at[1]), float(at[2]), float(at[3]), ln, p[1])
        # body bbox
        xs, ys = [], []
        for g in sub:
            if not isinstance(g, list):
                continue
            if g[0] == "rectangle":
                for k in ("start", "end"):
                    v = find(g, k)
                    xs.append(float(v[1])); ys.append(float(v[2]))
            elif g[0] == "polyline":
                for xy in findall(find(g, "pts"), "xy"):
                    xs.append(float(xy[1])); ys.append(float(xy[2]))
            elif g[0] == "circle":
                c = find(g, "center"); rr = float(find(g, "radius")[1])
                xs += [float(c[1]) - rr, float(c[1]) + rr]; ys += [float(c[2]) - rr, float(c[2]) + rr]
        if xs:
            b = bodies.get(unit)
            bb = (min(xs), min(ys), max(xs), max(ys))
            if b:
                bb = (min(b[0], bb[0]), min(b[1], bb[1]), max(b[2], bb[2]), max(b[3], bb[3]))
            bodies[unit] = bb
    props = {p[1]: p for p in findall(s, "property")}
    _libcache[libid] = (s, pins, bodies, props)
    return _libcache[libid]


def xf(px, py, rot, mirror):
    """lib coords (y up) -> schematic offset (y down)."""
    x, y = px, -py
    if mirror == "x":
        y = -y
    elif mirror == "y":
        x = -x
    a = math.radians(rot)
    c, s = round(math.cos(a)), round(math.sin(a))
    return (x * c + y * s, -x * s + y * c)


# ------------------------------------------------------------------ model
symbols = []   # dicts
wires = []     # (x1,y1,x2,y2)
labels = []
texts = []
rects = []
pinpts = []    # (x,y, ref, pin)
bodies_abs = []  # (ref, x1,y1,x2,y2)

spec = json.load(open(SPEC))
parts = {p["ref"]: p for p in spec["parts"]}
pwr_n = [0]
flg_n = [0]


def place(ref, x, y, rot=0, mirror=None, unit=1, refpos=None, valpos=None, value=None,
          libid=None, fp=None, hide_value=False, hide_ref=False):
    if libid is None:
        libid = parts[ref]["symbol"]
        fp = parts[ref]["footprint"]
        value = parts[ref]["value"]
    s, pins, bodies, props = load_sym(libid)
    rec = dict(ref=ref, libid=libid, x=x, y=y, rot=rot, mirror=mirror, unit=unit,
               value=value, fp=fp or "", refpos=refpos, valpos=valpos,
               hide_value=hide_value, hide_ref=hide_ref, pins={})
    for u in (0, unit):
        for num, (px, py, pa, ln, _t) in pins.get(u, {}).items():
            dx, dy = xf(px, py, rot, mirror)
            P = (r2(x + dx), r2(y + dy))
            rec["pins"][num] = P
            pinpts.append((P[0], P[1], ref, num))
        if u in bodies:
            b = bodies[u]
            c1 = xf(b[0], b[1], rot, mirror); c2 = xf(b[2], b[3], rot, mirror)
            bodies_abs.append((ref, x + min(c1[0], c2[0]), y + min(c1[1], c2[1]),
                               x + max(c1[0], c2[0]), y + max(c1[1], c2[1])))
    symbols.append(rec)
    return rec


def power(kind, x, y, rot=0, valpos=None, hide_value=False):
    if kind == "PWR_FLAG":
        flg_n[0] += 1
        ref = "#FLG%02d" % flg_n[0]
    else:
        pwr_n[0] += 1
        ref = "#PWR%02d" % pwr_n[0]
    return place(ref, x, y, rot=rot, libid="power:" + kind, value=kind, fp="",
                 valpos=valpos, hide_value=hide_value, hide_ref=True)


def wire(*pts):
    for a, b in zip(pts, pts[1:]):
        wires.append((r2(a[0]), r2(a[1]), r2(b[0]), r2(b[1])))


def label(name, x, y, angle=0):
    labels.append((name, r2(x), r2(y), angle))


def text(t, x, y, size=1.27, bold=False, justify="left bottom"):
    texts.append((t, x, y, size, bold, justify))


def rect(x1, y1, x2, y2):
    rects.append((x1, y1, x2, y2))


# ------------------------------------------------------------------ layout
Y = [45.72, 86.36, 127.0, 167.64]
J1X, J1Y = 25.4, 106.68
U2X, U2Y = 228.6, 106.68
bend_in = [35.56, 45.72, 43.18, 38.1]
bend_out = [210.82, 203.2, 205.74, 213.36]

j1 = place("J1", J1X, J1Y, mirror="y", refpos=(J1X, J1Y - 8.89, 0, "center"),
           valpos=(J1X - 1.27, J1Y + 8.89, 0, "center"))
u2 = place("U2", U2X, U2Y, refpos=(U2X - 7.62, U2Y - 11.43, 0, "left"),
           valpos=(U2X + 2.54, U2Y + 11.43, 0, "left"))

for k in range(4):
    y = Y[k]
    n = k + 1
    rin, rfb, rg, rout = "R%d" % (4 * k + 1), "R%d" % (4 * k + 2), "R%d" % (4 * k + 3), "R%d" % (4 * k + 4)
    cin, cout = "C%d" % (2 * k + 1), "C%d" % (2 * k + 2)
    d = "D%d" % (k + 2)
    # input RC
    place(rin, 72.39, y, rot=90, refpos=(72.39, y - 2.54, 0, "center"), valpos=(72.39, y + 2.54, 0, "center"))
    place(cin, 83.82, y + 3.81, refpos=(86.36, y + 2.54, 0, "left"), valpos=(86.36, y + 5.08, 0, "left"))
    power("GND", 83.82, y + 7.62)
    # clamp (mirror x: COM up)
    place(d, 101.6, y + 10.16, mirror="x", refpos=(101.6, y + 13.97, 0, "center"),
          valpos=(101.6, y + 16.51, 0, "center"))
    power("GND", 93.98, y + 10.16)
    power("+3V3", 109.22, y + 10.16)
    wire((101.6, y), (101.6, y + 5.08))
    # J1 fan-out
    pj = j1["pins"][str(n)]
    b = bend_in[k]
    wire(pj, (b, pj[1]), (b, y), (68.58, y))
    label("AIN%d_RAW" % n, 50.8, y)
    wire((76.2, y), (83.82, y), (101.6, y), (124.46, y))
    label("AIN%d_F" % n, 104.14, y)
    # op-amp unit
    cx, cy = 132.08, y + 2.54
    place("U1", cx, cy, unit=n, refpos=(cx, cy - 5.08, 0, "left"), valpos=(cx, cy + 5.08, 0, "left"))
    # feedback
    wire((124.46, y + 5.08), (121.92, y + 5.08), (121.92, y + 15.24))
    place(rg, 121.92, y + 19.05, refpos=(124.46, y + 17.78, 0, "left"), valpos=(124.46, y + 20.32, 0, "left"))
    power("GND", 121.92, y + 22.86)
    place(rfb, 133.35, y + 15.24, rot=270, refpos=(133.35, y + 12.7, 0, "center"), valpos=(133.35, y + 17.78, 0, "center"))
    wire((121.92, y + 15.24), (129.54, y + 15.24))
    wire((137.16, y + 15.24), (144.78, y + 15.24), (144.78, y + 2.54))
    label("FB%d" % n, 123.19, y + 15.24)
    # output + anti-alias
    wire((139.7, y + 2.54), (144.78, y + 2.54), (152.4, y + 2.54))
    label("AMP%d" % n, 146.05, y + 2.54)
    place(rout, 156.21, y + 2.54, rot=90, refpos=(156.21, y, 0, "center"), valpos=(156.21, y + 5.08, 0, "center"))
    place(cout, 167.64, y + 6.35, refpos=(170.18, y + 5.08, 0, "left"), valpos=(170.18, y + 7.62, 0, "left"))
    power("GND", 167.64, y + 10.16)
    pa = u2["pins"][str(4 + k)]
    a = bend_out[k]
    wire((160.02, y + 2.54), (167.64, y + 2.54), (a, y + 2.54), (a, pa[1]), pa)
    label("ADC%d" % n, 168.91, y + 2.54)
    text("CH%d" % n, 58.42, y - 7.62, size=1.524, bold=True)

# J1 GND
wire(j1["pins"]["5"], (33.02, j1["pins"]["5"][1]))
power("GND", 33.02, j1["pins"]["5"][1])

# ADC power/decoupling
vdd = u2["pins"]["8"]
wire(vdd, (vdd[0], 81.28), (236.22, 81.28))
power("+3V3", vdd[0], 81.28)
place("C10", 236.22, 85.09, refpos=(238.76, 83.82, 0, "left"), valpos=(238.76, 86.36, 0, "left"))
power("GND", 236.22, 88.9)
power("GND", *u2["pins"]["3"])
# ADDR -> GND
ad = u2["pins"]["1"]
wire(ad, (ad[0] + 2.54, ad[1]))
power("GND", ad[0] + 2.54, ad[1])
for pin, nm in (("2", "ALERT"), ("10", "SCL"), ("9", "SDA")):
    p = u2["pins"][pin]
    wire(p, (p[0] + 5.08, p[1]))
    label(nm, p[0] + 5.08, p[1])

# pull-ups
PX = [256.54, 269.24, 281.94]
PU = [("R20", "ALERT"), ("R19", "SCL"), ("R18", "SDA")]
RAILY = 86.36
wire((251.46, RAILY), (PX[0], RAILY), (PX[1], RAILY), (PX[2], RAILY))
power("+3V3", 251.46, RAILY)
for x, (r, nm) in zip(PX, PU):
    place(r, x, RAILY + 3.81, refpos=(x + 2.54, RAILY + 2.54, 0, "left"), valpos=(x + 2.54, RAILY + 5.08, 0, "left"))
    wire((x, RAILY + 7.62), (x, RAILY + 12.7), (x + 2.54, RAILY + 12.7))
    label(nm, x + 2.54, RAILY + 12.7)

# host connector J2
J2X, J2Y = 322.58, 106.68
j2 = place("J2", J2X, J2Y, refpos=(J2X, J2Y - 8.89, 0, "center"), valpos=(J2X, J2Y + 8.89, 0, "center"))
p1 = j2["pins"]["1"]; p2 = j2["pins"]["2"]
wire(p1, (p1[0] - 7.62, p1[1]))
power("+5V", p1[0] - 7.62, p1[1])
wire(p2, (p2[0] - 17.78, p2[1]))
power("GND", p2[0] - 17.78, p2[1])
for pin, nm in (("3", "SDA"), ("4", "SCL"), ("5", "ALERT")):
    p = j2["pins"][pin]
    wire(p, (p[0] - 5.08, p[1]))
    label(nm, p[0] - 5.08, p[1], angle=180)

# ---------------- power section
PY = 228.6
power("+5V", 68.58, PY)
flg = power("PWR_FLAG", 78.74, PY)
place("C11", 88.9, PY + 3.81, refpos=(91.44, PY + 2.54, 0, "left"), valpos=(91.44, PY + 5.08, 0, "left"))
power("GND", 88.9, PY + 7.62)
u3 = place("U3", 104.14, PY, refpos=(104.14, PY - 6.35, 0, "center"), valpos=(104.14, PY - 3.81, 0, "center"))
wire((68.58, PY), (78.74, PY), (88.9, PY), u3["pins"]["3"])
power("GND", *u3["pins"]["1"])
vo = u3["pins"]["2"]
place("C12", 121.92, PY + 3.81, refpos=(124.46, PY + 2.54, 0, "left"), valpos=(124.46, PY + 5.08, 0, "left"))
power("GND", 121.92, PY + 7.62)
power("+3V3", 129.54, PY)
place("R17", 140.97, PY, rot=90, refpos=(140.97, PY - 2.54, 0, "center"), valpos=(140.97, PY + 2.54, 0, "center"))
wire(vo, (121.92, PY), (129.54, PY), (137.16, PY))
place("D1", 158.75, PY, rot=180, refpos=(157.48, PY - 5.08, 0, "center"), valpos=(156.21, PY + 3.81, 0, "center"))
wire((144.78, PY), (154.94, PY))
label("LED_PWR", 146.05, PY)
power("GND", 162.56, PY)
# GND flag
power("PWR_FLAG", 55.88, PY + 7.62)
wire((55.88, PY + 7.62), (55.88, PY + 10.16))
power("GND", 55.88, PY + 10.16)

# op-amp power unit + decoupling
ux, uy = 190.5, PY + 2.54
u1e = place("U1", ux, uy, unit=5, refpos=(ux + 1.27, uy - 1.27, 0, "left"), valpos=(ux + 1.27, uy + 1.27, 0, "left"))
vp = u1e["pins"]["4"]; vm = u1e["pins"]["11"]
power("+3V3", *vp)
power("GND", *vm)
wire(vp, (205.74, vp[1]))
place("C9", 205.74, vp[1] + 3.81, refpos=(208.28, vp[1] + 2.54, 0, "left"), valpos=(208.28, vp[1] + 5.08, 0, "left"))
power("GND", 205.74, vp[1] + 7.62)

# annotations
text("ANALOG INPUTS", 12.7, 93.98, size=1.524, bold=True)
text("Input RC 10k/100nF (fc 160 Hz) + BAT54S clamp", 66.04, 30.48)
text("Gain = 1 + R2/R3 = 2", 121.92, 30.48)
text("Anti-alias 1k/10nF (fc 16 kHz)", 149.86, 30.48)
text("ADC: ADS1115, I2C addr 0x48", 213.36, 71.12, size=1.524, bold=True)
text("I2C pull-ups", 251.46, 78.74, size=1.524, bold=True)
text("HOST", 316.23, 93.98, size=1.524, bold=True)
text("POWER: 5 V in -> 3.3 V LDO, power LED", 55.88, 213.36, size=1.524, bold=True)
text("Op-amp supply + decoupling", 180.34, 213.36, size=1.524, bold=True)


# ------------------------------------------------------------------ connectivity helpers
def on_seg(px, py, w):
    x1, y1, x2, y2 = w
    eps = 1e-6
    if abs(x1 - x2) < eps:
        return abs(px - x1) < eps and min(y1, y2) - eps <= py <= max(y1, y2) + eps
    if abs(y1 - y2) < eps:
        return abs(py - y1) < eps and min(x1, x2) - eps <= px <= max(x1, x2) + eps
    raise ValueError("diagonal wire %r" % (w,))


def split_wires():
    pts = set()
    for w in wires:
        pts.add((w[0], w[1])); pts.add((w[2], w[3]))
    for p in pinpts:
        pts.add((p[0], p[1]))
    out = []
    for w in wires:
        cuts = [(w[0], w[1]), (w[2], w[3])]
        for p in pts:
            if on_seg(p[0], p[1], w) and p not in cuts:
                cuts.append(p)
        cuts.sort(key=lambda p: (p[0], p[1]))
        for a, b in zip(cuts, cuts[1:]):
            if a != b:
                out.append((a[0], a[1], b[0], b[1]))
    return out


def junctions(ws):
    deg = {}
    for w in ws:
        for p in ((w[0], w[1]), (w[2], w[3])):
            deg[p] = deg.get(p, 0) + 1
    for p in pinpts:
        k = (p[0], p[1])
        if k in deg:
            deg[k] += 1
    return [p for p, d in deg.items() if d >= 3]


def check(ws):
    probs = []
    # wires through bodies
    for w in ws:
        for (ref, x1, y1, x2, y2) in bodies_abs:
            if ref.startswith("#"):
                continue
            # segment vs rect interior (shrink rect slightly)
            ax1, ax2 = sorted((w[0], w[2])); ay1, ay2 = sorted((w[1], w[3]))
            if ax2 > x1 + 0.2 and ax1 < x2 - 0.2 and ay2 > y1 + 0.2 and ay1 < y2 - 0.2:
                probs.append("wire %r crosses body of %s" % (w, ref))
    # dangling wire ends
    pinset = {(p[0], p[1]) for p in pinpts}
    deg = {}
    for w in ws:
        for p in ((w[0], w[1]), (w[2], w[3])):
            deg[p] = deg.get(p, 0) + 1
    for p, d in deg.items():
        if d == 1 and p not in pinset and not any(abs(l[1] - p[0]) < 1e-6 and abs(l[2] - p[1]) < 1e-6 for l in labels):
            probs.append("dangling wire end at %r" % (p,))
    # unconnected pins
    for p in pinpts:
        if (p[0], p[1]) not in deg:
            # pin touching another pin directly?
            others = [q for q in pinpts if (q[0], q[1]) == (p[0], p[1]) and q is not p]
            if not others:
                probs.append("pin %s.%s at %r has no wire" % (p[2], p[3], (p[0], p[1])))
    # wire crossings (X) of different wires without junction
    hs = [w for w in ws if w[1] == w[3]]
    vs = [w for w in ws if w[0] == w[2]]
    for h in hs:
        for v in vs:
            x, y = v[0], h[1]
            if min(h[0], h[2]) < x < max(h[0], h[2]) and min(v[1], v[3]) < y < max(v[1], v[3]):
                probs.append("crossing at %r" % ((x, y),))
    # labels on wire
    for l in labels:
        if not any(on_seg(l[1], l[2], w) for w in ws):
            probs.append("label %s not on wire" % l[0])
    return probs


# ------------------------------------------------------------------ emit
def eff(size=1.27, justify=None, hide=False, bold=False):
    e = ["effects", ["font", ["size", size, size]] + ([["bold", "yes"]] if bold else [])]
    if justify:
        e.append(["justify"] + justify.split())
    if hide:
        e.append(["hide", "yes"])
    return e


def prop(name, val, x, y, ang=0, justify=None, hide=False):
    p = ["property", Q(name), Q(val), ["at", r2(x), r2(y), ang]]
    if hide:
        p.append(["hide", "yes"])
    p += [["show_name", "no"], ["do_not_autoplace", "no"], eff(justify=justify)]
    return p


def emit():
    ws = split_wires()
    js = junctions(ws)
    probs = check(ws)
    for p in probs:
        print("CHECK:", p)
    out = ["kicad_sch", ["version", "20260306"], ["generator", Q("eeschema")],
           ["generator_version", Q("10.0")], ["uuid", Q(ROOT_UUID)], ["paper", Q("A3")],
           ["title_block", ["title", Q("4-Channel Analog Front End")], ["date", Q("2026-09-28")],
            ["rev", Q("A")], ["company", Q("afe4ch")],
            ["comment", 1, Q("MCP6004 gain-2 buffers -> ADS1115 16-bit ADC over I2C")]]]
    libs = ["lib_symbols"]
    seen = []
    for s in symbols:
        if s["libid"] not in seen:
            seen.append(s["libid"])
            libs.append(load_sym(s["libid"])[0])
    out.append(libs)
    for j in js:
        out.append(["junction", ["at", j[0], j[1]], ["diameter", 0], ["color", 0, 0, 0, 0], ["uuid", Q(uid())]])
    for w in ws:
        out.append(["wire", ["pts", ["xy", w[0], w[1]], ["xy", w[2], w[3]]],
                    ["stroke", ["width", 0], ["type", "default"]], ["uuid", Q(uid())]])
    for (x1, y1, x2, y2) in rects:
        out.append(["rectangle", ["start", x1, y1], ["end", x2, y2],
                    ["stroke", ["width", 0], ["type", "dash"]], ["fill", ["type", "none"]], ["uuid", Q(uid())]])
    for (t, x, y, size, bold, just) in texts:
        out.append(["text", Q(t), ["exclude_from_sim", "no"], ["at", x, y, 0],
                    eff(size=size, justify=just, bold=bold), ["uuid", Q(uid())]])
    for (nm, x, y, a) in labels:
        just = "left bottom" if a == 0 else "right bottom"
        out.append(["label", Q(nm), ["at", x, y, a], eff(justify=just), ["uuid", Q(uid())]])
    for s in symbols:
        libsym, pins, bodies, props = load_sym(s["libid"])
        e = ["symbol", ["lib_id", Q(s["libid"])], ["at", r2(s["x"]), r2(s["y"]), s["rot"]]]
        if s["mirror"]:
            e.append(["mirror", s["mirror"]])
        e += [["unit", s["unit"]], ["body_style", 1], ["exclude_from_sim", "no"], ["in_bom", "yes"],
              ["on_board", "yes"], ["in_pos_files", "yes"], ["dnp", "no"], ["uuid", Q(uid())]]
        is_pwr = s["libid"].startswith("power:")

        def libpos(pname):
            pp = props[pname]
            at = find(pp, "at")
            dx, dy = xf(float(at[1]), float(at[2]), s["rot"], s["mirror"])
            return s["x"] + dx, s["y"] + dy

        # Reference
        if s["refpos"]:
            x, y, a, j = s["refpos"]
            a = 90 if s["rot"] in (90, 270) else a
            e.append(prop("Reference", s["ref"], x, y, a, None if j == "center" else j, hide=s["hide_ref"]))
        else:
            x, y = libpos("Reference")
            e.append(prop("Reference", s["ref"], x, y, 0, None, hide=s["hide_ref"] or is_pwr))
        if s["valpos"]:
            x, y, a, j = s["valpos"]
            a = 90 if s["rot"] in (90, 270) else a
            e.append(prop("Value", s["value"], x, y, a, None if j == "center" else j, hide=s["hide_value"]))
        else:
            x, y = libpos("Value")
            e.append(prop("Value", s["value"], x, y, 0, None, hide=s["hide_value"]))
        e.append(prop("Footprint", s["fp"], s["x"], s["y"], 0, None, hide=True))
        ds = props.get("Datasheet")
        e.append(prop("Datasheet", ds[2] if ds else "", s["x"], s["y"], 0, None, hide=True))
        de = props.get("Description")
        e.append(prop("Description", de[2] if de else "", s["x"], s["y"], 0, None, hide=True))
        units = set([0, s["unit"]])
        for u in units:
            for num in pins.get(u, {}):
                e.append(["pin", Q(num), ["uuid", Q(uid())]])
        e.append(["instances", ["project", Q(PROJECT), ["path", Q("/" + ROOT_UUID),
                                                         ["reference", Q(s["ref"])], ["unit", s["unit"]]]]])
        out.append(e)
    out.append(["sheet_instances", ["path", Q("/"), ["page", Q("1")]]])
    out.append(["embedded_fonts", "no"])
    open(os.path.join(HERE, PROJECT + ".kicad_sch"), "w").write(dump(out) + "\n")
    print("symbols", len(symbols), "wires", len(ws), "junctions", len(js), "labels", len(labels), "problems", len(probs))


emit()
