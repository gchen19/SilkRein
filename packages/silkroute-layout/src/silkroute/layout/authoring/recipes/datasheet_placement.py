"""Datasheet-placement oracle (Phase 19 S2) — measure how well a generated PCB
placement matches a datasheet's recommended layout figure.

Motivation: "does this layout look like the datasheet" is a judgment that an
eyeball (human or model) gets wrong, so we need a QUANTITATIVE metric to drive +
verify the match. This encodes a datasheet layout figure as a reference
*relative placement* — each component's angle + normalized radius from the
anchor IC — and scores a built board's deviation from it.

Angle convention (intuitive, y-UP): measured from the IC centre,
0°=East, 90°=North(up on the board), 180°=West, 270°=South(down). The board
frame is y-down, so we negate Δy when taking the angle.

This is the kernel of the planned MCP tool that *derives* placement from a
datasheet: a reference (hand-encoded here; VLM-extractable from the figure
later) → a target the placer drives toward + a fidelity score. Companions are
matched to reference slots by (net_role, role), the same key the recipe uses.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


@dataclass
class DatasheetSlot:
    """One component's target position in the datasheet figure, relative to the
    anchor IC. ``angle_deg`` is the primary signal (which direction off the IC);
    ``radius_norm`` (target distance / IC courtyard half-diagonal) is secondary.
    ``weight`` lets critical parts (the inductor, hot-loop caps) dominate."""
    net_role: str
    role: str
    angle_deg: float
    radius_norm: float = 1.5
    weight: float = 1.0


@dataclass
class DatasheetRef:
    name: str
    source: str                       # the datasheet figure this encodes
    slots: list[DatasheetSlot] = field(default_factory=list)

    def slot(self, net_role: str, role: str) -> "Optional[DatasheetSlot]":
        for s in self.slots:
            if s.net_role == net_role and s.role == role:
                return s
        return None

    @classmethod
    def from_dict(cls, d: dict) -> "DatasheetRef":
        """Build a reference from a plain dict (a VLM extraction or an agent-
        supplied figure encoding). ``slots`` is a list of
        ``{net_role, role, angle_deg, radius_norm?, weight?}``."""
        return cls(
            name=str(d.get("name", "inline")),
            source=str(d.get("source", "")),
            slots=[DatasheetSlot(
                net_role=str(s["net_role"]),
                role=str(s.get("role", "decouple")),
                angle_deg=float(s["angle_deg"]),
                radius_norm=float(s.get("radius_norm", 1.5)),
                weight=float(s.get("weight", 1.0)),
            ) for s in d.get("slots", [])],
        )

    def to_dict(self) -> dict:
        return {"name": self.name, "source": self.source,
                "slots": [{"net_role": s.net_role, "role": s.role,
                           "angle_deg": s.angle_deg, "radius_norm": s.radius_norm,
                           "weight": s.weight} for s in self.slots]}


@dataclass
class SlotDeviation:
    net_role: str
    role: str
    ref_angle: float
    actual_angle: float
    angle_err_deg: float        # wrapped 0..180
    ref_radius: float
    actual_radius: float
    radius_err: float
    weight: float


@dataclass
class DatasheetPlacementGrade:
    name: str
    deviations: list[SlotDeviation] = field(default_factory=list)
    mean_angle_err_deg: float = 0.0       # weighted; the headline match figure
    max_angle_err_deg: float = 0.0
    mean_radius_err: float = 0.0
    n_matched: int = 0
    n_unmatched: int = 0                  # ref slots with no placed companion

    def summary(self) -> dict:
        worst = sorted(self.deviations, key=lambda d: -d.angle_err_deg)[:3]
        return {
            "ref": self.name,
            "mean_angle_err_deg": round(self.mean_angle_err_deg, 1),
            "max_angle_err_deg": round(self.max_angle_err_deg, 1),
            "mean_radius_err": round(self.mean_radius_err, 2),
            "matched": f"{self.n_matched} (+{self.n_unmatched} unmatched)",
            "worst": [f"{d.net_role}/{d.role}: {d.angle_err_deg:.0f}° "
                      f"(ref {d.ref_angle:.0f}° vs {d.actual_angle:.0f}°)"
                      for d in worst],
        }


def _angle_from_ic(icx: float, icy: float, cx: float, cy: float) -> float:
    """y-up angle (deg) of (cx,cy) seen from (icx,icy). Board is y-down → negate
    Δy so 90° reads as 'up on the board'."""
    return math.degrees(math.atan2(-(cy - icy), cx - icx)) % 360.0


def _wrap180(a: float) -> float:
    a = abs(a) % 360.0
    return 360.0 - a if a > 180.0 else a


def grade_datasheet_placement(
    pcb_path: "str | Path", bound, circuit, ref: DatasheetRef,
) -> DatasheetPlacementGrade:
    """Score a built board's companion placement against a datasheet reference.

    Reads placed footprints (rotation-correct, via the same geom the emitter
    uses), computes each companion's angle + normalized radius from the IC
    centre, and compares to the matching reference slot. The weighted mean
    angular error is the headline 'datasheet match' number (0° = perfect)."""
    from silkroute.analysis.analysis.pdn import _parse_pads
    from silkroute.core import sexpr

    from ..pcb import footprint_geom as geom

    pads = _parse_pads(sexpr.load(Path(pcb_path)))
    # IC centre + courtyard half-diagonal (the radius unit)
    ic_ref = bound.ic_ref
    ic_pads = [p.world_at for (r, _n), p in pads.items() if r == ic_ref]
    if not ic_pads:
        return DatasheetPlacementGrade(name=ref.name)
    icx = sum(p[0] for p in ic_pads) / len(ic_pads)
    icy = sum(p[1] for p in ic_pads) / len(ic_pads)
    ic_half = max((math.hypot(p[0] - icx, p[1] - icy) for p in ic_pads), default=1.0) or 1.0

    # companion ref → world centre (mean of its pads)
    comp_centre: dict[str, tuple[float, float]] = {}
    by_ref: dict[str, list] = {}
    for (r, _n), p in pads.items():
        by_ref.setdefault(r, []).append(p.world_at)
    for r, pts in by_ref.items():
        comp_centre[r] = (sum(q[0] for q in pts) / len(pts),
                          sum(q[1] for q in pts) / len(pts))

    g = DatasheetPlacementGrade(name=ref.name)
    wsum = 0.0
    for bc in bound.companions:
        s = ref.slot(bc.net_role, bc.role)
        if s is None or bc.ref not in comp_centre:
            continue
        cx, cy = comp_centre[bc.ref]
        ang = _angle_from_ic(icx, icy, cx, cy)
        rad = math.hypot(cx - icx, cy - icy) / ic_half
        aerr = _wrap180(ang - s.angle_deg)
        g.deviations.append(SlotDeviation(
            net_role=bc.net_role, role=bc.role, ref_angle=s.angle_deg,
            actual_angle=ang, angle_err_deg=aerr, ref_radius=s.radius_norm,
            actual_radius=rad, radius_err=abs(rad - s.radius_norm), weight=s.weight))
        g.mean_angle_err_deg += aerr * s.weight
        g.mean_radius_err += abs(rad - s.radius_norm) * s.weight
        g.max_angle_err_deg = max(g.max_angle_err_deg, aerr)
        wsum += s.weight
        g.n_matched += 1
    matched_keys = {(d.net_role, d.role) for d in g.deviations}
    g.n_unmatched = sum(1 for s in ref.slots if (s.net_role, s.role) not in matched_keys)
    if wsum:
        g.mean_angle_err_deg /= wsum
        g.mean_radius_err /= wsum
    return g


# --- reference registry ------------------------------------------------------
# Hand-encoded from the figure now; VLM-extractable from the datasheet image
# later (the planned "derive layout from datasheet" MCP tool).

TPS61235_FIG39 = DatasheetRef(
    name="tps61235_fig39",
    source="SLVSCK4A Figure 39 Layout Recommendation",
    slots=[
        # the inductor dominates the left; the output caps span the top
        DatasheetSlot("SW", "inductor", angle_deg=180.0, radius_norm=2.2, weight=2.0),
        DatasheetSlot("VOUT", "output", angle_deg=90.0, radius_norm=1.6, weight=1.5),
        DatasheetSlot("VOUT", "bulk", angle_deg=90.0, radius_norm=1.9, weight=1.5),
        # input cap bottom-left; control + feedback on the bottom / bottom-right
        DatasheetSlot("VIN", "decouple", angle_deg=225.0, radius_norm=1.7, weight=1.5),
        DatasheetSlot("CC", "decouple", angle_deg=270.0, radius_norm=1.6),
        DatasheetSlot("CC", "resistor", angle_deg=250.0, radius_norm=1.8),
        DatasheetSlot("FB", "resistor", angle_deg=315.0, radius_norm=1.8),
        DatasheetSlot("EN", "pullup", angle_deg=345.0, radius_norm=2.0),
    ],
)

REFS = {TPS61235_FIG39.name: TPS61235_FIG39}


def get_ref(name: str) -> "Optional[DatasheetRef]":
    return REFS.get(name)


def register_ref(ref: DatasheetRef) -> str:
    """Register a reference (e.g. a VLM extraction) so the placement driver can
    use it by name (a recipe's ``datasheet_ref`` / the compiler look up ``REFS``).
    Returns the name it was registered under."""
    REFS[ref.name] = ref
    return ref.name


def resolve_ref(ref) -> "Optional[DatasheetRef]":
    """Coerce a reference argument to a :class:`DatasheetRef`: a registry name
    (str), an inline figure encoding (dict, e.g. a VLM extraction), or an
    already-built ``DatasheetRef``. ``None`` ⇒ ``None`` (caller falls back to the
    recipe's declared ``datasheet_ref``)."""
    if ref is None or isinstance(ref, DatasheetRef):
        return ref
    if isinstance(ref, dict):
        return DatasheetRef.from_dict(ref)
    return get_ref(str(ref))


# --- the driver: turn a reference into placer anchors (Phase 19 D1) ----------


def datasheet_anchor_offsets(
    ref: DatasheetRef, ic_part, companions, *,
    base_scale: float = 2.0, step_mm: float = 1.6,
) -> dict[str, tuple[float, float]]:
    """Per-companion ``relative_offset_mm`` (IC-local frame) that lands each
    companion at its datasheet slot's *angle* from the IC pad-centroid — the
    driver that closes the side_hint angular gap.

    Each slot's ``angle_deg`` is honoured exactly (the gated match metric); the
    radius is scaled by ``base_scale`` so our discrete 0805/1206 parts clear a
    small IC (the datasheet's normalized radii assume its own component scale),
    and several companions sharing one slot (3 VOUT caps) are **radially
    stacked** outward by ``step_mm`` along the same ray — so they don't
    co-locate *and* every one keeps the exact slot angle (a tangential fan would
    smear the angle at small radius).

    The returned offset is **pin-relative** but still lands the companion at the
    centroid-relative target: ``offset = (centroid_local - pin_local) +
    R(-ic_rot)·(R·cosθ, -R·sinθ)``. The compiler emits it with
    ``relative_pin = bc.ic_pin`` (not None) so the placer can ALSO orient the
    companion toward that pin (trace-length-optimal — a VOUT cap's VOUT pad faces
    the VOUT pin), while the position still resolves to the IC pad-centroid + the
    slot's (angle, radius) — the oracle's angle origin. Keyed by companion ref;
    one entry per ref (first matching slot wins, the compiler's dedupe)."""
    from ..pcb import footprint_geom as geom

    # footprint-LOCAL pad positions (rot=0) — the frame offsets live in
    pads0 = geom.pad_world_positions(ic_part, at=(0.0, 0.0), rot_deg=0.0)
    if not pads0:
        return {}
    cx = sum(x for x, _ in pads0.values()) / len(pads0)
    cy = sum(y for _, y in pads0.values()) / len(pads0)
    ic_half = max((math.hypot(x - cx, y - cy) for x, y in pads0.values()),
                  default=1.0) or 1.0
    ic_rot = ic_part.rotation_deg

    # group by slot, dedupe per ref (first match wins); need a resolved IC pin
    seen: set[str] = set()
    groups: dict[tuple[str, str],
                 tuple[DatasheetSlot, list[tuple[int, str, str]]]] = {}
    for bc in companions:
        s = ref.slot(bc.net_role, bc.role)
        pin = getattr(bc, "ic_pin", None)
        if s is None or bc.ref in seen or pin is None or str(pin) not in pads0:
            continue
        seen.add(bc.ref)
        groups.setdefault((bc.net_role, bc.role), (s, []))[1].append(
            (getattr(bc, "order", 0), bc.ref, str(pin)))

    out: dict[str, tuple[float, float]] = {}
    for _key, (s, items) in groups.items():
        items.sort()
        r0 = s.radius_norm * ic_half * base_scale
        th = math.radians(s.angle_deg)
        for i, (_o, ref_, pin) in enumerate(items):
            r = r0 + i * step_mm
            wx, wy = r * math.cos(th), -r * math.sin(th)   # board y-down delta
            rdx, rdy = geom._rotate2(wx, wy, -ic_rot)
            px, py = pads0[pin]
            out[ref_] = ((cx - px) + rdx, (cy - py) + rdy)
    return out


# --- the intent model: a registered, shippable IntentRef (Phase 19 B0) -------
# The slice-1/2 driver consumed a path to a corpus ``derived_reference.json`` (the
# full mm GoldPlacement — test data). B0 promotes the realizer's input to a
# first-class **IntentRef**: per ``(net_role, role)`` slot, the DIRECTION off the IC
# (the datasheet figure's coarse layout). It is keyed like the recipe's companions
# (net_role/role, NOT the GOOD board's spec-specific refs), so it composes with ANY
# circuit a recipe matches, and registered by name + shipped in the recipe library —
# so a bundled recipe can ``"intent_ref": "tps61235"`` and emit a datasheet-faithful
# placement off the shelf. It carries DIRECTION ONLY (no mm poses): the realizer
# synthesises the radius at the no-overlap floor and the legalizer packs it tight, so
# the IntentRef can't leak the gold's exact placement (anti-Goodhart — the suite's mm
# GoldPlacement, the scoring reference, stays a separate test artifact).


@dataclass
class IntentSlot:
    """One ``(net_role, role)`` companion group's datasheet DIRECTION off the IC
    (y-up degrees: 0=E, 90=N, 180=W, 270=S). All companions on this slot seed at the
    same ray; the bare-courtyard legalizer settles co-located ones into the gold's
    tight stack / side-by-side blob. No radius — synthesised at the no-overlap floor."""
    net_role: str
    role: str
    direction_deg: float
    weight: float = 1.0


@dataclass
class IntentRef:
    """A registered, shippable datasheet-placement intent: per-``(net_role, role)``
    slot direction off the anchor IC, derived from a hand-authored GOOD board (or,
    later, a VLM figure read). Registered by ``name`` + shipped under
    ``recipes/library/intent/<name>.json``; a recipe references it by name."""
    name: str
    source: str
    slots: list[IntentSlot] = field(default_factory=list)

    def slot(self, net_role: str, role: str) -> "Optional[IntentSlot]":
        for s in self.slots:
            if s.net_role == net_role and s.role == role:
                return s
        return None

    def to_dict(self) -> dict:
        return {"name": self.name, "source": self.source,
                "slots": [{"net_role": s.net_role, "role": s.role,
                           "direction_deg": round(s.direction_deg, 2),
                           "weight": s.weight} for s in self.slots]}

    @classmethod
    def from_dict(cls, d: dict) -> "IntentRef":
        return cls(
            name=str(d.get("name", "inline")),
            source=str(d.get("source", "")),
            slots=[IntentSlot(
                net_role=str(s["net_role"]), role=str(s.get("role", "decouple")),
                direction_deg=float(s["direction_deg"]),
                weight=float(s.get("weight", 1.0))) for s in d.get("slots", [])])

    @classmethod
    def from_gold(cls, gold, *, name: "Optional[str]" = None,
                  source: "Optional[str]" = None) -> "IntentRef":
        """Distil a :class:`placement_suite.GoldPlacement` into intent: group the
        measured poses by ``(net_role, role)`` and take each group's circular-mean
        DIRECTION (drops the mm radius — the anti-Goodhart projection)."""
        groups: dict[tuple[str, str], list[float]] = {}
        for p in gold.poses.values():
            groups.setdefault((p["net_role"], p["role"]), []).append(
                float(p["angle_deg"]))
        slots = [IntentSlot(nr, role, _circular_mean_deg(angs))
                 for (nr, role), angs in groups.items()]
        return cls(name=name or getattr(gold, "part", "inline"),
                   source=source or getattr(gold, "source", ""), slots=slots)


def _circular_mean_deg(angs: list[float]) -> float:
    """Mean of co-directional angles (deg), wrap-safe via unit vectors."""
    sx = sum(math.cos(math.radians(a)) for a in angs)
    sy = sum(math.sin(math.radians(a)) for a in angs)
    return math.degrees(math.atan2(sy, sx)) % 360.0


# --- IntentRef registry (shipped under recipes/library/intent/) --------------

INTENT_REFS: dict[str, IntentRef] = {}
_INTENT_LIB = Path(__file__).resolve().parent / "library" / "intent"
_intent_lib_loaded = False


def _load_library_intent_refs() -> None:
    """Lazily register every shipped ``library/intent/<name>.json`` (idempotent)."""
    global _intent_lib_loaded
    if _intent_lib_loaded:
        return
    _intent_lib_loaded = True
    if _INTENT_LIB.is_dir():
        for p in sorted(_INTENT_LIB.glob("*.json")):
            try:
                ref = IntentRef.from_dict(json.loads(p.read_text()))
            except Exception:
                continue
            INTENT_REFS.setdefault(ref.name, ref)
            INTENT_REFS.setdefault(p.stem, ref)


def register_intent_ref(ref: IntentRef) -> str:
    """Register an IntentRef (e.g. a fresh ``from_gold`` distillation) so a recipe's
    ``intent_ref`` can name it. Returns the registered name."""
    INTENT_REFS[ref.name] = ref
    return ref.name


def get_intent_ref(name: str) -> "Optional[IntentRef]":
    _load_library_intent_refs()
    return INTENT_REFS.get(name)


def resolve_intent(ref) -> "Optional[IntentRef]":
    """Coerce a recipe's ``intent_ref`` (or legacy ``gold_ref``) to an
    :class:`IntentRef`: an already-built IntentRef, an inline dict, a registered
    name (the shipped library + anything ``register_intent_ref``-ed), or — for
    back-compat — a filesystem path to either an IntentRef JSON or a corpus
    ``derived_reference.json`` (a GoldPlacement, distilled via ``from_gold``).
    ``None`` ⇒ ``None``."""
    if ref is None or isinstance(ref, IntentRef):
        return ref
    if isinstance(ref, dict):
        return (IntentRef.from_dict(ref) if "slots" in ref
                else IntentRef.from_gold(_gold_from_dict(ref)))
    named = get_intent_ref(str(ref))
    if named is not None:
        return named
    p = Path(str(ref))
    if p.exists():
        d = json.loads(p.read_text())
        return (IntentRef.from_dict(d) if "slots" in d
                else IntentRef.from_gold(_gold_from_dict(d)))
    return None


def _gold_from_dict(d: dict):
    from .placement_suite import GoldPlacement
    return GoldPlacement.from_dict(d)


# --- the intent-realizer driver (Phase 19 Track B) ---------------------------


# High-impedance tap roles — feedback / compensation / pull resistors. The
# SELECTIVE tightness knob (``tap_gap_mm``) loosens ONLY these (they crowd the IC
# pin routes and have no SI reason to hug the IC); the hot-loop components (the
# inductor, output/decoupler caps) keep the tight ``gap_mm`` so the SW node + power
# loops stay short.
_TAP_ROLES = {"resistor", "pullup"}


def intent_anchor_offsets(
    intent, ic_part, companions, footprint_of: dict, *, gap_mm: float = 0.3,
    tap_gap_mm: "Optional[float]" = None,
) -> dict[str, tuple[float, float]]:
    """Per-companion ``relative_offset_mm`` (IC-local) realizing an :class:`IntentRef`
    — the Track-B replacement for :func:`datasheet_anchor_offsets`.

    **Selective tightness knob (routability, SR-65).** A uniform loosening to clear the
    tight pack's congestion also pushed the INDUCTOR far off the IC (long SW node, bad
    SI). So ``tap_gap_mm`` (when set) loosens ONLY the high-Z taps (``_TAP_ROLES`` —
    the FB/EN/CC resistors that crowd the IC pin routes), giving the router room for
    them, while the inductor + hot-loop/decoupler caps keep the tight ``gap_mm`` (hug
    the IC, stay short-loop). ``None`` ⇒ uniform ``gap_mm`` for all.

    Each companion seeds at its ``(net_role, role)`` slot's DIRECTION off the IC (the
    datasheet figure's coarse layout — 1 of 3 DOF), with the radius **synthesised** at
    the no-overlap floor (``IC-support + companion-support + gap`` toward the ray)
    instead of the old ``radius_norm × ic_half × 2.0`` inflation. Companions sharing a
    slot (the 3 VOUT caps, the FB divider) seed at the SAME ray; the bare-courtyard
    legalizer settles them into the gold's tight collinear stack / side-by-side blob.

    **Slice 2 — tightness to the hand floor.** The looseness was the placer growing
    every courtyard by the routing-channel margin before legalizing (~0.5 mm looser
    than the tightly-tucked, fully-routed gold board, + column jitter). The fix is the
    ``tight`` anchor (compiler ``intent_mode`` → ``Constraint.tight``): the legalizer
    packs these companions and their anchor IC at the BARE courtyard. Measured vs the
    old auto driver: tps61235 M2 5.15→2.76 / M1 2.66→0.72 / M4 0.83→1.0; bq M1
    2.92→1.78; tps25810 M1 1.52→1.08. An explicit radial cluster-stacker was tried and
    REVERTED — looser than the bare legalizer's natural packing.

    Orientation is left to the compiler's ``face_pad`` (active pad → IC pin). Same
    pin-relative, IC-local offset contract as the datasheet driver. The companion
    footprint (for the support estimate) comes from ``footprint_of``; a small support
    error is a seed the legalizer corrects. Keyed by companion ref."""
    from ..pcb import footprint_geom as geom
    from ..pcb.footprint_geom import FOOTPRINT_CATALOG

    if intent is None:
        return {}
    pads0 = geom.pad_world_positions(ic_part, at=(0.0, 0.0), rot_deg=0.0)
    if not pads0:
        return {}
    cx = sum(x for x, _ in pads0.values()) / len(pads0)
    cy = sum(y for _, y in pads0.values()) / len(pads0)
    ic_rot = ic_part.rotation_deg
    # IC courtyard half toward a ray: support of the (symmetric) AABB.
    ic_hw, ic_hh = geom.courtyard_size_half_extents(ic_part)   # SR-1901: about the pad centroid

    class _P:                       # lightweight part for courtyard_half_extents
        __slots__ = ("footprint", "rotation_deg")

    def _comp_hw_hh(ref: str) -> tuple[float, float]:
        fp = footprint_of.get(ref, "")
        if fp not in FOOTPRINT_CATALOG:
            return (0.5, 0.5)
        p = _P()
        p.footprint = fp
        p.rotation_deg = 0.0        # a seed extent; the legalizer finalises overlap
        return geom.courtyard_size_half_extents(p)

    def _support(hw: float, hh: float, th: float) -> float:
        """AABB half-extent toward ray ``th`` — the directional reach, not the
        (over-loose) half-diagonal."""
        return abs(hw * math.cos(th)) + abs(hh * math.sin(th))

    seen: set[str] = set()
    out: dict[str, tuple[float, float]] = {}
    for bc in companions:
        ref = bc.ref
        pin = getattr(bc, "ic_pin", None)
        s = intent.slot(bc.net_role, bc.role)
        if ref in seen or s is None or pin is None or str(pin) not in pads0:
            continue
        seen.add(ref)
        th = math.radians(float(s.direction_deg))
        hw, hh = _comp_hw_hh(ref)
        g = tap_gap_mm if (tap_gap_mm is not None and bc.role in _TAP_ROLES) else gap_mm
        r = _support(ic_hw, ic_hh, th) + _support(hw, hh, th) + g
        wx, wy = r * math.cos(th), -r * math.sin(th)         # board y-down delta
        rdx, rdy = geom._rotate2(wx, wy, -ic_rot)
        px, py = pads0[str(pin)]
        out[ref] = ((cx - px) + rdx, (cy - py) + rdy)
    return out


def resolve_gold(gold_ref):
    """Back-compat alias — ``gold_ref`` is now resolved as an :class:`IntentRef`
    (B0). Prefer :func:`resolve_intent`."""
    return resolve_intent(gold_ref)
