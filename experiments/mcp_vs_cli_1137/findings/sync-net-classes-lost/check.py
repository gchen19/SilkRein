"""KiCad itself says which net class a pad is in: a rule per class, in a copy of the project, marks every hole of the class.
Every net below ends on a through-hole pad of J1. The class a pad has after build_project must survive the sync,
and no rule of the .kicad_dru (length_match writes one per pair) may name a net that the board no longer has: not after
the sync, and not after the next build, which must still know the pair rules for its own (it keeps a changed one as the user's)."""
import json
import re
import shutil
from pathlib import Path

TITLE = "sync_board_to_schematic renames a board net and leaves its net class and pair rules behind"
HDR = "Connector_PinHeader_2.54mm:PinHeader_1x05_P2.54mm_Vertical"
SPEC = {"parts": [*({"ref": r, "value": r, "footprint": HDR, "symbol": "Connector_Generic:Conn_01x05", "sheet": "IO"} for r in ("J1", "J2")),
                  *({"ref": r, "value": "27R", "footprint": "Resistor_SMD:R_0603_1608Metric", "symbol": "Device:R", "sheet": "IO"} for r in ("R1", "R2"))],
        "nets": [{"name": "+5V", "nodes": [["J1", "1"], ["J2", "1"]]}, {"name": "USB_D-", "nodes": [["J1", "2"], ["R1", "1"]]},
                 {"name": "USB_D+", "nodes": [["J1", "3"], ["R2", "1"]]}, {"name": "HEATER", "current_a": 2.0, "nodes": [["J1", "4"], ["J2", "4"]]},
                 {"name": "MCU_DM", "nodes": [["R1", "2"], ["J2", "2"]]}, {"name": "MCU_DP", "nodes": [["R2", "2"], ["J2", "3"]]},
                 {"name": "GND", "nodes": [["J1", "5"], ["J2", "5"]]}],
        "sheets": [{"name": "IO", "title": "IO"}], "clusters": [{"name": "io", "title": "IO", "parts": ["J1", "J2", "R1", "R2"]}],
        "board": {"size_mm": [50, 30], "layers": 2, "fab_profile": "jlcpcb_2layer"}}
NOT_POWER = {"J1.2": "USB_D-", "J1.3": "USB_D+", "J1.4": "HEATER"}  # rails keep their name on every sheet; these three do not

def classes(run, pcb, tag):
    """{pad: [net, class]} of the holes of J1, as KiCad's rule engine resolves them"""
    d = run.tmp / tag; d.mkdir()
    for e in (".kicad_pcb", ".kicad_pro"):
        shutil.copy(pcb.with_suffix(e), d / f"q{e}")
    names = [c["name"] for c in json.loads((d / "q.kicad_pro").read_text())["net_settings"]["classes"] if c["name"] != "Default"]
    (d / "q.kicad_dru").write_text("(version 1)\n" + "".join(
        f'(rule "class={n}" (constraint hole_size (min 50mm)) (condition "A.hasNetclass(\'{n}\')"))\n' for n in names))
    run.kicad("pcb", "drc", "--format", "json", "--severity-all", "-o", d / "o.json", d / "q.kicad_pcb")
    got = {}
    for v in json.loads((d / "o.json").read_text())["violations"]:
        c = re.search(r"class=(\w[^']*?)'", v["description"])
        for i in v["items"] if c else ():
            m = re.search(r"pad (\S+) \[(.*)\] of (J1)\b", i["description"])
            if m:
                got[f"J1.{m[1]}"] = [m[2], c[1]]
    return got

def judge(run, by_hand):
    out = run.tmp / "p"; out.mkdir(); (run.tmp / "spec.json").write_text(json.dumps(SPEC))
    pcb = out / "p.kicad_pcb"
    c = run.tool("compose_sheets", {"spec_path": str(run.tmp / "spec.json"), "out_dir": str(out), "project_name": "p"})
    spec = json.loads(Path(c["spec_as_drawn"]).read_text())
    def build():
        b = run.tool("build_project", {"spec": spec, "out_dir": str(out), "project_name": "p", "schematic": False, "place_board": True, "length_match": True})
        assert b["ok"], b
        return [w for w in b["warnings"] if "rules of your own" in w]
    build()
    built = classes(run, pcb, "built"); assert set(NOT_POWER) <= set(built), built
    def sync():
        s = run.tool("sync_board_to_schematic", {"pcb_path": str(pcb), "in_place": True, "verify": False}); assert s["ok"], s
        if by_hand:  # what a careful user does after reading the warning
            t = json.loads(pcb.with_suffix(".kicad_pro").read_text()); to = {r["from"]: r["to"] for r in s["sync"]["nets_renamed"]}
            for p in t["net_settings"]["netclass_patterns"]:
                p["pattern"] = to.get(p["pattern"], p["pattern"])
            pcb.with_suffix(".kicad_pro").write_text(json.dumps(t))
            d = pcb.with_suffix(".kicad_dru"); d.write_text(re.sub(r"(NetName == ')([^']*)'", lambda m: f"{m[1]}{to.get(m[2], m[2])}'", d.read_text()))
            d = out / "p.kicad_mcp.board.json"; d.write_text(re.sub(r"(NetName == ')([^']*)'", lambda m: f"{m[1]}{to.get(m[2], m[2])}'", d.read_text()))
    def idle():  # nets that a rule names and the board does not have
        named = set(re.findall(r"NetName == '([^']*)'", pcb.with_suffix(".kicad_dru").read_text()))
        return sorted(n for n in named if f'"{n}"' not in pcb.read_text())
    assert "NetName == '" in pcb.with_suffix(".kicad_dru").read_text() and not idle()
    sync(); flow, dead = classes(run, pcb, "flow"), idle()
    # the second way to a renamed net: rename_net on the sheet, whose text says the board follows with the sync
    label = re.search(r'\(net (?:\d+ )?"([^"]*HEATER)"', pcb.read_text())[1]
    r = run.tool("rename_net", {"sch_path": str(out / "p.kicad_sch"), "old": label, "new": "HEATER_OUT"}); assert r["ok"], r
    sync(); renamed = classes(run, pcb, "renamed")
    assert "HEATER_OUT" in pcb.read_text()
    taken = build(); late = idle()
    lost = {k: [p for p in NOT_POWER if g.get(p, [0, 0])[1] != built[p][1]] for k, g in (("documented flow", flow), ("rename_net", renamed))}
    return {"fixed": not any(lost.values()) and not dead and not late and not taken, "measured": {"nets named by a pair rule and not on the board": dead, "the same after the next build": late, "its own rules taken for the user's": bool(taken), "pads that lost their class": lost, "class after the build": {p: built[p][1] for p in NOT_POWER}},
            "want": "every pad is in the net class it had before the sync and every pair rule names a net of the board, also after the next build (today: 3 of 3 signal pads fall to Default, 4 names are dead, 2026-12-29)"}

def check(run):
    return judge(run, by_hand=False)

def control(run):
    return judge(run, by_hand=True)
