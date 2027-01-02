"""SR-766 — the declared-intent consumer matrix.

The SR-544 defect class is **declared intent silently dropped at a stage
boundary**, and it has recurred enough times to be a class, not a coincidence:
SR-544 (`impedance_targets` width dropped before routing — a 50 ohm net routed at
116 ohm, no warning), SR-548 (`rotation_deg` honoured by the PCB side, dropped by
the schematic emitter), SR-547 (a keep-out net exception dropped at DSN export),
SR-719/SR-754 (a tool absent from two hand-maintained lists).

Each got a point fix. Nothing prevented the NEXT intent field from shipping with
a consumer that never sees it. This module is that prevention: every field on
the spec surface is listed here with the stages that read it, and
``test_intent_consumer_matrix_766`` fails when a dataclass field exists with no
entry. **A new intent field cannot land without its author declaring who
consumes it.**

⚠ This matrix is DECLARED, not generated, and that is deliberate. Building it by
static census three different ways gave three different answers:

* a hand-written stage->paths map reported 3 orphaned fields
  (``target_thickness_mm``, ``copper_weight_oz``, ``inner_copper_weight_oz``) —
  all three are consumed by ``authoring/board_spec.py``, which the map simply
  omitted. "Orphan" was an artifact of the map;
* excluding the module that DEFINES the dataclass then reported those same
  fields as single-consumer — wrong again, because ``board_spec.py`` both
  defines ``BoardSpec`` and consumes those fields in its stackup solve;
* counting bare name matches over-reports: ``_stackup_nlayer(n,
  target_thickness_mm=1.6)`` is a parameter, not a field read.

A generated matrix would bake whichever methodology its author happened to pick
into a gate. A declared one is reviewed by a person and diffed against the
dataclasses, which is what SR-766 asks for.

The stage vocabulary is descriptive, not load-bearing: the GATE only checks that
every field has an entry. Keeping the stages accurate is still worth doing — a
field that reaches exactly one stage is where the SR-544 class bites, and several
below are legitimately single-stage by design (``sch_rotation_deg`` is
schematic-only on purpose).

Seeded from an attribute-read census on 2026-09-04; corrected by hand.
"""
from __future__ import annotations

#: ``"<Dataclass>.<field>" -> [stage, ...]`` — the stages that READ the field.
#: An empty list is a declaration that NOTHING consumes it yet; that is allowed
#: (a field may land before its consumer) but it is the SR-544 shape, so say so in
#: a comment when you add one.
INTENT_CONSUMERS: dict[str, list[str]] = {
    # SR-2564: read by the placer (authoring/pcb/decap_underside.wanted_caps).
    'BoardSpec.backside_decouplers': ['place'],
    # SR-2947: read by decap_underside.place_with_underside.
    'BoardSpec.backside_decoupler_plan': ['place'],
    'BoardSpec.controlled_impedance': ['other', 'pcb', 'proj', 'quote', 'stackup'],
    'BoardSpec.copper_weight_oz': ['quote', 'stackup'],
    'BoardSpec.density': ['other', 'pcb', 'place', 'stackup'],
    'BoardSpec.design_rules': ['other', 'pcb', 'stackup'],
    # #968: written to the project's text_variables; the antenna gate and the fab export read it.
    'BoardSpec.enforce_antenna_corners': ['em', 'other', 'proj'],
    'BoardSpec.silk_references': ['pcb'],
    'BoardSpec.fab_profile': ['mcp', 'other', 'pcb', 'quote', 'stackup'],
    # #499: a record of the spec's spelling, reported by build_project's note.
    'BoardSpec.fab_profile_requested': ['other'],
    'BoardSpec.fab_stackup': ['quote', 'stackup'],
    'BoardSpec.fiducials': ['other', 'pcb', 'proj', 'stackup'],
    # #163: read by authoring.ground_pour_default.decide before the board is written.
    'BoardSpec.ground_pour': ['pcb'],
    'BoardSpec.impedance_solve': ['pcb', 'proj', 'route', 'stackup'],
    'BoardSpec.impedance_targets': ['analysis', 'other', 'pcb', 'route', 'stackup'],
    'BoardSpec.inner_copper_weight_oz': ['quote', 'stackup'],
    'BoardSpec.keepouts': [
        'analysis', 'mcp', 'other', 'pcb', 'proj', 'recipe', 'route', 'stackup'
    ],
    # SR-3112: read after the board is written (authoring.stackup_decision and
    # layer_count_note): the unset-layers warning and the decision's basis.
    'BoardSpec.layers_declared': ['other', 'pcb'],
    'BoardSpec.layers': [
        'analysis', 'em', 'other', 'pcb', 'quote', 'recipe', 'route', 'stackup'
    ],
    'BoardSpec.mask_epsilon_r': ['stackup'],
    'BoardSpec.mask_over_laminate_mm': ['stackup'],
    'BoardSpec.mask_thickness_mm': ['pcb', 'stackup'],
    'BoardSpec.mounting_holes': ['pcb', 'quote', 'stackup'],
    'BoardSpec.cutouts': ['pcb', 'place'],
    'BoardSpec.outline_edges': ['pcb'],
    'BoardSpec.origin_mm': ['pcb', 'place', 'stackup'],
    'BoardSpec.outline_polygon': ['other', 'pcb', 'place', 'quote', 'stackup'],
    'BoardSpec.size_mm': [
        'analysis', 'em', 'extract', 'other', 'pcb', 'place', 'quote', 'route', 'sch',
        'stackup'
    ],
    'BoardSpec.stackup': ['analysis', 'other', 'pcb', 'stackup'],
    # SR-3112: "recommended" = recommend_stackup chose fab_stackup. A record, not
    # a layer: stackup_decision writes it to the project's text_variables.
    'BoardSpec.stackup_source': ['other', 'proj'],
    'BoardSpec.surface_finish': ['pcb', 'quote', 'stackup'],
    'BoardSpec.target_thickness_mm': ['quote', 'stackup'],
    'CircuitSpec.annotations': ['other', 'sch'],
    'CircuitSpec.board': ['analysis', 'em', 'other', 'pcb', 'proj'],
    # #162: a mark, not an intent: the verdict and the stacked guard judge drawn shapes.
    'CircuitSpec.by_shape': ['pcb'],
    # #365: folded into each member's subsystem/sheet at parse (sch grouping, sheet
    # planner); ``board_subsystems`` read by the board tail; ``motif`` by the Stage-1 check.
    'CircuitSpec.clusters': ['other', 'pcb', 'sch'],
    'CircuitSpec.decoupling': ['other', 'pcb', 'place'],
    'CircuitSpec.isolation': ['mcp', 'other', 'pcb', 'proj', 'quote', 'route'],
    'CircuitSpec.junctions': ['other', 'sch'],
    'CircuitSpec.metadata': ['other', 'sch'],
    'CircuitSpec.nets': [
        'analysis', 'extract', 'other', 'pcb', 'place', 'proj', 'recipe', 'route',
        'sch'
    ],
    'CircuitSpec.parts': [
        'analysis', 'extract', 'other', 'pcb', 'place', 'proj', 'recipe', 'sch'
    ],
    'CircuitSpec.placement': ['pcb'],
    'CircuitSpec.placement_prefs': ['pcb'],
    'CircuitSpec.review_strictness': ['other'],
    # #364: read by the sheet planner (order, title, paper, split policy) and the
    # hierarchy emitter; the board never reads it.
    'CircuitSpec.sheets': ['other', 'sch'],
    'NetSpec.consumers': ['other', 'pcb', 'sch'],
    'NetSpec.current_a': ['analysis', 'other', 'pcb', 'recipe'],
    'NetSpec.direction': ['analysis', 'other', 'pcb', 'sch'],
    # #155: read by sch/port_direction.sheet_port_shape (hierarchy.py).
    'NetSpec.direction_by_sheet': ['other', 'sch'],
    'NetSpec.driver': ['analysis', 'other', 'place', 'sch'],
    'NetSpec.isolation_domain': ['other', 'pcb'],
    # #688: the schematic flag and a name-only net class; length_class_note warns that
    # a "matched" net gets no skew rule from it.
    'NetSpec.length_class': ['other', 'pcb'],
    # #702: net class + .kicad_dru, the project's text_variables record, the net graph's tags.
    # impedance_ohm becomes a board.impedance_targets entry at parse.
    'NetSpec.diff_pair_with': ['analysis', 'pcb', 'proj'],
    'NetSpec.impedance_ohm': ['analysis', 'pcb', 'proj', 'stackup'],
    'NetSpec.max_length_mm': ['analysis', 'pcb', 'proj'],
    'NetSpec.net_class': ['analysis', 'pcb', 'proj'],
    'NetSpec.voltage_v': ['analysis', 'pcb', 'proj'],
    'NetSpec.name': [
        'analysis', 'em', 'extract', 'mcp', 'other', 'pcb', 'place', 'proj', 'quote',
        'recipe', 'route', 'sch', 'stackup'
    ],
    'NetSpec.net_style': ['other', 'pcb', 'sch'],
    'NetSpec.nodes': ['analysis', 'extract', 'other', 'pcb', 'place', 'proj', 'recipe', 'sch'],
    'NetSpec.purpose': ['other', 'pcb', 'sch'],
    'NetSpec.pwr_flag': ['sch'],
    'NetSpec.show_purpose': ['other', 'sch'],
    'PartSpec.at_mm': ['analysis', 'other', 'pcb', 'recipe', 'sch', 'stackup'],
    'PartSpec.criticality': ['other', 'pcb', 'sch'],
    'PartSpec.decouples': ['other', 'pcb', 'place', 'sch'],
    'PartSpec.dnp': ['other', 'pcb', 'sch'],
    'PartSpec.edge': ['place'],
    'PartSpec.extra_units': ['other', 'sch'],
    'PartSpec.footprint': ['analysis', 'mcp', 'other', 'pcb', 'place', 'recipe', 'sch'],
    'PartSpec.isolation_domain': ['other', 'pcb'],
    'PartSpec.isolation_rating': ['other'],
    'PartSpec.label_pins': ['pcb'],
    # SR-1992: writer-owned (the sch_gd grouping sets it, layout reads it) — not parsed
    # from a spec and not emitted, so it is declared here only because it is a field.
    'PartSpec.layout_group': ['sch'],
    # SR-2003: writer-owned twin of ``layout_group`` (is that name the grouping's own?).
    'PartSpec.layout_group_invented': ['sch'],
    'PartSpec.sheet_generated': ['pcb'],     # set by the build, not read from a spec (#1335)
    'PartSpec.layer': [
        'analysis', 'em', 'other', 'pcb', 'place', 'recipe', 'route', 'sch', 'stackup'
    ],
    'PartSpec.mirror': ['sch'],
    'PartSpec.pcb_at_mm': ['pcb', 'place'],
    'PartSpec.pcb_rotation_deg': ['pcb'],
    'PartSpec.pin_labels': ['pcb'],
    'PartSpec.pin_map': ['pcb'],
    # #854: read by the spec check (spec_check_supply); nothing is drawn from it.
    'PartSpec.no_connect': ['other'],
    # #1301: the same, of a whole part.
    'PartSpec.unwired': ['other'],
    # #1298: read by the spec check, and off the raw spec by the power map (block_sheets).
    'PartSpec.power_role': ['other', 'sch'],
    # #1302: a rule area in the part's footprint, and the placer's obstacle for it.
    'PartSpec.keepout_diameter_mm': ['pcb', 'place'],
    'PartSpec.placement_hint': ['other', 'sch'],
    'PartSpec.properties': ['analysis', 'other', 'pcb', 'sch'],
    'PartSpec.purpose': ['other', 'pcb', 'sch'],
    'PartSpec.ratings': ['analysis', 'other', 'pcb'],
    'PartSpec.ref': [
        'analysis', 'em', 'extract', 'other', 'pcb', 'place', 'proj', 'recipe',
        'route', 'sch', 'stackup'
    ],
    'PartSpec.role': ['analysis', 'extract', 'mcp', 'other', 'pcb', 'place', 'recipe', 'sch'],
    'PartSpec.rotation_deg': ['other', 'pcb', 'place', 'recipe', 'sch'],
    'PartSpec.sch_rotation_deg': ['sch'],
    # #404: the schematic-only pose keys; the board never reads them (core.authoring.sch.pose).
    'PartSpec.sch_at_mm': ['sch'],
    'PartSpec.sch_rotation_keyed': ['sch'],
    'PartSpec.sheet': ['other', 'pcb', 'proj', 'sch'],
    'PartSpec.spice': ['other', 'pcb', 'sch'],
    'PartSpec.subsystem': ['other', 'pcb', 'place', 'proj', 'sch'],
    'PartSpec.symbol': ['other', 'pcb', 'sch'],
    'PartSpec.unit': ['analysis', 'other', 'pcb', 'recipe', 'sch'],
    'PartSpec.value': ['analysis', 'extract', 'other', 'pcb', 'sch'],
}


def declared_fields() -> set[str]:
    """The keys of the matrix, as ``"<Dataclass>.<field>"``."""
    return set(INTENT_CONSUMERS)


def single_stage_fields() -> dict[str, list[str]]:
    """Fields read by at most one stage — where the SR-544 class bites hardest.
    Reported, not forbidden: several are single-stage by design."""
    return {k: v for k, v in INTENT_CONSUMERS.items() if len(v) <= 1}
