"""IFA geometry: the tuning constants, reachable taps, meander arm length and its effective /
hidden length, the analytic dimensions, the layout, and the board emitter.

Split out of :mod:`ifa` (SR-1834); re-exported there.
"""
from __future__ import annotations

import datetime as _dt
import hashlib as _hashlib
import json as _json
import math
import shutil as _shutil
from pathlib import Path

from silkrein.core import sexpr
from silkrein.core.kicad_files import read_project

from .farfield import lambda0_mm
from .ifa_depth import check_layout_depth

#: Directivity band a quarter-wave IFA on a board-sized counterpoise occupies.
#: **Deliberately looser than the patch's**, and the reason is not sloppiness:
#: a patch over a ground plane has a cavity-model answer, an IFA on a *finite*
#: counterpoise does not. The bounds are the two things physics does fix — it
#: must beat isotropic (it is a resonant structure with a null along the arm),
#: and it cannot reach the 5.15 dBi of a quarter-wave monopole over an
#: *infinite* plane, which is the limit this geometry approaches from below.
#: Half a dB of headroom is allowed over that limit for a large counterpoise.
#: The load-bearing controls for slice B are the match, the arm bracket and the
#: quarter-wave scaling law, not this band.
IFA_DIRECTIVITY_DBI_RANGE = (0.0, 5.65)

#: UUIDv5 seed for the emitted board — same tuned result → byte-identical file,
#: which is what makes an emitted antenna diffable against the one that was
#: simulated.
_IFA_NS = __import__("uuid").UUID("7c000000-0000-0000-0000-0000000001fa")

#: Radiation efficiency floor on a lossless substrate. Lower than the patch's
#: 0.70 because an IFA's counterpoise is an *active* part of the radiator and
#: currents run to the board edges, where the PML is closer than it is for a
#: patch. Still far above what a broken rig produces.
IFA_ETA_RAD_FLOOR = 0.70

#: Radiation efficiency floor when the solve DECLARED loss — a ``loss_tangent``
#: on the substrate and/or a finite copper σ (SR-2365). The lossless floor above
#: was set for PEC on a lossless block, where the answer is ~0.99; on FR4
#: tan δ 0.02 an honest IFA lands lower: SR-593 measured 13–17 points off the
#: same 868 MHz fold (0.999 → 0.870 / 0.829), and the recorded eval runs
#: (``evals/examples/antenna_ifa_*``, all tan δ 0.02 + σ 5.8e7) read 0.56–0.92
#: — two of them (0.565, 0.584) FAILED the lossless floor, though both were
#: also detuned / unmatched, so laminate loss is not their whole shortfall.
#: What this still catches is the rig breaking: a far field integrated on
#: flipped normals or over a dropped radiator reads near zero or negative
#: (SR-583), far below any laminate the tool can be told about.
#:
#: MEASURED (SR-2412, ``design/openems_2412_lossy_floor_2026-11-08.md``): six
#: recorded IFAs replayed at tan δ 0.01 / 0.02 / 0.03 (σ 5.8e7, 820 MHz –
#: 5.5 GHz). Every matched design read >= 0.808 (worst: the 5.5 GHz board at
#: tan δ 0.03) — 0.41 above this floor; the SR-583 rig break (NF2FF centre in mm)
#: read −0.08 — 0.48 below it. ABOVE the floor sit the physical-but-poor
#: solves, which it is not meant to fail: electrically small / mis-tapped
#: folds 0.49–0.71, a near-shorted feed 0.50, a detuned arm 0.86 (η_rad is
#: P_rad / P_accepted, so a mismatch does not lower it — all of these fail
#: ``matched_at_f0``, the check for them), and a 5× FR-4 laminate (tan δ 0.10)
#: 0.62–0.71, which is a lossy board, not a broken rig.
IFA_ETA_RAD_FLOOR_LOSSY = 0.40

#: Minimum copper-to-copper gap between the feed tap and the shorting strip.
#: Below this they are one conductor and the antenna is a shorted stub. 0.2 mm
#: is also a routine fab minimum, so a design that needs less is not buildable.
_MIN_TAP_GAP_MM = 0.2

#: KiCad's board-setup ``min_copper_edge_clearance`` default — what DRC grades a
#: board against when its ``.kicad_pro`` states no value (the emitted IFA board
#: declares none). The counterpoise is inset by this much on its three outer
#: sides (SR-3396) unless the caller passes the project's own figure.
IFA_EDGE_CLEARANCE_MM = 0.5

#: The counterpoise zone's settings, as a current KiCad writes them for a solid
#: pour (the SR-3330 set ``distributed_elements`` emits too).
_GND_ZONE_SETTINGS = (
    "\t\t(connect_pads (clearance 0.5))",
    "\t\t(min_thickness 0.25)",
    "\t\t(filled_areas_thickness no)",
    "\t\t(fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5))",
)

#: Minimum limb-to-limb copper gap in a meandered arm (issue SR-744). A meander's
#: limbs are parallel conductors a fraction of a millimetre apart — the tightest
#: geometry this generator can emit, and the one that decides whether a board
#: house will build it. TI's SWRA117D meander runs 0.30 mm, so that is the
#: floor: below it, refuse rather than emit copper nobody can fabricate.
#: It is also where the SR-583 sliver class lives (parallel edges → colliding
#: forced mesh lines), which is the other reason not to let it shrink.
_MIN_MEANDER_GAP_MM = 0.3

#: Bounds the 2-D search (issue SR-837) may walk the feed tap between, as a
#: fraction of the arm. The low end is where the tap collides with the short —
#: :data:`_MIN_TAP_GAP_MM` is the hard geometric refusal, and 0.05 keeps the
#: search off it rather than discovering it as a ``ValueError``. The high end
#: is the open end of the arm: the tapped-resonator picture puts the current
#: null there, so the last stretch buys almost no ``R`` for a lot of tap, and a
#: tap at the very tip is a different antenna (an end-fed monopole) rather than
#: an IFA.
_TAP_FRAC_BOUNDS = (0.05, 0.85)

#: Largest single tap move, as a fraction of the arm, the 2-D search may take.
#: **Measured, not chosen for taste** (SR-837): the ``sin²`` tapped-resonator law
#: extrapolated ``R(0.85) = 21.99 Ω`` from a point at ``feed_frac = 0.25``, and
#: the solve at 0.85 measured **0.644 Ω** — 34× low, and falling where the law
#: says rising, because a tap at 80 % of the arm restructures the resonant mode
#: instead of sampling it. The law is a good *local* step and a bad
#: extrapolation, so the search takes it in bounded hops and re-measures.
_MAX_TAP_STEP_FRAC = 0.15

#: Fraction of a meandered arm's **transverse** copper that counts toward the
#: resonant length — the meander correction's one fitted number (issue SR-836).
#: See :func:`meander_effective_arm_mm` for what it means.
#:
#: **FITTED, NOT CHOSEN**: least squares over a 10-solve controlled sweep
#: (``design/data/openems_836_meander_sweep.json``) that moved arm length, fold
#: depth and limb count **one at a time**. Over the 7 points with
#: ``n_limbs >= 8`` it predicts the measured resonance to **1.5 % rms, 2.6 %
#: worst**, against **9-20 %** for the unfolded quarter-wave law.
#:
#: ⚠ **It has an envelope, and outside it the UNFOLDED law is the better
#: model.** A fold only hides copper when its limbs are close enough to
#: couple. The one loose fold measured (``n_limbs=4``, amplitude 8 mm, limb gap
#: 16.4 mm) came in at ``eta = 1.06`` — i.e. the limbs counted in full — and
#: this constant over-corrects it by 14.6 % where the unfolded law is within
#: 1.4 %. Validated for ``n_limbs >= 8``, amplitude <= 6 mm, limb gap
#: <= 11.7 mm, compression 0.52-0.84. The step's measured-exponent secant and
#: its bracket are what make being outside that envelope cost iterations
#: rather than convergence.
_MEANDER_LIMB_ETA = 0.448

#: Widest the measured local exponent ``m`` in ``f ∝ T^-m`` may be stretched to
#: before the step stops believing its own secant. The law says ``m = 1``; two
#: FDTD points carry enough spread that a measured 0.9 or 1.2 is noise rather
#: than news, but a measured 0.02 means the arm is not moving the resonance at
#: all and the step must not divide by it. Bounds the damage, does not hide it.
_ARM_EXPONENT_BOUNDS = (0.25, 4.0)

#: Largest single arm move, as a fraction of the current arm. **MEASURED, and
#: the reason is SR-836's own acceptance run**: on a coarse fold whose resonance
#: *rose* with length, the uncapped step went 74.3 -> 163.0 -> 634.4 mm in two
#: iterations — the exact runaway SR-744 reported, reproduced by the corrector
#: meant to prevent it. No law this tuner rides on is trustworthy over a 2x
#: extrapolation, so no single step may take one.
_MAX_ARM_STEP_FRAC = 0.5

#: Below this fitted exponent the arm has stopped being a usable knob. ``m`` is
#: the measured power in ``f ∝ T^-m``; a **negative** ``m`` means the resonance
#: moved the WRONG WAY when the arm grew, and clamping that into
#: :data:`_ARM_EXPONENT_BOUNDS` would silently convert "this axis is not
#: working" into "take a huge step". Diagnose instead of extrapolate.
_MIN_USABLE_EXPONENT = 0.05

#: How far the measured ``f_res`` may sit from the arm step's prediction before
#: the loop stops trusting the law it is stepping on. Same instrument as
#: :data:`_TAP_LAW_BREAK_RATIO` and the same reason (SR-837): a 20-minute solve is
#: too expensive to spend walking the wrong way. Tighter than the tap's 3x
#: because frequency is a far better-behaved observable than ``R``.
_ARM_LAW_BREAK_RATIO = 1.5

#: How far the measured ``R`` may sit from the tap law's prediction before the
#: search stops trusting the law it is stepping on. Generous (a factor of 3),
#: because one FDTD point carries real numerical spread and the aim is to catch
#: the law *breaking*, not to police it — the 34× miss above is what this is
#: for. Same principle as ``scaling_law``: validate the physics you exploit.
_TAP_LAW_BREAK_RATIO = 3.0


def _reachable_taps(n_limbs: int, amplitude_mm: float, pitch: float,
                    trace_width_mm: float) -> list[tuple]:
    """Where a feed coming up from the ground edge can actually LAND (SR-991).

    The tap is a vertical strip rising to the arm's baseline, so it can only
    meet copper the fold puts *on* that baseline: the leading half-pitch, the
    descending runs, and every limb — each limb spans the baseline by
    construction, so its foot is always reachable. The upper runs are **not**
    reachable: a tap raised to them would cross the lower runs and short the
    fold into a loop, which is a different circuit.

    Each entry is ``(dx_lo, dx_hi, arc_lo, arc_hi)`` — an x-interval measured
    from the arm's start, and the **arc length along the conductor** that
    interval spans. Arc length is the electrically meaningful coordinate: it is
    what ``feed_frac`` means and what ``_tap_step``'s ``sin²(βℓ)`` reads.
    """
    reach: list[tuple] = []
    arc = 0.0
    x_c = 0.0
    level_up = False
    reach.append((0.0, pitch / 2.0, 0.0, pitch / 2.0))   # leading half-pitch
    arc += pitch / 2.0
    x_c += pitch / 2.0
    # ⚠ A limb is a **point** tap (``arc_lo == arc_hi``), so it must be stored
    # at the limb's CENTRE, not at its edges. Storing the edge pair made the
    # snap land the tap centre on ``x_c - w/2``: it still overlapped the limb,
    # so connectivity passed, but only by half a trace width — and it left the
    # tap's edge **0.3 mm** from the limb's, which is above
    # ``merge_close_lines``' tolerance and below the fine pitch. MEASURED: that
    # one sliver graded the x axis from 192 to **1074 lines**, a 6.5 M-cell
    # mesh and a 4x slower solve. Same SR-288 class, reached by a new road.
    for i in range(n_limbs):
        if not level_up:                     # limb climbs: its FOOT is at arc
            reach.append((x_c, x_c, arc, arc))
            arc += amplitude_mm
            level_up = True
        else:                                # limb descends: foot at the END
            arc += amplitude_mm
            reach.append((x_c, x_c, arc, arc))
            level_up = False
        run = pitch if i < n_limbs - 1 else pitch / 2.0
        if not level_up:                     # this run lies on the baseline
            reach.append((x_c, x_c + run, arc, arc + run))
        arc += run
        x_c += run
    return reach


def meander_arm_mm(
    arm_mm: float,
    trace_width_mm: float,
    *,
    n_limbs: int,
    amplitude_mm: float,
) -> dict:
    """Fold an arm of unfolded length ``arm_mm`` into a serpentine.

    A straight quarter-wave arm at 868 MHz is ~81 mm before the height is
    subtracted, and no sub-GHz tag or key fob has 81 mm of board edge. A
    meander keeps the electrical length and spends board *height* to buy back
    linear *span*. Pure geometry, no solver.

    The centreline is a square wave: a horizontal run, then ``n_limbs``
    alternating vertical excursions of ``amplitude_mm`` separated by horizontal
    runs of ``pitch``, with half-pitch runs at each end so the arm starts and
    ends on the baseline. Conserving the unfolded length gives

    ``span = arm_mm − n_limbs × amplitude_mm``     and    ``pitch = span / n_limbs``

    so ``compression = span / arm_mm`` is what the fold actually bought.
    ``n_limbs`` is forced even, so the arm ends on the baseline it started on
    (an odd count leaves the tip a full amplitude off-axis, which is a
    different antenna, not a shorter one).

    ⚠ **The electrical length is conserved only in the unfolded sense.** The
    fold's transverse limbs are anti-parallel conductors whose contributions
    partly cancel, so ``f_res`` does not scale as ``1/(arm + H)``. What it does
    scale on is :func:`meander_effective_arm_mm`, and :func:`tune_ifa` steps on
    that (issue SR-836).

    ⚠⚠ **SR-744's four-point table used to live here as evidence that the
    quarter-wave law fails on a fold. It has been removed, because the
    measurement was of a different fault.** Two of those four iterates had **no
    electrical connection between the feed tap and the arm** (SR-991): the tap
    rises only to the arm's baseline, a fold puts most of its copper above
    that, and nothing checked that they met. The two disconnected points are
    exactly the two that gave the study its headline — *"the arm grew 2.6x and
    the resonance moved 4 %"* — which is what a port coupled to a floating
    radiator through its own stray capacitance looks like. The tap now snaps to
    reachable copper and ``feed_and_short_touch_the_radiator`` grades it, so
    that class of result cannot be recorded silently again. See
    ``design/openems_836_meander_correction_2026-08-15.md``.

    Returns ``{n_limbs, amplitude_mm, span_mm, pitch_mm, gap_mm, unfolded_mm,
    compression, rects_from, snap_tap}``, where ``rects_from(x0, y0, w)``
    builds the copper rectangles at a board position and ``snap_tap(arc)``
    finds the nearest tap position the feed can physically reach.

    Raises ``ValueError`` when the fold is not buildable: a limb-to-limb gap
    below :data:`_MIN_MEANDER_GAP_MM`, or an amplitude that eats the whole arm.
    """
    if arm_mm <= 0 or trace_width_mm <= 0:
        msg = "need arm_mm > 0, trace_width_mm > 0"
        raise ValueError(msg)
    if n_limbs < 2:
        msg = f"n_limbs must be >= 2, got {n_limbs}"
        raise ValueError(msg)
    if n_limbs % 2:
        msg = (f"n_limbs must be even so the arm ends on the baseline it "
               f"started on, got {n_limbs}")
        raise ValueError(msg)
    if amplitude_mm <= 0:
        msg = f"amplitude_mm must be > 0, got {amplitude_mm}"
        raise ValueError(msg)

    span = arm_mm - n_limbs * amplitude_mm
    if span <= 0:
        msg = (f"n_limbs={n_limbs} x amplitude_mm={amplitude_mm:g} consumes "
               f"the whole {arm_mm:g} mm arm (span would be {span:.3f} mm) — "
               f"fewer limbs or a shorter amplitude")
        raise ValueError(msg)
    pitch = span / n_limbs
    gap = pitch - trace_width_mm
    if gap < _MIN_MEANDER_GAP_MM:
        msg = (f"limb-to-limb gap would be {gap:.3f} mm (need >= "
               f"{_MIN_MEANDER_GAP_MM} mm): n_limbs={n_limbs} over a "
               f"{span:.2f} mm span at trace_width_mm={trace_width_mm:g}. "
               f"Use fewer limbs, a wider span, or a narrower trace")
        raise ValueError(msg)

    def rects_from(x0: float, y0: float, w: float) -> list[tuple]:
        """Axis-aligned copper rectangles for the folded arm.

        Corners overlap by design — two rectangles meeting at a right angle
        share a ``w x w`` square, which is one conductor, not a short. Every
        coordinate is rounded here, once, for the reason ``_ifa_layout``
        documents: a shared edge rounded on one side only put two forced mesh
        lines 19 nm apart and collapsed the CFL timestep by five orders.
        """
        def r(v: float) -> float:
            return round(float(v), 6)

        out: list[tuple] = []
        x = x0
        up = True
        # leading half-pitch on the baseline
        out.append((r(x - w / 2.0), r(y0 - w / 2.0),
                    r(x + pitch / 2.0 + w / 2.0), r(y0 + w / 2.0)))
        x += pitch / 2.0
        for i in range(n_limbs):
            # The limb rectangle is the same whether we are climbing to the
            # top level or coming back down; `up` only picks which level the
            # following horizontal run sits on.
            out.append((r(x - w / 2.0), r(y0 - w / 2.0),
                        r(x + w / 2.0), r(y0 + amplitude_mm + w / 2.0)))
            # horizontal run at the level we are now on
            y_run = y0 + amplitude_mm if up else y0
            run = pitch if i < n_limbs - 1 else pitch / 2.0
            out.append((r(x - w / 2.0), r(y_run - w / 2.0),
                        r(x + run + w / 2.0), r(y_run + w / 2.0)))
            x += run
            up = not up
        return out

    reach = _reachable_taps(n_limbs, amplitude_mm, pitch, trace_width_mm)

    def snap_tap(arc_mm: float) -> dict:
        """Nearest reachable tap to a requested arc length along the arm.

        Returns ``{dx_mm, arc_mm, arc_requested_mm, moved_mm}``. The move is
        **reported, never hidden**: a tap that had to walk 3 mm to find copper
        is a different tap from the one that was asked for, and ``_tap_law``
        has to know which one it measured.
        """
        best = None
        for dx_lo, dx_hi, a_lo, a_hi in reach:
            a = min(max(arc_mm, a_lo), a_hi)
            d = abs(a - arc_mm)
            if best is None or d < best[0]:
                frac = 0.0 if a_hi <= a_lo else (a - a_lo) / (a_hi - a_lo)
                best = (d, dx_lo + frac * (dx_hi - dx_lo), a)
        _d, dx, a = best
        return {"dx_mm": round(dx, 6), "arc_mm": round(a, 6),
                "arc_requested_mm": round(float(arc_mm), 6),
                "moved_mm": round(a - float(arc_mm), 6)}

    return {
        "n_limbs": int(n_limbs),
        "amplitude_mm": round(float(amplitude_mm), 4),
        "span_mm": round(span, 4),
        "pitch_mm": round(pitch, 4),
        "gap_mm": round(gap, 4),
        "unfolded_mm": round(float(arm_mm), 4),
        "compression": round(span / arm_mm, 4),
        "rects_from": rects_from,
        "snap_tap": snap_tap,
    }


def ifa_dimensions_mm(
    f0_hz: float,
    eps_r: float,
    h_mm: float,
    *,
    height_mm: float,
    trace_width_mm: float = 0.6,
    feed_frac: float = 0.25,
) -> dict:
    """Bracketing synthesis for a quarter-wave inverted-F.

    Returns ``{arm_mm, arm_min_mm, arm_max_mm, height_mm, feed_offset_mm,
    trace_width_mm, quarter_wave_mm, eps_eff_bracket, total_length_mm}``.
    Pure math, no solver.

    **``arm_mm`` is a starting point for :func:`tune_ifa`, not a design.** The
    resonant condition is ``L + H ≈ λ/4`` in whatever effective medium the arm
    actually sees, and that medium is bracketed rather than known:

    * ``ε_eff = 1`` — no dielectric loading at all. Gives the **longest** arm
      (``arm_max_mm``), because a faster wave needs more copper per quarter
      wavelength. This is the right limit for a very thin substrate. The
      upper edge also gives the height NO share of the quarter wave (SR-2964):
      ``arm_max_mm = λ0/4``, because how much of ``H`` counts is measured
      to vary by board (BLE about 0.93 mm of arm per mm of height, LTE mid
      about 0.2), and ``λ0/4 − H`` failed a correctly tuned 14 mm LTE-mid arm.
    * ``ε_eff = (ε_r+1)/2`` — the fully-loaded limit, half the field in the
      dielectric. Gives the **shortest** arm (``arm_min_mm``).

    The start is the geometric mean of the two ε_eff values (a midpoint in
    *velocity*, which is what the length is proportional to), not of the two
    lengths. ``eps_eff_bracket`` reports both so the caller can see the width
    of its own ignorance.

    ``feed_frac`` is the feed tap as a fraction of the arm, from the short.

    ⚠ **It is not the pure impedance knob the textbook implies, and it moves
    the frequency too.** The classical picture is a tapped shorted resonator —
    ``R_in ∝ sin²(βℓ)``, rising from zero at the short to a maximum at the open
    end, with the resonant frequency untouched. MEASURED on this geometry
    (FR4, 0.8 mm, 5 mm height, fixed 18.86 mm arm), sweeping the tap alone:

    ====== ============ ========== ==============
    tap    dip freq     dip depth  −10 dB BW
    ====== ============ ========== ==============
    0.06   2.255 GHz    −12.6 dB   125 MHz
    0.12   2.420 GHz    −14.9 dB   240 MHz
    0.18   2.585 GHz    −13.2 dB   295 MHz
    0.25   2.850 GHz    −11.6 dB   315 MHz
    ====== ============ ========== ==============

    The tap moved the band centre by **26 %** and the bandwidth by **2.5×**.
    Treating it as an impedance-only trim would mistune the antenna. Both knobs
    move the frequency; the arm is the one with an exact law behind it
    (:func:`_scaling_law`), which is why :func:`tune_ifa` turns that one and
    reports the match rather than chasing it.

    0.25 is a starting point that leaves room to move the tap **inward** for a
    narrower, deeper match or outward for a wider, shallower one.

    ``height_mm`` (the arm's height above the ground-plane edge) is **required
    and not synthesized**, because it is a packaging decision: it trades
    bandwidth (more height, more bandwidth) against board area, and only the
    caller knows how much keepout there is. It counts toward the quarter wave,
    so a taller antenna is a shorter one.
    """
    if f0_hz <= 0 or eps_r < 1.0 or h_mm <= 0:
        msg = "need f0_hz > 0, eps_r >= 1, h_mm > 0"
        raise ValueError(msg)
    if height_mm <= 0 or trace_width_mm <= 0:
        msg = "need height_mm > 0, trace_width_mm > 0"
        raise ValueError(msg)
    if not 0.0 < feed_frac < 1.0:
        msg = f"feed_frac must be in (0, 1), got {feed_frac}"
        raise ValueError(msg)

    lam0 = lambda0_mm(f0_hz)
    quarter = lam0 / 4.0
    eps_hi = (eps_r + 1.0) / 2.0                 # fully-loaded limit
    eps_mid = math.sqrt(1.0 * eps_hi)            # geometric mean in eps
    # SR-2964: the upper edge counts NONE of the height. The 1:1 law (a taller
    # IFA is a shorter one, L + H = λ/4) is board-dependent: BLE measured
    # −0.93 mm of arm per mm of height, LTE mid (1.94 GHz, 40 × 65 mm ground,
    # 2 mm trace) −0.2, and a correctly tuned 14 mm LTE-mid arm (27.27 mm)
    # sat outside `λ/4 − H` (26.63). The height's share is bracketed 0..1
    # like ε_eff: the longest arm is ε_eff = 1 with no help from the short.
    arm_max = quarter                                        # eps_eff = 1, H share 0
    arm_min = quarter / math.sqrt(eps_hi) - height_mm        # eps_eff = eps_hi
    arm = quarter / math.sqrt(eps_mid) - height_mm

    if arm_min <= 0:
        msg = (f"height_mm={height_mm:g} exceeds the quarter wave "
               f"({quarter:.2f} mm) in the loaded limit — the arm would be "
               f"negative; lower height_mm or f0_hz")
        raise ValueError(msg)

    return {
        "arm_mm": round(arm, 4),
        "arm_min_mm": round(arm_min, 4),
        "arm_max_mm": round(arm_max, 4),
        "height_mm": round(height_mm, 4),
        "feed_offset_mm": round(feed_frac * arm, 4),
        "trace_width_mm": round(trace_width_mm, 4),
        "quarter_wave_mm": round(quarter, 4),
        "eps_eff_bracket": [1.0, round(eps_hi, 4)],
        "total_length_mm": round(arm + height_mm, 4),
    }


def _feed_geometry(h_mm: float, eps_r: float, copper_mm: float = 0.035,
                   mask=None) -> dict:
    """The feed line's cross-section as a ``layer_geometry`` — with the solder
    mask the board declares (SR-3305), when it declares one."""
    geo = {"kind": "microstrip", "height_mm": h_mm, "eps_r": eps_r,
           "copper_thickness_mm": copper_mm}
    if mask is not None:
        geo["mask"] = mask.to_dict()
    return geo


def _feed_width_mm(z0_ohm: float, h_mm: float, eps_r: float,
                   copper_mm: float = 0.035, mask=None) -> float:
    """50 Ω microstrip width for the feed line (Hammerstad-Jensen inverse).
    Under a declared solder mask (``mask``, a ``SolderMask``) the width is the
    one that reads ``z0_ohm`` UNDER the coat (SR-3305) — narrower than the bare
    one; a mask outside the mask model's range is not solved for and the width
    is the bare-copper one (:func:`_feed_basis` says which)."""
    from silkrein.analysis.analysis.impedance import solve_width_for_z0
    if mask is None:
        return float(solve_width_for_z0(z0_ohm, h_mm, copper_mm, eps_r))
    from silkrein.core.analysis.tline import solve_width_for_geometry
    return float(solve_width_for_geometry(
        _feed_geometry(h_mm, eps_r, copper_mm, mask), z0_ohm))


def _feed_basis(h_mm: float, eps_r: float, copper_mm: float = 0.035, mask=None) -> str:
    """``"masked"`` or ``"bare_copper"``: what :func:`_feed_width_mm` solved."""
    from silkrein.core.analysis.tline import impedance_basis
    return impedance_basis(_feed_geometry(h_mm, eps_r, copper_mm, mask))


#: The designator the emitted radiator footprint carries (SR-2195) — what the
#: gate's static rules look the antenna up by.
ANTENNA_REF = "AE1"


def _ifa_layout(dims: dict, *, gnd_len_mm: float, gnd_width_mm: float,
                feed_width_mm: float, edge_gap_mm: float,
                meander: dict | None = None,
                antenna_depth_max_mm: float | None = None,
                edge_clearance_mm: float = IFA_EDGE_CLEARANCE_MM) -> dict:
    """Board-coordinate rectangles for the IFA. Pure geometry, no solver.

    Split out so :func:`simulate_ifa` and :func:`emit_ifa_board` build the
    **same** copper from one description — a generator whose simulated geometry
    and emitted geometry can drift apart is worse than no generator, because
    the verification would be of something nobody fabricates.

    ⚠ **Every coordinate is rounded to nanometres, here, once.** Two rectangles
    that share an edge must share it *exactly*: the port's ``x - w/2`` and the
    feed strip's ``x1`` are the same edge, and rounding one but not the other
    put two forced mesh lines **19 nm** apart. ``SmoothMeshLines`` then graded a
    92-cell chain out of that sliver and the CFL timestep collapsed to
    5.6e-17 s — five orders below the physics, i.e. a run that never finishes.
    That is the SR-288 sliver class, reached by a different road: not colliding
    straddles, just one `round()` missing.
    """
    def r(v: float) -> float:
        return round(float(v), 6)

    w = dims["trace_width_mm"]
    arm, height = dims["arm_mm"], dims["height_mm"]
    y_gnd = r(gnd_len_mm)
    y_arm = r(y_gnd + height)
    # `y_top` is the top of the arm copper — the arm's own baseline for a
    # straight arm, its highest limb for a meander (issue SR-744). Everything
    # downstream (board width, the feed tap's reach, the keepout) is measured
    # from it, so the fold has to be reflected here and not bolted on later.
    arm_rise = float(meander["amplitude_mm"]) if meander else 0.0
    y_top = r(y_arm + arm_rise + w / 2.0)
    board_w = r(y_top + edge_gap_mm)
    # SR-2626: the region's depth is the brief's too, not only the edge (SR-2194).
    check_layout_depth(board_w_mm=board_w, y_gnd_mm=y_gnd,
                       antenna_depth_max_mm=antenna_depth_max_mm,
                       height_mm=height, amplitude_mm=arm_rise,
                       trace_width_mm=w, edge_gap_mm=edge_gap_mm)

    x0 = r(max(edge_gap_mm + w / 2.0, 1.0))       # short's x, from left edge
    # ⚠ **The tap has to land on copper, and on a folded arm it does not do so
    # by default** (SR-991). `feed_offset_mm` is an arc length along the arm; on
    # a straight arm that is also its x, but a meander puts most of that arc on
    # limbs and upper runs the tap cannot reach. MEASURED: at n_limbs=8,
    # amplitude 4 mm, the default feed_frac=0.25 tap missed the arm entirely on
    # **66 %** of arm lengths between 60 and 170 mm — leaving the port looking
    # at a floating radiator through the tap's own stray capacitance, with
    # `no_dropped_primitives` still green. So snap to the nearest reachable
    # arc, and report how far it had to move.
    tap = (meander["snap_tap"](dims["feed_offset_mm"]) if meander else
           {"dx_mm": dims["feed_offset_mm"], "arc_mm": dims["feed_offset_mm"],
            "arc_requested_mm": dims["feed_offset_mm"], "moved_mm": 0.0})
    x_feed = r(x0 + tap["dx_mm"])
    fw = r(feed_width_mm)
    arm_span = float(meander["span_mm"]) if meander else arm
    # **The counterpoise is never widened to fit the arm** (SR-2194). It used to
    # be: `board_l = max(gnd_width_mm, span the arm needs)`, and the ground
    # rectangle below is `board_l` wide, so an arm that did not fit was
    # simulated and emitted on a LONGER ground than the brief declared, and
    # nothing said so. MEASURED in the 2026-10-21 eval: a 915 MHz brief
    # declared a 60 mm edge, the 6-limb / 6 mm fold spans 64.26 mm, and the
    # delivered board was 67.26 mm wide — a product with a 60 mm edge cannot
    # absorb 7 mm, and the ground IS the antenna's other half. Refuse, the
    # way the limb-gap floor below refuses, with the edge the arm needs.
    need = r(x0 + arm_span + w / 2.0 + edge_gap_mm)
    if need > gnd_width_mm + 1e-6:
        what = (f"the {meander['n_limbs']}-limb fold spans {arm_span:.2f} mm"
                if meander else f"the straight {arm:.2f} mm arm")
        msg = (f"{what}; with the short {x0:g} mm in from the edge and a "
               f"{edge_gap_mm:g} mm edge gap it needs a {need:.2f} mm "
               f"counterpoise edge, and gnd_width_mm={gnd_width_mm:g} was "
               f"declared ({need - gnd_width_mm:.2f} mm short). The "
               f"counterpoise is the antenna's other half, so it is not "
               f"widened for you: keep the edge the product has and "
               f"fold the arm to fit it (more limbs or amplitude), raise "
               f"height_mm (it counts toward the quarter wave), or declare "
               f"the longer edge if the product really has it")
        raise ValueError(msg)
    board_l = r(gnd_width_mm)
    # The feed microstrip starts AT the port and runs up to the arm — it must
    # not continue to the board edge. MEASURED (SR-583 slice B): a feed strip
    # taken all the way to y=0 leaves the 15 mm below the port as an
    # open-circuited shunt stub. At 2.45 GHz that is ~80 deg of line, i.e.
    # -j9 ohm straight across the feed, and it dragged the input impedance at
    # resonance down to 0.58 ohm — an antenna resonating exactly where designed
    # and looking like a dead short. Nothing about the radiator was wrong.
    y_port = r(gnd_len_mm * 0.5)

    # The tap and the short are two parallel conductors of width w; if the tap
    # walks back far enough they merge and the "antenna" becomes a shorted
    # stub. Refuse rather than emit copper that is not the structure asked for.
    gap = abs(x_feed - x0) - w
    if gap < _MIN_TAP_GAP_MM:
        msg = (f"feed tap is {gap:.3f} mm from the short (need "
               f">= {_MIN_TAP_GAP_MM} mm): feed_offset_mm="
               f"{dims['feed_offset_mm']:g} with trace_width_mm={w:g}. "
               f"Raise feed_frac, or narrow the trace")
        raise ValueError(msg)

    _arm_rects = (meander["rects_from"](x0, y_arm, w) if meander else
                  [(r(x0 - w / 2.0), r(y_arm - w / 2.0),
                    r(x0 + arm + w / 2.0), r(y_arm + w / 2.0))])

    ground = _counterpoise_rect(board_l, y_gnd, x0, w, edge_clearance_mm)
    return {
        "board_l_mm": board_l,
        "board_w_mm": board_w,
        "y_gnd_mm": y_gnd,
        "y_arm_mm": y_arm,
        "x_short_mm": x0,
        "x_feed_mm": x_feed,
        "feed_width_mm": fw,
        # Copper rectangles on the top layer, as (x1, y1, x2, y2). The arm is
        # a LIST — one rectangle when straight, many when meandered (SR-744) —
        # so simulate and emit walk the same copper either way.
        "arm_rects": _arm_rects,
        # The arm's overall extent — the single rectangle itself when straight,
        # the bounding box of the fold when meandered. Kept so callers that
        # only want "where is the arm" need not walk the segments.
        "arm": (min(q[0] for q in _arm_rects), min(q[1] for q in _arm_rects),
                max(q[2] for q in _arm_rects), max(q[3] for q in _arm_rects)),
        "arm_span_mm": r(arm_span),
        # The tap the geometry actually got, in the coordinate the tapped-
        # resonator law is written in. `feed_arc_mm` is what `sin^2(beta.l)`
        # must be evaluated at — NOT `feed_frac x arm`, once a fold has moved
        # the tap (SR-991).
        "feed_arc_mm": r(tap["arc_mm"]),
        "feed_arc_requested_mm": r(tap["arc_requested_mm"]),
        "feed_tap_moved_mm": r(tap["moved_mm"]),
        "meander": ({k: v for k, v in meander.items()
                     if k not in ("rects_from", "snap_tap")}
                    if meander else None),
        "short": (r(x0 - w / 2.0), r(y_gnd - w), r(x0 + w / 2.0),
                  r(y_arm + w / 2.0)),
        # The feed is TWO conductors, not one: a 50 ohm microstrip from the
        # port up to the ground-plane edge, then a narrow tap (trace width)
        # through the keepout to the arm. Carrying the full 50 ohm width into
        # the keepout would be wrong twice over — it is not a microstrip once
        # its reference plane stops, and at a realistic tap spacing a 1.45 mm
        # strip physically collides with the 0.6 mm short.
        "feed_ms": (r(x_feed - fw / 2.0), y_port, r(x_feed + fw / 2.0), y_gnd),
        "feed_tap": (r(x_feed - w / 2.0), y_gnd, r(x_feed + w / 2.0),
                     r(y_arm + w / 2.0)),
        # The via wall that takes the short down to the bottom ground.
        "short_via": (r(x0 - w / 2.0), r(y_gnd - w), r(x0 + w / 2.0), y_gnd),
        # Bottom-layer ground plane (the counterpoise), inset from the three
        # board edges it borders by the copper-to-edge clearance (SR-3396).
        "ground": ground,
        "ground_inset_mm": r(edge_clearance_mm),
        "port_at": (x_feed, y_port),
    }


def _counterpoise_rect(board_l: float, y_gnd: float, x_short: float,
                       w: float, inset_mm: float) -> tuple:
    """The counterpoise rectangle, its outer sides ``inset_mm`` in from the
    board edge (SR-3396).

    It used to run to the edge: ``(0, 0)–(board_l, y_gnd)`` on three sides of
    Edge.Cuts. Every emitted board then failed ``copper_edge_clearance``, and
    the plot-time refill in ``export_fab_package`` pulled the fill back — so the
    gerbers carried a ground 2.6 % smaller (50 × 80 mm) than the one the solve
    and the gate graded. The inset rectangle is what KiCad's filler produces on
    its own, so the stored fill, the solve and the shipped copper agree. The
    top side (``y_gnd``) is the keepout's edge, not the board's; it stays put.

    Refuses an inset that would leave the short's via landing off the ground.
    """
    def r(v: float) -> float:
        return round(float(v), 6)

    c = float(inset_mm)
    via_r = max(0.6, w) / 2.0
    if c < 0 or x_short - via_r < c - 1e-9 or 2 * c >= board_l or c >= y_gnd:
        msg = (f"edge_clearance_mm={c:g} cannot be kept by a {board_l:g} x "
               f"{y_gnd:g} mm counterpoise whose short via lands at x="
               f"{x_short:g} mm (via radius {via_r:g} mm): the inset ground "
               f"would leave the short's via off the plane")
        raise ValueError(msg)
    return (r(c), r(c), r(board_l - c), r(y_gnd))


def board_edge_clearance_mm(pcb_path) -> float:
    """The ``copper_edge_clearance`` KiCad DRC will grade ``pcb_path`` against:
    the sibling ``.kicad_pro``'s ``min_copper_edge_clearance`` when it states a
    positive one, else :data:`IFA_EDGE_CLEARANCE_MM` (KiCad's default). Read
    before the solve so the copper that is simulated is the copper DRC passes.
    """
    pro = Path(pcb_path).with_suffix(".kicad_pro")
    try:
        doc = read_project(pro)
        val = doc["board"]["design_settings"]["rules"]["min_copper_edge_clearance"]
    except (OSError, ValueError, KeyError, TypeError):
        return IFA_EDGE_CLEARANCE_MM
    if isinstance(val, bool) or not isinstance(val, (int, float)) or val <= 0:
        return IFA_EDGE_CLEARANCE_MM
    return float(val)


def meander_effective_arm_mm(arm_mm: float, *, n_limbs: int,
                             amplitude_mm: float,
                             eta: float = _MEANDER_LIMB_ETA) -> float:
    """The **straight arm this fold resonates like** (issue SR-836).

    A meander's transverse limbs are pairs of anti-parallel conductors: the
    current going up one limb comes back down the next, a fraction of a
    millimetre away. Their contributions to the resonant length partly cancel,
    so the copper walked is *not* the electrical length — which is exactly why
    :func:`tune_ifa`'s unfolded ``1/(L+H)`` step runs away on a folded arm.

    Split the arm into the copper that runs *along* the antenna and the copper
    that runs *across* it::

        span = arm − n_limbs × amplitude          (along — counts in full)
        limb = n_limbs × amplitude                (across — counts partly)

        L_eff = span + η · limb = arm − (1 − η) · limb

    ``η`` is the **limb participation factor**: the fraction of transverse
    copper the resonance sees. ``η = 1`` recovers the unfolded quarter-wave law
    exactly, ``η = 0`` says the fold's limbs are electrically invisible and only
    the span sets the frequency.

    **The structural point that makes this cheap.** ``limb`` does not depend on
    the arm — ``n_limbs`` and ``amplitude_mm`` are the fold's parameters, and
    growing the arm grows the *span*, not the limbs. So ``L_eff`` is the arm
    minus a **constant offset**, and the whole meander correction is: subtract
    the invisible copper, apply the quarter-wave law you already trust, add it
    back. No new law, no iteration to invert, and the straight-arm path
    (``limb = 0``) is arithmetically untouched.

    See ``design/openems_836_meander_correction_2026-08-15.md`` for the fit and
    its validity envelope.
    """
    limb = float(n_limbs) * float(amplitude_mm)
    span = float(arm_mm) - limb
    if span <= 0.0:
        msg = (f"n_limbs={n_limbs} x amplitude_mm={amplitude_mm:g} consumes "
               f"the whole {arm_mm:g} mm arm — there is no span left to "
               f"resonate along")
        raise ValueError(msg)
    return span + float(eta) * limb


def _meander_hidden_mm(meander: dict | None,
                       eta: float = _MEANDER_LIMB_ETA) -> float:
    """``(1 − η) · n_limbs · amplitude`` — the copper the resonance cannot see.

    **Zero for a straight arm**, which is what keeps the SR-583 slice B tuning
    sequence byte-identical: every meander-aware expression below degenerates
    to the expression it replaced when this returns 0.
    """
    if not meander:
        return 0.0
    return ((1.0 - float(eta)) * float(meander["n_limbs"])
            * float(meander["amplitude_mm"]))


def emit_ifa_board(result: dict, out_path: Path | str, *,
                   material: str | None = None,
                   lumped_match: dict | None = None) -> dict:
    """Write a tuned IFA as a deterministic 2-layer ``.kicad_pcb``.

    Takes either a :func:`simulate_ifa` result or a :func:`tune_ifa` result
    (whose ``best`` is one), so the file that gets fabricated is built from the
    **same layout dict that was simulated** — see :func:`_ifa_layout`.

    Copper is emitted as ``gr_poly`` rectangles rather than tracks because an
    IFA's arm is a radiator, not a routed net: a track carries a width and a
    net and invites the router or a pour refill to touch it. The keepout is
    emitted as a real ``rule_area`` with ``copperpour not_allowed`` on both
    layers, because SR-662 measured what happens without one — the ground pour
    fills straight over the antenna and the model (and the board) shorts it.

    A solve under a declared solder mask (``setup["solder_mask"]``, SR-3305)
    emits a board that declares it: ``F.Mask`` / ``B.Mask`` in the layer table
    and in the stackup, thickness and ``epsilon_r`` both, so the gate's export
    draws the same coat and every impedance reader reads the feed masked. The
    copper carries no mask opening. Without one the board is byte-identical to
    what it was.

    The emitted stackup declares the laminate the solve **actually ran on**:
    ``epsilon_r`` and ``loss_tangent`` both come from the result, and a
    lossless tune emits no ``loss_tangent`` at all rather than claiming a
    tan δ of 0 (SR-1220). ``laminate`` in the return says which case it was.

    ``material`` names the laminate to declare. It defaults to **no name at
    all** rather than to ``"FR4"`` (SR-1286): a solve knows only (εr, tan δ), so
    the constant was a label nobody chose — and it read as a flat
    contradiction next to a Rogers tune's ``(epsilon_r 3.48)``. The caller is
    the only party that knows what it intends to fabricate, so the name comes
    from the caller or not at all.

    ``lumped_match`` (SR-2415) is the tune's ``lumped_match`` block (or any
    ``{elements: [{role, kind, value_si}, …]}`` in source → antenna order):
    the board then carries the L network as two 0402 footprints at the feed
    port — the series part across the port plane, the shunt part beside the
    strip on a ground via — each tagged ``Antenna_Match_Of = AE1`` so the
    gate grades the board matched (:func:`~.ifa_lumped_match.match_footprints`),
    and the BOM sees their values. Without it the board is byte-identical to
    what it was before SR-2415.

    Returns ``{path, board_l_mm, board_w_mm, keepout, port, laminate, match}``.
    """
    import uuid as _uuid

    from silkrein.analysis.analysis.impedance import dielectric_layer_sexpr

    from .ifa_result_view import port_properties

    res = result.get("best") if "best" in result else result
    if not res or "layout" not in res:
        msg = "result carries no layout block (pass a simulate_ifa/tune_ifa result)"
        raise ValueError(msg)
    lay, dims, su = res["layout"], res["dims"], res["setup"]
    from silkrein.core.analysis.mask_declared import (
        mask_of,
        stackup_mask_layers,
        stackup_mask_lines,
    )
    mask = mask_of(su.get("solder_mask"))
    mask_front, mask_back = stackup_mask_lines(mask)
    # SR-1220: the laminate the board DECLARES has to be the laminate the solve
    # ran on. It used to be the literal `(loss_tangent 0.02)` whatever
    # `simulate_ifa(loss_tangent=...)` was given, so a Rogers tune emitted an
    # FR4 claim — and once anything reads that field to decide what to grade
    # (SR-1182), an unread cosmetic constant becomes a wrong verdict on a board
    # somebody fabricates.
    #
    # A LOSSLESS tune declares nothing rather than `0`: a fabricated laminate
    # is lossy, so "tan δ = 0" would be a claim about the board that is false,
    # where an absent Df is the same honest silence `_emit_stackup_layer`
    # already emits for a stackup whose Df was never resolved.
    tan_d = (res.get("loss_model") or {}).get("loss_tangent")
    tan_d = float(tan_d) if tan_d and float(tan_d) > 0 else None
    def u(tag: str) -> str:
        return str(_uuid.uuid5(_IFA_NS, tag))

    def fp_poly(rect, layer, tag):
        x1, y1, x2, y2 = rect
        pts = f"(xy {x1} {y1}) (xy {x2} {y1}) (xy {x2} {y2}) (xy {x1} {y2})"
        return (f'\t\t(fp_poly (pts {pts}) (stroke (width 0) (type solid)) '
                f'(fill yes) (layer "{layer}") (uuid "{u(tag)}"))')

    def gr_poly(rect, layer, net, tag):
        x1, y1, x2, y2 = rect
        pts = f"(xy {x1} {y1}) (xy {x2} {y1}) (xy {x2} {y2}) (xy {x1} {y2})"
        return (f'\t(gr_poly (pts {pts}) (stroke (width 0) (type solid)) '
                f'(fill yes) (layer "{layer}") (net {net}) (uuid "{u(tag)}"))')

    def prop(name, value, layer="F.Fab", hide=True, at="0 0 0"):
        return (f'\t\t(property {sexpr.quote(name)} {sexpr.quote(value)}'
                f' (at {at}) (layer "{layer}")'
                + (" (hide yes)" if hide else "")
                + f' (uuid "{u("prop/" + name)}") '
                f'(effects (font (size 1 1) (thickness 0.15))))')

    # The via is never smaller than 0.6 mm, so its centre sits one via radius
    # below the ground edge, not half a trace: under a narrower trace the ring
    # reached into the keepout above the edge (KiCad DRC: items_not_allowed).
    via_size = max(0.6, dims["trace_width_mm"])
    via_y = round(lay["y_gnd_mm"] - via_size / 2, 4)
    bl, bw = lay["board_l_mm"], lay["board_w_mm"]
    ky = lay["y_gnd_mm"]
    keep = f"(xy 0 {ky}) (xy {bl} {ky}) (xy {bl} {bw}) (xy 0 {bw})"
    # SR-3396: the counterpoise exactly as solved — inset from the board edge by
    # the copper-to-edge clearance, so a refill is a no-op and the gerbers
    # ship the ground the gate graded. A result from before the inset carries
    # the full rectangle and is emitted as it was solved.
    gx1, gy1, gx2, gy2 = lay["ground"]
    gnd_rect = f"(xy {gx1} {gy1}) (xy {gx2} {gy1}) (xy {gx2} {gy2}) (xy {gx1} {gy2})"
    # SR-2195: the radiator is a FOOTPRINT, not board-level graphics. The SR-767
    # gate's static rules find their subject by the footprint designator —
    # on the eval's boards (radiator as `gr_poly`) 3 of 4 rules reported
    # `skipped` and the verdict said nothing about it. The copper is the same
    # rectangles, at the same coordinates (footprint at the origin, no
    # rotation), so the exporter draws exactly what it drew before; what
    # changes is that `antenna_gate(antenna_ref="AE1")` can now run the
    # keepout rules against it, read the keepout the board recommends off
    # `Dwgs.User`, and compare the board to the substrate the arm was tuned
    # on (D1) — which is declared here with the SR-745 property convention,
    # because this board IS the reference substrate for this antenna.
    f0_hz = su.get("f0_hz")
    fp_id = ("kicad_mcp:IFA_" + (f"{f0_hz / 1e6:.0f}MHz_" if f0_hz else "")
             + ("meander" if lay.get("meander") else "straight"))
    w = dims["trace_width_mm"]
    # The one-port feed site on the microstrip, where the reference plane
    # still exists (SR-651): written on the footprint and returned as-is.
    port = {"at": list(lay["port_at"]), "width_mm": lay["feed_width_mm"],
            "axis": "x"}
    x_feed_c = (lay["feed_tap"][0] + lay["feed_tap"][2]) / 2.0
    x_short_c = (lay["short"][0] + lay["short"][2]) / 2.0

    def r(v: float) -> float:
        return round(float(v), 6)
    from .ifa_side_arm import side_arm_copper
    side = side_arm_copper(lay, fp_poly, gr_poly, u)      # #924: nothing without one
    footprint = [
        f'\t(footprint "{sexpr.escape(fp_id)}"',
        '\t\t(layer "F.Cu")',
        f'\t\t(uuid "{u("antenna")}")',
        "\t\t(at 0 0)",
        "\t\t(attr exclude_from_bom allow_missing_courtyard)",
        # An IFA joins its feed to ground by design. Two pads carry the nets
        # (1 = RF_ANT at the tap's root, 2 = GND at the short's root, both
        # just above the ground edge) and `net_tie_pad_groups` tells DRC the
        # netless copper between them is the antenna, not a short — without
        # it KiCad reports `shorting_items` on every emitted board.
        f'\t\t(net_tie_pad_groups "{side["pads"]}")',
        prop("Reference", ANTENNA_REF, layer="F.SilkS", hide=False,
             at=f"{lay['x_short_mm']} {round(bw + 1.2, 4)} 0"),
        prop("Value", "IFA" + (f" {f0_hz / 1e6:.0f} MHz" if f0_hz else ""),
             hide=False, at=f"{round(bl / 2, 4)} {round(bw + 1.2, 4)} 0"),
        prop("Antenna_Ref_Board_mm", f"{round(su['h_mm'] + 0.07, 3)}"),
        prop("Antenna_Ref_Dielectric_mm", f"{su['h_mm']}"),
        prop("Antenna_Ref_Eps_R", f"{su['eps_r']}"),
        prop("Antenna_Ref_Stackup", "2-layer"),
        *([prop("Antenna_Design_F0_Hz", f"{f0_hz:.0f}")] if f0_hz else []),
        # SR-2442: the board carries the port it was solved at, so the gate
        # needs no port from a caller who lost the synthesizer's result.
        *[prop(name, value) for name, value in port_properties(port)],
        prop("Antenna_Ref_Source", result.get("source") or
             "kicad_mcp openems_synthesize_ifa: tuned on this stackup, "
             "which is therefore its reference substrate"),
        *[fp_poly(rect, "F.Cu", f"arm{i}" if i else "arm")
          for i, rect in enumerate(lay["arm_rects"])],
        # The short and the tap from one trace width above the ground edge
        # up; the first width above the edge is a PAD (GND / RF_ANT) so the
        # netless polygons touch nothing but the footprint's own pads, and
        # the via hole below the edge keeps its clearance from netless copper.
        # The short's via landing (`short_via`, the w below the edge) and the
        # 50 Ω feed microstrip run OVER the counterpoise and are board-level
        # copper below — the keepout rules read every piece of footprint
        # copper as radiator, and ground under a feed line is required.
        fp_poly((lay["short"][0], r(ky + w), lay["short"][2], lay["short"][3]),
                "F.Cu", "short"),
        fp_poly((lay["feed_tap"][0], r(ky + w), lay["feed_tap"][2],
                 lay["feed_tap"][3]), "F.Cu", "feed-tap"),
        (f'\t\t(pad "1" smd rect (at {r(x_feed_c)} {r(ky + w / 2)}) '
         f'(size {w} {w}) (layers "F.Cu") (net 1 "RF_ANT") '
         f'(uuid "{u("pad-feed")}"))'),
        (f'\t\t(pad "2" smd rect (at {r(x_short_c)} {r(ky + w / 2)}) '
         f'(size {w} {w}) (layers "F.Cu") (net 2 "GND") '
         f'(uuid "{u("pad-short")}"))'),
        *side["footprint"],
        # The keepout this board recommends, where a library footprint
        # ships it (SWRA117D does), so `antenna_keepout_matches_footprint`
        # has something to compare the drawn area against.
        (f'\t\t(fp_poly (pts {keep}) (stroke (width 0.1) (type solid)) '
         f'(fill no) (layer "Dwgs.User") (uuid "{u("hint")}"))'),
        "\t\t(embedded_fonts no)",
        "\t)",
    ]
    match = None
    if lumped_match and lumped_match.get("elements"):
        from .ifa_lumped_match import match_footprints
        ver = lumped_match.get("verified") or {}
        match = match_footprints(
            lay, lumped_match["elements"], antenna_ref=ANTENNA_REF, uuid_fn=u,
            source=("openems_synthesize_ifa lumped_match: "
                    + ("verified on the verdict mesh" if ver.get("ok")
                       else "arithmetic on the tuner's sweep")),
            net_ids={"RF_ANT": 1, "GND": 2, "RF_IN": 3})
    lines = [
        "(kicad_pcb",
        "\t(version 20241229)",
        '\t(generator "kicad_mcp_ifa")',
        f"\t(general (thickness {round(su['h_mm'] + 0.07, 3)}))",
        '\t(paper "A4")',
        "\t(layers",
        '\t\t(0 "F.Cu" signal)',
        '\t\t(31 "B.Cu" signal)',
        *stackup_mask_layers(mask),
        '\t\t(44 "Edge.Cuts" user)',
        "\t)",
        "\t(setup",
        "\t\t(stackup",
        *mask_front,
        '\t\t\t(layer "F.Cu" (type "copper") (thickness 0.035))',
        dielectric_layer_sexpr("dielectric 1", thickness_mm=su["h_mm"],
                               epsilon_r=su["eps_r"], loss_tangent=tan_d,
                               material=material),
        '\t\t\t(layer "B.Cu" (type "copper") (thickness 0.035))',
        *mask_back,
        "\t\t)",
        "\t)",
        '\t(net 0 "")',
        '\t(net 1 "RF_ANT")',
        '\t(net 2 "GND")',
        *(['\t(net 3 "RF_IN")'] if match and "RF_IN" in match["nets_used"] else []),
        *footprint,
        gr_poly(lay["feed_ms"], "F.Cu", 1, "feed-ms"),
        gr_poly(lay["short_via"], "F.Cu", 2, "short-via-pad"),
        # The short's via down to the counterpoise.
        (f'\t(via (at {lay["x_short_mm"]} {via_y}) '
         f'(size {via_size}) (drill 0.3) '
         f'(layers "F.Cu" "B.Cu") (net 2) (uuid "{u("short-via")}"))'),
        *side["board"],
        # SR-2415: the L match's two 0402s at the feed port, when accepted.
        *(match["lines"] if match else []),
        f'\t(zone (net 2) (net_name "GND") (layer "B.Cu") (uuid "{u("gnd")}")',
        "\t\t(hatch edge 0.5)",
        # SR-3396: the settings KiCad itself writes. Without
        # `filled_areas_thickness no` KiCad 10 reads the stored fill as a
        # legacy stroked one and grows it by min_thickness / 2 (0.125 mm) —
        # past the edge clearance the inset keeps.
        *_GND_ZONE_SETTINGS,
        f"\t\t(polygon (pts {gnd_rect}))",
        f'\t\t(filled_polygon (layer "B.Cu") (pts {gnd_rect})))',
        # SR-662: without this the pour refills over the radiator and shorts it.
        # Pads allowed (#100): the antenna's own feed and short pads sit inside
        # it. KiCad 10.0.0 did not flag them; 10.0.4 on reports each one as
        # items_not_allowed. generate_antenna_keepout allows pads the same way.
        (f'\t(zone (net 0) (net_name "") (layers "F.Cu" "B.Cu") '
         f'(uuid "{u("keepout")}")'),
        "\t\t(hatch edge 0.5)",
        ("\t\t(keepout (tracks not_allowed) (vias not_allowed) "
         "(pads allowed) (copperpour not_allowed) (footprints allowed))"),
        f"\t\t(polygon (pts {keep})))",
    ]
    for tag, (ax, ay, bx, by) in (
            ("edge-b", (0, 0, bl, 0)), ("edge-r", (bl, 0, bl, bw)),
            ("edge-t", (bl, bw, 0, bw)), ("edge-l", (0, bw, 0, 0))):
        lines.append(
            f'\t(gr_line (start {ax} {ay}) (end {bx} {by}) '
            f'(stroke (width 0.1) (type solid)) (layer "Edge.Cuts") '
            f'(uuid "{u(tag)}"))')
    lines.append(")")

    out = Path(out_path)
    out.write_text("\n".join(lines) + "\n")
    return {
        "path": str(out),
        # SR-2195: what to hand `antenna_gate(antenna_ref=...)`.
        "antenna_ref": ANTENNA_REF,
        "footprint": fp_id,
        "board_l_mm": bl, "board_w_mm": bw,
        "keepout": [0.0, ky, bl, bw],
        # SR-3396: the B.Cu ground as drawn (= stored fill = solved copper) and
        # how far its outer sides sit in from the board edge.
        "counterpoise": [gx1, gy1, gx2, gy2],
        "ground_inset_mm": lay.get("ground_inset_mm", 0.0),
        "port": port,
        "arm_mm": dims["arm_mm"], "height_mm": dims["height_mm"],
        # SR-1220: what the file now claims, so a caller can check the board
        # against the tune without re-parsing the stackup.
        "laminate": {"material": material, "epsilon_r": su["eps_r"],
                     "loss_tangent": tan_d, "lossless": tan_d is None},
        # SR-3305: the mask the board declares (None = none, bare copper).
        "solder_mask": su.get("solder_mask"),
        # SR-2415: the match network the board carries (None = bare feed).
        "match": ({"elements": lumped_match["elements"], "parts": match["parts"],
                   "reference_plane": match["reference_plane"],
                   "topology": lumped_match.get("topology", "l"),
                   "verified": bool((lumped_match.get("verified") or {}).get("ok"))}
                  if match else None),
    }


# --- SR-2199: the result beside the board, and the solve dirs' retention ------

#: Sidecar written beside ``out_pcb`` by the MCP synthesizer: the whole tune
#: result, keyed by the board's SHA-256 the way the gate's verdict sidecar is.
IFA_RESULT_SUFFIX = ".ifa_result.json"
IFA_RESULT_SCHEMA = "kicad_mcp.ifa_result/1"
#: What ``keep_sim_dirs`` may be.
SIM_DIR_POLICIES = ("best", "all", "none")


def ifa_result_path_for(out_pcb) -> Path:
    p = Path(out_pcb)
    return p.with_name(p.stem + IFA_RESULT_SUFFIX)


def write_ifa_result(result: dict, out_pcb) -> Path:
    """Write the tune result beside the board (SR-2199). Until this every
    ``result_*.json`` an agent kept was transcribed from the MCP response by
    hand. Mirrors :func:`antenna_gate.write_verdict_sidecar`: the board's
    SHA-256 is in the document, so a result can be told stale."""
    pcb = Path(out_pcb)
    sha = (_hashlib.sha256(pcb.read_bytes()).hexdigest() if pcb.exists()
           else None)
    doc = {"schema": IFA_RESULT_SCHEMA, "pcb": str(pcb), "pcb_sha256": sha,
           "recorded_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
           "result": result}
    path = ifa_result_path_for(pcb)
    path.write_text(_json.dumps(doc, indent=1, default=str))
    return path


def prune_sim_dirs(result: dict, keep: str = "best") -> dict:
    """Apply a retention policy to the solve directories a tune left behind
    (SR-2199): ``"best"`` keeps the directory ``result["best"]`` was solved in
    and removes the others, ``"all"`` removes nothing, ``"none"`` removes
    every one. Only directories named in ``history[*].sim_path`` are touched,
    and only if they still exist (with no ``sim_dir`` the solver's workdir
    owner has already removed them). Returns what was kept, what was removed
    and the bytes freed."""
    if keep not in SIM_DIR_POLICIES:
        msg = f"keep_sim_dirs must be one of {SIM_DIR_POLICIES}, got {keep!r}"
        raise ValueError(msg)
    paths = list(dict.fromkeys(h.get("sim_path") for h in result.get("history", [])
                               if h.get("sim_path")))
    best = (result.get("best") or {}).get("sim_path")
    keep_set = (set(paths) if keep == "all"
                else ({best} if keep == "best" and best else set()))
    kept: list[str] = []
    removed: list[str] = []
    freed = 0
    for p in paths:
        d = Path(p)
        if not d.is_dir():
            continue
        if p in keep_set:
            kept.append(p)
            continue
        freed += sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
        _shutil.rmtree(d, ignore_errors=True)
        removed.append(p)
    return {"policy": keep, "best": best, "kept": kept, "removed": removed,
            "freed_bytes": int(freed)}

