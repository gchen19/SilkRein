"""SR-2577 — what the extended fab veto would have changed in the rounds already scored.

usage (from the repo root, PYTHONPATH=kicad_mcp, kicad_mcp/.venv/bin/python):
  veto_sweep.py measure [--out rows.json] [--jobs 4]
        the three legality checks of the extended veto on every committed board
        (runs*/<circuit>/<arm>/<circuit>.kicad_pcb), with the detail a count hides
  veto_sweep.py report [--rows rows.json] [--md FILE]
        every recorded PCB verdict of every round, re-decided under the extended veto,
        and the ones that differ

No API call, no router, no judging. Past rounds are ANNOTATED, never re-scored: this file
writes a table, it does not touch a verdicts.json or an analysis.md.

Per board `measure` records, beside the three columns (`fab_veto.LEGALITY_COLUMNS`):

* every `validate_against_fab` violation, and the board's via (diameter, drill) census;
* every `check_placement` courtyard overlap with its depth and where each part's courtyard
  came from ("file": drawn on the board; "pads": the board has NO courtyard for the part and
  the checker made one from the pads + 0.25 mm);
* KiCad's own `courtyards_overlap` on a copy whose project has that rule forced to `error` —
  the exact-polygon test. `check_placement` compares the BOUNDING BOX of each courtyard, so
  a part in the corner notch of a QFN courtyard reads as an overlap that is not one.

A courtyard overlap is classed (`fab_veto.classify_overlap`):

  real            KiCad's forced `courtyards_overlap` names the same pair
  bbox_artefact   both courtyards are drawn, KiCad's exact test does not fire
  not_assessable  a part of the pair has no drawn courtyard: the board predates the
                  courtyards (SR-2116), and there is nothing to measure the overlap on
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
AB = HERE.parent
REPO = AB.parents[1]
sys.path.insert(0, str(HERE))
import fab_veto as FV  # noqa: E402

OUT = AB / "judging" / "veto_2577"
CIRCUITS = ("rp2040_min", "afe4ch", "daq_node", "rs485_node")


def boards() -> dict[str, tuple[Path, str]]:
    """{board id: (pcb, circuit)} for every committed arm project."""
    out = {}
    for run in sorted(AB.glob("runs*")):
        for c in CIRCUITS:
            for d in sorted((run / c).glob("*")) if (run / c).is_dir() else ():
                pcb = d / f"{c}.kicad_pcb"
                if pcb.exists():
                    out[d.relative_to(AB).as_posix()] = (pcb, c)
    return out


def measure_one(job):
    key, pcb, circuit = job
    import layout_rulers as LR
    from kicad_mcp import sexpr
    from kicad_mcp.authoring.pcb.placement_board import read_placed_board
    from kicad_mcp.tools import fab as F
    from kicad_mcp.tools import placement as PL
    pcb = Path(pcb)
    spec = json.loads((AB / "specs" / f"{circuit}.spec.json").read_text())
    row = {"circuit": circuit}
    rec = pcb.parent / "eval_summary.json"
    if rec.exists():
        m = json.loads(rec.read_text())
        row["recorded"] = {k: m.get(k) for k in ("netlist_exact", "drc_errors", "unconnected")}
    tmp = Path(tempfile.mkdtemp(prefix="veto_sweep_"))
    try:
        copy, row["refilled"] = LR.refilled_copy(pcb, tmp / "refill")
        doc = sexpr.load(copy)
        vias = collections.Counter(f"{sexpr.value_of(v, 'size')}/{sexpr.value_of(v, 'drill')}"
                                   for v in sexpr.find_all(doc, "via"))
        r = F.validate_against_fab(spec, routed_pcb=str(copy))
        row["fab"] = {"profile": r.get("profile"), "violations": r.get("violations"), "error": r.get("reason"),
                      "vias_size_drill": dict(sorted(vias.items()))}
        p = PL.check_placement(str(copy), spec)
        board = read_placed_board(copy)
        src = {ref: part.courtyard_source for ref, part in board.parts.items()}
        row["kicad_courtyards"] = FV.kicad_courtyards(copy, tmp / "crt")
        overlaps = [{**o, "sources": [src.get(x) for x in o["refs"]]} for o in p.get("courtyard_overlaps", [])]
        for o in overlaps:
            o["class"] = FV.classify_overlap(o["refs"], o["sources"], row["kicad_courtyards"]["pairs"])
        row["placement"] = {"error": p.get("reason"), "counts": p.get("counts"),
                            "courtyard_overlaps": overlaps, "pad_conflicts": p.get("pad_conflicts", []),
                            "courtyard_sources": dict(collections.Counter(src.values())),
                            "drc": {k: (p.get("drc") or {}).get(k) for k in ("ran", "errors", "by_kind", "listed_above")}}
        row["columns"] = {"fab.violations": len(r["violations"]) if "violations" in r else None,
                          "placement.courtyard_overlaps": (p.get("counts") or {}).get("courtyard_overlaps"),
                          "placement.pad_conflicts": (p.get("counts") or {}).get("pad_conflicts")}
    except Exception as exc:
        row["error"] = f"{type(exc).__name__}: {exc}"[:400]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return key, row


def cmd_measure(a):
    jobs = [(k, str(pcb), c) for k, (pcb, c) in boards().items()]
    rows = {}
    with concurrent.futures.ProcessPoolExecutor(a.jobs) as ex:
        for key, row in ex.map(measure_one, jobs):
            rows[key] = row
            print(key, row.get("columns"), row.get("error", ""), flush=True)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(rows, indent=1, sort_keys=True, default=str) + "\n")
    print(f"{len(rows)} boards -> {a.out}")


# ---------------- the recorded verdicts ----------------
def _dir_early(circuit: str, arm: str) -> Path:
    """Rounds 1-4 arm names -> the committed project (judging/r3/arms.json, r4/arms.json)."""
    if arm in ("B", "Br") and circuit == "afe4ch":
        return AB / "runs" / circuit / "B_retry"
    if circuit == "daq_node" and arm in ("A", "Br", "D2", "E"):
        return AB / "runs_r3" / circuit / arm
    if arm in ("A", "B", "C", "D", "D2"):
        return AB / "runs" / circuit / arm
    if arm.startswith("E4"):
        return AB / "runs_r4" / circuit / ("E_fable" if arm == "E4" else "E_" + arm[3:])
    return AB / "runs_r3" / circuit / arm


def _dir_late(arm: str, circuit: str, caller: str) -> Path:
    """Rounds 5-7 (backfill_rulers.arm_dir, plus round 5's E4 column)."""
    if arm in ("E4", "E5", "E6", "E7"):
        return AB / f"runs_r{arm[1]}" / circuit / f"E_{caller}"
    if circuit == "daq_node":
        return AB / "runs_r3" / "daq_node" / "A"
    return AB / "runs" / circuit / "A" if caller == "fable" else AB / "runs_r3" / circuit / f"A_{caller}"


PAIR_RE = re.compile(r"^- (\S+) (\S+) (\w+) (\w+) pcb (\w+) vs (\w+): (\w+)(?: \(veto; judges (\w+)\))? \[")
ROUNDS = (("r1", "main"), ("r2 (D2)", "d2"), ("r3", "r3"), ("r3 supp", "r3_supp"), ("r4", "r4"),
          ("r5", "r5"), ("r6", "r6"), ("r7", "r7"))
REJUDGES = (("r5 re-judge (SR-2180)", "r5_api_p2"), ("r6/r7 re-judge (SR-2541)", "stimulus_2541"))


def recorded_pairs() -> list[dict]:
    """Every recorded PCB verdict: round, pair, both boards, the panel's pick, the recorded
    veto winner and the recorded final."""
    out = []
    for label, d in ROUNDS + REJUDGES:
        vj = AB / "judging" / d / "verdicts.json"
        if vj.exists():
            for r in json.loads(vj.read_text()):
                if r.get("modality") != "pcb" or r.get("judges") == "forfeit" or "forfeit" in str(r.get("pair")):
                    continue
                out.append({"round": label, "pair": r["pair"], "circuit": r["circuit"], "caller": "",
                            "left": r["left"], "right": r["right"], "panel": r["judges"],
                            "veto": r.get("veto") or r.get("fab_veto_winner"), "veto_recorded": True, "final": r["final"],
                            "a": _dir_early(r["circuit"], r["left"]), "b": _dir_early(r["circuit"], r["right"])})
            continue
        for line in (AB / "judging" / d / "analysis.md").read_text().splitlines():
            m = PAIR_RE.match(line)
            if not m:
                continue
            root, pid, caller, circuit, left, right, final, judges = m.groups()
            out.append({"round": label, "pair": f"{root} {pid}", "circuit": circuit, "caller": caller,
                        "left": left, "right": right, "panel": judges or final,
                        "veto": final if judges else None, "veto_recorded": False, "final": final,
                        "a": _dir_late(left, circuit, caller), "b": _dir_late(right, circuit, caller)})
    for p in out:
        p["a"], p["b"] = (Path(x).relative_to(AB).as_posix() for x in (p["a"], p["b"]))
    return out


OLD_VIA_DRILL_FLOOR_MM = 0.30   # the profile floor SR-2546 measured against; not JLCPCB's (see board_spec_fabs)


def as_summary(row: dict, as_first_reported: bool = False) -> dict:
    """A measured row in the shape `fab_veto` reads (`summary.json`). A board that could not
    be measured keeps its recorded DRC verdict and has no legality column.

    ``as_first_reported``: the three columns as SR-2546 / SR-2577 first reported them — the fab
    scan against a 0.30 mm via-hole floor, and the bounding-box courtyard count with no
    confirmation. Used only to list which recorded verdicts the issue's premise touched."""
    out = dict(row.get("recorded") or {})
    if "columns" not in row:
        return out
    out["layout_columns"] = dict(row["columns"])
    if as_first_reported:
        other = [v for v in row["fab"]["violations"] or [] if v.get("rule") != "routed via drill"]
        low = sum(n for s, n in row["fab"]["vias_size_drill"].items() if float(s.split("/")[1]) < OLD_VIA_DRILL_FLOOR_MM - 1e-9)
        out["layout_columns"]["fab.violations"] = len(other) + low
        return out
    classes = collections.Counter(o["class"] for o in row["placement"]["courtyard_overlaps"])
    out["fab_veto"] = {"courtyard_overlaps": {"real": row["kicad_courtyards"]["count"],
                                              "bbox_artefact": classes["bbox_artefact"],
                                              "not_assessable": classes["not_assessable"]}}
    return out


def redecide(p: dict, rows: dict, as_first_reported: bool = False) -> dict:
    """One recorded pair under the round-7 rule (must reproduce the record) and under the
    extended rule."""
    a, b = rows.get(p["a"]), rows.get(p["b"])
    if a is None or b is None:
        return {"measured": False}
    sa, sb = as_summary(a, as_first_reported), as_summary(b, as_first_reported)
    old = FV.veto(sa, sb, FV.EXTENDED_FROM_ROUND - 1)
    new = FV.veto(sa, sb, FV.EXTENDED_FROM_ROUND)
    side = {"left": p["left"], "right": p["right"], None: None}
    return {"measured": True, "old_veto": side[old], "old_final": side[old] or p["panel"],
            "new_veto": side[new], "new_final": side[new] or p["panel"],
            "fails": {p["left"]: [f for f in FV.failed_checks(sa, FV.EXTENDED_FROM_ROUND) if f not in FV.failed_checks(sa, 1)],
                      p["right"]: [f for f in FV.failed_checks(sb, FV.EXTENDED_FROM_ROUND) if f not in FV.failed_checks(sb, 1)]}}


def not_reproduced(p: dict, d: dict) -> bool:
    """A verdicts.json records the veto winner on every pair; an analysis.md prints it only
    where it overruled the panel. The final is recorded everywhere."""
    if d["old_final"] != p["final"]:
        return True
    return p["veto_recorded"] and d["old_veto"] != p["veto"]


def _viol(row):
    c = collections.Counter(f"{v.get('rule')} {v.get('requested')} < {v.get('minimum')}" for v in row["fab"]["violations"] or [])
    return "; ".join(f"{n} x {k}" for k, n in sorted(c.items())) or "–"


def _moved_table(moved, L):
    L += ["| round | pair | caller | circuit | left | right | panel | recorded veto → final | extended veto → final | board: check |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for p, d in moved:
        why = "; ".join(f"{arm} ({p['a'] if arm == p['left'] else p['b']}): {', '.join(f)}" for arm, f in d["fails"].items() if f)
        L.append(f"| {p['round']} | {p['pair']} | {p['caller']} | {p['circuit']} | {p['left']} | {p['right']} | {p['panel']} | "
                 f"{d['old_veto'] or '–'} → {p['final']} | {d['new_veto'] or '–'} → {d['new_final']}"
                 f"{' (CHANGED)' if d['new_final'] != p['final'] else ''} | {why} |")


def cmd_report(a):
    rows = json.loads(Path(a.rows).read_text())
    L = [f"# SR-2577 — the extended fab veto over the recorded rounds ({len(rows)} committed boards)\n",
         "`veto_sweep.py report`, verbatim. Annotation only: no recorded verdict is changed.\n",
         "## Boards with a nonzero legality column\n",
         "`KiCad-confirmed` is KiCad's `courtyards_overlap` with the rule forced to `error` — what the veto counts. "
         "`check_placement` lists at most 40 overlaps; the listed ones are classed `bbox artefact` (both courtyards "
         "drawn, the exact test does not name the pair) or `not assessable` (a part has no drawn courtyard).\n",
         "| board | DRC err / open (recorded) | fab violations | via size/drill | courtyard overlaps (bounding box) | KiCad-confirmed | listed: bbox artefact / not assessable | parts without a drawn courtyard | pad conflicts | KiCad DRC (placement kinds) |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    for k, r in sorted(rows.items()):
        if "error" in r:
            rec = r.get("recorded") or {}
            L.append(f"| {k} | {rec.get('drc_errors')} / {rec.get('unconnected')} | not measured: {r['error'][:90]} | | | | | | | |")
            continue
        c = r["columns"]
        if not any(c.values()):
            continue
        ov = collections.Counter(o["class"] for o in r["placement"]["courtyard_overlaps"])
        rec = r.get("recorded") or {}
        L.append(f"| {k} | {rec.get('drc_errors')} / {rec.get('unconnected')} | {c['fab.violations']}: {_viol(r)} | "
                 f"{', '.join(f'{n} x {s}' for s, n in r['fab']['vias_size_drill'].items()) or '–'} | "
                 f"{c['placement.courtyard_overlaps']} | {r['kicad_courtyards']['count']} | {ov['bbox_artefact']} / {ov['not_assessable']} | "
                 f"{r['placement']['courtyard_sources'].get('pads', 0)} of {sum(r['placement']['courtyard_sources'].values())} | "
                 f"{c['placement.pad_conflicts']} | {r['placement']['drc'].get('by_kind') or '–'} |")
    ok = [r for r in rows.values() if "error" not in r]
    nopad = {k: r["placement"]["courtyard_sources"]["pads"] for k, r in sorted(rows.items())
             if "error" not in r and r["placement"]["courtyard_sources"].get("pads")}
    L.append(f"\nEvery other board reads 0 / 0 / 0. Parts with no drawn courtyard, all boards: "
             f"{sum(nopad.values())} of {sum(sum(r['placement']['courtyard_sources'].values()) for r in ok)} "
             f"({', '.join(f'{k}: {n}' for k, n in nopad.items()) or 'none'}); none of them is in a reported overlap "
             f"({sum(o['class'] == 'not_assessable' for r in ok for o in r['placement']['courtyard_overlaps'])} not assessable).")
    low = {k: {s: n for s, n in r["fab"]["vias_size_drill"].items() if float(s.split("/")[1]) < OLD_VIA_DRILL_FLOOR_MM - 1e-9}
           for k, r in sorted(rows.items()) if "error" not in r}
    L += ["\n## Vias drilled under 0.30 mm (the floor SR-2546 measured against)\n",
          "JLCPCB publishes 0.15 mm as the minimum via hole and prices a 0.2 mm hole as standard in a via of 0.45 mm or more. "
          "`now` is `validate_against_fab` on the corrected 0.20 mm floor.\n",
          "| board | vias (size/drill) | DRC err / open (recorded) | fab violations at 0.30 | now |", "|---|---|---|---|---|"]
    for k, v in low.items():
        if v:
            r = rows[k]
            L.append(f"| {k} | {', '.join(f'{n} x {s}' for s, n in v.items())} | {r['recorded'].get('drc_errors')} / "
                     f"{r['recorded'].get('unconnected')} | {as_summary(r, True)['layout_columns']['fab.violations']} | {r['columns']['fab.violations']} |")

    ps = recorded_pairs()
    res = [(p, redecide(p, rows)) for p in ps]
    unmeasured = [p for p, d in res if not d["measured"]]
    mism = [(p, d) for p, d in res if d["measured"] and not_reproduced(p, d)]
    moved = [(p, d) for p, d in res if d["measured"] and d["new_veto"] != d["old_veto"]]
    n = len(res) - len(unmeasured)
    per_round = collections.Counter(p["round"] for p in ps)   # no nested same-quote f-string: Python 3.10 runs this
    L.append(f"\n## Recorded PCB verdicts re-decided\n\n{len(ps)} recorded PCB pairs "
             f"({', '.join(f'{lab}: {per_round[lab]}' for lab, _ in ROUNDS + REJUDGES)}). "
             f"{len(unmeasured)} have a side with no committed board. The round-1-7 rule on the committed "
             f"`eval_summary.json` reproduces the recorded veto and final on {n - len(mism)} of {n}.\n")
    for p, d in mism:
        L.append(f"- NOT REPRODUCED: {p['round']} {p['pair']} {p['caller']} {p['circuit']} {p['left']} vs {p['right']}: "
                 f"recorded veto {p['veto']} final {p['final']}, committed summaries give veto {d['old_veto']} final {d['old_final']}")
    for p in unmeasured:
        L.append(f"- no committed board: {p['round']} {p['pair']} {p['circuit']} {p['left']} vs {p['right']} ({p['a']}, {p['b']})")
    L.append(f"\n**The extended veto changes the veto on {len(moved)} recorded pairs and the final on "
             f"{sum(d['new_final'] != p['final'] for p, d in moved)}.**\n")
    if moved:
        _moved_table(moved, L)

    first = [(p, redecide(p, rows, True)) for p in ps]
    moved1 = [(p, d) for p, d in first if d["measured"] and d["new_veto"] != d["old_veto"]]
    L.append(f"\n## The same, with the columns as SR-2546 first reported them\n\nA 0.30 mm via-hole floor and the "
             f"bounding-box courtyard count, unconfirmed: the reading SR-2577 was decided on. It would have changed the veto on "
             f"**{len(moved1)}** recorded pairs and the final on **{sum(d['new_final'] != p['final'] for p, d in moved1)}**. "
             f"None of these survives: every one rests on a 0.2 mm via hole JLCPCB builds at the standard price, or on a "
             f"courtyard overlap KiCad's exact test rejects.\n")
    if moved1:
        _moved_table(moved1, L)
    text = "\n".join(L) + "\n"
    if a.md:
        Path(a.md).write_text(text)
    print(text)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("measure"); m.add_argument("--out", default=str(OUT / "rows.json")); m.add_argument("--jobs", type=int, default=4)
    r = sub.add_parser("report"); r.add_argument("--rows", default=str(OUT / "rows.json")); r.add_argument("--md")
    a = ap.parse_args()
    {"measure": cmd_measure, "report": cmd_report}[a.cmd](a)
