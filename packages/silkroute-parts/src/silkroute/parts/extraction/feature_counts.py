"""SR-2685 — the datasheet's device-feature COUNTS, read beside the pin table.

ST prints a "device features and peripheral counts" table (Table 2) with one
column per ordering code: STM32L412T8 has USART 2, LPUART 1, I2C 2, SPI 1;
STM32L431Cx has SDMMC "No". SR-2668's completeness drop
(:mod:`.package_instances`) cannot see an instance the package lacks whose
signals ARE all bonded out; the count is the only evidence that can.

The count is a NUMBER, never a name: the L412-T column says I2C 2, and the two
are I2C1 and I2C3, not the first two. So a count can

* **confirm** a kind — the complete instances match it;
* **veto** a completeness drop — the complete instances fall short of it, so a
  half-bonded instance may be real (:func:`drop_absent_instances` keeps it);
* **zero** a kind — ``0`` / "No" drops every instance of it, by name of the
  extracted instances only;
* flag a kind **ambiguous** — MORE instances are fully bonded out than the
  count allows, so at least one of them is absent and nothing says which.
  Nothing is dropped and nothing is named beyond the instances the AF table
  itself printed; the finding goes into the table's ``count_findings`` and
  notes, and ``check_pinmux`` names it on every row it touches.

This module never derives an instance name from a count: every instance it
reports comes from the extracted entries.

Only kinds with a completeness rule (:data:`~.package_instances.KIND_RULES`)
take a count from the table — the timer rows are per CLASS ("General purpose 2
(16-bit)"), and a count of 0 drops every instance of its kind, so a kind the
drop cannot reason about is not given one.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

from silkroute.parts.extraction.package_instances import (
    KIND_RULES,
    _complete,
    _kind_key,
    instance_of,
)

__all__ = ["check_counts", "counts_from_rows", "is_feature_count_page"]

# "Table 2. STM32L412xx family device features and peripheral counts" — the
# table's own caption (a prose cross-reference spells it "Table 2:" and is not
# matched); a list-of-tables entry carries a dot leader and a page number.
_CAPTION = re.compile(r"Table\s+\d+\.\s+[^\n]{0,120}?peripheral\s+counts", re.IGNORECASE)
_LEADER = re.compile(r"peripheral\s+counts\s*(?:\.\s*){4,}\d", re.IGNORECASE)
MAX_FEATURE_PAGES = 4


def is_feature_count_page(text: str) -> bool:
    """A page holding (part of) the device-feature count table — its caption,
    and not the list-of-tables line that names it."""
    return bool(_CAPTION.search(text or "")) and not _LEADER.search(text or "")


def counts_from_rows(rows: Iterable) -> tuple[dict[str, int], list[str]]:
    """``({kind: count}, notes)`` from the extraction's ``peripheral_counts``
    rows (``{kind, count}`` dicts or models). Kinds without a completeness
    rule, negative counts, and a kind given two different counts are left
    out and named in ``notes``."""
    out: dict[str, int] = {}
    notes: list[str] = []
    clash: set[str] = set()
    for r in rows or []:
        kind = r.get("kind") if isinstance(r, dict) else getattr(r, "kind", None)
        n = r.get("count") if isinstance(r, dict) else getattr(r, "count", None)
        key = _kind_key(str(kind or ""))
        if not isinstance(n, int) or isinstance(n, bool) or n < 0:
            notes.append(f"feature count {kind!r}={n!r} ignored: not a count")
            continue
        if key not in KIND_RULES:
            notes.append(f"feature count {kind!r}={n} ignored: no completeness "
                         f"rule for that kind")
            continue
        if key in out and out[key] != n:
            clash.add(key)
        out.setdefault(key, n)
    for key in sorted(clash):
        out.pop(key)
        notes.append(f"feature count {key} ignored: the extraction gave it two "
                     f"different counts")
    return out, notes


def check_counts(entries: Iterable[dict], counts: dict[str, int]) -> list[dict]:
    """One record per counted kind, after the drop:
    ``{kind, count, complete, incomplete, verdict, reason}`` where
    ``verdict`` is ``confirmed`` | ``zero`` | ``short`` | ``ambiguous``.
    ``complete`` / ``incomplete`` name only instances found in ``entries``."""
    signals: dict[str, set[str]] = {}
    kind_of: dict[str, str] = {}
    for e in entries:
        for fn in e.get("functions") or []:
            for part in re.split(r"\s*/\s*", fn):
                hit = instance_of(part)
                if hit:
                    signals.setdefault(hit[1], set()).add(hit[2])
                    kind_of[hit[1]] = hit[0]
    out = []
    for kind, n in sorted(counts.items()):
        insts = sorted(i for i, k in kind_of.items() if k == kind)
        complete = [i for i in insts if _complete(kind, signals[i])]
        incomplete = [i for i in insts if i not in complete]
        if n == 0:
            verdict, why = "zero", (
                f"the device feature table gives {kind} 0 for this part"
                + (f", yet {', '.join(insts)} remain" if insts else ""))
        elif len(complete) > n:
            verdict, why = "ambiguous", (
                f"the device feature table gives {kind} {n} for this part, but "
                f"{len(complete)} are fully bonded out ({', '.join(complete)}): "
                f"{len(complete) - n} of them {'is' if len(complete) - n == 1 else 'are'} "
                f"absent and the table does not say which — every one of them is unverified")
        elif len(complete) < n:
            verdict, why = "short", (
                f"the device feature table gives {kind} {n} for this part, but only "
                f"{len(complete)} are fully bonded out"
                + (f" ({', '.join(complete)})" if complete else "")
                + (f"; {', '.join(incomplete)} kept although partly bonded"
                   if incomplete else ""))
        else:
            verdict, why = "confirmed", (
                f"the device feature table's {kind} {n} matches "
                f"{', '.join(complete)}")
        out.append({"kind": kind, "count": n, "complete": complete,
                    "incomplete": incomplete, "verdict": verdict, "reason": why})
    return out
