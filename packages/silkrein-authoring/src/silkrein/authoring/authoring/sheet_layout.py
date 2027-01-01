"""Which engine draws a single sheet: ``build_project``'s ``sheet_layout`` option (#366).

``"auto"`` (the default) gives a small sheet to the rule layout
(:mod:`silkrein.schematic.authoring.rule_layout`) when nothing the user fixed would be lost,
``"rule"`` asks for it also on a larger sheet, and ``"search"`` always takes the search engine
(sch_gd), as does ``engine="sch_gd"`` under ``"auto"``. The legacy ``at_mm`` / ``rotation_deg``
place a part on the board; on the sheet they are only a seed of the search engine, which it is
free to leave, so they fix nothing there (``sch_at_mm`` / ``sch_rotation_deg`` do).
:func:`why_not` decides from the spec and the options, before anything is
drawn. A drawing that then fails a check (:mod:`.rule_sheet_stage`) goes back to the search
engine too.
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from silkrein.schematic.authoring.rule_layout import MAX_PARTS

CHOICES = ("auto", "rule", "search")
_POSES = ("sch_at_mm", "sch_rotation_deg")


def check_sheet_layout(value: str) -> str:
    """``value`` when it is one of the three choices."""
    if value not in CHOICES:
        msg = f"build_project: sheet_layout must be one of {CHOICES}, got {value!r}"
        raise ValueError(msg)
    return value


def _some(refs) -> str:
    refs = sorted(refs)
    return ", ".join(refs[:6]) + (f" and {len(refs) - 6} more" if len(refs) > 6 else "")


def pinned(spec: Mapping) -> set[str]:
    """The parts whose symbol the spec places on the sheet."""
    return {str(p.get("ref")) for p in spec.get("parts") or () if isinstance(p, Mapping)
            and any(p.get(k) is not None for k in _POSES)}


def spec_reason(spec: Mapping, *, asked: str = "auto") -> str:
    """What in the spec itself keeps the rule layout off its sheet, else an empty text."""
    parts = [p for p in spec.get("parts") or () if isinstance(p, Mapping)]
    if posed := pinned(spec):
        return f"the spec places {_some(posed)} on the sheet ({' / '.join(_POSES)})"
    for key in ("draw", "clusters", "synth_ic_symbols"):
        if spec.get(key):
            return f"the spec has a {key!r} block, which the rule layout of a sheet does not read"
    styled = [str(n.get("name")) for n in spec.get("nets") or () if isinstance(n, Mapping)
              and n.get("net_style") not in (None, "auto")]
    if styled:
        return f"the spec says how {_some(styled)} is drawn (net_style)"
    count = len({str(p.get("ref")) for p in parts})
    if asked == "auto" and count > MAX_PARTS:
        return (f"the sheet has {count} parts; 'auto' gives the rule layout up to {MAX_PARTS} "
                "(sheet_layout='rule' tries it on a sheet of any size)")
    return ""


def seeds_left_out(spec: Mapping) -> str:
    """What a rule-drawn sheet did not follow: the legacy poses, which the board alone takes."""
    left = {str(p.get("ref")) for p in spec.get("parts") or ()
            if p.get("at_mm") is not None or p.get("rotation_deg") is not None}
    return (f"; at_mm / rotation_deg of {_some(left)} place the parts on the board alone "
            "(sch_at_mm / sch_rotation_deg pose a symbol)") if left else ""


def option_reason(opts) -> str:
    """The build option that only the search engine can follow, else an empty text."""
    for name, value in (("sch_gd_levers", opts.sch_gd_levers),
                        ("lever_budget_seconds", opts.lever_budget_seconds),
                        ("stock_library_root", opts.stock_library_root)):
        if value is not None:
            return f"{name} is set"
    if opts.reuse_schematic == "search":     # True asks to keep the sheet, not for an engine
        return "reuse_schematic is 'search'"
    if opts.single_sheet_global_labels not in ("one", "follow"):
        return f"single_sheet_global_labels is {opts.single_sheet_global_labels!r}"
    if not opts.bare_sheet_local_net_names:
        return "bare_sheet_local_net_names is off"
    return ""


def lock_reason(opts, sch_path: Path) -> str:
    """What the lock beside an earlier sheet says against drawing it anew, else an empty text."""
    from silkrein.schematic.authoring.lockfile import load_lock, lock_path_for
    from silkrein.schematic.authoring.sch import rule_bridge
    if not (opts.preserve_edits and sch_path.is_file()):
        return ""
    mark = rule_bridge.read_mark(sch_path)
    if mark and mark.get("drawn_by") == "rule":
        return ""  # what was moved on it goes back to its place on the new drawing
    held = rule_bridge.by_hand(sch_path).poses
    if held:
        return (f"{_some(held)} moved by hand on a sheet of the search engine, which keeps the "
                "positions (preserve_edits=False draws the sheet anew)")
    if (opts.sheet_layout == "auto" and mark is None
            and load_lock(lock_path_for(sch_path)).parts):
        return ("the sheet in the output directory was drawn by the search engine, and its lock "
                "does not say what was moved by hand since (sheet_layout='rule' or "
                "preserve_edits=False draws it by rule)")
    return ""


def why_not(opts, spec, sch_path: Path) -> str:
    """Why the search engine draws this single sheet; an empty text gives it to the rule
    layout."""
    if opts.sheet_layout == "search":
        return "sheet_layout='search' or engine='sch_gd'"
    return (option_reason(opts) or spec_reason(spec, asked=opts.sheet_layout)
            or lock_reason(opts, sch_path))


def open_pin_reason(opts, circuit) -> str:
    """A net on a pin its symbol types ``no_connect`` (#620). Such a spec comes this far only
    when the caller asked for the open as a report. The rule layout would draw the part as a box
    and join the pin, which hides that open."""
    from silkrein.authoring.authoring.no_connect_gate import no_connect_pin_rows
    rows = no_connect_pin_rows(circuit, opts.extra_lib_symbols, opts.stock_library_root)
    pins = _some({f"{r['ref']}.{r['pin']}" for r in rows})
    return f"the spec wires {pins}, which the symbol types no_connect" if rows else ""


def not_followed(opts, drawn_by: str, reason: str) -> list[str]:
    """The warning of a single sheet that ``"rule"`` was asked for and the search engine drew
    (#1172). A caller who named the engine is not to find that out in a block of the result."""
    if opts.sheet_layout != "rule" or drawn_by != "search":
        return []
    return [f"sheet_layout='rule' was not followed, the search engine drew the sheet: {reason}"]


def several_sheets(opts, count: int) -> dict:
    """The ``sheet_layout`` block of a hierarchy, which the search engine draws; with a warning
    when the rule layout was asked for (#766)."""
    said = (f"sheet_layout='rule' was not followed: the design has {count} sheets, and here the "
            "rule layout draws a single one. compose_sheets draws several by the same rules")
    return {"asked": opts.sheet_layout, "drawn_by": "search",
            "reason": f"the design has {count} sheets; the rule layout draws a single one",
            **({"warnings": [said]} if opts.sheet_layout == "rule" else {})}


def with_sheet_layout(result: dict, block: dict) -> dict:
    """``result`` with the ``sheet_layout`` block; the warnings in it join those of the build."""
    said = block.pop("warnings", None)
    if said:
        result["warnings"] = [*(result.get("warnings") or []), *said]
    result["sheet_layout"] = block
    return result
