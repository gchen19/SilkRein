"""Board-level net settings and the routing ``.kicad_dru`` emission.

Split out of ``authoring/__init__.py`` in SR-604 — moved verbatim.
"""
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from .declared_net_rules import apply_net_classes, declared_dru_rules, split_pair_classes
from .pcb_writer import (
    CircuitSpec,
)

# Phase 16 Thread C, slice 5 — opt-in post-route return-path stitch via. Not a
# build_pcb path (build_pcb emits unrouted boards); a standalone callable.

if TYPE_CHECKING:
    # SR-601: both are named in build_project's string annotations below.
    # TYPE_CHECKING-only to keep the runtime import graph unchanged.
    pass


# Default "wide" width when a wide_net gives no explicit ``width_mm`` — a modest
# multiple of the fab default track. Kept conservative (2×) so the fallback stays
# routable on dense fine-pitch escapes; a curated recipe should set ``width_mm``.


# Default "wide" width when a wide_net gives no explicit ``width_mm`` — a modest
# multiple of the fab default track. Kept conservative (2×) so the fallback stays
# routable on dense fine-pitch escapes; a curated recipe should set ``width_mm``.
_WIDE_TRACK_MULT = 2.0

def _pad_neck_resolver(circuit):
    """``(net) -> narrowest pad dimension on that net``, or ``None`` (SR-546).

    An impedance width wide enough to hit 50 Ω on a thin 2-layer stackup is
    routinely wider than the pads it connects: the asset tag's declared
    0.90 mm feed against the module's 0.65 mm-pitch ANT pad, which lands
    0.025 mm from its GND neighbour and is a clearance error before it is
    anything else. The correct geometry is a neck at the pad widening out
    once clear, and the pad's own size is the natural default for that neck.

    Best-effort by design: only pads whose footprint is in
    ``FOOTPRINT_CATALOG`` have geometry here. A vendor/library footprint (the
    ANNA-B112's ``C2931350``) returns ``None`` and the author declares
    ``pad_width_mm`` explicitly. Never raises.
    """
    from silkrein.parts.authoring.pcb.pad_offsets import copper_pads

    from .pcb_writer import FOOTPRINT_CATALOG

    def neck_for(net_name: str):
        best = None
        for net in getattr(circuit, "nets", ()) or ():
            if getattr(net, "name", None) != net_name:
                continue
            for ref, pad in getattr(net, "nodes", ()) or ():
                part = next((p for p in circuit.parts if p.ref == ref), None)
                if part is None:
                    continue
                entry = FOOTPRINT_CATALOG.get(part.footprint) or {}
                # #192: a custom pad is the box of its anchor and primitives, not
                # the anchor (5 µm on a comb land, which would neck the net to it)
                for num, _at, size in copper_pads(entry):
                    if str(num) != str(pad):
                        continue
                    try:
                        dim = min(float(size[0]), float(size[1]))
                    except (TypeError, ValueError, IndexError):
                        continue
                    best = dim if best is None else min(best, dim)
        return best

    return neck_for


def _netclass_floors(board, dr):
    """The floors every emitted net class is clamped to (SR-1895): the stricter
    of what the fab PUBLISHES and the board's resolved rule, per field — a
    board override may tighten a floor, or loosen it down to the published
    figure (#748); under that is ``validate_against_fab``'s to refuse, not a
    licence to emit below the fab. Without an override the resolved rule is the
    profile's design default, which is never under the published figure.
    The via drill is also held to the through-hole floor, which is the rule
    KiCad's DRC actually checks a via's drill against. Through-via floors are
    the profile's MECHANICAL ones even on a microvia-capable process: a class
    via is a through via, and ``hdi_design_rules`` relaxing the board-wide
    annular rule for the laser escape does not make a thin mechanical ring
    manufacturable."""
    from silkrein.analysis.analysis.layout_rules_classes import NetClassFloors
    from silkrein.core.authoring.board_spec import get_fab_profile
    from silkrein.core.authoring.fab_capabilities import rule_floor
    profile = get_fab_profile(board.fab_profile)
    return NetClassFloors(
        track_width=rule_floor(profile, "min_track_width_mm", dr.min_track_width_mm),
        clearance=rule_floor(profile, "min_clearance_mm", dr.min_clearance_mm),
        via_diameter=rule_floor(profile, "min_via_diameter_mm", dr.min_via_diameter_mm),
        via_drill=rule_floor(profile, "min_via_drill_mm",
                             max(dr.min_via_drill_mm, dr.min_hole_mm)),
        annular_ring=rule_floor(profile, "min_annular_ring_mm", dr.min_annular_ring_mm),
        microvia_diameter=profile.min_microvia_diameter_mm,
        microvia_drill=profile.min_microvia_drill_mm,
        source=f"fab profile {profile.key}",
    )


def _solve_diff_classes(board, classes: list, patterns: list, impedance_classes: set,
                        diff_pairs_out: list | None) -> None:
    """SR-2641 — on a ``controlled_impedance`` board, solve every targeted
    differential class IN PLACE (:mod:`.diff_pair_impedance`); a solved class
    joins ``impedance_classes`` so the floor clamp keeps its width."""
    if not board.controlled_impedance:
        return
    from silkrein.core.authoring.diff_pair_impedance import solve_diff_pair_classes
    diff = solve_diff_pair_classes(board, classes, patterns)
    impedance_classes.update(r["netclass"] for r in diff if "width_mm" in r)
    if diff_pairs_out is not None:
        diff_pairs_out.extend(diff)


def _outer_copper_m(board) -> float:
    """SR-2886 — the board's F.Cu copper thickness (m), read off the stackup the
    emitter writes for this ``board`` block (``copper_weight_oz`` and an
    explicit ``stackup`` both resolve there). A current-driven track sits on
    an outer layer (``external=True``), so the outer copper is the one the
    ampacity curve needs. Rounded to the pm so 1 oz is exactly 35e-6 — a
    default board stays byte-identical."""
    from silkrein.core.analysis.board_stackup import DEFAULT_COPPER_M
    from silkrein.core.authoring.board_spec_impedance import resolve_stackup
    copper = [ly for ly in resolve_stackup(board)
              if ly.kind == "copper" and ly.thickness_mm > 0]
    return round(copper[0].thickness_mm * 1e-3, 12) if copper else DEFAULT_COPPER_M


def _fit_classes_to_fab(board, dr, classes: list, impedance_classes: set, *,
                        clamps_out: list | None, scaling_out: list | None) -> None:
    """Fit every emitted class to the board's fab, IN PLACE.

    SR-2565: the name-classified templates follow the board's Default the way
    Default follows the fab profile (shrink only; a standard profile is
    byte-identical). Then SR-1895: no class leaves below the fab floor, whichever
    branch built it; an impedance class keeps its solved width (reported, not
    moved). Records go to ``scaling_out`` / ``clamps_out`` when given."""
    from silkrein.analysis.analysis.layout_rules_classes import clamp_netclass_to_floors

    from .netclass_fit import scale_classes_to_fab
    floors = _netclass_floors(board, dr)
    scaled = scale_classes_to_fab(classes, dr, source=floors.source)
    if scaling_out is not None:
        scaling_out.extend(scaled)
    for cls in classes:
        clamps = clamp_netclass_to_floors(
            cls, floors, keep_track_width=cls.get("name") in impedance_classes)
        if clamps_out is not None:
            clamps_out.extend(clamps)


def _board_net_settings(
    circuit: CircuitSpec, *, width_overrides: Optional[dict] = None,
    signal_taxonomy: bool = False, clamps_out: list | None = None,
    scaling_out: list | None = None, diff_pairs_out: list | None = None,
    pair_overrides_out: list | None = None,
) -> Optional[dict]:
    """Build the ``.kicad_pro`` ``net_settings`` block from a BoardSpec.

    Sets the ``Default`` net-class geometry (track / clearance / via) from the
    board's resolved design rules (Phase 14a — the autorouter routes with
    these), then **derives per-net-class rules from the topology** (Phase 14d,
    Thread C): power / ground / high-current / diff-pair classes classified by
    net name via :func:`derive_circuit_layout_rules`, plus literal
    ``netclass_patterns`` assigning each classified net to its class.

    The ``Default`` class stays first and carries the fab-resolved geometry; the
    derived classes are appended with their own standard geometry (wider tracks
    for power/ground, controlled-impedance gaps for diff pairs). Returns
    ``None`` when the spec has no board config and declares no net current, so the
    emitted project omits ``net_settings`` entirely. A board-less spec that does
    declare a ``current_a`` gets the default board's net settings (#685);
    ``pair_overrides_out`` collects the pair classes a current replaced.

    BUG B — net-class TAXONOMY. The power classifier above buckets nets by their
    current-bearing character (Ground / Power / HighCurrent / ampacity-driven
    ``Current_<w>`` / DiffPair) and a recipe widens its ``wide_nets``; everything
    else lands implicitly on ``Default``. That makes the width effectively binary
    for signal nets — a precision LDO's high-impedance SET net, an I2C pull-up,
    and an ordinary control line all share one default. ``signal_taxonomy=True``
    adds the signal side: the residual named signal nets join an explicit, thin
    ``Signal`` class (width = the fab default — thin is correct for these, none
    carry bulk current), so the assignment is a NAMED bucket a fuller policy can
    build on instead of an anonymous catch-all. The power/ground/wide/current
    widths are byte-identical either way (this only re-labels would-be-Default
    signal nets). Off by default ⇒ byte-identical. See
    :data:`_net_taxonomy.FULLER_TAXONOMY_NOTE` for what the control/pull-up/
    sensitive split would additionally require (a per-net role the spec/recipe
    does not carry today).

    SR-1895 — every class in the returned block is clamped to the board's fab
    floors (:func:`_netclass_floors`,
    :func:`~..analysis.layout_rules_classes.clamp_netclass_to_floors`): the
    class templates are fixed numbers and two of them (``DiffPair_USB`` /
    ``DiffPair``, via 0.45/0.20) sit below every standard profile's 0.30 mm
    hole floor. ``clamps_out``, when given, is extended with one record per
    raised field so the build can say what it changed. A class already at or
    above the floors — every class under an HDI profile — is byte-identical.

    SR-2565 — before that clamp the template classes are scaled to the board's
    resolved Default (:func:`.netclass_fit.scale_classes_to_fab`), so on an HDI
    profile Power/Ground/DiffPair shrink with Default instead of keeping the
    standard-process numbers. ``scaling_out`` collects one record per field.

    SR-2641 — on a ``controlled_impedance`` board every differential class with a
    target (``DiffPair_USB`` = 90 Ω by default, or a ``zdiff`` entry in
    ``impedance_targets``) gets the width that hits it on the board's stackup
    (:mod:`.diff_pair_impedance`); ``diff_pairs_out`` collects one record each.
    """
    from .declared_current import held_pair_targets, net_settings_board
    board = net_settings_board(circuit)
    if board is None:
        return None
    from silkrein.analysis.authoring.circuit_to_netgraph import derive_circuit_layout_rules
    from silkrein.core.authoring.board_spec import resolve_design_rules
    dr = resolve_design_rules(board)

    # Topology-derived classes (Default + Power/Ground/DiffPair/...). The patch
    # builds its own Default; we override that one with the fab geometry so the
    # autorouter's catch-all class matches the resolved design rules. Phase 16
    # B′.1: nets carrying an explicit ``current_a`` are sized by the ampacity
    # curve, floored at the fab's min track so a current-driven width is never
    # below what the process can make (currents auto-read from NetSpec.current_a;
    # current-less specs stay byte-identical).
    patch = derive_circuit_layout_rules(
        circuit, fab_floor_mm=dr.default_track_width_mm,
        copper_thickness_m=_outer_copper_m(board), held_pairs=held_pair_targets(board))
    if pair_overrides_out is not None:
        pair_overrides_out.extend(patch.pair_overrides)
    default_cls = next(c for c in patch.classes if c.name == "Default")
    default_cls.clearance = dr.default_clearance_mm
    default_cls.track_width = dr.default_track_width_mm
    default_cls.via_diameter = dr.default_via_diameter_mm
    default_cls.via_drill = dr.default_via_drill_mm
    derived = [c for c in patch.classes if c.name != "Default"]

    classes = [default_cls.to_kicad_dict()] + [c.to_kicad_dict() for c in derived]
    patterns = [{"pattern": a.pattern, "netclass": a.netclass}
                for a in patch.assignments]
    _impedance_classes: set = set()

    # Phase 17 wide-traces: each recipe wide_net gets a dedicated ``Wide_<NET>``
    # class at the requested (or defaulted) width, and a pattern that *replaces*
    # the net's existing class assignment (so the wide width wins unambiguously —
    # the net then matches exactly one pattern). FR honours net-class width
    # (verified), so the exported DSN routes these nets wide. ``None`` width ⇒ a
    # wide default = _WIDE_TRACK_MULT × the fab default track.
    if width_overrides:
        import re as _re
        default_w = _WIDE_TRACK_MULT * dr.default_track_width_mm
        patterns = [p for p in patterns if p["pattern"] not in width_overrides]
        for net, w in width_overrides.items():
            width = float(w) if w is not None else default_w
            # never below the fab floor
            width = max(width, dr.default_track_width_mm)
            cname = "Wide_" + _re.sub(r"[^A-Za-z0-9]+", "_", net).strip("_")
            wide = dict(default_cls.to_kicad_dict())
            wide["name"] = cname
            wide["track_width"] = round(width, 4)
            classes.append(wide)
            patterns.append({"pattern": net, "netclass": cname})

    # SR-544: a net with an impedance target gets its OWN class at the width that
    # actually hits its Z0 on the emitted stackup. This is the half that makes
    # the intent reach the router: KiCad's DSN export writes each net class's
    # ``(rule (width …))`` into the ``.dsn``, and Freerouting honours net-class
    # width (same mechanism the Wide_ classes above ride on). Without it the
    # impedance target was consumed by the stackup solver and dropped, so the
    # one net whose width was explicitly specified came back at
    # ``default_track_width_mm`` — 0.25 mm where 0.90 mm was declared, about
    # 116 Ω into a 50 Ω antenna, and no rule anywhere noticed.
    #
    # The pattern REPLACES any earlier assignment for the same net so the net
    # matches exactly one class. Not floored at the fab minimum on purpose: an
    # impedance width is a measured electrical requirement, and a stackup that
    # cannot make it is SR-493's problem to refuse, not this function's to round.
    if board.controlled_impedance and board.impedance_targets:
        import re as _re

        from silkrein.analysis.analysis.layout_rules import impedance_width_rules_from_board
        try:
            from silkrein.core.authoring.board_spec import solve_impedance_stackup
            _ci = solve_impedance_stackup(board)
        except Exception:
            _ci = None
        for r in impedance_width_rules_from_board(
                board, _ci, pad_neck_for=_pad_neck_resolver(circuit)):
            cname = "Z" + _re.sub(
                r"[^A-Za-z0-9]+", "_", f"{r.z0_ohm:g}_{r.net}").strip("_")
            patterns = [p for p in patterns if p["pattern"] != r.net]
            imp = dict(default_cls.to_kicad_dict())
            imp["name"] = cname
            imp["track_width"] = round(r.width_mm, 4)
            classes.append(imp)
            _impedance_classes.add(cname)
            patterns.append({"pattern": r.net, "netclass": cname})

    # BUG B taxonomy (opt-in): bucket the residual named signal nets — those the
    # power classifier left on Default and no recipe widened — into an explicit
    # thin ``Signal`` class. Width = the fab default (signals don't carry bulk
    # current), so this is a re-label, not a width change; off ⇒ byte-identical.
    if signal_taxonomy:
        from ._net_taxonomy import (
            SIGNAL_CLASS_NAME,
            SIGNAL_CLASS_PRIORITY,
            signal_net_patterns,
        )
        assigned = {p["pattern"] for p in patterns}
        sig_nets = signal_net_patterns(
            circuit, assigned=assigned, width_overrides=width_overrides)
        if sig_nets:
            sig_cls = dict(default_cls.to_kicad_dict())
            sig_cls["name"] = SIGNAL_CLASS_NAME
            sig_cls["priority"] = SIGNAL_CLASS_PRIORITY
            classes.append(sig_cls)
            for net in sig_nets:
                patterns.append({"pattern": net, "netclass": SIGNAL_CLASS_NAME})

    # SR-2641: a differential class with a target gets the width that hits it on
    # this stackup, kept through the floor clamp like an impedance class.
    # #702: a pair the spec declares gets its own class first; the class a net names
    # is applied last, to final geometry.
    split_pair_classes(circuit, classes, patterns)
    records: list[dict] = []
    _solve_diff_classes(board, classes, patterns, _impedance_classes, records)
    _fit_classes_to_fab(board, dr, classes, _impedance_classes,
                        clamps_out=clamps_out, scaling_out=scaling_out)
    apply_net_classes(circuit, classes, patterns, _impedance_classes, records)
    if diff_pairs_out is not None:
        diff_pairs_out.extend(records)

    return {
        "meta": {"version": 4},
        # Default first (carries the fab geometry); derived + wide classes after.
        "classes": classes,
        "netclass_patterns": patterns,
        "netclass_assignments": None,
        "net_colors": None,
    }


# SR-1799: a ``length_class`` net carries a ``(netclass_flag …)`` naming the class,
# and KiCad's ERC raises ``undefined_netclass`` (an ERROR) unless the project
# declares it. Declared NAME-ONLY: a class that sets no field contributes nothing
# to the net's composite class (``"short,Default"``), so no width or clearance
# moves. Priority sits below every geometry-bearing class this module emits.
LENGTH_CLASS_PRIORITY = 30


def length_class_netclass_patch(net_settings: dict | None, circuit) -> dict | None:
    """Declare every ``nets[].length_class`` value as a project net class.

    A spec with no ``length_class`` returns ``net_settings`` unchanged —
    including ``None``, so the ``.kicad_pro`` stays byte-identical.
    """
    wanted = sorted({str(n.length_class) for n in getattr(circuit, "nets", ())
                     if getattr(n, "length_class", None)})
    if not wanted:
        return net_settings
    ns = dict(net_settings) if net_settings is not None else {
        "meta": {"version": 4}, "classes": [], "netclass_patterns": [],
        "netclass_assignments": None, "net_colors": None}
    ns["classes"] = list(ns.get("classes") or [])
    existing = {c.get("name") for c in ns["classes"]}
    for name in wanted:
        if name not in existing:
            ns["classes"].append({"name": name, "priority": LENGTH_CLASS_PRIORITY})
    return ns


def _supersede_envelope_warning(warnings, verdict: str) -> list:
    """Replace the bare "geometry is outside the measured envelope" notice with
    the gate's own verdict, which says the same thing AND what was done about
    it. Every OTHER warning (the calibrated->stripline model degradation, say)
    is independent and must survive.
    """
    return [w for w in warnings
            if "outside the measured envelope" not in w] + [verdict]


def _crosstalk_envelope_gate(report, stack, layer_name, k_target, *,
                             extrapolate: bool):
    """SR-590 — branch on the envelope verdict instead of merely reporting it.

    ``crosstalk_spacing_report`` already answers *was this geometry ever
    measured?* (``report["envelope"]["within"]``), but every caller treated the
    answer as prose: the ``.kicad_dru`` clearance got written from a
    calibrated / width-aware model whether or not that model had ever been
    validated at this (s/h, w/h). An unvalidated number that KiCad's DRC then
    enforces is exactly the "silently wrong output the user would ship"
    failure — so the model that never leaves its envelope, ``"ipc"``, sizes
    the rule instead, and the fallback is named in the rationale.

    Returns the report to use: the original when the verdict is ``within``
    (or absent, or the model already degraded to ``"ipc"``, or when
    ``extrapolate`` opts in), otherwise a fresh IPC-sized report carrying the
    fallback warning. Both carry an ``envelope_gate`` block:
    ``{within, action, model_requested, model, kind, s_over_h, w_over_h,
    envelope, violations, spacing_mm, spacing_mm_requested_model, warning}``.
    """
    env = report.get("envelope")
    used = report.get("model")
    gate = {"within": True, "action": "none", "model": used,
            "model_requested": report.get("model_requested"),
            "spacing_mm": report.get("spacing_mm"), "warning": None}
    if env is None or env.get("within", True) or used == "ipc":
        # ``used == "ipc"`` covers the model that HAS no envelope and the
        # request that already degraded to it (calibrated on a stripline
        # layer) — there is nothing left to refuse.
        report["envelope_gate"] = gate
        return report

    geom = (f"kind={env['kind']}, w/h={env['w_over_h']:g}, "
            f"s/h={env['s_over_h']:g}")
    why = "; ".join(env.get("violations") or ()) or "outside the measured grid"
    gate.update({"within": False, "kind": env.get("kind"),
                 "s_over_h": env.get("s_over_h"),
                 "w_over_h": env.get("w_over_h"),
                 "envelope": env.get("envelope"),
                 "violations": list(env.get("violations") or ())})

    if extrapolate:
        gate["action"] = "extrapolated"
        gate["warning"] = (
            f"crosstalk clearance EXTRAPOLATED: model={used!r} sized this rule "
            f"from a geometry outside the measured envelope ({geom}) — {why}. "
            f"Allowed by crosstalk_extrapolate=True; the number carries no "
            f"measured accuracy here.")
        report["warnings"] = _supersede_envelope_warning(report["warnings"],
                                                         gate["warning"])
        report["envelope_gate"] = gate
        return report

    from silkrein.analysis.analysis.impedance import crosstalk_spacing_report

    fallback = crosstalk_spacing_report(stack, layer_name, k_target,
                                        model="ipc")
    was, now = report.get("spacing_mm"), fallback["spacing_mm"]
    gate["action"] = "fallback_to_ipc"
    gate["model"] = fallback["model"]
    gate["spacing_mm"] = now
    gate["spacing_mm_requested_model"] = was
    gate["warning"] = (
        f"crosstalk_model={used!r} REFUSED for this board: {geom} is outside "
        f"the measured envelope — {why}. Fell back to the 'ipc' terms "
        f"(clearance {was:.4g}mm -> {now:.4g}mm), which are pessimistic by "
        f"design and have no envelope to leave. Pass "
        f"crosstalk_extrapolate=True to size from the extrapolated model "
        f"anyway.")
    fallback["warnings"] = _supersede_envelope_warning(report["warnings"],
                                                       gate["warning"])
    fallback["envelope"] = env
    fallback["model_requested"] = report.get("model_requested")
    fallback["envelope_gate"] = gate
    return fallback


def _emit_routing_dru(circuit, pcb_path, *, crosstalk: bool,
                      crosstalk_k_target: float, keepout_areas,
                      length_match: bool = False, bus_groups=None,
                      signal_layer: str = "F.Cu", board_keepout_areas=None,
                      crosstalk_model: str = "ipc",
                      crosstalk_extrapolate: bool = False,
                      crosstalk_report_out: "dict | None" = None,
                      isolation_rules=None):
    """Phase 16 Thread C: write ``<board>.kicad_dru`` with SI routing rules —
    aggressor↔victim crosstalk clearances (slice 1, spacing from the emitted
    stackup), geometric switcher keep-out ``insideArea`` rules (from the
    build_pcb-emitted rule areas), and diff-pair / bus length-skew constraints.
    plus (SR-544/SR-546) per-net controlled-impedance track-width constraints.
    All share one project ``.kicad_dru`` (KiCad ``pcb drc`` loads + enforces it).
    Returns the path, or ``None`` when no rule applies.

    ``crosstalk_model`` (SR-702) picks which measured coupling model sizes the
    clearance — ``"ipc"`` (default, unchanged output), ``"calibrated"`` or
    ``"width_aware"``. See :func:`~..analysis.impedance.crosstalk_min_spacing`
    for the accuracy of each. ``"width_aware"`` needs a trace width, taken from
    the board's resolved default track width: that is the width the signal nets
    will actually be routed at, and the coupling model wants the real geometry,
    not a nominal one.

    ``crosstalk_extrapolate`` (SR-590) is the escape hatch on the envelope gate.
    A calibrated/width-aware model is only measured over the (s/h, w/h) grid it
    was fitted on (``openems.xtalk.CALIBRATED_ENVELOPES``); outside it the
    number is an extrapolation. This used to be a warning string that nothing
    branched on, so an unvalidated model silently wrote an enforceable router
    clearance. It now falls back to ``"ipc"`` — the pessimistic-by-design
    default every board shipped so far was routed against — and says so in the
    rule's rationale. Pass ``True`` to size from the extrapolated model anyway
    (the pre-SR-590 behaviour, still warned). The default ``"ipc"`` model has no
    envelope to leave, so the default path never reaches the gate.

    ``crosstalk_report_out``, when given, is updated in place with the
    :func:`~..analysis.impedance.crosstalk_spacing_report` that sized the rules
    plus an ``envelope_gate`` block recording the verdict — the structured
    counterpart of the free-text rationale, for ``build_project``'s result.

    ``isolation_rules`` (SR-750) is a derived
    :class:`~.isolation_rules.IsolationRuleSet` — the IEC-60601-1-class
    domain-pair spacing mapped to netclass-conditioned ``clearance`` +
    ``creepage`` constraints. These are written FIRST, before every SI /
    keep-out rule: a safety distance is not a routing preference that a later
    block gets to reorder, and reading the top of the file should show what
    the board is certified against. Unlike every other block here, an
    isolation rule set alone is enough to emit the file — a domain-declaring
    spec with no BoardSpec still gets its gate.

    SR-2956: a board whose fab publishes a via-hole floor below the board-wide
    ``min_hole_clearance`` gets it as a via-only rule, last in the file
    (:mod:`.via_hole_rule`)."""
    from silkrein.analysis.analysis.layout_rules import (
        board_keepout_dru_rules,
        crosstalk_dru_rules,
        derive_crosstalk_rules,
        derive_length_match_rules,
        derive_switcher_keepouts,
        impedance_width_dru_rules,
        impedance_width_rules_from_board,
        keepout_dru_rules,
        length_match_dru_rules,
        render_kicad_dru,
    )
    blocks: list[str] = []
    # SR-750: the safety-spacing rules lead the file. See the docstring.
    if isolation_rules is not None and getattr(isolation_rules, "rules", None):
        from .isolation_rules import isolation_dru_rules
        blocks += isolation_dru_rules(isolation_rules)
    graph = None
    if crosstalk or length_match:
        from silkrein.analysis.analysis.annotate import annotate
        from silkrein.analysis.authoring.circuit_to_netgraph import circuit_to_netgraph
        graph = circuit_to_netgraph(circuit)
        annotate(graph)
    if crosstalk and graph is not None:
        from silkrein.analysis.analysis.impedance import crosstalk_spacing_report, parse_stackup
        stack = parse_stackup(pcb_path)
        # The width-aware surface needs the width the traces will really be
        # routed at; the resolved default track width IS that width for the
        # signal nets these rules govern. SR-590: also resolved for
        # ``calibrated``, where it changes no number (the width-BLIND terms
        # ignore it) but is what lets the envelope gate below run at all —
        # an envelope verdict needs a w/h. Still never looked up on the
        # default ``ipc`` path, which stays byte-identical.
        width_mm = None
        if crosstalk_model != "ipc":
            from silkrein.core.authoring.board_spec import resolve_design_rules
            width_mm = resolve_design_rules(
                getattr(circuit, "board", None)).default_track_width_mm
        report = (crosstalk_spacing_report(
            stack, signal_layer, crosstalk_k_target,
            model=crosstalk_model, width_mm=width_mm) if stack else None)
        # SR-590: refuse to size a router constraint from a model outside the
        # geometry it was measured on. Before this the verdict was a warning
        # string and nothing branched on it.
        if report is not None:
            report = _crosstalk_envelope_gate(
                report, stack, signal_layer, crosstalk_k_target,
                extrapolate=crosstalk_extrapolate)
            if crosstalk_report_out is not None:
                crosstalk_report_out.update(report)
        spacing = report["spacing_mm"] if report else None
        if spacing and spacing > 0:
            switch_nets = [n for ko in derive_switcher_keepouts(graph)
                           for n in ko.switch_nets]
            blocks += crosstalk_dru_rules(derive_crosstalk_rules(
                graph, min_spacing_mm=spacing, switch_nets=switch_nets,
                k_target=crosstalk_k_target,
                # Tag only a NON-default model: every board shipped so far was
                # routed against IPC, and stamping that fact retroactively
                # would churn every golden for no information. Warnings always
                # ride along — those are new information by definition.
                model=(report["model"] if report["model"] != "ipc" else None),
                warnings=report["warnings"]))
    # #687: before the length-match rules, so an asked-for pair skew (the last
    # matching rule wins in KiCad) replaces the default one written here.
    diff_target_blocks, pair_skew_blocks = diff_pair_dru_blocks(circuit)
    blocks += declared_dru_rules(circuit, pair_skew_blocks)     # #702: + the nets' own rules
    if length_match and graph is not None:
        blocks += length_match_dru_rules(
            derive_length_match_rules(graph, bus_groups=bus_groups))
    if keepout_areas:
        blocks += keepout_dru_rules(keepout_areas)
    # SR-496: the zone's own flags are autorouter / fill hints — THIS rule is
    # what kicad-cli pcb drc enforces against a declared keep-out.
    if board_keepout_areas:
        blocks += board_keepout_dru_rules(board_keepout_areas)
    # SR-544/SR-546: make KiCad's own DRC check routed width against the impedance
    # intent. Nothing did before — a net declared 50 Ω, routed at the 0.25 mm
    # default, still reported 0 DRC errors. ``min`` is the SR-546 neck so a legal
    # fine-pitch pad escape isn't flagged; ``max`` is the impedance width so a
    # default-width route is.
    _board = getattr(circuit, "board", None)
    if _board is not None and getattr(_board, "controlled_impedance", False):
        try:
            from silkrein.core.authoring.board_spec import solve_impedance_stackup
            _ci = solve_impedance_stackup(_board)
        except Exception:
            _ci = None
        blocks += impedance_width_dru_rules(
            impedance_width_rules_from_board(
                _board, _ci, pad_neck_for=_pad_neck_resolver(circuit)))
        # SR-2641: each solved differential class's target, by name, and its width
        blocks += diff_target_blocks
    # SR-2956: the fab's via-hole floor, for via holes only (see via_hole_rule)
    from silkrein.core.authoring.via_hole_rule import via_hole_clearance_dru_rules
    blocks += via_hole_clearance_dru_rules(_board)
    if not blocks:
        return None
    dru = Path(pcb_path).with_suffix(".kicad_dru")
    dru.write_text(render_kicad_dru(blocks))
    return dru


def diff_pair_dru_blocks(circuit) -> tuple[list[str], list[str]]:
    """``(the zdiff, gap-band and uncoupled-length rules, the skew rules)`` for
    ``circuit``'s board, from the same net settings the ``.kicad_pro`` was
    written from; the neck is the narrowest pad any net of the class lands on
    (SR-546). Two ``[]`` off a controlled-impedance board.

    Lives here, beside the net settings it reads, so the pair math in
    :mod:`.diff_pair_impedance` does not import this module (SR-3087)."""
    board = getattr(circuit, "board", None)
    if board is None or not getattr(board, "controlled_impedance", False):
        return [], []
    from silkrein.core.authoring.diff_pair_coupling import pair_band_rules, pair_skew_rules
    from silkrein.core.authoring.diff_pair_impedance import diff_pair_dru_rules
    records: list[dict] = []
    ns = _board_net_settings(circuit, diff_pairs_out=records) or {}
    solved = [r for r in records if "width_mm" in r]
    if not solved:
        return [], []
    neck_of = _pad_neck_resolver(circuit)
    nets_of: dict[str, list[str]] = {}
    for p in ns.get("netclass_patterns") or ():
        nets_of.setdefault(str(p.get("netclass")), []).append(str(p.get("pattern")))

    def neck_for_class(name: str):
        necks = [n for n in (neck_of(net) for net in nets_of.get(name, ())) if n]
        return min(necks) if necks else None

    return (diff_pair_dru_rules(solved, neck_for_class) + pair_band_rules(solved),
            pair_skew_rules(solved))
