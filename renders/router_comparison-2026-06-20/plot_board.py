#!/usr/bin/env python3
"""Minimal .kicad_pcb copper plotter for router-output visual comparison.

Reads a KiCad 10 board, draws Edge.Cuts outline, copper segments (colored per
layer), vias, and footprint pads, and writes a PNG. Self-contained s-expr parse
so it runs on plain system python + matplotlib (no KiCad/KRT deps).
"""
import sys, math
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D


def tokenize(s):
    out, i, n = [], 0, len(s)
    while i < n:
        c = s[i]
        if c in "()":
            out.append(c); i += 1
        elif c == '"':
            j = i + 1
            while j < n and s[j] != '"':
                if s[j] == "\\": j += 1
                j += 1
            out.append(s[i:j + 1]); i = j + 1
        elif c.isspace():
            i += 1
        else:
            j = i
            while j < n and not s[j].isspace() and s[j] not in '()"':
                j += 1
            out.append(s[i:j]); i = j
    return out


def parse(tokens):
    # returns nested lists; atoms are strings
    def helper(idx):
        node = []
        i = idx
        while i < len(tokens):
            t = tokens[i]
            if t == "(":
                child, i = helper(i + 1)
                node.append(child)
            elif t == ")":
                return node, i + 1
            else:
                node.append(t.strip('"') if t.startswith('"') else t)
                i += 1
        return node, i
    # skip leading '('
    root, _ = helper(1)
    return root


def find_all(node, key):
    res = []
    if isinstance(node, list):
        if node and node[0] == key:
            res.append(node)
        for c in node:
            if isinstance(c, list):
                res.extend(find_all(c, key))
    return res


def get(node, key):
    for c in node:
        if isinstance(c, list) and c and c[0] == key:
            return c
    return None


def fnum(x):
    try: return float(x)
    except: return None


LAYER_COLORS = {
    "F.Cu": "#c83232", "In1.Cu": "#7ac83c", "In2.Cu": "#c8a000",
    "B.Cu": "#3c6ec8", "Edge.Cuts": "#d8d8d8",
}


def plot(path, out_png, title):
    with open(path) as f:
        root = parse(tokenize(f.read()))

    fig, ax = plt.subplots(figsize=(8, 8))
    ax.set_facecolor("#101010")
    fig.patch.set_facecolor("#101010")

    layers_seen = set()

    # Edge.Cuts outline (gr_line, gr_rect)
    for gl in find_all(root, "gr_line"):
        ly = get(gl, "layer")
        if ly and ly[1] == "Edge.Cuts":
            s, e = get(gl, "start"), get(gl, "end")
            if s and e:
                ax.plot([fnum(s[1]), fnum(e[1])], [fnum(s[2]), fnum(e[2])],
                        color=LAYER_COLORS["Edge.Cuts"], lw=1.2, zorder=1)
    for gr in find_all(root, "gr_rect"):
        ly = get(gr, "layer")
        if ly and ly[1] == "Edge.Cuts":
            s, e = get(gr, "start"), get(gr, "end")
            if s and e:
                x0, y0, x1, y1 = fnum(s[1]), fnum(s[2]), fnum(e[1]), fnum(e[2])
                ax.plot([x0, x1, x1, x0, x0], [y0, y0, y1, y1, y0],
                        color=LAYER_COLORS["Edge.Cuts"], lw=1.2, zorder=1)

    # zones (copper pours / planes) — draw filled_polygon outlines so plane-based
    # connectivity (FR's strategy on 4-layer boards) is visible, not invisible.
    for zone in find_all(root, "zone"):
        ly = get(zone, "layer")
        lnames = []
        if ly:
            lnames = [ly[1]]
        lyrs = get(zone, "layers")
        if lyrs:
            lnames = [x for x in lyrs[1:] if isinstance(x, str)]
        col = LAYER_COLORS.get(lnames[0], "#808080") if lnames else "#808080"
        for fp in find_all(zone, "filled_polygon"):
            pts = get(fp, "pts")
            if not pts: continue
            xy = [(fnum(p[1]), fnum(p[2])) for p in pts if isinstance(p, list) and p and p[0] == "xy"]
            if len(xy) >= 3:
                poly = plt.Polygon(xy, closed=True, facecolor=col, edgecolor=col,
                                   alpha=0.14, lw=0.5, zorder=1.5)
                ax.add_patch(poly)
        if lnames:
            layers_seen.add(lnames[0])

    # copper segments
    for seg in find_all(root, "segment"):
        s, e, ly, w = get(seg, "start"), get(seg, "end"), get(seg, "layer"), get(seg, "width")
        if not (s and e and ly): continue
        lname = ly[1]
        layers_seen.add(lname)
        col = LAYER_COLORS.get(lname, "#ffffff")
        lw = (fnum(w[1]) if w else 0.2) * 4
        ax.plot([fnum(s[1]), fnum(e[1])], [fnum(s[2]), fnum(e[2])],
                color=col, lw=max(lw, 0.8), solid_capstyle="round", zorder=3, alpha=0.9)

    # vias
    for via in find_all(root, "via"):
        at, sz = get(via, "at"), get(via, "size")
        if at:
            r = (fnum(sz[1]) / 2) if sz else 0.3
            ax.add_patch(plt.Circle((fnum(at[1]), fnum(at[2])), r,
                         color="#e0e0e0", zorder=4))
            ax.add_patch(plt.Circle((fnum(at[1]), fnum(at[2])), r * 0.45,
                         color="#101010", zorder=5))

    # footprint pads (transform by footprint at + rotation)
    for fp in find_all(root, "footprint"):
        fat = get(fp, "at")
        if not fat: continue
        fx, fy = fnum(fat[1]), fnum(fat[2])
        frot = math.radians(fnum(fat[3])) if len(fat) > 3 and fnum(fat[3]) is not None else 0.0
        for pad in fp:
            if not (isinstance(pad, list) and pad and pad[0] == "pad"): continue
            pat = get(pad, "at")
            if not pat: continue
            px, py = fnum(pat[1]), fnum(pat[2])
            # rotate pad offset by footprint rotation
            gx = fx + px * math.cos(frot) - py * math.sin(frot)
            gy = fy + px * math.sin(frot) + py * math.cos(frot)
            sz = get(pad, "size")
            r = (min(fnum(sz[1]), fnum(sz[2])) / 2) if sz else 0.25
            ax.add_patch(plt.Circle((gx, gy), max(r, 0.15),
                         facecolor="#f0c000", edgecolor="none", alpha=0.55, zorder=2))

    ax.set_aspect("equal")
    ax.invert_yaxis()  # KiCad Y grows downward
    ax.axis("off")
    ax.set_title(title, color="#f0f0f0", fontsize=13, pad=12)

    handles = [Line2D([0], [0], color=LAYER_COLORS[l], lw=3, label=l)
               for l in ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"] if l in layers_seen]
    handles.append(Line2D([0], [0], marker="o", color="none",
                   markerfacecolor="#e0e0e0", markersize=8, label="via"))
    if handles:
        leg = ax.legend(handles=handles, loc="upper right", framealpha=0.2,
                        facecolor="#202020", edgecolor="none", fontsize=8)
        for t in leg.get_texts(): t.set_color("#e0e0e0")

    fig.tight_layout()
    fig.savefig(out_png, dpi=130, facecolor=fig.get_facecolor())
    print(f"wrote {out_png}")


if __name__ == "__main__":
    plot(sys.argv[1], sys.argv[2], sys.argv[3])
