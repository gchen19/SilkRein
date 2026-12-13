#!/usr/bin/env python3
"""A/B rig for the spec-level ``draw`` field (SR-693): does a user pose IMPROVE
the schematic, and by what ruler?

The ruler, in the order the tiers are decided (a lower tier never trades
against a higher one):

1. **Correctness — a gate, not a score.** ERC errors and the kicad-cli
   netlist partition vs the spec. B (with ``draw``) must hold whatever A
   (without) holds; a pose that shorts or opens a net is REFUSED outright.
   This is the SR-688/RECOMMENDATION.md lesson: geometry-perfect,
   electrically-broken is the default failure mode of hand-specified drawing.
2. **Legibility — the production diag lex (L, H, S, C)** on the SHIP frame
   (the same ``diagnose`` the held-out scorecard and the demo DoD use), read
   TIER-WISE: lethal and hard must not rise; a strict drop in any tier with
   no rise above it is an improvement. Lexicographic compare alone hides a
   +30 SOFT behind a −1 HARD, so both are reported.
3. **Drawn-ness — the fraction of signal nets rendered as WIRE/TEMPLATE**
   (vs a per-pin label). This is the thing a pose is FOR: the sonde_u hand
   layout scored (22,129,91,76) with every net a label — legal, illegible,
   undrawn. Power/unconnected nets are excluded (glyphs and NC flags are not
   drawings).
4. **Honoured — did the posed parts SHIP where the pose put them?** Every
   downstream actor (declash, refine, rescue) may move a part; a pose the
   pipeline silently undoes is a pose the user cannot rely on. Reported as
   the max drift (mm) over posed refs, 0.0 = honoured.

Verdict: REFUSED (tier 1 broke) | WORSE (a lethal/hard rose — never traded
away — or the highest tier that moved rose) | IMPROVED (the highest tier
that moved fell; the drawn-ness delta and any pose drift are reported
alongside so a win bought by un-drawing nets is visible) | NEUTRAL.

Usage:
    .venv/bin/python scripts/draw_ab.py <spec.json> [--draw draw.json]
        [--render DIR] [--json OUT]
``--draw`` supplies the ``draw`` list when the spec has none (the held-out
specs are frozen — never edit them; overlay the pose from a sidecar).
"""
from __future__ import annotations

import argparse
import copy
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_KM_ROOT = Path(__file__).resolve().parents[1]
if str(_KM_ROOT) not in sys.path:
    sys.path.insert(0, str(_KM_ROOT))

_SKIP_RENDER = ("power", "unconnected")


def _erc_errors(sch: Path, td: Path) -> int:
    from kicad_mcp.authoring.sch_gd.verification.netlist import KICAD_CLI
    rep = td / "erc.json"
    subprocess.run([KICAD_CLI, "sch", "erc", "--format", "json", "-o", str(rep),
                    str(sch)], capture_output=True, text=True, timeout=600)
    if not rep.exists():
        return -1
    data = json.loads(rep.read_text())
    return sum(1 for sh in data.get("sheets", []) for v in sh.get("violations", [])
               if v.get("severity") == "error")


def _arm(spec: dict, label: str, render_dir: Path | None) -> dict:
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    from kicad_mcp.authoring.sch_gd.verification.netlist import (
        compare,
        emit_bundle,
        emitted_netlist_kicadcli,
        spec_netlist,
    )

    t0 = time.time()
    diag = Diagnostics()
    run = _run_once(spec, diag=diag)
    out: dict = {"label": label}
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        sch = emit_bundle(run, td, label)
        out["erc_errors"] = _erc_errors(sch, td)
        nl, _ = emitted_netlist_kicadcli(run, td, label + "_nl")
        ok, diff = compare(nl, spec_netlist(spec))
        out["netlist_ok"] = ok
        out["partition"] = (diff.get("spec_partition_size"), diff.get("emit_partition_size"))
        out["netlist_diff_n"] = len(diff.get("spec_only", [])) + len(diff.get("emit_only", []))
        d = diagnose(sch, parse_spec(spec, strict=False))
        out["lex"] = tuple(d["lex"])
        kinds: dict[str, int] = {}
        for v in d["violations"]:
            k = f"{v['tier']}:{v['kind']}"
            kinds[k] = kinds.get(k, 0) + 1
        out["kinds"] = dict(sorted(kinds.items(), key=lambda kv: -kv[1]))
        if render_dir is not None:
            from kicad_mcp.rendering import render_schematic
            render_dir.mkdir(parents=True, exist_ok=True)
            (render_dir / f"{label}.kicad_sch").write_text(sch.read_text())
            render_schematic(sch, render_dir / f"{label}.png", dpi=120)
            out["png"] = str(render_dir / f"{label}.png")
    # drawn-ness
    nr = run.net_render
    signal = [n for n, how in nr.items()
              if how not in _SKIP_RENDER and not n.startswith("unconnected-")]
    drawn = [n for n in signal if nr[n] in ("wire", "template")]
    out["signal_nets"] = len(signal)
    out["drawn_nets"] = len(drawn)
    out["drawn_fraction"] = round(len(drawn) / len(signal), 3) if signal else None
    # honoured
    last: dict = {}                       # per draw[i] the LAST record wins (SR-1205)
    for r in diag.records:
        if r.component == "user_pose":
            last[r.subject] = r
    posed = [r for r in last.values() if r.decision == "posed"]
    declined = [r.rationale for r in last.values() if r.decision == "declined"]
    drift = 0.0
    for r in posed:
        held = {**(r.features or {}).get("placed", {}),
                **(r.features or {}).get("adopted", {})}   # SR-1237: a ``to``
        for ref, (xy, _rot) in held.items():               # freezes its target
            fx, fy = run.positions[ref][0]
            drift = max(drift, abs(fx - xy[0]), abs(fy - xy[1]))
    out["poses"] = len(posed)
    out["declined"] = declined
    # SR-1565: the nets a placement left stretched across the sheet. Reported,
    # never traded away by the verdict — a `place` legitimately stretches one
    # net to shorten another, and this is how the author sees both halves.
    out["stretched"] = [r.rationale for r in diag.records
                        if r.component == "user_pose" and r.decision == "stretched"]
    out["max_drift_mm"] = round(drift, 2)
    out["retracted"] = [r.rationale for r in diag.records
                        if r.component == "templates" and r.decision == "retracted"]
    out["seconds"] = round(time.time() - t0, 1)
    return out


def verdict(a: dict, b: dict) -> str:
    if b["erc_errors"] > max(a["erc_errors"], 0):
        return "REFUSED"
    if not b["netlist_ok"] and (a["netlist_ok"]
                                or b["netlist_diff_n"] > a["netlist_diff_n"]):
        return "REFUSED"          # B broke connectivity A held (or broke it worse)
    la, lb = tuple(a["lex"]), tuple(b["lex"])
    if lb[0] > la[0] or lb[1] > la[1]:
        return "WORSE"            # a lethal/hard rise is never traded away
    da, db = a["drawn_fraction"] or 0.0, b["drawn_fraction"] or 0.0
    drawn = f"drawn {a['drawn_nets']}->{b['drawn_nets']}"
    drift = (" (pose drifted %.2f mm)" % b["max_drift_mm"]) if b["max_drift_mm"] > 0 else ""
    if lb != la:                  # lexicographic: the highest tier that moved decides
        tag = "IMPROVED" if lb < la else "WORSE"
        return f"{tag}{drift} [{la}->{lb}, {drawn}]"
    if db != da:
        return f"{'IMPROVED' if db > da else 'WORSE'} [lex equal, {drawn}]"
    return "NEUTRAL"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("spec")
    ap.add_argument("--draw", help="JSON file holding the draw list (sidecar)")
    ap.add_argument("--render", help="dir to write A/B renders into")
    ap.add_argument("--json", help="write the card here")
    args = ap.parse_args(argv)
    spec = json.loads(Path(args.spec).read_text())
    draw = spec.get("draw")
    if args.draw:
        draw = json.loads(Path(args.draw).read_text())
    if not draw:
        print("no draw list (in the spec or via --draw); nothing to A/B", file=sys.stderr)
        return 2
    spec_a = copy.deepcopy(spec); spec_a.pop("draw", None)
    spec_b = copy.deepcopy(spec); spec_b["draw"] = draw
    rd = Path(args.render) if args.render else None
    a = _arm(spec_a, "A_no_draw", rd)
    b = _arm(spec_b, "B_draw", rd)
    card = {"spec": args.spec, "A": a, "B": b, "verdict": verdict(a, b)}
    for arm in (a, b):
        print(f"{arm['label']:>10}: ERC {arm['erc_errors']}  netlist_ok {arm['netlist_ok']} "
              f"{arm['partition']} diff {arm['netlist_diff_n']}  lex {arm['lex']}  "
              f"drawn {arm['drawn_nets']}/"
              f"{arm['signal_nets']} ({arm['drawn_fraction']})  poses {arm['poses']} "
              f"drift {arm['max_drift_mm']}  {arm['seconds']}s")
        if arm["declined"]:
            print("            declined:", arm["declined"])
        if arm["retracted"]:
            print("            retracted:", arm["retracted"])
        for s in arm.get("stretched", []):
            print("            stretched:", s)
    print("VERDICT:", card["verdict"])
    if args.json:
        Path(args.json).write_text(json.dumps(card, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
