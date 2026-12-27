"""Intermediate representation shared across the four layers.

These types are the *contracts between layers* (design doc Part 3.1). They carry
intent and structure but, deliberately, as little geometry as possible until
Layer 1 produces it:

  - Layer 3 emits a `LayoutPlan` (blocks + constraints, NO coordinates).
  - Layer 2 emits `LocalLayout`s (pin-relative geometry for one recognized motif).
  - Layer 1 emits `Geometry` (the full placed/routed result).
  - Layer 0 consumes `Geometry` (validate) and `BoundaryScore` (score).

Nothing here imports a layer module, so the IR has no cycles and can be imported
by tests in isolation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

# A point in schematic mm space (KiCad's native unit).
XY = tuple[float, float]


# ---------------------------------------------------------------------------
# Net-graph view over the spec
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PinRef:
    """A specific pin, e.g. ``U1.10``. ``ref`` is the part designator."""

    ref: str
    pin: str

    @classmethod
    def parse(cls, token: str) -> "PinRef":
        ref, _, pin = token.partition(".")
        return cls(ref=ref, pin=pin)

    def __str__(self) -> str:  # noqa: D105
        return f"{self.ref}.{self.pin}"


@dataclass
class NetGraph:
    """Thin graph view over a ``CircuitSpec`` used by Layers 1–3.

    Holds the source spec plus lazily-built adjacency. This is the single object
    the recognition (Layer 2) and grouping (Layer 3) code reasons over, so the
    rest of the package never touches ``CircuitSpec`` shape directly.

    TODO(step5): build the adjacency maps (net→pins, ref→nets, ref→neighbors).
    Kept as a stub container until a layer needs them, to avoid duplicating the
    net-walking already in ``authoring/subsystem_inference.py``.
    """

    spec: object  # CircuitSpec — typed as object to keep the IR import-light

    def fanout(self, net_name: str) -> int:
        """Number of pins on a net. TODO(step4): implement from spec.nets."""
        raise NotImplementedError("NetGraph.fanout — migration Step 4")

    def nets_of(self, ref: str) -> frozenset[str]:
        """Nets touching a part. TODO(step5)."""
        raise NotImplementedError("NetGraph.nets_of — migration Step 5")


# ---------------------------------------------------------------------------
# Layer 3 output — the LayoutPlan (no coordinates)
# ---------------------------------------------------------------------------

class BlockKind(str, Enum):
    CLUSTER = "cluster"        # a functional group (today: Louvain community)
    TEMPLATE = "template"      # a recognized sub-circuit (Layer-2 motif)


class Axis(str, Enum):
    X = "x"
    Y = "y"


@dataclass
class Block:
    """A unit of placement: a functional cluster or a recognized template motif."""

    id: str
    member_refs: tuple[str, ...]
    kind: BlockKind = BlockKind.CLUSTER
    sheet: str = "/"                      # hierarchical sheet path
    template_name: Optional[str] = None   # set when kind == TEMPLATE


@dataclass(frozen=True)
class SepConstraint:
    """A directional separation constraint (the IPSep-CoLa primitive).

    Reads as ``b.<axis> - a.<axis> >= min_gap`` — i.e. ``b`` is at least
    ``min_gap`` mm beyond ``a`` along ``axis``. Expresses flow intent
    ("VCC above consumer" → a=consumer, b=VCC, axis=Y is inverted per the
    sign convention chosen at Step 6), non-overlap, and grouping.

    ``a``/``b`` are tokens: a part ref (``"U1"``) or a net token (``"net:GND"``).
    """

    a: str
    b: str
    axis: Axis
    min_gap: float
    reason: str = ""


@dataclass(frozen=True)
class AlignConstraint:
    """SR-831: an EQUALITY constraint — every member shares one ``axis``
    coordinate ("these parts are a row/column"). The natural IPSep-CoLa
    equality extension alongside ``SepConstraint``: the vocabulary was
    inequality-only, so exact collinearity along a rail was unreachable
    except by accident.

    Projection sets each free member to the group's target — the first fixed
    member's coordinate when the group has one (template geometry /
    edit-preserved poses win the vote and never move), else the group mean.
    """

    refs: tuple[str, ...]
    axis: Axis
    reason: str = ""


class RoutePreference(str, Enum):
    AUTO = "auto"      # let Layer 1's cost model decide
    WIRE = "wire"
    LABEL = "label"


@dataclass
class LayoutPlan:
    """Layer 3 → Layers 1/2. Structure + intent, deliberately NO coordinates."""

    blocks: list[Block] = field(default_factory=list)
    flow_constraints: list[SepConstraint] = field(default_factory=list)
    # SR-831: equality (row/column) intent. Empty list == byte-identical solve.
    align_constraints: list[AlignConstraint] = field(default_factory=list)
    # Coarse relative arrangement of blocks (ordering / grid cells), not pixels.
    block_order: list[str] = field(default_factory=list)
    # Optional per-net override of Layer 1's wire-vs-label decision.
    net_routing_hints: dict[str, RoutePreference] = field(default_factory=dict)
    # True when a support-only appendage was folded into its host block
    # (grouping._merge_support_blocks), collapsing a multi-subsystem design. The
    # placement seeder band-seeds such a single block (it would otherwise keep the
    # spec's poor hand seeds, since it only band-seeds when >1 block).
    merged_support: bool = False


# ---------------------------------------------------------------------------
# Layer 2 output — pin-relative template geometry
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PinFrame:
    """A pin-relative coordinate frame for instantiating a template motif.

    Generalizes ``sch/oscillator_template.py``'s basis transform so motifs are
    *parameterized* rather than fixture-hardcoded: ``origin`` is the anchor pin
    world position; ``outward`` is the unit vector pointing away from the host
    body; ``tangent`` is perpendicular (along the body edge). A motif lays out
    in (outward, tangent) units and `emit` maps it to world coords.
    """

    origin: XY
    outward: XY
    tangent: XY


@dataclass
class WireSeg:
    a: XY
    b: XY
    net: str


@dataclass
class LabelGlyph:
    at: XY
    net: str
    rotation: float = 0.0
    # Optional explicit text justification ("left"/"right"). Empty ⇒ the
    # serializer's default ("left"), so plain net labels stay byte-identical.
    # Set by the port-label tier (Scope D) so a boundary port's text grows
    # OUTWARD (a left-edge input reads justify=right+rot180; a right-edge
    # output reads justify=left+rot0) — the gold port convention.
    justify: str = ""
    # True when this label is a boundary PORT (external-interface net), not a
    # plain per-pin net label. Lets downstream passes (horizontalize / slide)
    # leave the deliberately-placed boundary anchor alone.
    is_port: bool = False
    # SR-845: the ``(ref, pad)`` this label was emitted FOR, when it is a per-pin
    # net label. Provenance, not geometry — a mover must be able to tell WHOSE
    # pin a label belongs to, because position alone cannot: placement can stack
    # two SAME-NET pins on one coordinate (lmr33630 C2.1 on U1.2), and both pins'
    # labels then sit at that single point. A net-name test says "mine" to both,
    # so a cap nudge drags the other pin's label away and islands that pin.
    # ``None`` ⇒ unknown provenance (template/port/repair labels); movers must
    # fall back to their previous rule so nothing else shifts.
    owner: tuple[str, str] | None = None
    # SR-3146: emit ``(justify <side> bottom)`` — KiCad then draws the text ABOVE
    # the label's own wire (0.68 mm clear, measured) instead of along it. Set on
    # a bus member's stub label, which must sit on its stub. False => unchanged.
    raised: bool = False


@dataclass
class PowerSym:
    at: XY                       # the part pin the symbol connects to
    net: str
    rotation: float = 0.0
    outward: XY = (0.0, 1.0)     # pin's outward unit — symbol is stubbed this way
    sym_at: Optional[XY] = None  # keepout-resolved symbol position (None → at the pin)
    stub: list = field(default_factory=list)  # wire polyline [pin, …, sym_at]
    # Explicit library symbol override. ``None`` (default) ⇒ the serializer picks
    # ``power_symbol_for(net) or "power:GND"`` — the byte-identical legacy behavior.
    # Set to ``"power:PWR_FLAG"`` to drop an explicit power-driver flag on a net that
    # has no recognised rail glyph (an op-amp's V± supply pins, a custom named rail):
    # the flag supplies the ``power_out`` ERC's ``power_pin_not_driven`` check needs,
    # and the serializer treats this net as already flagged (no duplicate auto-flag).
    lib: Optional[str] = None
    # De-stacked PWR_FLAG (one net's flag rides its first power symbol): when
    # ``flag_at`` is set, the serializer emits the net's PWR_FLAG there on its own
    # ``flag_stub`` instead of coincident with this glyph (a coincident flag is a
    # full-glyph same_net_power_symbol_overlap — the largest honest-cost gap term).
    flag_at: Optional[XY] = None
    flag_stub: list = field(default_factory=list)  # wire polyline [sym_at, …, flag_at]


@dataclass
class BusRun:
    """SR-3146: one drawn KiCad bus — the line, a bus entry per member stub, and the
    one label that names it. The member nets connect BY NAME (each stub carries a
    plain net label); the bus label is global so KiCad names the members bare.
    Written by ``bus_run`` on the shipped build; empty everywhere else."""
    segments: list                 # [(a, b)] bus line, Manhattan
    entries: list                  # [(at, size)] KiCad ``(bus_entry (at) (size))``
    label: str                     # ``GPIO[0..15]`` or ``{ALIAS}``
    label_at: XY
    label_rotation: float = 90.0
    nets: tuple = ()               # member net names, row order
    alias: tuple | None = None     # (alias name, member names) for a group bus


@dataclass
class LocalLayout:
    """One recognized motif, placed. Returned by ``Primitive.emit``."""

    placed_parts: dict[str, tuple[XY, float]] = field(default_factory=dict)  # ref → (xy, rot_deg)
    wires: list[WireSeg] = field(default_factory=list)
    labels: list[LabelGlyph] = field(default_factory=list)
    power_symbols: list[PowerSym] = field(default_factory=list)
    # Schematic mirror flag per ref ("x"/"y") — an op-amp gate is mirrored
    # vertically so −IN sits on top and the feedback wire arcs cleanly over the
    # body. Applied to ``ctx.part_at`` IMMEDIATELY (so a later motif in the same
    # pass — e.g. the decoupler snapping bypass caps to the gate's V± pins — sees
    # the mirrored pin geometry). Empty default ⇒ byte-identical.
    placed_mirror: dict[str, str] = field(default_factory=dict)
    # SR-586 — Reference/Value text anchors this motif co-planned for its OWN parts,
    # in the same shape ``Geometry.annotation_hints`` takes (OFFSETS from the part's
    # ``at_mm``: ``{ref: ((rdx, rdy, rjust), (vdx, vdy, vjust))}``). Merged into the
    # geometry by ``apply_templates`` → glue, so a pose can OWN its captions rather
    # than leave them to the serializer's generic occupancy search.
    #
    # Why a pose needs this: ``pose_corridor``'s occupancy pool models bodies, foreign
    # pin tips and stub rays — never captions, which are placed later. A 1.5 mm
    # resistor body carries a ~5 mm caption pair, so a body-clear corridor is
    # routinely caption-hostile. Padding the pool for captions was MEASURED on
    # four_sided_chip (SR-396) to merely RELOCATE the pose into slots where its own
    # power stub pierces its own glyph — one defect class traded for another. The
    # working treatment is ownership, which ``comb`` already proves (comb.py writes
    # ``geometry.annotation_hints`` directly because it isn't a Primitive).
    # Empty for every registered motif ⇒ byte-identical.
    annotation_hints: dict = field(default_factory=dict)
    # SR-1207: nets this emission wants rendered as per-pin LABELS (the ``label``
    # verb of a spec ``draw`` chain ends on a name, so the far members connect
    # by name). Empty for every motif ⇒ byte-identical.
    label_nets: frozenset = frozenset()
    # SR-1856: the members of ``placed_parts`` this emission did NOT move — parts a
    # ``draw`` chain's ``to`` wired into and froze where they stand. They ride in
    # ``placed_parts`` so no downstream mover shifts them, but they are not a
    # re-pose: the SR-693 retraction must not withdraw another emission over them.
    # Empty for every motif ⇒ byte-identical.
    adopted_parts: frozenset = frozenset()
    # SR-1976: parts this emission is MEASURED FROM and did not place — the
    # ``relative_to`` of a ``draw`` ``place``, the anchor part of a ``draw``
    # chain. Not in ``placed_parts`` (nothing is retracted over them and they
    # are not handled), but no downstream mover may shift them: the offset, or
    # the wire onto the anchor pin, is only true where they stood when it was
    # resolved. Empty for every motif ⇒ byte-identical.
    reference_parts: frozenset = frozenset()
    # SR-3000: boxes this motif planned its parts, wires and captions inside. Not empty ⇒
    # the legibility passes leave ``handled_nets`` as drawn (``Geometry.posed_nets``, the
    # rule a user pose already has) and the decap spread and later motifs that look stay
    # out of the boxes. Only the four-pad oscillator sets it.
    reserved: tuple = ()
    # Nets/pins fully drawn by this motif — Layer 1 must NOT re-route these.
    handled_nets: frozenset[str] = frozenset()
    handled_pins: frozenset[PinRef] = frozenset()


# ---------------------------------------------------------------------------
# Layer 1 output — the full placed/routed geometry (what Layer 0 validates)
# ---------------------------------------------------------------------------

@dataclass
class Geometry:
    """The complete emittable schematic geometry.

    This is what gets serialized to ``.kicad_sch`` and what Layer 0 validates.
    Kept structurally close to ``LocalLayout`` so template output composes into
    it directly.
    """

    part_poses: dict[str, tuple[XY, float]] = field(default_factory=dict)  # ref → (xy, rot_deg)
    wires: list[WireSeg] = field(default_factory=list)
    labels: list[LabelGlyph] = field(default_factory=list)
    power_symbols: list[PowerSym] = field(default_factory=list)
    no_connects: list[XY] = field(default_factory=list)  # floating pin tips
    sheet: str = "/"
    # Per-ref Reference/Value text anchors the serializer's occupancy-aware
    # annotation placer must HONOR instead of computing — used by the comb planner
    # to tuck a shared tooth's cap captions into the body↔rail gaps (gold's layout),
    # which the generic placer can't reach (only the outboard side is fully clear,
    # so it strands one caption on a rail → label_over_annotation HARD). Stored as
    # OFFSETS from the part's ``at_mm`` so they survive ``_translate_geometry``'s
    # page-centering: ``{ref: ((rdx, rdy, rjust), (vdx, vdy, vjust))}``. Empty
    # everywhere except a comb with a shared tooth ⇒ byte-identical default-off.
    annotation_hints: dict = field(default_factory=dict)
    # SR-1293: nets this emit will serialize as ``global_label`` /
    # ``hierarchical_label`` rather than a plain ``label``. Pipeline CONTEXT set
    # by ``glue._run_once`` from the caller's ``global_nets``/``hierarchical_nets``
    # (the same maps ``serialize`` consults) — the placer runs to completion
    # BEFORE those maps are used, so it had no way to know.
    #
    # It matters because a global/hier label is genuinely WIDER than a plain
    # one: KiCad draws a hex chevron around the text. MEASURED off ``kicad-cli
    # sch export svg`` over ten real net names, the chevron adds 3.353 mm
    # (3.334 for a single character) — flat, not proportional to length. Sized
    # as plain, a promoted label's extra width lands on whatever was next to
    # it, and the resulting collisions are real ink, not scoring artifacts.
    #
    # Empty ⇒ every label sized as plain ⇒ byte-identical, which covers every
    # single-sheet build that has not opted into SR-1277.
    hex_label_nets: frozenset = field(default_factory=frozenset)
    # SR-2434: ``{net: bbox}`` — the outline each single-pin FLAG (a hex net with
    # one pin on this sheet) will occupy once the port-label stage places it,
    # predicted before the wires are routed (``layer1_geometry/flag_keepout``).
    # Every wire pass that routes a run — the hop router and the hygiene
    # reroutes — takes another net's outline as an obstacle, so an escape does
    # not run through a flag it cannot yet see. Empty ⇒ unchanged, and it is
    # empty whenever ``hex_label_nets`` is (every default single-sheet build).
    flag_keepouts: dict = field(default_factory=dict)
    # SR-1855: nets a spec ``draw`` pose CLAIMED (wired every member pin of), and
    # the ``(a, b, net)`` segments it drew for them. The wires are the author's:
    # the legibility passes (crossing / pin-text reroutes) leave these nets
    # alone, and ``posed_wire_report`` compares the shipped wires against this
    # snapshot so a rewrite that still has to happen is reported, not silent.
    # Empty unless the spec has ``draw`` chains ⇒ byte-identical otherwise.
    posed_nets: frozenset = field(default_factory=frozenset)
    posed_wires: tuple = ()
    # SR-3431: nets a recognised Layer-2 motif (or a spec ``draw`` pose) drew —
    # every ``owns_nets`` / ``partial_nets`` of ``RunResult.layer2["engaged"]``.
    # The selection cost does not price these wires as length or sprawl
    # (``motif_cost``). Provenance only: never serialized. Empty => unchanged.
    motif_nets: frozenset = field(default_factory=frozenset)
    # SR-3000: the room each drawn group reserved, ``(ref, box)`` with the box an OFFSET from
    # that part's ``at_mm`` (so it survives the page centring): no other part's caption
    # may land there. Empty ⇒ unchanged.
    reserved_rooms: tuple = ()
    # #557: the same for the drawings whose texts and glyphs the sheet's frame has to take
    # in (``opamp_network`` plans its own); the title strip is lifted over them.
    framed_rooms: tuple = ()
    # SR-1857: the pins of a net a pose drew PART of and ended on a ``label`` —
    # connected by the posed run, which carries the net's label. The per-pin
    # label stage skips them; the pins the chain did not reach are labelled.
    posed_wired_pins: frozenset = field(default_factory=frozenset)
    posed_dirty: dict = field(default_factory=dict)   # net -> why a repair redrew it
    # SR-3245: nets the L3 crossing actor converted from wires to pin labels, each
    # with the wire repairs tried first (``layer1_geometry/crossing_wire_first``).
    # Not serialized; the selector's placement levers read it. Empty => unchanged.
    label_last_resort: dict = field(default_factory=dict)
    # SR-3292: the build was made with a lane-opening seed (SR-3166), so a net a ship
    # pass converts later had lanes tried too. Set by ``crossing_wire_first.make_ctx``.
    lanes_tried: bool = False
    # SR-1651: nets whose ONLY label is the PWR_FLAG-naming REPAIR label
    # (``pwr_flag_naming.name_flag_only_nets``). Provenance, not geometry: a
    # repair label names the net for ERC, but it is not a port label, so
    # ``_dropped_port_nets`` (the port_labels lever's trigger) must not read it
    # as a port already recovered. Empty ⇒ unchanged.
    flag_named_nets: frozenset = field(default_factory=frozenset)
    # SR-192 S0 enrollment (lever-carried pipeline flag): when True, the
    # serializer's power-stub relocate passes (_relocate_crossing_stubs /
    # _joint_relocate_boxed_ics) reject a candidate whose own stub pierces its
    # own glyph body — the wire_through_own_power_body HARD at birth (a
    # reverse/perpendicular exit keeps the glyph rotation, so a stub against the
    # glyph's facing runs through the bars: dual_ldo's flipped C-bank GND under
    # the justify lever). Set by glue._run_once from ``label_outward_justify``;
    # False ⇒ byte-identical default path.
    own_stub_pierce_guard: bool = False
    # SR-126 item 2: run serialize._relocate_pierced_glyphs (the post-translate
    # pierce-CLEAR last actor) independently of the flag above. Until this
    # existed the two were the same switch, so the only way to reach the
    # pierce-clear pass was to also enable the SR-192 S0 justify lever — an
    # unrelated layout change. The actor early-returns when the frame carries no
    # ``wire_through_own_power_body`` and keeps a glyph put unless the re-stub
    # strictly drops the pierce count with no gated kind gained, so enabling it
    # is byte-identical on every pierce-free build. Split out so a carrier can
    # get the pierce cleared without paying for the justify flip.
    #
    # ENROLLED default-ON at the SHIP frame (SR-126, 2026-08-01), not here: the
    # three final-emit call sites pass it explicitly — ``sch_writer.build_sch``
    # (the public artifact), ``golden.SERIALIZE_KW`` (the corpus goldens) and
    # ``legibility_floor.legibility_measure`` (the floor gate). This field stays
    # False so the INTERNAL score-gated serializations — above all
    # ``scoring._serialized_lex``, which the selector runs per candidate — keep
    # the cheap legacy frame the SR-628 split defines, leaving every combo/registry
    # lock byte-identical. Flipping THIS default would additionally move
    # selection, which is a separate, unmeasured change.
    pierce_clear: bool = False
    # #965: ``{ref: {"mm", "turned"}}`` — the pinned parts ``pinned_sheet.settle`` put back
    # on their pins, and how far off they stood. Provenance only. Empty => unchanged.
    pins_settled: dict = field(default_factory=dict)
    # SR-3146: drawn KiCad buses (``bus_run``, ship-only). Empty => byte-identical.
    buses: list = field(default_factory=list)

    def merge_local(self, local: LocalLayout) -> None:
        """Fold a Layer-2 ``LocalLayout`` into this geometry."""
        self.part_poses.update(local.placed_parts)
        self.wires.extend(local.wires)
        self.labels.extend(local.labels)
        self.power_symbols.extend(local.power_symbols)
        # SR-586 — keep this path in agreement with the glue path
        # (``apply_templates`` → ``template_annotation_hints``). Empty for every
        # registered motif ⇒ byte-identical.
        self.annotation_hints.update(local.annotation_hints)
