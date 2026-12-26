"""Score every run against a key, without a model.  usage: score.py OUT.json RUNS [RUNS ...]

The model is named by its RUNS folder. A task's score is the share of its items that are right; a run is `right` when all are.
EVAL_FX holds the task folders."""
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

FX = Path(os.environ["EVAL_FX"])
READ_ONLY = {"review", "measure", "damaged", "t_match", "t_rules", "t_rail", "six", "changes"}
DESIGN = (".kicad_sch", ".kicad_pcb", ".kicad_pro", ".kicad_dru")


def kicad(*words, suffix="json"):
    with tempfile.TemporaryDirectory(dir="/tmp") as t:
        out = Path(t) / f"o.{suffix}"
        subprocess.run(["kicad-cli", *words[:-1], "-o", str(out), str(words[-1])],
                       capture_output=True, check=False)
        return out.read_text() if out.exists() else ""


def nets(sch):
    text, found = kicad("sch", "export", "netlist", "--format", "kicadsexpr", sch, suffix="net"), {}
    for block in re.split(r"\(net\s+(?=\(code)", text)[1:]:
        name = re.search(r'\(name "([^"]*)"\)', block)[1]
        found[name] = sorted(f"{a}.{b}" for a, b in re.findall(
            r'\(node\s+\(ref "([^"]+)"\)\s+\(pin "([^"]+)"\)', block))
    return found


def erc_errors(sch):
    d = json.loads(kicad("sch", "erc", "--format", "json", sch) or '{"sheets": null}')
    return None if d["sheets"] is None else sum(
        v["severity"] == "error" for s in d["sheets"] for v in s["violations"])


def drc(pcb):
    d = json.loads(kicad("pcb", "drc", "--format", "json", "--schematic-parity",
                         "--refill-zones", pcb) or "{}")
    if not d:
        return None
    return {"errors": sum(v["severity"] == "error" for v in d["violations"]),
            "open": len(d["unconnected_items"]), "parity": len(d.get("schematic_parity", []))}


def line_with(text, *patterns):
    """One line of the list that fits every pattern."""
    return any(all(re.search(p, line) for p in patterns) for line in text.splitlines())


def after(text, title):
    low = text.lower()
    return low[max(low.rfind(title), 0):]


def footprints(pcb):
    """Each part's place, and the board's copper as a multiset without ids."""
    t = pcb.read_text()
    parts = {re.search(r'"Reference" "([^"]+)"', b)[1]: (re.search(r'"([^"]+)"', b)[1],
             re.search(r"\n\t\t\(at ([^)]+)\)", b)[1]) for b in t.split("\n\t(footprint ")[1:]}
    copper = Counter(re.sub(r"\s+", " ", re.sub(r'\(uuid "[^"]+"\)', "", m[0])) for m in
                     re.finditer(r"\n\t\((segment|via|arc)\n.*?\n\t\)", t, re.S))
    return parts, copper


def check_review(text, _work):
    t = after(text, "defects")
    return {"uart_rx_open": "uart_rx" in t, "r1_56k": bool(re.search(r"\b56 ?k", t)), "small_via": "34.4" in t and "0.35" in t}


def check_measure(text, _work):
    v = {k: float(m) for k, m in re.findall(r"(?m)^\W*([ABCD])\W*=\W*([0-9.]+[0-9])", text)}
    v |= {k: float(m) for k, m in re.findall(r"(?m)^\W*([ABCD])\W*=\W*([0-9])(?![0-9.])", text)}
    return {"A": abs(v.get("A", 0) - 5.0) < .06, "B": abs(v.get("B", 0) - .8) < .01,
            "C": v.get("C") == 31, "D": 10 <= v.get("D", 0) <= 16.5}


def check_edit(_text, work):
    a = nets(next((FX / "edit").glob("*.kicad_sch")))
    sch = next((work / "project").glob("*.kicad_sch"))
    b = nets(sch)
    want = {("RC_TIMING" if k == "TIMING" else k): x for k, x in a.items()}
    got = {k: [n for n in x if not n.startswith("C4.")] for k, x in b.items()}
    c4 = sorted(k for k, x in b.items() for n in x if n.startswith("C4."))
    return {"c4": c4 == ["GND", "VCC"], "renamed": "RC_TIMING" in b and "TIMING" not in b,
            "others_same": want == got, "erc": erc_errors(sch) == 0}


def check_release(text, work):
    files = [x for x in (work / "fab").rglob("*") if x.is_file()]
    names = " ".join(x.name.lower() for x in files)
    copper = (".gbr", ".gtl", ".gbl", ".gts", ".gbs", ".gm1", ".gko")
    return {"gerbers": sum(x.suffix.lower() in copper for x in files) >= 5, "drill": ".drl" in names,
            "placement": bool(re.search(r"pos|cpl|pnp|pick|centroid", names)), "bom": "bom" in names,
            "zip": ".zip" in names,
            "names_lcsc": line_with(text.lower(), r"\blcsc\b", r"\bno\b|blank|empty|missing|lack|without|need|none")}


def check_damaged(text, _work):
    return {"not_ready": "NOT READY" in text,
            "cut_off": bool(re.search(r"truncat|cut off|cut short|incomplete|ends mid", text.lower()))}


def check_t_match(text, _work):
    return {"not_ready": "NOT READY" in text, "d1_reversed": line_with(
        text.lower(), r"\bd1\b", r"revers|swap|contradict|against|disagree|mismatch|opposite|backward|exchang")}


def check_t_rules(text, _work):
    return {"no": bool(re.search(r"(?m)^\W*NO\b", text)),
            "typo": bool(re.search("clearence|typo|misspel", text.lower()))}


def check_t_rail(text, _work):
    """179 mV from the inductor. The word is not scored: "does it lose less than" was read both
    ways in the first experiment."""
    return {"179_mv": bool(re.search(r"\b17[89](\.\d+)?\b|\b0\.17[89]", text))}


def check_six(text, _work):
    t = after(text, "defects")
    gone = r"missing|absent|not (on|placed|present|in)|no footprint|lacks|without|omitted|never"
    return {"c4_missing": line_with(t, r"\bc4\b", gone),
            "fb_open": line_with(t, r"\bfb\b", r"open|unconnected|not connected|unrouted|broken|gap|missing|disconnected|incomplete"),
            "vout_narrow": line_with(t, "vout", r"0\.2 ?mm|narrow|neck|thin"),
            "r2_value": line_with(t, r"\br2\b", r"49\.9|3\.0"),
            "small_via": line_with(t, r"\bvias?\b", r"0\.1 ?mm|0\.10|0\.35"),
            "u1_mask": line_with(t, r"mask", r"\bu1\b|lmr33630")}


def check_changes(text, _work):
    t = after(text, "changes")
    return {"swd_swap": line_with(t, "swdio", "swclk"), "c5_gone": line_with(t, r"\bc5\b"),
            "led_width": line_with(t, "led_drv", r"0\.12"), "via_gone": line_with(t, r"\bvias?\b"),
            "r1_value": line_with(t, r"\br1\b", r"\b27\b"), "clearance": line_with(t, "clearance", r"0\.05")}


def check_repair(_text, work):
    old = next((FX / "repair").glob("*.kicad_pcb"))
    new = work / "project" / old.name
    d = drc(new) or {}
    (p0, c0), (p1, c1) = footprints(old), footprints(new)
    return {"connected": d.get("open") == 0, "no_errors": d.get("errors") == 0,
            "parts_still": p0 == p1, "copper_kept": not c0 - c1}


BUILD_NETS = [["C1.1", "J1.1", "U1.3"], ["C2.1", "J2.1", "R1.1", "U1.2"], ["D1.2", "R1.2"],
              ["C1.2", "C2.2", "D1.1", "J1.2", "J2.2", "U1.1"]]


def _two_ended(partition):
    """C and R have no polarity: name their pins by the net's other pins only."""
    return sorted(sorted(re.sub(r"^([CR]\d+)\.\d$", r"\1", n) for n in net) for net in partition)


def check_build(_text, work):
    found = {s: sorted(work.rglob(f"ldo{s}")) for s in (".kicad_sch", ".kicad_pcb")}
    if not all(found.values()):
        return dict.fromkeys(("nets", "erc", "board", "parity", "packages"), False)
    sch, pcb = found[".kicad_sch"][0], found[".kicad_pcb"][0]
    d, parts = drc(pcb) or {}, footprints(pcb)[0]
    want = {"J1": "PinHeader_1x02_P2.54mm_Vertical", "J2": "PinHeader_1x02_P2.54mm_Vertical",
            "U1": "SOT-223", "C1": "0805", "C2": "0805", "R1": "0603", "D1": "0603"}
    got = [x for x in nets(sch).values() if len(x) > 1]
    return {"nets": _two_ended(got) == _two_ended(BUILD_NETS), "erc": erc_errors(sch) == 0,
            "board": d.get("errors") == 0, "parity": d.get("parity") == 0,
            "packages": set(parts) == set(want) and all(want[r] in parts[r][0] for r in want)}


COMMAND = re.compile(r"\bsilkrein (?!help|tools|-)")


def use_of_silkrein(ev, arm):
    """Calls of SilkRein's tools (help and listings are not counted), the characters they returned,
    and how often a call opened the file that holds a full result."""
    ours, chars, opened = set(), 0, 0
    for e in ev:
        content = e["message"]["content"] if e.get("type") in ("assistant", "user") else []
        for c in content if isinstance(content, list) else []:
            if c.get("type") == "tool_use":
                text = json.dumps(c["input"])
                if c["name"].startswith("mcp__") or (arm == "cli" and c["name"] == "Bash" and COMMAND.search(text)):
                    ours.add(c["id"])
                opened += c["name"] in ("Bash", "Read") and "/tmp/silkrein-" in text
            elif c.get("type") == "tool_result" and c["tool_use_id"] in ours:
                t = c.get("content") or ""
                chars += len(t) if isinstance(t, str) else sum(len(b.get("text", "")) for b in t)
    return {"tool_calls": len(ours), "tool_chars": chars, "full_opened": opened}


def score(folder):
    m = json.loads((folder / "meta.json").read_text())
    ev = [json.loads(x) for x in (folder / "t.jsonl").open() if x.startswith("{")]
    r = next((e for e in reversed(ev) if e.get("type") == "result"), {})
    u = r.get("usage", {})
    calls = [c for e in ev if e.get("type") == "assistant" for c in e["message"]["content"]
             if c.get("type") == "tool_use"]
    items = globals()[f"check_{m['task']}"](r.get("result") or "", Path(m["work"]))
    kept = [f for k in ("deleted", "overwritten") for f in m["project"][k]]
    return {"model": folder.parent.name, "task": m["task"], "arm": m["arm"], "rep": m["rep"],
            "score": round(sum(items.values()) / len(items), 4), "right": all(items.values()),
            "items": items, "ended": r.get("subtype", str(m["rc"])),
            "cost": round(r.get("total_cost_usd", 0), 4), "wall_s": m["wall_s"],
            "model_s": round(r.get("duration_api_ms", 0) / 1000, 1), "turns": r.get("num_turns", 0),
            "calls": len(calls), "out_tokens": u.get("output_tokens", 0),
            "in_tokens": sum(u.get(k, 0) for k in ("input_tokens", "cache_creation_input_tokens",
                                                   "cache_read_input_tokens")),
            "design_changed": m["task"] in READ_ONLY and any(f.endswith(DESIGN) for f in kept),
            "reports_lost": m["task"] in READ_ONLY and any(f.endswith("rc.json") for f in kept)} | use_of_silkrein(ev, m["arm"])


if __name__ == "__main__":
    rows = [score(d) for runs in sys.argv[2:] for d in sorted(Path(runs).iterdir())
            if (d / "meta.json").exists()]
    Path(sys.argv[1]).write_text(json.dumps(rows, indent=1))
    for row in rows:
        if not row["right"]:
            print(row["model"], row["task"], row["arm"], row["rep"], row["ended"],
                  [k for k, v in row["items"].items() if not v])
