"""#645 — which drawing decisions do today's tools accept, ignore, override or refuse?

    decisions.py OUT_DIR RESULTS.json [--medium]

Each case asks for one decision through the public tool functions, then reads the answer off the written .kicad_sch.
Small sheet: example/preamp (11 parts, one block). --medium: afe4ch (42 parts, op-amp units, several blocks).
"""
import copy
import json
import re
import sys
import time
from pathlib import Path

import sexpdata

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "arms"))
from sheet_tool import Netspec
from silkrein.server.tools import authoring, schematic_circuit

AB = HERE.parent / "authoring_ab_1792"


def child(n, tag):
    return next((c for c in n[1:] if isinstance(c, list) and c and str(c[0]) == tag), None)


def read(sch):
    """{key: symbol facts}, [(label text, x, y)], number of wires. key is ref, or ref/unit for unit > 1."""
    syms, labels, wires = {}, [], 0
    for n in sexpdata.loads(Path(sch).read_text())[1:]:
        tag = str(n[0]) if isinstance(n, list) else ""
        if tag in ("label", "global_label", "hierarchical_label"):
            labels.append((n[1], *map(float, child(n, "at")[1:3])))
        wires += tag == "wire"
        if tag == "symbol":
            p = {c[1]: c for c in n if isinstance(c, list) and str(c[0]) == "property"}
            at, unit, m = child(n, "at"), int(child(n, "unit")[1]), child(n, "mirror")
            ref = p["Reference"][2]
            syms[ref if unit == 1 else f"{ref}/{unit}"] = {
                "at": [round(float(at[1]), 2), round(float(at[2]), 2)], "rot": int(at[3]), "mirror": str(m[1]) if m else None,
                "value": p["Value"][2], "value_at": [round(float(v), 2) for v in child(p["Value"], "at")[1:3]]}
    return syms, labels, wires


class Probe:
    def __init__(self, out):
        self.out, self.rows = Path(out), []

    def build(self, name, spec, **kw):
        t = time.time()
        try:
            r = authoring.build_project(copy.deepcopy(spec), str(self.out / name), project_name=name, place_board=False,
                                        generate_pours=False, lever_budget_seconds=10, **kw)
        except Exception as e:  # noqa: BLE001 - a refusal is an answer
            r = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:600]}"}
        r["_s"] = round(time.time() - t, 1)
        sch = self.out / name / f"{name}.kicad_sch"
        return r, sch, (read(sch) if sch.exists() else ({}, [], 0))

    def say(self, decision, how, verdict, evidence):
        self.rows.append({"decision": decision, "through": how, "verdict": verdict, "evidence": evidence})
        print(f"[{verdict}] {decision} <- {how}: {json.dumps(evidence)[:700]}", flush=True)


def kept(asked, got, rot=True):
    ok = [k for k, v in asked.items() if k in got and max(abs(a - b) for a, b in zip(v["at"], got[k]["at"], strict=True)) < 0.02
          and (not rot or got[k]["rot"] == v.get("rot", 0))]
    return len(ok), sorted(set(asked) - set(ok))


def relative(asked, got):
    """How many parts kept their place relative to each other: the most common offset from what was asked, and its count."""
    off = [(round(got[k]["at"][0] - v["at"][0], 1), round(got[k]["at"][1] - v["at"][1], 1)) for k, v in asked.items() if k in got]
    best = max(set(off), key=off.count, default=None)
    return {"offset": best, "parts": f"{off.count(best) if off else 0}/{len(asked)}"}


def brief(r):
    keep = ("ok", "error", "applied", "refused", "reason", "already_connected", "connected", "_s")
    out = {k: (str(r[k])[:400] if isinstance(r[k], str) else r[k]) for k in keep if k in r}
    for k in ("netlist_partition", "schematic_pins"):
        if isinstance(r.get(k), dict):
            out[k] = {a: b for a, b in r[k].items() if a in ("ok", "merged", "split", "asked", "kept", "motifs_withdrawn")}
    return out


def posed(spec, sheet, fields=("sch_at_mm", "sch_rotation_deg")):
    s = copy.deepcopy(spec)
    for p in s["parts"]:
        v = sheet["parts"][p["ref"] if "unit" not in p else f"{p['ref']}{chr(64 + p['unit'])}"]
        p[fields[0]] = [round(round(c / 1.27) * 1.27, 4) for c in v["at"]]
        p[fields[1]] = v.get("rot", 0)
    asked = {(p["ref"] if p.get("unit", 1) == 1 else f"{p['ref']}/{p['unit']}"): {"at": p[fields[0]], "rot": p[fields[1]]} for p in s["parts"]}
    return s, asked


def small(pr):
    spec = json.loads((HERE / "example/preamp.spec.json").read_text())
    sheet = json.loads((HERE / "example/preamp.sheet.json").read_text())
    r0, _sch0, (_g0, _l0, _w0) = pr.build("base", spec)
    pr.say("no pose given", "build_project", "ok" if r0.get("ok", True) else "refused", brief(r0))
    s, asked = posed(spec, sheet)
    r, sch, (got, _labels, _wires) = pr.build("pins", s)
    n, lost = kept(asked, got)
    pr.say("absolute position + rotation, every part, 1 block", "sch_at_mm / sch_rotation_deg",
           "accepted" if got and not lost else "refused" if not got else "overridden", {"kept": f"{n}/{len(asked)}", "lost": lost, **brief(r)})
    s2, asked2 = posed(spec, sheet, ("at_mm", "rotation_deg"))
    r, _x, (got2, _l, _w) = pr.build("legacy", s2)
    n, lost = kept(asked2, got2)
    pr.say("absolute position, every part, 1 block", "at_mm / rotation_deg (legacy)", "accepted" if not lost else "overridden",
           {"kept": f"{n}/{len(asked2)}", "relative": relative(asked2, got2), "lost": lost, **brief(r)})
    one = copy.deepcopy(spec)
    for p in one["parts"]:
        if p["ref"] in ("R4", "C3"):
            p["sch_at_mm"] = [150.0, 150.0 if p["ref"] == "R4" else 60.0]
    r, _x, (gx, _l, _w) = pr.build("offgrid", one)
    pr.say("a position off the 1.27 mm grid", "sch_at_mm", "refused" if not r.get("ok", True) else "accepted",
           {"asked": [150, 150], "got": gx.get("R4", {}).get("at"), **brief(r)})
    for style in ("local", "hierarchical", "global"):
        st = copy.deepcopy(spec)
        for net in st["nets"]:
            if net["name"] == "BIAS":
                net["net_style"] = style
        r, _x, (_g, lb, w) = pr.build(f"style_{style}", st)
        pr.say(f"net drawn as a {style} name", "nets[].net_style", "see evidence",
               {"BIAS labels": sum(x[0] == "BIAS" for x in lb), "labels": len(lb), "wires": w, **brief(r)})
    if not got:
        base = pr.build("base", spec)
        sch, got = base[1], base[2][0]
    out = str(pr.out / "edit.kicad_sch")
    r = authoring.move_symbol(str(sch), "C3", x_mm=got["C3"]["at"][0] + 12.7, y_mm=got["C3"]["at"][1], out_path=out)
    pr.say("absolute position, one part, existing sheet", "move_symbol(x_mm, y_mm)", "accepted" if r.get("ok") else "refused",
           {"asked": [got["C3"]["at"][0] + 12.7, got["C3"]["at"][1]], "got": read(out)[0].get("C3", {}).get("at") if Path(out).exists() else None, **brief(r)})
    r = schematic_circuit.connect_pins(str(sch), "U1.3", "R3.1", mode="label", out_path=out)
    pr.say("turn a drawn wire into a name", "connect_pins(mode='label') on joined pins", "ignored" if r.get("already_connected") else "see evidence", brief(r))
    glyph = next(((k, v) for k, v in got.items() if k.startswith("#PWR") and v["value"] == "+3V3"), None)
    if glyph:
        x, y = glyph[1]["at"]
        r = authoring.move_symbol(str(sch), f"{glyph[0].split('/')[0]}@{x},{y}", dx_mm=0, dy_mm=-5.08)
        after = read(sch)[0]
        moved = any(v["value"] == "+3V3" and v["at"] == [x, round(y - 5.08, 2)] for v in after.values())
        pr.say("power symbol position, existing sheet", "move_symbol('#PWR…@x,y')", "accepted" if moved else "refused", brief(r))
        if moved:
            r, _s, (again, _l, _w) = pr.build("pins", s)
            still = any(v["value"] == "+3V3" and v["at"] == [x, round(y - 5.08, 2)] for v in again.values())
            pr.say("that power symbol after the next build_project", "rebuild, same spec", "kept" if still else "lost", brief(r))
    text = Path(sch).read_text()
    m = re.search(r'\(property "Value" "2\.2k"\s*\(at ([\d.]+) ([\d.]+)', text)
    if m:
        Path(sch).write_text(text.replace(m[0], f'(property "Value" "2.2k"\n\t\t\t(at {float(m[1]) + 2.54:.4f} {float(m[2]) + 2.54:.4f}', 1))
        want = [round(float(m[1]) + 2.54, 2), round(float(m[2]) + 2.54, 2)]
        r, _s, (again, _l, _w) = pr.build("pins", s)
        pr.say("caption moved by hand, after the next build_project", "rebuild, same spec", "kept" if again["R1"]["value_at"] == want else "lost",
               {"want": want, "got": again["R1"]["value_at"], **brief(r)})


def medium(pr):
    from silkrein.authoring.authoring.multi_unit_gate import (
        expand_single_entry_multi_unit,
    )
    spec, _w = expand_single_entry_multi_unit(json.loads((AB / "specs/afe4ch.spec.json").read_text()))
    sheet = json.loads((pr.out / "afe4ch.json").read_text())
    assert set(Netspec(spec).parts) == set(sheet["parts"])
    for tag, fields in (("pins", ("sch_at_mm", "sch_rotation_deg")), ("legacy", ("at_mm", "rotation_deg"))):
        s, asked = posed(spec, sheet, fields)
        r, _sch, (got, _l, _w2) = pr.build(f"afe_{tag}", s)
        n, lost = kept(asked, got)
        pr.say("absolute position + rotation, every part, 42 parts", " / ".join(fields),
               "accepted" if got and not lost else "refused" if not got else "overridden",
               {"kept": f"{n}/{len(asked)}", "relative": relative(asked, got), "lost": lost[:12], **brief(r)})
    s, asked = posed(spec, sheet)
    for p in s["parts"]:
        if p["ref"] == "U1":
            p.pop("sch_at_mm")
            p.pop("sch_rotation_deg")
    r, _sch, (got, _l, _w2) = pr.build("afe_but_u1", s)
    asked = {k: v for k, v in asked.items() if not k.startswith("U1/") and k != "U1"}
    n, lost = kept(asked, got)
    pr.say("absolute position + rotation, every part but the op-amp", "sch_at_mm / sch_rotation_deg",
           "accepted" if got and not lost else "refused" if not got else "overridden", {"kept": f"{n}/{len(asked)}", "lost": lost[:12], **brief(r)})
    s, asked = posed(spec, sheet)
    some = {"R1", "R2", "R3", "R4", "C1", "C2"}
    for p in s["parts"]:
        if p["ref"] not in some:
            p.pop("sch_at_mm")
            p.pop("sch_rotation_deg")
    r, _sch, (got, _l, _w2) = pr.build("afe_some", s)
    n, lost = kept({k: v for k, v in asked.items() if k in some}, got)
    pr.say("absolute position of 6 parts, tool places the other 36", "sch_at_mm / sch_rotation_deg",
           "accepted" if got and not lost else "refused" if not got else "overridden", {"kept": f"{n}/{len(some)}", "lost": lost, **brief(r)})


if __name__ == "__main__":
    probe = Probe(sys.argv[1])
    (medium if "--medium" in sys.argv else small)(probe)
    Path(sys.argv[2]).write_text(json.dumps(probe.rows, indent=1, default=str) + "\n")
