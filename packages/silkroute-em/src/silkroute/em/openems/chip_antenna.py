"""Issue SR-2223 — a ceramic chip antenna evaluated ON THE USER'S BOARD (lanes
B2–B4 of SR-584): a calibrated surrogate, the vendor-EVB known answer, and the
ground-plane sweep.

**What is simulable, and what is not.** The ceramic's internals are not: no
vendor publishes the LTCC metallisation. But the chip is a small coupling
element and the host ground plane is half the radiator (SR-584), so the
board-dependent part of the answer — where the resonance lands, how wide it
is and how much of the accepted power leaves as radiation, **relative to the
vendor's evaluation board** — is both the part this can model and the part a
designer can act on.

**The surrogate.** A dielectric block of the catalog ``package_mm`` standing
on the two terminal pads, carrying what an LTCC chip actually carries: a
**stacked serpentine meander** buried inside the block — two layers (at a
third and two thirds of the height) joined at the far end by a vertical
connector, fed by a riser from the FEED pad up the feed-end face. Each
layer's limbs run across the chip, one mesh cell wide (``STUB_WIDTH_MM``) at a
two-cell pitch, over ``stub_len_mm`` of the body. Parameters, calibrated per
part and recorded with provenance (``footprints/data/
chip_antenna_calibration.json``, never hard-coded here):

* ``eps_r_block`` — the ceramic's permittivity, the continuous knob: the two
  layers couple THROUGH the block, so it sets where the stacked meander's
  fundamental sits (an LTCC chip's actual tuning element);
* ``limb_mm`` / ``limb2_mm`` / ``limb3_mm`` — the layers' limb lengths (one
  cell = a straight strip, 0 = layer absent); ``stub_len_mm`` the span along
  the body. Held at the package width / length by the calibration.

How the parameter set was arrived at, all measured on the EVB rig: a single
buried strip is a short monopole (2.6 − j48 Ω at 2.45 GHz) whose reactance
the block's εr does not move (20 → 60: 0.8 Ω — its field lives outside a
1.6 × 1.3 mm block); a full single-layer meander (10.4 mm of conductor) has
no series resonance in the window (a −0.44 dB dip at +6.3 %); two full layers
(20.8 mm) resonate properly (R 42 Ω) at +26 %; a third layer goes UP (+32 %),
so conductor length is exhausted and the inter-layer coupling is what is
left. A lumped series inductance at the FEED pad (``load_nh``, kept as an
opt-in knob) was tried first: openEMS's lumped RLC element reproduces 3.1 nH
to 1 % on a 0.5 mm reference mesh in every box shape, and on this rig's
sub-0.3 mm cells it read as a wire (+3.6 Ω), then went non-passive (energy
flat for 4.8 M steps) on a 0.04 mm cell. A geometric conductor has no such
regime.

Calibration = the surrogate on the EVB geometry resonates at the catalog
``center_mhz`` within ±1 % and is graded against the published return-loss
bar (:func:`calibrate_chip_surrogate`). Everything after that is
**comparative**: the same surrogate on the user's plane, reported as deltas
against the same surrogate on the EVB (:func:`simulate_chip_antenna` is one
solve; :func:`~.chip_antenna_static.evaluate_chip_antenna` composes the two).

**The matching network (SR-2251).** The real part is measured through the
vendor EVB's tee (1.0 pF / 2.7 nH / 3.9 nH for the 2450AT18); the un-tuned
surrogate reflected 95 % of the offered power and the SR-2226 plane sweep found
no resonance for the plane to move. Every solve now applies the catalog's
``matching.evb_values`` as IDEAL lumped elements at the one-port's reference
plane — a circuit cascade on the retained swept impedance, not elements in
the field solution (the SR-2223 lumped-L attempt read as a wire on this mesh
and went non-passive on a finer one) — and grades the matched port:
``f_res``, ``bw_10db_hz``, ``in_band`` are the matched port's, ``unmatched``
keeps the raw ones, ``matching`` says what was applied and where
(:mod:`.chip_matching`). ``matching=None`` opts out.

**The Q knobs (SR-2270).** The tee reached −0.22 dB on the calibrated
surrogate because its Q is several times the real chip's (the raw dip only
touches −6 dB; 29.8 MHz wide at −3 dB). ``tan_d_block``, ``strip_width_mm``
and ``gcpw_gap_mm`` in ``params`` lower it — each a recorded knob defaulting
to the SR-2223 rig — and ``raw_dip_6db`` / ``raw_dip_3db`` on every result read
the raw dip's width off the retained sweep (:mod:`.chip_surrogate_q`).

**One rig for both sides, by construction.** SR-2189 measured the IFA tuner and
the SR-767 gate disagreeing by 5–7 % on the same copper because they were two
rigs. Here the EVB reference and the user's board go through the *same*
synthetic rig (this module), on the gate's verdict mesh (0.30 mm copper cell,
1.5 mm background, PML_8, λ0/4 air — :func:`~.antenna_gate.recipe_for`), so a
delta is a delta and not a rig disagreement. The price is that the user's
board is reduced to its ground-plane geometry (rectangles per copper layer,
the clearance, the chip's position and axis, the stackup) rather than exported
copper-for-copper: ``simulate_ports`` cannot evaluate a far field, and η_rad
is one of the three numbers asked for.
"""
from __future__ import annotations

import json
import math
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
from silkroute.analysis.analysis.impedance import solve_width_for_z0
from silkroute.parts.footprints.antenna_catalog import ChipAntenna, load_catalog

from .antenna_gate import DEFAULT_COPPER_CONDUCTIVITY_S_PER_M, antenna_verdict, recipe_for
from .chip_surrogate_coupling import apply_coupling_geometry, coupling_layout, coupling_record
from .chip_surrogate_q import (
    BLOCK_TAN_D,
    SURROGATE_KNOBS,
    block_loss_model,
    block_material,
    resolve_gcpw_gap,
    s11_dip_width,
    series_q,
    surrogate_knobs,
)
from .chip_surrogate_topology import (
    draw_vertical_conductors,
    layer_limbs,
    plate_geometry,
    topology_record,
)
from .ifa_tune import VERDICT_MESH_RES_BG_MM, VERDICT_MESH_RES_FINE_MM
from .workdir import manages_sim_workdir

__all__ = ["CALIBRATION_PATH", "RIG_VERSION", "calibrate_chip_surrogate", "evb_geometry",
           "ground_plane_sweep", "load_calibration", "resolve_entry", "simulate_chip_antenna",
           "surrogate_layout"]

#: Where calibrated parameters live, keyed by catalog ``id``. Read by
#: :func:`load_calibration`; written by :func:`calibrate_chip_surrogate`
#: (``record=True``) and the SR-2223 scripts. A parameter that is not in this
#: file does not exist — the module carries no fallback constants.
CALIBRATION_PATH = (Path(__file__).resolve().parents[1] / "footprints" / "data"
                    / "chip_antenna_calibration.json")
CALIBRATION_SCHEMA = 1
#: Bumped whenever the rig geometry or mesh recipe changes in a way that moves
#: a measured number; a calibration recorded under another version is stale.
#: ``2251-v1``: the field rig is SR-2223's; the calibration's objective moved
#: from the raw port to the port behind the vendor matching network, so a
#: ``2223-v1`` record (fitted on the raw port, no retained sweep) is stale.
#: ``2270-v1``: the block may be lossy (``tan_d_block``), the meander strip
#: wider than one cell (``strip_width_mm``) and the feed slot a knob
#: (``gcpw_gap_mm``); a ``2251-v1`` record was fitted on the lossless
#: one-cell surrogate and carries none of the three, so it is stale until a
#: solve on this rig re-records it with them.
RIG_VERSION = "2270-v1"

# --- rig constants: every one a documented choice, none a calibration -------
#: The EVB stack-up the datasheet does NOT state (Johanson 36S0021A Rev 4.0 gives
#: the copper drawing only): assumed 1.0 mm FR4, tan δ 0.02. Recorded in the
#: calibration's ``assumptions`` so a reader can see the assumption, not just
#: the number it produced.
EVB_H_MM = 1.0
EVB_EPS_R = 4.4
EVB_LOSS_TANGENT = 0.02
COPPER_MM = 0.035
#: Land pattern read off the datasheet page-3 raster: 4.2 mm overall, 2.6 mm
#: between pads → 0.8 mm pads, the chip's 3.2 mm body centred (0.5 mm overhang).
LAND_LEN_MM = 4.2
PAD_LEN_MM = 0.8
#: The NC end's distance from the board edge on the EVB raster (~0.5 mm).
EDGE_MARGIN_MM = 0.5
#: The meander's strip width — ONE copper cell of the gate mesh — and its
#: pitch, two cells: a limb, a gap, a limb. Coarse, but every edge is a mesh
#: line (a 1.0 mm strip beside a 1.074 mm trace once put two forced lines
#: 37 µm apart, the CFL timestep collapsed 6× and every solve ran 23 k steps
#: instead of ~4 k — measured, EVB rig).
STUB_WIDTH_MM = VERDICT_MESH_RES_FINE_MM
#: Meander lines may be merged onto a neighbouring forced line within this
#: distance (a third of a cell): a limb end 50 µm from the trace edge is a
#: sliver, and a limb 50 µm shorter is the same antenna.
MESH_MERGE_FRAC = 1.0 / 3.0
#: Hard ceiling on timesteps whatever the excitation budget asks for: a
#: surrogate solve on this rig converges in ~4–25 k steps, and a flat energy
#: trace is an unphysical element or an undamped resonator, not a long solve.
MAX_TIMESTEPS = 150_000
#: The block's permittivity when a solve does not say (LTCC-class). The
#: calibration FITS it for the two-layer meander; a single strip does not
#: feel it (see the module docstring).
BLOCK_EPS_R = 20.0
#: The gap in the feed trace that an opt-in ``load_nh`` bridges, at the FEED
#: pad's outer edge. Experimental — see the module docstring.
LOAD_GAP_MM = 0.3
#: The stub is BURIED at this fraction of the block height (0.5 = mid-height)
#: so it sees the ceramic's full permittivity — on the block's top face it
#: saw half of it and the surrogate had no resonance in the window at all
#: (measured on the EVB at eps_r 20: R = 0.16 ohm, |S11| -0.02 dB in band).
STUB_DEPTH_FRAC = 0.5
#: The one-port sits this far inside the ground plane along the feed line,
#: where a reference plane exists (the SR-651 placement note).
FEED_IN_PLANE_MM = 4.0
#: GCPW slot each side of the feed where the top layer carries ground: the
#: slot edges sit ON the chip body's edges (``(package width − trace width) /
#: 2``) for the same sliver reason; this is the fallback when the trace is
#: wider than the package (:func:`~.chip_surrogate_q.resolve_gcpw_gap`, where
#: the SR-2270 ``gcpw_gap_mm`` knob overrides both).
GCPW_GAP_MM = 0.3
#: Sweep window and grading, the gate's (0.55–1.45 × f0, 701 points).
SWEEP_SPAN = 0.45
SWEEP_N = 701
DEFAULT_RESONANCE_TOL_PCT = 1.0

_C_MM_PER_S = 299_792_458e3


# ---------------------------------------------------------------------------
# catalog
# ---------------------------------------------------------------------------

def _norm(s: Any) -> str:
    return "".join(c for c in str(s).lower() if c.isalnum())


def resolve_entry(mpn_or_entry: Any, *, catalog_path: Path | None = None) -> ChipAntenna:
    """The catalog entry for an MPN (exact, case-insensitive, aliases included).

    Accepts a :class:`ChipAntenna`, a seed dict, a catalog ``id`` or an MPN.
    Raises ``ValueError`` naming the near misses when nothing matches exactly
    — a surrogate calibrated for one part must not be applied to its sibling
    on a substring hit.
    """
    if isinstance(mpn_or_entry, ChipAntenna):
        return mpn_or_entry
    if isinstance(mpn_or_entry, dict):
        return ChipAntenna.from_dict(mpn_or_entry)
    want = _norm(mpn_or_entry)
    doc = load_catalog(catalog_path)
    entries = [ChipAntenna.from_dict(e) for e in doc.get("entries", [])]
    for e in entries:
        if want == _norm(e.id) or any(want == _norm(n) for n in e.all_names):
            return e
    near = [e.mpn for e in entries
            if any(want in _norm(n) or _norm(n) in want for n in e.all_names)]
    msg = (f"no catalog entry matches {mpn_or_entry!r} exactly"
           + (f" (near: {near})" if near else "")
           + " — find_antennas(mpn=…) lists what the catalog knows")
    raise ValueError(msg)


def _primary_band(entry: ChipAntenna, f0_hz: float | None):
    if f0_hz is not None:
        for b in entry.bands:
            if b.contains(f0_hz / 1e6):
                return b
    return entry.bands[0]


# ---------------------------------------------------------------------------
# rectangles (axis-aligned, mm, [x0, y0, x1, y1])
# ---------------------------------------------------------------------------

def _rect(x0: float, y0: float, x1: float, y1: float) -> list:
    return [round(min(x0, x1), 6), round(min(y0, y1), 6),
            round(max(x0, x1), 6), round(max(y0, y1), 6)]


def _rect_area(r) -> float:
    return max(0.0, r[2] - r[0]) * max(0.0, r[3] - r[1])


def _rect_subtract(outer, hole) -> list:
    """``outer`` minus ``hole`` as up to four axis-aligned pieces (empty
    pieces dropped). Pure geometry; the rig and the static stage both use
    it to turn a pour-minus-keepout into the rectangles the rig draws."""
    ox0, oy0, ox1, oy1 = outer
    hx0, hy0, hx1, hy1 = hole
    ix0, iy0 = max(ox0, hx0), max(oy0, hy0)
    ix1, iy1 = min(ox1, hx1), min(oy1, hy1)
    if ix0 >= ix1 or iy0 >= iy1:
        return [list(outer)]
    out = []
    if ix0 > ox0:
        out.append(_rect(ox0, oy0, ix0, oy1))
    if ix1 < ox1:
        out.append(_rect(ix1, oy0, ox1, oy1))
    if iy0 > oy0:
        out.append(_rect(ix0, oy0, ix1, iy0))
    if iy1 < oy1:
        out.append(_rect(ix0, iy1, ix1, oy1))
    return [r for r in out if _rect_area(r) > 1e-9]


def _rects_subtract(rects, hole) -> list:
    out: list = []
    for r in rects:
        out.extend(_rect_subtract(r, hole))
    return out


def _expand(r, dx: float, dy: float) -> list:
    return _rect(r[0] - dx, r[1] - dy, r[2] + dx, r[3] + dy)


# ---------------------------------------------------------------------------
# geometry: the EVB, and the surrogate's rectangles on any board
# ---------------------------------------------------------------------------

def evb_geometry(entry: Any, *, plane_len_mm: float | None = None,
                 h_mm: float = EVB_H_MM, eps_r: float = EVB_EPS_R,
                 loss_tangent: float | None = EVB_LOSS_TANGENT,
                 feed_in_plane_mm: float = FEED_IN_PLANE_MM) -> dict:
    """The vendor evaluation board as rig geometry, from the catalog entry.

    Johanson 36S0021A Rev 4.0 p.3 (the raster the catalog was transcribed
    from): a 46 × 20 mm board whose ground plane is everything but one
    corner square of side ``ground_clearance_mm.length_mm`` (6.5 mm — the
    drawing's 13.5 + 6.5 = 20). Inside that square the copper-free
    ``ground_clearance_mm`` rectangle (4 × 6.5) holds the chip, body parallel
    to the 6.5 mm side along the board edge, FEED pad toward the plane; the
    matching network sits in the remaining 2.5 × 6.5 strip. The feed enters
    along the chip's axis from the plane above — so the rig's generic rule,
    "the feed runs along the body axis from the FEED pad into the first
    ground it meets", reproduces the EVB without a special case.

    ``plane_len_mm`` replaces the 39.5 mm plane (the B3 sweep); the board
    grows or shrinks with it and the notch stays the same.
    """
    e = resolve_entry(entry)
    gc, bm = _evb_inputs(e)
    width = float(bm["width"])
    notch = float(gc.length_mm)
    plane_len = (float(plane_len_mm) if plane_len_mm is not None
                 else float(bm["length"]) - notch)
    if plane_len <= 0:
        msg = f"plane_len_mm must be positive, got {plane_len}"
        raise ValueError(msg)
    length = plane_len + notch
    ground = [_rect(0.0, 0.0, plane_len, width),
              _rect(plane_len, notch, length, width)]
    clearance = _rect(length - gc.width_mm, 0.0, length, gc.length_mm)
    cx = length - gc.width_mm / 2.0
    cy = EDGE_MARGIN_MM + LAND_LEN_MM / 2.0
    return {
        "label": (f"EVB {(e.evb or {}).get('part') or e.mpn}"
                  + (f" plane {plane_len:g} mm" if plane_len_mm is not None else "")),
        "source": "evb",
        "board": _rect(0.0, 0.0, length, width),
        "plane_len_mm": plane_len,
        "h_mm": float(h_mm), "eps_r": float(eps_r),
        "loss_tangent": loss_tangent, "copper_mm": COPPER_MM,
        "ground_top": ground, "ground_bottom": ground,
        "stitch_walls": True,
        "chip": {"centre": [round(cx, 6), round(cy, 6)], "axis": "y", "feed_dir": 1},
        "clearance": clearance,
        "feed_in_plane_mm": float(feed_in_plane_mm),
        "assumptions": _evb_assumptions(h_mm, eps_r, loss_tangent),
    }


def _evb_inputs(e: ChipAntenna) -> tuple:
    gc = e.ground_clearance
    if gc is None:
        msg = f"{e.mpn}: the catalog records no ground_clearance_mm — no EVB geometry"
        raise ValueError(msg)
    bm = (e.evb or {}).get("board_mm") or {}
    if not bm.get("length") or not bm.get("width"):
        msg = f"{e.mpn}: the catalog records no evb.board_mm — no EVB geometry"
        raise ValueError(msg)
    return gc, bm


def _evb_assumptions(h_mm: float, eps_r: float, loss_tangent: float | None) -> list:
    return [
        (f"EVB stack-up not stated in the datasheet: {h_mm:g} mm, eps_r "
         f"{eps_r:g}, tan d {loss_tangent} assumed"),
        ("ground plane = board minus one corner square of the clearance "
         "length (datasheet p.3 raster: 13.5 + 6.5 = 20 mm)"),
        (f"chip NC end {EDGE_MARGIN_MM:g} mm from the board edge; land "
         f"{LAND_LEN_MM:g} mm with {PAD_LEN_MM:g} mm pads (datasheet p.3)"),
        ("ground vias modelled as PEC walls along the plane edges "
         "(datasheet: 'highly recommended')"),
        ("matching network: ideal lumped elements at the port when the solve's "
         "`matching` block says applied; not in the field solution"),
    ]


def _axis_rect(axis: str, centre, a0: float, a1: float, half_w: float) -> list:
    """A rectangle spanning ``[a0, a1]`` along ``axis`` through ``centre`` and
    ``±half_w`` across it."""
    cx, cy = centre
    if axis == "x":
        return _rect(a0, cy - half_w, a1, cy + half_w)
    return _rect(cx - half_w, a0, cx + half_w, a1)


def _feed_port_along(geo: dict, axis: str, d: int, start: float, t0: float) -> tuple:
    """``(plane edge, port position)`` along the chip axis: the first
    bottom-layer ground rectangle the feed ray enters, and a point
    ``feed_in_plane_mm`` (or half the rectangle, if shorter) inside it."""
    lo_i, hi_i = (0, 2) if axis == "x" else (1, 3)
    lo_t, hi_t = (1, 3) if axis == "x" else (0, 2)
    hits = []
    for r in geo.get("ground_bottom") or []:
        if not (r[lo_t] <= t0 <= r[hi_t]):
            continue
        near = r[lo_i] if d > 0 else r[hi_i]
        far = r[hi_i] if d > 0 else r[lo_i]
        if d * (near - start) >= -1e-9:
            hits.append((d * (near - start), near, far))
    if not hits:
        msg = ("the FEED pad's axis never reaches a bottom-layer ground plane, "
               "so the feed line has no reference under which to place the "
               "one-port — the rig needs ground beyond the feed end of the chip")
        raise ValueError(msg)
    _dist, edge, far = min(hits)
    depth = min(float(geo.get("feed_in_plane_mm", FEED_IN_PLANE_MM)),
                abs(far - edge) / 2.0)
    return edge, edge + d * depth


def _meander_rects(axis: str, centre, feed_face: float, d: int,
                   span: float, limb: float, start_side: int = 1,
                   w: float = STUB_WIDTH_MM) -> tuple:
    """The serpentine: limbs ``w`` wide across the chip at a pitch of ``w``
    plus one cell (the gap between limbs is always one cell, SR-2270) from the
    feed face inward over ``span``, joined by ``w``-wide connectors on
    alternating sides. Returns ``(rects, n_limbs, conductor_len_mm)``. At
    ``limb == w`` it is a straight strip."""
    w = float(w)
    pitch = w + STUB_WIDTH_MM
    n = max(1, math.floor((span - w) / pitch + 1e-9) + 1)
    half = limb / 2.0
    rects = []
    centres = [feed_face - d * (w / 2.0 + i * pitch) for i in range(n)]
    for i, a in enumerate(centres):
        rects.append(_axis_rect(axis, centre, a - w / 2.0, a + w / 2.0, half))
        if i + 1 < n:
            side = start_side if i % 2 == 0 else -start_side
            lo, hi = sorted((a, centres[i + 1]))
            rects.append(_side_rect(axis, centre, lo, hi,
                                    side * max(half - w, -half), side * half))
    cond = n * limb + (n - 1) * pitch
    return rects, n, cond


def _second_layer(axis: str, centre, feed_face: float, d: int, span: float,
                  limb: float, meander: list, n_limbs: int, limb2: float,
                  width_max: float, w: float = STUB_WIDTH_MM) -> tuple:
    """A second serpentine layer above the first, fed from the far end of the
    first through a one-cell vertical connector and running back toward the
    feed face — the block holds ~10 mm of single-layer conductor and the EVB
    needs more (measured: +6.3 % at the package width). Returns ``(limb2,
    rects, via_square, conductor_len)``; ``limb2 <= 0`` is no second layer."""
    if limb2 > width_max + 1e-9:
        msg = f"limb2_mm must be <= the package width {width_max}, got {limb2}"
        raise ValueError(msg)
    if limb2 <= 0:
        return 0.0, [], None, 0.0
    limb2 = min(max(limb2, w), limb)
    free = _free_end_side(n_limbs, 1)
    # Layer 2 is entered at the far limb on the side layer 1 leaves it, so
    # its connector next to that limb must sit on the other side.
    start2 = free if (n_limbs - 2) % 2 else -free
    rects, _n2, len2 = _meander_rects(axis, centre, feed_face, d, span, limb2,
                                      start_side=start2, w=w)
    via = _end_square(axis, centre, meander[2 * (n_limbs - 1)], limb2, free, w=w)
    return limb2, rects, via, len2


def _third_layer(axis: str, centre, feed_face: float, d: int, span: float,
                 limb2: float, meander2: list, n_limbs: int, limb3: float,
                 w: float = STUB_WIDTH_MM) -> tuple:
    """A third layer above the second, fed where layer 2 ends (its limb at
    the feed face), running inward again — two full layers (20.8 mm) still
    resonate at +26 % on the EVB. Returns ``(limb3, rects, via, len)``."""
    if limb3 <= 0 or not meander2:
        return 0.0, [], None, 0.0
    limb3 = min(max(limb3, w), limb2)
    free1 = _free_end_side(n_limbs, 1)
    start2 = free1 if (n_limbs - 2) % 2 else -free1
    # Layer 2 travels back to its feed-face limb and leaves it opposite its
    # first connector; layer 3 enters there and its first connector sits on
    # the other side.
    free2 = -start2 if n_limbs >= 2 else 1
    rects, _n3, len3 = _meander_rects(axis, centre, feed_face, d, span, limb3,
                                      start_side=-free2, w=w)
    via = _end_square(axis, centre, meander2[0], limb3, free2, w=w)
    return limb3, rects, via, len3


def _free_end_side(n: int, start_side: int) -> int:
    """Which side (+1/−1 across the chip) the current leaves the LAST limb
    on: opposite the last connector; +1 for a single centre-fed limb."""
    if n < 2:
        return 1
    last_conn = start_side if (n - 2) % 2 == 0 else -start_side
    return -last_conn


def _end_square(axis: str, centre, limb_rect: list, limb: float, side: int,
                w: float = STUB_WIDTH_MM) -> list:
    """The ``w``-square at ``side`` end of a limb of length ``limb`` — the
    footprint of the vertical connector between the two meander layers."""
    w = float(w)
    half = limb / 2.0
    if axis == "x":
        y = centre[1] + side * half
        return _rect(limb_rect[0], y - (w if side > 0 else 0),
                     limb_rect[2], y + (0 if side > 0 else w))
    x = centre[0] + side * half
    return _rect(x - (w if side > 0 else 0), limb_rect[1],
                 x + (0 if side > 0 else w), limb_rect[3])


def _side_rect(axis: str, centre, a0: float, a1: float, t0: float, t1: float) -> list:
    """A rectangle spanning ``[a0, a1]`` along ``axis`` and ``[t0, t1]``
    (offsets from the centre line) across it."""
    cx, cy = centre
    if axis == "x":
        return _rect(a0, cy + min(t0, t1), a1, cy + max(t0, t1))
    return _rect(cx + min(t0, t1), a0, cx + max(t0, t1), a1)


def _feed_width(e: ChipAntenna, geo: dict, params: dict) -> tuple:
    """``(width_mm, kind, from)`` of the feed on this stack: GCPW at the frozen
    rig rule's width (:mod:`.chip_feed_rule`, SR-3331) when the top layer carries
    ground, else the 50 Ω microstrip; the SR-2363 knob overrides (``from``)."""
    from .chip_feed_rule import rig_rule_gcpw_width
    from .chip_surrogate_coupling import resolve_feed_width
    h, eps = float(geo["h_mm"]), float(geo["eps_r"])
    t_cu = float(geo.get("copper_mm", COPPER_MM))
    z0 = float(e.impedance_ohm or 50.0)
    w, kind = ((rig_rule_gcpw_width(z0, GCPW_GAP_MM, h, t_cu, eps), "gcpw")
               if geo.get("ground_top") else (solve_width_for_z0(z0, h, t_cu, eps), "microstrip"))
    return (*resolve_feed_width(params, round(float(w), 4), e.package_mm.width), kind)


def surrogate_layout(entry: Any, geo: dict, params: dict) -> dict:
    """Every rectangle the rig draws for the chip + feed, in board mm.

    Pure geometry (no solver), shared by the solve and the tests so the thing
    simulated is the thing described. Raises ``ValueError`` when the feed
    pad's axis never reaches a bottom-layer ground plane — then there is no
    place to put a referenced one-port, and the honest answer is "this board
    cannot be reduced to the rig", not a port in free space.
    """
    e = resolve_entry(entry)
    pkg = e.package_mm
    geo = apply_coupling_geometry(geo, params, block_half_w=pkg.width / 2.0)   # SR-2363
    chip = geo["chip"]
    axis = chip["axis"]
    if axis not in ("x", "y"):
        msg = f"chip axis must be 'x' or 'y', got {axis!r}"
        raise ValueError(msg)
    d = 1 if chip.get("feed_dir", 1) >= 0 else -1
    cx, cy = chip["centre"]
    c_along = cx if axis == "x" else cy
    stub_len = float(params["stub_len_mm"])
    if not (0.0 < stub_len <= pkg.length + 1e-9):
        msg = f"stub_len_mm must be in (0, {pkg.length}] (the package length), got {stub_len}"
        raise ValueError(msg)
    half_w = pkg.width / 2.0
    overhang = (LAND_LEN_MM - pkg.length) / 2.0
    feed_face = c_along + d * pkg.length / 2.0
    nc_face = c_along - d * pkg.length / 2.0

    block = _axis_rect(axis, (cx, cy), c_along - pkg.length / 2.0,
                       c_along + pkg.length / 2.0, half_w)
    pad_feed = _axis_rect(axis, (cx, cy), feed_face - d * (PAD_LEN_MM - overhang),
                          feed_face + d * overhang, half_w)
    pad_nc = _axis_rect(axis, (cx, cy), nc_face + d * (PAD_LEN_MM - overhang),
                        nc_face - d * overhang, half_w)
    w, w_from, feed_kind = _feed_width(e, geo, params)
    sw, gap_knob, tan_d_block = surrogate_knobs(params, pkg.width)
    limb = float(params.get("limb_mm", sw) or sw)
    if not (sw - 1e-9 <= limb <= pkg.width + 1e-9):
        msg = (f"limb_mm must be in [{sw}, {pkg.width}] (the strip width to the "
               f"package width), got {limb}")
        raise ValueError(msg)
    meander, n_limbs, cond_len = _meander_rects(axis, (cx, cy), feed_face, d,
                                                 stub_len, limb, w=sw)
    limb2, meander2, via2, len2 = _second_layer(
        axis, (cx, cy), feed_face, d, stub_len, limb, meander, n_limbs,
        float(params.get("limb2_mm", 0.0) or 0.0), pkg.width, w=sw)
    cond_len += len2
    limb3, meander3, via3, len3 = _third_layer(
        axis, (cx, cy), feed_face, d, stub_len, limb2, meander2, n_limbs,
        float(params.get("limb3_mm", 0.0) or 0.0), w=sw)
    cond_len += len3
    plate, via_top, plate_len = plate_geometry(          # SR-2325 top-loading plate
        params, axis=axis, centre=(cx, cy), feed_face=feed_face, d=d, pkg_len=pkg.length,
        half_w=half_w, meander=meander, n_limbs=n_limbs, limb=limb, w=sw,
        end_square=_end_square, free_side=_free_end_side(n_limbs, 1))
    riser = _axis_rect(axis, (cx, cy), feed_face, feed_face, sw / 2.0)

    # The feed: from the pad's outer edge along the axis into the first
    # bottom-layer ground the ray enters, port FEED_IN_PLANE_MM inside it.
    start = feed_face + d * overhang
    edge, port_along = _feed_port_along(geo, axis, d, start, cy if axis == "x" else cx)
    end = port_along + d * 1.0
    load_nh = float(params.get("load_nh", 0.0) or 0.0)
    if load_nh < 0:
        msg = f"load_nh must be >= 0, got {load_nh}"
        raise ValueError(msg)

    gap = resolve_gcpw_gap(gap_knob, pkg.width, w)
    trace_from = start + d * LOAD_GAP_MM if load_nh else start
    trace = _axis_rect(axis, (cx, cy), trace_from, end, w / 2.0)
    # ONE mesh edge wide (zero transverse extent, on the chip's centre line):
    # the engine applies the lumped value per edge, and a box spanning the
    # trace width read as L / (edges across) — measured 3.1 nH → +3.6 Ω
    # instead of +48 over 15 graded x-lines. One edge is one inductor.
    load_box = (_axis_rect(axis, (cx, cy), start, start + d * LOAD_GAP_MM, 0.0)
                if load_nh else None)
    # The slot clears the trace on BOTH sides AND past its end — measured
    # without the end clearance: the top-ground piece beyond the trace end
    # touched it, Z(f0) read 0.06 + j7.7 ohm (a 1 mm shorted stub), and
    # "no resonance anywhere" on three solves in a row.
    channel = _expand(_axis_rect(axis, (cx, cy), start, end, w / 2.0), gap, gap)
    ground_top = _rects_subtract(geo.get("ground_top") or [], channel)
    port_at = ([port_along, cy] if axis == "x" else [cx, port_along])
    return {
        "axis": axis, "feed_dir": d, "centre": [cx, cy],
        "block": block, "pad_feed": pad_feed, "pad_nc": pad_nc,
        "meander": meander, "meander2": meander2, "via2": via2,
        "meander3": meander3, "via3": via3, "riser": riser,
        "top_plate": plate, "via_top": via_top, "top_plate_mm": plate_len,   # SR-2325
        "stub_len_mm": stub_len, "limb_mm": limb, "limb2_mm": limb2, "limb3_mm": limb3,
        "n_limbs": n_limbs, "conductor_len_mm": round(cond_len, 4),
        "stub_width_mm": sw, "strip_width_mm": sw, "gcpw_gap_mm": round(gap, 4),
        "gcpw_gap_from": "knob" if gap_knob is not None else "package rule",
        "tan_d_block": tan_d_block,
        "block_height_mm": float(pkg.height),
        "eps_r_block": float(params.get("eps_r_block") or BLOCK_EPS_R),
        "load_nh": load_nh, "load_box": load_box,
        "trace": trace, "channel": channel, "feed_kind": feed_kind,
        "feed_width_mm": w, "port_at": [round(v, 6) for v in port_at],
        "port_axis": "y" if axis == "x" else "x",
        **coupling_layout(geo, params, w, w_from, gap, feed_kind),             # SR-2363
        "ground_top": ground_top,
        "ground_bottom": [list(r) for r in (geo.get("ground_bottom") or [])],
        "plane_edge_along_mm": edge,
        "feed_unreferenced_mm": round(abs(edge - start), 4),
        "feed_in_plane_mm": round(abs(port_along - edge), 4),
    }


# ---------------------------------------------------------------------------
# the CSX build
# ---------------------------------------------------------------------------

def _seg_minus(seg, hole) -> list:
    """An axis-aligned segment with the part strictly inside ``hole`` removed
    (a wall must never run UNDER the feed trace — that is a short)."""
    x0, y0, x1, y1 = seg
    hx0, hy0, hx1, hy1 = hole
    if abs(x1 - x0) < 1e-9:                       # vertical
        if not (hx0 + 1e-9 < x0 < hx1 - 1e-9):
            return [seg]
        out = []
        if y0 < hy0:
            out.append((x0, y0, x0, min(y1, hy0)))
        if y1 > hy1:
            out.append((x0, max(y0, hy1), x0, y1))
        return [o for o in out if o[3] - o[1] > 1e-9]
    if not (hy0 + 1e-9 < y0 < hy1 - 1e-9):        # horizontal
        return [seg]
    out = []
    if x0 < hx0:
        out.append((x0, y0, min(x1, hx0), y0))
    if x1 > hx1:
        out.append((max(x0, hx1), y0, x1, y0))
    return [o for o in out if o[2] - o[0] > 1e-9]


def _clip_seg(seg, box):
    x0, y0 = max(seg[0], box[0]), max(seg[1], box[1])
    x1, y1 = min(seg[2], box[2]), min(seg[3], box[3])
    if x0 > x1 + 1e-9 or y0 > y1 + 1e-9:
        return None
    if abs(x1 - x0) < 1e-9 and abs(y1 - y0) < 1e-9:
        return None
    return (x0, y0, x1, y1)


def _stitch_walls(top_rects, bottom_rects, channel, axis: str) -> list:
    """Vertical PEC walls (as degenerate rects) for the ground vias the EVB
    draws: along every edge of the UNCARVED top-layer ground that lies within
    a bottom-layer ground, minus wherever the feed channel crosses it, plus
    the GCPW slot fence along the channel's two long edges where top ground
    exists beside the slot. ``axis`` is the chip/trace axis."""
    walls = []
    for t in top_rects:
        for edge in ((t[0], t[1], t[0], t[3]), (t[2], t[1], t[2], t[3]),
                     (t[0], t[1], t[2], t[1]), (t[0], t[3], t[2], t[3])):
            for piece in _seg_minus(edge, channel):
                for b in bottom_rects:
                    c = _clip_seg(piece, b)
                    if c is not None:
                        walls.append(_rect(*c))
    long_edges = ((channel[0], channel[1], channel[0], channel[3]),
                  (channel[2], channel[1], channel[2], channel[3])) if axis == "y" else (
                  (channel[0], channel[1], channel[2], channel[1]),
                  (channel[0], channel[3], channel[2], channel[3]))
    for edge in long_edges:
        for t in top_rects:
            c = _clip_seg(edge, t)
            if c is None:
                continue
            for b in bottom_rects:
                cc = _clip_seg(c, b)
                if cc is not None:
                    walls.append(_rect(*cc))
    uniq: dict = {}
    for w in walls:
        uniq[tuple(w)] = w
    return list(uniq.values())


def _build_chip_rig(fdtd, csx, geo: dict, lay: dict, params: dict, *,
                    res_fine: float, res_bg: float, margin: float,
                    loss_tangent: float | None, dielectric_model: str,
                    f_eval_hz: float, copper_conductivity_s_per_m: float | None,
                    copper_thickness_mm: float) -> dict:
    """Emit the surrogate rig into CSXCAD and mesh it. Returns ``{port, walls,
    cells}``.

    Same discipline as :func:`~.ifa_sim._build_ifa`: every conductor is a
    zero-thickness sheet, every sheet plane is snapped after smoothing (SR-583
    — a sheet off its mesh line is silently dropped), every rectangle edge is
    a forced line, and the sliver guard runs before smoothing (SR-288).
    """
    from .ifa_sim import _substrate_material
    from .ports import add_lumped_port

    mesh = csx.GetGrid()
    mesh.SetDeltaUnit(1e-3)
    h = float(geo["h_mm"])
    bx0, by0, bx1, by1 = geo["board"]
    z_top = h + lay["block_height_mm"]
    n_layers = 1 + bool(lay.get("meander2")) + bool(lay.get("meander3"))
    hp = lay["block_height_mm"]
    z_stub = h + hp * (STUB_DEPTH_FRAC if n_layers == 1 else 1.0 / (n_layers + 1))
    z_stub2 = h + hp * 2.0 / (n_layers + 1)
    z_stub3 = h + hp * 3.0 / (n_layers + 1)

    sub = _substrate_material(
        csx, eps_r=float(geo["eps_r"]), loss_tangent=loss_tangent,
        dielectric_model=dielectric_model, f_eval_hz=f_eval_hz,
        df_band_hz=None, n_poles=8)
    sub.AddBox([bx0, by0, 0.0], [bx1, by1, h], priority=0)
    block = block_material(csx, lay, f_eval_hz)      # lossy when tan_d_block > 0 (SR-2270)
    b = lay["block"]
    block.AddBox([b[0], b[1], h], [b[2], b[3], z_top], priority=2)

    def conductor(name: str):
        if copper_conductivity_s_per_m:
            return csx.AddConductingSheet(
                name, conductivity=float(copper_conductivity_s_per_m),
                thickness=copper_thickness_mm * 1e-3)
        return csx.AddMetal(name)

    def sheet(prop, r, z):
        prop.AddBox([r[0], r[1], z], [r[2], r[3], z], priority=10)

    gnd = conductor("ground")
    for r in lay["ground_top"]:
        sheet(gnd, r, h)
    for r in lay["ground_bottom"]:
        sheet(gnd, r, 0.0)
    walls = (_stitch_walls(geo.get("ground_top") or [], lay["ground_bottom"],
                           lay["channel"], lay["axis"])
             if geo.get("stitch_walls") else [])
    if walls:
        wall = csx.AddMetal("stitch_walls")        # 3-D by policy (SR-1613)
        for r in walls:
            wall.AddBox([r[0], r[1], 0.0], [r[2], r[3], h], priority=10)
    ant = conductor("chip_surrogate")
    sheet(ant, lay["pad_feed"], h)
    sheet(ant, lay["pad_nc"], h)
    sheet(ant, lay["trace"], h)
    for r in lay["meander"]:
        sheet(ant, r, z_stub)
    for r in lay.get("meander2") or []:
        sheet(ant, r, z_stub2)
    if lay.get("via2"):
        v = lay["via2"]
        ant.AddBox([v[0], v[1], z_stub], [v[2], v[3], z_stub2], priority=10)
    for r in lay.get("meander3") or []:
        sheet(ant, r, z_stub3)
    if lay.get("via3"):
        v = lay["via3"]
        ant.AddBox([v[0], v[1], z_stub2], [v[2], v[3], z_stub3], priority=10)
    draw_vertical_conductors(ant, lay, h=h, z_stub=z_stub, z_top=z_top)   # riser, SR-2325 plate

    if lay.get("load_box"):
        # The loading inductance: a lumped L bridging the LOAD_GAP_MM gap in the
        # feed trace at the FEED pad, current along the chip axis, metal caps
        # so it contacts the pad and the trace.
        lb = lay["load_box"]
        # LEtype=1 = SERIES (the default is parallel, where an absent C is the
        # grid's own capacitance).
        load = csx.AddLumpedElement("load_l", ny="xy".index(lay["axis"]), caps=True,
                                    L=lay["load_nh"] * 1e-9, LEtype=1)
        load.AddBox([lb[0], lb[1], h], [lb[2], lb[3], h], priority=12)
    cells = _mesh_chip_rig(mesh, lay, walls, board=geo["board"],
                           z_planes=(h, z_stub, z_stub2, z_stub3, z_top, n_layers),
                           res_fine=res_fine, res_bg=res_bg, margin=margin)
    # after the mesh, ON its lines: the excitation is an exact inside test (SR-3348)
    port = add_lumped_port(
        fdtd, 1, at=tuple(lay["port_at"]), width_mm=lay["feed_width_mm"],
        axis=lay["port_axis"], z_bottom=0.0, z_top=h, R=50.0, excite=True,
        snap_to={ax: mesh.GetLines(ax) for ax in ("x", "y")})
    return {"port": port, "walls": walls, "cells": cells}


def _mesh_chip_rig(mesh, lay: dict, walls: list, *, board, z_planes: tuple,
                   res_fine: float, res_bg: float, margin: float) -> int:
    """In-plane: every rectangle edge forced, sliver-merged, fine over the
    board, graded to the PML, snapped. z: 4 lines through the substrate, an
    odd count through the block so the buried stub's plane is a line, then
    snapped. Returns the cell count."""
    from .mesh import merge_close_lines, snap_lines_to
    from .ports import lumped_port_box
    bx0, by0, bx1, by1 = board
    h, z_stub, z_stub2, z_stub3, z_top, n_layers = z_planes
    keep = {"x": set(), "y": set()}
    for rect in (*lay["ground_top"], *lay["ground_bottom"], *walls,
                 lay["block"], lay["pad_feed"], lay["pad_nc"], lay["trace"],
                 lay["riser"], lay["channel"],
                 *([lay["load_box"]] if lay.get("load_box") else [])):
        keep["x"].update((rect[0], rect[2]))
        keep["y"].update((rect[1], rect[3]))
    # the port's faces on the rectangle edges they meet (SR-3348: 1575AT43's
    # x - w/2 was one ulp off its trace's edge)
    start, stop = lumped_port_box(lay["port_at"], lay["feed_width_mm"],
                                  lay["port_axis"], 0.0, 0.0, snap_to=keep)
    keep["x"].update((start[0], stop[0]))
    keep["y"].update((start[1], stop[1]))
    # The meander's lines may merge onto a neighbouring kept line (a third
    # of a cell); everything else is load-bearing and never moves.
    soft = {"x": set(), "y": set()}
    for rect in (*lay["meander"], *(lay.get("meander2") or []),
                 *(lay.get("meander3") or []),
                 *([lay["via2"]] if lay.get("via2") else []),
                 *([lay["via3"]] if lay.get("via3") else []),
                 *([lay["top_plate"], lay["via_top"]] if lay.get("top_plate") else [])):
        soft["x"].update((rect[0], rect[2]))
        soft["y"].update((rect[1], rect[3]))
    for ax, lo, hi in (("x", bx0, bx1), ("y", by0, by1)):
        kept = sorted(keep[ax] | {lo, hi})
        vals = list(merge_close_lines(sorted(set(kept) | soft[ax]),
                                      res_fine * MESH_MERGE_FRAC, keep=kept))
        mesh.AddLine(ax, vals)
        mesh.SmoothMeshLines(ax, res_fine, 1.3)
        mesh.AddLine(ax, [lo - margin, hi + margin])
        mesh.SmoothMeshLines(ax, res_bg, 1.5)
        snap_lines_to(mesh, ax, vals)
    # Block z-lines at the layer fractions: 1/2 (one layer), thirds (two),
    # quarters (three) — each meander plane IS a line, then snapped.
    frac = 2 if n_layers == 1 else n_layers + 1
    n_block = max(frac + 1, math.ceil((z_top - h) / res_fine) + 1)
    n_block = n_block + (frac - (n_block - 1) % frac) % frac
    mesh.AddLine("z", list(np.linspace(0.0, h, 4)))
    mesh.AddLine("z", list(np.linspace(h, z_top, n_block)))
    mesh.AddLine("z", [-margin, z_top + margin])
    mesh.SmoothMeshLines("z", res_bg, 1.5)
    planes = [0.0, h, z_stub, z_top] + ([z_stub2] if n_layers >= 2 else []) + \
        ([z_stub3] if n_layers >= 3 else [])
    snap_lines_to(mesh, "z", planes)
    return int(np.prod([len(mesh.GetLines(a)) for a in "xyz"]))


# ---------------------------------------------------------------------------
# one solve
# ---------------------------------------------------------------------------

@manages_sim_workdir("kicad_mcp_chip_")
def simulate_chip_antenna(
    entry: Any,
    geometry: dict,
    params: dict,
    *,
    f0_hz: float | None = None,
    band_hz: list | None = None,
    s11_max_db: float | None = None,
    resonance_tol_pct: float = DEFAULT_RESONANCE_TOL_PCT,
    res_fine_mm: float = VERDICT_MESH_RES_FINE_MM,
    res_bg_mm: float = VERDICT_MESH_RES_BG_MM,
    air_margin_mm: float | None = None,
    end_criteria: float = 1e-5,
    nr_timesteps: int = 90_000,
    excitation_multiple: float | None = 4.0,
    n_theta: int = 37,
    n_phi: int = 37,
    farfield: bool = True,
    loss_tangent: float | str | None = "geometry",
    dielectric_model: str = "constant_kappa",
    copper_conductivity_s_per_m: float | None = DEFAULT_COPPER_CONDUCTIVITY_S_PER_M,
    matching: Any = "catalog",
    sim_dir: str | None = None,
    verbose: int = 0,
) -> dict:
    """One FDTD solve of the surrogate on ``geometry`` with ``params``.

    ``matching`` (SR-2251): ``"catalog"`` (default) applies the entry's EVB
    network as ideal lumped elements at the port and grades the MATCHED
    port (``unmatched`` keeps the raw numbers); ``None`` grades the raw port;
    a string like ``"1.0 pF series, 2.7 nH shunt, 3.9 nH series"`` or a list
    of ``{role, kind, value_si}`` (source → antenna) applies that instead.
    ``matching`` in the result says what was applied; ``port_sweep`` keeps
    the swept raw impedance so any network can be re-applied without a solve.

    ``geometry`` is :func:`evb_geometry`'s shape (the EVB, a sweep plane, or a
    user's board reduced by :func:`~.chip_antenna_static.board_geometry_from_pcb`);
    ``params`` is ``{stub_len_mm, eps_r_block}``. The sweep window, mesh and
    loss model are the SR-767 gate's (:func:`~.antenna_gate.recipe_for`), so
    two solves through here are comparable and a solve here is comparable to
    a gate verdict only up to the rig axis SR-2206 is still attributing.

    Returns ``{ok, f_res_hz, detuning_pct, bw_10db_hz, in_band, s11, eta_rad,
    metrics, resonance, candidates, loss_model, engine_health, setup, …}``.
    ``in_band.meets_bar`` grades the catalog return-loss bar across the
    catalog band through :func:`~.antenna_gate.antenna_verdict` — the gate's
    arithmetic, not a second opinion. ``eta_rad`` is at f0; the resonance-point
    twin is ``eta_rad_at_res`` (SR-1183), and ``loss_model`` names what both were
    measured on (SR-593/SR-1345/SR-1613).

    ``loss_tangent="geometry"`` takes the tan δ the geometry declares (the
    EVB assumption, or the user board's stackup); a number overrides it and
    ``0``/``None`` is a deliberate lossless run.
    """
    try:
        from CSXCAD import ContinuousStructure
        from openEMS import openEMS
    except ImportError as exc:                       # pragma: no cover
        return {"ok": False, "error": f"openEMS bindings unavailable: {exc}"}
    from .conductor_model import effective_loss_model, sheet_census
    from .farfield import ANTENNA_BC, _port_resonance
    from .ifa_sim import _ifa_farfield, _ifa_loss_model

    e = resolve_entry(entry)
    band = _primary_band(e, f0_hz)
    f0 = float(f0_hz) if f0_hz else float((band.center_mhz
                                           or 0.5 * (band.f_low_mhz + band.f_high_mhz)) * 1e6)
    band_lo_hi = (list(band_hz) if band_hz
                  else [band.f_low_mhz * 1e6, band.f_high_mhz * 1e6])
    bar_db = (float(s11_max_db) if s11_max_db is not None
              else -float(band.return_loss_db_min or 10.0))
    tan_d = (geometry.get("loss_tangent") if loss_tangent == "geometry"
             else loss_tangent)
    tan_d = float(tan_d) if (tan_d and float(tan_d) > 0) else None
    try:
        geometry = apply_coupling_geometry(geometry, params,
                                           block_half_w=e.package_mm.width / 2.0)   # SR-2363
        lay = surrogate_layout(e, geometry, params)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    margin = float(recipe_for(f0, air_margin_mm=air_margin_mm)["air_margin_mm"])

    fdtd = openEMS(NrTS=nr_timesteps, EndCriteria=end_criteria)
    fdtd.SetGaussExcite(f0, f0 * 0.5)
    fdtd.SetBoundaryCond(list(ANTENNA_BC))
    csx = ContinuousStructure()
    fdtd.SetCSX(csx)
    rig = _build_chip_rig(
        fdtd, csx, geometry, lay, params, res_fine=res_fine_mm, res_bg=res_bg_mm,
        margin=margin, loss_tangent=tan_d, dielectric_model=dielectric_model,
        f_eval_hz=f0, copper_conductivity_s_per_m=copper_conductivity_s_per_m,
        copper_thickness_mm=float(geometry.get("copper_mm", COPPER_MM)))
    port = rig["port"]
    nf2ff = fdtd.CreateNF2FFBox()
    path = sim_dir                    # owned by @manages_sim_workdir (SR-867)
    run = _run_chip_rig(fdtd, path, nr_timesteps=nr_timesteps,
                        end_criteria=end_criteria,
                        excitation_multiple=excitation_multiple, verbose=verbose)
    engine_health = run["engine_health"]

    # The gate's grading over the gate's window (0.55–1.45 × f0).
    f = np.linspace((1.0 - SWEEP_SPAN) * f0, (1.0 + SWEEP_SPAN) * f0, SWEEP_N)
    port.CalcPort(path, f, ref_impedance=50.0)
    z = port.uf_tot / port.if_tot
    sweep = (f, np.real(z), np.imag(z))
    raw_resonance, s11_f0, p_inc = _port_resonance(port, path, f0, span=SWEEP_SPAN,
                                                    n_freq=301)
    graded = _grade_port(e, lay, sweep, raw_resonance, matching=matching, f0=f0,
                         band=band_lo_hi, bar_db=bar_db,
                         resonance_tol_pct=resonance_tol_pct)
    verdict, resonance = graded["verdict"], graded["resonance"]
    far: dict = {}
    if farfield:
        centre = [lay["centre"][0], lay["centre"][1], float(geometry["h_mm"]) / 2.0]
        # Evaluated at the GRADED resonance (the matched port's when a network
        # is applied): eta_rad there is radiated / accepted off the real port
        # at that frequency (port_terms_at), so it is match-independent.
        far = _ifa_farfield(nf2ff, port, path, f0_hz=f0, resonance=resonance,
                            s11=s11_f0, p_inc=p_inc, centre=centre,
                            n_theta=n_theta, n_phi=n_phi, at_resonance=True,
                            verbose=verbose)
    loss_model = effective_loss_model(_ifa_loss_model(
        eps_r=float(geometry["eps_r"]), loss_tangent=tan_d,
        dielectric_model=dielectric_model, f0_hz=f0, band_span=SWEEP_SPAN,
        df_band_hz=None, n_poles=8,
        copper_conductivity_s_per_m=copper_conductivity_s_per_m,
        copper_thickness_mm=float(geometry.get("copper_mm", COPPER_MM))),
        engine_health, sheet_census(csx))
    loss_model["chip_block"] = block_loss_model(lay, f0)
    loss_model["load_inductor"] = {"nh": lay["load_nh"], "lossless": True}
    setup = {"rig_version": RIG_VERSION, "res_fine_mm": res_fine_mm,
             "res_bg_mm": res_bg_mm, "air_margin_mm": round(margin, 3),
             "boundary": list(ANTENNA_BC), "cells": rig["cells"],
             "n_walls": len(rig["walls"]), "nr_timesteps": run["nr_timesteps"],
             "end_criteria": end_criteria, "wall_s": run["wall_s"],
             "feed_kind": lay["feed_kind"], "feed_width_mm": lay["feed_width_mm"]}
    return _solve_result(
        e, geometry, lay, params, f0=f0, band=band_lo_hi, bar_db=bar_db,
        verdict=verdict, resonance=resonance, far=far, engine_health=engine_health,
        sweep=sweep, matching=graded["matching"], unmatched=graded["unmatched"],
        raw_dip_6db=graded["raw_dip_6db"], raw_dip_3db=graded["raw_dip_3db"],
        timestep_budget=run["timestep_budget"], loss_model=loss_model, setup=setup,
        path=path)


def regrade_result(entry: Any, result: dict, *, matching: Any = "catalog") -> dict:
    """Re-grade a solve result from its retained ``port_sweep`` behind
    ``matching`` — no solver, no lock (SR-2251). The raw port's resonance comes
    from ``unmatched`` (a matched result) or the result's own top level (a
    raw one). ``metrics_at_resonance`` was evaluated by the solve at ITS
    graded resonance; when the re-graded one differs it is dropped (with a
    note in ``farfield_at``) rather than reported at the wrong frequency."""
    e = resolve_entry(entry)
    ps = result.get("port_sweep") or {}
    if not ps.get("f_hz"):
        msg = "the result carries no port_sweep to re-grade from"
        raise ValueError(msg)
    f = np.asarray(ps["f_hz"], dtype=float)
    sweep = (f, np.asarray(ps["re_z_ohm"], dtype=float), np.asarray(ps["im_z_ohm"], dtype=float))
    raw = result.get("unmatched") or {k: result.get(k) for k in
                                      ("f_res_hz", "detuning_pct", "f_res_from",
                                       "r_at_res_ohm", "bw_10db_hz")}
    raw = {**raw, "z_at_f0_ohm": raw.get("z_at_f0_ohm")
           or (result.get("resonance") or {}).get("z_at_f0_ohm")}
    f0, band = float(result["f0_hz"]), list(result["band_hz"])
    bar_db = float(result["in_band"]["bar_db"])
    graded = _grade_port(e, result["layout"], sweep, raw, matching=matching, f0=f0,
                         band=band, bar_db=bar_db,
                         resonance_tol_pct=DEFAULT_RESONANCE_TOL_PCT)
    far = {"metrics": result.get("metrics") or {},
           "metrics_at_resonance": result.get("metrics_at_resonance") or {},
           "farfield_at": dict(result.get("farfield_at") or {})}
    old_f = float((result.get("metrics_at_resonance") or {}).get("freq_hz") or 0.0)
    new_f = float(graded["resonance"].get("f_res_hz") or 0.0)
    if old_f and abs(old_f - new_f) > 1e-6 * f0:
        far["metrics_at_resonance"] = {}
        far["farfield_at"]["regrade_note"] = (
            f"eta_rad_at_res was evaluated by the solve at {old_f / 1e6:.1f} MHz; the "
            f"re-graded resonance is {new_f / 1e6:.1f} MHz — dropped, not re-evaluated")
    out = _solve_result(
        e, result.get("geometry") or {}, result["layout"], result["params"], f0=f0,
        band=band, bar_db=bar_db, verdict=graded["verdict"], resonance=graded["resonance"],
        far=far, engine_health=result.get("engine_health") or {},
        timestep_budget=result.get("timestep_budget"), loss_model=result.get("loss_model") or {},
        setup=result.get("setup") or {}, path=result.get("sim_path") or "", sweep=sweep,
        matching=graded["matching"], unmatched=graded["unmatched"],
        raw_dip_6db=graded["raw_dip_6db"], raw_dip_3db=graded["raw_dip_3db"])
    out["regraded"] = {"from": "port_sweep", "matching": matching,
                       "previous_f_res_hz": result.get("f_res_hz")}
    return out


def _block_mode_f_res(s: dict) -> float:
    """The ELEMENT's resonance in a solve result: the raw port's when the
    result is graded behind a network (``unmatched``), else the top level.
    The calibration's knob is the block's permittivity and the block mode is
    what it moves; a network's own dip does not move with it (measured, SR-2251)."""
    un = s.get("unmatched") or {}
    return float(un.get("f_res_hz") or s["f_res_hz"])


def _grade_port(e: ChipAntenna, lay: dict, sweep: tuple, raw_resonance: dict, *,
                matching: Any, f0: float, band: list, bar_db: float,
                resonance_tol_pct: float) -> dict:
    """Grade the raw port and, when ``matching`` resolves to a network, the
    matched one (SR-2251). Returns ``{verdict, resonance, matching, unmatched}``
    — ``verdict``/``resonance`` are the graded (matched when applied) view,
    ``unmatched`` the raw port's summary (``None`` when nothing was applied).
    Pure post-processing on the retained sweep."""
    from .chip_matching import matched_view
    f, re_z, im_z = sweep
    raw_verdict = antenna_verdict(f, re_z, im_z, f0_hz=f0, band_hz=band,
                                  s11_max_db=bar_db, resonance_tol_pct=resonance_tol_pct)
    # The matched port's feature OF THE ELEMENT is the candidate nearest the
    # raw port's resonance; the network has dips of its own (see
    # chip_matching.apply_matching for the measured case).
    track = float(raw_resonance.get("f_res_hz") or 0.0) or None
    raw_dip = s11_dip_width(f, re_z, im_z, near_hz=track or f0)
    raw_dip3 = s11_dip_width(f, re_z, im_z, level_db=-3.0, near_hz=track or f0)
    mv = matched_view(e, matching, f, re_z + 1j * im_z, f0_hz=f0, band_hz=band,
                      bar_db=bar_db, resonance_tol_pct=resonance_tol_pct, span=SWEEP_SPAN,
                      feed_in_plane_mm=lay.get("feed_in_plane_mm"),
                      unreferenced_mm=lay.get("feed_unreferenced_mm"), track_hz=track)
    if not mv["applied"]:
        return {"verdict": raw_verdict, "resonance": raw_resonance,
                "matching": mv["block"], "unmatched": None, "raw_dip_6db": raw_dip,
                "raw_dip_3db": raw_dip3}
    ib = raw_verdict["s11"]["in_band_max_db"]
    unmatched = {
        "f_res_hz": raw_resonance["f_res_hz"], "detuning_pct": raw_resonance["detuning_pct"],
        "f_res_from": raw_resonance["f_res_from"],
        "r_at_res_ohm": raw_resonance["r_at_res_ohm"],
        "bw_10db_hz": raw_resonance["bw_10db_hz"],
        "z_at_f0_ohm": raw_resonance.get("z_at_f0_ohm"),
        "in_band": {"max_db": ib, "bar_db": bar_db,
                    "meets_bar": (ib is not None and ib <= bar_db),
                    "bandwidth_at_bar_hz": raw_verdict["s11"]["bandwidth_at_bar_hz"]},
        "s11": raw_verdict["s11"],
    }
    return {"verdict": mv["verdict"], "resonance": mv["resonance"],
            "matching": mv["block"], "unmatched": unmatched, "raw_dip_6db": raw_dip,
            "raw_dip_3db": raw_dip3}


def _run_chip_rig(fdtd, path, *, nr_timesteps: int, end_criteria: float,
                  excitation_multiple: float | None, verbose: int) -> dict:
    """Budget the run on the measured excitation (SR-1095/SR-1157) and run the
    engine with its log captured. Returns ``{engine_health, timestep_budget,
    nr_timesteps, wall_s}``."""
    from .health import budget_timesteps, measure_excitation_timesteps, run_engine_logged
    timestep_budget = None
    if excitation_multiple:
        probe = measure_excitation_timesteps(fdtd, path)
        timestep_budget = budget_timesteps(
            nr_timesteps, probe["excite_timesteps"], excitation_multiple)
        timestep_budget["excite_seconds"] = probe["excite_seconds"]
        # A ceiling, not a floor: the budget covers the excitation, the cap
        # stops a non-converging run from owning the box (SR-2223 — a lumped
        # element went non-passive and ran 4.8 M steps).
        used = min(int(timestep_budget["used"]), MAX_TIMESTEPS)
        timestep_budget["capped"] = used < timestep_budget["used"]
        timestep_budget["used"] = used
        if used != nr_timesteps:
            fdtd.SetNumberOfTimeSteps(used)
            nr_timesteps = used
    elif nr_timesteps > MAX_TIMESTEPS:
        nr_timesteps = MAX_TIMESTEPS
        fdtd.SetNumberOfTimeSteps(nr_timesteps)
    t0 = time.time()
    engine_health = run_engine_logged(
        fdtd, path, end_criteria=end_criteria, nr_timesteps=nr_timesteps,
        verbose=verbose)
    return {"engine_health": engine_health, "timestep_budget": timestep_budget,
            "nr_timesteps": nr_timesteps, "wall_s": round(time.time() - t0, 1)}


def _solve_result(e: ChipAntenna, geometry: dict, lay: dict, params: dict, *,
                  f0: float, band: list, bar_db: float, verdict: dict,
                  resonance: dict, far: dict, engine_health: dict,
                  timestep_budget, loss_model: dict, setup: dict, path,
                  sweep: tuple, matching: dict | None = None,
                  unmatched: dict | None = None, raw_dip_6db: dict | None = None,
                  raw_dip_3db: dict | None = None) -> dict:
    metrics = far.get("metrics") or {}
    at_res = far.get("metrics_at_resonance") or {}
    in_band_max = verdict["s11"]["in_band_max_db"]
    f, re_z, im_z = sweep
    return {
        "ok": True,
        "entry_id": e.id, "mpn": e.mpn,
        "params": {"limb_mm": lay["limb_mm"], "limb2_mm": lay["limb2_mm"],
                   "limb3_mm": lay["limb3_mm"], "stub_len_mm": float(params["stub_len_mm"]),
                   "load_nh": lay["load_nh"], "eps_r_block": lay["eps_r_block"],
                   # SR-2270: a 2251-v1 layout carries none of these — the defaults ARE
                   # that rig, so a re-grade of an old cached solve reads them back.
                   "tan_d_block": float(lay.get("tan_d_block") or BLOCK_TAN_D),
                   "strip_width_mm": float(lay.get("strip_width_mm") or STUB_WIDTH_MM),
                   "gcpw_gap_mm": (float(lay["gcpw_gap_mm"])
                                   if lay.get("gcpw_gap_mm") is not None else None),
                   **topology_record(lay), **coupling_record(lay)},
        "geometry": {k: geometry.get(k) for k in
                     ("label", "source", "board", "plane_len_mm", "h_mm",
                      "eps_r", "loss_tangent", "chip", "clearance",
                      "stitch_walls", "ground_top", "ground_bottom")},
        "layout": lay,
        "f0_hz": f0, "band_hz": band,
        "f_res_hz": resonance["f_res_hz"],
        "detuning_pct": resonance["detuning_pct"],
        "f_res_from": resonance["f_res_from"],
        "r_at_res_ohm": resonance["r_at_res_ohm"],
        "bw_10db_hz": resonance["bw_10db_hz"],
        **series_q(sweep, resonance),
        "resonance": resonance,
        "s11": verdict["s11"],
        "in_band": {"lo_hz": band[0], "hi_hz": band[1],
                    "max_db": in_band_max, "bar_db": bar_db,
                    "meets_bar": (in_band_max is not None and in_band_max <= bar_db),
                    "bandwidth_at_bar_hz": verdict["s11"]["bandwidth_at_bar_hz"]},
        "verdict_reasons": verdict["reasons"],
        "candidates": verdict["candidates"],
        # SR-2251: what network (if any) the numbers above are graded behind,
        # the raw port's numbers, and the raw sweep itself so any network can
        # be re-applied WITHOUT a solve (SR-836's lesson, a 20-min solve is too
        # expensive to repeat because the post-processing changed).
        "matching": matching or {"applied": False, "reason": "not evaluated"},
        "unmatched": unmatched,
        # SR-2270: the RAW port's dip width at DIP_LEVEL_DB around the element's
        # resonance — the Q observable the ladder ranks on, match-independent.
        "raw_dip_6db": raw_dip_6db,
        "raw_dip_3db": raw_dip_3db,
        "port_sweep": {"f_hz": [float(v) for v in f],
                       "re_z_ohm": [round(float(v), 3) for v in re_z],
                       "im_z_ohm": [round(float(v), 3) for v in im_z]},
        "eta_rad": metrics.get("radiation_efficiency"),
        "eta_rad_at_res": at_res.get("radiation_efficiency"),
        "metrics": metrics,
        "metrics_at_resonance": at_res or None,
        "farfield_at": far.get("farfield_at"),
        "engine_health": engine_health,
        "dropped_primitives": engine_health.get("dropped_primitives"),
        "timestep_budget": timestep_budget,
        "loss_model": loss_model,
        "setup": setup,
        "sim_path": str(Path(path)),
    }


# ---------------------------------------------------------------------------
# calibration
# ---------------------------------------------------------------------------

def _rig_signature(solve: dict | None = None, **knobs) -> dict:
    from .chip_matching import network_summary
    su = (solve or {}).get("setup") or {}
    return {"rig_version": RIG_VERSION,
            "matching": network_summary((solve or {}).get("matching")),
            "res_fine_mm": su.get("res_fine_mm", knobs.get("res_fine_mm")),
            "res_bg_mm": su.get("res_bg_mm", knobs.get("res_bg_mm")),
            "boundary": su.get("boundary"),
            "end_criteria": su.get("end_criteria"),
            "loss_model": {k: (solve or {}).get("loss_model", {}).get(k) for k in
                           ("loss_tangent", "dielectric_model",
                            "copper_conductivity_s_per_m", "pec_conductor")}}


def _summ(s: dict) -> dict:
    return {k: s.get(k) for k in
            ("params", "f_res_hz", "detuning_pct", "f_res_from", "r_at_res_ohm",
             "bw_10db_hz", "q_series", "bw_potential_10db_hz", "eta_rad",
             "eta_rad_at_res", "in_band", "setup", "matching", "unmatched",
             "raw_dip_6db", "raw_dip_3db", "port_sweep", "farfield_at", "regraded")}


def calibrate_chip_surrogate(
    entry: Any,
    *,
    f_tol_pct: float = DEFAULT_RESONANCE_TOL_PCT,
    max_solves: int = 8,
    eps_r_start: float = 60.0,
    eps_r_range: tuple = (7.0, 120.0),
    seed: list | None = None,
    stub_len_mm: float | None = None,
    geometry: dict | None = None,
    simulate: Callable | None = None,
    record: bool = False,
    record_path: Path | str | None = None,
    knobs: dict | None = None,
    **solve_kw,
) -> dict:
    """Fit the surrogate's meander on the vendor EVB.

    ``knobs`` (SR-2270) are the Q knobs held fixed through the fit —
    ``{tan_d_block, strip_width_mm, gcpw_gap_mm}``, any subset; absent ones
    are the SR-2223 rig's — and every solve's ``params`` carries them, so the
    record says what surrogate the permittivity was fitted on.

    Target 1: the ELEMENT's ``f_res`` (the raw port's block mode — ``unmatched``
    when a network is applied) at the catalog band centre within ``f_tol_pct``.
    Target 2: the catalog return-loss bar across the catalog band, read on the
    port behind the vendor matching network (``matching``, default
    ``"catalog"``) — the vendor's published numbers are measured through it.
    Why target 1 is the raw port: the network has dips of its own that the
    permittivity knob cannot move (measured SR-2251: the tee on the EVB read
    1634 MHz for εr 33.8, 11.3 and 7.0 alike while the block mode went
    2428 MHz → out of the window), so a secant on the matched feature chases
    the network. ``residual_matched_pct`` reports where the matched port's
    tracked feature landed. The knob
    is the block's permittivity ``eps_r_block`` with two full meander layers
    — MEASURED on the EVB: a full single layer (10.4 mm of conductor) has no
    series resonance in the window (+6.3 % on a shallow dip); two full layers
    (20.8 mm) resonate properly (R 42 Ω) at +26 %; a third full layer goes
    UP (+32 %), so conductor length is exhausted and the stacked layers'
    coupling through the ceramic — an LTCC chip's actual tuning element — is
    what is left. Secant on ``f_res(eps_r)`` inside ``eps_r_range``.
    The search starts at the package width (the lowest resonance the block
    can hold, so one solve says whether the target is reachable at all),
    then secant on ``f_res(limb2)``. ``seed`` is a list of ``(limb2_mm,
    err_pct)`` points already measured on this rig, so a known single-layer
    point is not re-solved. ``stub_len_mm`` is held at the package length
    unless given. Every solve is kept in ``history``.

    The result says what was reached, not what was wanted: ``meets.f_res``,
    ``meets.return_loss`` and ``residual_pct`` are read off the best solve.
    A calibration that misses a target is still recorded (``record=True``)
    with ``meets`` false — a missing record and a failed fit are different
    facts, and the solve stage refuses on the first and warns on the second.
    """
    e = resolve_entry(entry)
    sim = simulate or simulate_chip_antenna
    geo = geometry or evb_geometry(e)
    band = _primary_band(e, None)
    f0 = float((band.center_mhz or 0.5 * (band.f_low_mhz + band.f_high_mhz)) * 1e6)
    pkg_len = float(e.package_mm.length)
    history: list[dict] = []

    limb_max = float(e.package_mm.width)
    fixed = {k: v for k, v in (knobs or {}).items() if k in SURROGATE_KNOBS}
    unknown = sorted(set(knobs or {}) - set(SURROGATE_KNOBS))
    if unknown:
        msg = f"unknown surrogate knob(s) {unknown}; the knobs are {SURROGATE_KNOBS}"
        raise ValueError(msg)

    def run(stub_len: float, eps_r: float) -> dict | None:
        p = {**layer_limbs(fixed.get("layers"), limb_max),               # SR-2325
             "eps_r_block": round(eps_r, 3), "stub_len_mm": round(stub_len, 4), **fixed}
        s = sim(e, geo, p, **solve_kw)
        if isinstance(s, dict):
            s.setdefault("params", p)
        row = {"params": p, "ok": bool(s.get("ok")), "error": s.get("error")}
        if s.get("ok"):
            row.update(_summ(s))
            row["engine_health"] = (s.get("engine_health") or {}).get("verdict")
        history.append(row)
        return s if s.get("ok") else None

    best, stop_reason = _calibration_loop(
        run, history, f0=f0, f_tol_pct=f_tol_pct, max_solves=max_solves,
        stub=float(stub_len_mm if stub_len_mm is not None else pkg_len),
        x0=float(eps_r_start), x_range=tuple(eps_r_range), seed=seed)
    if best is None:
        return {"ok": False, "entry_id": e.id, "mpn": e.mpn, "f0_hz": f0,
                "error": f"no solve succeeded ({stop_reason})", "history": history}
    residual = 100.0 * (_block_mode_f_res(best) - f0) / f0
    residual_matched = 100.0 * (float(best["f_res_hz"]) - f0) / f0
    meets = {"f_res": abs(residual) <= f_tol_pct,
             "return_loss": bool(best["in_band"]["meets_bar"])}
    out = {
        "ok": True,
        "entry_id": e.id, "mpn": e.mpn, "f0_hz": f0,
        "band_hz": best["band_hz"],
        "params": dict(best["params"]),
        "measured": _summ(best),
        "residual_pct": round(residual, 3),
        "residual_matched_pct": round(residual_matched, 3),
        "f_tol_pct": f_tol_pct,
        "meets": meets,
        "converged": meets["f_res"],
        "stop_reason": stop_reason,
        "n_solves": len(history),
        "history": history,
        "geometry": {k: geo.get(k) for k in ("label", "board", "plane_len_mm",
                                              "h_mm", "eps_r", "loss_tangent",
                                              "chip", "clearance")},
        "assumptions": list(geo.get("assumptions", [])),
        "rig": _rig_signature(best),
        "matching": best.get("matching"),
        "loss_model": best.get("loss_model"),
        "calibrated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    if record:
        out["record_path"] = str(record_calibration(e, out, path=record_path))
    return out


def _calibration_loop(run: Callable, history: list, *, f0: float, f_tol_pct: float,
                      max_solves: int, stub: float, x0: float, x_range: tuple,
                      seed: list | None = None, x_min_nonzero: float = 0.0) -> tuple:
    """Secant on ``f_res(x)`` (monotone decreasing) inside ``x_range``;
    the first step is proportional, ``seed`` points count as measured.
    Values between 0 and ``x_min_nonzero`` snap to one of them (a limb is a
    cell or absent). Returns ``(best solve or None, stop_reason)`` — pinned
    at a bound with the resonance still off means the target is outside what
    the block can hold, and says so."""
    lo, hi = x_range

    def snap(v: float) -> float:
        v = min(hi, max(lo, v))
        if 0.0 < v < x_min_nonzero:
            v = x_min_nonzero if v >= x_min_nonzero / 2.0 else 0.0
        return v

    x = snap(x0)

    def err_pct(s: dict) -> float:
        return 100.0 * (_block_mode_f_res(s) - f0) / f0

    best: dict | None = None
    pts: list[tuple[float, float]] = [(float(a), float(b)) for a, b in (seed or [])]
    stop_reason = "max_solves"
    while len(history) < max_solves:
        s = run(stub, x)
        if s is None:
            stop_reason = f"solve failed: {history[-1].get('error')}"
            break
        err = err_pct(s)
        if best is None or abs(err) < abs(err_pct(best)):
            best = s
        if abs(err) <= f_tol_pct:
            stop_reason = "converged"
            break
        pts.append((x, err))
        if len(pts) >= 2 and pts[-1][1] != pts[-2][1]:
            (x1, e1), (x2, e2) = pts[-2], pts[-1]
            nxt = x2 - e2 * (x2 - x1) / (e2 - e1)
        else:
            nxt = x * (1.0 + err / 50.0) if x > 0 else x_min_nonzero   # err > 0 ⇒ more
        nxt = snap(nxt)
        if abs(nxt - x) < 1e-4:
            stop_reason = (f"knob pinned at the {'upper' if err > 0 else 'lower'}"
                           f" bound ({nxt:g}) with the resonance still "
                           f"{'high' if err > 0 else 'low'} ({err:+.1f} %)")
            break
        x = nxt
    return best, stop_reason


def record_calibration(entry: Any, calibration: dict, *,
                       path: Path | str | None = None) -> Path:
    """Write one part's calibration into the sidecar, keyed by catalog id,
    with its provenance (catalog verification date, datasheet, assumptions,
    rig signature)."""
    e = resolve_entry(entry)
    p = Path(path) if path else CALIBRATION_PATH
    doc: dict = {"schema_version": CALIBRATION_SCHEMA,
                 "provenance": ("Surrogate parameters fitted on the vendor EVB "
                                "geometry by kicad_mcp.openems.chip_antenna."
                                "calibrate_chip_surrogate; every entry "
                                "records the rig, the assumptions, the matching network "
                                "the port was graded behind and what the "
                                "fit reached. Not datasheet numbers."),
                 "entries": {}}
    if p.exists():
        try:
            old = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(old, dict) and isinstance(old.get("entries"), dict):
                doc = old
        except (OSError, ValueError):
            pass
    doc["entries"][e.id] = {
        "mpn": e.mpn,
        "catalog_verified_on": e.verified_on,
        "datasheet": e.datasheet.url,
        "params": calibration["params"],
        "measured": calibration["measured"],
        "residual_pct": calibration["residual_pct"],
        "residual_matched_pct": calibration.get("residual_matched_pct"),
        "f_tol_pct": calibration["f_tol_pct"],
        "meets": calibration["meets"],
        "stop_reason": calibration.get("stop_reason"),
        "n_solves": calibration.get("n_solves"),
        "geometry": calibration.get("geometry"),
        "assumptions": calibration.get("assumptions"),
        "rig": calibration.get("rig"),
        "matching": calibration.get("matching"),
        "loss_model": calibration.get("loss_model"),
        "calibrated_at": calibration.get("calibrated_at"),
    }
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc, indent=1, default=str) + "\n", encoding="utf-8")
    return p


def load_calibration(entry: Any, *, path: Path | str | None = None) -> dict | None:
    """The recorded calibration for a part, or ``None``. A record from another
    ``RIG_VERSION`` is returned with ``stale`` set — the parameters were fitted
    on a rig that no longer exists."""
    e = resolve_entry(entry)
    p = Path(path) if path else CALIBRATION_PATH
    if not p.exists():
        return None
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    rec = (doc.get("entries") or {}).get(e.id)
    if not rec:
        return None
    rec = dict(rec)
    ver = (rec.get("rig") or {}).get("rig_version")
    rec["stale"] = (f"calibrated on rig {ver!r}, current rig is {RIG_VERSION!r}"
                    if ver != RIG_VERSION else None)
    return rec


# ---------------------------------------------------------------------------
# the B3 sweep
# ---------------------------------------------------------------------------

def ground_plane_sweep(entry: Any, params: dict, plane_lengths_mm,
                       *, simulate: Callable | None = None, **solve_kw) -> dict:
    """The surrogate on the EVB's 20 mm-wide plane at each length in
    ``plane_lengths_mm`` — the single most actionable curve (SR-584 B3). The EVB
    point (39.5 mm for the 2450AT18) is the known answer. Returns
    ``{rows: [{plane_len_mm, f_res_hz, detuning_pct, bw_10db_hz, eta_rad,
    in_band, …}], params}``; a failed solve is a row with ``ok=False``."""
    e = resolve_entry(entry)
    sim = simulate or simulate_chip_antenna
    rows = []
    for L in plane_lengths_mm:
        geo = evb_geometry(e, plane_len_mm=float(L))
        s = sim(e, geo, params, **solve_kw)
        row = {"plane_len_mm": float(L), "ok": bool(s.get("ok")),
               "error": s.get("error")}
        if s.get("ok"):
            row.update(_summ(s))
            row["engine_health"] = (s.get("engine_health") or {}).get("verdict")
            row["cells"] = (s.get("setup") or {}).get("cells")
            row["wall_s"] = (s.get("setup") or {}).get("wall_s")
        rows.append(row)
    return {"ok": all(r["ok"] for r in rows), "entry_id": e.id, "mpn": e.mpn,
            "params": dict(params), "rows": rows}
