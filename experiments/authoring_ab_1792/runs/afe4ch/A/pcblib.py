"""Helpers to build a KiCad 10 .kicad_pcb from stock footprints (arm A, hand-written)."""
import json, math, os, uuid, copy
from sx import Q, parse, dump, find, findall

FPROOT = "/home/user/.local/opt/AppDir/share/kicad/footprints"
HERE = os.path.dirname(os.path.abspath(__file__))
REFBOARD = os.path.join(HERE, "..", "ref", "ecc83", "ecc83-pp.kicad_pcb")
OX, OY = 100.0, 100.0      # board-local origin in KiCad coordinates

_n = [0]


def uid(tag="x"):
    _n[0] += 1
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "afe4ch-pcb-%s-%d" % (tag, _n[0])))


def r4(v):
    v = round(v * 10000) / 10000.0
    return 0.0 if v == 0 else v


POWER_NETS = ("GND", "+3V3", "+5V")


def kn(net):
    return net if (net in POWER_NETS or net.startswith("/")) else "/" + net


def rot(x, y, deg):
    """KiCad footprint rotation (CCW on screen, y down)."""
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return (x * c + y * s, -x * s + y * c)


class Board:
    def __init__(self, spec, sch_path):
        self.spec = spec
        self.parts = {p["ref"]: p for p in spec["parts"]}
        self.pin_net = {}
        for n in spec["nets"]:
            for ref, pin in n["nodes"]:
                self.pin_net[(ref, pin)] = n["name"]
        self.fps = {}        # ref -> dict
        self.tracks = []     # (x1,y1,x2,y2,w,layer,net)
        self.vias = []       # (x,y,size,drill,net)
        self.zones = []
        self.graphics = []
        self.texts = []
        # symbol uuids from schematic for parity paths
        self.sym_uuid = {}
        self.sym_props = {}
        t = parse(open(sch_path).read())
        for s in findall(t, "symbol"):
            if find(s, "lib_id") is None:
                continue
            ref = None
            for p in findall(s, "property"):
                if p[1] == "Reference":
                    ref = p[2]
            unit = int(find(s, "unit")[1])
            if ref and not ref.startswith("#"):
                if ref not in self.sym_uuid or unit == 1:
                    self.sym_uuid[ref] = find(s, "uuid")[1]
                    self.sym_props[ref] = {p[1]: p[2] for p in findall(s, "property")}

    # ---------------------------------------------------------- footprints
    def place(self, ref, x, y, r=0, reftext=None):
        lib, name = self.parts[ref]["footprint"].split(":")
        mod = parse(open(os.path.join(FPROOT, lib + ".pretty", name + ".kicad_mod")).read())
        pads = {}
        for p in findall(mod, "pad"):
            at = find(p, "at")
            px, py = float(at[1]), float(at[2])
            dx, dy = rot(px, py, r)
            size = find(p, "size")
            pads.setdefault(str(p[1]), []).append(dict(x=x + dx, y=y + dy, lx=px, ly=py,
                                                  w=float(size[1]), h=float(size[2]), kind=p[2]))
        crt = []
        for g in mod:
            if isinstance(g, list) and g[0] in ("fp_line", "fp_rect", "fp_poly") and find(g, "layer")[1] == "F.CrtYd":
                for k in ("start", "end"):
                    v = find(g, k)
                    if v:
                        crt.append((float(v[1]), float(v[2])))
                pts = find(g, "pts")
                if pts:
                    for xy in findall(pts, "xy"):
                        crt.append((float(xy[1]), float(xy[2])))
        cx = [rot(a, b, r) for a, b in crt]
        bbox = (x + min(c[0] for c in cx), y + min(c[1] for c in cx), x + max(c[0] for c in cx), y + max(c[1] for c in cx))
        silk = []
        for g in mod:
            if isinstance(g, list) and g[0] in ("fp_line", "fp_rect", "fp_poly", "fp_circle", "fp_arc") and find(g, "layer")[1] == "F.SilkS":
                pts = []
                for k in ("start", "end", "mid", "center"):
                    v = find(g, k)
                    if v:
                        pts.append((float(v[1]), float(v[2])))
                pp = find(g, "pts")
                if pp:
                    pts += [(float(a[1]), float(a[2])) for a in findall(pp, "xy")]
                if g[0] == "fp_circle":
                    c = find(g, "center"); e = find(g, "end")
                    rr = math.hypot(float(e[1]) - float(c[1]), float(e[2]) - float(c[2]))
                    pts += [(float(c[1]) - rr, float(c[2]) - rr), (float(c[1]) + rr, float(c[2]) + rr)]
                tp = [rot(a, b, r) for a, b in pts]
                if g[0] == "fp_line" or (g[0] == "fp_poly" and len(tp) > 4):
                    if g[0] == "fp_poly":
                        tp = tp + [tp[0]]
                    silk.append(("seg", [(x + a, y + b) for a, b in tp]))
                else:
                    xs = [x + a for a, b in tp]; ys = [y + b for a, b in tp]
                    silk.append(("box", [(min(xs), min(ys)), (max(xs), max(ys))]))
        self.fps[ref] = dict(ref=ref, lib=lib, name=name, mod=mod, x=x, y=y, r=r, pads=pads, crt=bbox,
                             reftext=reftext, silk=silk)
        return self.fps[ref]

    def P(self, ref, pad, i=0):
        p = self.fps[ref]["pads"][str(pad)][i]
        return (r4(p["x"]), r4(p["y"]))

    def net_of(self, ref, pad):
        return self.pin_net.get((ref, str(pad)))

    # ---------------------------------------------------------- copper
    def track(self, net, pts, w=0.25, layer="F.Cu"):
        pts = [self._pt(p) for p in pts]
        for a, b in zip(pts, pts[1:]):
            if a != b:
                self.tracks.append((a[0], a[1], b[0], b[1], w, layer, net))

    def via(self, net, p, size=0.6, drill=0.3):
        p = self._pt(p)
        self.vias.append((p[0], p[1], size, drill, net))
        return p

    def _pt(self, p):
        if isinstance(p, str):
            ref, pad = p.split(".")
            return self.P(ref, pad)
        return (r4(p[0]), r4(p[1]))

    def zone(self, net, layer, poly, clearance=0.25, min_th=0.2, priority=0, thermal=0.3, spoke=0.4):
        self.zones.append(dict(net=net, layer=layer, poly=poly, cl=clearance, mt=min_th,
                               pr=priority, tg=thermal, sw=spoke))

    # ---------------------------------------------------------- checks
    def courtyard_overlaps(self):
        out = []
        refs = list(self.fps)
        for i in range(len(refs)):
            for j in range(i + 1, len(refs)):
                a = self.fps[refs[i]]["crt"]; b = self.fps[refs[j]]["crt"]
                if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]:
                    out.append((refs[i], refs[j]))
        return out

    # ---------------------------------------------------------- emit
    def _fp_sexpr(self, f):
        mod = f["mod"]
        r = f["r"]
        out = ["footprint", Q(f["lib"] + ":" + f["name"]), ["layer", Q("F.Cu")], ["uuid", Q(uid("fp"))],
               ["at", r4(f["x"] + OX), r4(f["y"] + OY)] + ([r] if r else [])]
        for k in ("descr", "tags"):
            it = find(mod, k)
            if it:
                out.append(it)
        part = self.parts[f["ref"]]
        for it in mod:
            if not isinstance(it, list):
                continue
            if it[0] == "property":
                if it[1] in ("Datasheet", "Description"):
                    continue
                it = copy.deepcopy(it)
                if it[1] == "Reference":
                    it[2] = Q(f["ref"])
                    if f["reftext"]:
                        dx, dy, size = f["reftext"]
                        # reftext is in board-local absolute offsets from fp origin (unrotated screen)
                        lx, ly = rot(dx, dy, -r)
                        at = find(it, "at")
                        at[1:] = [r4(lx), r4(ly), 0]
                        it = [x for x in it if not (isinstance(x, list) and x[0] == "layer")] + [["layer", Q("F.SilkS")]]
                        eff = find(it, "effects"); font = find(eff, "font")
                        sz = find(font, "size"); sz[1:] = [size, size]
                        th = find(font, "thickness")
                        if th: th[1] = r4(size * 0.15)
                elif it[1] == "Value":
                    it[2] = Q(part["value"])
                if not (it[1] == "Reference" and f["reftext"]):
                    self._rot_at(it, r)
                out.append(it)
        sp = self.sym_props.get(f["ref"], {})
        for fld in ("Datasheet", "Description"):
            out.append(["property", Q(fld), Q(sp.get(fld, "")), ["at", 0, 0, r] if r else ["at", 0, 0],
                        ["layer", Q("F.Fab")], ["hide", "yes"], ["uuid", Q(uid("pr"))],
                        ["effects", ["font", ["size", 1.27, 1.27], ["thickness", 0.15]]]])
        out.append(["property", Q("Footprint"), Q(part["footprint"]), ["at", 0, 0, r] if r else ["at", 0, 0],
                    ["layer", Q("F.Fab")], ["hide", "yes"], ["uuid", Q(uid("pr"))],
                    ["effects", ["font", ["size", 1.27, 1.27], ["thickness", 0.15]]]])
        if f["ref"] in self.sym_uuid:
            out.append(["path", Q("/" + self.sym_uuid[f["ref"]])])
            out.append(["sheetname", Q("/")])
            out.append(["sheetfile", Q("afe4ch.kicad_sch")])
        for it in mod:
            if not isinstance(it, list):
                continue
            if it[0] == "attr":
                out.append(it)
            elif it[0] in ("fp_line", "fp_rect", "fp_poly", "fp_circle", "fp_arc"):
                out.append(it)
            elif it[0] == "fp_text":
                it = copy.deepcopy(it)
                self._rot_at(it, r)
                out.append(it)
        for it in mod:
            if isinstance(it, list) and it[0] == "pad":
                it = copy.deepcopy(it)
                self._rot_at(it, r, force=True)
                net = self.net_of(f["ref"], str(it[1]))
                idx = [i for i, x in enumerate(it) if isinstance(x, list) and x[0] == "layers"][0]
                extra = []
                if net:
                    extra.append(["net", Q(kn(net))])
                it[idx + 1:idx + 1] = extra
                it.append(["uuid", Q(uid("pad"))])
                out.append(it)
        out.append(["embedded_fonts", "no"])
        m = find(mod, "model")
        if m:
            out.append(m)
        return out

    @staticmethod
    def _rot_at(it, r, force=False):
        at = find(it, "at")
        if at is None or not r:
            return
        a = float(at[3]) if len(at) > 3 else 0.0
        na = (a + r) % 360
        at[1:] = [at[1], at[2], r4(na)]

    def emit(self, path, W, H, routed=True, title="afe4ch"):
        ref = parse(open(REFBOARD).read())
        out = ["kicad_pcb", ["version", 20260206], ["generator", Q("pcbnew")], ["generator_version", Q("10.0")],
               ["general", ["thickness", 1.6], ["legacy_teardrops", "no"]], ["paper", Q("A4")],
               ["title_block", ["title", Q("4-Channel Analog Front End")], ["date", Q("2026-09-28")], ["rev", Q("A")]],
               find(ref, "layers"), find(ref, "setup")]
        for f in self.fps.values():
            out.append(self._fp_sexpr(f))
        out.append(["gr_rect", ["start", OX, OY], ["end", r4(OX + W), r4(OY + H)],
                    ["stroke", ["width", 0.1], ["type", "solid"]], ["fill", "no"], ["layer", Q("Edge.Cuts")],
                    ["uuid", Q(uid("edge"))]])
        for g in self.graphics:
            out.append(g)
        for (t, x, y, size, layer, just) in self.texts:
            e = ["effects", ["font", ["size", size, size], ["thickness", r4(size * 0.15)]]]
            if just:
                e.append(["justify"] + just.split())
            if layer.startswith("B."):
                e.append(["justify", "mirror"]) if not just else find(e, "justify").append("mirror")
            out.append(["gr_text", Q(t), ["at", r4(x + OX), r4(y + OY), 0], ["layer", Q(layer)],
                        ["uuid", Q(uid("txt"))], e])
        if routed:
            for (x1, y1, x2, y2, w, layer, net) in self.tracks:
                out.append(["segment", ["start", r4(x1 + OX), r4(y1 + OY)], ["end", r4(x2 + OX), r4(y2 + OY)],
                            ["width", w], ["layer", Q(layer)], ["net", Q(kn(net))], ["uuid", Q(uid("seg"))]])
            for (x, y, s, d, net) in self.vias:
                out.append(["via", ["at", r4(x + OX), r4(y + OY)], ["size", s], ["drill", d],
                            ["layers", Q("F.Cu"), Q("B.Cu")], ["net", Q(kn(net))], ["uuid", Q(uid("via"))]])
            for z in self.zones:
                pts = ["pts"] + [["xy", r4(x + OX), r4(y + OY)] for x, y in z["poly"]]
                out.append(["zone", ["net", Q(z["net"])], ["layer", Q(z["layer"])],
                            ["uuid", Q(uid("zone"))], ["hatch", "edge", 0.5], ["priority", z["pr"]],
                            ["connect_pads", ["clearance", z["cl"]]], ["min_thickness", z["mt"]],
                            ["filled_areas_thickness", "no"],
                            ["fill", ["thermal_gap", z["tg"]], ["thermal_bridge_width", z["sw"]],
                             ["island_removal_mode", 0]],
                            ["polygon", pts]])
        out.append(["embedded_fonts", "no"])
        open(path, "w").write(dump(out) + "\n")
