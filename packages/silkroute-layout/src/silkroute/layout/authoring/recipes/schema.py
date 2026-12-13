"""Phase 17 D1 — the datasheet *layout recipe* schema.

A **recipe** is the machine-readable transcription of a power-IC datasheet's
"Layout Guidelines" section. It is authored **once per part type**, keyed to
**pin functions / net roles** (``PMID``, ``SW``, ``BTST``, ``SDA`` …) — never to
the refs or nets of a particular board. The :mod:`.binder` resolves a recipe
against a concrete ``CircuitSpec`` to produce a :class:`~.binder.BoundRecipe`,
and (Phase 17 D3) a compiler fans that out to the shipped Phase-16 emitters
(relative anchors, pours, ampacity widths, keep-out/crosstalk rules, the
``(type fix)`` hot loop).

The fields mirror the worked BQ25622 §11 example in
``design/_archive/phase17_datasheet_layout_kickoff.md``. This module is pure data: no
board, no KiCad, no oracle — deterministic dataclasses + a JSON loader.

``pin_map`` (net_role → IC pin number) is the *authoritative* role→net key: the
binder resolves a role to ``net_of(ic, pin_map[role])``. It is **optional** — a
board that names its nets after the roles (``PMID``, ``SYS`` …) binds by name
alone. When both are present the binder cross-checks them and warns on conflict
(a mis-transcribed pin number). See :func:`.binder.bind_recipe`.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

# Octants clockwise from North, in the BOARD frame (KiCad y-down: N = -y).
# A companion ``side_hint`` and the side-fidelity grader both use this ring.
SIDE_OCTANTS: tuple[str, ...] = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")


def side_octant(dx: float, dy: float) -> str:
    """Octant (one of :data:`SIDE_OCTANTS`) of the offset ``(dx, dy)`` in the
    board frame (y-down): ``(0, -1)`` is ``"N"``, ``(1, 0)`` is ``"E"``.

    SR-1943: THE side-of-IC metric — the recipe grader, the datasheet-intent
    scorer, the placer's intent objective and its unreliable-hint guard all
    call this one function (it was the same formula written out four times),
    and all four measure ``(dx, dy)`` between BODY centres
    (``footprint_geom.body_centre_world`` / ``placement_board.body_centres``),
    never between footprint origins: a DIP's or a pin header's origin is pin 1,
    a corner of the part."""
    ang = math.degrees(math.atan2(-dy, dx))          # 0=E, 90=N
    return SIDE_OCTANTS[int(((90 - ang) % 360 + 22.5) // 45) % 8]


def octant_distance(a: str, b: str) -> int:
    """Steps (0..4) between two octants round the compass."""
    ia, ib = SIDE_OCTANTS.index(a), SIDE_OCTANTS.index(b)
    return min((ia - ib) % 8, (ib - ia) % 8)

# Roles that name a return/ground net. A recipe may reference ``PGND`` in its
# ``hot_loop`` / ``pours`` even when the part exposes a single merged ``GND`` —
# the binder falls back to the IC's ground net for any of these.
GROUND_ROLE_ALIASES: frozenset[str] = frozenset(
    {"GND", "PGND", "AGND", "DGND", "EGND", "CGND", "SGND"}
)

# Companion roles the binder understands → the ref-prefix it expects on the net.
# (Used only to filter the *kind* of part picked off a resolved net; an
# unrecognised role still resolves, it just doesn't prefix-filter.)
COMPANION_ROLE_PREFIX: dict[str, str] = {
    "decouple": "C",
    "bulk": "C",
    "boot": "C",
    "output": "C",
    "inductor": "L",
    "pullup": "R",      # open-drain status pull-up / current-set resistor
    "resistor": "R",
}


class RecipeSchemaError(ValueError):
    """Structural error in a recipe — missing ``part_match``, bad field type, …."""


@dataclass
class PartMatch:
    """How to find the recipe's anchor IC in a circuit.

    ``value_regex`` matches the part *value* (e.g. ``"BQ2562[02]"`` against
    ``"BQ25622RYKR"``); ``footprint_regex`` optionally narrows by footprint key.
    At least one must be set.
    """
    value_regex: Optional[str] = None
    footprint_regex: Optional[str] = None

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "PartMatch":
        m = cls(value_regex=d.get("value_regex"),
                footprint_regex=d.get("footprint_regex"))
        if not (m.value_regex or m.footprint_regex):
            raise RecipeSchemaError(
                "part_match needs value_regex and/or footprint_regex")
        return m

    def matches(self, value: str, footprint: str = "") -> bool:
        """True if a part's ``value`` (and, when set, ``footprint``) satisfies
        this match — the same value/footprint-regex test the binder applies in
        :func:`~.binder._matching_ics`, exposed for cheap library selection."""
        import re
        if self.value_regex and not re.search(self.value_regex, value or ""):
            return False
        if self.footprint_regex and not re.search(self.footprint_regex, footprint or ""):
            return False
        return bool(self.value_regex or self.footprint_regex)


@dataclass
class Companion:
    """A part the datasheet wants placed relative to the IC (a decap, the
    inductor, the boot cap).

    * ``net_role`` — the role of the net the companion sits on (``PMID``).
    * ``role`` — what the companion *is* (``decouple`` / ``bulk`` / ``output`` /
      ``inductor`` / ``boot``); selects the part-prefix filter and, later, the
      placement strength.
    * ``side`` — ``"near"`` (same side as the IC) or ``"opposite"`` (backside,
      e.g. the BTST cap).
    * ``max_dist_mm`` — the datasheet "as close as possible" budget (D2 anchor).
    * ``order`` — disambiguates several caps on one role (``CPMID1`` before
      ``CPMID2``): 0 = closest/first.
    * ``gnd_stitch`` — the GND terminal is via'd down to the inner plane (B′.3).
    * ``gnd_stitch_vias`` — *how many* return vias to drop at the ground pad
      (Phase 17 E4). The datasheet returns a power cap's ground "through MULTIPLE
      vias to an all-ground internal layer"; ``1`` (default) keeps the single-via
      behaviour byte-identical, ``>=2`` stamps a DRC-filtered array (lower mounting-
      loop inductance, current spreading). Ignored unless ``gnd_stitch`` is set.
    * ``between`` — a *second* net_role (T5). The datasheet places a bridging cap
      *between two pins* (the output cap straddling the VOUT and PGND pins, the
      input cap between VIN and PGND), so its commutation loop is the bare pin-to-
      pin gap. With ``between`` set the companion is anchored across both pins —
      its ``net_role`` pad faces the ``net_role`` pin and its ``between`` pad the
      ``between`` pin — instead of next to one. ``None`` ⇒ the single-pin D2
      anchor (byte-identical).
    * ``side_hint`` (session 11) — the **side of the IC** the datasheet figure
      puts this group on, one of :data:`SIDE_OCTANTS` (board frame, y-down).
      Transcribed from the golden placement graph (the V1 extraction /
      hand-read figure map). The packer groups a hinted companion onto the
      hinted IC edge instead of the geometrically-nearest one and won't slide
      it around a courtyard corner; the side-fidelity grader scores against
      it. The hint chooses *among reachable* edges — it cannot teleport a pin:
      a hint pointing 180° away from the pin's own edge is downgraded to a
      warning at bind time. ``None`` ⇒ byte-identical legacy behaviour.
    """
    net_role: str
    role: str = "decouple"
    side: str = "near"
    max_dist_mm: Optional[float] = None
    order: int = 0
    gnd_stitch: bool = False
    gnd_stitch_vias: int = 1
    between: Optional[str] = None
    side_hint: Optional[str] = None
    # When a SINGLE decouple/bulk spec fans to many caps on a net that touches the
    # IC at multiple pins on multiple edges (a multi-power-pin part: an MCU with
    # VDD on 4 corners), distribute the fanned caps ACROSS those pins instead of
    # collapsing every one onto the first pin (which piles them into a column far
    # from 3 of the 4 pins). Opt-in: default False keeps every existing recipe +
    # datasheet golden byte-identical (some single-edge multi-cap fans, e.g.
    # tps61235 VOUT bulk, must NOT redistribute without route+golden re-validation).
    fan_across_pins: bool = False

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Companion":
        if "net_role" not in d:
            raise RecipeSchemaError("companion entry missing net_role")
        side_hint = d.get("side_hint")
        if side_hint is not None and str(side_hint) not in SIDE_OCTANTS:
            raise RecipeSchemaError(
                f"companion side_hint must be one of {'|'.join(SIDE_OCTANTS)}, "
                f"got {side_hint!r}")
        return cls(
            net_role=str(d["net_role"]),
            role=str(d.get("role", "decouple")),
            side=str(d.get("side", "near")),
            max_dist_mm=(None if d.get("max_dist_mm") is None
                         else float(d["max_dist_mm"])),
            order=int(d.get("order", 0)),
            gnd_stitch=bool(d.get("gnd_stitch", False)),
            gnd_stitch_vias=max(1, int(d.get("gnd_stitch_vias", 1))),
            between=(str(d["between"]) if d.get("between") else None),
            side_hint=(str(side_hint) if side_hint is not None else None),
            fan_across_pins=bool(d.get("fan_across_pins", False)),
        )


@dataclass
class WideNet:
    """A net the datasheet wants widened / dropped to an inner layer with vias
    (the SW node: "wide trace … multiple vias to a second inner layer").

    ``width_mm`` is the explicit trace width to route this net at; ``None`` lets
    the compiler pick a "wide" default (a multiple of the fab's default track).
    ``inner_layer`` / ``min_vias`` (drop to an inner copper + via array) are
    captured but not yet realised — that needs layer-transition via placement
    (related to the hot-loop return-via gap).

    ``inner_link`` (session 13) marks the net for a deterministic **inner
    link**: a via at the IC pad (stub+via composite where the pad row pinches),
    a via at the nearest companion pad, and a stamped wide inner-layer track
    joining them — the only mechanism that lands copper on a WQFN-HR inner-row
    pad (no track, via or zone fill can attach there; measured, see
    design/phase17_freerouting_closure_plan_2026-06-10.md). Realised by
    ``generate_inner_links`` / ``build_project(inner_links=True)``; deliberately
    independent of ``inner_layer`` (NO zones involved — tracks dodge the four
    measured zone/fill failure mechanisms).

    ``text_source`` is the verbatim datasheet **TEXT** quote that justifies the
    ``inner_layer`` drop (a numbered §-layout guideline, not the example figure).
    Provenance discipline (``layout_considerations_from_datasheet_text``): an
    ``inner_layer: true`` claim with **no** ``text_source`` is figure-only and the
    datasheet-intent rubric flags it as an **over-reach** (the tps61235 4-layer
    SW-inner case — generalised from a figure with no guideline behind it; the
    2-layer recipe correctly drops it). ``None`` ⇒ no text source.

    ``current_a`` is the datasheet-stated load current this conductor carries
    (sourced from the datasheet electricals TEXT — a recommended-operating /
    abs-max rating, not the example figure). The conductor-sizing intent check
    derives the *required* trace width from it via the IPC-2221 inverse
    (``trace_min_width_mm``) and grades the routed/poured board's narrowest
    stamped segment on the net against that first-principles τ. If the datasheet
    states a "size for ≥2× load current" layout guideline, fold the 2× into this
    value (and note it). ``None`` ⇒ the net is not graded for conductor sizing
    (under-claim rather than invent a current)."""
    net_role: str
    inner_layer: bool = False
    min_vias: int = 0
    width_mm: Optional[float] = None
    inner_link: bool = False
    text_source: Optional[str] = None
    current_a: Optional[float] = None

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "WideNet":
        if "net_role" not in d:
            raise RecipeSchemaError("wide_net entry missing net_role")
        w = d.get("width_mm")
        ts = d.get("text_source")
        return cls(net_role=str(d["net_role"]),
                   inner_layer=bool(d.get("inner_layer", False)),
                   min_vias=int(d.get("min_vias", 0)),
                   width_mm=float(w) if w is not None else None,
                   inner_link=bool(d.get("inner_link", False)),
                   text_source=(str(ts) if ts else None),
                   current_a=(float(d["current_a"])
                              if d.get("current_a") is not None else None))


@dataclass
class Keepout:
    """"Route victims away from aggressor" — the SW↔I2C rule (§11.7)."""
    aggressor: str
    victims: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Keepout":
        if "aggressor" not in d:
            raise RecipeSchemaError("keepout missing aggressor")
        return cls(aggressor=str(d["aggressor"]),
                   victims=[str(v) for v in d.get("victims", [])])


@dataclass
class Conditional:
    """A conditional layout guideline — "X is required UNLESS Y holds" (the
    design's §6.2 mini-predicate hard part). The one antecedent kind modelled is
    **placement separation**: the ``requirement`` is N/A when every part on an
    ``away_roles`` net sits ≥ ``min_clearance_mm`` from every part on a
    ``from_roles`` net.

    BQ25622 §11.1 pt7: a separate analog-GND plane is *not required if* the analog
    components are placed away from the power components — so a board that keeps the
    I2C / signal parts clear of the power caps legitimately omits the split, and the
    rubric must not fault the omission. When the antecedent FAILS (analog parts
    crowd the power domain), the requirement becomes active and the rubric flags it."""
    requirement: str           # what becomes required when the antecedent fails
    away_roles: list[str]      # the quiet / analog domain (must stay clear)
    from_roles: list[str]      # the noisy / power domain
    min_clearance_mm: float
    text_source: Optional[str] = None

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Conditional":
        for k in ("requirement", "away_roles", "from_roles", "min_clearance_mm"):
            if k not in d:
                raise RecipeSchemaError(f"conditional missing {k}")
        return cls(requirement=str(d["requirement"]),
                   away_roles=[str(r) for r in d["away_roles"]],
                   from_roles=[str(r) for r in d["from_roles"]],
                   min_clearance_mm=float(d["min_clearance_mm"]),
                   text_source=(str(d["text_source"])
                                if d.get("text_source") else None))


@dataclass
class GuardRing:
    """A precision-part EQUIPOTENTIAL SHIELD — semantically distinct from the
    aggressor→victim :class:`Keepout`. A high-impedance node (``encircle`` —
    e.g. an LDO's SET reference pin) is surrounded by a ring of ``net`` copper
    held at a quiet potential *close to the node itself* so surface/bulk leakage
    drains into the ring instead of corrupting the node.

    LT3045 Applications Information (verbatim): "Minimize board leakage by
    encircling the SET pin with a guard ring operated at a potential close to
    itself — ideally tied to the OUT pin. Guarding both sides of the circuit
    board is recommended."

    A guard ring is fundamentally a **copper** feature; the faithful check is
    copper-tier (a ring zone of ``net`` around the ``encircle`` pad). At the
    placement tier the observable proxy is that the guard net sits *adjacent* to
    the protected node (the ring is anchored next to it) — see
    ``score_datasheet_intent``. Modelling it as a keepout (the old workaround)
    mis-fits: a shield is not "route X away from Y"."""
    net: str                       # the role the ring is held at (the shield potential)
    encircle: str                  # the high-impedance role being protected
    both_sides: bool = True        # datasheet: guard both sides of the board
    text_source: Optional[str] = None

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "GuardRing":
        for k in ("net", "encircle"):
            if k not in d:
                raise RecipeSchemaError(f"guard_ring missing {k}")
        return cls(net=str(d["net"]), encircle=str(d["encircle"]),
                   both_sides=bool(d.get("both_sides", True)),
                   text_source=(str(d["text_source"])
                                if d.get("text_source") else None))


@dataclass
class PourSpec:
    """A copper pour the datasheet figures show: this net on these layers.

    ``shape`` selects the pour outline:

    * ``"plane"`` (default) — the board-wide return/power plane (PGND on a whole
      inner layer). The emitter insets the full board outline. Byte-identical to
      the pre-T1 behaviour.
    * ``"island"`` — a *local* copper island shaped to the net's own pads (the
      datasheet's VOUT / SW power islands, Fig 39). The emitter bounds the pour
      to the bounding box of the net's pads grown by ``margin_mm`` and clipped to
      the board, so a VOUT island hugs its output caps instead of swallowing the
      board. ``margin_mm`` defaults to the emitter's island margin when ``None``.
    * ``"split"`` (Phase 17 T5a) — the datasheet's **AGND/PGND split**: two copper
      regions on ONE net joined at a single-point tie. The *isolated* (analog)
      region is named one of two ways; the rest of the net's pads form the *main*
      (power-ground) region:

      - ``isolate_pads`` — explicit ``ref.pad`` strings (board-specific).
      - ``isolate_signal_roles`` — **pin-function-keyed** (board-agnostic, preferred
        in a recipe): net roles of the analog sub-circuit (the IC's signal pins,
        e.g. ``IN``/``FB``/``CC``). The binder resolves these to the ground pads of
        the bound IC + every part on those signal nets — "isolate the ground of the
        analog domain" — and fills ``isolate_pads`` at compile time.

      The emitter bounds each region as an island and bridges them with a single tie
      track (``tie_width_mm``) — so the high-di/dt power-return current can't flow
      under the quiet analog copper. Reported skipped if the two regions overlap
      (can't isolate) or either has no pads.
    * ``"slot"`` (Phase 17 T5a) — the **single-IC** split: when AGND/PGND are pins
      on one IC their island bboxes overlap, so ``"split"`` can't isolate them.
      Instead pour ONE plane over all the net's pads with a SLOT cut between the
      ``isolate_pads`` cluster and the rest, leaving a connecting **neck** (the
      single-point tie). The return current detours around the neck instead of
      flowing straight under the analog region. A milder isolation than ``"split"``
      (the neck still conducts) but it works where the two-region split refuses.
    """
    net_role: str
    layers: list[str] = field(default_factory=list)
    style: Optional[str] = None
    shape: str = "plane"
    margin_mm: Optional[float] = None
    # split-only: ``ref.pad`` strings of the isolated (analog-ground) region.
    isolate_pads: list[str] = field(default_factory=list)
    # split-only (preferred): net roles of the analog sub-circuit; the binder
    # resolves these → the ground pads of the IC + parts on those nets → isolate_pads.
    isolate_signal_roles: list[str] = field(default_factory=list)
    # split-only: the IC ground *pin role* (e.g. "AGND") whose pad anchors the
    # isolated region. Needed on a single IC that has BOTH an AGND and a PGND pad on
    # one GND net — the binder resolves pin_map[role] to the AGND pad specifically,
    # instead of "the IC's first ground pad" (which might be PGND). Unset ⇒ all the
    # IC's ground pads (fine when the IC has just one, e.g. a separate analog IC).
    isolate_ground_role: Optional[str] = None
    tie_width_mm: Optional[float] = None
    # split-only: the ``ref.pad`` the single-point tie anchors on (the declared
    # star-ground point — the main-region pad the tie bridges from). When unset the
    # emitter places the tie at the main region's edge facing the isolated region.
    tie_pad: Optional[str] = None

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "PourSpec":
        if "net_role" not in d:
            raise RecipeSchemaError("pour entry missing net_role")
        shape = str(d.get("shape", "plane"))
        if shape not in ("plane", "island", "split", "slot"):
            raise RecipeSchemaError(
                f"pour shape must be 'plane', 'island', 'split' or 'slot', "
                f"got {shape!r}")
        if shape in ("split", "slot") and not (d.get("isolate_pads")
                                               or d.get("isolate_signal_roles")):
            raise RecipeSchemaError(
                f"{shape} pour requires isolate_pads or isolate_signal_roles")
        margin = d.get("margin_mm")
        tie_w = d.get("tie_width_mm")
        tie_pad = d.get("tie_pad")
        return cls(net_role=str(d["net_role"]),
                   layers=[str(ly) for ly in d.get("layers", [])],
                   style=d.get("style"),
                   shape=shape,
                   margin_mm=(float(margin) if margin is not None else None),
                   isolate_pads=[str(p) for p in d.get("isolate_pads", [])],
                   isolate_signal_roles=[str(r) for r in
                                         d.get("isolate_signal_roles", [])],
                   isolate_ground_role=(str(d["isolate_ground_role"])
                                        if d.get("isolate_ground_role") else None),
                   tie_width_mm=(float(tie_w) if tie_w is not None else None),
                   tie_pad=(str(tie_pad) if tie_pad else None))


@dataclass
class Electricals:
    """Switching electricals sourced from the datasheet TEXT — the physical
    inputs the datasheet-intent **loop check** needs to turn the hot loop's
    *mounting inductance* into a first-principles budget (no gold calibration).

    The budget is the SW-node overshoot limit: a switching FET commutating the
    hot-loop current ``I`` in ``switch_edge_ns`` rings the loop inductance by
    ``ΔV = L · di/dt = L · I / t_edge``. Keeping that overshoot to
    ``ring_fraction · VIN`` bounds the allowed loop inductance:
    ``L_max = ring_fraction · VIN · t_edge / I``. See
    ``score_datasheet_intent``'s loop check.

    * ``vin_v`` — the switched input voltage (the node that swings: VIN/VBUS/PMID
      on a buck). The overshoot is judged as a fraction of this. ``None`` ⇒ the
      loop check falls back to the area-vs-band path (byte-unchanged).
    * ``switch_edge_ns`` — the integrated FET transition (rise/fall) time that
      sets ``di/dt = I / t_edge``. Integrated-FET switchers have ~ns edges; 5 ns
      is a documented default (use the datasheet rise/fall time when stated —
      otherwise this is an explicit assumption).
    * ``ring_fraction`` — the allowed SW-node overshoot as a fraction of VIN. A
      ~0.2–0.3 design-margin number (default 0.25): ringing above ~25 % of VIN
      stresses the FET and radiates."""
    vin_v: Optional[float] = None
    switch_edge_ns: float = 5.0
    ring_fraction: float = 0.25

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Electricals":
        return cls(
            vin_v=(None if d.get("vin_v") is None else float(d["vin_v"])),
            switch_edge_ns=float(d.get("switch_edge_ns", 5.0)),
            ring_fraction=float(d.get("ring_fraction", 0.25)),
        )


# The consideration TAXONOMY (≈6 types) — each datasheet layout rule is an
# instance of one of these applied to specific nets/pins with a budget. The
# scorer (``score_layout_considerations``) dispatches on this string, so an
# unknown type is a transcription error, not a silent skip.
#   loop_min   — minimise the high-di/dt commutation loop (mounting inductance)
#   decouple   — bypass cap close to its pin (proximity + decoupling loop)
#   isolation  — sensitive net kept clear of a noisy node (min clearance)
#   path_short — power path short + direct (net MST length vs floor)
#   node_min   — switching-node copper area small (SW-net pad span vs floor)
#   plane      — an inner return/power plane present
#   thermal    — thermal-via field under a dissipating pad
CONSIDERATION_TYPES: frozenset[str] = frozenset(
    {"loop_min", "decouple", "isolation", "path_short", "node_min",
     "plane", "thermal"})


@dataclass
class LayoutConsideration:
    """One datasheet **layout consideration** — a written-guideline rule made
    machine-scorable. Supersedes the free-text ``_provenance`` *for scoring*: the
    scorer enumerates these rules (one metric per ``type``) instead of inferring
    intent from the companions/hot_loop/pours heuristically. ``cite`` keeps the
    human provenance (the §-numbered guideline the rule transcribes).

    The fields are a union across the taxonomy; each ``type`` reads the subset it
    needs (the rest stay ``None``/empty). Most are also derivable from the recipe
    (net roles, ``max_dist``, ``hot_loop``, ``electricals``) — this block makes the
    **per-rule mapping explicit and complete** so nothing is graded by heuristic:

    * ``loop_min`` — ``nets`` (the hot-loop power+return roles, e.g. ``[VIN,PGND]``);
      budget comes from the recipe ``electricals`` (overshoot → ``L_max``).
    * ``decouple`` — ``net_role`` + ``role`` (which companion) + ``max_dist_mm``.
    * ``isolation`` — ``sensitive`` role kept ``min_clearance_mm`` from the
      ``noisy`` role (the SW↔FB rule lifted from a *constraint* to a *score*).
    * ``path_short`` — ``nets`` whose source→load copper path must be short+direct
      (graded by the net's pad MST vs the achievable floor; direction never scored).
    * ``node_min`` — ``net`` whose switching-node copper span must be small.
    * ``plane`` — ``net`` that should have an inner return/power plane.
    * ``thermal`` — ``pad`` (the dissipating thermal pad role, e.g. ``EP``) whose
      via field couples it to the plane.

    ``weight`` lets the datasheet's "most critical" language bias the combined
    score (``loop_min`` highest); ``None`` ⇒ the scorer's per-type default."""
    type: str
    rule: Optional[int] = None              # datasheet rule number (provenance)
    nets: list[str] = field(default_factory=list)   # loop_min / path_short roles
    net: Optional[str] = None               # node_min / plane single net role
    net_role: Optional[str] = None          # decouple
    role: Optional[str] = None              # decouple companion role
    max_dist_mm: Optional[float] = None     # decouple budget
    sensitive: Optional[str] = None         # isolation — the quiet net role
    noisy: Optional[str] = None             # isolation — the aggressor node role
    min_clearance_mm: Optional[float] = None
    pad: Optional[str] = None               # thermal — the dissipating pad role
    via_role: Optional[str] = None          # loop_min — the return-via class
    # loop_min — a CONSIDERATIONS-LOCAL per-part SW-overshoot budget. When set, the
    # loop_min scorer rescales the inductance budget L_max by
    # ``loop_ring_fraction / electricals.ring_fraction`` (a part whose integrated
    # FET tolerates more SW overshoot than the generic 0.25 default — calibrated
    # against the trustworthy gold). Local to score_layout_considerations: the recipe
    # ``electricals.ring_fraction`` (hence score_datasheet_intent + the placer) is
    # left untouched, so the intent gate is byte-unchanged.
    #
    # This is a VERDICT boundary, not an optimiser anchor (SR-1076). Since SR-1052 the
    # loop_min verdict is hard at the budget, so this value must ADMIT the part's
    # datasheet-faithful reference layout — a budget the trustworthy gold itself
    # misses cannot be met by any correct board. ``considerations_objective`` keeps
    # anchoring on the generic ``electricals.ring_fraction`` precisely so that
    # loosening this one never loosens the placer (measured: it flips bq25622 to a
    # bigger loop and two broadside caps). ``test_corpus_pipeline.py::
    # test_loop_budgets_admit_the_trustworthy_golds`` enforces the admissibility.
    loop_ring_fraction: Optional[float] = None
    weight: Optional[float] = None
    cite: str = ""
    # PROVENANCE (SR-1014). A transcribed rule quotes a numbered datasheet § in
    # ``cite``. A DERIVED rule carries no citation — it is the recipe restating
    # metadata it already declares (``hot_loop``, ``companions``, ``keepout``,
    # ``wide_nets``, ``pours``) — and names the source field here, e.g.
    # ``derived="keepout"``. See ``considerations_derive``. The distinction is
    # load-bearing: ``compiler`` reads only the TRANSCRIBED subset as evidence of
    # a validated hand-layout reference, so derivation never moves a placement.
    derived: str | None = None

    @property
    def is_derived(self) -> bool:
        return bool(self.derived)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "LayoutConsideration":
        if "type" not in d:
            raise RecipeSchemaError("layout_consideration missing type")
        t = str(d["type"])
        if t not in CONSIDERATION_TYPES:
            raise RecipeSchemaError(
                f"layout_consideration type must be one of "
                f"{'|'.join(sorted(CONSIDERATION_TYPES))}, got {t!r}")
        return cls(
            type=t,
            rule=(int(d["rule"]) if d.get("rule") is not None else None),
            nets=[str(n) for n in d.get("nets", [])],
            net=(str(d["net"]) if d.get("net") else None),
            net_role=(str(d["net_role"]) if d.get("net_role") else None),
            role=(str(d["role"]) if d.get("role") else None),
            max_dist_mm=(None if d.get("max_dist_mm") is None
                         else float(d["max_dist_mm"])),
            sensitive=(str(d["sensitive"]) if d.get("sensitive") else None),
            noisy=(str(d["noisy"]) if d.get("noisy") else None),
            min_clearance_mm=(None if d.get("min_clearance_mm") is None
                              else float(d["min_clearance_mm"])),
            pad=(str(d["pad"]) if d.get("pad") else None),
            via_role=(str(d["via_role"]) if d.get("via_role") else None),
            loop_ring_fraction=(None if d.get("loop_ring_fraction") is None
                                else float(d["loop_ring_fraction"])),
            weight=(None if d.get("weight") is None else float(d["weight"])),
            cite=str(d.get("cite", "")),
            derived=(str(d["derived"]) if d.get("derived") else None),
        )

    def roles_referenced(self) -> set[str]:
        """The net roles this consideration names (the binder resolves these)."""
        roles: set[str] = set(self.nets)
        for r in (self.net, self.net_role, self.sensitive, self.noisy):
            if r:
                roles.add(r)
        return roles


@dataclass
class LayoutRecipe:
    """A full datasheet layout recipe — generic, pin-function-keyed."""
    part_match: PartMatch
    name: str = ""
    pin_map: dict[str, str] = field(default_factory=dict)
    companions: list[Companion] = field(default_factory=list)
    hot_loop: list[str] = field(default_factory=list)
    wide_nets: list[WideNet] = field(default_factory=list)
    # ``keepout`` is the PRIMARY aggressor→victims rule (back-compat: every reader
    # that wants one keep-out reads this). ``keepouts`` carries ALL of them — a
    # multi-rail part (the ADP5052 quad buck: 4 switch nodes, each kept off its FB
    # divider) needs more than one. The JSON ``keepout`` field accepts EITHER a
    # single ``{aggressor, victims}`` object OR a list of them; ``keepout`` is then
    # ``keepouts[0]`` (or ``None``). Single-object recipes are byte-identical.
    keepout: Optional[Keepout] = None
    keepouts: list[Keepout] = field(default_factory=list)
    # Phase 19 R5: a conditional guideline ("X required UNLESS placed away") — the
    # mini-predicate hard part. BQ25622 §11.1 pt7 (separate analog GND not required
    # if analog parts are away from power). ``None`` ⇒ no conditional.
    conditional: Optional[Conditional] = None
    # Phase 19 (b): an equipotential guard ring around a high-impedance node — the
    # precision-LDO SET-pin shield (LT3045). Distinct from ``keepout``; ``None`` ⇒
    # no guard ring. A copper feature graded by ``score_datasheet_intent``.
    guard_ring: Optional[GuardRing] = None
    pours: list[PourSpec] = field(default_factory=list)
    # Phase 18: net_roles that get a LOCAL F.Cu power pour stamped POST-route
    # (the datasheet Fig 11-2 top-layer move — each power cap+pin cluster gets
    # its own copper island carved out of the top ground flood). DECLARATIVE and
    # post-route on purpose: build-time island PourSpecs confuse the DSN router
    # (round 14), so these are emitted after routing via
    # ``hot_loop.local_power_pour_specs``. List only roles a single F.Cu island
    # can bridge — omit a role whose pads straddle a via-saturated corridor (BQ
    # PMID fragments; it is the floor-1 residue). Empty ⇒ no local power pours
    # (byte-identical legacy). See the phase-18 ledger.
    local_power_pours: list[str] = field(default_factory=list)
    # Phase 19 D1: name of a registered :class:`~.datasheet_placement.DatasheetRef`
    # (the datasheet layout figure encoded as per-companion angle+radius from the
    # IC). When set, the compiler drives each matching companion to its slot's
    # *precise* angle via a centroid-relative ``relative_offset_mm`` anchor — the
    # octant ``side_hint`` packer can only hit N/E/S/W±, this hits the figure's
    # exact spread. ``None`` ⇒ side_hint placement (byte-identical legacy).
    datasheet_ref: Optional[str] = None
    # Phase 19 Track B (B0): an INTENT reference — a registered, shipped
    # ``IntentRef`` (``recipes/library/intent/<name>.json``) giving each
    # ``(net_role, role)`` companion slot its datasheet DIRECTION off the IC. When
    # set, the compiler drives each companion to its slot direction at the TIGHT
    # (no-overlap-floor) radius and legalizes it at the BARE courtyard (the
    # intent-realizer), instead of the ``datasheet_ref``'s angle+inflated-radius.
    # A registered name (``"tps61235"``), an inline dict, or — back-compat — a path
    # to an IntentRef JSON or a corpus ``derived_reference.json``. Takes precedence
    # over ``datasheet_ref``. ``gold_ref`` is the deprecated alias. ``None`` ⇒ legacy.
    intent_ref: Optional[str] = None
    # Phase 19 — the intent-realizer SELECTIVE TIGHTNESS KNOB (mm). The no-overlap-
    # floor gap for the HIGH-Z TAPS only (feedback / compensation / pull resistors) —
    # the inductor + hot-loop/decoupler caps keep the tight default, so the SW node +
    # power loops stay short. The tight datasheet-faithful pack crowds the taps' IC-pin
    # routes enough to defeat the router; loosening just the taps gives the router room
    # without lengthening the SI-critical loops. ``None`` ⇒ uniform tight.
    intent_gap_mm: Optional[float] = None
    # Pack the side_hint decap anchors at the BARE courtyard (no routing-channel
    # inflation) so the legalizer keeps each cap at its bare pin-local target — the
    # hand's tucked decap→pin gaps (drives the M6 proximity metric → 0). Unlike
    # ``intent_ref`` this commits to NO datasheet direction, so it fits the flexible
    # decaps-close golds. ``False`` ⇒ byte-identical (channel-inflated legacy pack).
    tight_decaps: bool = False
    #: SR-1372 — pack an overflowing side_hint row into radial RANKS instead of
    #: relaxing the row along the edge. Opt-in per recipe because the corpus
    #: census measured it as a genuine trade, not a free win: it takes tps56a37
    #: from -24.0 % to +10.8 % and adp5052 from -8.9 % to +47.7 % on the
    #: placement loop, and takes lt8640s from +28.6 % to -2.3 %. See
    #: design/rank_wrap_per_recipe_2026-09-04.md.
    rank_wrap_overflow: bool = False
    #: SR-1511 — run SR-1404's finished-board orientation trial for THIS recipe's
    #: hot-loop decouplers. Per-recipe, not a board flag, because the corpus
    #: census measured it as a genuine trade: it buys 11.6-48.4 % of enclosed
    #: hot-loop area on 9 of 21 recipes, but costs datasheet-side agreement on
    #: 5 of those 9 — and on tps25810 it BREAKS the pinned >= 1.0 side-fidelity
    #: floor (1.0 -> 0.9). A global default would take tps25810's and adp5052's
    #: losses to buy lt8640s's win. Costs 1 + 3N placements on the recipes that
    #: ask (10.9x corpus-wide, 47x on mcu_decoupling_congestion), and nothing at
    #: all on the ones that do not. See design/loop_orient_default_on_2026-09-07.md.
    loop_orient_trial: bool = False
    # SR-1226: when one rail carries BOTH a ``bulk``/``output`` spec and a
    # ``decouple`` spec, partition that rail's caps by capacitance — the
    # ``decouple`` spec(s) take the smallest cap(s), the others the rest —
    # instead of every spec seeing every cap (first-spec-wins then binds them
    # all to one spec and the other reports "no bypass cap"). Opt-in: the
    # library recipes that carry both roles (lmr33630, tps25810) keep their
    # measured placements until the flip is FR-validated.
    split_cap_roles_by_value: bool = False
    # SR-1228: the recipe declares an under-EP via field (``_thermal_via_field``);
    # stamping is still ``build_project(thermal_via_field=…)``'s call, but the
    # declaration must survive parsing so a build can SAY it declined to stamp.
    thermal_via_field: bool = False
    # Phase 19 R5: switching electricals from the datasheet TEXT (VIN, FET edge,
    # ring margin). When present (with a hot-loop current), the datasheet-intent
    # loop check grades the hot loop's first-principles mounting INDUCTANCE against
    # a physical overshoot budget instead of the gold-calibrated area band. ``None``
    # ⇒ the area-band fallback (byte-unchanged for recipes that don't opt in).
    electricals: Optional["Electricals"] = None
    # The datasheet's written **layout considerations** made machine-scorable —
    # one :class:`LayoutConsideration` per numbered guideline (the LMR33630 9-rule
    # class). ``score_layout_considerations`` enumerates these (rule-primary gate),
    # flipping the gold from *target* to *sanity check*. Empty ⇒ the heuristic
    # scorers still apply; byte-identical for recipes that don't opt in.
    layout_considerations: list["LayoutConsideration"] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "LayoutRecipe":
        if "part_match" not in d:
            raise RecipeSchemaError("recipe missing part_match")
        ko = d.get("keepout")
        # keepout: a single {aggressor, victims} OR a list of them (multi-rail).
        if ko is None:
            keepouts = []
        elif isinstance(ko, list):
            keepouts = [Keepout.from_dict(k) for k in ko]
        else:
            keepouts = [Keepout.from_dict(ko)]
        # ``gold_ref`` is the deprecated alias for ``intent_ref`` (B0); accept both.
        intent = d.get("intent_ref") or d.get("gold_ref")
        return cls(
            part_match=PartMatch.from_dict(d["part_match"]),
            name=str(d.get("name", "")),
            # pin_map values normalised to strings (pad numbers are strings).
            pin_map={str(k): str(v) for k, v in (d.get("pin_map") or {}).items()},
            companions=[Companion.from_dict(c) for c in d.get("companions", [])],
            hot_loop=[str(r) for r in d.get("hot_loop", [])],
            wide_nets=[WideNet.from_dict(w) for w in d.get("wide_nets", [])],
            keepout=(keepouts[0] if keepouts else None),
            keepouts=keepouts,
            conditional=(Conditional.from_dict(d["conditional"])
                         if d.get("conditional") else None),
            guard_ring=(GuardRing.from_dict(d["guard_ring"])
                        if d.get("guard_ring") else None),
            pours=[PourSpec.from_dict(p) for p in d.get("pours", [])],
            local_power_pours=[str(r) for r in d.get("local_power_pours", [])],
            datasheet_ref=(str(d["datasheet_ref"])
                           if d.get("datasheet_ref") else None),
            intent_ref=(str(intent) if intent else None),
            intent_gap_mm=(float(d["intent_gap_mm"])
                           if d.get("intent_gap_mm") is not None else None),
            tight_decaps=bool(d.get("tight_decaps", False)),
            rank_wrap_overflow=bool(d.get("rank_wrap_overflow", False)),
            loop_orient_trial=bool(d.get("loop_orient_trial", False)),
            split_cap_roles_by_value=bool(d.get("split_cap_roles_by_value", False)),
            thermal_via_field=bool(d.get("_thermal_via_field", False)),
            electricals=(Electricals.from_dict(d["electricals"])
                         if d.get("electricals") else None),
            layout_considerations=[LayoutConsideration.from_dict(lc)
                                   for lc in d.get("layout_considerations", [])],
        )

    def roles_referenced(self) -> set[str]:
        """Every net_role this recipe names anywhere — the binder resolves these."""
        roles: set[str] = set()
        roles.update(c.net_role for c in self.companions)
        roles.update(c.between for c in self.companions if c.between)
        roles.update(self.hot_loop)
        roles.update(w.net_role for w in self.wide_nets)
        roles.update(p.net_role for p in self.pours)
        roles.update(self.local_power_pours)
        for p in self.pours:                       # T5a split: analog-domain roles
            roles.update(p.isolate_signal_roles)
        for ko in self.keepouts:
            roles.add(ko.aggressor)
            roles.update(ko.victims)
        if self.conditional:
            roles.update(self.conditional.away_roles)
            roles.update(self.conditional.from_roles)
        if self.guard_ring:
            roles.add(self.guard_ring.net)
            roles.add(self.guard_ring.encircle)
        for lc in self.layout_considerations:
            roles.update(lc.roles_referenced())
        return roles


# --- loading ---------------------------------------------------------------

_LIBRARY_DIR = Path(__file__).parent / "library"


def load_recipe(source: "str | Path | dict[str, Any]") -> LayoutRecipe:
    """Parse a recipe from a JSON file path, a JSON string, or a dict."""
    if isinstance(source, dict):
        return LayoutRecipe.from_dict(source)
    p = Path(source)
    if p.exists():
        data = json.loads(p.read_text())
    else:
        # Treat the string as inline JSON when it isn't an existing path.
        try:
            data = json.loads(str(source))
        except json.JSONDecodeError as exc:
            raise RecipeSchemaError(
                f"recipe source is neither an existing file nor valid JSON: {source}"
            ) from exc
    return LayoutRecipe.from_dict(data)


def library_recipe(name: str) -> LayoutRecipe:
    """Load a bundled recipe by stem from ``recipes/library/`` (e.g. ``"bq25622"``)."""
    path = _LIBRARY_DIR / f"{name}.json"
    if not path.exists():
        raise RecipeSchemaError(f"no bundled recipe named {name!r} in {_LIBRARY_DIR}")
    return load_recipe(path)


def library_recipes() -> list[LayoutRecipe]:
    """Every bundled recipe — the curated library."""
    if not _LIBRARY_DIR.exists():
        return []
    return [load_recipe(p) for p in sorted(_LIBRARY_DIR.glob("*.json"))]


# Library entries that must never be auto-selected for a real build: gold/
# reference variants and alternate-strategy siblings that share another recipe's
# value_regex (applying them alongside the canonical one would double-anchor the
# same part), plus the synthetic decoupling-congestion fixture.
_NON_PRODUCTION_RECIPE_STEMS = frozenset({
    "bq25622_golden", "bq25622_golden_islands",   # gold references for bq25622
    "tps61235_2layer", "tps61235_split",          # alternate strategies for tps61235
    "mcu_decoupling_congestion",                   # synthetic fixture (^MCU$)
})


def _circuit_parts(circuit: "Any") -> "list[tuple[str, str]]":
    """(value, footprint) for every part of a CircuitSpec or raw spec dict."""
    parts = getattr(circuit, "parts", None)
    if parts is None and isinstance(circuit, dict):
        return [(str(p.get("value", "")), str(p.get("footprint", "")))
                for p in circuit.get("parts", [])]
    return [(str(getattr(p, "value", "")), str(getattr(p, "footprint", "")))
            for p in (parts or [])]


def select_library_recipes(circuit: "Any") -> list[LayoutRecipe]:
    """The bundled recipes whose ``part_match`` matches at least one part in
    ``circuit`` — the auto-selection a build uses to apply every relevant
    datasheet recipe without the caller hand-listing them.

    ``circuit`` is a ``CircuitSpec`` or a raw spec dict. Non-production entries
    (gold variants, alternate-strategy siblings, the synthetic congestion
    fixture) are skipped. When two surviving recipes still match the SAME part
    (e.g. ``LT8640`` also matches an ``LT8640S`` value), the part is assigned to
    the MORE SPECIFIC one (longer value_regex), so a part is never double-
    anchored. Returns the chosen recipes sorted by name for determinism.
    """
    parts = _circuit_parts(circuit)
    candidates = [load_recipe(p) for p in sorted(_LIBRARY_DIR.glob("*.json"))
                  if p.stem not in _NON_PRODUCTION_RECIPE_STEMS]
    chosen: dict[str, LayoutRecipe] = {}
    for value, footprint in parts:
        matching = [r for r in candidates if r.part_match.matches(value, footprint)]
        if not matching:
            continue
        # most specific = longest value_regex; tiebreak by name for determinism.
        best = max(matching, key=lambda r: (len(r.part_match.value_regex or ""),
                                            r.name))
        chosen[best.name] = best
    return [chosen[k] for k in sorted(chosen)]
