"""Pydantic models for the Phase 10b extractor output.

Shape matches ``tests/datasets/phase_10b/schema/groundtruth.schema.json``
so the extractor's output can feed directly into :mod:`kicad_mcp.corpus.score`
without any translation layer. The scorer compares ``groundtruth`` dict vs
``extractor_output`` dict and checks every field per its tolerance rubric.

Fields are modeled permissively — ``Optional`` where the source PDF may not
have the information, so the scorer can tell ``None`` (didn't know) apart
from a wrong answer. Every dimension is in millimeters. Every classification
that a datasheet doesn't spell out should be returned with the string
``"unclassified"`` rather than a guess.
"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class BodyDimensions(BaseModel):
    """Package body outline. Length is the longer axis for rectangular packages."""
    width: Optional[float] = Field(
        default=None, description="Body width in mm (shorter edge for rect)",
    )
    length: Optional[float] = Field(
        default=None, description="Body length in mm (longer edge for rect)",
    )
    height: Optional[float] = Field(
        default=None, description="Z-axis thickness in mm (optional; 3D-only)",
    )


class Pad(BaseModel):
    """One pad / land on the part. For BGAs prefer ``ball_grid``, but ``pads[]`` is valid."""
    number: str = Field(
        description=(
            "Pad / pin number. String to accept alphanumeric (A1..P16 for BGA). "
            "Match the datasheet's labeling verbatim."
        ),
    )
    position_mm: list[float] = Field(
        min_length=2, max_length=2,
        description="Pad center (x, y) in mm from the body center, KiCad frame: top view, +Y down.",
    )
    size_mm: list[float] = Field(
        min_length=2, max_length=2,
        description="Pad size (width, height) in mm as recommended by the datasheet's land-pattern.",
    )
    shape: str = Field(
        description='Pad shape. One of: "rect", "roundrect", "oval", "circle", "custom".',
    )
    drill_mm: Optional[float] = Field(
        default=None, description="Drill diameter in mm for through-hole pads (null for SMT).",
    )


class ExposedPad(BaseModel):
    """Thermal / exposed pad: the copper land under a QFN-EP, DFN-EP, HTSSOP,
    LQFP-EP, or the tab of a surface-mount power package. Never a mounting hole
    (use :class:`MechanicalHole`) and not the metal tab of a vertical TO-220,
    which has no land."""
    size_mm: list[float] = Field(
        min_length=2, max_length=2, description="The copper, also where solder mask covers it.")
    position_mm: list[float] = Field(min_length=2, max_length=2)
    mask_opening_mm: list[float] | None = Field(
        default=None, min_length=2, max_length=2,
        description=("Solder mask opening [x, y] of a solder-mask-defined pad, centred on it and "
                     "smaller than the copper (#736). Null: the mask is open over all of it."))
    thermal_via_recommended: Optional[bool] = Field(default=None)
    number: str | None = Field(
        default=None,
        description="Pad number the datasheet gives it (e.g. '9', 'EP'). Null: pin_count + 1.",
    )
    net_hint: str | None = Field(
        default=None,
        description=(
            "What the datasheet says the pad connects to, in its words or as a pin "
            "name ('GND', 'VIN', 'float'). Null when it does not say."
        ),
    )


class Keepout(BaseModel):
    """An area the datasheet says to keep clear (antenna, inductor, creepage slot,
    connector mating). Same frame as the pads: mm, top view, +Y down."""
    name: str = Field(description="What it is for, e.g. 'antenna keepout'.")
    polygon_mm: list[list[float]] = Field(
        min_length=3, description="Outline as [x, y] corners, in order, at least 3.",
    )
    layers: list[str] = Field(
        default_factory=lambda: ["*.Cu"],
        description="KiCad copper layers: ['*.Cu'] for all, or e.g. ['F.Cu'].",
    )
    no_tracks: bool = Field(default=True)
    no_vias: bool = Field(default=True)
    no_pads: bool = Field(default=True)
    no_copperpour: bool = Field(default=True)
    no_footprints: bool = Field(
        default=False, description="True when no other component may sit there.",
    )
    max_height_mm: float | None = Field(
        default=None, description="Component height limit in the area, if that is the rule.",
    )
    source_page: int | None = Field(default=None, description="1-indexed datasheet page.")


class MechanicalHole(BaseModel):
    """A mounting hole, locating peg or slot that is not a numbered pin."""
    position_mm: list[float] = Field(min_length=2, max_length=2)
    drill_mm: list[float] = Field(
        min_length=1, max_length=2, description="[diameter], or [width, height] of a slot.",
    )
    plated: bool = Field(default=False)
    pad_size_mm: list[float] | None = Field(
        default=None, description="Copper size around a plated hole; null when unplated.",
    )
    number: str = Field(default="", description="Pad number if it has one, else ''.")


class BallGrid(BaseModel):
    """BGA / WLCSP specific. Null for non-BGA packages."""
    rows: str = Field(
        description='Row letter range, e.g. "A-P" (skip I, O by JEDEC) or "A-H".',
    )
    cols: str = Field(description='Column range, e.g. "1-16".')
    pitch_mm: float = Field(description="Ball-to-ball pitch in mm.")
    ball_diameter_mm: float = Field(description="Ball diameter in mm.")
    depopulated_balls: list[str] = Field(
        default_factory=list,
        description="Grid positions that exist but have no ball (e.g. ['A1','A16']).",
    )


class Pin(BaseModel):
    """Pin function classification.

    ``unclassified`` is a valid, positively-scored answer when the datasheet
    is silent. A confidently-wrong guess is scored negatively; the rubric
    rewards refusal over bad guesses.
    """
    number: str = Field(description="Pin number matching the pad's number.")
    name: Optional[str] = Field(
        default=None, description="Pin name / label from the datasheet, if given.",
    )
    function: str = Field(
        description=(
            "Function class; the vocabulary is silkrein.parts.symbols.pin_functions. "
            "Give the direction the datasheet states: 'power_in', 'power_out', "
            "'ground', 'digital_in', 'digital_out', 'digital_io' (truly both "
            "ways), 'open_drain', 'open_emitter', 'tri_state', 'analog_in', "
            "'analog_out', 'analog_io', 'passive', 'clock_in', 'clock_out', "
            "'reset_in', 'reset_out', 'enable', 'exposed_pad', 'reserved', 'nc'. "
            "Use 'unclassified' when the datasheet doesn't specify (positively "
            "scored)."
        ),
    )
    confidence: str = Field(
        default="high",
        description="One of 'high' or 'low'. Low-confidence correct answers still score half.",
    )


class PinoutExtraction(BaseModel):
    """Pin/ball → signal-name mapping extracted from a datasheet's pinout table.

    Distinct from :class:`FootprintExtraction` because it's produced by a
    separate LLM pass that focuses ONLY on the pin-assignment / ball-out
    table — not the mechanical drawing. Mainly used for BGAs where the
    geometry-only ``bga()`` generator emits ``A1..PN`` named pads and the
    real signal names live in a different (often much longer) section of
    the PDF.

    The ``pins`` list can be merged into a :class:`FootprintExtraction`
    via ``extraction.pins = pinout.pins`` when the caller wants to fold
    the pinout into the symbol-build pipeline.
    """
    part_number: str = Field(description="Part number as it appears on the datasheet.")
    package_family: Optional[str] = Field(
        default=None,
        description=(
            "Package family extracted for cross-checking against the "
            "footprint extractor (e.g. 'FBGA-256'). Optional — set when the "
            "pinout section labels the package explicitly."
        ),
    )
    pin_count: Optional[int] = Field(
        default=None, ge=1,
        description=(
            "Number of pins reported by the pinout table. Useful for "
            "sanity-checking against ball_grid dimensions."
        ),
    )
    pins: list[Pin] = Field(
        default_factory=list,
        description=(
            "One entry per pin/ball. ``number`` matches the datasheet's "
            "designator (e.g. 'A1', 'B14'). Multi-function pins should be "
            "reported with their primary signal name; alternate functions "
            "go in the notes field."
        ),
    )
    source_pages: Optional[list[int]] = Field(
        default=None,
        description=(
            "1-indexed PDF pages the table was read from. For BGAs this is "
            "usually a range (e.g. [45, 46, 47]) since the table spans "
            "multiple pages."
        ),
    )
    overall_confidence: str = Field(
        default="high",
        description=(
            "'high' when the datasheet has a clean ball-assignment table; "
            "'low' when designators were inferred from a diagram or table "
            "headers were ambiguous."
        ),
    )
    notes: Optional[str] = Field(
        default=None,
        description="Free-form notes — ambiguities, alternate functions, depopulated balls.",
    )


class ExtractedPart(BaseModel):
    """One component in a datasheet's Typical-Application circuit (Phase 11a).

    ``ref`` is the reference designator from the figure (U1, C1, R3, L1, D1).
    ``type`` is the IC's part number for the primary device (e.g.
    ``"TPS61235P"``) or a generic class for passives (``"capacitor"``,
    ``"resistor"``, ``"inductor"``, ``"diode"``, ``"led"``, ``"thermistor"``).
    ``value`` is the recommended value when the datasheet gives one
    (``"10uF"``, ``"2.2uH"``); ``None`` when the figure/text doesn't specify.
    """
    ref: str = Field(description="Reference designator from the figure (U1, C1, R3, L1, D1).")
    type: str = Field(
        description=(
            "Primary IC: its part number (e.g. 'TPS61235P'). Passive/discrete: "
            "a generic class — one of 'capacitor', 'resistor', 'inductor', "
            "'diode', 'led', 'thermistor', 'ferrite', 'crystal'."
        ),
    )
    role: Optional[str] = Field(
        default=None,
        description=(
            "Functional role in context — 'regulator', 'input_decoupling', "
            "'output_bulk', 'feedback_top', 'feedback_bottom', 'bootstrap', "
            "'catch_diode', 'boost_inductor', etc. Free-form; aids the reader."
        ),
    )
    value: Optional[str] = Field(
        default=None,
        description=(
            "Recommended value when the datasheet states one ('10uF', "
            "'2.2uH', '49.9k'). Null when the figure/text doesn't give a value."
        ),
    )
    value_is_design_dependent: bool = Field(
        default=False,
        description=(
            "True when the value is something the USER must pick for their "
            "target (feedback-divider resistors that set Vout, current-program "
            "resistors, compensation network). These are excluded from strict "
            "value scoring. False for fixed recommended parts (boot cap, input "
            "cap with a stated value)."
        ),
    )


class CircuitNode(BaseModel):
    """One (part, pin) endpoint on a net.

    For the primary IC, ``pin`` is the pin NAME exactly as the datasheet
    labels it (``"VIN"``, ``"SW"``, ``"FB"``) — the Phase 11b resolver maps
    names to numbers. For 2-terminal passives use ``"1"``/``"2"``; for
    polarized diodes/LEDs use ``"A"`` (anode) / ``"K"`` (cathode).
    """
    ref: str = Field(description="Reference designator of the part this pin belongs to.")
    pin: str = Field(
        description=(
            "Pin label. Primary IC: the datasheet pin NAME (VIN, SW, FB, EN). "
            "Passive: '1' or '2'. Diode/LED: 'A' (anode) or 'K' (cathode)."
        ),
    )


class ExtractedNet(BaseModel):
    """A named net + the pins it connects in the Typical-Application circuit."""
    name: str = Field(
        description=(
            "Net name — use the figure's label when present (VIN, VOUT, SW, "
            "FB, GND). Invent a descriptive name (N_COMP, SW1) only for "
            "unlabeled internal nodes."
        ),
    )
    nodes: list[CircuitNode] = Field(
        description="Every (ref, pin) endpoint connected by this net (>= 2 nodes).",
    )
    confidence: str = Field(
        default="high",
        description=(
            "'high' when the figure clearly draws the connection; 'low' when "
            "inferred from text or a hard-to-read figure region."
        ),
    )


class CircuitExtraction(BaseModel):
    """Phase 11a top-level output — a datasheet Typical-Application circuit.

    Shaped to line up with the hand-labeled ``ground_truth.json`` oracle in
    ``tests/datasets/phase_11/`` and, after Phase 11b name->number resolution,
    with the Phase 4a ``CircuitSpec`` that ``build_project`` consumes. The
    output is always an "agent draft" — typical-application circuits are
    manufacturer suggestions, not guarantees.
    """
    part_number: str = Field(description="Primary part number as it appears on the datasheet.")
    topology: Optional[str] = Field(
        default=None,
        description=(
            "Circuit topology — 'buck_sync', 'buck_nonsync', 'boost', "
            "'buck_boost', 'ldo_fixed', 'ldo_adjustable', 'charge_pump', "
            "'charger_linear', 'charger_powerpath', 'pmic_triple_buck', etc."
        ),
    )
    primary_part: Optional[str] = Field(
        default=None, description="Ref of the main IC (usually 'U1').",
    )
    application_variant: Optional[str] = Field(
        default=None,
        description=(
            "When the datasheet shows MULTIPLE typical-application figures "
            "(e.g. LM2662 inverter / doubler / splitter), which one this "
            "extraction transcribes. Null for single-figure datasheets."
        ),
    )
    parts: list[ExtractedPart] = Field(
        default_factory=list, description="Every component in the circuit, incl. the primary IC.",
    )
    nets: list[ExtractedNet] = Field(
        default_factory=list, description="Every net connecting the parts.",
    )
    io_ports: list[str] = Field(
        default_factory=list,
        description=(
            "Net names the USER is expected to wire — supply input, regulated "
            "output(s), ground, battery, I2C. These may legitimately dangle "
            "with a single node in the template."
        ),
    )
    source_pages: Optional[list[int]] = Field(
        default=None,
        description="1-indexed PDF pages the circuit + values were read from.",
    )
    overall_confidence: str = Field(
        default="high",
        description="'high' for a cleanly-drawn single application figure; 'low' otherwise.",
    )
    notes: Optional[str] = Field(
        default=None,
        description="Ambiguities, design-dependent choices, figure-vs-text mismatches, quirks.",
    )

    def recommended_values(self) -> dict:
        """Map ``{ref: value}`` for every part that has a stated value."""
        return {p.ref: p.value for p in self.parts if p.value is not None}

    def design_dependent_values(self) -> list:
        """Refs whose value the user must pick (excluded from strict scoring)."""
        return [p.ref for p in self.parts if p.value_is_design_dependent]

    def to_spec_dict(self) -> dict:
        """Emit the ground-truth / pre-resolution Phase-4a-shaped dict.

        Nodes are ``[ref, pin]`` pairs with IC pins still labeled by NAME —
        the Phase 11b resolver converts names to numbers before this feeds
        ``build_project``. Carries the draft flag explicitly.
        """
        return {
            "part_number": self.part_number,
            "topology": self.topology,
            "primary_part": self.primary_part,
            "application_variant": self.application_variant,
            "parts": [
                {"ref": p.ref, "type": p.type, "role": p.role, "value": p.value}
                for p in self.parts
            ],
            "nets": [
                {
                    "name": n.name,
                    "nodes": [[node.ref, node.pin] for node in n.nodes],
                    "confidence": n.confidence,
                }
                for n in self.nets
            ],
            "recommended_values": self.recommended_values(),
            "design_dependent_values": self.design_dependent_values(),
            "io_ports": self.io_ports,
            "source_pages": self.source_pages,
            "draft": True,
            "draft_notice": "agent draft, review before fab",
            "notes": self.notes,
        }


class Toleranced(BaseModel):
    """A drawing dimension with its tolerance range, in mm."""
    min: float | None = Field(default=None, description="Minimum value in mm.")
    nom: float | None = Field(default=None, description="Nominal (typical) value in mm.")
    max: float | None = Field(default=None, description="Maximum value in mm.")


class PackageDrawing(BaseModel):
    """The package's mechanical drawing, for a datasheet with NO recommended
    land pattern (issue #463). With ``pads`` empty, the footprint builder
    calculates the lands from these per IPC-7351
    (:mod:`silkrein.parts.footprints.ipc7351`) and says so in its result.
    Keep min and max: the tolerances size the lands."""
    lead_form: str | None = Field(
        default=None,
        description=(
            "gull_wing (SOIC, SOP, QFP, SOT), j_lead, no_lead (QFN, DFN) or "
            "chip (R / C / L). Null: inferred from package_family."
        ),
    )
    lead_span_mm: Toleranced = Field(
        description=(
            "L: toe-to-toe span across the rows on X (gull-wing overall width "
            "'E'); the body length for a chip, the body size for QFN / DFN."
        ),
    )
    lead_span_y_mm: Toleranced | None = Field(
        default=None,
        description="Quad packages: the span across the top / bottom rows, when it differs.",
    )
    terminal_length_mm: Toleranced | None = Field(
        default=None, description="T: foot / terminal / end-cap length ('L' on most drawings).",
    )
    terminal_width_mm: Toleranced = Field(
        description="W: lead / terminal width ('b'); a chip's body width.",
    )
    inner_span_mm: Toleranced | None = Field(
        default=None, description="S: heel-to-heel span, if printed instead of T.",
    )
    pull_back_mm: Toleranced | None = Field(
        default=None, description="No-lead only: terminal set-back from the body edge.",
    )
    density: str = Field(
        default="B",
        description="IPC-7351 density level: A (most material), B (nominal), C (least).",
    )


class FootprintExtraction(BaseModel):
    """Top-level extractor output — matches groundtruth.schema.json shape.

    Any field the datasheet doesn't provide should be ``None`` (or ``"unclassified"``
    for ``Pin.function``) rather than fabricated — the scoring rubric rewards
    silence over incorrect guesses.
    """
    part_number: str = Field(description="Part number as it appears on the datasheet.")
    package_family: str = Field(
        description="Package family, e.g. 'SOIC-8', 'QFN-20-1EP', 'TO-220', 'DIP-14'.",
    )
    pin_count: int = Field(ge=1, description="Total pin count (exclude exposed pad from count).")
    body_mm: Optional[BodyDimensions] = Field(default=None)
    pitch_mm: Optional[float] = Field(
        default=None,
        description=(
            "Pin-to-pin pitch in mm for axial packages (SOIC, QFN, DIP). "
            "For BGAs use ball_grid.pitch_mm instead and leave this null."
        ),
    )
    pads: list[Pad] = Field(
        default_factory=list,
        description="Every pad. For BGAs optional if ball_grid is populated.",
    )
    exposed_pad: Optional[ExposedPad] = Field(
        default=None,
        description="The copper land under the package (QFN-EP, DFN-EP, HTSSOP); null otherwise.",
    )
    keepouts: list[Keepout] = Field(
        default_factory=list, description="Areas the datasheet says to keep clear.",
    )
    mechanical_holes: list[MechanicalHole] = Field(
        default_factory=list, description="Mounting holes, pegs and slots that are not pins.",
    )
    ball_grid: Optional[BallGrid] = Field(
        default=None, description="BGA / WLCSP only; null for non-BGA packages.",
    )
    package_drawing: PackageDrawing | None = Field(
        default=None,
        description=(
            "Only when the datasheet prints NO land pattern: the package "
            "drawing's min / max dimensions, with pads left empty."
        ),
    )
    pins: list[Pin] = Field(
        default_factory=list,
        description="One entry per pin. Use 'unclassified' function when datasheet is silent.",
    )
    # --- extractor diagnostics ---
    source_page: Optional[int] = Field(
        default=None,
        description="1-indexed PDF page the land-pattern data came from.",
    )
    overall_confidence: str = Field(
        default="high",
        description=(
            "'high' when the datasheet's recommended land pattern is explicit; "
            "'low' when values were inferred from mechanical drawings alone."
        ),
    )
    notes: Optional[str] = Field(
        default=None,
        description="Free-form notes — ambiguities, assumptions, unusual cases worth flagging.",
    )
