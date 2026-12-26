"""Clean or not, and which ladder level a sheet's own report points to (#719 items 1 and 2).

    python taxonomy.py data/level0.jsonl data/owner_rule_human.jsonl > data/taxonomy.jsonl
    python taxonomy.py ... --table          # the tables of README.md

Mechanical, from report fields only (``level0.py`` rows) plus the ERC of the human original
(``owner_compare.py`` rows), so the same input gives the same classes.

**Clean** (the definition fixed before the counts were read):

* ``clean``: drawn; ``netlist_ok``; no ERC error; no *must* rule missed; not ``cut_short``.
* ``clean_vs_human``: the same, but an ERC error counts only beyond the human original's own
  errors of that type (a circuit whose author left an undriven power pin keeps it in any drawing).
* ``usable`` (**post hoc**, added after the counts were read): ``clean_vs_human``, no L1 trigger,
  at most three crossings and no other drawing fault; a *prefer* rule (O2, O14) may be missed.
* ``strict``: ``clean`` and no rule missed at all, nothing ``undecided``, no unknown part, no
  drawing fault (crossing, wire on a glyph, ...), no L1 trigger. This is the issue's "none of
  these".

*Must* rules, after section 4 of the #366 branch's rule-layout review of 2026-12-22 (a rule mapped to a
*must* row): O1 (B1), O3 and O5 (D2), O4 (D6), O6 (C4), O11 (E10), O12 (E8), O13 (the owner's
"rule violations" for a symbol that does not express its part). *Prefer*: O2 (E4), O7 (E6),
O8 (D4), O9, O10, O14 (B2/B3 conventions).

**Triggers** (every one found is listed; a sheet can have several):

* ``fallback``: not drawn (declined, crashed), or ``cut_short``.
* ``L1`` (a fact the spec lacks): ``unknown_parts`` (nothing says what a part is);
  ``undecided`` (O4: the part a capacitor serves, ``decouples``); ``O13`` missed (the symbol does not
  express the part: its pin names or kind are wrong); a box substituted because the pin names
  cannot be read or the symbol is a strip without pin names (the symbol's pins are unknown).
  A box drawn because the symbol's pins are off grid, point at each other or stand against the
  flow is the layout's own repair and no trigger.
* ``L2`` (arrangement with the facts known): any other rule missed (O2, O3, O5, O6, O7, O9,
  O12, O14), a drawing fault, a net joined by name because no wire could be drawn.
* ``other``: netlist not equal to the spec; an ERC error beyond the human original's.
  ``circuit_erc``: ERC errors the human original has too (the circuit's, not the layout's).

**Primary class** of a sheet that is not clean: ``fallback`` if any; else ``L1`` if any L1
trigger (a fact is missing, and the miss it causes may look like arrangement); else ``L2`` if a
trigger of L2 is among the reasons it is not clean; else ``other``; else ``circuit_erc``.
For ``strict`` the same order over the strict reasons.
"""
from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

MUST = frozenset({"O1", "O3", "O4", "O5", "O6", "O11", "O12", "O13"})
L1_BOX = ("cannot be read", "strip_without_pin_names")  # the box of an off-grid or self-facing symbol is the layout's own repair


def _erc_beyond(rule_erc: dict, human_erc: dict | None) -> dict:
    human_erc = human_erc or {}
    return {k: n - human_erc.get(k, 0) for k, n in rule_erc.items() if n > human_erc.get(k, 0)}


def classify(r: dict, human: dict | None) -> dict:
    out = {"id": r["id"], "parts": r["parts"],
           "band": "3-9" if r["parts"] <= 9 else "10-15" if r["parts"] <= 15 else "16-40"}
    trig = collections.defaultdict(list)
    if r["result"] != "drawn":
        trig["fallback"].append(r["result"] + ": " + str(r.get("why"))[:80])
        out.update(clean=False, clean_vs_human=False, usable=False, strict=False,
                   triggers=dict(trig), primary="fallback", primary_vs_human="fallback",
                   primary_usable="fallback", primary_strict="fallback")
        return out
    if r.get("cut_short"):
        trig["fallback"].append("cut_short:" + r["cut_short"])
    if r.get("unknown_parts"):
        trig["L1"].append(f"unknown_parts:{r['unknown_parts']}")
    if r.get("undecided"):
        trig["L1"].append("undecided:" + "; ".join(r["undecided"])[:80])
    for ref, why in (r.get("boxes") or {}).items():
        if any(w in why for w in L1_BOX):
            trig["L1"].append(f"box:{ref}:{why}")
    missed = list(r.get("missed") or ())
    if "O13" in missed:
        trig["L1"].append("missed:O13")
    for m in missed:
        if m != "O13":
            trig["L2"].append("missed:" + m)
    for k, n in (r.get("faults") or {}).items():
        trig["L2"].append(f"fault:{k}:{n}")
    if (r.get("extra") or {}).get("joined_by_name"):
        trig["L2"].append("joined_by_name")
    if not r.get("netlist_ok"):
        trig["other"].append("netlist")
    human_erc = (human or {}).get("erc") if human else None
    beyond = _erc_beyond(r.get("erc") or {}, human_erc)
    if beyond:
        trig["other"].append("erc_beyond_human:" + ",".join(sorted(beyond)))
    if r.get("erc") and not beyond:
        trig["circuit_erc"].append(",".join(sorted(r["erc"])))
    must_missed = [m for m in missed if m in MUST]
    base = bool(r.get("netlist_ok")) and not r.get("cut_short") and not must_missed
    out["clean"] = base and not r.get("erc")
    out["clean_vs_human"] = base and not beyond
    out["strict"] = out["clean"] and not missed and not r.get("undecided") \
        and not r.get("unknown_parts") and not any((r.get("faults") or {}).values()) \
        and not trig.get("L1")
    f = r.get("faults") or {}
    drawing_bad = f.get("crossing", 0) > 3 or any(n for k, n in f.items() if k != "crossing")
    out["usable"] = out["clean_vs_human"] and not trig.get("L1") and not drawing_bad
    out["must_missed"] = must_missed
    out["triggers"] = dict(trig)

    def primary(reasons_l2: bool, erc_counts: bool) -> str:
        if trig.get("fallback"):
            return "fallback"
        if trig.get("L1"):
            return "L1"
        if reasons_l2:
            return "L2"
        if trig.get("other"):
            return "other"
        return "circuit_erc" if erc_counts else "?"
    must_l2 = any(t.split(":")[1] in MUST for t in trig.get("L2", ()) if t.startswith("missed:"))
    out["primary"] = None if out["clean"] else primary(must_l2, bool(r.get("erc")))
    out["primary_vs_human"] = None if out["clean_vs_human"] else primary(must_l2, False)
    out["primary_usable"] = None if out["usable"] else primary(must_l2 or drawing_bad, False)
    out["primary_strict"] = None if out["strict"] else primary(bool(trig.get("L2")), bool(r.get("erc")))
    return out


def table(rows: list[dict]) -> str:
    lines = []
    bands = ("3-9", "10-15")
    lines.append("| definition | all 150 | 3-9 parts | 10-15 parts |")
    lines.append("|---|---|---|---|")
    for key in ("clean", "clean_vs_human", "usable", "strict"):
        cells = [f"{sum(r[key] for r in rows)}/{len(rows)}"]
        for b in bands:
            sub = [r for r in rows if r["band"] == b]
            cells.append(f"{sum(r[key] for r in sub)}/{len(sub)}")
        lines.append(f"| {key} | " + " | ".join(cells) + " |")
    lines.append("")
    lines.append("| not clean under | " + " | ".join(f"{k}: all / 3-9 / 10-15" for k in ("fallback", "L1", "L2", "other", "circuit_erc")) + " | examples |")
    lines.append("|---|" + "---|" * 6)
    for key in ("primary", "primary_vs_human", "primary_usable", "primary_strict"):
        cells = []
        for k in ("fallback", "L1", "L2", "other", "circuit_erc"):
            n = [sum(1 for r in rows if r[key] == k and (b is None or r["band"] == b)) for b in (None, *bands)]
            cells.append(" / ".join(map(str, n)))
        ex = "; ".join(f"{k}: " + " ".join([r["id"] for r in rows if r[key] == k][:3])
                       for k in ("fallback", "L1", "L2", "other", "circuit_erc") if any(r[key] == k for r in rows))
        lines.append(f"| {key.replace('primary_', '').replace('primary', 'clean')} | " + " | ".join(cells) + f" | {ex} |")
    def code(t):
        head, *rest = t.split(":")
        if head == "box":
            return "box:" + next((w for w in L1_BOX if w in t), "?")
        return f"{head}:{rest[0]}" if head in ("missed", "fault") else head
    trig = collections.Counter(code(t) for r in rows for k, v in r["triggers"].items()
                               if k != "circuit_erc" for t in set(v))
    trig["circuit_erc"] = sum(1 for r in rows if r["triggers"].get("circuit_erc"))
    lines.append("")
    lines.append("triggers: " + ", ".join(f"{k} {n}" for k, n in trig.most_common()))
    return "\n".join(lines)


def main() -> None:
    level0 = [json.loads(x) for x in Path(sys.argv[1]).read_text().splitlines()]
    human = {}
    if len(sys.argv) > 2 and not sys.argv[2].startswith("--"):
        for x in Path(sys.argv[2]).read_text().splitlines():
            row = json.loads(x)
            human[row["id"]] = row.get("human")
    rows = [classify(r, human.get(r["id"])) for r in level0]
    if "--table" in sys.argv:
        print(table(rows))
    else:
        for row in rows:
            print(json.dumps(row))


if __name__ == "__main__":
    main()
