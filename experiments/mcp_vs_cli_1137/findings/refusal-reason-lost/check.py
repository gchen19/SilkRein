"""A refused build of a design with two sheets must say why. The input is refused for a good reason: KiCad reads
`P/0` and `P{slash}0` as one name, so the two nets would be shorted. Which rule refuses it does not matter here."""
TITLE = "build_project: a refused build of a multi-sheet design answers with an AttributeError instead of the reason"

def part(ref, sheet, **more):
    return {"ref": ref, "value": "10k", "footprint": "Resistor_SMD:R_0603_1608Metric", "symbol": "Device:R", "sheet": sheet, **more}

def spec(a, b, r1=None, r2=None):
    return {"parts": [part("R1", "A", **(r1 or {})), part("R2", "A", **(r2 or {})), part("R3", "B"), part("R4", "B")],
            "nets": [{"name": a, "nodes": [["R1", "1"], ["R3", "1"]]}, {"name": "M", "nodes": [["R1", "2"], ["R4", "1"]]},
                     {"name": b, "nodes": [["R2", "1"], ["R3", "2"]]}, {"name": "Z", "nodes": [["R2", "2"], ["R4", "2"]]}]}

def judge(run, s, names):
    """``names``: words a reason has to contain, so that the reader knows what to change."""
    d = run.tool("build_project", {"spec": s, "out_dir": str(run.tmp / "p"), "project_name": "p"})
    said = " ".join(str(d.get(k, "")) for k in ("error", "reason", "_error"))
    np = d.get("netlist_partition") or {}
    built = bool(d.get("ok")) and np.get("checked") is True and np.get("ok") is True  # a build that ships the short is no repair
    return {"fixed": built or all(n in said for n in names),
            "measured": {"ok": d.get("ok"), "error_type": d.get("error_type"), "said": said[:160]},
            "want": f"the build succeeds with the right netlist, or its answer names {', '.join(names)}"}

def check(run):
    return judge(run, spec("P/0", "P{slash}0"), ["P/0", "P{slash}0"])

def control(run):
    """Also two sheets and also refused, but before the sheets are written: two resistors pinned end to end."""
    s = spec("A1", "B1", {"sch_at_mm": [101.6, 76.2], "sch_rotation_deg": 0}, {"sch_at_mm": [101.6, 83.82], "sch_rotation_deg": 0})
    return judge(run, s, ["R2"])
