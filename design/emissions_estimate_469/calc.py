"""Every number in ``design/emissions_estimate_469.md`` (#469), computed.

    cd kicad_mcp && python ../design/emissions_estimate_469/calc.py            # print
    cd kicad_mcp && python ../design/emissions_estimate_469/calc.py --check    # compare with results.txt

It is the arithmetic behind a design note, not an estimator: no product code
imports it. Needs numpy and the installed ``silkrein`` packages. Field strengths
and voltages are RMS, as an EMI receiver is calibrated, unless a line says peak.

Measured values are readings from two public Texas Instruments application
reports. They are in :data:`AREA_ROWS`, :data:`DM_BOARDS` and nowhere else.
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import numpy as np

C0 = 299_792_458.0
MU0 = 4e-7 * math.pi
EPS0 = 1 / (MU0 * C0 * C0)
ETA0 = MU0 * C0
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent

#: dBuV/m, quasi-peak, 120 kHz: (low MHz, high MHz, limit). Read from TI SLYY142
#: tables 2-3 and SLYY202 tables 2-3; the note says how the two differ.
CISPR32_RADIATED = {
    ("A", 10): [(30, 230, 40), (230, 1000, 47)],
    ("B", 10): [(30, 230, 30), (230, 1000, 37)],
    ("A", 3): [(30, 230, 50), (230, 1000, 57)],
    ("B", 3): [(30, 230, 40), (230, 1000, 47)],
}
#: uV/m, quasi-peak, at the rule's own distance (47 CFR 15.109).
FCC_UV_M = {("A", 10): [(30, 88, 90), (88, 216, 150), (216, 960, 210)],
            ("B", 3): [(30, 88, 100), (88, 216, 150), (216, 960, 200)]}

#: TI SNVA638A section 6.3: the same board with its input capacitor in three
#: places. (loop area mm2, margin to class B dB, switch-node spike V), as printed.
AREA_ROWS = [(6, 8.3, 2.5), (12, 7.8, 4.2), (18, 6.7, 6.1)]

#: TI SNVA489C section 5: conducted noise of two evaluation boards with no added
#: filter. ``read`` is dBuV per harmonic, read off figures 8 and 11 by pixel
#: position (25.2 px per dB, so about +-0.3 dB); 82.47 is a printed marker. The
#: harmonic number is the peak's place in the comb: figure 11's axis reads 5 to 8 %
#: above n * 370 kHz. Figure 11 has no peak at harmonic 8: ``floor`` is the highest the
#: trace reaches there. Figure 8 was read to harmonic 7 only.
DM_BOARDS = {
    "LMZ23605": {"i": 3.0, "vin": 30.0, "vout": 3.3, "c": 20e-6, "fs": 800e3,
                 "read": {1: 78.3, 2: 69.1, 3: 59.5, 4: 65.6, 5: 61.6, 6: 54.4, 7: 47.5}},
    "LMZ14202": {"i": 1.6, "vin": 30.0, "vout": 3.3, "c": 11e-6, "fs": 370e3,
                 "read": {1: 82.47, 2: 80.0, 3: 71.8, 4: 68.2, 5: 62.9, 6: 57.4, 7: 50.1,
                          9: 49.5, 10: 58.7, 11: 64.7, 12: 64.7},
                 "floor": {8: 43.0}},
}
#: Losses and the dead time raise a buck's duty above VOUT/VIN. The range the note asks
#: an estimator to cover: VOUT/VIN to this many times it.
DUTY_SPAN = 1.15


def db(x: float) -> float:
    return 20 * math.log10(x)


def dbu(volts: float) -> float:
    """Volts (or V/m) to dB over a microvolt (per metre)."""
    return db(volts / 1e-6)


def loop_field(f: float, area_m2: float, i: float, r: float) -> float:
    """Small loop, free space, far field, best direction: ``eta*pi*A*I/(lambda^2*r)``."""
    return ETA0 * math.pi * (f / C0) ** 2 * area_m2 * i / r


def short_wire_field(f: float, length: float, i: float, r: float) -> float:
    """Short wire carrying a uniform current: ``mu0*f*L*I/r``."""
    return MU0 * f * length * i / r


def resonant_wire_field(i: float, r: float) -> float:
    """Half-wave wire, ``i`` its largest current: ``eta/(2*pi) * I / r``, about 60*I/r."""
    return ETA0 / (2 * math.pi) * i / r


def ripple(i: float, fs: float, c: float, duty: float, n: int, span: float = 1.0) -> float:
    """Volts of input-ripple harmonic ``n``: ``I*|sin(n*pi*D)|/(pi^2*n^2*fs*C)``, the highest
    over duties from ``duty`` to ``span`` times it."""
    s = max(abs(math.sin(n * math.pi * d)) for d in np.linspace(duty, span * duty, 401))
    return i * s / (math.pi ** 2 * n * n * fs * c)


def limits(out) -> None:
    out("## 1 limit lines")
    for (cls, dist), rows in sorted(CISPR32_RADIATED.items()):
        out(f"CISPR 32 class {cls} at {dist} m: " + ", ".join(
            f"{a}-{b} MHz {v} dBuV/m = {10 ** (v / 20):.1f} uV/m" for a, b, v in rows))
    for (cls, dist), rows in sorted(FCC_UV_M.items()):
        out(f"FCC 15.109 class {cls} at {dist} m: " + ", ".join(
            f"{a}-{b} MHz {v} uV/m = {db(v):.1f} dBuV/m" for a, b, v in rows))
    out(f"3 m to 10 m by 1/r: {db(10 / 3):.2f} dB")


def loop(out) -> None:
    out("\n## 2 differential-mode loop")
    k = loop_field(1.0, 1.0, 1.0, 1.0)
    out(f"free-space constant {k:.4e} V/m per Hz^2 m^2 A at 1 m; doubled by a ground "
        f"reflection {2 * k:.4e}")
    for r in (3.0, 10.0):
        x = 2 * math.pi * 30e6 * r / C0
        out(f"30 MHz at {r:g} m: kr = {x:.2f}; near-field correction of a small loop "
            f"{10 * math.log10(1 + 1 / x ** 2):+.2f} dB, of a short wire "
            f"{10 * math.log10(1 - 1 / x ** 2 + 1 / x ** 4):+.2f} dB")
    # electrical size: a uniform-current circle radiates J1(ka) where the formula has ka/2
    t = np.linspace(0, math.pi, 4001)

    def j1(x: float) -> float:
        return float(np.trapezoid(np.cos(t - x * np.sin(t)), t) / math.pi)

    for wanted in (1.0, 3.0):
        ka = next(x for x in np.arange(0.05, 3, 0.001) if db((x / 2) / j1(x)) >= wanted)
        out(f"loop formula reads {wanted:g} dB high at a perimeter of {ka:.2f} wavelengths")

    out("TI SNVA638A worked example (12 V to 3.3 V, 2 A, 12 mm2, 10 ns, 3 m):")
    f, area, r, duty = 35e6, 12e-6, 3.0, 3.3 / 12
    i_all = 2.0 * math.sqrt(duty)
    e_all = 2 * loop_field(f, area, i_all, r)
    out(f"  recipe A, the whole rms current {i_all:.2f} A at 35 MHz: {e_all * 1e6:.0f} uV/m "
        f"= {dbu(e_all):.1f} dBuV/m")
    from silkrein.analysis.analysis.rf_system import trapezoid_harmonic
    for what, pk in zip(("itself", "envelope"), trapezoid_harmonic(2.0, duty, 10e-9, 1e6, 35),
                        strict=True):
        i_h = pk / math.sqrt(2)
        e_h = 2 * loop_field(f, area, i_h, r)
        out(f"  recipe B, harmonic 35 of a 1 MHz trapezoid, {what} ({i_h * 1e3:.1f} mA rms): "
            f"{dbu(e_h):.1f} dBuV/m; A - B = {dbu(e_all) - dbu(e_h):.1f} dB")
    best = max((dbu(2 * loop_field(n * 1e6, area, trapezoid_harmonic(
        2.0, duty, 2e-9, 1e6, n)[1] / math.sqrt(2), r)), n) for n in range(30, 1001))
    out(f"  same loop with 2 ns edges, highest of the envelope from 30 MHz to 1 GHz: "
        f"{best[0]:.1f} dBuV/m at {best[1]} MHz, no ringing")

    out("TI SNVA638A section 6.3, measured against 20*log10(area):")
    a0, m0, v0 = AREA_ROWS[0]
    for a, m, v in AREA_ROWS[1:]:
        out(f"  {a0} to {a} mm2: formula {db(a / a0):+.1f} dB, measured margin change "
            f"{m0 - m:+.1f} dB, switch-node spike {db(v / v0):+.1f} dB")

    kh = 2 * math.pi * 200e6 / C0 * 0.25e-3
    rope = 2 * (3 + 4) * 2 * 0.25
    out(f"a plane 0.25 mm under a 3 x 4 mm loop at 200 MHz: image theory {db(kh):.0f} dB, TI's "
        f"perimeter model {db(rope / 12):.1f} dB ({rope:.0f} mm2), TI's measured board 4 dB")


def wire_model(length: float, feed: float, freqs, volts: float, r: float, *,
               radius: float = 1e-3, seg: float = 0.01):
    """Largest far field of a thin wire driven ``feed`` metres from one end.

    Harrington's point-matched mixed-potential method on equal segments.
    Returns ``(E, feed impedance, radiated / delivered power, largest current)`` per
    frequency; ``feed`` must be a whole number of segments.
    """
    n = round(length / seg)
    dz = length / n
    gx, gw = np.polynomial.legendre.leggauss(24)
    z = np.arange(1, n) * dz
    k0 = round(feed / dz) - 1
    th = np.linspace(0, math.pi, 721)
    rows = []
    for f in freqs:
        w, k = 2 * math.pi * f, 2 * math.pi * f / C0
        # split the source segment at its centre, where 1/R peaks
        d = np.arange(n + 1) * dz
        psi = np.zeros(n + 1, complex)
        for lo, hi in ((-dz / 2, 0.0), (0.0, dz / 2)):
            s = lo + (hi - lo) * (gx + 1) / 2
            rr = np.sqrt((d[:, None] - s) ** 2 + radius ** 2)
            psi += (np.exp(-1j * k * rr) / rr) @ gw * (hi - lo) / 2
        psi /= 4 * math.pi * dz
        i = np.arange(n - 1)
        m = np.abs(i[:, None] - i)
        zmat = (1j * w * MU0 * dz * dz * psi[m]
                + (2 * psi[m] - psi[m + 1] - psi[np.abs(m - 1)]) / (1j * w * EPS0))
        v = np.zeros(n - 1, complex)
        v[k0] = volts
        cur = np.linalg.solve(zmat, v)
        e = (ETA0 * k / (4 * math.pi * r) * np.sin(th)
             * np.abs(np.exp(1j * k * np.outer(np.cos(th), z)) @ cur) * dz)
        p_rad = np.trapezoid(e ** 2 / ETA0 * 2 * math.pi * r * r * np.sin(th), th)
        rows.append((float(e.max()), volts / cur[k0], float(p_rad / (volts * cur[k0].real)),
                     float(np.abs(cur).max())))
    return rows


def cable(out) -> None:
    out("\n## 3 common-mode current on a cable")
    for dist, limit in ((3.0, 40), (10.0, 30)):
        e = 10 ** (limit / 20) * 1e-6
        i_short = e / short_wire_field(30e6, 1.0, 1.0, dist)
        i_res = e / resonant_wire_field(1.0, dist)
        out(f"class B at {dist:g} m, 30 MHz ({limit} dBuV/m): 1 m short wire {i_short * 1e6:.1f} "
            f"uA; resonant wire {i_res * 1e6:.1f} uA; resonant with a full ground reflection "
            f"{i_res * 5e5:.1f} uA")
    e = 10 ** (47 / 20) * 1e-6
    out(f"class B at 3 m above 230 MHz (47 dBuV/m): resonant wire "
        f"{e / resonant_wire_field(1.0, 3.0) * 1e6:.1f} uA")
    out(f"short and resonant forms cross at {1 / (2 * math.pi):.2f} wavelengths")
    e_cm = short_wire_field(100e6, 1.0, 1.0, 3.0)
    e_dm = loop_field(100e6, 1e-3, 1.0, 3.0)
    out(f"per ampere at 100 MHz, 1 m cable against its own 1 mm wire pair: "
        f"{db(e_cm / e_dm):.0f} dB")

    f = np.array([140e6, 142e6, 143e6, 144e6, 146e6, 149.9e6])
    z = [row[1] for row in wire_model(1.0, 0.5, f, 1.0, 3.0)]
    at = min(range(len(f)), key=lambda j: abs(z[j].imag))
    out(f"check: a centre-fed 1 m wire resonates near {f[at] / 1e6:.0f} MHz with "
        f"{z[at].real:.0f} ohm; at half a wavelength {z[-1].real:.0f} + j{z[-1].imag:.0f} ohm")

    lengths = (0.5, 1.0, 1.5, 2.0)
    freqs = np.arange(30e6, 301e6, 5e6)
    rows = {c: wire_model(0.1 + c, 0.1, freqs, 1e-3, 3.0) for c in lengths}
    worst_balance = max(abs(x[2] - 1) for r in rows.values() for x in r)
    out(f"1 mV between a 0.1 m board and its cable, free space, 3 m; power balance within "
        f"{worst_balance * 100:.1f} %")
    level = np.array([[dbu(x[0]) for x in rows[c]] for c in lengths])
    for c, line in zip(lengths, level, strict=True):
        j = int(line.argmax())
        out(f"  cable {c:g} m: highest {line[j]:.1f} dBuV/m at {freqs[j] / 1e6:.0f} MHz, "
            f"lowest {line.min():.1f}")
    spread = level.max(0) - level.min(0)
    out(f"  at one frequency, the four lengths differ by {np.median(spread):.0f} dB (median) "
        f"and up to {spread.max():.0f} dB")
    over = level.max(0) - np.where(freqs < 230e6, 40, 47)
    j = int(over.argmax())
    v_lim = 1e-3 * 10 ** (-over[j] / 20)
    out(f"  smallest drive that reaches the class B line at 3 m: {v_lim * 1e3:.2f} mV, at "
        f"{freqs[j] / 1e6:.0f} MHz; a 10 mA return current makes it across "
        f"{v_lim / (2 * math.pi * freqs[j] * 10e-3) * 1e12:.0f} pH there")
    fine = np.array([x[0] for x in wire_model(1.1, 0.1, freqs, 1e-3, 3.0, seg=0.005)])
    coarse = np.array([x[0] for x in rows[1.0]])
    out(f"  half the segment length moves the 1 m case by at most "
        f"{np.abs(20 * np.log10(fine / coarse)).max():.1f} dB")
    bound = [dbu(resonant_wire_field(x[3], 3.0)) - dbu(x[0]) for r in rows.values() for x in r]
    out(f"  60*I/r with I the largest current on the wire, minus the solved field: "
        f"{min(bound):+.1f} to {max(bound):+.1f} dB")
    for name, band, limit in (("30 to 230 MHz", freqs < 230e6, 40),
                              ("230 to 300 MHz", freqs >= 230e6, 47)):
        low = [min(b for b, ok in zip((dbu(resonant_wire_field(x[3], 3.0)) - dbu(x[0])
                                       for x in rows[c]), band, strict=True) if ok)
               for c in lengths]
        flat = 10 ** (limit / 20) * 1e-6 / resonant_wire_field(1.0, 3.0) * 1e6
        out(f"  {name}: lowest of that by cable length " + ", ".join(
            f"{c:g} m {b:+.1f}" for c, b in zip(lengths, low, strict=True))
            + f" dB; the free-space budget at 3 m falls from {flat:.1f} to "
            f"{flat * 10 ** (min(low) / 20):.1f} uA")


def dm_conducted(out) -> None:
    out("\n## 4 conducted, differential mode: I*sin(n*pi*D)/(pi^2*n^2*fs*C), dBuV peak")
    errors, spans, beyond = [], [], []
    for name, b in DM_BOARDS.items():
        duty = b["vout"] / b["vin"]
        for n, read in b["read"].items():
            v = ripple(b["i"], b["fs"], b["c"], duty, n)
            err = dbu(v) - read
            if n <= 7:
                errors.append(err)
                spans.append(dbu(ripple(b["i"], b["fs"], b["c"], duty, n, DUTY_SPAN)) - read)
            else:
                beyond.append(err)
            out(f"  {name} harmonic {n} ({n * b['fs'] / 1e6:.2f} MHz): formula {dbu(v):.1f}, "
                f"measured {read:.1f}, error {err:+.1f} dB")
        for n, floor in b.get("floor", {}).items():
            v = dbu(ripple(b["i"], b["fs"], b["c"], duty, n))
            out(f"  {name} harmonic {n} ({n * b['fs'] / 1e6:.2f} MHz): formula {v:.1f}, no peak "
                f"above the trace's {floor:.0f}, error more than {v - floor:+.0f} dB")
    out(f"harmonics 1-7, {len(errors)} points: {min(errors):+.1f} to {max(errors):+.1f} dB, "
        f"mean {np.mean(errors):+.1f}, rms {math.sqrt(np.mean(np.square(errors))):.1f}")
    out(f"harmonics 9-12, {len(beyond)} points: {min(beyond):+.1f} to {max(beyond):+.1f} dB")
    out(f"both boards have D = {3.3 / 30:.2f}; the scan's own null is at harmonic 8, which is "
        f"D = {1 / 8:.3f}, {30 / 3.3 / 8:.2f} times VOUT/VIN")
    out(f"highest over D to {DUTY_SPAN} D, harmonics 1-7: {min(spans):+.1f} to {max(spans):+.1f} dB")
    case = {"i": 2.0, "fs": 500e3, "c": 20e-6}
    out("nulls: 2 A, 500 kHz, 20 uF, class B average limit at 1 MHz 46 dBuV")
    out("  harmonic 2: " + ", ".join(
        f"D = {d:.2f} {dbu(ripple(**case, duty=d, n=2)):.1f}" if d != 0.5 else "D = 0.50 none"
        for d in (0.5, 0.51, 0.52, 0.55))
        + f"; highest over D = 0.50 to {0.5 * DUTY_SPAN:.3f}: "
        f"{dbu(ripple(**case, duty=0.5, n=2, span=DUTY_SPAN)):.1f} dBuV")
    lo, hi = (dbu(ripple(**case, duty=3.3 / 5 * k, n=3)) for k in (1.0, 1.08))
    out(f"  5 V to 3.3 V, harmonic 3: {lo:.1f} dBuV, and {hi:.1f} with 8 % more duty "
        f"({hi - lo:+.1f} dB)")
    out(f"left out of that formula: LISN split and peak to rms {db(0.5 / math.sqrt(2)):.1f} dB; "
        f"half the capacitance lost to DC bias {db(2):+.1f} dB, two thirds lost {db(3):+.1f} dB")


def cm_conducted(out) -> None:
    out("\n## 5 conducted, common mode from the switching node: V = 25 ohm * 2*pi*f*C*Vn")
    from silkrein.analysis.analysis.rf_system import trapezoid_harmonic
    area = 100e-6
    c_wall = {d: EPS0 * area / (d * 1e-3) for d in (5, 50)}
    c_disc = 8 * EPS0 * math.sqrt(area / math.pi)
    out(f"stray capacitance of 100 mm2 of copper: {c_wall[50] * 1e12:.3f} pF to a wall at 50 mm, "
        f"{c_wall[5] * 1e12:.3f} pF at 5 mm (parallel plate), {c_disc * 1e12:.2f} pF alone in "
        "space (disc), less over a ground plane")
    for c in (0.01e-12, 0.1e-12, 1e-12):
        pk = trapezoid_harmonic(12.0, 0.275, 10e-9, 1e6, 5)[0]
        v = 25 * 2 * math.pi * 5e6 * c * pk / math.sqrt(2)
        out(f"  12 V, 1 MHz, harmonic 5, C = {c * 1e12:g} pF: {dbu(v):.1f} dBuV "
            "(class B average limit at 5 MHz: 46)")


def ringing(out) -> None:
    out("\n## 6 ringing of the hot loop: f = 1/(2*pi*sqrt(L*C))")
    from silkrein.analysis.analysis.ac_pdn import mounting_loop_inductance
    cap = 150e-12
    for h, label in ((0.1, "4-layer, 0.1 mm"), (0.2, "4-layer, 0.2 mm"), (1.5, "2-layer, 1.5 mm")):
        for w in (0.3, 2.0):
            ind = mounting_loop_inductance(2.0, 1.0, plane_depth_mm=h, trace_width_mm=w)
            f = 1 / (2 * math.pi * math.sqrt(ind * cap))
            out(f"  3 mm run {w} mm wide, plane {label}: {ind * 1e9:.2f} nH, "
                f"with 150 pF {f / 1e6:.0f} MHz")
    out(f"frequency error from a factor 2 in L or C: {100 * (math.sqrt(2) - 1):.0f} %")


def clock(out) -> None:
    out("\n## 7 a 50 MHz, 3.3 V, 1 ns clock on 100 mm of microstrip, 0.2 mm over its plane")
    from silkrein.analysis.analysis.rf_system import trapezoid_harmonic
    f0, z0, c_line, c_in = 50e6, 50.0, 12e-12, 5e-12
    for n in (1, 3, 5):
        pk = trapezoid_harmonic(3.3, 0.5, 1e-9, f0, n)[0]
        v, f = pk / math.sqrt(2), n * f0
        i_cap = v * 2 * math.pi * f * (c_line + c_in)
        i_line = v / z0
        area = 2 * 0.2e-3 * 100e-3
        lo, hi = (dbu(2 * loop_field(f, area, i, 3.0)) for i in sorted((i_cap, i_line)))
        out(f"  harmonic {n}: current {min(i_cap, i_line) * 1e3:.1f} to "
            f"{max(i_cap, i_line) * 1e3:.1f} mA by load alone ({hi - lo:.1f} dB); trace-and-image "
            f"loop {lo:.0f} to {hi:.0f} dBuV/m at 3 m; perimeter "
            f"{2 * (100e-3 + 0.4e-3) * f / C0:.2f} wavelengths")
    d = 10.0
    for w in (0.5, 2.0):
        out(f"  a {w} mm slot with a {d:g} mm detour adds {w * d:.0f} mm2 to the {2 * 0.2 * 100:.0f} "
            f"mm2 loop: {db(1 + w * d / (2 * 0.2 * 100)):+.1f} dB by the area model")
    out(f"  one more unknown, a gated clock: 50 % on-time {db(0.5):.0f} dB average, 0 dB peak")


def field_solver(out) -> None:
    out("\n## 9 air the repo's far-field solve needs on each side of the board")
    from silkrein.em.openems.farfield import min_air_margin_mm
    out("  " + ", ".join(f"{f} MHz {min_air_margin_mm(f * 1e6):.0f} mm"
                         for f in (30, 100, 230, 1000)))


def board(out) -> None:
    out("\n## 8 what the repo reads from a board file today (solar_charger)")
    from silkrein.analysis.analysis.annotate import classify_signal_subtype
    from silkrein.analysis.analysis.pdn_reference_plane import (
        analyze_reference_plane_continuity,
        find_reference_plane_crossings,
    )
    from silkrein.core.analysis.board_stackup import resolve_board_stackup
    from silkrein.core.analysis.pdn_parse import _parse_pcb
    pcb = ROOT / "solar_charger" / "solar_charger.kicad_pcb"
    names = sorted({n for n in _parse_pcb(pcb)["net_names"].values() if n})
    clocks = [n for n in names if classify_signal_subtype(n) == "clock"]
    spi = [n for n in names if classify_signal_subtype(n) == "spi"]
    out(f"  {len(names)} nets; named like a clock: {len(clocks)} {clocks}; like SPI: {len(spi)}")
    r = find_reference_plane_crossings(pcb)
    sev = [c["severity"] for c in r["crossings"]]
    out(f"  reference-plane crossings: {len(sev)} (high {sev.count('high')}, medium "
        f"{sev.count('medium')}, low {sev.count('low')}) on "
        f"{len({c['net'] for c in r['crossings']})} of {r['checked_nets']} nets")
    cont = analyze_reference_plane_continuity(pcb, spi)
    cov = [n["coverage"] for n in cont["nets"] if n["coverage"] is not None]
    out(f"  plane under the SPI nets ({cont['geometry_source']}): "
        f"{min(cov):.2f} to {max(cov):.2f} of {len(cov)} routed nets")
    st = resolve_board_stackup(pcb)
    out(f"  stackup source: {st.source}")
    out("  not in the file: any clock frequency, edge time, load current, cable or enclosure")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="compare with results.txt")
    args = ap.parse_args()
    lines: list[str] = []
    for part in (limits, loop, cable, dm_conducted, cm_conducted, ringing, clock, board,
                 field_solver):
        part(lines.append)
    text = "\n".join(lines) + "\n"
    if not args.check:
        sys.stdout.write(text)
        return 0
    same = text == (HERE / "results.txt").read_text(encoding="utf-8")
    sys.stdout.write("results.txt matches\n" if same else "results.txt DIFFERS\n")
    return 0 if same else 1


if __name__ == "__main__":
    raise SystemExit(main())
