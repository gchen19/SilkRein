"""Grade the rows of ``scoreboard.py`` and compare two runs (prototype).

    python report.py table rows.jsonl                # how many sheets are usable, and why not
    python report.py compare base.jsonl head.jsonl   # what got worse, sheet by sheet

The rows hold what was measured; every judgement is in the block below, so a changed definition
regrades old rows without drawing anything. DRAFT: the repository owner has not agreed to it.
"""
from __future__ import annotations

import argparse
import collections
import json
from pathlib import Path

# --- the definition of a usable sheet: DRAFT 1 ---------------------------------------------------
#: Owner rules, read off the file, that a usable sheet keeps where they apply.
MUST_RULES = ("O1", "O3", "O5", "O17", "O18", "O19")
#: Counts that must be zero: two nets drawn on one line read as joined.
ZERO = ("wire_overlap",)
#: Counts that a person looks at. The scorer takes the arrows of an LED for its body, so a wire
#: that only reaches the LED's pin is counted: 3 of the 3 sheets looked at were such false alarms.
SHOWN = ("wire_body",)
#: Overlaps of text and symbols, all kinds together.
OVERLAPS = ("text_body", "text_text", "wire_text", "body_body")
MAX_OVERLAPS = 2


def crossing_limits(joined_pins: int) -> tuple[float, float]:
    """``(usable up to, not usable above)``; a person looks at what lies between."""
    return max(3, joined_pins / 10), max(3, joined_pins / 4)


#: What a change that means nothing does (``invariance.py``, 48 circuits): another order of the parts
#: and nets, or other signal names, moved the crossings of a drawing by up to 5, and by 2.2 (root mean
#: square over the sheets that came out different). On circuits with fewer joined pins than this it
#: was 0.6, and the order alone changed none. So only on the dense ones is a small rise set apart.
DENSE = 39
SMALL_RISE = 5
SPREAD = {True: 2.2, False: 0.6}  # dense or not
# -------------------------------------------------------------------------------------------------


def grade(joined_pins: int, limits: dict | None, rules: dict, netlist=True, erc_new=0) -> tuple:
    """``("usable" | "look" | "not usable" | "not assessed", reasons)``."""
    if limits is None or netlist is None or erc_new is None:
        return "not assessed", ["could not be measured"]
    bad = [] if netlist else ["netlist"]
    bad += ["ERC error"] if erc_new else []
    bad += [k for k in ZERO if limits[k]]
    bad += [f"{r} missed" for r in MUST_RULES if rules.get(r) == "missed"]
    if sum(limits[k] for k in OVERLAPS) > MAX_OVERLAPS:
        bad.append("overlaps")
    fine, most = crossing_limits(joined_pins)
    if limits["crossings"] > most:
        bad.append("crossings")
    if bad:
        return "not usable", bad
    if blind := [f"{r} unchecked" for r in MUST_RULES if rules.get(r) == "unchecked"]:
        return "not assessed", blind
    seen = [k for k in SHOWN if limits[k]] + (["crossings"] if limits["crossings"] > fine else [])
    return ("look", seen) if seen else ("usable", [])


#: From good to bad.
GRADES = ("usable", "look", "not assessed", "not usable", "fallback", "crashed")


def graded(row: dict) -> tuple:
    if row["drawn_by"] != "rule":
        return row["drawn_by"], [row.get("why", "?")]
    if row.get("cut_short"):
        return "not assessed", ["cut short by the clock"]
    return grade(row["joined_pins"], row["limits"], row["rules"], row["netlist"], row["erc_new"])


def read(path: Path) -> dict:
    return {r["id"]: r for r in map(json.loads, path.read_text().splitlines())}


def _percent(n: int, of: int) -> str:
    return f"{n} ({100 * n / of:.0f} %)" if of else "-"


def table(rows: dict) -> str:
    out = ["| | all | 3-9 parts | 10-15 parts | human drawings |",
           "|---|---|---|---|---|"]
    bands = [list(rows.values()), [r for r in rows.values() if r["parts"] <= 9],
             [r for r in rows.values() if r["parts"] > 9]]
    people = [grade(r["joined_pins"], r["human"]["limits"], r["human"]["rules"])
              for r in rows.values() if "human" in r]
    counts = [collections.Counter(graded(r)[0] for r in band) for band in bands]
    mine = collections.Counter(g for g, _ in people)
    for g in GRADES:
        out.append(f"| {g} | " + " | ".join(
            _percent(c[g], len(b)) for c, b in zip(counts, bands, strict=True))
            + f" | {_percent(mine[g], len(people))} |")
    out.append("")
    for g in GRADES[1:]:
        why = collections.Counter(w for r in rows.values() if graded(r)[0] == g for w in graded(r)[1])
        if why:
            out.append(f"Why {g}: " + ", ".join(f"{k} {n}" for k, n in why.most_common()) + ".")
    out += ["",
            "| rule | met | missed | n/a | unchecked | engine says met, file says missed | human met / missed |",
            "|---|---|---|---|---|---|---|"]
    drawn = [r for r in rows.values() if "rules" in r and not r.get("cut_short")]
    for rule in dict.fromkeys(k for r in drawn for k in (*r["rules"], *r["engine_rules"])):
        file = collections.Counter(r["rules"].get(rule) for r in drawn)
        human = collections.Counter(r["human"]["rules"].get(rule) for r in drawn)
        if rule not in drawn[0]["rules"]:
            own = collections.Counter(r["engine_rules"].get(rule) for r in drawn)
            out.append(f"| {rule} (engine's word only) | {own['met']} | {own['missed']} | "
                       f"{own['n/a']} | {own['undecided']} | - | - |")
            continue
        differ = sum(r["engine_rules"].get(rule) == "met" and r["rules"][rule] == "missed" for r in drawn)
        out.append(f"| {rule} | {file['met']} | {file['missed']} | {file['n/a']} | {file['unchecked']} | "
                   f"{differ if rule in drawn[0]['engine_rules'] else '-'} | {human['met']} / {human['missed']} |")
    out += ["", "| count | engine: sheets / total / worst | human: sheets / total / worst |", "|---|---|---|"]
    for k in ("crossings", *ZERO, *SHOWN, *OVERLAPS):
        sides = []
        for get in (lambda r: r["limits"], lambda r: r["human"]["limits"]):
            v = [get(r)[k] for r in drawn if get(r)]
            sides.append(f"{sum(map(bool, v))} / {sum(v)} / {max(v, default=0)}")
        out.append(f"| {k} | {sides[0]} | {sides[1]} |")
    names = [sum(r[k] for r in side) for side, k in ((drawn, "named_nets"),
             ([r["human"] for r in drawn], "named_nets")) if all(k in r for r in side)]
    out += ["", "Nets joined by name: " + ", the authors' drawings ".join(map(str, names)) + "."]
    if any("repeat" in r for r in rows.values()):
        odd = [r["id"] for r in rows.values() if r.get("repeat") is False]
        out += ["", f"Same bytes when built again: {sum(r.get('repeat') is True for r in rows.values())}"
                f" of {len(rows)}" + (f"; not {', '.join(odd)}" if odd else "")]
    return "\n".join(out)


def worse(old: dict, new: dict) -> list[str]:
    """What is worse on one sheet. A rule that stops applying is told as well as one that is missed."""
    out = []
    if new.get("repeat") is False and old.get("repeat") is not False:
        out.append("two builds now differ")
    was, now = graded(old)[0], graded(new)[0]
    if GRADES.index(now) > GRADES.index(was):
        out.append(f"grade {was} -> {now} ({', '.join(graded(new)[1])})")
    if "limits" not in new:
        return out
    # Before the next return: a sheet that was a fallback has nothing to compare with, and must be right.
    if new["netlist"] is not True:
        out.append("netlist is not the circuit's" if new["netlist"] is False else "netlist not checked")
    if (new["erc_new"] or 0) > (old.get("erc_new") or 0):
        out.append(f"ERC errors {old.get('erc_new')} -> {new['erc_new']}")
    if "limits" not in old:
        return out
    out += [f"{k} no longer measured" for k in ("limits", "erc_new")
            if new[k] is None and old[k] is not None]
    if old["limits"] and new["limits"]:
        out += [f"{k} {old['limits'][k]} -> {v}" for k, v in new["limits"].items() if v > old["limits"][k]]
    # O9 and O11 to O14 have no outside checker: there the engine's own word is all there is.
    for rules, whose in (("rules", ""), ("engine_rules", " (engine's word)")):
        for rule, state in new[rules].items():
            before = old[rules].get(rule)
            if whose and rule in new["rules"] or state in (before, "met"):
                continue
            if state == "missed" or before in ("met", "missed"):
                out.append(f"{rule} {before} -> {state}{whose}")
    return out


def _is_small(old: dict, new: dict, said: list[str]) -> bool:
    """Nothing but a few more crossings on a dense sheet, with whatever that does to its grade."""
    rest = [s for s in said if not s.startswith("grade ")]
    return (len(rest) == 1 and rest[0].startswith("crossings ") and new["joined_pins"] >= DENSE
            and new["limits"]["crossings"] - old["limits"]["crossings"] <= SMALL_RISE
            and set(graded(new)[1]) - set(graded(old)[1]) <= {"crossings"})


def _sums(base: dict, head: dict, both: list[str]) -> list[str]:
    """The totals, and whether the crossings moved beyond chance. A sheet with the same bytes adds
    no chance, so only the sheets that changed widen the band."""
    out = ["usable {} -> {} of {}".format(
        *(sum(graded(run[k])[0] == "usable" for k in both) for run in (base, head)), len(both))]
    drawn = [k for k in both if base[k].get("limits") and head[k].get("limits")]
    was, now = (sum(run[k]["limits"]["crossings"] for k in drawn) for run in (base, head))
    moved = [k for k in drawn if base[k]["sha"] != head[k]["sha"]]
    chance = 2 * sum(SPREAD[base[k]["joined_pins"] >= DENSE] ** 2 for k in moved) ** 0.5
    said = ("within chance" if abs(now - was) <= chance else
            "WORSE beyond chance" if now > was else "better beyond chance")
    out.append(f"crossings {was} -> {now} on the {len(drawn)} sheets both runs drew, of which {len(moved)} "
               f"changed: {said} (+-{chance:.0f})")
    if all("named_nets" in run[k] for k in drawn for run in (base, head)):
        was, now = (sum(run[k]["named_nets"] for k in drawn) for run in (base, head))
        out.append(f"nets joined by name {was} -> {now}: fewer crossings bought with names are no gain")
    return out


def compare(base: dict, head: dict) -> str:
    both = [k for k in base if k in head]
    cut = [k for k in both if base[k].get("cut_short") or head[k].get("cut_short")]
    explain = [f"{k}: only in the {'base' if k in base else 'head'} run" for k in sorted(set(base) ^ set(head))]
    small, better = [], []
    both = [k for k in both if k not in cut]
    for k in both:
        old, new = base[k], head[k]
        if said := worse(old, new):
            (small if _is_small(old, new, said) else explain).append(f"{k}: " + "; ".join(said))
        elif GRADES.index(graded(new)[0]) < GRADES.index(graded(old)[0]):
            better.append(f"{k}: grade {graded(old)[0]} -> {graded(new)[0]}")
    same = sum("sha" in base[k] and base[k]["sha"] == head[k].get("sha") for k in both)
    out = [f"{same} of {len(base)} sheets byte-identical", *_sums(base, head, both)]
    if cut:
        out.append(f"UNRESOLVED, the clock cut the search short, run again: {', '.join(cut)}")
    chance = f"At most {SMALL_RISE} more crossings on a dense sheet, which chance can do"
    for title, lines in (("To explain", explain), (chance, small), ("Better grade", better)):
        out += ["", f"{title} ({len(lines)}):", *lines]
    return "\n".join(out)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("do", choices=("table", "compare"))
    p.add_argument("rows", type=Path, nargs="+")
    a = p.parse_args()
    print(table(read(a.rows[0])) if a.do == "table" else compare(*map(read, a.rows[:2])))


if __name__ == "__main__":
    main()
