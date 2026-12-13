"""SR-1798 — grade one arm's KiCad project the same way for every arm.

usage: evaluate.py <project_dir> <name> <spec.json>

Writes <project_dir>/_eval/{summary.json, erc.json, drc.json, parity.json, net.xml,
sch_p*.png, pcb.png, pcb_<layer>.png, pcb_stack.png, rulers/}. summary.json["layout"] is the
row of deterministic layout rulers (harness/layout_rulers.py, SR-2546) — descriptive, except the three
legality columns that join the fab veto from round 8 (harness/fab_veto.py, SR-2577;
summary.json["fab_veto"] says how this board reads under both rules). The judged PCB image is pcb_stack.png
(harness/pcb_stimulus.py): the front view, then every copper layer the board has. Every arm (hand, MCP one-shot, agent+MCP,
hybrid) goes through this file unchanged — the renderer and checks are part of the
instrument, not of any arm.
"""
import collections, json, math, os, re, subprocess, sys
import xml.etree.ElementTree as ET

d, name, specf = os.path.abspath(sys.argv[1]), sys.argv[2], sys.argv[3]
sch, pcb = f"{d}/{name}.kicad_sch", f"{d}/{name}.kicad_pcb"
ev = f"{d}/_eval"
os.makedirs(ev, exist_ok=True)
spec = json.load(open(specf))
out = {"arm_dir": d}

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pcb_stimulus  # noqa: E402  — pour opacity (SR-2146), panel stack (SR-2540 SR-2541), sides (SR-2544)
import layout_rulers  # noqa: E402  — SR-2546: the layout graders as descriptive columns
import fab_veto  # noqa: E402  — SR-2577: the fab-legal veto and the round it changed in


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=900)


# ---------------- schematic ----------------
if os.path.exists(sch):
    run(["kicad-cli", "sch", "erc", "--format", "json", "--severity-all", "-o", f"{ev}/erc.json", sch])
    e = json.load(open(f"{ev}/erc.json"))
    c = collections.Counter((v["severity"], v["type"]) for s in e["sheets"] for v in s["violations"])
    out["erc"] = {f"{k[0]}:{k[1]}": n for k, n in sorted(c.items())}
    out["erc_errors"] = sum(n for (sev, _), n in c.items() if sev == "error")
    out["sheets"] = len(e["sheets"])
    # netlist vs spec: pin-set partitions, names ignored
    run(["kicad-cli", "sch", "export", "netlist", "--format", "kicadxml", "-o", f"{ev}/net.xml", sch])
    t = ET.parse(f"{ev}/net.xml").getroot()
    got = {frozenset((x.get("ref"), x.get("pin")) for x in n.iter("node")) for n in t.iter("net")}
    got = {g for g in got if len(g) > 1}
    want = {frozenset(map(tuple, n["nodes"])) for n in spec["nets"] if len(n["nodes"]) > 1}
    comps = {c.get("ref"): c.findtext("footprint") for c in t.iter("comp")}
    out["netlist_exact"] = got == want
    out["netlist_missing"] = [sorted(x) for x in want - got][:10]
    out["netlist_extra"] = [sorted(x) for x in got - want][:10]
    out["footprint_mismatch"] = [p["ref"] for p in spec["parts"] if comps.get(p["ref"]) != p["footprint"]]
    out["refs"] = len(comps)
    from kicad_mcp import schematic_inspect as S
    from kicad_mcp.tools import authoring as A
    # Score EVERY sheet file and sum: a hierarchical root holds only sheet boxes,
    # so scoring the root alone reports a vacuous (0,0,0,0).
    lex, kinds, errs = [0, 0, 0, 0], collections.Counter(), []
    for f in sorted(x for x in os.listdir(d) if x.endswith(".kicad_sch")):
        try:
            r = S.score_schematic_report(os.path.join(d, f))
            lex = [a + b for a, b in zip(lex, r.get("lex") or [0, 0, 0, 0])]
            kinds.update(f"{t_}:{v['kind']}" for t_ in ("lethal", "hard") for v in r["violations"][t_])
        except Exception as ex:
            errs.append(f"{f}: {ex!r}"[:200])
    out["score_lex_nospec"], out["score_kinds"] = lex, dict(kinds)
    if errs:
        out["score_error"] = errs
    rs = A.render_schematic(sch, out_png=f"{ev}/sch_p1.png", crop=True, dpi=150)
    out["sch_pages"] = rs.get("pages")
    txt = "".join(open(p).read() for p in [sch] + [os.path.join(d, f) for f in os.listdir(d)
                  if f.endswith(".kicad_sch") and f != f"{name}.kicad_sch"])
    out["sch_stats"] = {k: len(re.findall(r"\(" + k + r"[\s)]", txt))
                        for k in ("wire", "label", "global_label", "hierarchical_label", "junction", "no_connect")}
    out["sch_stats"]["power_symbols"] = txt.count('(lib_id "power:')

# ---------------- pcb ----------------
if os.path.exists(pcb):
    run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all", "--refill-zones", "-o", f"{ev}/drc.json", pcb])
    e = json.load(open(f"{ev}/drc.json"))
    c = collections.Counter((v["severity"], v["type"]) for v in e["violations"])
    out["drc"] = {f"{k[0]}:{k[1]}": n for k, n in sorted(c.items())}
    out["drc_errors"] = sum(n for (sev, _), n in c.items() if sev == "error")
    out["unconnected"] = len(e.get("unconnected_items", []))
    if os.path.exists(sch):
        run(["kicad-cli", "pcb", "drc", "--schematic-parity", "--format", "json", "-o", f"{ev}/parity.json", pcb])
        p = json.load(open(f"{ev}/parity.json"))
        out["parity_items"] = len(p.get("schematic_parity", []))
        out["parity_kinds"] = dict(collections.Counter(v["type"] for v in p.get("schematic_parity", [])))
    t = open(pcb).read()
    xs, ys = [], []
    for m in re.finditer(r'\(gr_(?:rect|line)\s*\(start ([-\d.]+) ([-\d.]+)\)\s*\(end ([-\d.]+) ([-\d.]+)\)'
                         r'(?:(?!\(gr_).)*?\(layer "Edge.Cuts"\)', t, re.S):
        a, b, c2, d2 = map(float, m.groups()); xs += [a, c2]; ys += [b, d2]
    out["board_mm"] = [round(max(xs) - min(xs), 1), round(max(ys) - min(ys), 1)] if xs else None
    out["board_area_mm2"] = round(out["board_mm"][0] * out["board_mm"][1], 0) if xs else None
    segs = re.findall(r'\(segment\s*\(start ([-\d.]+) ([-\d.]+)\)\s*\(end ([-\d.]+) ([-\d.]+)\)', t)
    out["track_mm"] = round(sum(math.hypot(float(c2) - float(a), float(d2) - float(b)) for a, b, c2, d2 in segs), 1)
    out["segments"] = len(segs)
    out["vias"] = len(re.findall(r"^\s*\(via\b", t, re.M))
    out["zones"] = len(re.findall(r"^\s*\(zone\b", t, re.M))
    # SR-2146: pours at 35 % opacity. A solid pour is plotted over the tracks on the
    # other copper layers, so a fab-clean board routed under a B.Cu ground pour
    # showed a wall of fill and every round-5 judge called it "largely unrouted".
    # SR-2544: the front view leaves out back-side footprints (they are drawn on the
    # B.Cu panel); round 6 read 8 decaps under a QFN as parts piled on the MCU.
    # SR-2541: one panel per copper layer, inner layers included -> pcb_stack.png.
    stim = pcb_stimulus.render(pcb, ev)
    refuse = stim.pop("refuse")
    out.update(stim)
    # SR-2546: the deterministic layout rulers (check_placement, report_board_craft, the
    # recipe / route graders, plane continuity, fab, marks, DFT, ampacity) as descriptive
    # columns. Report only: no gate reads them. A ruler that fails records its error.
    try:
        out["layout"] = layout_rulers.measure(pcb, spec, workdir=f"{ev}/rulers")
        out["layout_columns"] = layout_rulers.flat(out["layout"])
    except Exception as ex:
        out["layout"] = {"error": repr(ex)[:300]}
    # SR-2577: from round fab_veto.EXTENDED_FROM_ROUND the veto also reads fab.violations,
    # placement.pad_conflicts and placement.courtyard_overlaps. The courtyard column compares
    # bounding boxes, so each overlap is classed against KiCad's exact courtyards_overlap test
    # and the veto counts the confirmed ones. Both readings are written; the analysis script
    # of a round picks its own by round number, never this file.
    try:
        out["fab_veto"] = {"courtyard_overlaps": fab_veto.record(pcb, spec, f"{ev}/veto")}
    except Exception as ex:
        out["fab_veto"] = {"error": repr(ex)[:300]}
    for label, rnd in (("rounds_1_7", fab_veto.EXTENDED_FROM_ROUND - 1), (f"from_round_{fab_veto.EXTENDED_FROM_ROUND}", fab_veto.EXTENDED_FROM_ROUND)):
        out["fab_veto"][label] = {"fab_legal": fab_veto.fab_legal(out, rnd), "failed": fab_veto.failed_checks(out, rnd)}
    # Controls: the judged image must show the routing (track_visibility.fraction,
    # SR-2146) and must not draw both sides' parts over each other (side_overlap, SR-2544).
    if refuse:
        sys.exit(f"evaluate.py: {refuse}")

json.dump(out, open(f"{ev}/summary.json", "w"), indent=1, default=str)
print(json.dumps({k: out.get(k) for k in ("netlist_exact", "erc_errors", "score_lex_nospec", "drc_errors",
                                           "unconnected", "parity_items", "board_mm", "vias", "track_mm",
                                           "pcb_side_overlap", "pcb_stimulus", "fab_veto")}, default=str))
