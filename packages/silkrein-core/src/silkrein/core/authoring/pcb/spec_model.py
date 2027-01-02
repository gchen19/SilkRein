"""Circuit-spec dataclasses + their enum vocabularies.

Moved verbatim out of :mod:`kicad_mcp.authoring.pcb_writer` (SR-604); the
original module re-exports every name defined here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from ..board_spec import BoardSpec
from ..isolation import (
    BarrierRating,
    IsolationSpec,
)
from ..ratings import PartRatings
from .cluster_spec import ClusterSpec
from .sheet_spec import SheetSpec

# --- spec data model ---


@dataclass
class PartSpec:
    """One component on the board + schematic.

    ``footprint`` is a catalog key (PCB layer) — see ``FOOTPRINT_CATALOG``.
    Supported passive families: ``"01005"``, ``"0201"``, ``"0402"``,
    ``"0603"``, ``"0805"``, ``"1206"``. Enumerate the live catalog via
    :func:`supported_passive_packages` (or ``sorted(FOOTPRINT_CATALOG)``).

    ``symbol`` is a KiCad library symbol ID (schematic layer) — e.g.
    ``"Device:R"``. Optional; if omitted the schematic writer picks a default
    from ``DEFAULT_SYMBOL_FOR_FOOTPRINT``. PCB emission ignores it.

    ``sheet`` assigns the part to a named hierarchical sub-sheet (Phase 4b-3).
    ``None`` means root-level; all-same / all-None specs keep the flat
    single-sheet emission path. PCB emission ignores ``sheet``.

    ``subsystem`` (Phase 4c) is the rule-engine grouping key. When set, the
    boundary-box pass (R1/R2) draws a labeled rectangle around all parts
    sharing this value on the same sheet. Independent of ``sheet`` for now;
    multiple subsystems can co-habit a sheet.

    ``properties`` (Phase 4c, R7/R16) is a free-form dict of custom symbol
    properties emitted into the schematic and surfaced via
    ``kicad-cli sch export bom``. Reserved keys: ``"Subsystem"`` is set
    automatically from ``subsystem`` when both are missing — passing both
    is fine but they should agree.

    ``role`` (Phase 4c-1c) is the placement-grammar key. When set, the
    role-driven placer seeds the part's initial position into a role-
    specific zone (VIN top, GND bottom, MCU center, decoupling near
    consumer pin, etc.). Un-roled parts fall back to the existing
    force-directed placer. See ``ROLE_ENUM`` for accepted values.

    ``dnp`` (Phase 4c-3a, R11) marks a part as Do-Not-Populate. Sets
    KiCad's ``(dnp yes)`` symbol-level flag and emits a red ``DNP``
    text-box callout adjacent to the part on every sheet it appears on.

    ``purpose`` (Phase 4c-annotate, R21) is free-form agent-readable
    rationale: what this part does in context, how it relates to its
    neighbors, why it was chosen. Single sentence to a paragraph.
    Round-trips through KiCad as ``(property "Purpose" "<text>")`` on
    the symbol; surfaces in BOM export and Symbol Fields Editor without
    any custom KiCad config. Multi-line strings (``\\n`` separators) are
    preserved verbatim. Agent-driven workflows query this via
    :func:`describe_part`.

    ``placement_hint`` (Phase 4c-text-1, R22) is the structured
    natural-language placement channel. Small grammar parsed by
    :func:`_parse_placement_hint`: ``"near U7"`` /
    ``"within 2 mm of U3 pad 1"`` (soft attractive edges in the
    force-directed pass), ``"top edge"`` / ``"bottom edge"`` /
    ``"avoid right side"`` / ``"adjacent to U7 pad 5"`` (hard
    post-convergence clamps that override role-driven placement and
    K11/K13/K15 staged passes — explicit author intent wins). Round-trips
    as ``(property "MCP_PlacementHint" "<text>")`` (hidden by default;
    stripped from BOM via the ``MCP_*`` prefix convention — Decision #5
    in design/phase_4c_text_strategy.md). The placer also runs the same
    parser over ``purpose`` at half weight so naturally-written prose
    cues still influence layout (Decision #6).

    ``criticality`` (Phase 4c-text-2, R23) sets the part's placement
    priority. Three levels:

    - ``"high"``: the placer pins the part's ``at_mm`` exactly (joins
      the existing ``pinned_positions`` set). Use for parts with strict
      EMC / signal-integrity placement: clock crystals, switching reg
      power inductors, sensitive analog frontends. Wins over
      ``placement_hint`` hard cues and over role-driven placement.
    - ``"medium"``: attractive-edge weights involving this part get
      multiplied by 1.5× in the FR loop — measurably tighter clustering
      with its neighbors but no exact-coord guarantee.
    - ``"low"``: BOM/agent metadata only; placer no-op.

    Round-trips as ``(property "MCP_Criticality" "<value>")`` (hidden,
    BOM-stripped). Anything outside ``CRITICALITY_ENUM`` raises
    ``ValueError`` from :func:`parse_spec`.

    ``decouples`` is the explicit, structured decoupling target — the
    documentation that says *which* part (and optionally which pin) this
    cap bypasses. Format ``"<ref>"`` (e.g. ``"U1"``) or ``"<ref>.<pin>"``
    (e.g. ``"U1.1"``, the bypassed power pin). It exists because the
    structural signal is ambiguous: VCC/GND are global rails touching
    every powered part, so a decoupler's shared net cannot identify its
    consumer on a multi-chip sheet (whereas embedding the *purpose* prose
    was already shown unreliable — Phase 4c-text-3). When set, the
    decoupler orientation pass binds straight to this target (and pin)
    instead of inferring it, so the cap orients perpendicular to the
    right edge. Round-trips as ``(property "MCP_Decouples" "<value>")``
    (hidden, BOM-stripped). ``parse_spec`` validates the ``<ref>`` exists.

    ``spice`` (Phase 7a-models) attaches a SPICE simulation model to the
    part so ``kicad-cli sch export netlist --format spice`` emits a usable
    device line (e.g. ``X<ref> … kicad_builtin_opamp``). It's a thin
    passthrough dict whose keys map to KiCad's ``Sim.*`` instance
    properties: ``{"device", "type", "name", "library", "pins", "params"}``
    → ``Sim.Device`` / ``Sim.Type`` / ``Sim.Name`` / ``Sim.Library`` /
    ``Sim.Pins`` / ``Sim.Params``. ``pins`` maps symbol pin numbers to
    model node order (``"3=in+ 2=in- 8=vcc 4=vee 1=out"``). A ``library``
    value of ``"kicad_builtin"`` resolves to KiCad's bundled
    ``Simulation_SPICE.sp`` (carrying ``kicad_builtin_opamp`` etc.) so the
    spec stays machine-independent. Round-trips through the netlist
    exporter, not the spec extractor (out of scope for this slice).

    ``no_connect`` (#854) says which pins are left open on purpose: ``{pin: reason}``
    (a plain list of pins is read with empty reasons). The sheet marks every pin in no net
    as a no-connect either way; the spec check names the supply pins that are not listed.

    ``unwired`` (#1301) says why the whole part is in no net on purpose. With a reason its
    "in no net" and "has no supply" warnings become a waiver the spec check lists; ``""``
    (declared without a reason) waives nothing. A part that is in a net cannot have it.

    ``power_role`` (#1298) says which way the supply goes at a connector, a battery or a test
    point, where names and parts do not show it: ``"input"`` or ``"load"``
    (:data:`POWER_ROLE_ENUM`). The power map of ``compose_sheets`` and the spec check read it.

    ``keepout_diameter_mm`` (#1302) is for a part that is a mounting hole: the circle a screw
    head covers, as ``board.mounting_holes[].keepout_diameter_mm`` is for a hole of the board
    block. No other part, track, via or pour may be in it, on either side.
    """
    ref: str
    value: str
    footprint: str
    at_mm: tuple[float, float] = (100.0, 50.0)
    rotation_deg: float = 0.0
    # Schematic-only mirror flag (Scope E, coupled-system mirroring). ``None`` =
    # no mirror (the byte-identical default). ``"y"`` reflects the symbol across
    # the vertical axis through its origin (KiCad ``(mirror y)``) — flips pins from
    # one side to the other WITHOUT reversing their pin-number order, the way a
    # source IC is mirrored to face its downstream consumer for direct wiring
    # (vs ``rotation_deg=180`` which also reverses the vertical pin order). ``"x"``
    # reflects across the horizontal axis. The schematic geometry helpers
    # (``pin_world_position`` / ``pin_outward_unit`` / body-bbox) honour it; PCB
    # emission ignores it (board placement uses ``pcb_*`` poses).
    mirror: Optional[str] = None
    layer: str = "F.Cu"  # F.Cu or B.Cu
    symbol: Optional[str] = None
    # KiCad symbol UNIT to render for this instance. Multi-unit symbols (dual
    # op-amps, quad gates) split their pins across units — unit 1 = gate A,
    # …, and a shared unit holding the V± supply pins. A placed ``(unit N)``
    # renders only unit N's pins (∪ the unit-0 common pins), so a multi-gate
    # part needs ONE PartSpec per used unit, all sharing the same ``ref`` (KiCad
    # ties them into one component by matching Reference). ``1`` is the
    # single-unit default → byte-identical with every pre-multi-unit spec.
    unit: int = 1
    # ADDITIONAL units to emit COINCIDENT with this part (same ``at_mm``/rotation),
    # all sharing ``ref``. A dual op-amp's gate unit and its shared V± supply unit
    # are drawn on top of each other at one anchor: KiCad renders the gate triangle
    # with the V+/V- stubs poking out (the single-supply op-amp look), and every
    # pin-resolution path (``pin_world_position`` reads the flattened block's whole
    # pin set) already lands the supply pins at ``at_mm + local`` — so coincident
    # emission needs no extra geometry. ``emit_part_symbol`` emits one extra
    # ``(symbol (unit N))`` per entry. Empty default ⇒ byte-identical with every
    # pre-multi-unit spec. The sch_gd pipeline auto-populates this from the netlist
    # (only the units a net actually references — never an unused second gate).
    extra_units: tuple[int, ...] = ()
    sheet: Optional[str] = None
    subsystem: Optional[str] = None
    properties: dict[str, str] = field(default_factory=dict)
    role: Optional[str] = None
    # SR-337: per-part board-edge hint. When set (``left``/``right``/``top``/
    # ``bottom``), the board placer pins this part flush to that Edge.Cuts
    # boundary, oriented pads-outward, before the general placer runs. ``None``
    # ⇒ the placer arranges it normally (byte-identical default). Also implied
    # by ``role == "edge_connector"`` or membership in
    # ``placement_prefs.edge_connectors``: with no edge named the part goes to the
    # ``left`` one while that has room, else to the edge with the most room left. A
    # named edge is kept, and a build whose edge is too full for its parts fails.
    edge: Optional[str] = None
    dnp: bool = False
    purpose: Optional[str] = None
    placement_hint: Optional[str] = None
    criticality: Optional[str] = None
    decouples: Optional[str] = None
    spice: Optional[dict] = None
    no_connect: dict[str, str] = field(default_factory=dict)
    unwired: str | None = None
    power_role: str | None = None
    keepout_diameter_mm: float | None = None
    # Where the footprint goes on the board. ``at_mm`` / ``rotation_deg`` pose the
    # symbol on the schematic sheet, and changing either can redraw the schematic;
    # these two never change it. ``None`` ⇒ the board uses ``at_mm`` /
    # ``rotation_deg``. When the board placer runs, ``explicit_pose_hold`` (SR-3279)
    # holds a part at ``pcb_at_mm`` / keeps its ``pcb_rotation_deg``; a recipe or
    # ``.constraints.json`` entry for the same part wins, and ``pose_override``
    # warns when a value the spec gave was not kept.
    pcb_at_mm: Optional[tuple[float, float]] = None
    pcb_rotation_deg: Optional[float] = None
    # SR-548: the AUTHOR's schematic rotation, as distinct from ``rotation_deg``,
    # which the placer overwrites with its own per-footprint default. Set by
    # ``parse_spec`` only when the spec actually carried a ``rotation_deg``
    # key, so "declared 0°" and "didn't say" stay distinguishable — the whole
    # reason the field was silently dropped before. ``None`` ⇒ the placer's
    # default wins, which is every pre-SR-548 spec, byte-identical.
    #
    # It matters beyond tidiness: rotating a symbol is the obvious first thing
    # to try against a defect like SR-542 (a crystal shorted because its pins are
    # collinear and horizontal), it silently did nothing, and the failure then
    # read as "rotation doesn't help" rather than "rotation was never applied".
    sch_rotation_deg: Optional[float] = None
    # #404: the schematic-only pose keys. ``sch_at_mm`` is the spec's key as written
    # (``None`` when absent); ``sch_rotation_keyed`` says ``sch_rotation_deg`` above
    # came from the spec's ``sch_rotation_deg`` key, which wins over ``rotation_deg``.
    # Only the schematic stage reads them (``core.authoring.sch.pose``); the board
    # reads ``pcb_at_mm`` / ``pcb_rotation_deg``, then ``at_mm`` / ``rotation_deg``.
    sch_at_mm: tuple[float, float] | None = None
    sch_rotation_keyed: bool = False
    # SR-336 v1: opt-in silkscreen pin labels. ``label_pins=True`` makes the PCB
    # emitter write one small ``(gr_text …)`` on the part's silk layer per
    # NETTED pad, carrying the pad's net name, placed just outside the pad on
    # the side away from the footprint centroid (see
    # :func:`_emit_pin_silk_labels`). Pads with no net are skipped. Acts
    # per-part regardless of the build-level ``silk_label_pins`` option.
    # ``pin_labels`` overrides the emitted text per pad number — the spec
    # accepts either a mapping ``{"1": "5V"}`` or a list
    # ``[{"pad": "1", "label": "5V"}]`` — for when the raw net name isn't the
    # friendliest silk text. An override only applies where a label would be
    # emitted anyway (netted pad on a selected part). Both default falsy ⇒
    # byte-identical output for every pre-SR-336 spec.
    label_pins: bool = False
    pin_labels: dict[str, str] = field(default_factory=dict)
    # SR-1922: symbol pin number → footprint pad number, for a part whose symbol
    # and footprint number their pins differently (``Device:Q_NMOS`` is G/D/S,
    # ``SOT-23`` is 1/2/3). Net nodes keep naming the SYMBOL pin; only the board
    # binds through this. Empty ⇒ pins bind to pads of the same name, plus the
    # SOT-23 transistor pinout for letter pins (see ``pcb.pin_pad_map``).
    pin_map: dict[str, str] = field(default_factory=dict)
    # SR-748: electrical-safety isolation domain this part belongs to (e.g.
    # "MAINS", "SELV", "PATIENT"). A tagged NON-barrier part claims every net
    # it touches for that domain — the Layer-2 checker
    # (``authoring.isolation.check_isolation_topology``) verifies no galvanic
    # path crosses domains except through a rated barrier. ``None`` ⇒ the
    # part asserts nothing (byte-identical default).
    isolation_domain: str | None = None
    # SR-748: declares this part a BARRIER part — the only legal domain
    # crossing. Carries the rated insulation level (MOOP/MOPP), working
    # voltage, and the pad-side partition (which pins are galvanically bonded
    # inside the package). Mutually exclusive with ``isolation_domain``: a
    # barrier straddles domains, it doesn't belong to one. ``None`` ⇒ not a
    # barrier (byte-identical default).
    isolation_rating: BarrierRating | None = None
    # SR-764: the part's own electrical ratings (rated V / P / I, value
    # tolerance, ceramic dielectric). ``None`` ⇒ undeclared, and the derating
    # pass reports the part as UNASSESSED rather than passing it silently.
    ratings: PartRatings | None = None
    # SR-1992: the block the schematic writer's GROUPING put this part in, when that is
    # not the block its ``subsystem`` names — today only a support-only block folded
    # into its host (``sch_gd.layer3_judgment.grouping._merge_support_blocks``).
    # WRITER-OWNED, like ``extra_units``: never parsed from a spec, never emitted. It
    # used to be written over ``subsystem`` itself, so the symbol's ``Subsystem``
    # property (and, through the SR-1797 sync, the footprint's) said what a layout
    # heuristic decided instead of what the spec said — ``subsystem_0`` on a part the
    # spec gave no subsystem at all. It is a field, not a side table, because the
    # writer moves a part by ``dataclasses.replace``: nothing else follows the part
    # through placement to the serializer's cluster boxes. Layout reads it through
    # :func:`layout_group_of`; ``None`` ⇒ the spec's ``subsystem`` is the group.
    layout_group: str | None = None
    # SR-2003: True when ``layout_group`` is a name the grouping MADE UP (a Louvain
    # ``subsystem_N``, or the ``misc`` / ``main`` fallbacks) rather than one the spec
    # gave some part. Set with ``layout_group``, by the same writer, and as
    # writer-owned. It is the grouping's own statement of where the name came from —
    # a spec may legitimately call a subsystem ``subsystem_0``, so the string cannot
    # say. Read through :func:`untitled_layout_groups`.
    layout_group_invented: bool = False
    #: ``sheet`` is the one a mixed spec's unnamed parts are drawn on (#767), not the author's.
    sheet_generated: bool = False


def untitled_layout_groups(parts) -> frozenset[str]:
    """The cluster names (``layout_group_of``) that no spec ever wrote — the ones the
    schematic grouping invented (SR-2003). Such a cluster keeps its box and every
    keep-out; it draws no TITLE, because ``subsystem_0`` on the sheet is the layout
    heuristic's bookkeeping, not a name anybody gave the block.

    A cluster is untitled only when EVERY member got there by an invented fold: one
    member whose own ``subsystem`` is the name (or whose fold target the spec named)
    makes it the spec's name, and it is drawn."""
    invented: set[str] = set()
    named: set[str] = set()
    for part in parts:
        group = layout_group_of(part)
        if not group:
            continue
        if (getattr(part, "layout_group", None)
                and getattr(part, "layout_group_invented", False)):
            invented.add(group)
        else:
            named.add(group)
    return frozenset(invented - named)


def layout_group_of(part) -> str | None:
    """The cluster ``part`` is LAID OUT in: the grouping's assignment when it made one
    (``PartSpec.layout_group``, SR-1992), else the spec's ``subsystem``. Every layout
    decision keyed on "which cluster is this part in" — cluster boxes and their
    keep-outs, decoupler → consumer resolution, same-cluster tests — asks this. What
    the spec SAID (the emitted ``Subsystem`` property, sheet planning, the board's
    placement clusters) reads ``part.subsystem``."""
    return getattr(part, "layout_group", None) or getattr(part, "subsystem", None)


# Accepted ``role`` values per design/phase_4c_intent_scope.md §spec-shape.
# Anything outside this set raises ValueError on parse — typos like
# "decoup" or "regulator" should not silently fall through to the
# un-roled placer fallback.
ROLE_ENUM: frozenset[str] = frozenset({
    "power_in",     # external input rail (USB VBUS, DC jack, battery+)
    "power_mgmt",   # LDO, switching reg, charger IC, supervisor
    "decoupling",   # cap glued to a power pin (auto-attaches near consumer)
    "filter",       # RC/LC filter passive
    "mcu",          # processor / FPGA / large digital
    "sensor",       # ADC-attached or I²C/SPI peripheral
    "connector",    # USB, header, DC jack, screw terminal
    "edge_connector",  # SR-337: connector pinned to a board edge, pads-outward
    "test_pad",     # TP_*, scope hooks
    "indicator",    # LED, buzzer
    "protection",   # TVS, fuse, ESD diode
    "passive",      # generic R/C/L without a more specific role
    "digital",      # explicit catch-all
    "analog",       # explicit catch-all
})


# Phase 4c-text-2 R23: PartSpec.criticality enum. Per the strategy doc
# Tier 2 — three levels, each with a different placer behavior. Anything
# outside this set raises ValueError on parse — typos shouldn't silently
# fall through to "high" or get ignored as "low".
CRITICALITY_ENUM: frozenset[str] = frozenset({"high", "medium", "low"})


# SR-337: board-level placement intent. ``density`` trades board area against
# silkscreen room; ``EDGE_ENUM`` names the four Edge.Cuts boundaries an edge
# connector can be pinned to. Anything outside these sets raises ValueError on
# parse — a typo shouldn't silently fall through to the default placement.
DENSITY_ENUM: frozenset[str] = frozenset({"compact", "spaced"})
EDGE_ENUM: frozenset[str] = frozenset({"left", "right", "top", "bottom"})
# #162: how the board placer clusters the interior. ``role`` is the default.
GROUP_BY_ENUM: frozenset[str] = frozenset({"role", "function"})
# #1298: which way the supply goes at a connector (``PartSpec.power_role``).
POWER_ROLE_ENUM: frozenset[str] = frozenset({"input", "load"})


@dataclass
class PlacementPrefs:
    """Board-level placement intent (SR-337) — how the placer should arrange parts.

    All fields default to the historically-silent behaviour, so an absent
    ``placement_prefs`` block (``CircuitSpec.placement_prefs is None``) is
    byte-identical with pre-SR-337 output.

    * ``density`` — ``"compact"`` minimises board area / trace length (the
      historical implicit default); ``"spaced"`` inflates the placement
      courtyard so ref/value/pin silkscreen fits and DRC ``silk_overlap`` stays
      clean. ``None`` ⇒ unspecified: the placer defaults to compact and
      ``build_pcb`` emits a warning naming the chosen default (so the arbitrary
      choice is no longer silent).
    * ``silk_room`` — reserve courtyard clearance for silkscreen labels even
      under ``compact`` (an independent knob: "compact spacing, but leave room
      for the refdes").
    * ``edge_connectors`` — refs forced to the nearest/requested ``Edge.Cuts``
      boundary, oriented pads-outward, before the general placer runs. A part
      with its own ``edge`` field, or ``role == "edge_connector"``, is an edge
      connector too; listing it here (without a per-part ``edge``) puts it on
      the ``left`` edge while that has room, else on the edge with the most room
      left. One with a named ``edge`` stays there: a full edge fails the build.
    * ``keep_together`` — adjacency groups; each inner list of ≥2 refs is packed
      into one placement cluster (reuses the existing cluster/affinity machinery).
    * ``group_by`` (#162, opt-in) — ``"function"`` clusters the board's interior
      by ``subsystem`` / ``sheet``, else by connectivity (a two-pin part goes
      with the part its non-rail net reaches), and orders the groups along the
      power flow. ``None`` / ``"role"`` ⇒ the historical ``subsystem``-then-
      ``role`` clusters.
    * ``reseat_decouplers`` (#162, opt-in) — a ``decouples`` cap that lands past
      the far bound is moved to the nearest legal pose inside it, or the
      placement report says what is in the way.
    """
    density: Optional[str] = None
    silk_room: bool = False
    edge_connectors: list[str] = field(default_factory=list)
    keep_together: list[list[str]] = field(default_factory=list)
    group_by: str | None = None
    reseat_decouplers: bool = False

# Multiplier applied to attractive-edge weights for parts with
# criticality="medium". Picked empirically: 1.5× is enough to visibly
# tighten clustering without dominating signal-net edges (which carry
# weight 1.0).
CRITICALITY_MEDIUM_WEIGHT_MULTIPLIER = 1.5


@dataclass
class NetSpec:
    """A named net + which pads it connects.

    Nodes are ``(part_ref, pad_number)`` pairs. Pad numbers are strings so
    both numeric and alphanumeric pins work.

    ``net_style`` (Phase 4c-3a, R0) is the per-net escape hatch for the
    cross-sheet labelling decision. ``"auto"`` (default) lets the emitter
    decide: 4c-3a heuristic is "global for ≥2 sheets, label for single-
    sheet"; 4c-3b will refine to choose hierarchical for 2-sheet nets when
    the project signals it. Explicit ``"global"`` / ``"hierarchical"`` /
    ``"local"`` override the heuristic per net.

    ``direction`` (Phase 4c-3b, R8) sets the directional shape on
    ``hierarchical_label`` and ``global_label`` emission. ``None`` (default)
    falls back to ``"bidirectional"`` — KiCad's ERC accepts that on either
    end of a port pair. Explicit ``"in"``/``"out"``/``"bidir"``/``"tri"``
    map to KiCad's ``input``/``output``/``bidirectional``/``tri_state``
    shapes respectively. Single-sheet ``(label …)`` ignores the field.

    ``direction_by_sheet`` (#155) is the same statement per sheet: the spec
    writes ``"direction": {"mcu": "out", "sensor": "in"}`` and the parser
    files it here, leaving ``direction`` ``None``. One value per net gave the
    master's sheet and the slave's the same ``(shape output)``. A sheet the
    mapping leaves out falls back to ``driver``, then (hierarchical nets) to
    the pin types, then ``bidirectional`` — ``sch/port_direction.py`` has the
    order. A flat, one-sheet build has no ports and ignores it.

    ``purpose`` (Phase 4c-annotate, R21) is free-form agent-readable
    context for the connection: what it carries, why it exists, what
    drives it, what consumes it. Round-trips as a HIDDEN
    ``(property "MCP_NetPurpose:<net_name>" "<body>")`` on one carrier
    symbol of the net (SR-1102/SR-1411 — the driver part, else the first
    participating part; see ``sch.emit.net_intent_properties``). It
    used to be a ``(text "Purpose: <net_name>: <body>" … (hide yes))``,
    which KiCad DRAWS regardless of the flag; the extractor still reads
    that form as a fallback for pre-SR-1411 references.

    ``show_purpose`` (Phase 4c-text-1, Decision #4) additionally emits
    the prose as a VISIBLE ``(text "Purpose: <net_name>: <body>" …)``
    legend anchored at the first label endpoint (legacy engine). A sheet of the rule layout,
    and each block of ``compose_sheets``, lists its nets of this kind in a table, "Signals",
    under the drawing (#1006).
    Default ``False`` — the field exists for the agent loop, not for
    human readers of the rendered PDF. Set ``True`` for the rare legend
    case (e.g. *"system reset, active-low"* worth surfacing visually).
    Round-trips through the extractor as the presence of that visible
    text.

    ``length_class`` (Phase 4c-text-2, R24) is the schematic-side routing
    classification. Three values: ``"short"`` (priority routing — clock
    signals, reset lines), ``"matched"`` (impedance-controlled — diff pairs,
    parallel buses where length skew matters), ``"long_ok"`` (no length
    constraint — explicitly opting out of routing pressure). On the
    schematic it is KiCad's own carrier (SR-1799): a ``(netclass_flag "" …)``
    directive label on the net's copper whose ``Netclass`` field names the
    class, and the ``.kicad_pro`` declares each class (name only, so no
    width or clearance moves). KiCad then puts the net in that class and
    ``extract_spec`` reads it back off the flag. Nothing on the board acts on
    it: ``"matched"`` names no group, so the build warns that it is
    documentation only and names ``length_match`` / ``bus_groups`` (#688).

    ``driver`` (Phase 4c-text-2, R25) explicitly names the
    ``"<ref>/<pad>"`` that drives this net. R8's hierarchical_label
    shape inference (4c-3b) defaulted to bidirectional for direction-
    less nets; ``driver`` upgrades that to ``output`` on the driver's
    home sheet and ``input`` on every other participating sheet.
    Validated in :func:`parse_spec` — both the ref and pad must
    appear in ``nodes`` (typos that don't validate cause silent
    confusion downstream). Round-trips as a hidden
    ``(property "MCP_NetDriver:<net_name>" "<ref>/<pad>")`` on the
    driver part's symbol instance (SR-1102/SR-1411; ``MCP_`` so the BOM
    post-processor strips it). Wins over ``direction`` when both are
    set; if they conflict (driver on sheet A but direction="in" on
    sheet A) the driver wins and the writer warns.

    ``consumers`` (Phase 4c-text-2, R25) explicitly names the
    consuming endpoints. Same shape as ``driver`` (each entry is
    ``"<ref>/<pad>"``). Used by self-review (4c-text-4 will compare
    documented consumers against actual nodes and flag mismatches).
    Round-trips as a hidden ``(property "MCP_NetConsumers:<net_name>"
    "<ref>/<pad>,...")`` on the same carrier symbol — list-order
    preserved; on a multi-sheet project each sheet carries only its
    own endpoints and the extractor re-unions them (SR-1307).
    """
    name: str
    nodes: list[tuple[str, str]] = field(default_factory=list)
    net_style: Optional[str] = None  # auto | global | hierarchical | local
    direction: Optional[str] = None  # in | out | bidir | tri
    direction_by_sheet: dict[str, str] = field(default_factory=dict)  # {sheet: in|out|bidir|tri}
    purpose: Optional[str] = None
    show_purpose: bool = False
    length_class: Optional[str] = None  # short | matched | long_ok
    driver: Optional[str] = None        # "<ref>/<pad>"
    consumers: list[str] = field(default_factory=list)  # ["<ref>/<pad>", ...]
    # Phase 16 B′.1: the steady-state current this net carries, in **amperes**.
    # When set, the net-class deriver sizes the net's track width from the
    # IPC-2221 ampacity curve (ΔT budget) instead of the name-based default — so
    # a ``+VSOLAR_IN`` carrying 5 A gets a wide trace whatever its name. ``None``
    # ⇒ name-based width (byte-identical). This is the highest-fidelity current
    # source (explicit annotation); IC-rating / rail-role estimation are later
    # B′ refinements.
    current_a: Optional[float] = None
    # SR-319: per-net PWR_FLAG override. ``None`` (default) ⇒ heuristic — the
    # emitter drops exactly one ``power:PWR_FLAG`` on any net that has ≥1
    # ``power_in`` pin and **zero** ``power_out`` pin (an externally-supplied
    # rail with no in-schematic driver: USB VBUS, a ferrite-isolated analog
    # supply), which is what ERC's ``power_pin_not_driven`` check needs.
    # ``True`` forces a flag even when the heuristic would skip it; ``False``
    # suppresses the flag even when the heuristic would add one. Accepts the
    # spelling ``driven_external`` as an alias in the dict spec (a flag *means*
    # "this rail is driven from outside the schematic"). Never double-flags a
    # net that already has a driver.
    pwr_flag: Optional[bool] = None
    # SR-748: explicit isolation-domain tag for this net. Usually inherited
    # from a domain-tagged part instead; the explicit form exists for nets
    # whose parts are all untagged (e.g. a connector-only mains input). The
    # Layer-2 checker reconciles both sources and refuses a conflict.
    # ``None`` ⇒ untagged (byte-identical default).
    isolation_domain: str | None = None
    # #702: what the net says about itself (``core.authoring.net_constraints`` has the
    # rules). ``impedance_ohm`` is the DIFFERENTIAL impedance on a leg of a declared
    # pair; ``voltage_v`` makes the net a supply rail. ``None`` ⇒ byte-identical.
    diff_pair_with: str | None = None
    impedance_ohm: float | None = None
    max_length_mm: float | None = None
    net_class: str | None = None
    voltage_v: float | None = None


NET_STYLE_ENUM: frozenset[str] = frozenset({"auto", "global", "hierarchical", "local"})
NET_DIRECTION_ENUM: frozenset[str] = frozenset({"in", "out", "bidir", "tri"})
# Phase 4c-text-2 R24: NetSpec.length_class enum. Three buckets covering
# the three real PCB-routing modes — fast/short, length-matched (diff
# pairs / parallel buses), or explicitly-relaxed.
LENGTH_CLASS_ENUM: frozenset[str] = frozenset({"short", "matched", "long_ok"})

# Map our short direction codes onto KiCad's full shape names.
DIRECTION_TO_SHAPE: dict[str, str] = {
    "in": "input",
    "out": "output",
    "bidir": "bidirectional",
    "tri": "tri_state",
}
SHAPE_TO_DIRECTION: dict[str, str] = {v: k for k, v in DIRECTION_TO_SHAPE.items()}


@dataclass
class ProjectMetadata:
    """Title-block fields for R10. All optional; only non-empty values are
    emitted into ``(title_block …)``. ``comments`` indices map to KiCad's
    4 comment slots (1..4); extra entries are dropped with a warning."""
    title: Optional[str] = None
    date: Optional[str] = None
    rev: Optional[str] = None
    company: Optional[str] = None
    comments: list[str] = field(default_factory=list)


@dataclass
class Annotation:
    """Free-floating text or labeled callout for the reader (R3 / R15 / R18).

    Renders as ``(text …)`` for ``style="note"`` (no border, plain font),
    or ``(text_box …)`` for ``"warning"`` / ``"callout"`` (bordered, bold).

    ``at_mm`` is the explicit anchor on the page. Without one the note stands beside the parts
    that ``about`` lists (#1006), or under the drawing when it lists none: a note on the whole
    circuit. When ``build_project`` draws several sheets, a note goes to the sheets with parts it
    is ``about``, and one on the whole circuit to the first; ``compose_sheets`` draws none.
    ``rotation_deg`` is honored for vertical labels.
    ``size_mm`` is the text_box rectangle dimension; ignored for plain
    ``text`` style.
    """
    text: str
    at_mm: tuple[float, float] | None = None
    rotation_deg: float = 0.0
    style: str = "note"  # "note" | "warning" | "callout"
    size_mm: tuple[float, float] = (40.0, 5.0)
    font_size_mm: float = 1.27
    about: list[str] = field(default_factory=list)  # references of the parts it explains


@dataclass
class CircuitSpec:
    """Top-level circuit description. A list of parts and a list of nets.

    ``metadata`` (Phase 4c, R10) populates the schematic's title block.
    ``annotations`` (Phase 4c, R3) carry free-text callouts that are
    pure document layer — ERC ignores them; renderers draw them.
    ``junctions`` (Phase 4c, R5 round-trip) carries explicit (x, y)
    junction-dot positions extracted from the source. The full R5
    (compute meets from wire endpoints during fresh emit) is deferred.

    ``review_strictness`` (Phase 4c-text-4, Decision #3 Tier 1) sets the
    base confidence threshold the self-review sub-agent applies when
    deciding which mismatches to surface. ``None`` means "use the
    self-review default" (medium). Validated against
    :data:`REVIEW_STRICTNESS_ENUM`. Currently in-memory only — there is
    no `.kicad_sch` round-trip yet; callers pass a strictness kwarg or
    rely on the default. Consumed exclusively by
    :func:`kicad_mcp.review.self_review`.
    """
    parts: list[PartSpec] = field(default_factory=list)
    nets: list[NetSpec] = field(default_factory=list)
    metadata: Optional[ProjectMetadata] = None
    annotations: list[Annotation] = field(default_factory=list)
    junctions: list[tuple[float, float]] = field(default_factory=list)
    # #364: the optional top-level ``sheets`` block — root page order, title, paper and
    # split policy per sheet. ``None`` ⇒ no block, byte-identical emission.
    sheets: list[SheetSpec] | None = None
    review_strictness: Optional[str] = None  # low | medium | high
    # Phase 14a: board-level configuration (layers, outline, stackup, rules).
    # ``None`` ⇒ the historical 2-layer / bbox-outline emission, byte-identical.
    board: Optional[BoardSpec] = None
    # SR-337: board-level placement intent (density, silk room, edge connectors,
    # keep-together groups). ``None`` ⇒ the historical silent placement,
    # byte-identical.
    placement_prefs: Optional[PlacementPrefs] = None
    # #162: the placement brief (fixed parts, edges, regions, distances). ``None`` ⇒ the
    # cascade placer; an object, even an empty one ⇒ the constraint-driven floorplan.
    placement: dict | None = None
    # #162: placed by that brief, which is done with: its parts are judged in their drawn shape.
    by_shape: bool = False
    # #1305: ``{capacitor: "U3.5"}``, the pin each bypass capacitor is drawn at, worked out once
    # from the spec (``authoring/decoupling.py``) and read by the sheet and the board alike. A
    # part's own ``decouples`` comes first. Empty ⇒ nobody asked; the placer uses its own rule.
    decoupling: dict[str, str] = field(default_factory=dict)
    # SR-748: the domain-pair insulation table (working voltage, MOOP/MOPP
    # level, pollution degree, material group, altitude per pair). The safety
    # analog of ``impedance_targets``: Layer 2 (SR-749) checks barrier ratings
    # against it, Layer 3 (SR-750) derives required creepage/clearance from it.
    # ``None`` ⇒ no safety-spacing intent (byte-identical).
    isolation: IsolationSpec | None = None
    # #365: the declared ``clusters`` block (``cluster_spec.ClusterSpec``). Empty ⇒
    # no block (byte-identical); parse has already folded it into each member's
    # ``subsystem`` / ``sheet``, this keeps the declaration itself.
    clusters: tuple[ClusterSpec, ...] = ()


# Phase 4c-text-4 Decision #3 Tier 1: per-design strictness baseline. The
# three values map to a base confidence threshold in the reviewer.
# Anything outside this set raises ValueError on parse — typos shouldn't
# silently fall through to the default.
REVIEW_STRICTNESS_ENUM: frozenset[str] = frozenset({"low", "medium", "high"})


