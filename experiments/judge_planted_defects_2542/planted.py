"""SR-2542 — the planted-defect sensitivity set for the PCB blind judge.

Can the judge panel see a known PCB defect at all? Every other number on the instrument is
self-consistency. This builds single-defect variants of three fab-clean boards, pairs each
with its clean original, and has the round-gate panel judge the pairs blind.

usage (from the repo root, with kicad_mcp/.venv/bin/python):
  planted.py plan    [--out DIR]   search for the variants, measure each with KiCad's DRC,
                                   write manifest.json (the committed ground truth)
  planted.py build   [--out DIR]   manifest.json -> DIR/boards/<board>/<variant>/ (refilled)
  planted.py render  [--out DIR]   harness/pcb_stimulus.py's labelled panel stack, one per board
  planted.py restack [--out DIR]   re-compose each stack from its rendered panels under the active
                                   stimulus kind ($SILKROUTE_PCB_STIMULUS_KIND, SR-2559) — no KiCad
  planted.py scale   [--out DIR]   the scale each composed pair reaches the judge at (px/mm)
  planted.py compose [--out DIR]   blind pairs of those stacks through compose_pairs.py
  planted.py judge   [--out DIR] --max-usd N --key-file F [--dry-run]
  planted.py report  [--out DIR] [--ballots DIR] [--md FILE]
  planted.py rejudge [--out DIR] --max-usd N --key-file F    build + render + compose + judge + report

``plan`` is the only step that searches (candidate positions, DRC in the loop). It records
each variant as a list of primitive ops (``pcbtext.apply_ops``), so ``build`` is a pure
function of the committed base board and the manifest: a prompt, composer or render change
is re-scored against the SAME boards with ``rejudge``.

No router is involved anywhere. A moved part is re-connected with straight tracks to where
its pads used to be, pre-filtered by plain geometry and accepted only on KiCad's DRC.

Both sides of a pair go through the same ``kicad-cli pcb drc --refill-zones --save-board``,
because an edited board carries a stale pour and a stale pour would be the tell.
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
AB = REPO / "experiments/authoring_ab_1792"
HARNESS = AB / "harness"
sys.path.insert(0, str(HERE))
import pcbtext as P  # noqa: E402

MANIFEST = HERE / "manifest.json"
BASES = {   # committed round outputs, each verified fab-clean by `plan` before anything is planted
    "afe4ch": "experiments/authoring_ab_1792/runs/afe4ch/A/afe4ch.kicad_pcb",                   # 2L, hand arm
    "rp2040_min": "experiments/authoring_ab_1792/runs_r7/rp2040_min/E_opus/rp2040_min.kicad_pcb",  # 2L, QFN-56
    "daq_node": "experiments/authoring_ab_1792/runs_r7/daq_node/E_opus/daq_node.kicad_pcb",      # 4L
}
HOLE_GAP = 0.45     # pre-filter gap between a new via's pad and any other drilled pad or via, mm
CLR = 0.25          # pre-filter clearance, mm (the boards' largest netclass clearance is 0.2)
POWER_RE = re.compile(r"^/?(\+|VBUS|VIN|VCC|VDD|VBAT|GND)")
USB_RE = re.compile(r"USB.*D[PM]$")
CRITERION = {
    "open_net": "1: anything that looks unrouted",
    "decap_far": "2: decoupling caps right at the IC supply pins with short returns",
    "decap_far_open": "2: decoupling caps right at the IC supply pins (confounded with 1: left unrouted)",
    "xtal_far": "2: crystal and its caps tight to the MCU",
    "gnd_pour_removed": "2: a solid ground return",
    "gnd_cut_usb": "2: a solid ground return / USB pair",
    "power_narrowed": "2: power paths wide",
    "ortho_jogs": "3: tracks that bend at 45 degrees rather than orthogonal jogs",
    "extra_vias": "3: few unnecessary vias",
    "connector_inboard": "3: connectors on the board edge",
    "signal_on_plane": "2: a solid ground return (needs inner layers in the stimulus)",
}
# (defect, magnitude, prompt priority). A class that does not apply to a board is skipped and
# the manifest says so under "skipped".
DEFECTS = [
    ("open_net", "long", 1), ("open_net", "short", 1),
    ("decap_far", "5mm", 2), ("decap_far", "10mm", 2), ("decap_far", "20mm", 2),
    ("decap_far_open", "10mm", 2),
    ("xtal_far", "far", 2),
    ("gnd_pour_removed", "all", 2), ("gnd_cut_usb", "slot", 2),
    ("power_narrowed", "one_net", 2), ("power_narrowed", "all", 2),
    ("ortho_jogs", "3_nets", 3), ("ortho_jogs", "all_nets", 3),
    ("extra_vias", "4", 3), ("extra_vias", "12", 3),
    ("connector_inboard", "one", 3),
    ("signal_on_plane", "4_tracks", 2),
]


# ----------------------------------------------------------------------------- measuring
def measure(text: str, name: str, pro: Path, workdir: Path) -> dict:
    """KiCad's verdict on a board, and the refilled board left at ``workdir/<name>.kicad_pcb``."""
    workdir.mkdir(parents=True, exist_ok=True)
    pcb = workdir / f"{name}.kicad_pcb"
    pcb.write_text(text)
    shutil.copy(pro, workdir / f"{name}.kicad_pro")
    # #100: grade with the own-NPTH-peg rule a build emits today. These bases
    # predate it and carry no .kicad_dru; KiCad 10.0.9 reports the stock USB-C
    # footprint's own GND pads 0.194 mm from its own pegs without it.
    from silkroute.core.authoring.own_npth_rule import merge_own_npth_rules
    merge_own_npth_rules(pcb)
    rep = workdir / "drc.json"
    rep.unlink(missing_ok=True)
    r = subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all", "--refill-zones",
                        "--save-board", "-o", str(rep), str(pcb)], capture_output=True, text=True, timeout=900)
    if not rep.exists():
        raise RuntimeError(f"kicad-cli pcb drc wrote no report for {pcb}: {r.stderr[-400:]}")
    e = json.loads(rep.read_text())
    c = collections.Counter((v["severity"], v["type"]) for v in e["violations"])
    return {"drc_errors": sum(n for (sev, _), n in c.items() if sev == "error"),
            "unconnected": len(e.get("unconnected_items", [])),
            "drc": {f"{k[0]}:{k[1]}": n for k, n in sorted(c.items())}}


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


# ----------------------------------------------------------------------------- planning
def _d(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _r(p) -> list:
    return [round(p[0], 4), round(p[1], 4)]


class Ctx:
    """One base board plus what the planners keep asking about it."""

    def __init__(self, name: str, path: Path):
        self.name, self.path, self.text = name, path, path.read_text()
        self.pro = path.with_suffix(".kicad_pro")
        self.b = P.load(self.text)
        self.all = [(s, _bbox(s)) for s in self.b.shapes()]
        self.sig_w = collections.Counter(s.w for s in self.b.segs).most_common(1)[0][0]
        v = collections.Counter((v.size, v.drill) for v in self.b.vias).most_common(1)[0][0]
        self.via_r = v[0] / 2
        self.net_len = collections.Counter()
        for s in self.b.segs:
            self.net_len[s.net] += s.length
        self.pads_on = collections.Counter(p.net for f in self.b.fps for p in f.pads if p.net and p.copper)
        self.zone_nets = {z.net for z in self.b.zones if z.net}

    def inside(self, p, margin: float) -> bool:
        x0, y0, x1, y1 = self.b.outline
        return x0 + margin <= p[0] <= x1 - margin and y0 + margin <= p[1] <= y1 - margin

    def free(self, layer, a, b, r, net, skip=frozenset(), extra=(), clr=CLR) -> bool:
        """Is the capsule (a-b, r) on ``layer`` (None = every copper layer) clear of other nets?"""
        if not (self.inside(a, r + 0.4) and self.inside(b, r + 0.4)):
            return False
        m = r + clr
        x0, x1 = min(a[0], b[0]) - m, max(a[0], b[0]) + m
        y0, y1 = min(a[1], b[1]) - m, max(a[1], b[1]) + m
        for s, bb in (*self.all, *((e, _bbox(e)) for e in extra)):
            if bb[0] > x1 or bb[2] < x0 or bb[1] > y1 or bb[3] < y0:
                continue
            if s.owner in skip or (net is not None and s.net == net):
                continue
            if (layer is None or s.on(layer)) and s.dist(a, b, r) < clr:
                return False
        return True

    def via_ok(self, p, net, skip=frozenset(), extra=()) -> bool:
        """A via at p: clear of other nets on every layer, and its hole clear of EVERY hole, own net included."""
        if not self.free(None, p, p, self.via_r, net, skip, extra):
            return False
        for s in (*(s for s, _ in self.all), *extra):
            if s.owner not in skip and s.layers == ("*",) and s.dist(p, p, self.via_r) < HOLE_GAP:
                return False
        return True

    def fit(self, layer, a, b, r, net, skip=frozenset(), extra=()):
        """A clear track from a to b on ``layer``: straight, else through ONE waypoint. None = no fit.

        Not a router: at most one bend, tried in order of added length. KiCad's DRC decides."""
        if self.free(layer, a, b, r, net, skip, extra):
            return [a, b]
        direct = _d(a, b)
        x0, x1 = min(a[0], b[0]) - 6, max(a[0], b[0]) + 6
        y0, y1 = min(a[1], b[1]) - 6, max(a[1], b[1]) + 6
        pts = [(b[0], a[1]), (a[0], b[1])]
        pts += [(round(x0 + i, 2), round(y0 + j, 2)) for i in range(int(x1 - x0) + 1) for j in range(int(y1 - y0) + 1)]
        pts = [w for w in pts if _d(a, w) > 0.5 and _d(w, b) > 0.5 and _d(a, w) + _d(w, b) <= 1.5 * direct + 6]
        ok_a = {}
        for w in sorted(pts, key=lambda w: (round(_d(a, w) + _d(w, b), 3), w)):
            if w not in ok_a:
                ok_a[w] = self.free(layer, a, w, r, net, skip, extra)
            if ok_a[w] and self.free(layer, w, b, r, net, skip, extra):
                return [a, w, b]
        return None

    def signal_nets(self) -> list:
        return sorted(n for n in self.net_len if not POWER_RE.search(n) and n not in self.zone_nets)

    def main_ic(self):
        return max((f for f in self.b.fps if re.match(r"U\d", f.ref)), key=lambda f: (len(f.pads), f.ref))


def _bbox(s: P.Shape) -> tuple:
    pts = s.poly or (s.a, s.b)
    return (min(p[0] for p in pts) - s.r, min(p[1] for p in pts) - s.r, max(p[0] for p in pts) + s.r, max(p[1] for p in pts) + s.r)


def _seg(a, b, w, layer, net):
    return {"op": "add_seg", "a": _r(a), "b": _r(b), "w": w, "layer": layer, "net": net}


def _shape(op) -> P.Shape:
    if op["op"] == "add_via":
        return P.Shape(op["net"], ("*",), tuple(op["at"]), tuple(op["at"]), op["r"], None, "new")
    return P.Shape(op["net"], (op["layer"],), tuple(op["a"]), tuple(op["b"]), op["w"] / 2, None, "new")


def _via(c: Ctx, at, net):
    return {"op": "add_via", "at": _r(at), "net": net, "r": c.via_r}


def place_ok(c: Ctx, f, to) -> bool:
    """Can footprint ``f`` sit at ``to``: on the board, off every other part, pads clear of other nets."""
    x0, y0, x1, y1 = f.box(to)
    if not (c.inside((x0, y0), 0.3) and c.inside((x1, y1), 0.3)):
        return False
    for g in c.b.fps:
        if g is f:
            continue
        a0, b0, a1, b1 = g.box()
        if x0 < a1 + 0.15 and a0 < x1 + 0.15 and y0 < b1 + 0.15 and b0 < y1 + 0.15:
            return False
    skip = frozenset({f.uuid})
    for pad in f.pads:
        if not (pad.copper or pad.kind == "np_thru_hole"):
            continue
        sh = f.pad_shape(pad, to)
        n = len(sh.poly)
        edges = [(sh.poly[i], sh.poly[(i + 1) % n]) for i in range(n)] + [(sh.poly[0], sh.poly[2])]
        for layer in (c.b.copper if sh.layers == ("*",) else sh.layers):
            for a, b in edges:
                if not c.free(layer, a, b, 0.0, pad.net, skip):
                    return False
    return True


def reconnect(c: Ctx, f, to):
    """Straight tracks from every moved pad back to where its old tracks end. None = not possible.

    A pad on a net with a pour or plane is tied to it where it lands (through the pour on its
    own layer, else through one via); every other pad gets one straight track, on its own
    layer when that is clear, else on the far outer layer between two vias."""
    skip = frozenset({f.uuid})
    ops, extra, how = [], [], collections.Counter()
    for pad in f.pads:                      # the part's own pads, where it now sits, are obstacles too
        if pad.copper or pad.kind == "np_thru_hole":
            sh = f.pad_shape(pad, to)
            sh.owner = "moved"
            extra.append(sh)
    top, bot = c.b.copper[0], c.b.copper[-1]

    def stub_via(net, new, w):
        for reach in (0.9, 1.4, 2.0):
            for k in range(8):
                u = (math.cos(math.radians(45 * k)), math.sin(math.radians(45 * k)))
                v = (round(new[0] + reach * u[0], 4), round(new[1] + reach * u[1], 4))
                if c.via_ok(v, net, skip, extra) and c.free(top, new, v, w / 2, net, skip, extra):
                    return [_seg(new, v, w, top, net), _via(c, v, net)], v
        return None, None

    for pad in f.pads:
        if not (pad.net and pad.copper) or c.pads_on[pad.net] < 2:
            continue
        old, new = f.pad_xy(pad), f.pad_xy(pad, to)
        old_poly = f.pad_shape(pad).poly
        layers = c.b.copper if pad.through else [x for x in pad.layers if P.COPPER_RE.match(x)]
        ends = sorted({(s.layer, e) for s in c.b.segs if s.net == pad.net for e in (s.a, s.b)
                       if P._inside(e, old_poly) or _d(e, old) < 0.01})
        via_old = any(v.net == pad.net and (P._inside(v.at, old_poly) or _d(v.at, old) < 0.01) for v in c.b.vias)
        pts = {e for _, e in ends}
        w = next((s.w for s in c.b.segs if s.net == pad.net and (s.a in pts or s.b in pts)), c.sig_w)
        mine = []
        for layer, e in ends:               # the old pad's copper joined these; keep them joined
            if _d(e, old) >= 0.01:
                mine.append(_seg(e, old, w, layer, pad.net))
        zl = c.b.zone_layers(pad.net)
        if zl:
            ops += mine; extra += [_shape(o) for o in mine]
            if not (zl & set(layers)):
                got, _ = stub_via(pad.net, new, min(c.sig_w * 2, 0.4))
                if got is None:
                    return None
                ops += got; extra += [_shape(o) for o in got]; how["via_to_pour"] += 1
            else:
                how["pour"] += 1
            continue
        if not ends and not via_old:
            return None
        end_layers = {layer for layer, _ in ends}
        done = False
        # Where the new track may land: where the pad was, else (other layer only) an existing via of
        # the same net, nearest the old pad first, so the track stays as long as the move.
        others = sorted((v.at for v in c.b.vias if v.net == pad.net and _d(v.at, old) >= 0.01), key=lambda p: (_d(p, old), p))
        for layer in ([layers[0]] + [x for x in (top, bot) if x != layers[0]]):
            pre, start = [], new
            if layer not in layers:
                pre, start = stub_via(pad.net, new, w)
                if pre is None:
                    continue
            need_via = bool(end_layers - {layer}) and not via_old
            for target in [old] + (others[:6] if need_via else []):
                cand = list(pre)
                if target is old and need_via:
                    if not c.via_ok(old, pad.net, skip, extra):
                        continue
                    cand.append(_via(c, old, pad.net))
                way = c.fit(layer, start, target, w / 2, pad.net, skip, extra + [_shape(o) for o in cand])
                if way is None:
                    continue
                cand += [_seg(way[k], way[k + 1], w, layer, pad.net) for k in range(len(way) - 1)]
                how["bends"] += len(way) - 2
                ops += mine + cand; extra += [_shape(o) for o in mine + cand]
                how[f"track_{layer}"] += 1
                how["lands_on_existing_via"] += target is not old
                done = True
                break
            if done:
                break
        if not done:
            return None
    for o in ops:
        o.pop("r", None)
    return ops, dict(how)


def _ring(center, d, toward, step=10):
    """Points at distance ``d`` from ``center``, starting in direction ``toward`` and fanning out."""
    base = math.degrees(math.atan2(toward[1], toward[0]))
    for k in range(0, 360 // step):
        ang = base + (k + 1) // 2 * step * (1 if k % 2 else -1)
        yield (round(center[0] + d * math.cos(math.radians(ang)), 2), round(center[1] + d * math.sin(math.radians(ang)), 2))


DECAP_MM = (5.0, 10.0, 20.0)


def _decap(c: Ctx):
    """The 100 nF decoupling cap to move, and the IC supply pin it serves.

    Each cap is paired with the nearest IC pin of its supply net. The same cap is moved at every
    distance, so the cap chosen is the one that can be re-connected at the most distances; ties
    go to a cap on the main IC, then to the best-placed one (nearest its pin)."""
    if getattr(c, "_decap_choice", 0) != 0:
        return c._decap_choice
    rows, main = [], c.main_ic()
    for best in _decaps(c):
        d0, _, f, pin, _, _, ic = best
        n = 0
        for d in DECAP_MM:
            n += any(place_ok(c, f, to) and reconnect(c, f, to) is not None
                     for to in _ring(pin, d, (pin[0] - ic.at[0], pin[1] - ic.at[1])))
        rows.append((-n, ic is not main, d0, f.ref, best))
    c._decap_choice = (min(rows)[4][6], min(rows)[4]) if rows else (None, None)
    return c._decap_choice


def _decaps(c: Ctx):
    ics = [f for f in c.b.fps if re.match(r"U\d", f.ref) and len(f.pads) >= 8]
    for f in sorted(c.b.fps, key=lambda f: f.ref):
        pads = [p for p in f.pads if p.net and p.copper]
        if not re.match(r"C\d", f.ref) or len(pads) != 2 or f.value != "100nF":
            continue
        pw = [p for p in pads if POWER_RE.search(p.net) and "GND" not in p.net]
        if len(pw) != 1 or not any("GND" in p.net for p in pads):
            continue
        best = None
        for ic in ics:
            for ip in ic.pads:
                if ip.net == pw[0].net:
                    d = _d(f.at, ic.pad_xy(ip))
                    if best is None or (d, ic.ref, ip.name) < (best[0], best[6].ref, best[5]):
                        best = (d, f.ref, f, ic.pad_xy(ip), pw[0].net, ip.name, ic)
        if best:
            yield best


def plan_decap(c: Ctx, mag: str, connected: bool):
    ic, best = _decap(c)
    if best is None:
        return
    d0, _, f, pin, net, pin_name, _ = best
    d = float(mag.removesuffix("mm"))
    for to in _ring(pin, d, (pin[0] - ic.at[0], pin[1] - ic.at[1])):
        if not place_ok(c, f, to):
            continue
        ops, how = [{"op": "move_fp", "ref": f.ref, "to": _r(to)}], {}
        if connected:
            got = reconnect(c, f, to)
            if got is None:
                continue
            ops += got[0]; how = got[1]
        yield {"ops": ops, "truth": {"part": f.ref, "value": f.value, "ic": ic.ref, "supply_pin": pin_name, "supply_net": net,
                                     "distance_mm_before": round(d0, 2), "distance_mm_after": round(_d(to, pin), 2),
                                     "connected": connected, "reconnect": how,
                                     "track_mm_added": round(sum(_d(o["a"], o["b"]) for o in ops if o["op"] == "add_seg"), 2),
                                     "vias_added": sum(o["op"] == "add_via" for o in ops)}}


def plan_xtal(c: Ctx, mag: str):
    ys = [f for f in c.b.fps if re.match(r"Y\d", f.ref)]
    if not ys:
        return
    f, ic = ys[0], c.main_ic()
    nets = {p.net for p in f.pads if p.net and "GND" not in p.net}
    # the MCU's oscillator pins: its pads on the crystal's nets, or one series resistor away
    pins = [ic.pad_xy(p) for p in ic.pads if p.net in nets or p.net and re.match(r"X(IN|OUT|TAL)", p.net)]
    if not pins:
        return
    pin = (sum(p[0] for p in pins) / len(pins), sum(p[1] for p in pins) / len(pins))
    for to in (to for d in (15.0, 18.0, 20.0, 12.0, 25.0) for to in _ring(pin, d, (pin[0] - ic.at[0], pin[1] - ic.at[1]))):
        if not place_ok(c, f, to):
            continue
        got = reconnect(c, f, to)
        if got is None:
            continue
        ops = [{"op": "move_fp", "ref": f.ref, "to": _r(to)}] + got[0]
        yield {"ops": ops, "truth": {"part": f.ref, "ic": ic.ref, "nets": sorted(nets),
                                     "distance_mm_before": round(_d(f.at, pin), 2), "distance_mm_after": round(_d(to, pin), 2),
                                     "reconnect": got[1],
                                     "track_mm_added": round(sum(_d(o["a"], o["b"]) for o in ops if o["op"] == "add_seg"), 2),
                                     "vias_added": sum(o["op"] == "add_via" for o in ops)}}


def _edge_gap(c: Ctx, f, at=None) -> float:
    x0, y0, x1, y1 = c.b.outline
    return min(min(p[0] - x0, x1 - p[0], p[1] - y0, y1 - p[1]) for p in (f.pad_xy(q, at) for q in f.pads))


def plan_connector(c: Ctx, mag: str):
    x0, y0, x1, y1 = c.b.outline
    for f in sorted((f for f in c.b.fps if re.match(r"J\d", f.ref)), key=lambda f: (len(f.pads), f.ref)):
        gaps = {(1, 0): f.at[0] - x0, (-1, 0): x1 - f.at[0], (0, 1): f.at[1] - y0, (0, -1): y1 - f.at[1]}
        n = min(gaps, key=lambda k: (gaps[k], k))          # inward normal of the nearest edge
        t = (n[1], n[0])
        for d in (10, 8, 12, 9, 11, 7, 13, 6, 14):
            for lat in (0, 1, -1, 2, -2, 3, -3, 4, -4, 6, -6, 8, -8):
                to = (round(f.at[0] + n[0] * d + t[0] * lat, 2), round(f.at[1] + n[1] * d + t[1] * lat, 2))
                if _edge_gap(c, f, to) < 6.0 or not place_ok(c, f, to):
                    continue
                got = reconnect(c, f, to)
                if got is None:
                    continue
                ops = [{"op": "move_fp", "ref": f.ref, "to": _r(to)}] + got[0]
                yield {"ops": ops, "truth": {"part": f.ref, "value": f.value, "pads": len(f.pads),
                                             "edge_gap_mm_before": round(_edge_gap(c, f), 2),
                                             "edge_gap_mm_after": round(_edge_gap(c, f, to), 2),
                                             "moved_mm": round(_d(to, f.at), 2), "reconnect": got[1],
                                             "track_mm_added": round(sum(_d(o["a"], o["b"]) for o in ops if o["op"] == "add_seg"), 2),
                                             "vias_added": sum(o["op"] == "add_via" for o in ops)}}


def plan_open_net(c: Ctx, mag: str):
    sig = {n: c.net_len[n] for n in c.signal_nets() if not USB_RE.search(n)}
    net = max(sig, key=lambda n: (sig[n], n)) if mag == "long" else min(sig, key=lambda n: (abs(sig[n] - 5.0), n))
    yield {"ops": [{"op": "delete_net_copper", "net": net}],
           "truth": {"net": net, "track_mm_deleted": round(sig[net], 2),
                     "segments_deleted": sum(s.net == net for s in c.b.segs),
                     "vias_deleted": sum(v.net == net for v in c.b.vias), "pads_on_net": c.pads_on[net]}}


def plan_gnd_pour_removed(c: Ctx, mag: str):
    zs = [z for z in c.b.zones if z.net and "GND" in z.net]
    if zs:
        yield {"ops": [{"op": "delete", "uuids": [z.uuid for z in zs]}],
               "truth": {"zones_deleted": len(zs), "layers": sorted(x for z in zs for x in z.layers),
                         "layers_in_todays_stimulus": sorted(x for z in zs for x in z.layers if x in ("F.Cu", "B.Cu"))}}


def plan_gnd_cut_usb(c: Ctx, mag: str):
    gnd = [z for z in c.b.zones if z.net and "GND" in z.net]
    gl = {x for z in gnd for x in z.layers}
    segs = [s for s in c.b.segs if USB_RE.search(s.net) and s.layer in (c.b.copper[0], c.b.copper[-1])]
    segs = [s for s in segs if gl - {s.layer}] or segs       # prefer a run with ground on ANOTHER layer under it
    if not segs or not gnd:
        return
    s = max(segs, key=lambda s: (s.length, s.uuid))
    order = c.b.copper
    here = order.index(s.layer)
    layers = sorted({x for z in gnd for x in z.layers}, key=lambda x: (x == s.layer, abs(order.index(x) - here)))
    layer = layers[0]                       # the return path: the nearest ground layer under the pair
    m = ((s.a[0] + s.b[0]) / 2, (s.a[1] + s.b[1]) / 2)
    u = ((s.b[0] - s.a[0]) / s.length, (s.b[1] - s.a[1]) / s.length)
    n = (-u[1], u[0])
    half_w, half_l = 0.75, 6.0
    pts = [_r((m[0] + su * half_w * u[0] + sn * half_l * n[0], m[1] + su * half_w * u[1] + sn * half_l * n[1]))
           for su, sn in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    poly = tuple(tuple(p) for p in pts)
    crossing = sorted({t.net for t in c.b.segs if USB_RE.search(t.net)
                       and P.Shape(None, ("*",), (0, 0), (0, 0), 0, poly).dist(t.a, t.b, 0) <= 0})
    yield {"ops": [{"op": "add_keepout", "layer": layer, "pts": pts}],
           "truth": {"cut_layer": layer, "pair_layer": s.layer, "slot_mm": [2 * half_w, 2 * half_l], "at": _r(m),
                     "usb_nets_crossing": crossing, "cut_layer_in_todays_stimulus": layer in ("F.Cu", "B.Cu")}}


def plan_power_narrowed(c: Ctx, mag: str):
    wide = [s for s in c.b.segs if POWER_RE.search(s.net) and "GND" not in s.net and s.w > c.sig_w + 0.05]
    if not wide:
        return
    by = collections.Counter()
    for s in wide:
        by[s.net] += s.length
    nets = [max(by, key=lambda n: (by[n], n))] if mag == "one_net" else sorted(by)
    pick = [s for s in wide if s.net in nets]
    yield {"ops": [{"op": "set_width", "uuids": [s.uuid for s in pick], "w": c.sig_w}],
           "truth": {"nets": nets, "segments": len(pick), "track_mm_narrowed": round(sum(s.length for s in pick), 2),
                     "width_mm_before": sorted({s.w for s in pick}), "width_mm_after": c.sig_w}}


def plan_ortho(c: Ctx, mag: str):
    diag = collections.Counter()
    for s in c.b.segs:
        if s.diagonal:
            diag[s.net] += s.length
    total = sum(diag.values())
    for margin in (0.0, 0.1, 0.2, 0.35):      # a stricter pre-filter each time KiCad's DRC objects
        ops, extra, nets, n_conv, mm = [], [], [], 0, 0.0
        for net in sorted(diag, key=lambda n: (-diag[n], n)):
            if mag == "3_nets" and len(nets) == 3:
                break
            dele, add = [], []
            for s in sorted((s for s in c.b.segs if s.net == net and s.diagonal and s.length >= 0.3), key=lambda s: s.uuid):
                for corner in ((s.b[0], s.a[1]), (s.a[0], s.b[1])):
                    skip = frozenset({s.uuid})
                    if c.free(s.layer, s.a, corner, s.w / 2, net, skip, extra, CLR + margin) and \
                            c.free(s.layer, corner, s.b, s.w / 2, net, skip, extra, CLR + margin):
                        new = [_seg(s.a, corner, s.w, s.layer, net), _seg(corner, s.b, s.w, s.layer, net)]
                        dele.append(s.uuid); add += new; extra += [_shape(o) for o in new]
                        n_conv += 1; mm += s.length
                        break
            if dele:
                nets.append(net)
                ops += [{"op": "delete", "uuids": dele}] + add
        if ops:
            yield {"ops": ops, "truth": {"nets": nets, "segments_converted": n_conv, "diagonal_mm_converted": round(mm, 2),
                                         "diagonal_mm_on_board": round(total, 2),
                                         "diagonal_share_converted": round(mm / total, 3) if total else 0,
                                         "prefilter_margin_mm": margin}}


def _hop(c: Ctx, s, cuts, layer, extra):
    """Ops that take segment ``s`` to ``layer`` between each pair of ``cuts`` (mm along it), via at each."""
    u = ((s.b[0] - s.a[0]) / s.length, (s.b[1] - s.a[1]) / s.length)
    pts = [s.a] + [(round(s.a[0] + u[0] * t, 4), round(s.a[1] + u[1] * t, 4)) for t in cuts] + [s.b]
    skip = frozenset({s.uuid})
    ops = []
    for k in range(len(pts) - 1):
        on = s.layer if k % 2 == 0 else layer
        if k % 2 and not c.free(on, pts[k], pts[k + 1], s.w / 2, s.net, skip, extra):
            return None
        ops.append(_seg(pts[k], pts[k + 1], s.w, on, s.net))
    for p in pts[1:-1]:
        if not c.via_ok(p, s.net, skip, extra + [_shape(o) for o in ops if o["op"] == "add_via"]):
            return None
        ops.append(_via(c, p, s.net))
    return ops


def plan_extra_vias(c: Ctx, mag: str):
    """N vias that change nothing: a straight outer-layer track hops to the other side and back.

    One net when a single net can take all N; otherwise the longest nets in turn."""
    n_want = int(mag)
    top, bot = c.b.copper[0], c.b.copper[-1]
    nets = sorted((n for n in c.signal_nets() if not USB_RE.search(n)), key=lambda n: (-c.net_len[n], n))

    def fill(net, ops, extra, dele, n):
        for s in sorted((s for s in c.b.segs if s.net == net and s.layer in (top, bot)), key=lambda s: (-s.length, s.uuid)):
            cuts = []
            for j in range(int((s.length - 1.0) // 3.0)):
                if n + len(cuts) >= n_want:
                    break
                cuts += [0.75 + 3.0 * j, 2.25 + 3.0 * j]
            got = _hop(c, s, cuts, bot if s.layer == top else top, extra) if cuts else None
            if got is None:
                continue
            dele.append(s.uuid); ops += got; extra += [_shape(o) for o in got]; n += len(cuts)
            if n >= n_want:
                break
        return n

    def cand(used, ops, dele, n):
        for o in ops:
            o.pop("r", None)
        return {"ops": [{"op": "delete", "uuids": dele}] + ops,
                "truth": {"nets": used, "vias_added": n, "vias_on_these_nets_before": sum(v.net in used for v in c.b.vias),
                          "vias_on_board_before": len(c.b.vias), "segments_cut": len(dele)}}
    for net in nets:
        ops, dele = [], []
        n = fill(net, ops, [], dele, 0)
        if n >= n_want:
            yield cand([net], ops, dele, n)
    for start in range(0, min(len(nets), 6)):
        ops, extra, dele, used, n = [], [], [], [], 0
        for net in nets[start:]:
            m = fill(net, ops, extra, dele, n)
            if m > n:
                used.append(net)
            n = m
            if n >= n_want:
                break
        if n >= n_want:
            yield cand(used, ops, dele, n)


def plan_signal_on_plane(c: Ctx, mag: str):
    inner = [x for x in c.b.copper[1:-1] if any(z.net and "GND" in z.net and x in z.layers for z in c.b.zones)]
    if not inner:
        return
    plane, k_want = inner[0], int(mag.split("_")[0])
    cands = sorted((s for s in c.b.segs if s.net in c.signal_nets() and s.length >= 5.0 and s.layer == c.b.copper[0]),
                   key=lambda s: (-s.length, s.uuid))
    for start in range(0, max(1, len(cands) - k_want), 2):
        ops, extra, dele, nets, mm = [], [], [], [], 0.0
        for s in cands[start:]:
            if s.net in nets:
                continue
            got = _hop(c, s, [0.8, round(s.length - 0.8, 4)], plane, extra)
            if got is None:
                continue
            dele.append(s.uuid); ops += got; extra += [_shape(o) for o in got]; nets.append(s.net); mm += s.length - 1.6
            if len(nets) == k_want:
                break
        if len(nets) == k_want:
            for o in ops:
                o.pop("r", None)
            yield {"ops": [{"op": "delete", "uuids": dele}] + ops,
                   "truth": {"plane_layer": plane, "nets": nets, "track_mm_on_plane": round(mm, 2), "vias_added": 2 * k_want,
                             "plane_layer_in_todays_stimulus": plane in ("F.Cu", "B.Cu")}}


PLANNERS = {
    "open_net": plan_open_net,
    "decap_far": lambda c, m: plan_decap(c, m, True),
    "decap_far_open": lambda c, m: plan_decap(c, m, False),
    "xtal_far": plan_xtal,
    "gnd_pour_removed": plan_gnd_pour_removed,
    "gnd_cut_usb": plan_gnd_cut_usb,
    "power_narrowed": plan_power_narrowed,
    "ortho_jogs": plan_ortho,
    "extra_vias": plan_extra_vias,
    "connector_inboard": plan_connector,
    "signal_on_plane": plan_signal_on_plane,
}
# Classes whose point is the layout, so the search keeps going until KiCad says the board is
# still connected and clean. The others are measured as they fall.
WANT_CLEAN = {"decap_far", "xtal_far", "ortho_jogs", "extra_vias", "connector_inboard", "signal_on_plane"}
MAX_TRIES = 12


def plan_board(name: str, out: Path) -> dict:
    c = Ctx(name, REPO / BASES[name])
    base = measure(c.text, name, c.pro, out / "boards" / name / "clean")
    print(f"{name}: base {base}", flush=True)
    if base["drc_errors"] or base["unconnected"]:
        raise SystemExit(f"{name}: base board is not fab-clean: {base}")
    variants, skipped = [], []
    for defect, mag, prio in DEFECTS:
        vid = f"{defect}__{mag}"
        best, tried = None, 0
        for cand in PLANNERS[defect](c, mag):
            tried += 1
            text = P.apply_ops(c.b, cand["ops"], f"{name}/{vid}")
            m = measure(text, name, c.pro, out / "boards" / name / vid)
            score = m["drc_errors"] + m["unconnected"]
            if best is None or score < best[0]:
                best = (score, cand, m, text)
            if defect not in WANT_CLEAN or score == 0 or tried >= MAX_TRIES:
                break
        if best is None:
            skipped.append({"defect": defect, "magnitude": mag, "why": "does not apply to this board, or no candidate passed the geometric pre-filter"})
            print(f"{name}: {vid} SKIPPED", flush=True)
            continue
        score, cand, m, text = best
        measure(text, name, c.pro, out / "boards" / name / vid)        # leave the CHOSEN board on disk
        variants.append({"id": vid, "defect": defect, "magnitude": mag, "priority": prio, "criterion": CRITERION[defect],
                         "truth": cand["truth"], "drc": m, "connectivity_confound": score > 0,
                         "candidates_measured": tried, "sha256": sha(text), "ops": cand["ops"]})
        print(f"{name}: {vid} tried {tried} -> errors {m['drc_errors']} unconnected {m['unconnected']} {json.dumps(cand['truth'])[:200]}", flush=True)
    return {"source": BASES[name], "sha256": sha(c.text), "copper_layers": c.b.copper, "drc": base,
            "variants": variants, "skipped": skipped}


def cmd_plan(a):
    out = Path(a.out)
    with concurrent.futures.ThreadPoolExecutor(3) as ex:
        boards = dict(zip(a.boards, ex.map(lambda n: plan_board(n, out), a.boards)))
    old = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {"boards": {}}
    old["issue"] = 2542
    old["kicad_cli"] = subprocess.run(["kicad-cli", "version"], capture_output=True, text=True).stdout.strip()
    old["boards"].update(boards)
    MANIFEST.write_text(json.dumps(old, indent=1) + "\n")
    print("wrote", MANIFEST)


# ----------------------------------------------------------------------------- build
def variant_text(manifest: dict, name: str, vid: str) -> str:
    """The variant board, from the committed base and the manifest alone (no KiCad)."""
    text = (REPO / manifest["boards"][name]["source"]).read_text()
    if vid == "clean":
        return text
    v = next(v for v in manifest["boards"][name]["variants"] if v["id"] == vid)
    return P.apply_ops(P.load(text), v["ops"], f"{name}/{vid}")


def cmd_build(a):
    man, out = json.loads(MANIFEST.read_text()), Path(a.out)
    jobs = _jobs(a, man)

    def one(job):
        n, vid = job
        pro = (REPO / man["boards"][n]["source"]).with_suffix(".kicad_pro")
        return job, measure(variant_text(man, n, vid), n, pro, out / "boards" / n / vid)
    drift = 0
    with concurrent.futures.ThreadPoolExecutor(4) as ex:
        for (n, vid), m in ex.map(one, jobs):
            want = man["boards"][n]["drc"] if vid == "clean" else next(v["drc"] for v in man["boards"][n]["variants"] if v["id"] == vid)
            same = (m["drc_errors"], m["unconnected"]) == (want["drc_errors"], want["unconnected"])
            drift += not same
            print(f"{n}/{vid}: errors {m['drc_errors']} unconnected {m['unconnected']}" + ("" if same else f"  != manifest {want}"))
    print(f"built {len(jobs)} boards under {out / 'boards'}; {drift} differ from the manifest's DRC")
    return 1 if drift else 0


# ----------------------------------------------------------------------------- render + compose
def _jobs(a, man, with_clean=True):
    """(board, variant) pairs to work on: the whole manifest, or the --subset file's selection."""
    pick = json.loads(Path(a.subset).read_text()) if a.subset else None
    out = []
    for n in a.boards:
        if pick is not None and n not in pick:
            continue
        ids = [v["id"] for v in man["boards"][n]["variants"] if pick is None or v["id"] in pick[n]]
        if pick is not None and set(pick[n]) - set(ids):
            raise SystemExit(f"--subset names variants the manifest does not have: {sorted(set(pick[n]) - set(ids))}")
        out += [(n, vid) for vid in (["clean"] if with_clean else []) + ids]
    return out


def cmd_render(a):
    """The production PCB stimulus (SR-2540/SR-2541/SR-2544): harness/pcb_stimulus.py's labelled panel stack,
    FRONT VIEW + one panel per copper layer. Render settings are that script's, not this one's."""
    man, out = json.loads(MANIFEST.read_text()), Path(a.out)
    env = {**os.environ, "PYTHONPATH": str(REPO / "kicad_mcp")}

    def one(job):
        n, vid = job
        d = out / "boards" / n / vid
        r = subprocess.run([sys.executable, str(HARNESS / "pcb_stimulus.py"), str(d / f"{n}.kicad_pcb"), str(d / "_eval")],
                           capture_output=True, text=True, env=env)
        return job, r.returncode, (r.stdout.strip() + " " + r.stderr.strip()[-300:])[:260]
    bad = 0
    with concurrent.futures.ThreadPoolExecutor(a.jobs) as ex:
        for (n, vid), rc, msg in ex.map(one, _jobs(a, man)):
            bad += rc != 0
            print(f"{n}/{vid}: exit {rc} {msg}", flush=True)
    return 1 if bad else 0


def cmd_restack(a):
    """SR-2559: the same rendered panels under another registered layout. Two stimulus kinds are
    compared on one render, so a pixel that differs between them is the layout's and nothing else's."""
    sys.path.insert(0, str(HARNESS))
    import pcb_stimulus
    man, out = json.loads(MANIFEST.read_text()), Path(a.out)
    for n, vid in _jobs(a, man):
        meta = pcb_stimulus.restack(str(out / "boards" / n / vid / "_eval"))
        print(f"{n}/{vid}: {meta['kind']} {meta['px']} half-scale {meta.get('half_scale', [])}")
    return 0


def sent_size(w, h):
    """(w, h, scale) judge_api.py sends a w x h pair at: the API's vision limit, applied client-side."""
    sys.path.insert(0, str(HARNESS))
    import judge_api
    sw, sh = judge_api.resized_size(w, h)
    return sw, sh, sw / w


def cmd_scale(a):
    """SR-2559: px per mm each board's pairs reach the judge at. scale = compose.pair_image's reduction
    to MAXW per side x the vision-limit reduction; a half-scale panel is at half of it."""
    sys.path.insert(0, str(HARNESS))
    import compose
    import pcb_stimulus
    from PIL import Image
    out = Path(a.out)
    print("| board | kind | panels | stack px | pair px | sent px | visual tokens | scale of the render | px/mm full panels | px/mm half panels |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for n in a.boards:
        ev = out / "boards" / n / "clean" / "_eval"
        if not (ev / "pcb_stack.png").exists():
            continue
        meta = pcb_stimulus.require_stack(ev / "pcb_stack.png")
        dpi = json.loads((ev / "pcb_stimulus.json").read_text())["pcb_stimulus"]["dpi"]
        with Image.open(ev / "pcb_stack.png") as im:
            pair = compose.pair_image(im.convert("RGB"), im.convert("RGB"), True)
            k0 = min(1.0, compose.MAXW / im.width)
            w, h, k1 = sent_size(*pair.size)
            half = meta.get("half_scale", [])
            mm = dpi / 25.4 * k0 * k1
            print(f"| {n} | {meta['kind']} | {len(meta['panels'])} ({len(half)} at half scale) | {im.width} x {im.height} | "
                  f"{pair.width} x {pair.height} | {w} x {h} | {math.ceil(w / 28) * math.ceil(h / 28)} | "
                  f"{k0 * k1:.2f} | {mm:.1f} | {f'{mm * pcb_stimulus.HALF:.1f}' if half else '-'} |")
    return 0


def cmd_compose(a):
    sys.path.insert(0, str(HARNESS))
    import compose
    import compose_pairs
    man, out = json.loads(MANIFEST.read_text()), Path(a.out)
    jobs = _jobs(a, man, with_clean=False)
    for n in dict.fromkeys(b for b, _ in jobs):
        panels = out / "panels" / n
        shutil.rmtree(panels, ignore_errors=True)
        shutil.rmtree(out / "pairs" / n, ignore_errors=True)
        (panels / "clean").mkdir(parents=True); (panels / "defect").mkdir()
        compose.pcb_stack(str(out / "boards" / n / "clean"))                # refuses anything but the labelled stack
        for vid in (v for b, v in jobs if b == n):
            # copied, not re-saved: the stack's metadata chunk is what compose_pairs.py checks
            shutil.copy(out / "boards" / n / "clean" / "_eval" / "pcb_stack.png", panels / "clean" / f"{vid}.png")
            shutil.copy(out / "boards" / n / vid / "_eval" / "pcb_stack.png", panels / "defect" / f"{vid}.png")
        compose_pairs.main([str(out / "pairs" / n), "--modality", "pcb", "--controls", str(a.controls), "--seed", "2542",
                            "--batch", "99", f"clean={panels / 'clean'}", f"defect={panels / 'defect'}"])


# ----------------------------------------------------------------------------- judge + report
STD = "j1=claude-opus-5-5,j2_mirrored=claude-sonnet-5-5,j3=claude-fable-5-1"       # the round gate (judge-schematic skill)
MIR = "j1_mirrored=claude-opus-5-5,j2=claude-sonnet-5-5,j3_mirrored=claude-fable-5-1"


def cmd_judge(a):
    out, rc = Path(a.out), 0
    for n in a.boards:
        if not (out / "pairs" / n / "batch1").is_dir():
            continue
        for run, judges in (("std", STD), ("mir", MIR)):
            cmd = [sys.executable, str(HARNESS / "judge_api.py"), str(out / "pairs" / n / "batch1"),
                   "--out", str(out / "judging" / n / run / "batch1"), "--judges", judges, "--max-usd", str(a.max_usd)]
            cmd += ["--key-file", a.key_file] if a.key_file else []
            cmd += ["--dry-run"] if a.dry_run else []
            cmd += ["--tiles"] if a.tiles else []        # SR-2803: overview + full-resolution crops
            print(f"== {n} {run}", flush=True)
            rc = max(rc, subprocess.run(cmd).returncode)
    return rc


# Does a ballot's one-line reason describe the planted change? A keyword rule per class, applied to
# every reason whatever its vote, then corrected by hand in reason_overrides.json after reading
# them (the rule is a first pass, the reading is the measurement). All patterns of a class must hit.
_FAR = r"far|away|distan|moved|moves|relocat|strand|displac|apart|remote|set back|further|inboard|inward|pulled|corner|below|not near|no longer|isolated|stray"
NAMES = {
    "open_net": [r"unrouted|missing|no track|no trace|not routed|unconnected|incomplete|lacks|absent|omits|stops short|floating|has neither|no connection"],
    "decap_far": [r"decoupl|bypass|100\s?nF|\bC\d+\b|\bcap", _FAR],
    "decap_far_open": [r"decoupl|bypass|100\s?nF|\bC\d+\b|\bcap", _FAR],
    "xtal_far": [r"crystal|\bY1\b|12\s?MHz|oscillator|xtal", _FAR],
    "gnd_pour_removed": [r"pour|plane|fill|flood", r"no |none|without|lacks|missing|absent|removed|empty|bare|only one side|has (a|ground)|adds"],
    "gnd_cut_usb": [r"slot|cut|gap|split|void|notch|break|interrupt|strip|opening", r"ground|pour|plane|return|fill"],
    "power_narrowed": [r"wide|thin|narrow|width|thick|fat|heav"],
    "ortho_jogs": [r"45|orthogonal|90|right.angle|stair|diagonal|jog"],
    # "same placement, routing and vias" is not a sighting: the reason has to say there are MORE of them
    "extra_vias": [r"(extra|unnecessary|needless|pointless|additional|more|fewer|stray|chain of|column of|pairs? of|dozen)\W+(\w+\W+){0,3}vias?"
                   r"|via[- ](hops?|chain|pairs?|stitch)|layer.hop|hops? (through|between|onto)"],
    "connector_inboard": [r"connector|\bJ\d\b|header", r"edge|inboard|inward|interior|middle|pulled|moved in|set in"],
    "signal_on_plane": [r"plane|inner|In1|internal layer|ground return"],
}


def names_defect(defect: str, reason: str) -> bool:
    return all(re.search(p, reason, re.I) for p in NAMES[defect])


def load_ballots(out: Path, ballots_dir: Path, name: str):
    sys.path.insert(0, str(HARNESS))
    from analyze_designs import judge_vote, load_design, panel_vote
    key_f = ballots_dir / name / "key.json"
    if not key_f.exists():
        key_f = out / "pairs" / name / "key.json"
    key = json.loads(key_f.read_text())
    ballots, reasons, _ = load_design(f"{ballots_dir / name / 'std'}+{ballots_dir / name / 'mir'}")
    return key, ballots, reasons, judge_vote, panel_vote


def cmd_report(a):
    man, out = json.loads(MANIFEST.read_text()), Path(a.out)
    bdir = Path(a.ballots) if a.ballots else out / "judging"
    over_f = bdir / "reason_overrides.json"       # hand corrections belong to one set of ballots
    over = json.loads(over_f.read_text()) if over_f.exists() else {}
    rows, controls, reasons_out = [], [], {}
    for n in a.boards:
        if not (bdir / n / "std").is_dir():          # a board this run did not judge (a --subset run)
            continue
        key, ballots, reasons, judge_vote, panel_vote = load_ballots(out, bdir, n)
        judges = sorted(ballots)
        vmap = {v["id"]: v for v in man["boards"][n]["variants"]}
        for pid, k in sorted(key.items()):
            side = {"LEFT": k["left"], "RIGHT": k["right"], "TIE": "TIE"}
            if k["control"]:
                controls.append({"board": n, "pair": pid, "fixture": k["fixture"], "side": k["left"],
                                 "panel": panel_vote(ballots, pid),
                                 "per_judge": {j: judge_vote(ballots, j, pid) for j in judges},
                                 "per_judge_ballots": {j: "".join(v[0] for _, v in ballots[j].get(pid, [])) for j in judges}})
                continue
            v = vmap[k["fixture"]]
            per = {j: side[judge_vote(ballots, j, pid)] for j in judges}
            raw = {j: "".join(side[x][0].upper() for _, x in ballots[j].get(pid, [])) for j in judges}
            each, cats = {}, collections.Counter()
            for j in judges:
                why = dict(reasons[j].get(pid, []))
                for o, x in ballots[j].get(pid, []):
                    bid = f"{j}/{o}"
                    auto = names_defect(v["defect"], why.get(o, ""))
                    named = over.get(f"{n}/{v['id']}", {}).get(bid, auto)
                    vote = side[x]
                    cat = ("detected" if named else "clean_other_reason") if vote == "clean" else \
                          ("seen_not_penalised" if named else "not_seen") if vote == "TIE" else \
                          ("seen_preferred_defect" if named else "defect_other_reason")
                    cats[cat] += 1
                    each[bid] = {"vote": vote, "names_defect": named, "keyword_rule": auto, "category": cat, "reason": why.get(o, "")}
            rows.append({"board": n, "pair": pid, **{x: v[x] for x in ("id", "defect", "magnitude", "priority")},
                         "drc_errors": v["drc"]["drc_errors"], "unconnected": v["drc"]["unconnected"],
                         "panel": side[panel_vote(ballots, pid)], "per_judge": per, "ballots": raw,
                         "categories": dict(cats), "ballots_naming_defect": cats["detected"],
                         "ballots_total": sum(cats.values())})
            reasons_out[f"{n}/{v['id']}"] = {"panel": rows[-1]["panel"], "ballots": each}
    res = {"rows": rows, "controls": controls}
    md = render_md(res, man)
    print(md)
    if a.md:
        Path(a.md).write_text(md)
    if a.json:
        Path(a.json).write_text(json.dumps(res, indent=1) + "\n")
    if a.reasons:
        Path(a.reasons).write_text(json.dumps(reasons_out, indent=1) + "\n")
    bad = [c for c in controls if c["panel"] != "TIE"]
    return 1 if bad else 0


def _cell(v):
    return {"clean": "clean", "defect": "DEFECT", "TIE": "tie"}[v]


def render_md(res: dict, man: dict) -> str:
    rows, L = res["rows"], []
    L.append("| board | defect | magnitude | prio | variant DRC err / unconn | panel prefers | opus | sonnet | fable | ballots (c=clean d=defect t=tie) | ballots naming the defect |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for r in sorted(rows, key=lambda r: (r["priority"], r["defect"], r["magnitude"], r["board"])):
        pj = r["per_judge"]
        ct = r.get("categories", {})
        names = (f"{r['ballots_naming_defect']}/{r['ballots_total']}"
                 + (f" (+{ct['clean_other_reason']} clean, other reason)" if ct.get("clean_other_reason") else "")
                 + (f" (+{ct['seen_not_penalised']} saw it, tied)" if ct.get("seen_not_penalised") else "")
                 + (f" (+{ct['seen_preferred_defect']} saw it, preferred it)" if ct.get("seen_preferred_defect") else ""))
        L.append(f"| {r['board']} | {r['defect']} | {r['magnitude']} | {r['priority']} | {r['drc_errors']} / {r['unconnected']} | "
                 f"{_cell(r['panel'])} | {_cell(pj.get('j1', 'TIE'))} | {_cell(pj.get('j2', 'TIE'))} | {_cell(pj.get('j3', 'TIE'))} | "
                 f"{' '.join(j + '=' + b.lower() for j, b in sorted(r['ballots'].items()))} | {names} |")
    L.append("")
    L.append("| defect | prio | pairs | panel: clean | tie | defect | ballots: clean | tie | defect | detected (clean + names it) | clean, other reason | saw it, tied | saw it, preferred it |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    by = collections.defaultdict(list)
    for r in rows:
        by[(r["priority"], r["defect"])].append(r)
    for (prio, defect), rs in sorted(by.items()):
        pc = collections.Counter(r["panel"] for r in rs)
        bc = collections.Counter(ch for r in rs for b in r["ballots"].values() for ch in b)
        ct = collections.Counter()
        for r in rs:
            ct.update(r.get("categories", {}))
        tot = sum(r["ballots_total"] for r in rs)
        L.append(f"| {defect} | {prio} | {len(rs)} | {pc['clean']} | {pc['TIE']} | {pc['defect']} | {bc['C']} | {bc['T']} | {bc['D']} | "
                 f"{ct['detected']}/{tot} | {ct['clean_other_reason']} | {ct['seen_not_penalised']} | {ct['seen_preferred_defect']} |")
    L.append("")
    # SR-2559: does a judge say the same thing about a pair whichever side the clean board is on?
    n = len(rows)
    L.append(f"order consistency (a judge's two orders agree, of {n} planted pairs): "
             + ", ".join(f"{j} {sum(len(set(r['ballots'].get(j, ''))) == 1 for r in rows)}" for j in ("j1", "j2", "j3"))
             + "; of those, both orders on a side (not TIE): "
             + ", ".join(f"{j} {sum(r['ballots'].get(j, '') in ('CC', 'DD') for r in rows)}" for j in ("j1", "j2", "j3")))
    L.append("")
    cs = res["controls"]
    L.append(f"controls: {len(cs)} pixel-identical pairs; panel false preferences {sum(c['panel'] != 'TIE' for c in cs)}; "
             + "per judge (both orders agreeing on a side) "
             + ", ".join(f"{j} {sum(c['per_judge'].get(j, 'TIE') != 'TIE' for c in cs)}" for j in ("j1", "j2", "j3"))
             + f"; single ballots off TIE {sum(ch != 'T' for c in cs for b in c['per_judge_ballots'].values() for ch in b)}"
             + f" of {sum(len(b) for c in cs for b in c['per_judge_ballots'].values())}")
    return "\n".join(L) + "\n"


def cmd_rejudge(a):
    for step in (cmd_build, cmd_render, cmd_compose, cmd_judge, cmd_report):
        rc = step(a)
        if rc and step is not cmd_build:    # a DRC that drifted from the manifest is reported, not fatal
            return rc
    return 0


def default_out() -> str:
    sys.path.insert(0, str(REPO / "kicad_mcp"))
    from kicad_mcp.render_dir import category_render_dir
    return str(category_render_dir("pcb", "planted_defects_2542"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("plan", "build", "render", "restack", "scale", "compose", "judge", "report", "rejudge"))
    ap.add_argument("--out", help="work dir for boards, renders, pairs and ballots (default: kicad_mcp/renders/pcb/<today>/planted_defects_2542)")
    ap.add_argument("--boards", nargs="*", default=list(BASES))
    ap.add_argument("--controls", type=int, default=4, help="pixel-identical controls per board batch")
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--max-usd", type=float, help="per judge_api.py run (two runs per board)")
    ap.add_argument("--key-file")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--tiles", action="store_true", help="judge: pass --tiles to judge_api.py (crops of a reduced pair)")
    ap.add_argument("--ballots", help="report: read ballots from here instead of <out>/judging")
    ap.add_argument("--subset", help='JSON {board: [variant id, ...]}: build/render/compose only these (plus each board\'s clean)')
    ap.add_argument("--md"); ap.add_argument("--json"); ap.add_argument("--reasons")
    a = ap.parse_args(argv)
    a.out = a.out or default_out()
    if a.cmd in ("judge", "rejudge") and a.max_usd is None:
        ap.error("--max-usd is required to judge")
    return {"plan": cmd_plan, "build": cmd_build, "render": cmd_render, "restack": cmd_restack, "scale": cmd_scale,
            "compose": cmd_compose, "judge": cmd_judge,
            "report": cmd_report, "rejudge": cmd_rejudge}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main() or 0)
