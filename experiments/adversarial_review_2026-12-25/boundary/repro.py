"""Boundary findings B-01 .. B-12, one block each.
usage: repro.py REPO OUT [CASE ...]     (run with REPO/kicad_mcp/.venv/bin/python; OUT is a scratch folder)"""
import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO, OUT = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
sys.path.insert(0, str(REPO / "kicad_mcp"))
import kicad_mcp  # noqa: E402,F401
from silkrein.server import server  # noqa: E402,F401
from silkrein.server.mcp_app import mcp  # noqa: E402

FX = REPO / "evals/fixtures/planted_defects"
CASES = {}


def case(f):
    CASES[f.__name__] = f
    return f


def call(tool, **args):
    try:
        r = asyncio.run(mcp.call_tool(tool, args))
    except Exception as e:  # noqa: BLE001 - a refusal is a result here
        return {"_raised": type(e).__name__, "text": str(e)[:300]}
    t = "".join(getattr(x, "text", "") for x in (r[0] if isinstance(r, tuple) else r))
    try:
        return json.loads(t)
    except ValueError:
        return {"_text": t[:300]}


def proj(src):
    d = OUT / src
    shutil.rmtree(d, ignore_errors=True)
    shutil.copytree(FX / src / "project", d)
    return d, next(d.glob("*.kicad_pcb")), next(d.glob("*.kicad_sch"))


def short(r, *keys):
    return {k: (len(v) if isinstance(v, list) else v) for k in ("ok", "error_type", "error", "reason", *keys)
            if k in r and (v := r[k]) is not None}


@case
def b01_argv():
    exe = REPO / "kicad_mcp/.venv/bin/silkrein"
    for a in (["--help"], ["--version"], ["verify", "no_such.kicad_pcb"]):
        p = subprocess.run([exe, *a], stdin=subprocess.DEVNULL, capture_output=True, text=True)
        print("silkrein", *a, "-> exit", p.returncode, "| stdout", repr(p.stdout[:80]))


@case
def b02_wrong_kind():
    _, pcb, sch = proj("ne555_pwm_tht")
    _, _, other = proj("buck_5v_2a")
    f = str(sch)
    print("validate_against_fab", short(call("validate_against_fab", routed_pcb=f, fab_profile="jlcpcb_2layer"), "violations"))
    print("diff_boards, two different schematics", short(call("diff_boards", pcb_a=f, pcb_b=str(other)), "identical", "summary"))
    print("dft_coverage", short(call("dft_coverage", pcb=f, must_cover_nets=["VOUT"]), "uncovered"))
    print("audit_assembly_marks", short(call("audit_assembly_marks", pcb=f), "checked"))
    print("analyze_impedance_tool", short(call("analyze_impedance_tool", pcb_path=f), "has_stackup"))
    print("score_schematic of a .kicad_pcb", short(call("score_schematic", sch_path=str(pcb)), "lex", "score"))
    print("check_placement (refuses, as it should)", short(call("check_placement", pcb_path=f)))


@case
def b03_damaged():
    d, pcb, _ = proj("ne555_pwm_tht")
    text = pcb.read_text()
    for n, t in (("empty", ""), ("garbage", "not a kicad file\n"), ("cut", text[: len(text) // 2])):
        p = d / f"{n}.kicad_pcb"
        p.write_text(t)
        print(n, short(call("component_heights", pcb=str(p))))


@case
def b04_ok():
    d, pcb, _ = proj("connector_constrained")
    r = call("verify", project_path=str(next(d.glob("*.kicad_pro"))))
    print("verify: top-level ok", r.get("ok", "ABSENT"), "| verdict", r.get("verdict", "ABSENT"), "| erc.ok", r["erc"].get("ok"),
          "| drc.ok", r["drc"].get("ok"))


@case
def b07_live_only():
    print("describe_net", short(call("describe_net", net_name="GND")))
    print("board_summary", short(call("board_summary")))


@case
def b08_writes():
    d, _, _ = proj("mcu_blink_swd")
    before = {p.name for p in d.iterdir()}
    call("design_review", project_path=str(d))
    print("files design_review added to the project folder:", sorted({p.name for p in d.iterdir()} - before))


PAIRS = """USB_DP USB_DN|USB_D+ USB_D-|USB_DP USB_DM|DP DN|D+ D-|ETH_TXP ETH_TXN|TX0+ TX0-|CANH CANL|CAN_H CAN_L|LVDS_CLKP LVDS_CLKN
CLK_P CLK_N|RS485_A RS485_B|PCIE_TX_DP PCIE_TX_DN|CLK_POS CLK_NEG|USB_DP_CONN USB_DN_CONN|/USB_DP /USB_DN|HDMI_D0+ HDMI_D0-
MIPI_D0_P MIPI_D0_N|USB_P USB_N|LVDS_P LVDS_N""".replace("\n", "|").split("|")


@case
def b09_pairs():
    from silkrein.core.analysis.length_match import find_diff_pairs
    missed = [p for p in PAIRS if not find_diff_pairs(p.split())]
    print(len(missed), "of", len(PAIRS), "spellings not paired:", "; ".join(missed))
    _, pcb, _ = proj("connector_constrained")       # its own nets are USB_DP / USB_DN
    print("analyze_length_match_tool:", call("analyze_length_match_tool", pcb_path=str(pcb))["not_checked"])


@case
def b10_rename():
    _, _, sch = proj("ne555_pwm_tht")
    r = call("rename_net", sch_path=str(sch), old="TIMING", new="RC_TIMING")
    print("labels in the file:", sch.read_text().count('label "TIMING"'), "| renamed:", [i["kind"] for i in r["renamed_items"]], "|", r.get("error"))


@case
def b11_mid():
    d, _, _ = proj("ne555_pwm_tht")
    call("export_fab_package", project=str(d), out_dir=str(OUT / "fab"), pos_variants=["jlcpcb"], include_3d=False)
    rows = (OUT / "fab/pick_and_place.jlcpcb.csv").read_text().splitlines()
    print(rows[0], "|", next(x for x in rows if x.startswith("C1,")), "| C1 has 5 mm pitch: its middle is 2.5 mm further")


@case
def b12_folder():
    d, _, _ = proj("ne555_pwm_tht")
    for t in ("design_review", "verify", "describe_schematic"):
        print(t, short(call(t, project_path=str(d))))


OUT.mkdir(parents=True, exist_ok=True)
for name in sys.argv[3:] or CASES:
    print("===", name, flush=True)
    CASES[name]()
