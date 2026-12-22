"""#364 — the per-sheet ``split`` of a spec's ``sheets`` block, applied to the plan.

``build_project(auto_split=…)`` is one policy for the whole project. A ``sheets``
block can state one per authored sheet, and the sheet's own value wins::

    "sheets": [{"name": "power", "split": "never"}, {"name": "mcu", "split": "auto"}]

* ``auto`` — the planner proposes pages and :mod:`.authored_split_gate` decides on
  sch_gd's own drawing of the sheet whole (SR-2460);
* ``never`` — the authored sheet ships whole;
* ``force`` — the planner's pages ship without the measurement;
* omitted — the project's ``auto_split``: ``True`` is ``auto``, ``False`` ``never``,
  ``"force"`` ``force``.

A spec that authors ONE sheet keeps it whole unless its entry says ``force``: the
SR-2460 measurement draws a hierarchy, which a one-sheet design does not have, and
SR-338's "a single authored sheet is never split" is what ``auto`` means there.

:func:`apply_sheet_policies` runs at the end of ``_plan_sheets``, after the planner
(which always runs, as a dry run when it is not applied): each part takes its
planned page when its authored sheet's policy is not ``never`` and its authored
sheet otherwise, and ``auto_split`` is rewritten to describe that build —
``split_report`` / ``pages`` say one page for a sheet kept whole, ``split_policy``
names each sheet's policy, and the gate rules only on the ``auto`` sheets. A spec
without the block comes back untouched.
"""
from __future__ import annotations

import sys
from dataclasses import replace

_MODE_POLICY = {True: "auto", False: "never", "force": "force"}


def sheet_policies(sheets, mode) -> dict[str, str]:
    """``{sheet: auto | never | force}`` — each entry's ``split``, else ``mode``'s."""
    default = _MODE_POLICY[mode if isinstance(mode, str) else bool(mode)]
    policy = {s.name: s.split or default for s in sheets}
    if len(sheets) == 1 and policy[sheets[0].name] != "force":
        policy[sheets[0].name] = "never"          # see the module docstring
    return policy


def _pages(circuit, split_report: dict) -> list[dict]:
    by_sheet: dict = {}
    for p in circuit.parts:
        by_sheet.setdefault(p.sheet, set()).add(p.ref)
    return [{"sheet": name, "from": orig, "part_count": len(by_sheet.get(name, ())),
             "refs": sorted(by_sheet.get(name, ()))}
            for orig, names in split_report.items() for name in names]


def apply_sheet_policies(authored, planned, current, info: dict, mode) -> tuple:
    """``(circuit, info)`` for the build the ``sheets`` block asks for.

    ``authored`` is the circuit the planner was given, ``planned`` what it returned,
    ``current`` what ``_plan_sheets`` would ship without the block (``authored`` or
    ``planned``, the board re-attached) and ``info`` its ``auto_split`` report."""
    sheets = getattr(authored, "sheets", None)
    if not sheets:
        return current, info
    policy = sheet_policies(sheets, mode)
    paged = {name for name, pol in policy.items() if pol != "never"}
    parts = [pl if a.sheet in paged else a
             for a, pl in zip(authored.parts, planned.parts, strict=True)]
    circuit = replace(current, parts=parts, sheets=sheets)
    split_report = {orig: (list(names) if orig in paged else [orig])
                    for orig, names in info["split_report"].items()}
    proposed = {orig: names for orig, names in info["split_report"].items() if len(names) > 1}
    warnings = [w for w in info["warnings"]
                if not any(f"sheet {o!r} overflows" in w for o in paged)]
    for name in sorted(set(proposed) - paged):
        msg = (f"sheets: {name!r} kept whole (split: never) although the planner "
               f"proposed {proposed[name]}")
        warnings.append(msg)
    for name in sorted(set(proposed) & paged):
        print(f"[auto-split] sheet {name!r} ({policy[name]}) -> {proposed[name]}",
              file=sys.stderr)
    applied = bool(paged)
    info = {**info, "applied": applied, "split_report": split_report,
            "pages": _pages(circuit, split_report), "warnings": warnings,
            "split_policy": policy,
            "skipped_reason": None if applied else (info["skipped_reason"]
                                                    or "sheets[].split=never")}
    return circuit, info
