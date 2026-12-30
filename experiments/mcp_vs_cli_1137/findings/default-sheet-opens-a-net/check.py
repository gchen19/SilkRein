"""The plain search-engine drawing of the photodiode board leaves U2 pin 6 without a wire or label.

Found by the replay of 2026-12-29: `build_project` with every option at its default refuses this spec (net_split) after
150 s and 325 s in two runs. The last pass over the drawing makes the open, whatever placement was picked, so one pass with
a lever pinned shows the same net in seconds. No `build_budget_seconds` here: when the clock cuts that last pass (seen at 12
and at 25 s) the sheet comes out whole, and a busy machine would read "fixed".
`sheet_layout="search"` on purpose: the rule layout never runs that pass, and it may draw a sheet of this size one day.
"""
TITLE = "build_project draws a sheet with an open net from a spec without poses, then refuses it"


def judge(run, spec, want_parts):
    r = run.tool("build_project", {"spec": spec, "out_dir": str(run.tmp / "p"), "project_name": "p", "schematic": True,
                                   "place_board": True, "sch_gd_levers": {"legibility_refine": True}, "sheet_layout": "search"})
    e, part = r.get("error"), r.get("netlist_partition") or {}
    code = e.get("code") if isinstance(e, dict) else e
    if not r.get("ok") and code != "net_split":
        raise RuntimeError(f"not the fault this check is about: {str(r)[:600]}")
    return {"fixed": bool(r.get("ok") and part.get("checked") and not part.get("split")),
            "measured": {"ok": r.get("ok"), "code": code, "nets": e.get("nets") if isinstance(e, dict) else [], "parts": want_parts},
            "want": "ok, and kicad-cli's netlist of the sheet has every net of the spec in one piece"}


def check(run):
    s = run.spec("b3_photodiode")
    return judge(run, s, len(s["parts"]))


def control(run):
    """The same circuit without the reference and its parts: drawn whole today."""
    s, drop = run.spec("b3_photodiode"), {"U3", "C6", "C7", "C8", "R7"}
    s["parts"] = [p for p in s["parts"] if p["ref"] not in drop]
    s["nets"] = [n for n in ({**n, "nodes": [x for x in n["nodes"] if x[0] not in drop]} for n in s["nets"]) if n["nodes"]]
    return judge(run, s, len(s["parts"]))
