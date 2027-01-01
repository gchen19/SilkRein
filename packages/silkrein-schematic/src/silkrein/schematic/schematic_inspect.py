"""Read-only legibility inspection of an emitted ``.kicad_sch``.

Phase R0 of the schematic-refinement arc: expose the boundary-score and
obstacle-pool data — already the system's internal legibility language — to MCP
agents and operators as a reasoning surface. ``score_schematic`` returns the
tiered violation report; ``describe_schematic_region`` answers "what's in this
rectangle" against both obstacles and violations.

Neither function mutates anything; both re-derive their view from the file on
disk, so they are safe to call repeatedly and reflect exactly what KiCad renders.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from silkrein.core.unrun_check import TOOL_FAILURES, mark

from .authoring.sch.boundary_score import score_schematic as _score_schematic
from .authoring.sch.obstacle_pool import Obstacle
from .authoring.sch.obstacle_pool_parser import build_pool_from_sch
from .authoring.sch.plain_crossing import drawn_by_rule

_BBox = tuple[float, float, float, float]


def _obstacle_to_dict(ob: Obstacle) -> dict:
    """Serialize one obstacle to a JSON-friendly dict (the agent's handle on a
    rendered element). ``name`` is the human ref/net (``R1``, ``R1.2``, ``GND``)."""
    return {
        "uuid": ob.uuid,
        "kind": ob.kind.value,
        "name": ob.name,
        "anchor": [round(ob.anchor[0], 3), round(ob.anchor[1], 3)],
        "bbox": [round(c, 3) for c in ob.bbox],
        "rotation_deg": ob.rotation_deg,
        "mutability": ob.mutability.value,
        "lib_id": ob.lib_id,
    }


def _rects_overlap(a: _BBox, b: _BBox) -> bool:
    return not (a[2] < b[0] or a[0] > b[2] or a[3] < b[1] or a[1] > b[3])


def _point_in_rect(pt: tuple[float, float], r: _BBox) -> bool:
    return r[0] <= pt[0] <= r[2] and r[1] <= pt[1] <= r[3]


LENSES = ("production", "eyeball")

# The eyeball-truth flag set (SR-1439): every opt-in detector ON plus the faithful
# pin-text model — EXACTLY the call ``corpus_render.diagnose`` makes, which is
# the frame the demo-regen canary (SR-986) ratchets and ``evals/grade.py``
# grades. ``tests/test_schematic_inspect_lens_1439.py`` captures diagnose's
# real kwargs and asserts they equal this dict, so the two cannot drift
# silently. (Kept here rather than imported from ``corpus_render`` so the
# inspection surface does not become an import edge into the verification
# package — a change there must not re-select this module's tests, and vice
# versa.)
EYEBALL_SCORE_KWARGS: dict = {
    "detect_net_merge_pins": True,
    "detect_overlay_short": True,
    "detect_annotation_stack": True,
    "detect_pin_text_pile": True,
    "detect_glyph_pierce": True,
    "detect_divider_floaters": True,
    "detect_text_eclipse": True,
    "detect_outside_sheet": True,
    # SR-1870: the caption ruler (SR-1289) joins the EYEBALL lens only. SR-1802
    # measured it 62 % phantom (30 of 48 HARDs had zero shared ink against a
    # ``kicad-cli sch export svg`` oracle) and fixed the four causes; it now
    # reports 4 HARD + 17 SOFT over the 101 routine goldens, zero phantoms at
    # HARD, moving 19 of them. It stays OFF in the PRODUCTION/selector lens,
    # which ``score_schematic``'s own default keeps False: that frame drives
    # lever picks via ``invariants.shipped_lex``, and the flip waits for SR-1781
    # to drive the population toward zero.
    #
    # ⚠ Adopting it HERE is not free, and the issue's premise that it would be
    # was wrong: ``legibility_floor.legibility_measure`` scores through
    # ``corpus_render.diagnose`` — THIS lens, not the production one — and
    # ``label_over_annotation`` is in its ``LEGIBILITY_KINDS`` at a statically
    # ``hard`` tier ratcheted toward zero. That is why SR-1870 also SPLIT the
    # kind: the benign perpendicular crossing is now
    # ``wire_crosses_annotation_band`` and is in neither the floor's nor the
    # rescue's kind set, so only the 2 real strike-throughs among the enrolled
    # fixtures move the floor (blessed with a ``note_1870`` each). Without the
    # split, 4 readable grazes entered a hard-tier floor. EMISSION is unaffected
    # (``test_golden_harness`` 103 passed) even though ``glue_stages_refine``'s
    # accept gates and ``registry_rescue._final_frame_legibility`` also read
    # ``diagnose``.
    "detect_wire_through_caption": True,
    # SR-1626: a foreign wire no label names, across a power glyph's ink
    # (``unnamed_glyph_short.py``). Runs only in the ink frame, so every
    # emission-deciding ``diagnose(..., ink_overlaps=False)`` call is untouched.
    "detect_unnamed_glyph_short": True,
    # SR-1605: a wire run leaving its subsystem frame / detouring past the route
    # around the bodies (``wire_detour.py``), SOFT. ``corpus_render.diagnose``
    # turns it OFF in the ``ink_overlaps=False`` frame every emission-deciding
    # call pins, so it reports and never decides.
    "detect_wire_detours": True,
    # SR-2036: a foreign wire across a global / hierarchical label's flag
    # (``wire_across_flag.py``), SOFT. Same shape as the detour reporter above:
    # OFF in the ``ink_overlaps=False`` frame, so it reports and never decides —
    # except in ``one_global_label``, which places its flag through this lens.
    "detect_wire_across_flag": True,
    # SR-2461: a foreign wire across a plain net label's text, perpendicular to its
    # reading direction (``label_crossed_by_foreign_wire.py``), SOFT — the
    # plain-label twin of the flag reporter above. OFF in the
    # ``ink_overlaps=False`` frame and in ``score_schematic``'s default, in neither
    # the floor's nor the rescue's kind set; SOFT, so outside the SR-126 guard's
    # ``(lethal, hard)`` ink clause; and ``one_global_label`` pins it OFF
    # (``REPORT_ONLY_KWARGS``) — it reports and never decides.
    "detect_label_crossed_by_foreign_wire": True,
    # SR-2165: a part's caption against another part's body / caption, or read as
    # one Reference/Value block with it (``caption_crowding.py``), SOFT. Same
    # shape again: OFF in the ``ink_overlaps=False`` frame, in neither the floor's
    # nor the rescue's kind set — it reports and never decides.
    "detect_caption_crowding": True,
    # SR-2177: a label's text drawn along its own wire / pin line
    # (``label_struck_by_own_wire.py``), HARD. Same shape again: OFF in the
    # ``ink_overlaps=False`` frame and in ``score_schematic``'s default, in neither
    # the floor's nor the rescue's kind set — it reports and never decides.
    "detect_label_struck_by_own_wire": True,
    # SR-2015/SR-2059: a power glyph drawn back along the pin it is anchored on
    # (``glyph_into_own_pin.py``), HARD. Same shape again: OFF in the
    # ``ink_overlaps=False`` frame and in ``score_schematic``'s default, in neither
    # the floor's nor the rescue's kind set — it reports and never decides. PR
    # SR-2361 landed the kind but held it out of this lens while SR-2314's PWR_FLAG
    # overrides put 20 of them on 11 goldens; with SR-2314 and SR-2382 merged the
    # 101 routine goldens carry 1 (tps56a37's de-stacked ERC flag, on the
    # ledger in ``tests/test_glyph_into_own_pin_2059.py``) and the 97 hand
    # references 0 (measured 2026-11-06 on 56e65498).
    "detect_glyph_into_own_pin": True,
    # SR-2599: a subsystem frame's border drawn through a symbol body
    # (``frame_through_body.py``), HARD. Same shape again: OFF in the
    # ``ink_overlaps=False`` frame and in ``score_schematic``'s default, in neither
    # the floor's nor the rescue's kind set — it reports and never decides.
    "detect_frame_through_body": True,
    # SR-2755: a wire drawn back along a part's pin line to its body edge
    # (``wire_along_own_pin.py``), HARD. Same shape again: OFF in the
    # ``ink_overlaps=False`` frame and in ``score_schematic``'s default, in neither
    # the floor's nor the rescue's kind set — it reports and never decides.
    "detect_wire_along_own_pin": True,
    # SR-3383: a foreign wire drawn across a small part's lead, pin tip to origin
    # (``wire_through_lead.py``), HARD. The ``wire_along_own_pin`` shape: in
    # neither the floor's nor the rescue's kind set; the ``ink_overlaps=False``
    # frame and ``score_schematic``'s default follow
    # ``wire_through_lead.IN_SHIP_FRAMES`` (OFF).
    "detect_wire_through_lead": True,
    # #559: a two-pin part's lead drawn through a net label (``lead_through_label.py``),
    # HARD. Same shape: OFF in the ``ink_overlaps=False`` frame and in
    # ``score_schematic``'s default, in neither the floor's nor the rescue's kind set.
    "detect_lead_through_label": True,
    # SR-3140: a wire crossing with one wire split AT the crossing point
    # (``split_crossing.py``), SOFT. Same shape again: OFF in the
    # ``ink_overlaps=False`` frame and in ``score_schematic``'s default, in neither
    # the floor's nor the rescue's kind set, pinned OFF in ``one_global_label`` —
    # it reports and never decides.
    "detect_split_wire_crossings": True,
    "faithful_pin_text": True,
}


def _lens_kwargs(lens: str, *, detect_net_merge: bool,
                 detect_annotation_stack: bool) -> dict:
    """SR-1439: the scorer flag set for a named lens.

    ``"production"`` is the SELECTION frame — ``boundary_score.score_schematic``'s
    bare defaults, the frame the lever selector, ``refine_region``'s accept gate
    and the corpus floors (``shipped_lex``) measure on. ``"eyeball"`` is
    ``corpus_render.EYEBALL_SCORE_KWARGS`` — every opt-in detector ON plus the
    faithful pin-text model — the frame the demo-regen canary (SR-986) ratchets
    and ``evals/grade.py`` grades. They are deliberately different (SR-628, SR-126):
    the production frame keeps most opt-ins out of SELECTION (``detect_overlay_short``
    joined its defaults in SR-1536), and it sizes pin text as a
    keepout the placer must respect rather than as the ink KiCad draws. Measured
    on pic_programmer (SR-1439) the two read (0, 1, 86, 28) vs (0, 9, 38, 42) for
    the SAME file — 77 of the 86 production SOFTs are pin-text keepouts with no
    glyph under them, and 8 of the 9 eyeball HARDs are invisible to the
    production frame. Compare same-lens numbers only.

    SR-2840: the corpus floors now read ``shipped_lex`` through
    ``invariants.READER_LENS_KWARGS`` (a wire ending on a pin's own tip is not
    ``wire_over_pin_text`` for that pin's name). This function does NOT add it,
    on purpose: ``one_global_label`` places its flag through these kwargs inside
    emission, and ``refine_region`` gates on — and reports its before/after ``lex``
    in — the bare production frame, which ``score_schematic_report`` must keep
    re-scoring to (``tests/test_schematic_refine.py``); the eyeball lens it asks only
    whether a turn adds a LETHAL or a HARD (#1304). So a production report
    can read up to one SOFT per connected named pin above a recorded floor; the
    eyeball lens (faithful pin text) never listed them."""
    if lens not in LENSES:
        msg = f"unknown lens {lens!r}; expected one of {LENSES}"
        raise ValueError(msg)
    kw = {"detect_net_merge": detect_net_merge,
          "detect_annotation_stack": detect_annotation_stack}
    if lens == "eyeball":
        kw.update(EYEBALL_SCORE_KWARGS)
    else:
        # #443: a foreign body / caption / net name in an IC's pin-name strip
        # (``pin_label_strip.py``, SOFT) — reported in THIS lens only. Not in
        # ``EYEBALL_SCORE_KWARGS``: that is ``corpus_render.diagnose``'s ink frame,
        # which selection-stage guards read with their SOFT tier held
        # (``lever_wire_first.shipped_not_worse`` via ``ship_guard.shipped_ink_lex``),
        # so a kind there would be a selection input. ``one_global_label`` pins it OFF.
        kw["detect_pin_label_strip"] = True
        kw["detect_lead_through_label"] = True      # #559: reported here too, never ranked by
    return kw


def score_schematic_report(
    sch_path: str,
    *,
    spec: Optional[dict] = None,
    detect_net_merge: bool = True,
    detect_annotation_stack: bool = False,
    resolve_item_names: bool = True,
    lens: str = "production",
    composition: bool | None = None,
    by_rule: bool | None = None,
) -> dict:
    """Score an emitted ``.kicad_sch`` and return the tiered boundary report.

    ``composition`` (issue #158): attach the REPORT-ONLY composition detectors
    (``authoring.sch.composition_report`` — detached decouplers and pull-ups, a
    caption nearer a foreign part, reversed power flow, a label where a wire
    fits, text or a power glyph over a bus, a bus entry with no wire, a label over
    the name of a supply symbol) under a
    separate ``composition`` key. Default ``None`` means "with the eyeball lens";
    the production report never carries the key unless
    asked. They are counts with refs and mm locations, in NO tier: ``summary``,
    ``lex`` and ``violations`` are the same with and without them.

    ``by_rule`` (#966): whether the rule layout drew the sheet; ``None`` reads it from
    the lock beside the sheet, and a caller that scores a copy without its lock says it.
    On such a sheet a plain crossing of two wires is SOFT and not LETHAL, in both
    lenses (``authoring.sch.plain_crossing``). The search and ``refine_region`` score
    without this, so their lex can hold a LETHAL that this report has as SOFT.

    ``lens`` (SR-1439) picks the scorer frame: ``"production"`` (default — the
    selection / floor frame, byte-for-byte the pre-SR-1439 report) or
    ``"eyeball"`` (the ``corpus_render.diagnose`` frame the demo-regen canary
    and the eval grader use — what a human reviewer flags). See
    :func:`_lens_kwargs` for why they differ and why they are not comparable.
    The report carries ``lens`` so a reader knows which frame a number is from.

    The report is ``BoundaryScore.to_dict()`` — a ``summary`` lex count
    ``(lethal, hard, soft, cosmetic, total)`` plus per-tier ``violations`` lists,
    each violation carrying ``kind``, ``location`` ``(x, y)``, ``overlap_area_mm2``,
    a human ``description``, and ``items`` (the obstacle UUIDs involved).

    When ``resolve_item_names`` (default), each violation also gets ``items_named``:
    the UUIDs resolved to ``{uuid, kind, name}`` so an agent can act by ref
    (``R1``, ``C2``, ``GND``) instead of opaque UUIDs. ``lex`` mirrors
    ``summary`` as a 4-tuple for direct ``<`` progress comparison. ``items_scored`` counts
    the bodies, pins, labels and wires that were looked at.

    Pass ``spec`` (the circuit dict) to also score critical-net proximity
    (decoupler / oscillator placement intent). Pass ``detect_annotation_stack=True``
    to also surface ``annotation_over_annotation`` SOFTs (Reference/Value or
    box-title text merges) — opt-in (default off) because the score-gated refine
    passes are byte-stable without it; see boundary_score.score_pool. Returns
    ``{"ok": False, ...}`` on any parse/score error rather than raising.
    """
    p = Path(sch_path)
    if not p.is_file():
        return {"ok": False, "error": f"schematic not found: {sch_path}"}
    try:
        # SR-1290: same pool the score is taken on — resolve_item_names looks
        # violations' items up in here, so a pool carrying pin-name obstacles
        # the score no longer reports would resolve names for nothing.
        kw = _lens_kwargs(lens, detect_net_merge=detect_net_merge,
                          detect_annotation_stack=detect_annotation_stack)
        pool = build_pool_from_sch(p, drop_hidden_pin_names=True)
        if by_rule is None:
            by_rule = drawn_by_rule(p)
        score = _score_schematic(p, spec=spec, plain_crossing_soft=by_rule, **kw)
    except Exception as e:  # noqa: BLE001 — surface any parse/score failure to the agent
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    report = score.to_dict()
    report["lens"] = lens
    # What was looked at: an empty sheet has no violation either (#846).
    report["items_scored"] = sum(1 for _ in pool.iter_obstacles())
    if resolve_item_names:
        by_uuid = {ob.uuid: ob for ob in pool.iter_obstacles()}
        for tier_list in report["violations"].values():
            for v in tier_list:
                v["items_named"] = [
                    {
                        "uuid": u,
                        "kind": by_uuid[u].kind.value if u in by_uuid else None,
                        "name": by_uuid[u].name if u in by_uuid else None,
                    }
                    for u in v["items"]
                ]
    report["ok"] = True
    report["sch_path"] = str(p)
    report["lex"] = [
        report["summary"]["lethal"], report["summary"]["hard"],
        report["summary"]["soft"], report["summary"]["cosmetic"],
    ]
    if composition if composition is not None else lens == "eyeball":
        report["composition"] = _composition(p, spec)
    return report


def _composition(p: Path, spec) -> dict:
    """The report-only composition block; a failure is reported in the block,
    never raised into the score."""
    from .authoring.sch.composition_report import composition_report
    try:
        return {"ok": True, **composition_report(p, spec)}
    except Exception as e:  # a reporter must not take the score down
        return {"ok": False, "report_only": True, "error": f"{type(e).__name__}: {e}"}


def describe_schematic_region(
    sch_path: str,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    *,
    spec: Optional[dict] = None,
    include_violations: bool = True,
    detect_net_merge: bool = True,
    detect_annotation_stack: bool = False,
    lens: str = "production",
) -> dict:
    """Return the obstacles (and, by default, violations) within a query rect.

    ``lens`` (SR-1439): ``"production"`` (default, unchanged) or ``"eyeball"`` —
    same contract as :func:`score_schematic_report`; the violations listed are
    scored in that frame and the result carries ``lens``.

    The rect is ``(x0, y0)``–``(x1, y1)`` in schematic mm (order-insensitive). An
    obstacle is included if its bbox intersects the rect; a violation is included
    if its ``location`` falls inside the rect OR any of its items' obstacles
    intersect it. This is the "zoom into this section" primitive: an operator (or
    agent acting for them) names a region and gets the elements + defects there,
    in the same boundary-box+score language the placer uses.

    Returns ``{"ok": False, ...}`` on error rather than raising.
    """
    p = Path(sch_path)
    if not p.is_file():
        return {"ok": False, "error": f"schematic not found: {sch_path}"}
    rect: _BBox = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
    try:
        kw = _lens_kwargs(lens, detect_net_merge=detect_net_merge,
                          detect_annotation_stack=detect_annotation_stack)
        # SR-1290: don't list a keepout for pin-name text the symbol hides — the
        # agent reading this region would look for ink that isn't drawn.
        pool = build_pool_from_sch(p, drop_hidden_pin_names=True)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    by_uuid = {ob.uuid: ob for ob in pool.iter_obstacles()}
    in_region = [ob for ob in pool.iter_obstacles() if _rects_overlap(ob.bbox, rect)]
    in_region_uuids = {ob.uuid for ob in in_region}

    out: dict = {
        "ok": True,
        "sch_path": str(p),
        "region": list(rect),
        "lens": lens,
        "obstacle_count": len(in_region),
        "obstacles": [_obstacle_to_dict(ob) for ob in in_region],
    }

    if include_violations:
        try:
            score = _score_schematic(p, spec=spec, plain_crossing_soft=drawn_by_rule(p), **kw)
        except Exception as e:  # noqa: BLE001
            out["violations_error"] = f"{type(e).__name__}: {e}"
            mark(out, e, expected=TOOL_FAILURES, what="describe_schematic_region violations")
            return out
        region_viols: list[dict] = []
        for v in score.all():
            loc_in = _point_in_rect(v.location, rect)
            item_in = any(u in in_region_uuids for u in v.items)
            if loc_in or item_in:
                d = v.to_dict()
                d["items_named"] = [
                    {
                        "uuid": u,
                        "kind": by_uuid[u].kind.value if u in by_uuid else None,
                        "name": by_uuid[u].name if u in by_uuid else None,
                    }
                    for u in v.items
                ]
                region_viols.append(d)
        out["violation_count"] = len(region_viols)
        out["violations"] = region_viols
    return out
