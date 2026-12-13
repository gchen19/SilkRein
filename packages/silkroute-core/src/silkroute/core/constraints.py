"""Placement constraints — fixed-position refs in a ``.constraints.json`` sidecar.

A board's ``{project}.constraints.json`` sits alongside ``{project}.kicad_pro``
and pins refs that must not be moved during automated work: USB-C receptacles
that mate to a chassis cutout, mounting holes, board-to-board stacking
headers. Mutations that would touch a fixed ref refuse with a structured
reason unless the caller passes ``force=True``.

Schema::

    {
      "version": 1,
      "fixed": [
        {
          "ref": "J1",
          "x_mm": 10.0,
          "y_mm": 15.0,
          "rotation_deg": 0.0,
          "layer": "F.Cu",
          "xy_tolerance_mm": 0.1,
          "rot_tolerance_deg": 0.0,
          "reason": "USB-C mates with chassis cutout"
        },
        ...
      ]
    }

``ref`` is the only required field — constraints that omit ``x_mm`` / ``y_mm``
/ ``rotation_deg`` still prevent mutations on the ref, they just don't encode
the "correct" pose. This is the common "don't touch this part, I'll handle
it" case.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


CONSTRAINTS_SUFFIX = ".constraints.json"
SCHEMA_VERSION = 1


EDGES: tuple[str, ...] = ("left", "right", "top", "bottom")


@dataclass
class Constraint:
    """One fixed-position / placement entry.

    ``x_mm``/``y_mm``/``rotation_deg``/``layer`` + the tolerances are the
    Phase-1 fixed-pose fields the IPC mutation guard consults. Phase 16 adds the
    *placer*-facing fields:

    * ``edge`` (``"left"``/``"right"``/``"top"``/``"bottom"``) — snap the part
      to a named board edge. Resolved against the board's explicit outline at
      placement time (an edge constraint requires ``board.size_mm`` /
      ``outline_polygon``). ``edge_pos`` ∈ [0, 1] positions the part along that
      edge (0 = top/left end, 1 = bottom/right end, default 0.5 = centred).
    * ``region`` (``(x0, y0, x1, y1)`` board mm) — a hard keep-in box: the
      placer holds the part's courtyard inside it.
    * ``lock`` — hard (``True``, default) vs soft (``False``). A hard anchor is
      pinned exactly (the legalizer/refine never move it); a soft anchor is
      seeded at its target but may be nudged by the surrounding arrangement.
      ``lock`` governs the *point* anchor (absolute coords or ``edge``); a
      ``region`` is always a hard keep-in regardless.
    """
    ref: str
    x_mm: Optional[float] = None
    y_mm: Optional[float] = None
    rotation_deg: Optional[float] = None
    layer: Optional[str] = None
    xy_tolerance_mm: float = 0.0
    rot_tolerance_deg: float = 0.0
    reason: str = ""
    edge: Optional[str] = None
    edge_pos: Optional[float] = None
    region: Optional[tuple[float, float, float, float]] = None
    lock: bool = True
    # Phase 17 D2: relative-to-pin anchor — place this ref near another part's
    # pad (a decap beside its IC power pin). ``relative_to`` is the anchor part's
    # ref, ``relative_pin`` its pad number. The companion is positioned *after*
    # the anchor part is placed: at the anchor pad's world position plus an
    # offset, in the anchor's rotated frame. ``relative_offset_mm`` is an explicit
    # ``(dx, dy)`` in the anchor-local frame; when omitted the companion
    # auto-places just beyond the pad along the outward radial (decoupler-snap
    # style). ``max_dist_mm`` is the companion-centre→pad budget the scorer
    # checks (a ``relative_anchor_violation`` past it). ``side`` is ``"near"``
    # (same side, default) or ``"opposite"`` (backside — deferred in V1). ``lock``
    # (default hard) pins the resolved point into the legalizer ``fixed`` set.
    relative_to: Optional[str] = None
    relative_pin: Optional[str] = None
    relative_offset_mm: Optional[tuple[float, float]] = None
    max_dist_mm: Optional[float] = None
    side: Optional[str] = None
    # Phase 17 E2: connection-aware orientation. When ``orient`` is set the placer
    # rotates this companion so ``face_pad`` (its pad number, e.g. the one on the
    # anchor's net) points at the anchor pin — so a *pad* faces the pin, not the
    # cap's side. Shrinks the pin→pad run (closes the ``max_dist_mm`` budget) and
    # the hot-loop trace. ``face_pad`` ``None`` ⇒ orient the long pad-axis radially
    # (a pad faces the pin, net-agnostic). Default off ⇒ byte-identical.
    orient: bool = False
    face_pad: Optional[str] = None
    # Phase 17 T5: between-pins anchor. When ``relative_pin2`` is set the placer
    # positions this companion *between* ``relative_pin`` and ``relative_pin2``
    # (the cap bridging two IC pins, e.g. an output cap across VOUT/PGND) and
    # orients it so ``face_pad`` faces the first pin and ``face_pad2`` the second —
    # minimising the bare pin-to-pin commutation loop. ``None`` ⇒ the single-pin
    # anchor (byte-identical).
    relative_pin2: Optional[str] = None
    face_pad2: Optional[str] = None
    # Phase 17 T1b: radial stack order. Several companions on ONE IC pin (CPMID1
    # then CPMID2; two SYS output caps) would otherwise land on the same escape
    # line and collide. The placer stacks them along the pin's edge normal in
    # ``(relative_order, ref)`` sequence — innermost order nearest the pin, the
    # next collinear just beyond it. Caps on distinct pins are unaffected.
    relative_order: int = 0
    # Phase 17 session 11: the datasheet figure's side-of-IC for this companion
    # (an octant ``"N"…"NW"`` in the board frame, y-down). The placer's edge-ring
    # packer groups a hinted companion onto the hinted IC edge instead of the
    # geometrically-nearest one and won't slide it around a courtyard corner.
    # ``None`` ⇒ byte-identical legacy nearest-edge behaviour.
    side_hint: Optional[str] = None
    # Phase 19 Track B slice 2: intent-realizer (gold-replay) anchor. The gold
    # board is a *tightly-tucked, fully-routed* reference, so its datasheet-faithful
    # layout already fits the routing — the placer must NOT grow these courtyards by
    # the routing-channel margin (which floors tightness ~0.5 mm looser than the
    # hand). When set, the legalizer packs this companion (and its anchor IC) at the
    # bare manufacturability courtyard, so the realized cluster reaches the gold's
    # M2. ``False`` ⇒ the routing-channel-inflated auto-placement behaviour.
    tight: bool = False
    # Phase 19 (trace-distance kickoff): the companion's recipe role
    # (inductor/decouple/output/resistor/pullup…). The placer uses it to scope the
    # full-grid balanced orientation to current-carrying *series* elements (the
    # inductor bridging SW+VIN), where trace length / commutation loop matters,
    # without re-orienting high-Z sense taps (FB/CC/EN resistors) — for which trace
    # length is electrically irrelevant and a flip only risks the SR-65 FB routability.
    role: Optional[str] = None
    # NO-GOLD pin-tight tuck. Set only when the recipe carries NO gold/datasheet
    # reference (no intent_ref / datasheet_ref / tight_decaps) — a part the placer
    # has never seen a hand layout for. Such a companion still seeds pin-tight: it
    # legalizes at the bare courtyard, auto-bridges its power pin to the nearest
    # device GND pin (short decoupling loop), and DRC-slides clear of adjacent
    # different-net pins — but is left UN-frozen (no gold to pin against, so the
    # legalizer stays free). It is distinct from ``tight``: a gold (intent /
    # tight_decaps) board must NOT set this (its companions are placed by the
    # offset / tight side_hint path and stay byte-identical). ``False`` ⇒ the
    # original loose channel-inflated side_hint placement.
    tuck_bare: bool = False
    #: SR-1372 — this companion's recipe asked for radial rank-wrapping when its
    #: side_hint row overflows the IC courtyard corners. Per-companion (not a
    #: board flag) so one IC's recipe cannot change how another IC's row packs.
    rank_wrap: bool = False
    #: SR-1404 — this companion sits on one of the recipe's ``hot_loop_nets``, i.e.
    #: it is one of the caps ``recipes.grader`` sums into ``hot_loop_area_mm2``.
    #: The placer's orientation trial optimises exactly that sum, so it must
    #: know the same membership: on tps56a37 the four ``decouple``-role
    #: companions include two (C5/C6) the grader does NOT count, and summing
    #: those instead optimises a different quantity and picks worse rotations.
    on_hot_loop: bool = False
    #: SR-1511 — this companion's recipe asked for the SR-1404 orientation trial.
    #: Per-companion (like :attr:`rank_wrap`) so one recipe's choice cannot
    #: change how another IC's board is placed.
    loop_orient: bool = False

    @property
    def is_relative(self) -> bool:
        return self.relative_to is not None


@dataclass
class Constraints:
    """Loaded ``.constraints.json`` — map of ``ref → Constraint``."""
    version: int
    path: Path
    fixed: dict[str, Constraint] = field(default_factory=dict)

    def is_fixed(self, ref: str) -> bool:
        return ref in self.fixed

    def get(self, ref: str) -> Optional[Constraint]:
        return self.fixed.get(ref)

    def refs(self) -> list[str]:
        return sorted(self.fixed)


class ConstraintsSchemaError(ValueError):
    """Structural error in a constraints file — bad version, missing fields, etc."""


def load_constraints(path: Path | str) -> Constraints:
    """Parse a ``.constraints.json`` file and return a :class:`Constraints`.

    Raises :class:`ConstraintsSchemaError` on structural issues (missing
    required fields, duplicate refs, forward-incompatible version). Returns
    an empty :class:`Constraints` when the file doesn't exist — callers that
    need "must exist" semantics should check :meth:`Path.exists` first.
    """
    p = Path(path)
    if not p.exists():
        return Constraints(version=SCHEMA_VERSION, path=p, fixed={})

    try:
        raw = json.loads(p.read_text())
    except json.JSONDecodeError as exc:
        raise ConstraintsSchemaError(f"{p}: invalid JSON: {exc}") from exc

    version = raw.get("version")
    if version is None:
        raise ConstraintsSchemaError(f"{p}: missing 'version' field")
    if version > SCHEMA_VERSION:
        raise ConstraintsSchemaError(
            f"{p}: schema version {version} is newer than supported "
            f"({SCHEMA_VERSION}); upgrade kicad_mcp"
        )

    entries = raw.get("fixed", [])
    if not isinstance(entries, list):
        raise ConstraintsSchemaError(f"{p}: 'fixed' must be a list")

    fixed: dict[str, Constraint] = {}
    for i, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise ConstraintsSchemaError(f"{p}: fixed[{i}] must be an object")
        ref = entry.get("ref")
        if not ref or not isinstance(ref, str):
            raise ConstraintsSchemaError(
                f"{p}: fixed[{i}] missing required 'ref' (non-empty string)"
            )
        if ref in fixed:
            raise ConstraintsSchemaError(
                f"{p}: duplicate constraint for ref {ref!r}"
            )

        edge = entry.get("edge")
        if edge is not None:
            edge = str(edge).lower()
            if edge not in EDGES:
                raise ConstraintsSchemaError(
                    f"{p}: fixed[{i}] 'edge' must be one of {EDGES}, got {edge!r}"
                )
        edge_pos = _opt_float(entry.get("edge_pos"))
        if edge_pos is not None and not (0.0 <= edge_pos <= 1.0):
            raise ConstraintsSchemaError(
                f"{p}: fixed[{i}] 'edge_pos' must be in [0, 1], got {edge_pos}"
            )
        region_raw = entry.get("region")
        region: Optional[tuple[float, float, float, float]] = None
        if region_raw is not None:
            if not isinstance(region_raw, (list, tuple)) or len(region_raw) != 4:
                raise ConstraintsSchemaError(
                    f"{p}: fixed[{i}] 'region' must be [x0, y0, x1, y1]"
                )
            x0, y0, x1, y1 = (float(v) for v in region_raw)
            # Normalise so x0<x1, y0<y1 — authors needn't order the corners.
            region = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))

        side = entry.get("side")
        if side is not None:
            side = str(side).lower()
            if side not in ("near", "opposite"):
                raise ConstraintsSchemaError(
                    f"{p}: fixed[{i}] 'side' must be 'near' or 'opposite', got {side!r}"
                )
        offset_raw = entry.get("relative_offset_mm")
        offset: Optional[tuple[float, float]] = None
        if offset_raw is not None:
            if not isinstance(offset_raw, (list, tuple)) or len(offset_raw) != 2:
                raise ConstraintsSchemaError(
                    f"{p}: fixed[{i}] 'relative_offset_mm' must be [dx, dy]"
                )
            offset = (float(offset_raw[0]), float(offset_raw[1]))
        relative_to = entry.get("relative_to")
        if relative_to is not None and not isinstance(relative_to, str):
            raise ConstraintsSchemaError(
                f"{p}: fixed[{i}] 'relative_to' must be a ref string"
            )
        relative_pin = entry.get("relative_pin")
        if relative_pin is not None:
            relative_pin = str(relative_pin)

        fixed[ref] = Constraint(
            ref=ref,
            x_mm=_opt_float(entry.get("x_mm")),
            y_mm=_opt_float(entry.get("y_mm")),
            rotation_deg=_opt_float(entry.get("rotation_deg")),
            layer=entry.get("layer"),
            xy_tolerance_mm=float(entry.get("xy_tolerance_mm", 0.0)),
            rot_tolerance_deg=float(entry.get("rot_tolerance_deg", 0.0)),
            reason=str(entry.get("reason", "")),
            edge=edge,
            edge_pos=edge_pos,
            region=region,
            lock=bool(entry.get("lock", True)),
            relative_to=relative_to,
            relative_pin=relative_pin,
            relative_offset_mm=offset,
            max_dist_mm=_opt_float(entry.get("max_dist_mm")),
            side=side,
            orient=bool(entry.get("orient", False)),
            face_pad=(None if entry.get("face_pad") is None
                      else str(entry.get("face_pad"))),
        )
    return Constraints(version=int(version), path=p, fixed=fixed)


def _opt_float(v) -> Optional[float]:
    return float(v) if v is not None else None


def constraints_path_for(project: Path | str) -> Path:
    """Return the conventional ``.constraints.json`` path next to a project.

    Accepts a ``.kicad_pro`` / ``.kicad_pcb`` / ``.kicad_sch`` path or a bare
    project stem. Returns ``{project_dir}/{stem}.constraints.json``.
    """
    p = Path(project)
    if p.suffix.lower() in (".kicad_pro", ".kicad_pcb", ".kicad_sch"):
        return p.with_name(f"{p.stem}{CONSTRAINTS_SUFFIX}")
    return p.parent / f"{p.name}{CONSTRAINTS_SUFFIX}"


def _rot_delta_deg(a: float, b: float) -> float:
    """Smallest absolute angular difference between two angles, in degrees.

    Handles wraparound so 359° vs 1° is 2°, not 358°. Result is in [0, 180].
    """
    d = (a - b) % 360.0
    if d > 180.0:
        d = 360.0 - d
    return abs(d)


def check_within_tolerance(
    constraint: Constraint,
    *,
    new_x_mm: Optional[float] = None,
    new_y_mm: Optional[float] = None,
    new_rotation_deg: Optional[float] = None,
    new_layer: Optional[str] = None,
) -> tuple[bool, str]:
    """Decide whether a proposed pose keeps ``constraint``'s ref within tolerance.

    Returns ``(ok, reason)``. ``ok`` is True when the proposed pose is allowed;
    when False, ``reason`` names the axis that broke tolerance and quotes both
    the budget and the overage.

    Semantics, per axis:

    * **XY.** Checked only when the constraint pins *both* ``x_mm`` and
      ``y_mm`` (a pose needs both coordinates to be meaningful) *and* the
      caller proposes at least one new coordinate. The Euclidean distance from
      the pinned pose to the proposed pose (a missing proposed coordinate keeps
      the pinned value, i.e. "no change on that coordinate") must be
      ``<= xy_tolerance_mm``. With the default ``xy_tolerance_mm == 0.0`` any
      nonzero move is out of tolerance — preserving the original "don't touch"
      contract.
    * **Rotation.** Checked only when the constraint pins ``rotation_deg`` and
      the caller proposes ``new_rotation_deg``. The wraparound-aware angular
      delta must be ``<= rot_tolerance_deg`` (default 0.0 → any turn refused).
    * **Layer.** Checked only when the constraint pins ``layer`` and the caller
      proposes ``new_layer``. A layer *change* is always out of tolerance
      (there is no "layer tolerance"); proposing the same layer is fine.

    **Omitted constraint fields are unconstrained.** If the constraint leaves
    an axis unset, that axis imposes no limit — the constraint encodes "I know
    the correct X/Y but not the rotation", not "freeze rotation at wherever it
    currently is". A constraint that pins *no* pose field at all therefore
    passes every proposed pose here; the "don't touch" guarantee for those
    pose-less entries is enforced by :func:`refuse_if_fixed` (which only
    consults tolerances when a pose field is actually pinned).
    """
    # --- layer: pinned layer + a real change is always refused ---
    if constraint.layer is not None and new_layer is not None:
        if new_layer != constraint.layer:
            return (
                False,
                f"layer change {constraint.layer!r}→{new_layer!r} is not "
                f"permitted on a layer-pinned fixed ref",
            )

    # --- rotation: wraparound-aware angular delta vs rot_tolerance_deg ---
    if constraint.rotation_deg is not None and new_rotation_deg is not None:
        delta = _rot_delta_deg(new_rotation_deg, constraint.rotation_deg)
        if delta > constraint.rot_tolerance_deg:
            over = delta - constraint.rot_tolerance_deg
            return (
                False,
                f"rotation delta {delta:.4g}° exceeds rot_tolerance_deg "
                f"{constraint.rot_tolerance_deg:.4g}° by {over:.4g}°",
            )

    # --- xy: Euclidean distance vs xy_tolerance_mm ---
    if (
        constraint.x_mm is not None
        and constraint.y_mm is not None
        and (new_x_mm is not None or new_y_mm is not None)
    ):
        tx = new_x_mm if new_x_mm is not None else constraint.x_mm
        ty = new_y_mm if new_y_mm is not None else constraint.y_mm
        dist = math.hypot(tx - constraint.x_mm, ty - constraint.y_mm)
        if dist > constraint.xy_tolerance_mm:
            over = dist - constraint.xy_tolerance_mm
            return (
                False,
                f"move distance {dist:.4g}mm exceeds xy_tolerance_mm "
                f"{constraint.xy_tolerance_mm:.4g}mm by {over:.4g}mm",
            )

    return (True, "")


def refuse_if_fixed(
    constraints: Optional[Constraints],
    ref: str,
    *,
    op: str,
    force: bool = False,
    new_x_mm: Optional[float] = None,
    new_y_mm: Optional[float] = None,
    new_rotation_deg: Optional[float] = None,
    new_layer: Optional[str] = None,
) -> Optional[dict]:
    """Return a refusal dict if ``ref`` is fixed and the move is disallowed, else None.

    Standard shape every IPC mutation can return verbatim::

        {"ok": False, "reason": "...", "fixed_ref": ref,
         "constraint_reason": <Constraint.reason>, "constraints_path": ...}

    Callers thread the result back to MCP clients unchanged.

    **Tolerance awareness.** When the caller supplies a proposed pose
    (``new_x_mm`` / ``new_y_mm`` / ``new_rotation_deg`` / ``new_layer``) *and*
    the constraint pins the corresponding axis, the move is *allowed* when
    :func:`check_within_tolerance` passes — only out-of-tolerance moves refuse.
    With the default zero tolerances this still refuses any nonzero move, so
    the legacy "don't touch" behavior is preserved exactly.

    **No proposed pose / pose-less constraint.** When no proposed pose is given
    (every ``new_*`` is ``None``) — the legacy call shape — or the constraint
    pins none of the proposed axes, there is nothing to check against, so the
    ref refuses unconditionally (modulo ``force``). This keeps the "I'll handle
    this part myself" entries (ref only, no pose) untouchable.

    ``force=True`` bypasses everything.
    """
    if constraints is None or force:
        return None
    if not constraints.is_fixed(ref):
        return None
    c = constraints.get(ref)
    detail = c.reason if c and c.reason else "fixed placement"

    def _refuse(extra: str = "") -> dict:
        suffix = f" {extra}" if extra else ""
        return {
            "ok": False,
            "reason": (
                f"{op} refused: {ref!r} is a fixed placement per "
                f"{constraints.path.name} ({detail}).{suffix} "
                f"Pass force=True to override."
            ),
            "fixed_ref": ref,
            "constraint_reason": detail,
            "constraints_path": str(constraints.path),
        }

    proposed_any = (
        new_x_mm is not None
        or new_y_mm is not None
        or new_rotation_deg is not None
        or new_layer is not None
    )
    # Does the constraint actually pin any axis the caller is proposing to
    # change? If not, there's no tolerance to evaluate → refuse outright.
    pins_proposed_axis = c is not None and (
        ((new_x_mm is not None or new_y_mm is not None)
         and c.x_mm is not None and c.y_mm is not None)
        or (new_rotation_deg is not None and c.rotation_deg is not None)
        or (new_layer is not None and c.layer is not None)
    )

    if not proposed_any or not pins_proposed_axis:
        return _refuse()

    ok, why = check_within_tolerance(
        c,
        new_x_mm=new_x_mm,
        new_y_mm=new_y_mm,
        new_rotation_deg=new_rotation_deg,
        new_layer=new_layer,
    )
    if ok:
        return None
    return _refuse(why)
