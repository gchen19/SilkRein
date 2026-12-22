"""SR-2460 — an AUTHORED sheet is split only when sch_gd's own drawing of it crowds.

The real-estate planner (``sch/cluster_sheet_planner``) sizes its split on the legacy
``Cluster.pack`` probe, which measures nothing sch_gd draws (SR-2407). On a spec whose
author put every part on a named sheet (two or more sheets) that probe still proposes
the pages, but it no longer decides: each authored sheet the planner would split is
first laid out WHOLE by sch_gd — the same ``build_multi_sheet_project`` call the build
makes, into a scratch directory — and scored in the ``eyeball`` lens. The sheet is
split into the planner's pages only when that drawing carries at least
:data:`LABEL_COLLISION_THRESHOLD` label collisions; otherwise the author's sheet ships
whole. The author's partition stays the outer one either way: pages are carved within
an authored sheet, never across two.

Measured on main dc4edb2f (2026-11-25), every spec in the repo that authors two or more
sheets and still builds (rp2040_min, rp2040_flash_gpio, the four ``cross_sheet``
fixtures, two_stage_divider). The planner proposes a split on three distinct authored
sheets; label collisions on the whole drawing (budgeted / default build), and blind
Opus in both orders on whole vs the planner's pages, the same verdicts on both builds
(``experiments/authoring_ab_1792/judging/density_2460/``):

    flash_debug (10 parts)   17 / 17 (15 / 15 on rp2040_flash_gpio)   pages win  (LL)
    usb_power   (11 parts)   12 / 12                                  pages win  (LL)
    mcu         (17 parts)    1 / 0                                   WHOLE wins (RR)

The other candidates the issue named do not separate them: every sheet, whole or split,
fits A4 at ``paper="auto"``; the production-lens count ranks mcu densest (51 SOFT, pin
text keepouts with no ink under them); the eyeball HARD count reads 0 on usb_power.
Three sheets is a thin corpus: the threshold sits in a 1-to-12 gap, it is not fitted
to a boundary, and a spec that lands inside the gap has no judged answer yet.

Cost: one extra sch_gd layout of the project with its authored sheets whole, paid only
by a spec that authors >= 2 sheets AND whose planner proposes a split. Every other build
never reaches this module's emit. A REBUILD does not search again (#456): the scratch
layout starts from the run records beside the build's own sheets (``sheet_reuse``), so a
sheet whose schematic inputs are unchanged is redrawn from its recorded lever combo —
the same bytes, so the same count — and ``density["schematic_reuse"]`` says which were.
``auto_split="force"`` applies the planner's pages
without the measurement (the behaviour before SR-2460); ``auto_split=False`` keeps every
authored sheet whole, as before.
"""
from __future__ import annotations

import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from silkroute.core.unrun_check import TOOL_FAILURES, mark
from silkroute.schematic.authoring.sch import sheet_reuse

#: Label collisions (see :func:`label_collisions`) on the whole authored sheet at or
#: above which the planner's pages replace it. Pre-registered on SR-2460 before the head
#: was built; the measured sheets sit at 1 (keep) and 12 / 15-17 (split).
LABEL_COLLISION_THRESHOLD = 6

#: Non-``label_``-prefixed kinds that are a label colliding with something.
_EXTRA_LABEL_KINDS = frozenset({"wire_across_label_flag", "same_net_label_overlap"})
_COUNTED_TIERS = ("lethal", "hard", "soft")
SIGNAL = "label_collisions"
LENS = "eyeball"


def check_auto_split(mode):
    """``auto_split`` as ``True`` / ``False`` / ``"force"``; ``ValueError`` on any other
    string (a typo must not silently mean "on")."""
    if isinstance(mode, str):
        if mode != "force":
            msg = f"auto_split must be True, False or 'force'; got {mode!r}"
            raise ValueError(msg)
        return mode
    return bool(mode)


def is_label_collision(kind: str) -> bool:
    """A scorer ``kind`` that is a net label drawn into, over or across something."""
    return kind.startswith("label_") or kind in _EXTRA_LABEL_KINDS


def label_collisions(sch_path: Path | str) -> dict:
    """``{count, kinds}`` — the eyeball-lens LETHAL / HARD / SOFT violations on one
    emitted sheet whose kind :func:`is_label_collision`. Raises ``RuntimeError`` when
    the sheet cannot be scored (the caller falls back to the planner's split)."""
    from silkroute.schematic.schematic_inspect import score_schematic_report
    # composition=False: the report-only block (#158) is not read here, and the
    # build path should not pay for it.
    report = score_schematic_report(str(sch_path), lens=LENS, resolve_item_names=False,
                                    composition=False)
    if not report.get("ok"):
        msg = f"cannot score {sch_path}: {report.get('error')}"
        raise RuntimeError(msg)
    kinds: dict[str, int] = {}
    for tier in _COUNTED_TIERS:
        for v in report["violations"].get(tier, []):
            if is_label_collision(v["kind"]):
                kinds[v["kind"]] = kinds.get(v["kind"], 0) + 1
    return {"count": sum(kinds.values()), "kinds": dict(sorted(kinds.items()))}


def authored_sheet_of(parts) -> dict[str, str] | None:
    """``{ref: sheet}`` when the author put EVERY part on a named sheet and named at
    least two; ``None`` otherwise (a flat spec, a single authored sheet, a partial
    declaration — none of them is an authored partition this gate rules on)."""
    sheet_of = {p.ref: p.sheet for p in parts}
    if not sheet_of or None in sheet_of.values() or len(set(sheet_of.values())) < 2:
        return None
    return sheet_of


def split_candidates(info: dict, authored: dict[str, str]) -> dict[str, list[str]]:
    """The authored sheets the planner split: ``{authored sheet: [its pages]}``."""
    names = set(authored.values())
    return {orig: list(pages) for orig, pages in info["split_report"].items()
            if orig in names and len(pages) > 1}


def with_sheets_whole(circuit, authored: dict[str, str], sheets):
    """``circuit`` with every part of the named authored ``sheets`` back on its sheet."""
    sheets = set(sheets)
    parts = [replace(p, sheet=authored[p.ref]) if authored.get(p.ref) in sheets else p
             for p in circuit.parts]
    return replace(circuit, parts=parts)


def _rewrite_report(info: dict, kept: set[str], authored: dict[str, str]) -> None:
    """Make ``split_report`` / ``pages`` describe the build: a kept sheet is one page."""
    pages = [pg for pg in info["pages"] if pg["from"] not in kept]
    for name in sorted(kept):
        info["split_report"][name] = [name]
        refs = sorted(r for r, s in authored.items() if s == name)
        pages.append({"sheet": name, "from": name, "part_count": len(refs), "refs": refs})
    info["pages"] = pages


def _report_probe_bounds(result: dict, density: dict, info: dict) -> None:
    """SR-3114: a probe drawing that stopped on a work bound was measured as it stood."""
    from silkroute.schematic.authoring.sch_gd import work_bound
    block = work_bound.merged({r["name"]: r.get("work_bound") or {}
                               for r in result.get("sub_sheets", ())})
    if block["hits"]:
        density["work_bound_hits"] = block["hits"]
        info["warnings"] += [f"auto-split probe: {w}" for w in work_bound.warnings(block)]


def _emit_probe(emit_whole: Callable, circuit, tmp: Path, records: Path | None) -> dict:
    """``emit_whole`` into ``tmp``, from the run records in ``records`` (#456)."""
    if records is not None:
        sheet_reuse.carry_runs(records, tmp)
    return emit_whole(circuit, tmp)


def gate_authored_splits(circuit, info: dict, authored: dict[str, str] | None, *,
                         mode, emit_whole: Callable, records: Path | None = None) -> tuple:
    """Decide, per authored sheet the planner split, whether the split ships.

    ``circuit`` / ``info`` are ``_plan_sheets``' planned circuit and ``auto_split``
    report; ``authored`` is :func:`authored_sheet_of` on the spec's own parts; ``mode``
    is the caller's ``auto_split``; ``emit_whole(circuit, out_dir)`` emits a
    hierarchical schematic exactly as the build will and returns its result (the
    ``sub_sheets`` rows carry each sheet's ``path``). Returns ``(circuit, info)``:
    untouched when the gate has nothing to rule on, otherwise the circuit with the
    uncrowded sheets whole and ``info["density"]`` saying what was measured::

        {"signal": "label_collisions", "lens": "eyeball", "threshold": 6,
         "probe_seconds": 41.2,
         "sheets": {"mcu": {"label_collisions": 1, "kinds": {...},
                            "decision": "kept_whole", "planner_pages": [...]}, ...}}

    A probe that fails leaves the planner's split in place (the behaviour before
    SR-2460) and reports ``{"error": ...}`` plus a warning — the build is not refused
    over a measurement.

    ``records`` is the build's output directory, where the sheets' reuse records are
    (#456): the probe reads them, and leaves there the record of a sheet that is then
    split, which the build itself never draws whole.

    #364: when ``info`` carries ``split_policy`` (the spec has a ``sheets`` block) the
    per-sheet policy replaces ``mode``: only the sheets whose policy is ``auto`` are
    measured; a ``force`` sheet keeps its pages, a ``never`` sheet was never split.
    """
    policy = info.get("split_policy")         # #364: a ``sheets`` block's per-sheet split
    if authored is None or (policy is None and (mode is not True or not info.get("applied"))):
        return circuit, info
    candidates = split_candidates(info, authored)
    if policy is not None:                    # only the ``auto`` sheets are measured
        candidates = {k: v for k, v in candidates.items() if policy.get(k) == "auto"}
    if not candidates:
        return circuit, info
    info = {**info, "split_report": dict(info["split_report"]),
            "warnings": list(info["warnings"])}
    density: dict = {"signal": SIGNAL, "lens": LENS, "threshold": LABEL_COLLISION_THRESHOLD}
    info["density"] = density
    t0 = time.monotonic()
    try:
        with tempfile.TemporaryDirectory(prefix="authored_split_probe_") as tmp:
            result = _emit_probe(emit_whole, with_sheets_whole(circuit, authored, candidates),
                                 Path(tmp), records)
            path_of = {s["name"]: s["path"] for s in result["sub_sheets"]}
            measured = {name: label_collisions(path_of[name]) for name in sorted(candidates)}
            if records is not None:
                sheet_reuse.carry_runs(tmp, records, sheets={
                    n for n, m in measured.items() if m["count"] >= LABEL_COLLISION_THRESHOLD})
    except Exception as exc:   # a failed measurement must not refuse the build
        density["error"] = f"{type(exc).__name__}: {exc}"
        info["warnings"].append(
            f"auto-split: could not measure the authored sheets {sorted(candidates)} whole "
            f"({density['error']}); the planner's pages were applied unmeasured.")
        info["warnings"] += mark(density, exc, expected=TOOL_FAILURES,
                                 what="auto-split density probe")
        return circuit, info
    density["probe_seconds"] = round(time.monotonic() - t0, 1)
    if (how := sheet_reuse.summary(result["sub_sheets"])):
        density["schematic_reuse"] = how["sheets"]
    _report_probe_bounds(result, density, info)
    kept: set[str] = set()
    density["sheets"] = {}
    for name, m in measured.items():
        split = m["count"] >= LABEL_COLLISION_THRESHOLD
        if not split:
            kept.add(name)
        density["sheets"][name] = {
            SIGNAL: m["count"], "kinds": m["kinds"],
            "decision": "split" if split else "kept_whole",
            "planner_pages": candidates[name]}
        print(f"[auto-split] authored sheet {name!r}: {m['count']} label collision(s) whole "
              f"(threshold {LABEL_COLLISION_THRESHOLD}) -> "
              f"{'split into ' + str(candidates[name]) if split else 'kept whole'}",
              file=sys.stderr)
    if kept:
        circuit = with_sheets_whole(circuit, authored, kept)
        _rewrite_report(info, kept, authored)
    return circuit, info
