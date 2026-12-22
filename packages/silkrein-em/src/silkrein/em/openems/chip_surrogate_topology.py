"""Issue SR-2325 — a second chip-antenna surrogate topology, as two more
recorded knobs on the same rig.

SR-2251 found that no network meets the catalog bar behind the SR-2223 surrogate
because of the element's Q; SR-2270 laddered the Q knobs and read why: the
mode of the stacked serpentine lives in the coupling between its two layers
through the ceramic, so block loss erases it, a wider strip runs out of
conductor, and the feed slot — the one lever that works — saturates at
18 MHz of −6 dB width against a 60 MHz bar. The Q is the stacked meander's
own, so the next surrogate is a different radiator, not another value.

Two knobs, both ``params`` entries like the SR-2270 ones, both carried into
every solve's ``params`` and the cache key, defaults = the recorded rig:

* ``layers`` — how many serpentine layers the calibration lays down
  (``1``..``3``; the SR-2223 rig is ``2``). ``1`` with a wide
  ``strip_width_mm`` is candidate B of SR-2325: the meander as one thick
  conductor, no inter-layer coupling, the permittivity re-fitted to put the
  shorter conductor's resonance back in the window.
* ``top_plate_mm`` — a conducting plate on the block's TOP face, this long
  along the chip axis from one cell inside the far (non-feed) face, the
  package width across, joined to the LAST limb of the first layer by a
  one-strip-square vertical connector (the inter-layer via's footprint,
  :func:`chip_antenna._end_square`). Candidate A of SR-2325: the plate takes
  the electrical length the single wide layer no longer has, as a
  top-loading capacitance instead of a second coupled layer. ``0`` is no
  plate. The plate must cover the last limb's span along the axis (that is
  where its connector stands), else the knob is refused with the span it
  needs.

Geometry here (:func:`plate_geometry`) plus the one solver-side helper
(:func:`draw_vertical_conductors`) the CSX build calls; the mesh takes the
plate and its via as soft lines like the meander's. ``layers`` acts in the
calibration (:func:`layer_limbs` lays the limbs); a direct solve says
``limb2_mm`` / ``limb3_mm`` as before.
"""
from __future__ import annotations

from typing import Any

TOPOLOGY_KNOBS = ("layers", "top_plate_mm")
LAYERS_DEFAULT = 2
LAYERS_RANGE = (1, 3)


def topology_knobs(params: dict) -> tuple:
    """``(layers or None, top_plate_mm)`` out of ``params``, validated:
    ``layers`` an integer 1..3 when given, ``top_plate_mm`` ≥ 0."""
    layers = params.get("layers")
    if layers is not None:
        lf = float(layers)
        if lf != int(lf) or not (LAYERS_RANGE[0] <= int(lf) <= LAYERS_RANGE[1]):
            msg = f"layers must be an integer in {LAYERS_RANGE}, got {layers}"
            raise ValueError(msg)
        layers = int(lf)
    plate = float(params.get("top_plate_mm") or 0.0)
    if plate < 0:
        msg = f"top_plate_mm must be >= 0, got {plate}"
        raise ValueError(msg)
    return layers, plate


def layer_limbs(layers: int | None, limb_max: float) -> dict:
    """The calibration's limb parameters for ``layers`` full-width layers:
    the SR-2223 rig's two when ``None``."""
    n = LAYERS_DEFAULT if layers is None else int(layers)
    return {"limb_mm": limb_max,
            "limb2_mm": limb_max if n >= 2 else 0.0,
            "limb3_mm": limb_max if n >= 3 else 0.0}


def _along(axis: str, r: list) -> tuple:
    return (r[1], r[3]) if axis == "y" else (r[0], r[2])


def plate_geometry(params: dict, *, axis: str, centre, feed_face: float, d: int,
                   pkg_len: float, half_w: float, meander: list, n_limbs: int,
                   limb: float, w: float, end_square: Any, free_side: int) -> tuple:
    """``(plate_rect, via_rect, top_plate_mm)`` from ``params`` — ``(None,
    None, 0.0)`` without a plate. The plate runs from one strip width inside
    the far (non-feed) face toward the feed face over ``top_plate_mm``, the
    package width across; the via is the free-side end square of the first
    layer's last limb and must lie under the plate."""
    _layers, top_plate_mm = topology_knobs(params)
    if top_plate_mm <= 0.0:
        return None, None, 0.0
    if top_plate_mm > pkg_len - 2.0 * w + 1e-9:
        msg = (f"top_plate_mm must be <= the package length less two strip "
               f"widths ({pkg_len - 2.0 * w:.3g} mm), got {top_plate_mm}")
        raise ValueError(msg)
    s_end = feed_face - d * pkg_len + d * w        # one cell in from the far face
    s_start = s_end + d * top_plate_mm             # toward the feed face
    last = meander[2 * (n_limbs - 1)]
    a0, a1 = _along(axis, last)
    lo, hi = sorted((s_start, s_end))
    if not (lo - 1e-9 <= a0 and a1 <= hi + 1e-9):
        need = abs(s_end - (a0 if d > 0 else a1))
        msg = (f"top_plate_mm={top_plate_mm} does not reach the first layer's "
               f"last limb ({a0:.3f}..{a1:.3f} mm along the axis), where its "
               f"connector stands; it needs >= {need:.3f} mm")
        raise ValueError(msg)
    cx, cy = centre
    if axis == "x":
        plate = [round(lo, 6), round(cy - half_w, 6), round(hi, 6), round(cy + half_w, 6)]
    else:
        plate = [round(cx - half_w, 6), round(lo, 6), round(cx + half_w, 6), round(hi, 6)]
    return plate, end_square(axis, centre, last, limb, free_side, w=w), top_plate_mm


def draw_vertical_conductors(ant, lay: dict, *, h: float, z_stub: float,
                             z_top: float) -> None:
    """The riser from the feed pad up to the first layer, and — with a plate —
    the plate sheet on the block's top face plus its connector from the first
    layer's plane up to it (SR-2325). Solver-side; called by the CSX build."""
    r = lay["riser"]
    ant.AddBox([r[0], r[1], h], [r[2], r[3], z_stub], priority=10)
    if lay.get("top_plate"):
        pl = lay["top_plate"]
        ant.AddBox([pl[0], pl[1], z_top], [pl[2], pl[3], z_top], priority=10)
        v = lay["via_top"]
        ant.AddBox([v[0], v[1], z_stub], [v[2], v[3], z_top], priority=10)


def topology_record(lay: dict) -> dict:
    """What a solve's ``params`` carry for the topology (SR-2325)."""
    return {"layers": 1 + bool(lay.get("meander2")) + bool(lay.get("meander3")),
            "top_plate_mm": float(lay.get("top_plate_mm") or 0.0)}
