"""SR-2209 item 1 — the frame-split guard: never ship a LETHAL an incumbent does not.

The SR-628 frame split, restated for the ship step. Every judge upstream of the
ship reads a frame the user never receives:

* the selector's ``_serialized_lex`` scores the CANDIDATE frame (pierce refine
  and the glyph-moving gates OFF) with the ink ruler pinned OFF;
* the SR-1596/SR-1692 LETHAL floor reads the production ruler, but on the
  PRE-rescue pick, and its widened arm keeps an alternative only when it is
  componentwise ``<=`` the pick on the whole lex — a LETHAL repair that costs
  two cosmetics is refused;
* the SR-126 ship guard judges the POST-rescue pick, but with ``diagnose(...,
  ink_overlaps=False)`` and against ``{}`` alone;
* and the sheet that ships goes through ship-only rungs none of them sees
  (SR-2124's member-body repair, SR-2209's struck-label flip, ``destack_escape_rings``,
  ``collapse_point_wires``, ``turn_stacked_flags``).

So a pick can be best in every frame the selection owns and still SHIP a LETHAL
that the incumbent it displaced did not ship. Measured on 091b7cc8 with the
combo as the only variable (``golden.emit_fixed`` scored by bare
``score_schematic``):

=========================  ========================================  ==============  ============
fixture                    combo the adopted SR-2177 frame picks        ships           incumbent
=========================  ========================================  ==============  ============
bus_with_third_consumer    decap_anchor+power_glyph_avoid_pierce+loj  (2,0,0,1)       (0,0,0,3)
tps546c25                  port_labels+bootstrap_cap                  (1,3,7,24)      (0,2,9,11)
tps61235                   comb_planner+pin_anchor                    (1,0,9,14)      (0,0,9,11)
=========================  ========================================  ==============  ============

``{}`` ships ``(2,0,0,2)`` and ``(1,2,7,24)`` on the first two, so a guard that
compares against ``{}`` alone cannot see either: the incumbent has to be in the
comparison.

**The guard.** It runs on the build that SHIPS (after selection, the SR-102 rescue
and ``selection.ship_build``) and reads the sheet exactly as it ships
(``golden._serialize``, the public writer's text) with the floors' ORACLE ruler —
bare ``score_schematic`` defaults plus the ``wire_on_body`` edge-ride the scorer
never emits, i.e. ``registry_frames._final_frame_lethal_kinds``'s ruler on the
shipped text. When that sheet carries no LETHAL (every recorded golden but a
handful) that one score is the whole cost. Otherwise each incumbent is built,
shipped and read the same way, and the first one that is STRICTLY CLEANER on the
LETHAL kinds (``lethal_floor.kinds_cleaner``: per kind ``<=``, one ``<`` — a trade
is not a repair) ships instead, as built: the rescue is not re-run on it, so the
sheet that ships is exactly the one the guard read.

**Incumbents** are what this selection would otherwise have shipped, in order:
the registry's PRE-rescue pick (when the rescue changed it) and the unselected
``{}`` build. A caller can name more (``incumbents=``) — the frame-adoption
experiments name the pick the legacy frame made.

**What it cannot see** (measured, SR-2209 item 2). The incumbents are what THIS
selection holds at ship time; a pick that a different selection FRAME would have
made is not among them. With SR-2177's kind priced in the selection frame,
tps56a37 moves from ``{decap_anchor, fb_divider, pin_anchor}`` (ships
LETHAL-clean) to ``+bootstrap_cap`` (ships a ``power_glyph_on_label``); its
pre-rescue pick is the same combo and ``{}`` rides a body edge (a trade), so the
guard holds. (SR-2842 has since retired ``bootstrap_cap`` from the registry: no
selection reaches that pick, or the tps546c25 row above, any more.) Widening the
incumbents to every closure the fold displaced on the
way to the pick was tried and rejected on both counts: tps56a37's pick is not
reached through a fold acceptance (its displaced list is empty), and on
``main`` it moves lt8640 off its recorded pick (dropping ``lane_arbiter`` clears
that sheet's shipped ``power_glyph_on_label``) — no longer a pure safety net. A
frame ADOPTION therefore has to name the pick the old frame made as an
incumbent (``incumbents=``); this module cannot reconstruct it.

Ship-only, like SR-2124 and the flip: no selection frame, rescue decision or memo
ever sees it, so it cannot move a pick whose shipped sheet is LETHAL-clean, and
on a LETHAL-carrying one it moves the pick only to a sheet that is measurably
cleaner on the tier the user can least afford.
"""
from __future__ import annotations

import copy
import tempfile
from pathlib import Path

from silkrein.core import build_status

from . import run_stats

#: Incumbents the guard may build and read per ship, beyond the pick itself. Two
#: is the production set (pre-rescue pick, ``{}``); the cap keeps a caller's
#: longer list from turning the ship step into a second selection.
MAX_INCUMBENTS = 3


def shipped_lethal_kinds(spec, res, circuit=None) -> dict | None:
    """Per-kind LETHAL counts of ``res`` serialized EXACTLY as it ships
    (``golden._serialize``) and read with the floors' oracle ruler — bare
    ``score_schematic`` defaults (ink ON) plus ``wire_on_body`` from
    ``detect_wire_hygiene`` on the same file. Serializes a deep copy (the ship
    serializer mutates geometry). ``None`` when unmeasurable, so the caller
    keeps the pick rather than guessing (blind-oracle posture); :data:`run_stats.UNMEASURED`
    counts it, and a ``wire_on_body`` that could not be read."""
    try:
        from silkrein.parts.authoring.pcb.spec_parse import parse_spec

        from ..sch.boundary_score import Tier, score_schematic
        from .layer1_geometry.wire_hygiene import detect_wire_hygiene
        from .verification.golden import _serialize
        if circuit is None:
            circuit = parse_spec(spec, strict=False)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "shipped.kicad_sch"
            out.write_text(_serialize(copy.deepcopy(res)))
            # The production ruler, on purpose: this guard exists because every
            # selector frame pins the ink ruler OFF (SR-628, SR-1548).
            sc = score_schematic(out, spec=circuit)
            try:
                won = getattr(detect_wire_hygiene(out), "wire_on_body", 0)
            except Exception:
                run_stats.bump_unmeasured("ship_lethal")
                won = 0
            merged, split = shipped_partition_counts(spec, out)
    except Exception:
        run_stats.bump_unmeasured("ship_lethal")
        return None
    counts: dict = {}
    for v in sc.all():
        if v.tier is Tier.LETHAL:
            k = getattr(v.kind, "value", v.kind)
            counts[k] = counts.get(k, 0) + 1
    if won:
        counts["wire_on_body"] = won
    if merged:
        counts[SPEC_NET_MERGE] = merged
    if split:
        counts[SPEC_NET_SPLIT] = split
    return counts


#: Pseudo-kind: spec nets the shipped sheet's KiCad netlist joins into one.
SPEC_NET_MERGE = "spec_net_merge"
#: Pseudo-kind (SR-3446): spec nets the shipped sheet's KiCad netlist leaves in
#: two or more pieces — an open. SR-3391 shipped NE555 DIS that way.
SPEC_NET_SPLIT = "spec_net_split"
_KIND_WORDS = {SPEC_NET_MERGE: "nets shorted as drawn", SPEC_NET_SPLIT: "nets open as drawn"}


def shipped_net_merges(spec, sch_path) -> int:
    """SR-2154: how many merged groups kicad-cli's netlist of ``sch_path`` has
    against the spec's nets — a SHORT the ink ruler can be blind to. tps59124
    under ``{pin_anchor, port_labels, power_glyph_avoid_pierce}`` lays R1's
    TRIP1 stub collinear on the V5FILT trunk: one connected component carries
    one label, so no scorer kind fires, and ``build_project``'s
    ``strict_net_merge`` refuses the build. 0 when unmeasurable (no kicad-cli):
    the oracle's absence keeps the pick, as everywhere in this module."""
    return shipped_partition_counts(spec, sch_path)[0]


def shipped_partition_counts(spec, sch_path) -> tuple[int, int]:
    """``(merged, split)`` from ONE kicad-cli netlist of ``sch_path`` against
    the spec's nets: SR-2154's shorts and SR-3446's opens. ``(0, 0)`` when
    unmeasurable, which :data:`run_stats.UNMEASURED` counts."""
    from silkrein.core.authoring.netlist_partition import check_netlist_partition
    rep = check_netlist_partition(
        sch_path, [(n["name"], n["nodes"]) for n in spec.get("nets", [])])
    if not rep.get("checked"):
        run_stats.bump_unmeasured("partition")
        return 0, 0
    return len(rep.get("merged") or []), len(rep.get("split") or [])


def said(kinds: dict) -> str:
    """The LETHAL ``kinds`` of a sheet in words (``""``: none)."""
    return ", ".join(f"{_KIND_WORDS.get(k, k)}: {n}" for k, n in sorted(kinds.items()))


def _say_verdict(combo, kinds: dict | None) -> None:
    """Tell the status record what ``kinds`` says of ``combo``'s sheet. Unmeasurable
    (``None``) says nothing: the pick stays unchecked."""
    if kinds is not None:
        build_status.ship_check(combo or {}, refused=said(kinds))


def guard_ship(spec, combo, res, *, incumbents, ship, diag=None):
    """``(combo, res)`` to SHIP: the pick, unless an incumbent's shipped sheet is
    strictly cleaner on the LETHAL kinds (module docstring).

    ``res`` is the pick's SHIPPED build (``selection.ship_build`` already run).
    ``ship(combo)`` returns an incumbent's shipped build. ``incumbents`` is
    tried in order, deduplicated, the pick itself skipped, at most
    :data:`MAX_INCUMBENTS`; the first strictly-cleaner one wins. A failure on
    any side keeps the pick. The verdict goes to the build's status record (#669),
    before the incumbents are built: that is minutes on a pin-dense sheet."""
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec

    from .lethal_floor import kinds_cleaner
    try:
        circuit = parse_spec(spec, strict=False)
    except Exception:
        run_stats.bump_unmeasured("ship_lethal")
        return combo, res
    pick = shipped_lethal_kinds(spec, res, circuit)
    _say_verdict(combo, pick)
    if not pick:                       # LETHAL-clean, or unmeasurable
        return combo, res
    shorted = bool(pick.get(SPEC_NET_MERGE) or pick.get(SPEC_NET_SPLIT))
    seen = {tuple(sorted((combo or {}).items()))}
    tried = 0
    for raw in incumbents:
        inc = dict(raw or {})
        k = tuple(sorted(inc.items()))
        if k in seen:
            continue
        seen.add(k)
        if tried >= MAX_INCUMBENTS:
            break
        tried += 1
        try:
            inc_res = ship(inc)
        except Exception:
            continue
        alt = shipped_lethal_kinds(spec, inc_res, circuit)
        # A short outranks every ink LETHAL: an incumbent whose netlist is the
        # spec's ships instead of a pick that merges nets, whatever it trades.
        # SR-3446: so does an open (a spec net split into pieces).
        if (kinds_cleaner(alt, pick)
                or (shorted and alt is not None and not alt.get(SPEC_NET_MERGE)
                    and not alt.get(SPEC_NET_SPLIT))):
            if diag is not None:
                diag.record(component="ship_lethal_guard", subject="(sheet)",
                            decision="fallback", rule="frame_split_lethal",
                            rationale=f"combo={'+'.join(sorted(combo or {})) or '{}'}"
                                      f" ships LETHAL {pick}; incumbent "
                                      f"{'+'.join(sorted(inc)) or '{}'} ships {alt}")
            _say_verdict(inc, alt)
            return inc, inc_res
    return combo, res
