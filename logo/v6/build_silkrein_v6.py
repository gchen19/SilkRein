#!/usr/bin/env python3
"""SilkRein logo, revision 6: the logo is a real KiCad board, checked by KiCad's own DRC.

Pipeline (run with KiCad 7's Python, which has pcbnew):
  1. Build silkrein-v6.kicad_pcb (and the icon board) from geometry below:
     - 4-layer board, 100 x 100 mm outline with 22 mm corner radius = the tile
     - the sash: a bus of 7 parallel top-layer traces (G S S G S S G), built from
       straight runs on the 45-degree grid and two concentric 135-degree arcs,
       so the pitch is the same everywhere; GND traces carry tented stitching vias
       in a staggered pattern down to an In1.Cu GND plane
     - a 6x6 BGA (pads on even pitch, A1 chamfer, dogbones to tented vias into
       the GND / VCC planes), a QFN on the board side, and a 6-pin header
     - the frayed end: signal tracks stop short, unrouted; their airwires (and
       the header's) are drawn on Dwgs.User, not copper
     - the sash's gold rings: one solder-mask opening per trace (no opening
       spans two nets, so no mask bridge)
  2. Write design rules (.kicad_pro rule values + .kicad_dru custom rules),
     reload the board so they apply, fill zones, run KiCad's DRC, write the report.
  3. Render the artwork by reading the saved board file back.
"""
import json, math, os, random, sys, io
import pcbnew
HERE = os.path.dirname(os.path.abspath(__file__))
MM = pcbnew.FromMM
O = (50.0, 50.0)                  # board origin offset on the KiCad sheet
def V(x, y): return pcbnew.VECTOR2I(MM(x + O[0]), MM(y + O[1]))

# ---------------- geometry ----------------
class Path:
    """Centreline: list of ('L', p0, p1) and ('A', centre, R, phi0, phi1) in degrees (screen coords, y down)."""
    def __init__(s, segs): s.segs = segs; s.lens = [s._len(g) for g in segs]; s.total = sum(s.lens)
    @staticmethod
    def _len(g):
        if g[0] == 'L': return math.dist(g[1], g[2])
        return abs(math.radians(g[4] - g[3])) * g[2]
    def at(s, t):
        """Point and unit heading at arc length t along the centreline."""
        for g, L in zip(s.segs, s.lens):
            if t <= L + 1e-9:
                u = t / L
                if g[0] == 'L':
                    (x0, y0), (x1, y1) = g[1], g[2]
                    return (x0 + (x1-x0)*u, y0 + (y1-y0)*u), ((x1-x0)/L, (y1-y0)/L)
                (cx, cy), R, a0, a1 = g[1], g[2], g[3], g[4]
                a = math.radians(a0 + (a1 - a0)*u); sgn = 1 if a1 > a0 else -1
                return (cx + R*math.cos(a), cy + R*math.sin(a)), (-sgn*math.sin(a), sgn*math.cos(a))
            t -= L
        raise ValueError(t)
    def off(s, t, d):
        (x, y), (hx, hy) = s.at(t)
        return (x - hy*d, y + hx*d)          # d along the left normal (-hy, hx)
    def seg_bounds(s):
        out, t = [], 0
        for g, L in zip(s.segs, s.lens): out.append((g, t, t + L)); t += L
        return out

def sash_path(R, top_y, bot_y, xa, x_start, x_end):
    """Horizontal west, 135-degree arc to heading SE, 45-degree diagonal, 135-degree arc to heading W."""
    C1 = (xa, top_y + R)
    p1 = (C1[0] + R*math.cos(math.radians(135)), C1[1] + R*math.sin(math.radians(135)))
    yb = bot_y - R                              # second arc centre y; its start is at angle -45
    # diagonal from p1 heading (1,1): start of arc 2 = C2 + R(cos -45, sin -45) must lie on it
    c2x = p1[0] + ((yb - R*math.sqrt(0.5)) - p1[1]) - R*math.sqrt(0.5)
    C2 = (c2x, yb)
    p2 = (C2[0] + R*math.sqrt(0.5), C2[1] - R*math.sqrt(0.5))
    return Path([('L', (x_start, top_y), (xa, top_y)), ('A', C1, R, 270, 135), ('L', p1, p2),
                 ('A', C2, R, -45, 90), ('L', (C2[0], bot_y), (x_end, bot_y))])

CFG = {
  "logo": dict(n=7, pitch=2.5, tw=1.2, gnd=(0, 3, 6), R=12.0, top_y=17.0, bot_y=83.0, xa=44.0, x_start=64.0,
               x_end=28.6, via_d=1.5, via_drill=0.6, stitch=8.0, bga=dict(c=(80, 28), n=6, pitch=3.4, pad=2.0),
               chip=(13, 72, 27, 94), header=dict(y=51.0, x0=72.0, pitch=3.2, n=6),
               rings=[(0, 0.62), (4, 0.55)], fray_t=[10.0, 3.0, 13.0, 6.0], seed=7,
               # unrouted nets chosen to cross: (row, col) of the BGA ball each loose end or header pin needs
               sash_targets=[(5, 1), (3, 0), (4, 3), (0, 2)], hdr_targets=[(1, 5), (3, 4), (0, 3), (4, 2), (2, 1), (0, 0)]),
  "icon": dict(n=3, pitch=6.4, tw=4.2, gnd=(), R=14.0, top_y=20.0, bot_y=82.0, xa=46.0, x_start=58.0,
               x_end=29.6, via_d=0, via_drill=0, stitch=0, bga=dict(c=(78, 26), n=3, pitch=7.2, pad=4.8),
               chip=(17, 72, 29, 92), header=None, rings=[(0, 0.5)], fray_t=[0.0, 4.0, 1.0], seed=5,
               sash_targets=[(2, 1), (0, 2), (1, 0)], hdr_targets=[]),
}

def normalized(fpx, fname):
    """Library copy of a placed footprint: same pads, at the origin, unrotated."""
    cp = pcbnew.FOOTPRINT(fpx); cp.SetPosition(pcbnew.VECTOR2I(0, 0)); cp.SetFPID(pcbnew.LIB_ID("", fname))
    for pd in cp.Pads(): pd.SetPosition(pd.GetPos0()); pd.SetNetCode(0)
    return cp

def place(pad, fp, x, y):
    """Absolute pad position; KiCad 7 also keeps the position relative to the footprint."""
    fpos = fp.GetPosition(); a = V(x, y)
    pad.SetPos0(pcbnew.VECTOR2I(a.x - fpos.x, a.y - fpos.y)); pad.SetPosition(a)

def build(name):
    c = CFG[name]; r = random.Random(c["seed"])
    P = sash_path(c["R"], c["top_y"], c["bot_y"], c["xa"], c["x_start"], c["x_end"])
    b = pcbnew.BOARD(); b.SetCopperLayerCount(4)
    nets = {}
    def net(nm):
        if nm not in nets:
            ni = pcbnew.NETINFO_ITEM(b, nm); b.Add(ni); nets[nm] = ni
        return nets[nm]
    def shape(layer, kind, width=0.15):
        sh = pcbnew.PCB_SHAPE(b); sh.SetShape(kind); sh.SetLayer(layer); sh.SetWidth(MM(width)); return sh
    def seg(layer, a, bb, width):
        sh = shape(layer, pcbnew.SHAPE_T_SEGMENT, width); sh.SetStart(V(*a)); sh.SetEnd(V(*bb)); b.Add(sh)
    def arc_shape(layer, a, m, e, width):
        sh = shape(layer, pcbnew.SHAPE_T_ARC, width); sh.SetArcGeometry(V(*a), V(*m), V(*e)); b.Add(sh)
    # outline: rounded square tile
    rx = 22.0
    for a, bb in (((rx, 0), (100-rx, 0)), ((100, rx), (100, 100-rx)), ((100-rx, 100), (rx, 100)), ((0, 100-rx), (0, rx))):
        seg(pcbnew.Edge_Cuts, a, bb, 0.1)
    for (cx, cy), a0 in (((100-rx, rx), -90), ((100-rx, 100-rx), 0), ((rx, 100-rx), 90), ((rx, rx), 180)):
        pts = [(cx + rx*math.cos(math.radians(a0 + k*45)), cy + rx*math.sin(math.radians(a0 + k*45))) for k in range(3)]
        arc_shape(pcbnew.Edge_Cuts, *pts, 0.1)
    tw = c["tw"]; n = c["n"]
    offs = [(-(n-1)/2 + j) * c["pitch"] for j in range(n)]
    def track(a, bb, w, nt):
        t = pcbnew.PCB_TRACK(b); t.SetStart(V(*a)); t.SetEnd(V(*bb)); t.SetWidth(MM(w)); t.SetLayer(pcbnew.F_Cu); t.SetNet(nt); b.Add(t)
    def arc_track(a, m, e, w, nt):
        t = pcbnew.PCB_ARC(b); t.SetStart(V(*a)); t.SetMid(V(*m)); t.SetEnd(V(*e)); t.SetWidth(MM(w)); t.SetLayer(pcbnew.F_Cu); t.SetNet(nt); b.Add(t)
    def via(p, nt, d, drill):
        v = pcbnew.PCB_VIA(b); v.SetPosition(V(*p)); v.SetWidth(MM(d)); v.SetDrill(MM(drill))
        v.SetViaType(pcbnew.VIATYPE_THROUGH); v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu); v.SetNet(nt); b.Add(v)
    # ---- the sash ----
    sig_names = []; loose_ends = []; bus_vias = []
    for j, d in enumerate(offs):
        is_gnd = j in c["gnd"]
        nm = "GND" if is_gnd else f"SASH{len(sig_names)+1}"
        if not is_gnd: sig_names.append(nm)
        nt = net(nm)
        t0 = 1.0 if is_gnd else c["fray_t"][len(sig_names) - 1]
        for g, ta, tb in P.seg_bounds():
            a = max(ta, t0)
            if a >= tb: continue
            if g[0] == 'L': track(P.off(a, d), P.off(tb, d), tw, nt)
            else: arc_track(P.off(a, d), P.off((a + tb)/2, d), P.off(tb, d), tw, nt)
        if is_gnd: via(P.off(t0, d), nt, c["via_d"], c["via_drill"]); bus_vias.append(P.off(t0, d))
        else: loose_ends.append((nm, P.off(t0, d)))
    # staggered stitching vias on the GND traces: diagonal stripes across the bus
    ring_ts = []
    for si, frac in c["rings"]:
        g, ta, tb = P.seg_bounds()[si]; ring_ts.append(ta + (tb - ta)*frac)
    if c["stitch"]:
        for gi, j in enumerate(c["gnd"]):
            t = 6.0 + gi * c["stitch"] / len(c["gnd"])
            while t < P.total - 4:
                if all(abs(t - rt) > 4.0 for rt in ring_ts):
                    p = P.off(t, offs[j]); via(p, net("GND"), c["via_d"], c["via_drill"]); bus_vias.append(p)
                t += c["stitch"]
    # ---- rings: one mask opening per trace on a horizontal run ----
    for rt in ring_ts:
        for d in offs:
            (x, y) = P.off(rt, d); L = 3.4 if name == "logo" else 5.0
            sh = shape(pcbnew.F_Mask, pcbnew.SHAPE_T_RECT, 0)
            sh.SetStart(V(x - L/2, y - tw/2 - 0.2)); sh.SetEnd(V(x + L/2, y + tw/2 + 0.2)); sh.SetFilled(True); b.Add(sh)
    # ---- BGA ----
    bg = c["bga"]; nb = bg["n"]; pitch = bg["pitch"]; cx, cy = bg["c"]
    fp = pcbnew.FOOTPRINT(b); fp.SetReference("U1"); fp.SetValue("LLM"); fp.SetPosition(V(cx, cy)); b.Add(fp)
    fp.Reference().SetVisible(False); fp.Value().SetVisible(False)
    x0, y0 = cx - (nb-1)*pitch/2, cy - (nb-1)*pitch/2
    cells = [(i, j) for i in range(nb) for j in range(nb)]
    targets = {}
    for cell, nm in zip(c["sash_targets"], sig_names): targets[cell] = nm
    hdr_nets = []
    if c["header"]:
        for k in range(c["header"]["n"]):
            hn = f"BUS{k+1}"; hdr_nets.append(hn); targets[c["hdr_targets"][k]] = hn
    weights = {}
    pad_geo = []
    for (i, j) in cells:
        x, y = x0 + j*pitch, y0 + i*pitch
        nm = targets.get((i, j)) or (("GND" if (i + j) % 2 == 0 else "VCC") if name == "logo" else None)
        pad = pcbnew.PAD(fp); pad.SetShape(pcbnew.PAD_SHAPE_CIRCLE); pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
        pad.SetLayerSet(pad.SMDMask()); pad.SetSize(pcbnew.VECTOR2I(MM(bg["pad"]), MM(bg["pad"])))
        pad.SetNumber(f"{'ABCDEFGH'[i]}{j+1}"); fp.Add(pad); place(pad, fp, x, y)
        if nm: pad.SetNet(net(nm))
        weights[(x, y)] = r.random(); pad_geo.append((x, y, nm))
        if name == "logo" and (i, j) not in targets:        # dogbone to a tented via into the plane
            sx = 1 if j >= nb/2 else -1; sy = 1 if i >= nb/2 else -1
            vp = (x + sx*pitch/2, y + sy*pitch/2)
            track((x, y), vp, 0.6, net(nm)); via(vp, net(nm), 1.3, 0.5)
    # silkscreen outline with an A1 chamfer
    e = (nb-1)*pitch/2 + pitch*1.25; ch = pitch*0.8
    corners = [(cx-e+ch, cy-e), (cx+e, cy-e), (cx+e, cy+e), (cx-e, cy+e), (cx-e, cy-e+ch), (cx-e+ch, cy-e)]
    for a, bb in zip(corners, corners[1:]): seg(pcbnew.F_SilkS, a, bb, 0.5 if name == "logo" else 1.0)
    # ---- QFN on the board side ----
    qx0, qy0, qx1, qy1 = c["chip"]
    q = pcbnew.FOOTPRINT(b); q.SetReference("U2"); q.SetValue("BOARD"); q.SetPosition(V((qx0+qx1)/2, (qy0+qy1)/2)); b.Add(q)
    q.Reference().SetVisible(False); q.Value().SetVisible(False)
    bus_end = [(nm, P.off(P.total, d)) for d, nm in zip(offs, ["GND" if j in c["gnd"] else None for j in range(n)])]
    si = 0; pnum = 1
    for j, d in enumerate(offs):
        nm = "GND" if j in c["gnd"] else sig_names[si]; si += 0 if j in c["gnd"] else 1
        ex, ey = P.off(P.total, d)
        pad = pcbnew.PAD(q); pad.SetShape(pcbnew.PAD_SHAPE_ROUNDRECT); pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
        pad.SetLayerSet(pad.SMDMask()); pw = 2.6 if name == "logo" else 3.2
        pad.SetSize(pcbnew.VECTOR2I(MM(pw), MM(tw))); pad.SetRoundRectRadiusRatio(0.25)
        pad.SetNumber(str(pnum)); pnum += 1; q.Add(pad); place(pad, q, qx1 - pw/2 + 1.6, ey); pad.SetNet(net(nm))
    ep = pcbnew.PAD(q); ep.SetShape(pcbnew.PAD_SHAPE_ROUNDRECT); ep.SetAttribute(pcbnew.PAD_ATTRIB_SMD); ep.SetLayerSet(ep.SMDMask())
    if name == "logo": ew, eh = (qx1 - qx0) - 7, (qy1 - qy0) - 8
    else: ew, eh = (qx1 - qx0) - 2.4 - 0.8 - 1.6, (qy1 - qy0)
    ep.SetSize(pcbnew.VECTOR2I(MM(ew), MM(eh))); ep.SetRoundRectRadiusRatio(0.1)
    ep.SetNumber("EP"); q.Add(ep); epx = (qx0+qx1)/2 - 0.9 if name == "logo" else qx0 + ew/2
    place(ep, q, epx, (qy0+qy1)/2); ep.SetNet(net("GND"))
    if name == "logo":   # tie the middle GND pin to the exposed pad, as QFNs are
        gy = P.off(P.total, offs[c["gnd"][1]])[1]
        track((qx1 - 2.6 + 1.6, gy), (epx + ew/2 - 0.3, gy), tw, net("GND"))
    if name == "logo":
        box = [(qx0, qy0), (qx1, qy0), (qx1, qy1), (qx0, qy1), (qx0, qy0)]
        for a, bb in zip(box, box[1:]):
            # leave the right edge open where the pads cross it
            if a[0] == qx1 and bb[0] == qx1: continue
            seg(pcbnew.F_SilkS, a, bb, 0.5)
        sh = shape(pcbnew.F_SilkS, pcbnew.SHAPE_T_CIRCLE, 0); sh.SetCenter(V(qx0 - 1.6, qy0 - 1.6)); sh.SetEnd(V(qx0 - 1.6 + 0.7, qy0 - 1.6)); sh.SetFilled(True); b.Add(sh)
        # header for the other unrouted nets
        h = c["header"]; hp = pcbnew.FOOTPRINT(b); hp.SetReference("J1"); hp.SetValue("HDR"); hp.SetPosition(V(h["x0"] + h["pitch"]*(h["n"]-1)/2, h["y"])); b.Add(hp)
        hp.Reference().SetVisible(False); hp.Value().SetVisible(False)
        hdr_pads = []
        for k in range(h["n"]):
            px = h["x0"] + k*h["pitch"]
            pad = pcbnew.PAD(hp); pad.SetShape(pcbnew.PAD_SHAPE_ROUNDRECT); pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD); pad.SetLayerSet(pad.SMDMask())
            pad.SetSize(pcbnew.VECTOR2I(MM(1.6), MM(2.6))); pad.SetRoundRectRadiusRatio(0.25); pad.SetNumber(str(k+1))
            hp.Add(pad); place(pad, hp, px, h["y"]); pad.SetNet(net(hdr_nets[k])); hdr_pads.append((hdr_nets[k], (px, h["y"])))
        hb = [(h["x0"] - 2, h["y"] - 2.6), (h["x0"] + h["pitch"]*(h["n"]-1) + 2, h["y"] - 2.6),
              (h["x0"] + h["pitch"]*(h["n"]-1) + 2, h["y"] + 2.6), (h["x0"] - 2, h["y"] + 2.6), (h["x0"] - 2, h["y"] - 2.6)]
        for a, bb in zip(hb, hb[1:]): seg(pcbnew.F_SilkS, a, bb, 0.4)
    else:
        hdr_pads = []
    # ---- ratsnest, as KiCad would show it, drawn on Dwgs.User (not copper) ----
    by_net = {}
    for (x, y, nm) in pad_geo: by_net.setdefault(nm, []).append((x, y))
    for nm, p in loose_ends:
        for tgt in by_net.get(nm, []): seg(pcbnew.Dwgs_User, p, tgt, 0.3 if name == "logo" else 0.8)
    for nm, p in hdr_pads:
        for tgt in by_net.get(nm, []): seg(pcbnew.Dwgs_User, p, tgt, 0.3)
    # ---- planes ----
    if name == "logo":
        for layer, nm in ((pcbnew.In1_Cu, "GND"), (pcbnew.In2_Cu, "VCC")):
            z = pcbnew.ZONE(b); z.SetLayer(layer); z.SetNet(net(nm)); ol = z.Outline(); ol.NewOutline()
            for (x, y) in [(rx, 1), (99 - 0, 1), (99, 99), (1, 99), (1, 1)]:
                ol.Append(MM(x + O[0]), MM(y + O[1]))
            z.SetLocalClearance(MM(0.5)); z.SetMinThickness(MM(0.25)); z.SetPadConnection(pcbnew.ZONE_CONNECTION_FULL)
            b.Add(z)
    # ---- design rules (board settings) ----
    ds = b.GetDesignSettings()
    ds.m_MinClearance = MM(0.5); ds.m_TrackMinWidth = MM(0.5); ds.m_ViasMinSize = MM(1.2); ds.m_MinThroughDrill = MM(0.4)
    ds.m_ViasMinAnnularWidth = MM(0.3); ds.m_HoleClearance = MM(0.5); ds.m_HoleToHoleMin = MM(0.6)
    ds.m_CopperEdgeClearance = MM(1.0); ds.m_SolderMaskExpansion = MM(0.05); ds.m_SolderMaskMinWidth = MM(0.1)
    ds.m_SilkClearance = MM(0.3)
    ds.m_NetSettings.m_DefaultNetClass.SetClearance(MM(0.5)); ds.m_NetSettings.m_DefaultNetClass.SetTrackWidth(MM(tw))
    ds.m_NetSettings.m_DefaultNetClass.SetViaDiameter(MM(1.5)); ds.m_NetSettings.m_DefaultNetClass.SetViaDrill(MM(0.6))
    out = os.path.join(HERE, f"silkrein-v6{'' if name == 'logo' else '-icon'}.kicad_pcb")
    lib = os.path.join(HERE, "silkrein.pretty")
    if not os.path.isdir(lib): pcbnew.FootprintLibCreate(lib)
    for fpx in b.GetFootprints():
        fname = f"{name}_{fpx.GetReference()}"
        fpx.SetFPID(pcbnew.LIB_ID("silkrein", fname))
        pcbnew.FootprintSave(lib, normalized(fpx, fname))
    open(os.path.join(HERE, "fp-lib-table"), "w").write(
        '(fp_lib_table\n  (lib (name "silkrein")(type "KiCad")(uri "${KIPRJMOD}/silkrein.pretty")(options "")(descr "SilkRein logo footprints"))\n)\n')
    pcbnew.SaveBoard(out, b)
    meta = dict(weights={f"{x:.3f},{y:.3f}": w for (x, y), w in weights.items()}, loose=[p for _, p in loose_ends],
                rings=ring_ts, path=[list(map(str, g)) for g in P.segs], total=P.total, offs=offs)
    json.dump(meta, open(out.replace(".kicad_pcb", ".meta.json"), "w"))
    return out

DRU = """(version 1)
# SilkRein logo design rules (units mm). The logo is drawn at 100 x 100 mm.
(rule "copper clearance"      (constraint clearance (min 0.5mm)))
(rule "track width"           (constraint track_width (min 0.5mm)))
(rule "via size"              (condition "A.Type == 'Via'") (constraint via_diameter (min 1.2mm)) (constraint hole_size (min 0.4mm)))
(rule "annular ring"          (constraint annular_width (min 0.3mm)))
(rule "hole to copper"        (constraint hole_clearance (min 0.5mm)))
(rule "hole to hole"          (constraint hole_to_hole (min 0.6mm)))
(rule "copper to board edge"  (constraint edge_clearance (min 1.0mm)))
(rule "silk clearance"        (constraint silk_clearance (min 0.3mm)))
"""
IGNORED = {}   # nothing is set to ignore
def write_rules(pcb):
    pro = pcb.replace(".kicad_pcb", ".kicad_pro"); dru = pcb.replace(".kicad_pcb", ".kicad_dru")
    open(dru, "w").write(DRU)
    data = json.load(open(pro)) if os.path.exists(pro) else {}
    sev = data.setdefault("board", {}).setdefault("design_settings", {}).setdefault("rule_severities", {})
    for k in IGNORED: sev[k] = "ignore"
    json.dump(data, open(pro, "w"), indent=2)
    return pro, dru

def run_drc(pcb):
    b = pcbnew.LoadBoard(pcb)
    pcbnew.ZONE_FILLER(b).Fill(b.Zones())
    pcbnew.SaveBoard(pcb, b)
    b = pcbnew.LoadBoard(pcb)
    rpt = pcb.replace(".kicad_pcb", "-drc.rpt")
    ok = pcbnew.WriteDRCReport(b, rpt, pcbnew.EDA_UNITS_MILLIMETRES, True)
    return rpt, ok

if __name__ == "__main__":
    for nm in ("logo", "icon"):
        pcb = build(nm); write_rules(pcb); rpt, ok = run_drc(pcb)
        print(nm, pcb, rpt, ok)
