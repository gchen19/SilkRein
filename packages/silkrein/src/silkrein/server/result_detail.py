"""The summary form of the large tool results (#165).

An agent pays for every byte a tool returns. Five tools return tens of
kilobytes on a 17-part board, most of it lists the verdict does not need:
every unconnected item with its pads and uuids, both DRC reports of a route,
per-segment copper paths, ten full stackup candidates, per-sheet diagnostics.

The knob is ``max_rows``, the one ``report_board_craft`` and
``report_bga_escape`` already have, with their meaning: ``0`` (the default
of every tool but ``verify``, whose default is ``VERIFY_DEFAULT_ROWS``)
returns the complete result, unchanged; ``max_rows > 0`` returns the summary
form. In the summary form of every tool:

* each list named in the tool's table is cut to its first ``max_rows`` items
  and ``truncated`` maps its path to the number it held;
* a DRC / ERC report gains ``counts``: the totals by type, severity and net,
  taken before the cut;
* blocks that only explain the verdict are left out and named in ``omitted``
  (``a[].b`` = that key of every item, ``a.*`` = the keys of ``a`` that are not there);
* ``full_report`` maps a label to the JSON file that holds everything. kicad-cli
  already writes its reports; for the other tools the complete result is
  written beside the tool's own output (``{"not_written": reason}`` where
  that directory cannot be written). A tool with no place to write
  (``recommend_stackup``) returns ``{}`` there: call it again with
  ``max_rows=0``.

A warning, a verdict or a count is never cut.

The marker's key and how a reader takes a count from it are in
``silkrein.core.result_marker``; ``record_trace_check`` reads ``.len()`` of
a cut list through it (#208).

Two blocks were the same object emitted twice. ``dedupe_power_rails`` and
``dedupe_build`` take the second copy out of the tool result whatever
``max_rows`` is; each says where the kept copy is.

The per-tool table for a caller is in ``kicad_mcp/docs/mcp_deployment.md``.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from silkrein.core.result_marker import TRUNCATED
from silkrein.server import json_types

#: the name of the knob, on every tool that has a summary form
KNOB = "max_rows"

#: in the checks of #874, beside ``truncated``: path of a cut list -> rows not shown
LEFT_OUT = "rows_left_out"

#: ``verify`` alone returns the summary form by default (owner decision on
#: #165): its full reports are files kicad-cli writes anyway. 5 is the cap
#: PR #177 measured (21.6 KB -> 5.6 KB on the 17-part fixture). Every other
#: tool defaults to 0, the complete result.
VERIFY_DEFAULT_ROWS = 5

_NET_IN_ITEM = re.compile(r"\[([^\]]+)\]")
_REPORT_LISTS = ("violations", "unconnected_items", "schematic_parity")


def _walk(obj, pattern: str, path: str = ""):
    """Yield ``(container, key, path)`` for each place ``pattern`` names.

    ``a.b`` descends keys; ``a[]`` visits every item of a list, or every value
    of a dict. A part of the pattern the result does not have is skipped.
    """
    head, _, rest = pattern.partition(".")
    each = head.endswith("[]")
    key = head[:-2] if each else head
    if not isinstance(obj, dict) or key not in obj:
        return
    here = f"{path}.{key}" if path else key
    if not each:
        if rest:
            yield from _walk(obj[key], rest, here)
        else:
            yield obj, key, here
        return
    child = obj[key]
    items = child.items() if isinstance(child, dict) else enumerate(child or ())
    for idx, item in items:
        where = f"{here}.{idx}" if isinstance(child, dict) else f"{here}[{idx}]"
        if rest:
            yield from _walk(item, rest, where)


def _cut(result: dict, patterns, max_rows: int, truncated: dict) -> None:
    """Cut every list ``patterns`` name to ``max_rows`` items, recording totals."""
    for pattern in patterns:
        for container, key, path in list(_walk(result, pattern)):
            rows = container[key]
            if isinstance(rows, list) and len(rows) > max_rows:
                truncated[path] = len(rows)
                container[key] = rows[:max_rows]


def _drop(result: dict, patterns, omitted: list) -> None:
    """Remove every key ``patterns`` name; a pattern that removed one is recorded."""
    for pattern in patterns:
        hits = list(_walk(result, pattern))
        for container, key, _path in hits:
            del container[key]
        if hits:
            omitted.append(pattern)


def _rows_count(rows: list) -> dict:
    """``{total, by_type, by_severity}`` of a list of kicad-cli report rows, and
    ``by_net`` where the rows name nets (``Pad 1 [VBUS] of C1``)."""
    out: dict = {"total": len(rows)}
    by_type = Counter(r.get("type") for r in rows if isinstance(r, dict) and r.get("type"))
    by_sev = Counter(r.get("severity") for r in rows
                     if isinstance(r, dict) and r.get("severity"))
    nets: Counter = Counter()
    for r in rows:
        items = r.get("items", ()) if isinstance(r, dict) else ()
        seen = {m.group(1) for it in items if isinstance(it, dict)
                for m in [_NET_IN_ITEM.search(str(it.get("description", "")))] if m}
        nets.update(seen)
    if by_type:
        out["by_type"] = dict(by_type)
    if by_sev:
        out["by_severity"] = dict(by_sev)
    if nets:
        out["by_net"] = dict(nets)
    return out


def summarize_report(report, max_rows: int, truncated: dict, path: str):
    """The summary form of one kicad-cli DRC or ERC JSON report.

    Returns a new dict; ``report`` is not changed. ``counts`` is taken from the
    complete lists. ``ignored_checks`` keeps its keys and loses the prose.
    """
    if not isinstance(report, dict):
        return report
    out = dict(report)
    counts: dict = {}
    for key in _REPORT_LISTS:
        rows = out.get(key)
        if isinstance(rows, list):
            counts[key] = _rows_count(rows)
            if len(rows) > max_rows:
                truncated[f"{path}.{key}"] = len(rows)
                out[key] = rows[:max_rows]
    sheets = out.get("sheets")
    if isinstance(sheets, list):                        # ERC: violations per sheet
        every = [v for s in sheets for v in s.get("violations", ())]
        counts["violations"] = _rows_count(every)
        cut = []
        for i, sheet in enumerate(sheets):
            rows = sheet.get("violations") or []
            if len(rows) > max_rows:
                truncated[f"{path}.sheets[{i}].violations"] = len(rows)
                cut.append({**sheet, "violations": rows[:max_rows]})
            else:
                cut.append(sheet)
        out["sheets"] = cut
    ignored = out.get("ignored_checks")
    if isinstance(ignored, list):
        out["ignored_checks"] = [c.get("key") if isinstance(c, dict) else c for c in ignored]
    out["counts"] = counts
    return out


def _write_full(result: dict, path: Path) -> dict:
    """Write the complete ``result`` to ``path``: ``{"result": path}``, or
    ``{"not_written": reason}`` when the directory cannot be written."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, indent=1, default=json_types.fallback) + "\n")
    except OSError as exc:
        return {"not_written": f"{type(exc).__name__}: {exc}"}
    return {"result": str(path)}


def _stamp(out: dict, truncated: dict, omitted: list, full_report: dict) -> dict:
    out[TRUNCATED] = truncated
    out["omitted"] = omitted
    out["full_report"] = full_report
    return out


# --- verify -----------------------------------------------------------------

def summarize_verify(result: dict, max_rows: int) -> dict:
    """``verify`` in summary form. The full reports are the JSON files
    kicad-cli wrote, already named in each ``artifacts``."""
    if max_rows <= 0 or not isinstance(result, dict):
        return result
    out = dict(result)
    truncated: dict = {}
    omitted: list = []
    full: dict = {}
    for side in ("erc", "drc"):
        block = out.get(side)
        if not isinstance(block, dict) or "report" not in block:
            continue
        block = out[side] = dict(block)
        block["report"] = summarize_report(block["report"], max_rows, truncated,
                                           f"{side}.report")
        if isinstance(block.get("design_rules"), dict):         # a copy: _cut edits in place
            block["design_rules"] = dict(block["design_rules"])
        if block.get("artifacts"):
            full[side] = block["artifacts"][0]
        drops = ["command"] + (["stdout"] if block.get("returncode") == 0 else [])
        for key in drops:
            if key in block:
                del block[key]
                omitted.append(f"{side}.{key}")
    _cut(out, ("erc_completeness.net_merge_items", "drc.design_rules.netclass_unmatched",
               "drc.design_rules.netclass_not_checked",
               "drc.design_rules.netclass_assignments_unmatched"), max_rows, truncated)
    return _stamp(out, truncated, omitted, full)


# --- autoroute --------------------------------------------------------------

def summarize_autoroute(result: dict, max_rows: int) -> dict:
    """``autoroute`` in summary form. Both DRC reports and the router's log go
    to ``<routed stem>.autoroute.json`` beside ``pcb_out``; a route that wrote
    no board writes no file."""
    if max_rows <= 0 or not isinstance(result, dict):
        return result
    board = result.get("pcb_out") or result.get("out_pcb")
    full = (_write_full(result, Path(board).with_suffix(".autoroute.json"))
            if board and Path(board).exists() else {})
    out = dict(result)
    truncated: dict = {}
    omitted: list = []
    for key in ("drc_before", "drc_after"):
        if isinstance(out.get(key), dict):
            out[key] = summarize_report(out[key], max_rows, truncated, key)
    if isinstance(out.get("netclass_floor_check"), dict):    # a copy: _cut edits in place
        out["netclass_floor_check"] = dict(out["netclass_floor_check"])
        _cut(out, ("netclass_floor_check.below_floor",), max_rows, truncated)
    backend = out.get("backend_result")
    if isinstance(backend, dict) and isinstance(backend.get("log"), str):
        lines = backend["log"].splitlines()
        if len(lines) > max_rows:
            truncated["backend_result.log"] = len(lines)
            out["backend_result"] = {**backend, "log": "\n".join(lines[-max_rows:])}
    return _stamp(out, truncated, omitted, full)


# --- analyze_all_power_rails_tool ---------------------------------------------

def dedupe_power_rails(result: dict) -> dict:
    """Take ``rails[].discovery`` out: it is ``discovery[].rails[]``, the same
    object, found there by its ``net``. A rail that failed before a net was
    known keeps its block, which says which pattern matched nothing."""
    if not isinstance(result, dict) or not result.get("discovery"):
        return result
    kept = [r for found in result["discovery"] if isinstance(found, dict)
            for r in found.get("rails", ())]
    for rail in result.get("rails", ()):
        if isinstance(rail, dict) and "discovery" in rail and any(
                rail["discovery"] == r for r in kept):
            del rail["discovery"]
    return result


_PDN_CUT = ("rails[].paths", "rails[].paths[].path_segments", "discovery[].rails[].pads",
            "discovery[].board_nets", "discovery[].matched_nets")
#: ``load`` restates the rail's own ``net`` / ``source`` / ``sinks`` / budget
_PDN_DROP = ("discovery[].rails[].load",)


def summarize_power_rails(result: dict, max_rows: int, pcb_path: str) -> dict:
    """``analyze_all_power_rails_tool`` in summary form. The complete result
    goes to ``<board stem>.pdn.json`` beside the board."""
    if max_rows <= 0 or not isinstance(result, dict) or not result.get("ok"):
        return result
    full = _write_full(result, Path(pcb_path).with_suffix(".pdn.json"))
    out = json.loads(json.dumps(result, default=json_types.fallback))  # a deep copy, as JSON
    truncated: dict = {}
    omitted: list = []
    _cut(out, _PDN_CUT, max_rows, truncated)
    _drop(out, _PDN_DROP, omitted)
    return _stamp(out, truncated, omitted, full)


# --- recommend_stackup --------------------------------------------------------

_RANK_ROW = ("rank", "name", "fab_profile", "layers", "fab_default",
             "hard_checks_not_met", "soft_checks_not_met")


def summarize_stackup(result: dict, max_rows: int) -> dict:
    """``recommend_stackup`` in summary form: the first ``max_rows`` candidates
    whole, the rest one row each under ``also_ranked``. Nothing is written."""
    if max_rows <= 0 or not isinstance(result, dict):
        return result
    cands = result.get("candidates")
    if not isinstance(cands, list):
        return result
    out = dict(result)
    truncated: dict = {}
    if len(cands) > max_rows:
        truncated["candidates"] = len(cands)
        out["candidates"] = cands[:max_rows]
        out["also_ranked"] = [{k: c[k] for k in _RANK_ROW if k in c}
                              for c in cands[max_rows:]]
    return _stamp(out, truncated, [], {})


# --- read-only checks: cut, and nothing written (#874) ------------------------------

def _summary(result: Any, max_rows: int, lists: tuple[str, ...]) -> Any:
    """``result`` with the ``lists`` cut. The tool only reads, so the complete lists are in
    no file: ``full_report`` is empty, and ``max_rows=0`` returns them. A refusal has none of
    the lists and is returned as it is."""
    if max_rows <= 0 or not isinstance(result, dict) or not any(
            True for pattern in lists for _ in _walk(result, pattern)):
        return result
    out = json.loads(json.dumps(result, default=json_types.fallback))  # a deep copy, as JSON
    truncated: dict = {}
    _cut(out, lists, max_rows, truncated)
    out[LEFT_OUT] = {path: total - max_rows for path, total in truncated.items()}
    return _stamp(out, truncated, [], {})


def summarize_via_ampacity(result: dict, max_rows: int) -> dict:
    """``check_via_ampacity_tool`` in summary form. Every net keeps its row, its counts, its
    ``worst`` via and its verdict; only the rows per via are cut."""
    return _summary(result, max_rows,
                    ("nets[].vias", "nets[].hot_vias", "nets[].unchecked_vias"))


def summarize_dft_coverage(result: dict, max_rows: int) -> dict:
    """``dft_coverage`` in summary form. ``counts``, the names of the uncovered nets, the
    violations and the warnings are whole. Uncovered nets come first in ``nets``, so the
    rows that are left are the ones that need something."""
    if max_rows > 0 and isinstance(result, dict) and isinstance(result.get("nets"), list):
        result = {**result, "nets": sorted(result["nets"], key=lambda n: bool(n.get("covered")))}
    return _summary(result, max_rows,
                    ("covered", "skipped", "nets", "nets[].access", "nets[].rejected"))


def summarize_score(result: dict, max_rows: int) -> dict:
    """``score_schematic`` in summary form: ``max_rows`` violations of each tier. ``summary``
    and ``lex`` count them all."""
    return _summary(result, max_rows, tuple(
        f"violations.{tier}" for tier in ("lethal", "hard", "soft", "cosmetic")))


# --- build_project ------------------------------------------------------------

def dedupe_build(result: dict) -> dict:
    """Take ``sub_sheets[].work_bound`` out of a multi-sheet build: it is
    ``work_bound.sheets[<name>]``, the same object."""
    if not isinstance(result, dict):
        return result
    sheets = (result.get("work_bound") or {}).get("sheets")
    subs = result.get("sub_sheets")
    if not isinstance(sheets, dict) or not isinstance(subs, list):
        return result
    def same(sub) -> bool:
        return (isinstance(sub, dict) and "work_bound" in sub
                and sub.get("name") in sheets
                and sub["work_bound"] == sheets[sub["name"]])

    result["sub_sheets"] = [
        {k: v for k, v in sub.items() if k != "work_bound"} if same(sub) else sub
        for sub in subs]
    return result


_BUILD_CUT = (
    "placed_refs", "preserved_refs", "sub_sheets[].placed_refs",
    "sub_sheets[].preserved_refs", "auto_split.pages[].refs",
    "lethal_wire_on_pin", "lethal_net_merge.items", "lethal_visual_short.items",
    "lethal_wire_on_body.items", "lethal_other.items", "scans_unchecked",
    "netclass_pad_conflicts",
    "cross_sheet_nets", "root_rail_decisions", "stackup.assumed", "schematic_overrides",
    "captions.unplaced", "sheet_layout.substitutions", "sheet_layout.rules_missed",
)
#: per-sheet search diagnostics and the placer's full report: they explain a
#: result, the verdict keys and ``warnings`` state it (#366: ``spec_check.counts`` stays,
#: and the findings that name a wrong key, pin or part are warnings)
_BUILD_DROP = (
    "spec_check.findings",
    "placement", "strict_defaults", "stackup.solder_mask", "stackup.catalog_match",
    "sub_sheets[].parts", "sub_sheets[].part_roles", "sub_sheets[].one_global_label",
    "sub_sheets[].one_hier_port",
    "sub_sheets[].lever_selection", "sub_sheets[].schematic_reuse",
    "sub_sheets[].file_uuid", "sub_sheets[].instance_uuid",
)
#: #366: of these blocks only what a caller acts on, and only where there is something to say
#: (an empty list is left out). Hidden pads are warnings; the rest is timing and counting.
_BUILD_KEEP = {
    "sheet_layout": ("drawn_by", "reason", "substitutions", "rules_missed", "hand_placed",
                     "unidentified", "cut_short"),
    "captions": ("applied", "reason", "overlaps_after", "unplaced"),
}


def _keep(result: dict, blocks: dict, omitted: list) -> None:
    """Cut each block to the keys named for it that hold something; ``<block>.*`` is recorded."""
    for name, keys in blocks.items():
        block = result.get(name)
        if not isinstance(block, dict):
            continue
        kept = {k: block[k] for k in keys if block.get(k) not in (None, [], {})}
        if len(kept) < len(block):
            result[name] = kept
            omitted.append(f"{name}.*")


def _drop_unhit_stages(block, path: str, omitted: list) -> None:
    """A ``work_bound`` block with no hit keeps ``ok`` and ``hits`` only."""
    if isinstance(block, dict) and not block.get("hits") and "stages" in block:
        del block["stages"]
        omitted.append(f"{path}.stages")


def summarize_build(result: dict, max_rows: int) -> dict:
    """``build_project`` in summary form. The complete result goes to
    ``<out_dir>/<project>.build_result.json``; a refusal that left no project
    file writes nothing."""
    if max_rows <= 0 or not isinstance(result, dict):
        return result
    pro = (result.get("files") or {}).get("pro")
    full = (_write_full(result, Path(pro).with_suffix(".build_result.json"))
            if pro and Path(pro).parent.is_dir() else {})
    out = json.loads(json.dumps(result, default=json_types.fallback))  # a deep copy, as JSON
    truncated: dict = {}
    omitted: list = []
    _cut(out, _BUILD_CUT, max_rows, truncated)
    _drop(out, _BUILD_DROP, omitted)
    _keep(out, _BUILD_KEEP, omitted)
    bound = out.get("work_bound")
    _drop_unhit_stages(bound, "work_bound", omitted)
    for name, block in ((bound or {}).get("sheets") or {}).items():
        _drop_unhit_stages(block, f"work_bound.sheets.{name}", omitted)
    return _stamp(out, truncated, omitted, full)


def finish_build(result, seconds: float, stats: dict, cost, max_rows: int):
    """The tail of the ``build_project`` tool: stamp the build's cost (SR-1865),
    take the duplicate out, and apply ``max_rows``."""
    if not isinstance(result, dict):
        return result
    result.update(cost(seconds, stats))
    return summarize_build(dedupe_build(result), max_rows)
