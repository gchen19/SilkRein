"""From a traced typical-application figure to (1) a datasheet-shaped symbol,
(2) a placement template, (3) the template mapped onto a fixture's parts, and
(4) the template realised on ANY symbol's pin positions as ``sch_at_mm`` /
``sch_rotation_deg`` pins.

Inputs are the JSON written by ``figure_trace.py`` and ``pin_table.py`` (no
PDF is read here). Nothing in product code imports this module.
"""
from __future__ import annotations

import itertools
import math
import re
from dataclasses import dataclass, field

GRID = 2.54
HALF = 1.27
PASSIVE_SPAN = 7.62       # Device:C / R / L pin-to-pin
COL_PITCH = 10.16         # one column of parts beside the IC
R_BODY = 5.08             # Device:R body length
CHAR_MM = 1.1             # a 1.27 mm pin-name glyph's advance, roughly
NAME_GAP = 1.27           # pin-name offset from the body edge

# --- names, values ------------------------------------------------------------------


def norm(name: str) -> str:
    return re.sub(r"[^A-Z0-9/]", "", (name or "").upper())


_MULT = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "k": 1e3,
         "M": 1e6, "": 1.0}


def parse_value(text: str | None) -> tuple[float | None, int]:
    """``("4x 22 µF")`` → ``(22e-6, 4)``; ``"24.9k"`` → ``(24900, 1)``."""
    if not text:
        return None, 1
    t = text.replace(" ", "").replace("Ω", "").replace("Ω", "")
    count = 1
    m = re.match(r"^(\d+)x(.*)$", t)
    if m:
        count, t = int(m.group(1)), m.group(2)
    m = re.match(r"^(\d+(?:\.\d+)?)([pnuµμmkM]?)([FH]?)$", t)
    if not m:
        return None, count
    return float(m.group(1)) * _MULT[m.group(2)], count


def kind_of(ref: str) -> str:
    return ref[:1].upper()


# --- (1) the datasheet-shaped symbol -----------------------------------------------

def electrical_type(name: str) -> str:
    """Pin type by name, the rule the stock KiCad switcher symbols follow."""
    n = norm(name)
    if n.startswith("VIN") or n == "BIAS":
        return "power_in"
    if "GND" in n:
        return "power_in"
    if n in ("VCC", "INTVCC"):
        return "power_out"
    if n == "SW":
        return "output"
    if n == "PG":
        return "open_collector"
    if n in ("EN", "EN/UV", "FB", "SYNC/MODE"):
        return "input"
    return "passive"


@dataclass
class SymPin:
    number: str
    name: str
    side: str            # left | right | top | bottom
    x: float             # lib frame, mm, y UP; the pin TIP
    y: float
    angle: int
    etype: str
    hidden: bool = False


@dataclass
class DsSymbol:
    name: str
    half_w: float
    half_h: float
    pins: list[SymPin]
    report: dict = field(default_factory=dict)
    scale_mm_per_pt: float = 0.0


def _snap(v: float, step: float = GRID) -> float:
    return round(v / step) * step


def _place_side(offsets: list[float], length_hint: float) -> tuple[list[float], float]:
    """Snap pin offsets along one side to the grid, keep their order, at least
    one grid step from each corner and from each other. Returns the offsets and
    the side length that holds them."""
    out = []
    for o in offsets:
        v = max(GRID, _snap(o))
        if out and v < out[-1] + GRID:
            v = out[-1] + GRID
        out.append(v)
    need = (out[-1] + GRID) if out else 2 * GRID
    return out, max(need, _snap(length_hint))


def build_ds_symbol(trace: dict, table: list[dict], name: str,
                    ep_number: dict[str, str] | None = None) -> DsSymbol:
    """The IC body and pins as the figure draws them.

    Every pin-table number is placed: a figure pin with several package pins
    (``GND1`` = 6, 7) is one visible pin with the others stacked hidden under it;
    an exposed pad the figure draws (``AGND`` on LMR33630) is that pin; one it
    does not draw (LT8640 ``SW`` pads 21, 22) stacks hidden on its named pin.
    ``ep_number`` names the footprint pad of a table ``EP`` (the fixture's
    footprint numbers the HSOIC PowerPAD 9).
    """
    ep_number = ep_number or {}
    bx0, by0, bx1, by1 = trace["body"]
    by_name = {norm(r["name"]): r for r in table}
    fig_pins = [p for p in trace["pins"] if p.get("name")]
    # one terminal per name (a figure name drawn twice keeps its first)
    seen, uniq = set(), []
    for p in fig_pins:
        if norm(p["name"]) not in seen:
            seen.add(norm(p["name"]))
            uniq.append(p)
    report = {"figure_pins": [p["name"] for p in uniq], "not_in_table": [],
              "table_not_in_figure": [], "stacked_hidden": [], "placed_by_rule": []}
    for p in uniq:
        if norm(p["name"]) not in by_name:
            report["not_in_table"].append(p["name"])
    # scale: the figure's pin pitch -> one grid step
    pitches = []
    for side in ("left", "right", "top", "bottom"):
        coord = 1 if side in ("left", "right") else 0
        vals = sorted(p["pos"][coord] for p in uniq if p["side"] == side)
        pitches += [b - a for a, b in itertools.pairwise(vals) if b - a > 1.0]
    pitches.sort()
    median = pitches[len(pitches) // 2] if pitches else 20.0
    # Scale: the figure's resistor glyph -> a KiCad Device:R body (5.08 mm), so
    # the parts around the IC keep the figure's proportions to the IC: a KiCad
    # passive is about three pin pitches long, the figure's about one. Without
    # a resistor, the tightest pitch the figure uses on purpose -> 2 grid steps
    # (a squeeze far below the median, LT8640's SW / BIAS, is pushed apart).
    r_len = sorted(math.hypot(c["terminals"][0]["pos"][0] - c["terminals"][1]["pos"][0],
                              c["terminals"][0]["pos"][1] - c["terminals"][1]["pos"][1])
                   for c in trace["components"] if c["kind"] == "R")
    if r_len:
        s = R_BODY / r_len[len(r_len) // 2]
    else:
        pitch = min((p for p in pitches if p >= 0.7 * median), default=median)
        s = 2 * GRID / pitch
    sides: dict[str, list[dict]] = {}
    for p in uniq:
        sides.setdefault(p["side"], []).append(p)
    # side lengths: left/right run along y (from the top), top/bottom along x
    placed: dict[str, float] = {}
    h_need = (by1 - by0) * s
    w_need = (bx1 - bx0) * s
    for side in ("left", "right"):
        ps = sorted(sides.get(side, []), key=lambda p: p["pos"][1])
        offs, length = _place_side([(p["pos"][1] - by0) * s for p in ps], h_need)
        h_need = max(h_need, length)
        placed.update({p["name"]: o for p, o in zip(ps, offs)})
    for side in ("top", "bottom"):
        ps = sorted(sides.get(side, []), key=lambda p: p["pos"][0])
        offs, length = _place_side([(p["pos"][0] - bx0) * s for p in ps], w_need)
        w_need = max(w_need, length)
        placed.update({p["name"]: o for p, o in zip(ps, offs)})
    # room for the pin NAMES: a top / bottom pin's name runs into the body
    # (rotated) and must clear the side pins' rows; left and right names must
    # not meet in the middle
    def text_mm(names):
        return max((len(n) * CHAR_MM for n in names), default=0.0)
    for side, coord_names in (("top", "top"), ("bottom", "bottom")):
        tb = [p["name"] for p in sides.get(side, [])]
        if tb:
            side_rows = [placed[p["name"]] for p in sides.get("left", []) + sides.get("right", [])]
            if side == "bottom":
                h_need = max(h_need, max(side_rows, default=0) + text_mm(tb) + 2 * NAME_GAP)
            else:  # top names push the side rows down: grow the body by the overhang
                over = text_mm(tb) + 2 * NAME_GAP - min(side_rows, default=GRID)
                if over > 0:
                    for p in sides.get("left", []) + sides.get("right", []):
                        placed[p["name"]] += math.ceil(over / GRID) * GRID
                    h_need += math.ceil(over / GRID) * GRID
    lr = text_mm([p["name"] for p in sides.get("left", [])]) + text_mm(
        [p["name"] for p in sides.get("right", [])]) + 2 * NAME_GAP + GRID
    w_need = max(w_need, lr)
    # an even number of grid steps so the body centre sits on the grid
    H = math.ceil(h_need / (2 * GRID)) * 2 * GRID
    W = math.ceil(w_need / (2 * GRID)) * 2 * GRID
    hw, hh = W / 2, H / 2
    pins: list[SymPin] = []
    for p in uniq:
        row = by_name.get(norm(p["name"]))
        if row is None:
            continue
        o = placed[p["name"]]
        if p["side"] == "left":
            x, y, ang = -hw - GRID, hh - o, 0
        elif p["side"] == "right":
            x, y, ang = hw + GRID, hh - o, 180
        elif p["side"] == "top":
            x, y, ang = -hw + o, hh + GRID, 270
        else:
            x, y, ang = -hw + o, -hh - GRID, 90
        nums = [ep_number.get(n, n) for n in row["numbers"]]
        for k, num in enumerate(nums):
            # a stacked duplicate is PASSIVE: KiCad treats a hidden power_in pin
            # as an implicit global label of its name (a hidden GND1 pin joined
            # a global net "GND1" and ERC warned multiple_net_names)
            etype = electrical_type(row["name"]) if k == 0 else "passive"
            pins.append(SymPin(num, row["name"], p["side"], x, y, ang, etype, hidden=k > 0))
            if k > 0:
                report["stacked_hidden"].append(f"{num} under {row['name']}")
    drawn = {norm(p["name"]) for p in uniq}
    for row in table:
        if norm(row["name"]) not in drawn:
            report["table_not_in_figure"].append(row["name"])
    report["scale_mm_per_pt"] = round(s, 4)
    report["body_mm"] = [W, H]
    return DsSymbol(name, hw, hh, pins, report, s)


def render_ds_symbol(sym: DsSymbol, lib_qualified: str | None = None) -> str:
    """The symbol through the repo's own writer (``silkroute.parts.symbols``),
    then the stacked duplicate pins marked ``(hide yes)`` (the writer has no
    per-pin hide)."""
    from silkroute.parts.symbols.generators import (
        Symbol,
        default_properties,
        render_symbol,
    )

    layout = _layout(sym)
    # Reference / Value clear the top and bottom pins when the figure draws some
    clear = GRID if any(p.side in ("top", "bottom") for p in sym.pins) else 0.0
    props = default_properties(name=sym.name, ref_prefix="U",
                               body_half_height=sym.half_h + clear,
                               description="Datasheet-shaped symbol (#437 proof of concept): "
                                           "pin sides and order from the typical-application "
                                           "figure")
    text = render_symbol(Symbol(sym.name, layout, props))
    text = hide_stacked(text, {p.number for p in sym.pins if p.hidden})
    if lib_qualified:
        text = text.replace(f'(symbol "{sym.name}"', f'(symbol "{lib_qualified}"', 1)
    return text


def render_ds_library(sym: DsSymbol) -> str:
    """A whole ``.kicad_sym`` library holding the one symbol (the writer's own
    ``render_library``), stacked pins hidden."""
    from silkroute.parts.symbols.generators import Symbol, render_library

    body = render_ds_symbol(sym)
    lib = render_library([Symbol(sym.name, _layout(sym), [])])
    start = lib.index(f'\t(symbol "{sym.name}"')
    end = lib.rindex(")")  # the library's closing paren
    return lib[:start] + body + "\n" + lib[end:]


def _layout(sym: DsSymbol):
    from silkroute.parts.symbols.layout import LaidOutPin, SymbolLayout

    side_code = {"left": "L", "right": "R", "top": "T", "bottom": "B"}
    return SymbolLayout([LaidOutPin(p.number, p.name, p.etype, side_code[p.side], p.x, p.y,
                                    p.angle) for p in sym.pins], sym.half_w, sym.half_h)


def hide_stacked(text: str, hidden: set[str]) -> str:
    """Mark ``(hide yes)`` on the pins numbered in ``hidden`` (the writer has no
    per-pin hide; KiCad's own libraries stack and hide duplicate pins)."""
    out, lines = [], text.split("\n")
    for i, line in enumerate(lines):
        out.append(line)
        if not line.strip().startswith("(pin "):
            continue
        num = None
        for nxt in lines[i + 1:]:
            if nxt.strip().startswith("(pin "):
                break
            m = re.search(r'\(number "([^"]+)"', nxt)
            if m:
                num = m.group(1)
                break
        if num in hidden:
            indent = line[: len(line) - len(line.lstrip())]
            out.append(f"{indent}\t(hide yes)")
    return "\n".join(out)


# --- (2) the placement template --------------------------------------------------------

def figure_template(trace: dict) -> list[dict]:
    """Per figure part: kind, value, side of the IC, column rank outward from
    that side, orientation, its terminals' nets and figure positions."""
    bx0, by0, bx1, by1 = trace["body"]
    rows = []
    for c in trace["components"]:
        cx, cy = c["center"]
        if cx < bx0:
            side, dist = "left", bx0 - cx
        elif cx > bx1:
            side, dist = "right", cx - bx1
        elif cy < by0:
            side, dist = "top", by0 - cy
        else:
            side, dist = "bottom", cy - by1
        val, count = parse_value((c.get("value") or [None])[0])
        rows.append({"id": c["id"], "kind": c["kind"], "value": (c.get("value") or [None])[0],
                     "value_num": val, "count": count, "refdes": (c.get("refdes") or [None])[0],
                     "side": side, "dist_pt": dist, "axis": c["axis"], "center": c["center"],
                     "terminals": c["terminals"]})
    # column ranks per side: distances closer than 8 pt are one column
    for side in ("left", "right", "top", "bottom"):
        group = sorted((r for r in rows if r["side"] == side), key=lambda r: r["dist_pt"])
        rank, last = 0, None
        for r in group:
            if last is None or r["dist_pt"] - last > 8.0:
                rank += 1
            r["column"] = rank
            last = r["dist_pt"]
    return rows


# --- (3) mapping the figure's parts onto the fixture's, by connectivity -----------------

def fixture_view(spec: dict, table: list[dict], ic_ref: str,
                 ep_number: dict[str, str] | None = None) -> tuple[dict, dict]:
    """``(parts, nets)``: each 2-pin part's terminal nets, and each net's set of
    IC pin NAMES (via the pin table), the vocabulary the figure speaks."""
    ep_number = ep_number or {}
    num2name = {}
    for r in table:
        for n in r["numbers"]:
            num2name[ep_number.get(n, n)] = norm(r["name"])
    nets, parts = {}, {}
    for net in spec["nets"]:
        names = set()
        for ref, pin in net["nodes"]:
            if ref == ic_ref:
                names.add(num2name.get(str(pin), f"?{pin}"))
            else:
                parts.setdefault(ref, {})[str(pin)] = net["name"]
        nets[net["name"]] = names
    values = {p["ref"]: p.get("value") for p in spec["parts"]}
    out = {}
    for ref, pins in parts.items():
        if set(pins) != {"1", "2"}:
            continue
        v, _ = parse_value(values.get(ref))
        out[ref] = {"kind": kind_of(ref), "value": values.get(ref), "value_num": v,
                    "nets": [pins["1"], pins["2"]]}
    return out, nets


def map_parts(template: list[dict], trace: dict, fx_parts: dict, fx_nets: dict) -> dict:
    """Greedy structural match. A fixture net corresponds to a figure net when
    they share an IC pin name (GND to GND); a net no IC pin touches (VOUT) is
    learnt through a part already matched across it. Values break ties and
    gate a match: a pair more than 10x apart is not taken while a part
    could still match a closer one."""
    fig_net_pins = {k: {norm(n) for n in v["pins"]} for k, v in trace["nets"].items()}
    corr: dict[str, str] = {}                      # fixture net -> figure net
    for fn, names in fx_nets.items():
        if fn.upper() == "GND":
            corr[fn] = "GND"
            continue
        hits = [g for g, gp in fig_net_pins.items() if names & gp]
        if len(hits) == 1:
            corr[fn] = hits[0]
    tmpl = {t["id"]: t for t in template}
    capacity = {t["id"]: t["count"] for t in template}
    fig_terms = {t["id"]: [x["net"] for x in t["terminals"]] for t in template}
    assigned: dict[str, tuple[str, bool]] = {}     # fixture ref -> (figure id, flipped)
    gate = math.log(10.0)

    def cost(ref, fid):
        a, b = fx_parts[ref]["value_num"], tmpl[fid]["value_num"]
        if a is None or b is None:
            return 1.0
        return abs(math.log(a / b))

    while True:
        best = None
        for ref, fp in fx_parts.items():
            if ref in assigned:
                continue
            for fid, fnets in fig_terms.items():
                if capacity[fid] <= 0 or tmpl[fid]["kind"] != fp["kind"]:
                    continue
                for flipped in (False, True):
                    a, b = fp["nets"] if not flipped else fp["nets"][::-1]
                    known = 0
                    ok = True
                    for fxn, fgn in ((a, fnets[0]), (b, fnets[1])):
                        if fxn in corr:
                            if corr[fxn] != fgn:
                                ok = False
                            else:
                                known += 1
                    if not ok or known == 0:
                        continue
                    c = cost(ref, fid)
                    if known == 2 and c > gate:
                        continue
                    key = (known, -c)
                    if best is None or key > best[0]:
                        best = (key, ref, fid, flipped)
        if best is None:
            break
        _, ref, fid, flipped = best
        assigned[ref] = (fid, flipped)
        capacity[fid] -= 1
        a, b = fx_parts[ref]["nets"] if not flipped else fx_parts[ref]["nets"][::-1]
        corr.setdefault(a, fig_terms[fid][0])
        corr.setdefault(b, fig_terms[fid][1])
    unmatched_fixture = sorted(r for r in fx_parts if r not in assigned)
    used = {fid for fid, _ in assigned.values()}
    unmatched_figure = [{"id": t["id"], "kind": t["kind"], "value": t["value"],
                         "refdes": t["refdes"], "nets": fig_terms[t["id"]]}
                        for t in template if t["id"] not in used]
    return {"assigned": {r: {"figure": f, "flipped": fl, "figure_value": tmpl[f]["value"],
                             "figure_refdes": tmpl[f]["refdes"],
                             "fixture_value": fx_parts[r]["value"]}
                         for r, (f, fl) in sorted(assigned.items())},
            "net_correspondence": corr, "unmatched_fixture": unmatched_fixture,
            "unmatched_figure": unmatched_figure}


# --- (4) realising the template on a symbol's actual pin positions ----------------------

def _rot_pins(rot: int) -> tuple[tuple[float, float], tuple[float, float]]:
    """Screen offsets of pin 1 and pin 2 of Device:C/R/L (lib pins at y=+3.81
    / -3.81) placed at rotation ``rot``."""
    from silkroute.schematic.authoring.sch.geometry import rotate_2d

    p1 = rotate_2d(0.0, -3.81, rot)
    p2 = rotate_2d(0.0, 3.81, rot)
    return p1, p2


def realise(template: list[dict], mapping: dict, trace: dict, fx_parts: dict,
            ic_pin_tips: dict[str, tuple[float, float]], ic_bbox: tuple[float, float, float, float],
            scale: float, ic_tip_nets: dict[str, str] | None = None,
            rail_rows: bool = False,
            ) -> tuple[dict[str, dict], list[str]]:
    """``{ref: {"sch_at_mm", "sch_rotation_deg"}}`` for every fixture 2-pin part.

    ``ic_pin_tips`` maps a figure pin NAME to its tip on the sheet (any symbol:
    the datasheet-shaped one, the stock one, a connector strip). ``ic_bbox`` is
    the symbol's extent on the sheet, pins included.

    A part keeps the SIDE and COLUMN the figure gives it (flow: input left,
    output right), whatever side its pin is on in the symbol. Its ROW comes
    from the nearest already-placed thing on the same net -- the IC pin it
    hangs from, or a part placed before it -- on that source's row. Its
    distance out from the IC is the figure's, times ``scale`` (mm/pt, the
    symbol's own). A vertical part hangs from its upper terminal, as the
    figure draws a shunt cap under its rail.

    ``rail_rows`` (#442): when both terminals of a part have a placed source,
    the row comes from the terminal on the net with MORE members (the rail the
    figure draws), so that terminal lands on the rail's row and the smaller net
    takes the jog. Off, the upper terminal wins, as in #437. (Limiting it to
    vertical parts was measured and is worse on three of the four drawings;
    ``experiments/template_rails_442/NOTES.md``.)
    """
    notes: list[str] = []
    by_fig: dict[str, list[str]] = {}
    for ref, a in mapping["assigned"].items():
        by_fig.setdefault(a["figure"], []).append(ref)
    fig_pin_pos = {}
    for p in trace["pins"]:
        if p.get("name") and p.get("net") and norm(p["name"]) in ic_pin_tips:
            fig_pin_pos.setdefault(p["net"], []).append(
                (p["pos"], ic_pin_tips[norm(p["name"])]))
    # sources per figure net: [(figure pos, sheet pos)]
    sources: dict[str, list] = {k: list(v) for k, v in fig_pin_pos.items()}
    x_lo, y_lo, x_hi, _y_hi = ic_bbox
    out: dict[str, dict] = {}
    boxes: list[tuple[float, float, float, float]] = [ic_bbox]
    # every pin tip on the sheet so far, and its fixture net
    tips: dict[tuple[float, float], str] = {
        (round(xy[0], 2), round(xy[1], 2)): (ic_tip_nets or {}).get(name, f"?{name}")
        for name, xy in ic_pin_tips.items()}

    v_tips: dict[tuple[float, float], str] = {}      # of the vertical parts placed

    def overlaps(b):
        return any(not (b[2] <= o[0] or b[0] >= o[2] or b[3] <= o[1] or b[1] >= o[3])
                   for o in boxes)

    # order: parts touching an IC-pin net first, nearest the body first
    def first_key(t):
        has = any(x["net"] in fig_pin_pos and x["net"] != "GND" for x in t["terminals"])
        return (0 if has else 1, t["column"], t["dist_pt"])

    for t in sorted(template, key=first_key):
        refs = by_fig.get(t["id"], [])
        for k, ref in enumerate(refs):
            term = t["terminals"]
            if t["axis"] == "v":
                upper = min(range(2), key=lambda i: term[i]["pos"][1])
            else:
                upper = min(range(2), key=lambda i: term[i]["pos"][0])
            # the terminal that fixes the row: not GND if the other is not GND
            order = [upper, 1 - upper]
            if rail_rows:
                size = _figure_net_sizes(template, trace)
                order.sort(key=lambda i: -size.get(term[i]["net"], 0))
            anchor_i = next((i for i in order if term[i]["net"] != "GND"
                             and sources.get(term[i]["net"])), None)
            if anchor_i is None:
                notes.append(f"{ref}: no placed source on either net; row from the body")
                anchor_i, _src_fig, src_sheet = upper, (t["center"][0], trace["body"][1]), (
                    0.0, y_lo)
            else:
                tp = term[anchor_i]["pos"]
                # a source on the same figure row (the wire runs straight to it)
                # wins; then the nearest
                _src_fig, src_sheet = min(sources[term[anchor_i]["net"]],
                                         key=lambda s: (abs(s[0][1] - tp[1]) > 3.0,
                                                        math.hypot(s[0][0] - tp[0],
                                                                   s[0][1] - tp[1])))
            # the row IS the anchor's row: in both figures every part hangs from
            # (or sits in) a straight wire off its source, and a KiCad passive is
            # longer than the figure's glyph, so the figure's small offsets
            # (plate below the rail) would only add jogs
            row_y = src_sheet[1]
            # outward distance: the figure's, scaled, at least one column; a "4x"
            # part's copies step outward one column each
            out_mm = max(COL_PITCH / 2, t["dist_pt"] * scale) + COL_PITCH * k
            if t["side"] == "left":
                cx = x_lo - out_mm
            elif t["side"] == "right":
                cx = x_hi + out_mm
            elif t["side"] == "top":
                cx = src_sheet[0]
            else:
                cx = src_sheet[0]
            # orientation: which fixture pin faces the anchor terminal's net
            fl = mapping["assigned"][ref]["flipped"]
            fx_nets = fx_parts[ref]["nets"] if not fl else fx_parts[ref]["nets"][::-1]
            # fx_nets[i] corresponds to figure terminal i; fixture pin 1 is nets[0]
            pin1_term = 0 if not fl else 1
            if t["axis"] == "v":
                rot = 0 if pin1_term == upper else 180
                p1, p2 = _rot_pins(rot)
                top_off = min(p1[1], p2[1])
                if anchor_i == upper:
                    cy = row_y - top_off
                else:
                    cy = row_y + top_off
            else:
                rot = 90 if pin1_term == upper else 270
                p1, p2 = _rot_pins(rot)
                cy = row_y
            cx, cy = _snap(cx, HALF), _snap(cy, HALF)
            bx = _part_box(cx, cy, t["axis"])
            own = fx_parts[ref]["nets"]          # fixture pin 1, pin 2 nets
            p1o, p2o = _rot_pins(rot)

            def foreign_tip(cx: float, cy: float, own=own, p1o=p1o, p2o=p2o) -> bool:
                # a pin tip landing on another net's tip would short the two
                for (ox, oy), net in ((p1o, own[0]), (p2o, own[1])):
                    at = (round(cx + ox, 2), round(cy + oy, 2))
                    if at in tips and tips[at] != net:
                        return True
                return False

            def stacked(cx: float, cy: float, own=own, p1o=p1o, p2o=p2o, t=t) -> bool:
                # a vertical part end to end with another net's part in one column:
                # nothing touches, but no wire can reach either facing pin (LT8640
                # C4 over C8, which shut out the VOUT and BIAS rails)
                return rail_rows and t["axis"] == "v" and any(
                    abs(x - round(cx + ox, 2)) < HALF and abs(y - round(cy + oy, 2)) <= 2 * GRID
                    and other != net
                    for (ox, oy), net in ((p1o, own[0]), (p2o, own[1]))
                    for (x, y), other in v_tips.items())
            tries = 0
            while (overlaps(bx) or foreign_tip(cx, cy) or stacked(cx, cy)) and tries < 8:
                step = COL_PITCH if t["side"] in ("left", "right") else 0
                sgn = -1 if t["side"] == "left" else 1
                if step:
                    cx += sgn * step
                else:
                    cy += GRID * (1 if t["side"] == "bottom" else -1)
                bx = _part_box(cx, cy, t["axis"])
                tries += 1
            if tries:
                notes.append(f"{ref}: moved {tries} step(s) outward to clear a body")
            boxes.append(bx)
            for (ox, oy), net in ((p1o, own[0]), (p2o, own[1])):
                tips[(round(cx + ox, 2), round(cy + oy, 2))] = net
                if t["axis"] == "v":
                    v_tips[(round(cx + ox, 2), round(cy + oy, 2))] = net
            out[ref] = {"sch_at_mm": [round(cx, 2), round(cy, 2)], "sch_rotation_deg": rot}
            # this part's terminals become sources for parts further out
            pa, pb = _rot_pins(rot)
            pins_sheet = {0: (cx + pa[0], cy + pa[1]), 1: (cx + pb[0], cy + pb[1])}
            for i in range(2):
                fxpin = 0 if (i == pin1_term) else 1   # fixture pin index of figure term i
                sheet_pos = pins_sheet[fxpin]
                net = term[i]["net"]
                if net and net != "GND":
                    sources.setdefault(net, []).append((term[i]["pos"], sheet_pos))
            del fx_nets
    return out, notes


def _figure_net_sizes(template: list[dict], trace: dict) -> dict[str, int]:
    """Members per figure net: part terminals plus IC pins."""
    size: dict[str, int] = {}
    for t in template:
        for term in t["terminals"]:
            if term.get("net"):
                size[term["net"]] = size.get(term["net"], 0) + 1
    for p in trace["pins"]:
        if p.get("net"):
            size[p["net"]] = size.get(p["net"], 0) + 1
    return size


def _part_box(cx: float, cy: float, axis: str) -> tuple[float, float, float, float]:
    """A passive's keep-out: its body and pins, a hair short of the pin tips so
    two parts may meet end to end (a divider: R1's lower pin IS R2's upper)."""
    along, across = 3.7, 2.54
    if axis == "v":
        return (cx - across, cy - along, cx + across, cy + along)
    return (cx - along, cy - across, cx + along, cy + across)


def rule_place(ref: str, fx_part: dict, fx_nets_pins: dict, ic_pin_tips: dict,
               ic_bbox, taken: list) -> dict:
    """A fixture part the figure does not draw: beside the IC pin it connects
    to, one column out on that pin's side, hanging below its row."""
    anchor = None
    for net in fx_part["nets"]:
        for name in sorted(fx_nets_pins.get(net, ())):
            if name in ic_pin_tips and "GND" not in name:
                anchor = ic_pin_tips[name]
                break
        if anchor:
            break
    x_lo, _y_lo, x_hi, y_hi = ic_bbox
    if anchor is None:
        anchor = (x_hi, y_hi)
    side_right = anchor[0] >= (x_lo + x_hi) / 2
    cx = (x_hi + COL_PITCH) if side_right else (x_lo - COL_PITCH)
    cy = anchor[1] + 3.81
    for _ in range(12):
        b = (cx - 2.54, cy - 4.5, cx + 2.54, cy + 4.5)
        if not any(not (b[2] <= o[0] or b[0] >= o[2] or b[3] <= o[1] or b[1] >= o[3])
                   for o in taken):
            break
        cx += COL_PITCH if side_right else -COL_PITCH
    taken.append((cx - 2.54, cy - 4.5, cx + 2.54, cy + 4.5))
    return {"sch_at_mm": [_snap(cx, HALF), _snap(cy, HALF)], "sch_rotation_deg": 0}
