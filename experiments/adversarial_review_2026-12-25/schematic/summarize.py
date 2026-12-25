"""usage: summarize.py OUT_DIR [--neutral]   what each check ADDED over its own clean baseline, per defect."""
import json, sys
from pathlib import Path
import circuits
out = Path(sys.argv[1]); suf = "__neutral" if "--neutral" in sys.argv else ""


def rows(tool, r):
    """The rows a reader would act on."""
    if not isinstance(r, dict):
        return {str(r)[:100]}
    g = set()
    def j(x): return json.dumps(x, sort_keys=True)[:230]
    if tool == "verify":
        for s in (r.get("erc", {}).get("report") or {}).get("counts", {}).get("violations", {}).get("by_type", {}).items():
            if s[0] not in ("footprint_link_issues", "lib_symbol_issues"):
                g.add(f"ERC {s[0]} x{s[1]}")
        b = r.get("bring_up", {})
        g.add(f"bring_up={b.get('status')} not_assessed={b.get('not_assessed')} findings={b.get('with_findings')}")
        return g
    if tool == "check_spec":
        return {f"{f['severity']}:{f['rule']}:{f['message'][:120]}" for f in r.get("findings", [])}
    if tool == "check_derating_tool":
        return {f"assessed={r.get('assessed')} unassessed={r.get('unassessed_count')}"}
    if tool == "design_review":
        return {f"{c.get('check') or c.get('id')}={c.get('status')}" for c in r.get("checks", []) if isinstance(c, dict)} | {f"verdict={r.get('verdict')}"}
    if tool == "enhanced_erc_report":
        i = r.get("i2c_pullups", {})
        return {"i2c " + j(f) for f in i.get("findings", [])} | {f"i2c lines={len(i.get('lines', []))} status={i.get('status')}"} | {"support " + j(x) for x in r.get("support_pins", {}).get("findings", [])}
    if tool == "analyze_power_tree":
        return {f"rail {x.get('net') or x.get('name')} src={x.get('source_ref') or x.get('source')} V={x.get('voltage_v') or x.get('nominal_voltage_v')}" for x in r.get("rails", [])} | {"bud " + j(x) for x in r.get("rail_budget", {}).get("findings", [])}
    if tool == "analyze_enable_tree":
        return {f"{k} " + j(x) for k, v in r.items() if isinstance(v, list) for x in v}
    for k, v in r.items():
        if isinstance(v, list) and k not in ("not_assessed", "skipped_by_class", "timeline", "compared"):
            g |= {f"{k} " + j(x) for x in v}
        elif isinstance(v, (int, str, bool)) and k not in ("mermaid", "note", "full_report"):
            g.add(f"{k}={str(v)[:80]}")
    return g


for d, (b, _) in circuits.DEFECTS.items():
    p = out / (d + suf) / "results.json"
    if not p.exists():
        continue
    base = json.loads((out / (("node" if b is circuits.NODE else "supply") + suf) / "results.json").read_text())
    got = json.loads(p.read_text())
    print("##", d)
    for t in got:
        for x in sorted(rows(t, got[t]) - rows(t, base[t])):
            print("   ", t, "|", x)
