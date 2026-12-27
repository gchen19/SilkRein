"""Reproduce the false passes of the electrical / physical analysis tools.

usage: repro.py REPO_ROOT OUT_DIR [finding-id ...]
Needs kicad-cli and ngspice on PATH; run with the repo's kicad_mcp venv python.
Every board is synthetic (mkboard.py) or a copy of the buck_5v_2a eval fixture.
Prints one block per finding: the ground truth, then what the tool said.
"""
import asyncio, json, math, os, re, shutil, sys, warnings
warnings.filterwarnings("ignore")
REPO, OUT = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
ONLY = set(sys.argv[3:])
sys.path.insert(0, os.path.join(REPO, "kicad_mcp"))
import kicad_mcp  # noqa: E402,F401
from silkrein.server import server  # noqa: E402,F401
from silkrein.server.mcp_app import mcp  # noqa: E402
from mkboard import U, board, fp, seg, zone  # noqa: E402

os.makedirs(OUT, exist_ok=True)
B = lambda n: os.path.join(OUT, n + ".kicad_pcb")
FULL = [(1, 1), (59, 1), (59, 39), (1, 39)]
RHO, T = 1.724e-8, 35e-6
CASES = {}


def case(name):
    return lambda f: CASES.setdefault(name, f)


def call(tool, **args):
    """The tool through the MCP boundary, as an agent sees it."""
    async def go():
        got = await mcp.call_tool(tool, args)
        blocks = got[0] if isinstance(got, tuple) else got
        return "".join(getattr(b, "text", "") for b in blocks)
    try:
        return json.loads(asyncio.run(go()))
    except Exception as exc:
        text = str(exc)
        try:
            return json.loads(text[text.index("{"):])
        except ValueError:
            return {"ok": False, "error": type(exc).__name__, "reason": text}


def ends(net, i, size=1.0, y=20):
    return [fp(f"J{i}", 5, y, [("1", 0, 0, size, size, i, net)]),
            fp(f"U{i}", 55, y, [("1", 0, 0, size, size, i, net)])]


def load(amps, **kw):
    return {"net": "+5V", "source": {"ref": "J1", "pad": "1"},
            "sinks": [{"ref": "U1", "pad": "1", "current_a": amps}], "rail_voltage_v": 5.0, **kw}


def buck(name="buck"):
    dst = os.path.join(OUT, name)
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(os.path.join(REPO, "evals/fixtures/planted_defects/buck_5v_2a/project"), dst)
    return dst


def neck_board():
    board(B("neck"), ["+5V", "GND"], ends("+5V", 1, 3) + [
        seg(5, 20, 28, 20, 3, 1), seg(28, 20, 32, 20, 0.15, 1), seg(32, 20, 55, 20, 3, 1)])
    return B("neck")


@case("self_source")
def _():
    d = buck(); pcb = os.path.join(d, "buck_5v.kicad_pcb")
    s = open(pcb).read()          # every VOUT track 0.8 -> 0.2 mm; stays DRC-clean
    s = re.sub(r"\t\(segment.*?\n\t\)", lambda m: m.group(0).replace("(width 0.8)", "(width 0.2)")
               if '"VOUT"' in m.group(0) else m.group(0), s, flags=re.S)
    open(pcb, "w").write(s)
    sink = [{"ref": "J2", "pad": "1", "current_a": 2}]
    true = call("analyze_pdn_tool", pcb_path=pcb, load={"net": "VOUT", "source": {"ref": "L1", "pad": "2"},
                "sinks": sink, "rail_voltage_v": 5})
    got = call("analyze_all_power_rails_tool", pcb_path=pcb, currents={"VOUT": sink}, rail_voltages={"VOUT": 5})
    print("source given as L1.2:", true["worst"])
    print("source auto-resolved:", got["rails"][0]["source"], got["worst"], got["all_within_budget"],
          got["rails"][0]["warnings"])
    rev = call("design_review", project_path=d, inputs={"pdn_drop": {"currents": {
        "VIN": [{"ref": "U1", "pad": "2", "current_a": 1}], "VOUT": sink}, "rail_voltages": {"VIN": 12, "VOUT": 5}}})
    print("design_review pdn_drop:", rev["checks"]["pdn_drop"]["status"], "rails", rev["checks"]["pdn_drop"]["rails"])
    amp = call("check_ampacity_tool", pcb_path=pcb, net_currents={"VOUT": 2})
    print("ampacity of the same board:", amp["worst"], "| row in design_review checks:",
          "ampacity" in rev["checks"], "| in other_checks:", "ampacity" in rev["other_checks"])


@case("current_sign")
def _():
    d = buck(); pcb = os.path.join(d, "buck_5v.kicad_pcb")
    for amps in (20, -20):
        cur = {"VIN": [{"ref": "U1", "pad": "2", "current_a": amps}]}
        r = call("analyze_all_power_rails_tool", pcb_path=pcb, currents=cur, rail_voltages={"VIN": 1.0})
        print(f"rails VIN {amps:+} A:", r["worst"], r["all_within_budget"])
        rev = call("design_review", project_path=d, inputs={"pdn_drop": {"currents": {
            **cur, "VOUT": [{"ref": "J2", "pad": "1", "current_a": 2}]}, "rail_voltages": {"VIN": 1.0, "VOUT": 5.0}}})
        print("   design_review pdn_drop:", rev["checks"]["pdn_drop"]["status"])
    neck = neck_board()
    for lab, sinks in (("no sinks", []), ("0 A", load(0)["sinks"])):
        r = call("analyze_pdn_tool", pcb_path=neck, load={**load(0), "sinks": sinks})
        print("analyze_pdn,", lab, "->", r["all_within_budget"], r["warnings"])
    r = call("check_ampacity_tool", pcb_path=neck, loads={"+5V": {k: load(float("nan"))[k] for k in ("source", "sinks")}})
    print("ampacity loads NaN A ->", r["all_within_budget"], r["worst"])


@case("copper_units")
def _():
    neck = neck_board()
    print("truth: 0.15 mm x 35 um at 3 A, IPC-2221 outer: +381 C")
    for t in (None, 0.035, 35, 0, -35e-6):
        kw = {} if t is None else {"copper_thickness_m": t}
        r = call("check_ampacity_tool", pcb_path=neck, net_currents={"+5V": 3}, **kw)
        print("  copper_thickness_m =", t, "->", r["all_within_budget"], r["worst"]["temp_rise_c"], "C", r["warnings"][1:])
    r = call("analyze_pdn_tool", pcb_path=neck, load=load(3), copper_thickness_m=0.035)
    print("  analyze_pdn at 0.035:", r["worst"], r["all_within_budget"], "(truth 61.9 mV)")


@case("thermal_keys")
def _():
    d = buck(); pcb = os.path.join(d, "buck_5v.kicad_pcb")
    for ent in ({"power_w": 9, "theta_jc_k_w": 10}, {"power_mw": 9000, "theta_jc_k_w": 10},
                {"power_w": 2.3, "theta_jc_k_w": 10}, {"power_w": 2.3, "theta_jc": 10},
                {"power_w": 2.3}, {"power_w": 3, "theta_jc_k_w": -30}):
        r = call("analyze_thermal_tool", pcb_path=pcb, dissipation={"U1": ent}, max_junction_c=125)
        rev = call("design_review", project_path=d, inputs={"thermal": {"dissipation": {"U1": ent}, "max_junction_c": 125}})
        print(ent, "->", r["parts"][0]["t_junction_c"], "C", r["all_within_budget"], r["warnings"],
              "| review:", rev["checks"]["thermal"]["status"])


@case("impedance")
def _():
    j = ends("SIG", 1, 0.3); gnd = [zone(2, "GND", "B.Cu", FULL)]
    def z(name, segs, extra, **kw):
        board(B(name), ["SIG", "GND"], j + segs + extra, refill=True)
        r = call("analyze_impedance_tool", pcb_path=B(name), targets={"SIG": 50}, **kw); n = r["nets"][0]
        print(f"{name:12} {kw} ->", n["width_mm"], "mm", n["z0_ohm"], "ohm", "pass" if r["all_within_tolerance"] else "fail",
              "not_checked", r["not_checked"], "warnings", r["warnings"], "source", r["stackup_source"])
        return r
    good = [seg(5, 20, 55, 20, .375, 1)]
    z("z_ok", good, gnd)
    z("z_neck", [seg(5, 20, 31, 20, .375, 1), seg(31, 20, 55, 20, .1, 1)], gnd)   # 24 of 50 mm at 0.1 mm
    z("z_neck_only", [seg(5, 20, 55, 20, .1, 1)], gnd)
    z("z_noplane", good, [])
    z("z_ok", good, gnd, dielectric_height_mm=1.5, dielectric_eps_r=4.4)
    rev = call("design_review", project_path=B("z_noplane"), impedance_targets={"SIG": 50})
    print("design_review impedance row, no plane on the board:", rev["checks"]["impedance"]["status"])


@case("plane_step")
def _():
    sig = ends("SIG", 1) + [seg(5, 20, 55, 20, .36, 1)]
    for w, x in ((0.3, 30.1), (0.45, 30.02)):
        n = f"split_{w}"
        board(B(n), ["SIG", "GND"], sig + [zone(2, "GND", "B.Cu", [(1, 1), (x, 1), (x, 39), (1, 39)]),
              zone(2, "GND", "B.Cu", [(x + w, 1), (59, 1), (59, 39), (x + w, 39)])], refill=True)
        for step in (None, 0.05):
            kw = {} if step is None else {"sample_step_mm": step}
            r = call("analyze_reference_plane_continuity_tool", pcb_path=B(n), signal_nets=["SIG"], **kw)
            print(f"plane cut in two by a {w} mm gap, step {step or 'default 0.5'}:", r["all_continuous"], r["nets"][0]["coverage"], r["warnings"])
        rf = call("check_rf_structure_layout_tool", pcb_path=B(n), f_max_hz=2.4e9, nets=["SIG"])
        print("   rf rule reference_plane_continuity:", rf["rules"]["reference_plane_continuity"]["status"])
    r = call("analyze_reference_plane_continuity_tool", pcb_path=B("split_0.3"), signal_nets=["SIG"], sample_step_mm=1e6)
    print("step 1e6:", r["all_continuous"], "samples", r["nets"][0]["sampled"])
    arc = (f'(arc (start 20 20) (mid 30 30) (end 40 20) (width 0.36) (layer "F.Cu") (net 1) (uuid "{U()}"))')
    board(B("arc_plane"), ["SIG", "GND"], ends("SIG", 1) + [seg(5, 20, 20, 20, .36, 1), arc, seg(40, 20, 55, 20, .36, 1),
          zone(2, "GND", "B.Cu", [(1, 1), (59, 1), (59, 24), (1, 24)])], refill=True)
    r = call("analyze_reference_plane_continuity_tool", pcb_path=B("arc_plane"), signal_nets=["SIG"])
    print("arc bulging 6 mm past the plane edge:", r["all_continuous"], r["nets"][0]["coverage"], r["warnings"])


@case("plane_split")
def _():
    sig = ends("SIG", 1) + [seg(5, 20, 55, 20, .36, 1)]
    N = ["SIG", "GND", "VCC"]
    left = [(1, 1), (29, 1), (29, 39), (1, 39)]
    shapes = {"2 mm gap between two GND pours": [zone(2, "GND", "B.Cu", left), zone(2, "GND", "B.Cu", [(31, 1), (59, 1), (59, 39), (31, 39)])],
              "half the plane is VCC": [zone(2, "GND", "B.Cu", left), zone(3, "VCC", "B.Cu", [(29.3, 1), (59, 1), (59, 39), (29.3, 39)])],
              "VCC pour carved into GND": [zone(2, "GND", "B.Cu", FULL), zone(3, "VCC", "B.Cu", [(25, 5), (35, 5), (35, 35), (25, 35)], prio=1)],
              "VCC track cut through GND (control)": [zone(2, "GND", "B.Cu", FULL), seg(30, 3, 30, 37, .3, 3, "B.Cu")]}
    for lab, z in shapes.items():
        board(B("ps"), N, sig + z, refill=True)
        x = call("analyze_reference_plane_crossings_tool", pcb_path=B("ps"))
        c = call("analyze_reference_plane_continuity_tool", pcb_path=B("ps"), signal_nets=["SIG"])
        r = call("design_review", project_path=B("ps"))
        print(f"{lab}: no_crossings {x['no_crossings']} warnings {x['warnings']} | continuity {c['all_continuous']} {c['nets'][0]['coverage']} | review row {r['checks']['reference_plane_crossings']['status']}")


@case("rail_voltage")
def _():
    pcb = os.path.join(buck(), "buck_5v.kicad_pcb"); cur = {"VIN": [{"ref": "U1", "pad": "2", "current_a": 5}]}
    for lab, kw in (("rail_voltages={'VIN': 1.0}", {"rail_voltages": {"VIN": 1.0}}), ("none given", {}), ("misspelt {'VINN': 1.0}", {"rail_voltages": {"VINN": 1.0}})):
        r = call("analyze_all_power_rails_tool", pcb_path=pcb, currents=cur, **kw)["rails"][0]
        print(lab, "-> graded at", r["rail_voltage_v"], "V budget", r["budget_drop_mv"], "mV drop", round(r["worst"]["voltage_drop_mv"], 1), "->", r["all_within_budget"], r["warnings"])


@case("step_zero")
def _():
    import time
    board(B("plane_ok"), ["SIG", "GND"], ends("SIG", 1) + [seg(5, 20, 55, 20, .36, 1), zone(2, "GND", "B.Cu", FULL)], refill=True)
    for step in (1e-4, 2e-5):
        t = time.time(); r = call("analyze_reference_plane_continuity_tool", pcb_path=B("plane_ok"), signal_nets=["SIG"], sample_step_mm=step)
        print("step", step, r["nets"][0]["sampled"], "samples", round(time.time() - t, 1), "s; step 0 (or negative) becomes 1e-6: 50 million samples, not run")


@case("ac_pdn")
def _():
    pcb = os.path.join(buck(), "buck_5v.kicad_pcb")
    for kw in ({}, {"i_transient_a": 0}, {"i_transient_a": -1}, {"v_ripple_v": 50}, {"f_start_hz": 1, "f_stop_hz": 10}, {"cap_models": {"C99": {"esr": 10}}}):
        r = call("analyze_ac_pdn_tool", pcb_path=pcb, **{"rail": "VOUT", "v_ripple_v": .05, "i_transient_a": 1, **kw})
        print(kw, "->", r["within_target"], "margin", r["margin"], "z_target", r["z_target_ohm"], [w[:40] for w in r["warnings"]])


@case("filter_gain")
def _():
    base = {"kind": "lowpass", "family": "butterworth", "cutoff_hz": 1000}
    for q in ({"topology": "sallen_key", "order": 2, "gain": 10}, {"topology": "mfb", "order": 2, "gain": 10},
              {"topology": "mfb", "order": 4, "gain": 10}, {"topology": "sallen_key", "order": 2, "gian": 10},
              {"topology": "passive_lc", "impedance_ohm": 50, "stopband_hz": 2000, "stopband_attn_db": 80, "order": 2}):
        f = call("synthesize_filter", request={**base, **q}); deck = os.path.join(OUT, "f.cir"); open(deck, "w").write(f["spice_deck"])
        s = call("spice_simulate", source=deck, analysis={"kind": "ac", "start_hz": 1, "stop_hz": 1e5}, probes=["OUT"], models=["opamp"] if "passive" not in q["topology"] else None)
        print(q, "-> meets_spec", f["meets_spec"], "| DC gain simulated", round(s["metrics"]["OUT"]["magnitude_db"]["first"], 2), "dB | warnings", [w[:50] for w in f.get("warnings", [])])


@case("isolation")
def _():
    def spec(**rating):
        return {"parts": [{"ref": "R1", "value": "10k", "footprint": "0603", "isolation_domain": "MAINS"},
                          {"ref": "R2", "value": "10k", "footprint": "0603", "isolation_domain": "SELV"},
                          {"ref": "U1", "value": "OPTO", "footprint": "SOIC-8", "isolation_rating": {
                              "type": "optocoupler", "insulation": "2xMOPP", "working_voltage_v": 250, "creepage_mm": 8.0,
                              "sides": [["1", "2"], ["3", "4"]], **rating}}],
                "nets": [{"name": "ML", "nodes": [["R1", "1"], ["U1", "1"]]}, {"name": "MN", "nodes": [["R1", "2"], ["U1", "2"]]},
                         {"name": "SO", "nodes": [["U1", "3"], ["R2", "1"]]}, {"name": "SG", "nodes": [["U1", "4"], ["R2", "2"]]}],
                "isolation": {"pairs": [{"domain_a": "MAINS", "domain_b": "SELV", "working_voltage_v": 250,
                                         "working_voltage_basis": "rms", "insulation": "2xMOPP"}]}}
    print("required:", re.findall(r"\(constraint (\w+) \(min ([\d.]+mm)", call("derive_isolation_rules_tool", spec=spec())["dru"]))
    for kw in ({"creepage_mm": 8.0}, {"creepage_mm": 1.0, "clearance_mm": 1.0}, {"working_voltage_basis": "peak"}):
        r = call("check_isolation_topology_tool", spec=spec(**kw))
        print(kw, "-> ok", r["ok"], [(v["type"], v["severity"]) for v in r["violations"]])


@case("bool_string")
def _():
    poly = [(2, 10), (28, 10), (28, 19.8), (32, 19.8), (32, 10), (58, 10), (58, 30), (32, 30), (32, 20.2), (28, 20.2), (28, 30), (2, 30)]
    board(B("npb"), ["+5V", "GND"], ends("+5V", 1, 3) + [zone(1, "+5V", "F.Cu", poly), seg(28.5, 20, 31.5, 20, .35, 1)], refill=True)
    r = call("check_ampacity_tool", pcb_path=B("npb"), loads={"+5V": {k: load(5)[k] for k in ("source", "sinks")}})
    print("nets[0].worst.within_budget =", json.dumps(r["nets"][0]["worst"]["within_budget"]), "at", r["nets"][0]["worst"]["temp_rise_c"], "C")


@case("pour_neck")
def _():
    poly = [(2, 10), (28, 10), (28, 19.8), (32, 19.8), (32, 10), (58, 10), (58, 30), (32, 30), (32, 20.1), (28, 20.1), (28, 30), (2, 30)]
    j = ends("+5V", 1, 3) + [zone(1, "+5V", "F.Cu", poly)]
    print("truth: 3 A through a 0.3 mm pour neck, IPC-2221 outer: +%.0f C" % ((3 / (0.048 * (0.3 / .0254 * 35 / 25.4) ** .725)) ** (1 / .44)))
    for lab, extra in (("pour only", []), ("pour + a 1 mm stub of 2 mm track", [seg(5, 20, 6, 20, 2, 1)])):
        board(B("pn"), ["+5V", "GND"], j + extra, refill=True)
        for kw in ({"net_currents": {"+5V": 3}}, {"loads": {"+5V": {k: load(3)[k] for k in ("source", "sinks")}}}):
            r = call("check_ampacity_tool", pcb_path=B("pn"), **kw)
            print(lab, list(kw)[0], "->", r["all_within_budget"], "not_checked", len(r["not_checked"]), "warnings", [w[:60] for w in r["warnings"]])


@case("return_drop")
def _():
    f = lambda ref, x: fp(ref, x, 20, [("1", 0, 0, 2, 2, 1, "+5V"), ("2", 0, 5, 2, 2, 2, "GND")])
    board(B("ret"), ["+5V", "GND"], [f("J1", 5), f("U1", 55), seg(5, 20, 55, 20, 2, 1), seg(5, 25, 55, 25, .15, 2)])
    r = call("analyze_pdn_tool", pcb_path=B("ret"), load=load(3))
    print("GND return 0.15 mm x 50 mm at 3 A drops %.0f mV of 5 V (budget 250 mV)" % (3 * RHO * .05 / (.15e-3 * T) * 1e3))
    print("analyze_pdn:", r["worst"], r["all_within_budget"], r["warnings"])


@case("spice_case")
def _():
    deck = os.path.join(OUT, "div.cir"); open(deck, "w").write("* d\nV1 IN 0 DC 5\nR1 IN OUT 10k\nR2 OUT 0 10k\n.end\n")
    d = buck()
    for p in ("OUT", "out"):
        rev = call("design_review", project_path=d, inputs={"spice": {"benches": [{"source": deck, "analysis": {"kind": "op"},
                   "limits": [{"probe": p, "at_most": 2.0}]}]}})["checks"]["spice"]
        print("limit on", p, "->", rev["status"], rev.get("reason"))
    r = call("spice_simulate", source=deck, analysis={"kind": "op"}, probes=["OUTT"])
    print("op, probe OUTT: ok", r["ok"], "warnings", r.get("warnings"), "data", r["data"])


for name, fn in CASES.items():
    if not ONLY or name in ONLY:
        print(f"\n=== {name}"); fn()
