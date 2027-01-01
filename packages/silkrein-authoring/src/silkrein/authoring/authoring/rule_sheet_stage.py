"""The single sheet of a build, drawn by the engine ``sheet_layout`` picks (#366).

:func:`single_sheet` draws a sheet by the rule layout in a scratch directory, puts it through
the same steps as any other sheet (package pin numbers, captions) and then through every check
of :func:`_faults`. Only a sheet that passes them all is moved to the output directory. A sheet
that is declined, fails a check or raises is dropped, and the search engine draws it as it
always did; the output directory has not been touched until then. When the time runs out, the
layout hands over the best sheet it has, which goes through the same checks;
``sheet_layout.cut_short`` then says why, and nothing is recorded for reuse.

A build that is asked to stop (#619) gets the same. When that sheet fails a check, the layout goes
on where it was for a while (``rule_layout.search.GRACE``) and the sheet is checked again. When it
fails still, the build is refused: the search engine would start with the stop already set.

The build result says which engine drew the sheet, and why, in ``sheet_layout``.

A net that stays on the sheet carries no global label on a rule-drawn sheet (the owner's rule
O12), so the board takes the sheet's names, as under ``single_sheet_global_labels="follow"``
(#159).
"""
from __future__ import annotations

import contextlib
import copy
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

from silkrein.authoring.authoring import reuse_pose
from silkrein.authoring.authoring.build_checks import erc_error_rows, schematic_erc
from silkrein.authoring.authoring.caption_stage import settle_captions
from silkrein.authoring.authoring.circuit_erc import (
    circuit_errors,
    spec_pins,
    supply_symbols,
)
from silkrein.authoring.authoring.emit_scans import (
    _scan_lethal_wire_on_body,
    _scan_lethal_wire_on_pin,
    _scan_net_merge,
    _scan_visual_shorts,
)
from silkrein.authoring.authoring.project_builder_stages import (
    _emit_schematic_single,
    _renumber_package_pins,
    _reuse_decision,
)
from silkrein.authoring.authoring.sheet_layout import (
    not_followed,
    open_pin_reason,
    pinned,
    seeds_left_out,
    why_not,
)
from silkrein.authoring.authoring.unread_sheets import noting_unread
from silkrein.core import build_status
from silkrein.core.authoring.netlist_partition import check_netlist_partition
from silkrein.core.sch_build_error import SchematicBuildError
from silkrein.layout.authoring.net_settings import length_class_netclass_patch
from silkrein.schematic.authoring import rule_layout
from silkrein.schematic.authoring.lockfile import lock_path_for
from silkrein.schematic.authoring.rule_layout import (
    MAX_PARTS,
    MAX_SECONDS,
    edge_riders,
    metrics,
    named_in_board_block,
)
from silkrein.schematic.authoring.sch import rule_bridge, sheet_reuse
from silkrein.schematic.authoring.sch.caption_ink import text_overlaps
from silkrein.schematic.authoring.sch.package_pin_numbers import partition_circuit
from silkrein.schematic.authoring.sch.pwr_flag_pin_map import build_pro_with_flag_straps
from silkrein.schematic.authoring.sch.uuids import sheet_uuid_for
from silkrein.schematic.authoring.sch_gd import build_deadline, work_bound

#: The owner's rules a sheet may not ship without. The others are preferences: a miss is
#: reported.
MUST_RULES = frozenset({"O1", "O3", "O4", "O5", "O11", "O12"})
#: Faults of a drawing that no preference outweighs.
_FAULTS = ("unplaced", "body_overlap", "wire_through_body", "wire_on_foreign_pin",
           "glyph_on_body", "bus_through_body")
#: The share of a build budget one drawing may take, so that the search engine keeps a chance.
_SHARE = 0.4
#: So many touching texts are told in a warning; more cost the sheet. The search engine ships
#: sheets with some, so one is no reason to change the engine.
_TOUCHES = 2
_MIN_SECONDS = 2.0


@dataclass(frozen=True)
class SingleSheet:
    """The sheet that was drawn, and what the rest of the build needs to know of it."""

    opts: object  # the options for the board and the result
    sch_result: dict
    reuse: dict | None
    pkg_pins: dict | None
    partition_circuit: object
    captions: dict | None
    block: dict  # result["sheet_layout"]


class _DroppedError(Exception):
    """The rule layout does not draw this sheet; the text says why. ``check`` is true when it had
    drawn one that a check dropped."""

    def __init__(self, why: str, *, check: bool = False):
        super().__init__(why)
        self.check = check


def _said(rule) -> str:
    return f"{rule.id} ({'; '.join(rule.findings[:3])})"


def _block(opts, drawn_by: str, reason: str, report=None) -> dict:
    """``result["sheet_layout"]``."""
    out = {"asked": opts.sheet_layout, "drawn_by": drawn_by, "reason": reason}
    if report is not None:
        out["substitutions"] = [
            {"ref": s.ref, "old": s.old, "new": s.new, "how": s.how, "why": s.why}
            for s in report.substitutions]
        out["rules_missed"] = [{"rule": r.id, "text": r.text, "findings": list(r.findings)}
                               for r in report.missed]
        out["seconds"] = round(report.seconds, 1)
        out["hidden_pads"] = {r: list(pads) for r, pads in report.hidden.items()}
        out["unidentified"] = dict(report.unknown)
        out["renamed_nets"] = dict(report.renamed)
        out["units_left_out"] = {r: {u: list(p) for u, p in units.items()}
                                 for r, units in report.left_out.items()}
        if report.cut_short:
            out["cut_short"] = report.cut_short
    return out


def _late_warning(report, budget: float | None, seconds: float) -> list[str]:
    """What a sheet cut short by the clock is worth, and what gives the layout more time; it had
    ``seconds``. A stop on request has a warning already."""
    if report.cut_short != rule_layout.DEADLINE:
        return []
    if seconds < MAX_SECONDS:
        had = (f"the {seconds:.0f} s it gets of build_budget_seconds={budget:g} ({_SHARE:.0%} of "
               "what the schematic has, the rest is kept for the search engine)")
        more = "Rebuild with a larger budget, or none,"
    else:
        had = f"its {seconds:.0f} s, which no budget extends"
        more = "Rebuild on an idle machine"
    said = (f"the rule layout ran out of {had}: the sheet is the best found so far, not the best "
            "of a full search, and two such builds of one spec can differ. "
            f"{more} for a fuller search.")
    return [said]


def _open_pads(report) -> list[str]:
    """A warning for each part with pads that neither the spec nor the sheet mentions."""
    return [f"{ref}: the spec wires nothing to {'pad' if len(pads) == 1 else 'pads'} "
            f"{', '.join(pads)}, and the sheet draws {ref} as a box without "
            f"{'it' if len(pads) == 1 else 'them'}" for ref, pads in report.hidden.items()]


def _missing_units(erc, told) -> list[str]:
    """KiCad's own words on the units that are not on the sheet, as warnings, but for the supply
    units of the parts in ``told``."""
    return [f"{said} (the spec wires none of their pins, so they are not on the sheet)"
            for said in erc.get("missing_units", ())
            if not any(said.startswith(f"Symbol {ref} has input power pins") for ref in told)]


def _unsaid(report) -> list[str]:
    """One warning for all the capacitors of which the spec does not say what they serve."""
    left = [text for rule in report.rules if rule.id == "O4" for text in rule.undecided]
    said = (f"the spec does not say which chip these capacitors serve: {'; '.join(left)}. Add "
            '"decouples" to each of them')
    return [said] if left else []


# --- the checks -----------------------------------------------------------------

def _drawing_faults(report) -> list[str]:
    """What the layout itself says is wrong with its drawing, but for what a part moved by hand
    brought about: its owner put it there."""
    out = [f"rule {_said(r)}" for r in report.missed
           if r.id in MUST_RULES and r.id not in report.by_hand]
    return out + [f"{k} x{report.faults[k]}" for k in _FAULTS
                  if report.faults.get(k) and k not in report.by_hand]


def _moved_warnings(report, moved) -> list[str]:
    """What the parts moved by hand cost the drawing."""
    said = [_said(r) for r in report.missed if r.id in report.by_hand]
    said += [f"{k.replace('_', ' ')} x{report.faults[k]}" for k in _FAULTS
             if k in report.by_hand]
    where = f"{rule_bridge.shown(moved)} stands where it was put by hand"
    return [f"{where}, and there the sheet has: {'; '.join(said)}"] if said else []


def _circuit_fault(sch: Path, partition, pins) -> tuple[str, list[str]]:
    """``(what KiCad says is wrong with the sheet, warnings)``. An ERC error that the circuit
    itself has (:mod:`.circuit_erc`) is a warning: the search engine's sheet would have it too.
    So is a supply unit that the spec does not wire, and each chip without a supply is told, also
    where KiCad has no error for it."""
    if not partition.get("checked"):
        return f"the netlist was not checked: {partition.get('reason')}", []
    if not partition.get("ok"):
        return "KiCad's netlist of the sheet is not the spec's", []
    if lost := partition.get("unverified_pins"):
        return f"{lost} wired pins of the spec are not on the sheet", []
    return _erc_fault(sch, pins)


def _erc_fault(sch: Path, pins) -> tuple[str, list[str]]:
    """The same two, of KiCad's ERC."""
    erc = schematic_erc(sch)
    if not erc["checked"]:
        return erc["reason"], []
    errors = erc["errors_by_type"]
    own = circuit_errors(erc_error_rows(sch) if errors else (), pins)
    if len(own) != sum(errors.values()):
        return f"KiCad's ERC has errors: {errors}", []
    bare = [said for ref, said in pins.bare.items() if ref not in pins.unwired]
    rest = [text for text in own if text not in pins.bare.values()]     # those say it all
    said = (f"KiCad's ERC has {len(rest)} error(s) that lie in the circuit and not in its "
            f"drawing, unless a symbol gives a pin the wrong type: {'; '.join(rest)}")
    return "", [*([said] if rest else []), *bare, *_missing_units(erc, pins.bare)]


def _faults(opts, sch: Path, circuit, pins, drawing, captions: dict | None,
            moved) -> tuple[str, list[str], dict]:
    """``(what is wrong with the finished sheet, warnings, KiCad's netlist report)``. The first
    is empty when the sheet can ship. A scan that could not read the sheet has not passed. A
    caption pass that did not run says nothing here: the texts then stand where the layout, which
    checks its own (:func:`_drawing_faults`), put them. With parts ``moved`` by hand on it, what
    only looks bad is a warning."""
    partition = check_netlist_partition(sch, [(n.name, n.nodes) for n in circuit.nets])
    wrong, told = _circuit_fault(sch, partition, pins)
    if wrong:
        return wrong, [], partition
    here = sch.parent
    # These two refuse under their own gate and count for nothing here. Visual shorts include each
    # plain crossing of two nets (77 of 135 sheets of the open circuits) and power symbols that
    # only stand close: the scan's boxes are larger than the ink. The build reports them.
    with noting_unread([sch]) as unread:
        _scan_visual_shorts(here, bool(opts.strict_visual_short))
        _scan_lethal_wire_on_body(here, bool(opts.strict_wire_on_body))
        on_pins = len(_scan_lethal_wire_on_pin(here, False))
        joined = _scan_net_merge(here, False)["total"]
    if unread:
        row = unread[0]
        return f"the {row['scan']} scan could not read the sheet: {row['error']}", [], partition
    found = {"wire on a pin": on_pins,
             # The scan's own counts take the arrows of an LED for its body.
             "wire over a body": metrics(drawing)["counts"].get("wire_through_body", 0),
             "wire along a body": len(edge_riders(drawing)),
             "joined nets": joined,
             "text over text": len(text_overlaps(sch)),
             "caption over something": (captions or {}).get("overlaps_after", 0)}
    hard = ("wire on a pin", "joined nets") if moved else tuple(
        k for k in found if not k.startswith("text over") or found[k] > _TOUCHES)
    said = {k: f"{k} x{n}" for k, n in found.items() if n}
    mild = [s for k, s in said.items() if k not in hard]
    return ", ".join(s for k, s in said.items() if k in hard), (
        [*told, *([f"the sheet has {', '.join(mild)}"] if mild else [])]), partition


# --- the rule layout ------------------------------------------------------------

def _seconds(scope) -> float:
    left = scope.search_seconds()
    return MAX_SECONDS if left is None else min(MAX_SECONDS, _SHARE * left)


def _follow(opts):
    """The options of the board of a rule-drawn sheet: it takes the sheet's net names."""
    return replace(opts, engine="rule", single_sheet_global_labels="follow")


def _session(opts, spec, sch_path: Path, hand) -> sheet_reuse.Session:
    """The record of this sheet from the last build, keyed by all the drawing depends on. The
    general key leaves the ``board`` block out; the rule layout labels the nets it names."""
    return sheet_reuse.Session(
        sch_path, spec, {}, {},
        lock_expected=lock_path_for(sch_path) if opts.preserve_edits else None,
        bridge={"sheet_layout": opts.sheet_layout, "out": str(sch_path.resolve()),
                "project": opts.project_name, "preserve_edits": opts.preserve_edits,
                "place_captions": opts.place_captions,
                "board_nets": sorted(named_in_board_block(spec)),
                "cli": sheet_reuse.cli_identity(),
                "hand": [dict(hand.poses), hand.shift],
                "strict": [opts.strict_visual_short, opts.strict_wire_on_body]})


def _draw_rule(opts, circuit, spec, sch_path: Path, scope) -> SingleSheet:
    """The sheet by the rule layout, in the output directory. Raises :class:`_DroppedError`."""
    seconds = _seconds(scope)
    if seconds < _MIN_SECONDS:
        msg = "no time left for it in the build budget"
        raise _DroppedError(msg)
    spec = rule_bridge.layout_spec(spec, opts.extra_lib_symbols)
    hand = rule_bridge.by_hand(sch_path) if opts.preserve_edits else rule_bridge.ByHand()
    with sheet_reuse.policy_of(opts):
        session = _session(opts, spec, sch_path, hand)
        kept = session.kept_result
        # A sheet whose caption pass was skipped or failed is drawn again, to try it again.
        if kept is not None and (kept["rule_sheet"]["captions"] or {}).get("applied", True):
            told = kept.pop("rule_sheet")
            captions = told["captions"] and {**told["captions"], "seconds": 0.0, "kept": True}
            return SingleSheet(_follow(opts), kept, None, told["pkg_pins"],
                               partition_circuit(circuit, told["pkg_pins"]), captions,
                               told["block"])
        with tempfile.TemporaryDirectory(prefix="silkrein_rule_sheet_") as td:
            sch = Path(td, sch_path.name)
            sheet, drawn = _finished_sheet(opts, circuit, spec, sch, scope, seconds, hand)
            sch_path.write_bytes(sch.read_bytes())
        lock = rule_bridge.write_lock(sch_path, drawn.drawing, circuit,
                                      preserve_edits=opts.preserve_edits)
        rule_bridge.stamp_mark(sch_path, "rule", drawn.hand.poses, drawn.hand.shift,
                               drawn.report.cut_short)
        result = {**sheet.sch_result, "path": str(sch_path), "bytes": sch_path.stat().st_size,
                  "lock_path": str(lock) if lock else None}
        told = {"captions": sheet.captions, "pkg_pins": sheet.pkg_pins, "block": sheet.block}
        if why := sheet.block.get("cut_short"):  # the next build may have more time
            result["schematic_reuse"] = {
                "how": "drawn", "reason": f"cut short ({why}); nothing was recorded"}
            return replace(sheet, sch_result=result)
        result = session.finish(sch_path, {**result, "rule_sheet": told})
        del result["rule_sheet"]
        if "schematic_reuse" in result:
            result["schematic_reuse"] = {"how": "drawn", "reason": session.why or "drawn anew"}
        return replace(sheet, sch_result=result)


def _finished_sheet(opts, circuit, spec, sch: Path, scope, seconds, hand):
    """``(sheet, what was drawn)``: finished and checked in the scratch directory of ``sch``."""
    build_status.doing("drawing the sheet by the drafting rules")
    early = {}  # the sheet a request to stop got, and it checked, or what is wrong with it

    def accept(drawn) -> bool:
        early["drawn"] = drawn
        try:
            early["sheet"] = _checked_sheet(opts, circuit, spec, sch, scope, drawn, seconds)
        except Exception as exc:  # no good for any reason: the layout goes on if there is time
            early["wrong"] = exc
            build_status.doing("drawing the sheet by the drafting rules")
        return "sheet" in early

    drawn = rule_bridge.draw_sheet(
        spec, sch, sheet_uuid=sheet_uuid_for(opts.project_name), project=opts.project_name,
        max_parts=None if opts.sheet_layout == "rule" else MAX_PARTS, max_seconds=seconds,
        hand=hand, asked=build_deadline.asked, accept=accept)
    if drawn is early.get("drawn"):  # it is the last one, and has been checked
        if "wrong" in early:
            raise early["wrong"]
        sheet = early["sheet"]
    else:
        sheet = _checked_sheet(opts, circuit, spec, sch, scope, drawn, seconds)
    if drawn.report.cut_short:
        build_deadline.ended("rule_layout", drawn.report.cut_short)
    return sheet, drawn


def _checked_sheet(opts, circuit, spec, sch: Path, scope, drawn,
                   seconds: float) -> SingleSheet:
    """The sheet in ``sch`` with its captions placed, when it passes every check."""
    uuid = sheet_uuid_for(opts.project_name)
    drawing, report, moved = drawn.drawing, drawn.report, sorted(drawn.hand.poses)
    if drawing is None:
        raise _DroppedError(report.declined)
    if wrong := _drawing_faults(report):
        raise _DroppedError(", ".join(wrong), check=True)
    build_status.doing("checking the sheet")
    pkg_pins, compared = _renumber_package_pins([sch], circuit)
    captions = settle_captions(opts, [sch], scope.caption_seconds_left)
    build_pro_with_flag_straps(
        circuit, sch.with_suffix(".kicad_pro"), sheet_uuid=uuid,
        extra_lib_symbols=opts.extra_lib_symbols, project_name=opts.project_name,
        net_settings=length_class_netclass_patch(None, circuit))     # ERC asks for the classes
    given = {name: net for net, name in report.renamed.items()}  # the pins have the spec's names
    ours = {ref: given.get(net, net)
            for ref, net in supply_symbols(sch.read_text(encoding="utf-8")).items()}
    pins = spec_pins(compared, spec, drawing, ours)
    wrong, mild, partition = _faults(opts, sch, compared, pins, drawing, captions, moved)
    if wrong:
        raise _DroppedError(wrong, check=True)
    result = {"ok": True, "part_count": len(circuit.parts), "net_count": len(circuit.nets),
              "sheet_uuid": uuid, "preserved_refs": moved,
              "placed_refs": sorted({p.ref for p in drawing.parts.values()}),
              "engine": "rule", "netlist_partition": partition,
              "work_bound": work_bound.not_run("the rule layout drew the sheet")}
    why = "a small sheet, and the spec fixes nothing on it" if opts.sheet_layout == "auto" \
        else "sheet_layout='rule'"
    block = _block(opts, "rule", why + seeds_left_out(spec), report)
    if moved:
        block["hand_placed"] = moved
    block["warnings"] = [*_late_warning(report, scope.seconds, seconds), *_open_pads(report),
                         *_unsaid(report), *_moved_warnings(report, moved), *mild]
    return SingleSheet(_follow(opts), result, None, pkg_pins, compared, captions, block)


def board_options(opts, sch_path: Path):
    """The options of a build that draws no sheet: beside a rule-drawn one the board keeps the
    names that sheet gave it."""
    mark = rule_bridge.read_mark(sch_path) if sch_path.is_file() else None
    return _follow(opts) if (mark or {}).get("drawn_by") == "rule" else opts


# --- the stage ------------------------------------------------------------------

def single_sheet(opts, circuit, raw_spec, spec, sch_path: Path, scope) -> SingleSheet:
    """Draw the one sheet of a build. ``raw_spec`` is the spec the netlist hash is taken of,
    ``spec`` the dict the engines read. ``reuse_schematic=True`` keeps the sheet on disk when it
    is the spec's, whichever engine drew it; a sheet it cannot keep is drawn like any other. A
    rule-drawn one it cannot keep when the spec pins a symbol or the caller names the search."""
    why = why_not(opts, spec, sch_path) or open_pin_reason(opts, circuit)
    by_rule = (rule_bridge.read_mark(sch_path) or {}).get("drawn_by") == "rule"
    decided = _reuse_decision(opts, raw_spec, circuit, sch_path,
                              pinned=pinned(spec) if by_rule else None)
    net_hash, reuse = decided
    if reuse and reuse["schematic_reused"]:
        why = "reuse_schematic=True kept the sheet on disk" + (
            seeds_left_out(spec) if by_rule else "")
    if not why:
        try:
            sheet = _draw_rule(opts, copy.deepcopy(circuit), spec, sch_path, scope)
            reuse_pose.stamp(lock_path_for(sch_path), net_hash, raw_spec, circuit)
            return replace(sheet, reuse=reuse)
        except _DroppedError as exc:
            _refuse_if_stopped(str(exc), exc.check)
            why = f"the rule layout did not draw it: {exc}"
        except Exception as exc:  # no fault of the rule layout may cost the user the build
            _refuse_if_stopped(f"{type(exc).__name__}: {exc}", False)
            why = f"the rule layout failed: {type(exc).__name__}: {exc}"
    return _searched(opts, circuit, raw_spec, spec, sch_path, scope, why, decided)


def _refuse_if_stopped(why: str, checked: bool) -> None:
    """Refuse a build that was asked to stop and has no rule-drawn sheet to write. The search
    engine is not started: the stop is set already, so it would end before its first pick."""
    if not build_deadline.asked():
        return
    build_deadline.ended("rule_layout", build_deadline.REQUESTED)
    did = f"a sheet was drawn by the drafting rules, but a check dropped it ({why})" if checked \
        else f"the drafting rules gave no sheet ({why})"
    msg = f"the build was stopped on request before it had a sheet to write: {did}"
    raise SchematicBuildError(
        "stopped_on_request", msg,
        detail={"stopped": ["rule_layout"], "rule_sheet_drawn": checked, "dropped_by": why},
        hint="build again without a stop: the build then goes on to the search engine")


def _searched(opts, circuit, raw_spec, spec, sch_path: Path, scope, why: str,
              decided) -> SingleSheet:
    """The sheet by the search engine, step for step as before ``sheet_layout``, or the one on
    disk when it is kept (``decided``: :func:`_reuse_decision`)."""
    mark = rule_bridge.read_mark(sch_path)
    fresh = not (opts.preserve_edits and lock_path_for(sch_path).is_file())
    held = {} if fresh else rule_bridge.by_hand(sch_path).poses
    was_rule = not fresh and (mark or {}).get("drawn_by") == "rule"
    reused = bool(decided[1] and decided[1]["schematic_reused"])
    anew = rule_bridge.handed_over(sch_path, held) \
        if was_rule and not reused else contextlib.nullcontext()
    with anew:
        sch_result, reuse = _emit_schematic_single(opts, circuit, raw_spec, spec, sch_path,
                                                   decided)
    drawn_by = (mark or {}).get("drawn_by", "search") if reused else "search"
    # A lock without a mark stays without one: nobody knows what was moved before. The lock of a
    # kept sheet still tells what was moved on it, and its mark how far the sheet was.
    if opts.sheet_layout != "search" and not reused and (fresh or mark is not None):
        rule_bridge.stamp_mark(sch_path, "search", held)
    pkg_pins, compared = _renumber_package_pins(
        [sch_result["path"]], circuit, reused=reused)
    if pkg_pins:     # build_sch's own partition read the sheet before the renumber
        sch_result = {**sch_result, "netlist_partition": None}
    captions = settle_captions(opts, [sch_result["path"]], scope.caption_seconds_left,
                               reused=reused)
    after = _follow(opts) if drawn_by == "rule" else opts
    block = _block(opts, drawn_by, why)
    told = not_followed(opts, drawn_by, why)
    if reused and (early := (mark or {}).get("cut_short")):
        block["cut_short"] = early
        by = "a stop request" if early == build_deadline.REQUESTED else "the clock"
        said = (f"the sheet that was kept had its search cut short by {by}: it is the best found "
                "then. Build without reuse_schematic=True for a full search.")
        told.append(said)
    if was_rule and drawn_by == "search" and opts.sheet_layout != "search":
        told.append(
            f"the last build drew this sheet by rule; the search engine drew it anew, because {why}"
            + (f". Only {rule_bridge.shown(held)}, moved by hand, kept the place" if held else ""))
    if told:
        block["warnings"] = told
    return SingleSheet(after, sch_result, reuse, pkg_pins, compared, captions, block)
