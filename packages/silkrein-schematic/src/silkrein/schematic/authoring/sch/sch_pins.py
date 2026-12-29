"""#405 — an authored schematic pose is a PIN on every sheet.

``sch_at_mm`` / ``sch_rotation_deg`` (#404) pose a symbol. Where the legacy
``at_mm`` / ``rotation_deg`` only SEED the layout (a multi-block sheet
band-seeds and discards them), a ``sch_*`` value is a pin: the emitted sheet
has the symbol exactly there, or the build refuses with a
:class:`~silkrein.core.sch_build_error.SchematicBuildError`. It is never
dropped silently.

How it is held, in three layers, and how they relate to the two user-pose
paths that already existed:

1. **Seeding** (``sch_gd/pin_seed.py``): the pinned parts start at their pins
   on every sheet, ride the solve as ONE rigid body (the ``draw`` block's
   ``place`` machinery, SR-1556 — not ``fixed``, which drifts the solve, as
   SR-720 measured), keep their relative layout through block packing and the
   page centring, and count as posed for the movers that already honour a
   ``draw`` pose. That makes the layout plan AROUND them.
2. **The choke point** (here, called from the bridge): after the pipeline,
   every pinned part that some pass still moved is re-posed onto its pin by the
   lock-file re-pose path (SR-705 ``_gd_apply_lock_pins``, the SR-3663 nudge and
   the SR-1877 wire repair), in the frame the pins themselves fix: the mode of
   ``pin - placed`` over the position pins, exactly as ``_lock_frame`` recovers
   a lock's frame. The serializer then holds that frame strictly
   (``serialize_frame.PinnedFrame``), off the A4 page if it must, never
   re-centred.
3. **The check, on the emitted file**: every pin is read back off the
   ``.kicad_sch``; one that is not there exactly is ``pose_unroutable``. The
   netlist of the sheet is compared with the spec by ``build_project``, and an
   open or a short on a build with pins is reported as ``pose_unroutable``
   (``authoring.sch_pins_note``).

The ``draw`` block poses a part RELATIVE to another part or the sheet edge;
the lock holds the poses of the previous build in the placer frame. A pin is
an absolute pose in the emitted frame, and it outranks both: a lock entry for a
pinned part is dropped, the others are carried into the pins' frame.

A multi-unit part is pinned per unit (#716, ``unit_pins``): each entry of the
per-unit form is its own pin, named ``<ref>#u<unit>``. An entry without a ``sch_*``
key leaves its unit to the engine.
"""
from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, replace

from silkrein.core.sch_build_error import SchematicBuildError

from .unit_pins import (
    drawn_as_one,
    emitted_poses,
    pin_names,
    unit_box,
    unit_refs,
    with_unit_nodes,
)

__all__ = ["Pin", "check_emitted", "enforce", "pins_of", "refusals", "report",
           "validate"]

_GRID = 1.27
#: the largest sheet the serializer can choose (A0 landscape, mm).
_A0 = (1189.0, 841.0)


@dataclass(frozen=True)
class Pin:
    """One pinned part: ``at`` in the emitted frame (``None`` = rotation-only
    pin) and ``rot`` (``None`` = the engine picks the rotation)."""

    ref: str
    at: tuple[float, float] | None
    rot: float | None


def pins_of(circuit) -> dict[str, Pin]:
    """``{name: Pin}`` for every part carrying a ``sch_*`` key: the ref, or
    ``<ref>#u<unit>`` for an entry of a multi-unit part placed per unit."""
    out: dict[str, Pin] = {}
    for name, p in pin_names(circuit):
        at = getattr(p, "sch_at_mm", None)
        keyed = getattr(p, "sch_rotation_keyed", False)
        if (at is None and not keyed) or name in out:
            continue
        out[name] = Pin(name, None if at is None else (float(at[0]), float(at[1])),
                        float(p.sch_rotation_deg) % 360.0 if keyed else None)
    return out


def _on_grid(v: float) -> bool:
    return abs(v / _GRID - round(v / _GRID)) < 1e-3


def check_grid(pins: dict[str, Pin]) -> None:
    """``pose_invalid`` for a pinned position off the 1.27 mm connection grid:
    its pins would land off-grid and KiCad would not connect them."""
    bad = sorted(r for r, p in pins.items() if p.at is not None
                 and not (_on_grid(p.at[0]) and _on_grid(p.at[1])))
    if bad:
        raise SchematicBuildError(
            "pose_invalid",
            f"sch_at_mm of {', '.join(bad)} is off the 1.27 mm schematic grid",
            parts=bad, detail={"key": "sch_at_mm", "grid_mm": _GRID,
                               "values": {r: list(pins[r].at) for r in bad}},
            hint="give sch_at_mm as multiples of 1.27 mm (50 mil)")


def _bbox(part, at, rot, catalog):
    from ..sch_gd._util import _lib_id
    from .geometry import body_world_bbox
    try:
        return body_world_bbox(replace(part, at_mm=at, rotation_deg=rot),
                               _lib_id(part), catalog)
    except Exception:
        return (at[0] - 0.01, at[1] - 0.01, at[0] + 0.01, at[1] + 0.01)


def refusals(pins: dict[str, Pin], parts: dict, catalog, *,
             sheet: str | None = None) -> Iterator[SchematicBuildError]:
    """Every refusal of the pinned bodies, in the order :func:`validate` meets them:
    ``pose_off_sheet`` when a pinned body is not on any sheet the serializer can draw
    (negative, or past A0), then one ``pose_conflict`` per pair of pinned bodies that
    overlap (two parts on one point included). Read with the caller's own catalog, so a
    symbol's real body is what is measured."""
    boxes, poses = {}, {}
    for ref, pin in sorted(pins.items()):
        part = parts.get(ref)
        if pin.at is None or part is None:
            continue
        rot = pin.rot if pin.rot is not None else float(part.rotation_deg)
        boxes[ref] = (unit_box(part, pin.at, rot, catalog)
                      or _bbox(part, pin.at, rot, catalog))
        poses[ref] = (pin.at, rot % 360.0)
    off = sorted(r for r, (x0, y0, x1, y1) in boxes.items()
                 if x0 < 0 or y0 < 0 or x1 > _A0[0] or y1 > _A0[1])
    if off:
        yield SchematicBuildError(
            "pose_off_sheet",
            f"pinned symbol(s) {', '.join(off)} do not fit on a sheet "
            f"(0..{_A0[0]:.0f} x 0..{_A0[1]:.0f} mm, A0 landscape)",
            sheet=sheet, parts=off,
            detail={"bodies": {r: [round(v, 2) for v in boxes[r]] for r in off}},
            hint="move sch_at_mm onto the sheet")
    refs = sorted(boxes)
    for i, a in enumerate(refs):
        ax0, ay0, ax1, ay1 = boxes[a]
        for b in refs[i + 1:]:
            bx0, by0, bx1, by1 = boxes[b]
            if ((ax0 < bx1 and bx0 < ax1 and ay0 < by1 and by0 < ay1)
                    or pins[a].at == pins[b].at) and not drawn_as_one(
                        parts[a], parts[b], poses[a], poses[b], catalog):
                yield SchematicBuildError(
                    "pose_conflict",
                    f"pinned symbols {a} and {b} overlap",
                    sheet=sheet, parts=[a, b],
                    detail={"bodies": {a: [round(v, 2) for v in boxes[a]],
                                       b: [round(v, 2) for v in boxes[b]]},
                            "asked": {a: list(pins[a].at), b: list(pins[b].at)}},
                    hint=f"move {a} or {b} so their bodies do not overlap")


def validate(pins: dict[str, Pin], parts: dict, catalog, *, sheet: str | None = None) -> None:
    """Raise the first of :func:`refusals`."""
    for refusal in refusals(pins, parts, catalog, sheet=sheet):
        raise refusal


def frame(pins: dict[str, Pin], parts: dict) -> tuple[float, float]:
    """The emit translation that puts the most position pins exactly on their
    pins: the MODE of ``pin - placed`` (``_lock_frame``'s rule), grid-snapped.
    ``(0, 0)`` with no position pin."""
    votes: Counter = Counter()
    for ref, pin in sorted(pins.items()):
        part = parts.get(ref)
        if pin.at is None or part is None or part.at_mm is None:
            continue
        votes[(round((pin.at[0] - part.at_mm[0]) / _GRID) * _GRID,
               round((pin.at[1] - part.at_mm[1]) / _GRID) * _GRID)] += 1
    if not votes:
        return (0.0, 0.0)
    best = max(votes.values())
    dx, dy = min(k for k, n in votes.items() if n == best)
    return (round(dx, 4), round(dy, 4))


def targets(pins: dict[str, Pin], parts: dict, t: tuple[float, float]) -> dict:
    """``{ref: ((x, y), rot)}`` in the PLACER frame for every pinned part, the
    shape ``_gd_apply_lock_pins`` takes."""
    out = {}
    for ref, pin in sorted(pins.items()):
        part = parts.get(ref)
        if part is None or part.at_mm is None:
            continue
        at = ((round(pin.at[0] - t[0], 4), round(pin.at[1] - t[1], 4))
              if pin.at is not None else tuple(part.at_mm))
        rot = pin.rot if pin.rot is not None else float(part.rotation_deg)
        out[ref] = (at, rot)
    return out


def drift(pins: dict[str, Pin], parts: dict, t: tuple[float, float]) -> dict[str, dict]:
    """How far the pipeline left each pinned part from its pin, before the
    choke point (``{ref: {mm, turned}}``) — the measure of what the seeding
    layer did not hold."""
    out = {}
    for ref, (at, rot) in targets(pins, parts, t).items():
        part = parts[ref]
        mm = math.hypot(part.at_mm[0] - at[0], part.at_mm[1] - at[1])
        out[ref] = {"mm": round(mm, 3),
                    "turned": float(part.rotation_deg) % 360.0 != rot % 360.0}
    return out


def enforce(res, circuit, pins: dict[str, Pin], lock_pins: dict, held_frame):
    """Return ``(pins_now, frame, drift)`` for the bridge's re-pose: the lock pins
    the sch pins outrank removed, the rest carried from the lock's held frame
    into the pins' frame, the sch pin targets added. ``frame`` is what the
    serializer must hold."""
    t = frame(pins, res.parts)
    moved = drift(pins, res.parts, t)
    now = {}
    if lock_pins:
        hx, hy = held_frame if held_frame is not None else (0.0, 0.0)
        for ref, ((x, y), rot) in lock_pins.items():
            if ref not in pins:
                now[ref] = ((round(x + hx - t[0], 4), round(y + hy - t[1], 4)), rot)
    now.update(targets(pins, res.parts, t))
    return now, t, moved


def check_emitted(out_path, pins: dict[str, Pin], *, sheet: str | None = None,
                  multi=frozenset()) -> dict:
    """Read every pin back off the written ``.kicad_sch``. ``pose_unroutable``
    when one is not exactly there (the re-pose could not move it). Returns
    ``{ref: {"at": [x, y], "rot": r}}`` as emitted. ``multi``: the refs placed per unit."""
    have = emitted_poses(out_path, multi)
    got, missed = {}, []
    for ref, pin in sorted(pins.items()):
        pose = have.get(ref)
        if pose is None:
            missed.append(ref)
            continue
        (x, y), rot = pose
        got[ref] = {"at": [round(x, 4), round(y, 4)], "rot": float(rot) % 360.0}
        off = pin.at is not None and (abs(x - pin.at[0]) > 1e-3 or abs(y - pin.at[1]) > 1e-3)
        if off or (pin.rot is not None and float(rot) % 360.0 != pin.rot % 360.0):
            missed.append(ref)
    if missed:
        raise SchematicBuildError(
            "pose_unroutable",
            f"the emitted sheet does not hold the pin of {', '.join(missed)}: the "
            f"re-pose onto the pin could not be drawn",
            sheet=sheet, parts=missed,
            detail={"asked": {r: _asked(pins[r]) for r in missed},
                    "got": {r: got.get(r) for r in missed}},
            hint="move the pin, or drop it and let the engine place the part")
    return got


def _asked(pin: Pin) -> dict:
    return {"at": None if pin.at is None else list(pin.at), "rot": pin.rot}


def report(pins: dict[str, Pin], got: dict, drift_by_ref: dict, reposed, t) -> dict:
    """The sheet's ``schematic_pins`` block."""
    rows = [{"ref": r, "asked": _asked(p), "got": got.get(r),
             "pipeline_drift_mm": drift_by_ref.get(r, {}).get("mm"),
             "pipeline_turned": drift_by_ref.get(r, {}).get("turned"),
             "reposed": r in reposed} for r, p in sorted(pins.items())]
    return {"asked": len(pins), "kept": sum(1 for r in pins if r in got),
            "frame": [t[0], t[1]], "parts": rows}


class Session:
    """The bridge's handle on one sheet's pins, across the builds ``ship_outward``
    may make: what each build's re-pose did, and the frame the shipped one is
    serialized in. Falsy with no pin, and then nothing it returns changes a
    thing."""

    def __init__(self, circuit, *, sheet: str | None = None):
        self.pins = pins_of(circuit)
        self.sheet = sheet
        self._multi = unit_refs(circuit)
        self._state: dict[int, tuple] = {}
        self._frames: dict[int, tuple[float, float]] = {}   # id(geometry) -> frame
        if self.pins:
            check_grid(self.pins)

    def __bool__(self) -> bool:
        return bool(self.pins)

    def with_lock(self, r, held_frame, lock_yielded, lock_pins: dict, mirrors: dict):
        """``_lock_pins_minus_draw``'s triple for build ``r`` with the sch pins merged
        into the re-pose map (see :func:`enforce`). Validates the pins on ``r``'s
        catalog."""
        if not self.pins:
            return lock_yielded, lock_pins, mirrors
        validate(self.pins, r.parts, r.catalog, sheet=self.sheet)
        now, t, moved = enforce(r, None, self.pins, lock_pins, held_frame)
        self._state[id(r)] = (t, moved, [])
        if any(p.at is not None for p in self.pins.values()):
            self._frames[id(r.geometry)] = t      # rotation-only pins fix no frame
        return lock_yielded, now, mirrors

    def repose_circuit(self, r, circuit):
        """The circuit the re-pose of build ``r`` reads its nets from: ``circuit``, or
        its per-unit form when a unit is pinned (``unit_pins.with_unit_nodes``)."""
        if not any(name.rpartition("#u")[0] in self._multi for name in self.pins):
            return circuit
        return with_unit_nodes(circuit, r.catalog)

    def split_moved(self, r, moved: list[str]) -> list[str]:
        """``moved`` without the sch-pinned refs (they are not lock-preserved);
        those are remembered as re-posed for ``r``."""
        if not self.pins or id(r) not in self._state:
            return moved
        self._state[id(r)][2][:] = [m for m in moved if m in self.pins]
        return [m for m in moved if m not in self.pins]

    def frame_of(self, geometry, fallback):
        """The frame a build's ``geometry`` is serialized in: its pins' frame, or
        ``fallback`` for a build with no pin (and any other serialization)."""
        from ..sch_gd.serialize_frame import PinnedFrame
        t = self._frames.get(id(geometry))
        return fallback if t is None else PinnedFrame(*t)

    def result(self, out_path, r) -> dict:
        """``{"schematic_pins": block}`` for the written sheet, after checking every
        pin on it; ``{}`` with no pin."""
        block = self.finish(out_path, r)
        return {} if block is None else {"schematic_pins": block}

    def finish(self, out_path, r) -> dict | None:
        """Check the written sheet and return its ``schematic_pins`` block."""
        st = self._state.get(id(r))
        if st is None:
            return None
        from ..sch_gd.layer2_templates.pin_yield import withdrawn
        got = check_emitted(out_path, self.pins, sheet=self.sheet, multi=self._multi)
        block = report(self.pins, got, st[1], st[2], st[0])
        if not any(p.at is not None for p in self.pins.values()):
            block["frame"] = None
        block["motifs_withdrawn"] = withdrawn(getattr(r, "diag", None))
        return block
