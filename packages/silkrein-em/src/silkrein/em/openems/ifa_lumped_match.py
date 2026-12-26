"""SR-2415 — a lumped L-match at the feed, the IFA's second match knob.

Three of the six SR-2184 briefs stop at a match the tap cannot reach (SR-2362
round 2, §4.2): brief B's 5.5 GHz arm on 1.0 mm FR4 sits at R ≈ 100 Ω,
X ≈ 0 at its dip, and the one tap step from there lands in the 5 Ω shorted-
stub mode (SR-2321). The arm sets *where* the dip is, the tap sets R along a
sin² law whose window on a 5 mm arm is narrower than one step, and the height
(SR-2272) moves X, which is already zero. Nothing moves R from 100 to 50 Ω. Two
0402 parts do.

**What this module computes, and from what.** An ideal lumped element at a
one-port's reference plane is a circuit operation on the measured impedance —
``Z_in(f)`` is the cascade of the network onto ``Z_port(f)``, no mesh
involved — which is how SR-2251 grades the chip rig's tee and why
:func:`~.chip_matching.cascade_input_impedance` is reused here rather than
re-derived. The network itself comes from the SR-95 synthesizer
(:func:`~kicad_mcp.authoring.matching_network.synthesize_matching_network`,
topology ``l``): every exact L solution for ``Z(f0)`` → 50 Ω (one or two
orientations, two signs each, E24-snapped), each cascaded over the WHOLE
retained sweep (``resonance.band_trace``, which :func:`~.ifa_tune.tune_ifa`
keeps since SR-2415) and graded with :func:`~.ifa_coverage.band_coverage` at
the brief's bar. The pick is the buildable network that covers the most band,
then the shallowest worst point. All of it is arithmetic on a sweep the tune
already paid for — no solve.

**Why the elements are at the port and not in the field solution.** SR-2251
tried openEMS lumped elements in the FDTD and measured a 3.1 nH element
reading as a wire (+3.6 Ω for the asked +48) on 0.30 mm cells and going
non-passive on 0.04 mm ones (:mod:`.chip_matching`). So ``verify_match``
re-solves the kept geometry once on the verdict mesh and cascades the network
on THAT sweep: what is verified is the swept impedance the arithmetic stood
on, graded with the SR-767 gate's rules (:func:`~.antenna_gate.antenna_verdict`),
and the gap between the two is reported, not assumed. The board emitted with
the parts (:func:`match_footprints`) puts the series element's antenna pad ON
the port plane, so the gate's one-port measurement is of the same reference
plane the cascade assumes, and the pads behind it are isolated from the
measured structure by the series gap.

Caveat carried in every block: ideal elements (no ESR, no SRF, no pad
parasitics) unless ``parts_model="typical_0402"``, which picks the pair through
real parts and grades it with them (#150, :mod:`.ifa_match_search`); a network
has its own resonance (the matched ``f_res`` is tracked at the antenna's, SR-2251).
"""
from __future__ import annotations

import itertools
import math

import numpy as np
from silkrein.core import sexpr
from silkrein.core.analysis.pdn_parse import _net_tables

from . import ifa_match_search as real_search
from .chip_matching import cascade_input_impedance
from .ifa_coverage import band_coverage

__all__ = [
    "BUILDABLE_0402",
    "MATCH_PROPERTY",
    "apply_lumped_match",
    "board_match_findings",
    "gate_match_view",
    "grade_network_on_sweep",
    "l_match_candidates",
    "lumped_match_block",
    "match_footprints",
    "match_network_from_board",
    "match_robustness",
    "real_part_kw",
    "sweep_of",
    "verify_lumped_match",
]

#: What a stock 0402 catalog holds (Murata GJM / LQW class): outside this a
#: value is a custom part, and the candidate is ranked behind every buildable
#: one rather than refused — the agent may have a different catalog.
BUILDABLE_0402 = {"C": (0.2e-12, 100e-12), "L": (0.5e-9, 120e-9)}
_E_SERIES = "E24"
#: The −10 dB window of a 50 Ω port, the R band the tap is asked to reach.
MATCH_WINDOW_OHM = (25.97, 96.25)
#: Footprint property that marks a part as this antenna's match network; the
#: gate reads it back (:func:`match_network_from_board`).
MATCH_PROPERTY = "Antenna_Match_Of"
#: ``kicad_mcp:`` and not ``Inductor_SMD:`` / ``Capacitor_SMD:`` (SR-2527): the
#: pads below are this module's simplified land pattern, and a board that
#: names KiCad's library footprint while carrying different copper gets one
#: ``lib_footprint_mismatch`` per part from DRC (``pcb_writer`` convention).
_FOOTPRINT = {"L": "kicad_mcp:L_0402_1005Metric",
              "C": "kicad_mcp:C_0402_1005Metric"}
#: SR-2625: how far the tuner's sweep is shifted in frequency to test a match
#: before the board carries it, and how much of its predicted coverage must
#: survive. The tuner and the gate are different rigs and disagree on f_res by
#: a few percent (E, round 5: 856 vs 902 MHz bare; ``mesh_bias`` measured 3.9 %).
#: Measured on the six matches rounds 4-5 emitted, worst coverage within ±3 %
#: as a share of the nominal: E 0.06 (the gate then read 0 % against a 100 %
#: prediction), B 0.95 / 0.79, C 0.85 / 0.85, D 0.93.
ROBUST_SHIFT_PCT = 3.0
ROBUST_KEEP_FRAC = 0.5
#: SR-2763: the other half of the tuner↔gate difference is IMPEDANCE at a fixed
#: frequency. Round 6 D: bare coverage agreed to 1.2 points, Z(f0) differed by
#: 0.9 - 4.1j Ω, and the 13 → 50 Ω match amplified it: 63.4 % predicted, 44.5 %
#: on the gate (bare 45.0). That offset added to the tuner sweep reproduces
#: 40.9 %. So the coverage GAIN over bare is re-graded with a constant complex
#: error of this radius added to the whole sweep, in this many directions; a
#: match whose worst gain is not positive does not reliably buy band. Fitted
#: on the seven distinct matched boards of rounds 5-7 — worst gain at 2.5 Ω:
#: round 6 D -3.5 points (gate -0.5), round 5 C +1.4 (gate +3.8), round 6 C
#: +5.2 (gate +10.9), B +100 (gate +64); 3 Ω would cut round 5 C to +0.5.
ROBUST_Z_OHM = 2.5
ROBUST_Z_DIRECTIONS = 12
#: #513: a bare port that nearly meets the bar covers the whole band somewhere
#: on that ring, so the worst gain is 0 however good the match is (round 10 E:
#: bare 93.9 %, refused by the gate at 93.2 % / -9.88 dB; matched 100 % on the
#: whole ring, worst -19.14 dB). ``holds_bar`` and not ``bare_meets_bar`` keeps
#: such a match (:func:`_gain_refused`). Bare is read by coverage, not by
#: ``margin_db``: E's worst in-band SAMPLE is 0.04 dB inside the bar while the
#: interpolated edge leaves 6 % of the band out.
#: #114: the same ±2.5 Ω ring also says whether a prediction that MEETS the bar
#: has room for that error (``thin_margin``). It is not a dB floor: the tuner →
#: gate gap in the worst point is signed, and on the six distinct boards whose
#: matched prediction met the bar and was graded (rounds 4-9) it is
#: +0.94 / +0.63 / +0.55 dB (gate worse: C r9, r6, r8) and
#: +0.15 / -0.80 / -1.26 dB (B r9, r4, r5-8). A 1.0 dB floor flags the refused
#: board (C r9, margin 0.57) AND one that passed (B r4, margin 0.48). The ring
#: flags only C r9: worst point -5.94 dB at a -6 bar, against -10.00 at -10 for
#: B r4 (no slack: n = 6, one refusal). It warns and never refuses, because the
#: bare antenna covered less of the band on every one of them.

#: #636: how far a part's Value may sit from the emitter's own record of it and
#: still be the same part. :func:`label_of` writes three digits, which moves a
#: value by 0.5 % at most; the nearest two stock parts are 1 % apart.
VALUE_TOL_FRAC = 0.006
_PAD = 0.6          # 0402 pad, square
_PITCH = 1.0        # pad-centre pitch
_CAVEAT = ("ideal lumped elements (no ESR, no SRF, no pad parasitics) at the "
           "one-port reference plane — the feed port — cascaded on the retained "
           "swept impedance; a network has its own resonance, so the matched "
           "f_res is the feature nearest the antenna's own")
_CAVEAT_REAL = ("{model} parts (ESR, SRF, a pad C at every node, the shunt part's via) at the "
                "one-port reference plane — the feed port — cascaded on the retained swept "
                "impedance; the antenna-side pads may already be in the FDTD copper, so "
                "they are an upper bound")


# ---------------------------------------------------------------------------
# the sweep and the arithmetic
# ---------------------------------------------------------------------------

def sweep_of(resonance: dict | None) -> tuple | None:
    """``(f_hz, z_ohm)`` arrays from a solve's retained ``band_trace``, or
    ``None`` for a result recorded without one (pre-SR-2415, or a stub)."""
    tr = (resonance or {}).get("band_trace") or {}
    if not all(tr.get(k) for k in ("f_hz", "re_z_ohm", "im_z_ohm")):
        return None
    f = np.asarray(tr["f_hz"], dtype=float)
    z = (np.asarray(tr["re_z_ohm"], dtype=float)
         + 1j * np.asarray(tr["im_z_ohm"], dtype=float))
    if f.size < 3 or f.size != z.size:
        return None
    return f, z


def _s11_db(z: np.ndarray, z0: float) -> np.ndarray:
    g = (z - z0) / (z + z0)
    with np.errstate(divide="ignore"):
        return 20.0 * np.log10(np.maximum(np.abs(g), 1e-12))


def label_of(kind: str, value_si: float) -> str:
    """BOM-style value: ``3.3nH`` / ``0.56pF``."""
    if kind == "C":
        return f"{value_si * 1e12:.3g}pF"
    return f"{value_si * 1e9:.3g}nH"


def grade_network_on_sweep(f_hz, z_ohm, elements: list, *, f0_hz: float,
                           band_hz: tuple | list | None, bar_db: float,
                           z0: float = 50.0, rig=None) -> dict:
    """Cascade ``elements`` (source → antenna) onto the swept ``z_ohm`` and
    read the figures a brief asks for: |S11| at f0, the band's coverage at the
    bar, the window at the bar around f0, the matched ``Z(f0)``. Pure
    arithmetic; ``elements=[]`` grades the bare port. ``rig``
    (:func:`.ifa_match_search.parts_rig`, #150) cascades real parts instead of
    ideal ones and adds ``delivered``, the power that reaches the antenna."""
    f = np.asarray(f_hz, dtype=float)
    z = np.asarray(z_ohm, dtype=complex)
    run = real_search.cascade_parts(f, z, elements, rig) if rig else None
    zm = (z if not elements else run["z_in_ohm"] if run
          else cascade_input_impedance(f, z, elements))
    s = _s11_db(zm, z0)
    k0 = int(np.argmin(np.abs(f - f0_hz)))
    cov = band_coverage(f, s, bar_db=bar_db,
                        band_hz=list(band_hz) if band_hz else None, f0_hz=f0_hz)
    edges = cov.get("edges_at_bar_hz")
    graded = (cov.get("worst_db") if band_hz is not None else None)
    if graded is None:
        graded = float(s[k0])
    return {
        "s11_at_f0_db": round(float(s[k0]), 2),
        "z_at_f0_ohm": [round(float(zm[k0].real), 2), round(float(zm[k0].imag), 2)],
        "covered_frac": cov.get("covered_frac"),
        "worst_db": cov.get("worst_db"),
        "worst_f_hz": cov.get("worst_f_hz"),
        # #114: dB inside the bar (negative: short of it), over the band, or
        # at f0 on a brief that declares none.
        "margin_db": round(bar_db - float(graded), 2),
        "min_db": cov.get("min_db"),
        "f_min_hz": cov.get("f_min_hz"),
        "window_hz": edges,
        "window_width_hz": cov.get("bandwidth_at_bar_hz"),
        "uncovered_spans_hz": cov.get("uncovered_spans_hz"),
        "coverage": cov,
        "s11_db": s,
        "z_in_ohm": zm,
        **({"delivered": real_search.delivered_figures(
            f, run, f0_hz=f0_hz, band_hz=band_hz, bar_db=bar_db)} if run else {}),
    }


def _summary(g: dict) -> dict:
    return {k: g[k] for k in ("s11_at_f0_db", "z_at_f0_ohm", "covered_frac",
                              "worst_db", "worst_f_hz", "margin_db",
                              "min_db", "f_min_hz",
                              "window_hz", "window_width_hz",
                              "uncovered_spans_hz", "delivered") if k in g}


def _served_frac(g: dict) -> float | None:
    """The share of the band a network serves: of power delivered at the bar
    with real parts (#150: |S11| alone credits a lossy one), else at the bar."""
    return (g.get("delivered") or g)["covered_frac"]


def _buildable(elements: list) -> bool:
    return all(BUILDABLE_0402[e["kind"]][0] <= e["value_si"] <= BUILDABLE_0402[e["kind"]][1]
               for e in elements)


def _rank_key(c: dict) -> tuple:
    cf = c["matched"]["covered_frac"]
    return (0 if c["buildable"] else 1,
            -(cf if cf is not None else 0.0),
            c["matched"]["worst_db"] if c["matched"]["worst_db"] is not None else 0.0,
            -(c["matched"]["window_width_hz"] or 0.0),
            c["matched"]["s11_at_f0_db"])


def l_match_candidates(f_hz, z_ohm, *, f0_hz: float, band_hz=None,
                       bar_db: float = -10.0, z0: float = 50.0,
                       e_series: str = _E_SERIES, rig=None) -> dict:
    """Every exact L network for ``Z(f0)`` → ``z0`` from the SR-95 synthesizer,
    each cascaded over the real sweep and graded. Returns ``{ok, candidates,
    z_at_f0_ohm, error}`` with ``candidates`` ranked buildable first, then
    most band covered, then shallowest worst point. With ``rig`` (#150) each is
    the best real-part network near one of those, ranked on delivered power."""
    from silkrein.analysis.authoring.matching_network import synthesize_matching_network
    f = np.asarray(f_hz, dtype=float)
    z = np.asarray(z_ohm, dtype=complex)
    k0 = int(np.argmin(np.abs(f - f0_hz)))
    r, x = float(z[k0].real), float(z[k0].imag)
    out: dict = {"ok": False, "candidates": [], "z_at_f0_ohm": [round(r, 2), round(x, 2)],
                 "e_series": e_series}
    if not r > 0:
        out["error"] = f"Re Z(f0) = {r:.3g} Ω is not positive — nothing to match"
        return out
    try:
        syn = synthesize_matching_network({
            "frequency_hz": f0_hz, "source": z0, "load": {"r": r, "x": x},
            "topology": "l", "e_series": e_series})
    except ValueError as exc:
        out["error"] = str(exc)
        return out
    if syn.get("already_matched"):
        out["error"] = "already matched at f0 — no L section needed"
        return out
    q_loaded = math.sqrt(max(r, z0) / min(r, z0) - 1.0) if r != z0 else 0.0
    cands = []
    for sol in syn.get("solutions") or []:
        els = [{"role": s["position"], "kind": s["kind"],
                "value_si": float(s["value_si"]),
                "exact_si": float(s.get("exact_si", s["value_si"])),
                "label": label_of(s["kind"], float(s["value_si"]))}
               for s in sol["sections"]]
        g = grade_network_on_sweep(f, z, els, f0_hz=f0_hz, band_hz=band_hz,
                                   bar_db=bar_db, z0=z0)
        cands.append({
            "topology": "l",
            "character": sol["character"],
            # Where the shunt sits: across the antenna (series element at the
            # port) or across the source (series element at the antenna).
            "orientation": ("shunt_at_antenna" if els and els[0]["role"] == "series"
                            else "shunt_at_source"),
            "elements": els,
            "buildable_0402": _buildable(els),
            "buildable": _buildable(els),
            "matched": _summary(g),
            # The network's own figures on a CONSTANT Z(f0) load — the
            # bandwidth cost a loaded Q implies, before the antenna's own
            # dispersion is added to it.
            "network": {
                "q_loaded": round(q_loaded, 3),
                "return_loss_db_at_f0_constant_load": sol["verification"]["return_loss_db_at_f0"],
                "bw_10db_frac_constant_load": sol["verification"]["bandwidth_10db_rl_fractional"],
            },
        })
    cands.sort(key=_rank_key)
    if rig and cands:
        ask = {"f0_hz": f0_hz, "band_hz": band_hz, "bar_db": bar_db}
        out["ideal_pick"] = cands[0]
        cands = real_search.neighbourhood_picks(
            f, z, cands, rig=rig, ask=ask, buildable=_buildable,
            grade=lambda els: _summary(grade_network_on_sweep(f, z, els, z0=z0, rig=rig, **ask)))
    out.update({"ok": bool(cands), "candidates": cands})
    if not cands:
        out["error"] = "the synthesizer returned no realizable L section"
    return out


def match_robustness(f_hz, z_ohm, elements: list, *, f0_hz: float, band_hz,
                     bar_db: float, z0: float = 50.0,
                     shift_pct: float = ROBUST_SHIFT_PCT,
                     keep_frac: float = ROBUST_KEEP_FRAC, rig=None) -> dict | None:
    """SR-2625: the picked network graded on the sweep shifted by −shift…+shift %
    in frequency (``Z(f) → Z(f / (1 + d))``), the scale on which the gate's
    antenna differs from the tuner's. ``fragile`` when the worst coverage in
    that range keeps under ``keep_frac`` of the nominal: a high-Q match fitted
    to a sweep the gate will not reproduce. ``None`` without a band to cover."""
    if band_hz is None:
        return None
    f = np.asarray(f_hz, dtype=float)
    z = np.asarray(z_ohm, dtype=complex)
    rows = []
    for d in np.linspace(-shift_pct, shift_pct, 7) / 100.0:
        fs = f / (1.0 + d)
        zs = np.interp(fs, f, z.real) + 1j * np.interp(fs, f, z.imag)
        g = grade_network_on_sweep(f, zs, elements, f0_hz=f0_hz, band_hz=band_hz,
                                   bar_db=bar_db, z0=z0, rig=rig)
        rows.append({"shift_pct": round(float(d * 100), 2),
                     "covered_frac": g["covered_frac"], "worst_db": g["worst_db"]})
    nominal = next(r["covered_frac"] for r in rows if r["shift_pct"] == 0.0) or 0.0
    floor = min((r["covered_frac"] or 0.0) for r in rows)
    fragile = nominal > 0 and floor < keep_frac * nominal
    return {"shift_pct": shift_pct, "keep_frac": keep_frac, "by_shift": rows,
            "covered_frac_min": round(floor, 4), "nominal_covered_frac": nominal,
            "fragile": bool(fragile),
            **gain_under_z_error(f, z, elements, f0_hz=f0_hz, band_hz=band_hz,
                                 bar_db=bar_db, z0=z0, rig=rig)}


def gain_under_z_error(f, z, elements: list, *, f0_hz: float, band_hz, bar_db: float,
                       z0: float = 50.0, radius_ohm: float = ROBUST_Z_OHM,
                       n_dir: int = ROBUST_Z_DIRECTIONS, rig=None) -> dict:
    """SR-2763: the coverage the match buys over bare (matched − bare
    ``covered_frac``) with ``radius_ohm·e^{jθ}`` added to the whole sweep, at
    ``n_dir`` angles; ``gain_holds`` is the worst of them staying positive.
    ``holds_bar`` (#513): the matched port covers the whole band at the bar, on
    the sweep as solved and at every ring point; ``bare_meets_bar``: the bare
    port covers it on the sweep as solved.
    ``worst_db_min`` / ``margin_db_min`` (#114) are the shallowest matched
    worst point of the same ring and what it leaves inside the bar. With ``rig``
    the gain is counted on delivered power (:func:`_served_frac`)."""
    def graded(zz):
        b = grade_network_on_sweep(f, zz, [], f0_hz=f0_hz, band_hz=band_hz,
                                   bar_db=bar_db, z0=z0)
        m = grade_network_on_sweep(f, zz, elements, f0_hz=f0_hz, band_hz=band_hz,
                                   bar_db=bar_db, z0=z0, rig=rig)
        return ((_served_frac(m) or 0.0) - (b["covered_frac"] or 0.0), m, b)
    nominal, m0, b0 = graded(z)
    ring = [graded(z + radius_ohm * np.exp(2j * np.pi * k / n_dir))
            for k in range(n_dir)]
    worst = min(g for g, _, _ in ring)
    thin = min((m for _, m, _ in ring), key=lambda m: m["margin_db"])
    return {"z_error_ohm": radius_ohm, "gain_nominal": round(nominal, 4),
            "gain_min": round(worst, 4), "gain_holds": bool(worst > 0),
            "holds_bar": all(bool(m["coverage"].get("covered"))
                             for m in (m0, *(m for _, m, _ in ring))),
            "bare_meets_bar": bool(b0["coverage"].get("covered")),
            "worst_db_min": thin["worst_db"], "margin_db_min": thin["margin_db"]}


def _gain_refused(rb: dict | None) -> bool:
    """The gain over bare does not survive the impedance ring (SR-2763) and
    nothing excuses it. #513's excuse: the match meets the bar over the whole
    ring and the bare port misses it as solved, so a worst gain of 0 says only
    that some error would have rescued bare too."""
    if not rb or rb.get("gain_holds") is not False:
        return False
    return not (rb.get("holds_bar") and rb.get("bare_meets_bar") is False)


def _margin_text(margin_db: float) -> str:
    return (f"{margin_db:.2f} dB inside the bar" if margin_db >= 0
            else f"{-margin_db:.2f} dB short of the bar")


def _thin_margin(matched: dict, rb: dict | None) -> bool:
    """#114: the prediction meets the bar, and the tuner↔gate impedance error
    alone takes its worst point back below it. False without a band (no ring)."""
    return bool(rb and matched["margin_db"] >= 0 > rb["margin_db_min"])


def _thin_note(block: dict) -> str:
    """The THIN MARGIN sentence, for a match ``emit_match`` would emit."""
    if not block.get("thin_margin") or emit_refusal(block):
        return ""
    rb = block["robustness"]
    return (f". THIN MARGIN: a ±{rb['z_error_ohm']:g} Ω error in Z — the scale "
            f"the gate's impedance differs from the tuner's — takes the worst "
            f"point to {rb['worst_db_min']:+.2f} dB, "
            f"{_margin_text(rb['margin_db_min'])}, so the gate may refuse this "
            f"board; emit_match still emits it (bare covers less)")


def _residual(resonance: dict | None, bare: dict, *, x_tol_ohm: float) -> str:
    """What the tap and the height left behind, read AT THE DIP the way the
    tuner's own observables are (``r_at_res_ohm``, ``x_at_res_ohm``), falling
    back to Z(f0) on a record without them: ``R`` (X within tolerance, R
    outside the −10 dB window — B's case), ``X``, ``R+X`` or ``band`` (both
    inside the window at the dip; the band is wider than the antenna)."""
    res = resonance or {}
    r0, x0 = bare["z_at_f0_ohm"]
    r = float(res.get("r_at_res_ohm") if res.get("r_at_res_ohm") is not None else r0)
    x = float(res.get("x_at_res_ohm") if res.get("x_at_res_ohm") is not None else x0)
    lo, hi = MATCH_WINDOW_OHM
    if abs(x) > x_tol_ohm and lo <= r <= hi:
        return "X"
    if abs(x) <= x_tol_ohm and not (lo <= r <= hi):
        return "R"
    if abs(x) > x_tol_ohm:
        return "R+X"
    return "band"


def _tuner_real_part(f, z, elements: list, *, f0_hz: float, band_hz, bar_db: float,
                     z0: float, stack: tuple, model: str, ideal_pick: dict) -> dict:
    """#82: the pick graded with real parts beside the ideal grade, on the
    tuner's sweep. "Passes" here is the objective: the band covered at the bar,
    or the bar met at f0 without a band. ``ideal_pick`` (#150) is what the ideal
    ranking would have taken, with the same two grades."""
    from .ifa_real_part import real_part_report

    def judge(zin):
        g = grade_network_on_sweep(f, zin, [], f0_hz=f0_hz, band_hz=band_hz,
                                   bar_db=bar_db, z0=z0)
        ok = (g["coverage"].get("covered") if band_hz is not None
              else g["s11_at_f0_db"] <= bar_db)
        return {**g, "passed": bool(ok)}

    def report(els):
        return real_part_report(f, z, els, f0_hz=f0_hz, band_hz=band_hz, stack=stack,
                                judge=judge, ideal=judge(cascade_input_impedance(f, z, els)),
                                z_tol_ohm=None, model=model, mode=_PICKED_MODE)
    was = report(ideal_pick["elements"])
    return {**report(elements), "ideal_pick": {
        "elements": [e["label"] for e in ideal_pick["elements"]],
        **{k: was[k] for k in ("ideal", "typical", "loss_db_max_in_band")}}}


#: What reads the typical grade on a tune (#150), against the gate's report-only.
_PICKED_MODE = ("the pick, `matched`, `robustness` and emit_match read the typical grade "
                "of a tune; the gate's `passed` grades ideal parts")


def _sensitive_note(rp: dict | None) -> str:
    if not (rp or {}).get("sensitive"):
        return ""
    return f". REAL-PART SENSITIVE ({rp['parts_model']}): " + "; ".join(rp["triggers"])


def _parts_note(pick: dict) -> str:
    """What the parts cost and how to order them (#150)."""
    out = ""
    if d := pick.get("delivered"):
        at = (f"{d['worst_db']:+.2f} dB of the source's power reaches the antenna at the worst "
              f"point of the band" if d["worst_db"] is not None else
              f"{d['at_f0_db']:+.2f} dB of the source's power reaches the antenna at f0")
        out = f". With real parts {at}; the two parts keep {d['loss_db_max_in_band']:.2f} dB"
    return out + "".join(f". ORDERING: {n}" for e in pick["elements"]
                         if (n := real_search.stock_note(e["kind"], float(e["value_si"]))))


def _loses_coverage(matched: dict, bare: dict, *, band_hz) -> bool:
    """SR-2775: the match serves less of the band than the bare antenna, however
    deep f0 goes. With real parts (#150) it is judged on the power delivered,
    and one that adds none is no better: without a band, at f0."""
    if band_hz is None:
        d = matched.get("delivered")
        lost = 10.0 * math.log10(max(1.0 - 10.0 ** (bare["s11_at_f0_db"] / 10.0), 1e-6))
        return bool(d and d["at_f0_db"] <= lost)
    m, b = _served_frac(matched), bare["covered_frac"]
    return m is not None and b is not None and (m < b or bool(
        "delivered" in matched and m == b and m < 1.0))


def _loses_text(matched: dict, bare: dict) -> str:
    if bare["covered_frac"] is None:
        return (f"delivers {matched['delivered']['at_f0_db']:+.2f} dB at f0 with real parts, no "
                f"more than the bare antenna")
    how = " with real parts, counting the power that reaches the antenna," \
        if "delivered" in matched else ""
    return (f"covers{how} no more of the band than the bare antenna "
            f"({_served_frac(matched) * 100:.1f} % vs {bare['covered_frac'] * 100:.1f} %)")


def lumped_match_block(resonance: dict | None, *, f0_hz: float,
                       band_hz=None, bar_db: float = -10.0, z0: float = 50.0,
                       x_tol_ohm: float = 10.0, rig: str | None = None,
                       parts_model: str = "ideal", stack: tuple = (4.4, 1.0)) -> dict:
    """The ``lumped_match`` block for one solve's resonance: the bare figures,
    the picked network's figures, every candidate, and the caveat. Arithmetic
    only. ``available: False`` when the solve kept no sweep.
    ``parts_model="typical_0402"`` picks, grades and tests the match with real
    0402 parts on ``stack`` = ``(eps_r, h_mm)`` pads (#150), and ``real_part``
    (#82) holds both grades and the network ideal parts would have picked."""
    sw = sweep_of(resonance)
    if sw is None:
        return {"available": False, "applied": False,
                "reason": ("the solve carries no band_trace sweep to cascade "
                           "on (recorded by an older build, or band_trace=False)")}
    f, z = sw
    bare = _summary(grade_network_on_sweep(f, z, [], f0_hz=f0_hz, band_hz=band_hz,
                                           bar_db=bar_db, z0=z0))
    fitted = real_search.parts_rig(parts_model, stack, z0)
    cands = l_match_candidates(f, z, f0_hz=f0_hz, band_hz=band_hz, bar_db=bar_db, z0=z0,
                               rig=fitted)
    block: dict = {
        "available": True,
        "applied": False,
        "from": "arithmetic on the retained sweep" + (f" ({rig} rig)" if rig else ""),
        "f0_hz": f0_hz,
        "band_hz": list(band_hz) if band_hz else None,
        "bar_db": bar_db,
        "z_at_f0_ohm": cands["z_at_f0_ohm"],
        "residual": _residual(resonance, bare, x_tol_ohm=x_tol_ohm),
        "bare": bare,
        "candidates": cands["candidates"],
        "caveat": _CAVEAT_REAL.format(model=parts_model) if fitted else _CAVEAT,
        "verified": None,
        **real_search.rig_record(fitted),
    }
    if not cands["ok"]:
        block.update({"ok": False, "error": cands.get("error"), "elements": None,
                      "detail": f"no L match from Z(f0) = {cands['z_at_f0_ohm']} Ω: "
                                f"{cands.get('error')}"})
        return block
    pick = cands["candidates"][0]
    block.update({
        "ok": True,
        "topology": "l",
        "orientation": pick["orientation"],
        "character": pick["character"],
        "elements": pick["elements"],
        "buildable_0402": pick["buildable_0402"],
        "matched": pick["matched"],
        "network": pick["network"],
    })
    block["robustness"] = match_robustness(f, z, pick["elements"], f0_hz=f0_hz,
                                           band_hz=band_hz, bar_db=bar_db, z0=z0, rig=fitted)
    if fitted:
        block["real_part"] = _tuner_real_part(f, z, pick["elements"], f0_hz=f0_hz,
                                              band_hz=band_hz, bar_db=bar_db, z0=z0,
                                              stack=stack, model=parts_model,
                                              ideal_pick=cands["ideal_pick"])
    parts = " + ".join(f"{e['label']} {e['role']}" for e in pick["elements"])
    where = ("across the antenna" if pick["orientation"] == "shunt_at_antenna"
             else "across the source")
    m, b = pick["matched"], bare
    if band_hz is not None and m["covered_frac"] is not None:
        gain = (f"{m['covered_frac'] * 100:.1f} % of the band at {bar_db:g} dB "
                f"(bare {b['covered_frac'] * 100:.1f} %), worst {m['worst_db']:+.2f} dB, "
                f"{_margin_text(m['margin_db'])}")
    else:
        gain = (f"{m['s11_at_f0_db']:+.2f} dB at f0 (bare {b['s11_at_f0_db']:+.2f}), "
                f"window {(m['window_width_hz'] or 0) / 1e6:.0f} MHz at {bar_db:g} dB")
    block["detail"] = (
        f"an L match at the feed — {parts} (source → antenna, {pick['character']}, "
        f"shunt {where}) "
        f"— transforms Z(f0) = {cands['z_at_f0_ohm']} Ω to {m['z_at_f0_ohm']} Ω and buys "
        f"{gain}; loaded Q {pick['network']['q_loaded']:.2f}. Arithmetic on the sweep: "
        f"verify_match=True solves it once on the verdict mesh")
    rb = block["robustness"]
    if rb and rb["fragile"]:
        block["detail"] += (
            f". FRAGILE: shifted ±{rb['shift_pct']:g} % in frequency — the "
            f"scale the gate's antenna differs from the tuner's — this sweep keeps "
            f"{rb['covered_frac_min'] * 100:.1f} % covered, so the prediction is not "
            f"one the board can be trusted to meet; emit_match leaves it off")
    if rb and not rb["gain_holds"] and not _gain_refused(rb) and not rb["fragile"]:
        block["detail"] += (
            f". HOLDS THE BAR: with a ±{rb['z_error_ohm']:g} Ω error in Z the match "
            f"still covers the whole band (worst point {rb['worst_db_min']:+.2f} dB); "
            f"the bare port could cover it inside that error too, but not as "
            f"solved, so emit_match keeps the match")
    block["loses_coverage"] = _loses_coverage(m, b, band_hz=band_hz)
    if _gain_refused(rb) and not block["loses_coverage"]:
        block["detail"] += (
            f". UNRELIABLE GAIN: with a ±{rb['z_error_ohm']:g} Ω error in Z — "
            f"the scale the gate's impedance differs from the tuner's — the match "
            f"buys {rb['gain_min'] * 100:+.1f} points over bare at worst, so the "
            f"predicted gain is not one the board can be trusted to keep; "
            f"emit_match leaves it off")
    if block["loses_coverage"] and fitted:
        block["detail"] += f". NO GAIN: it {_loses_text(m, b)}; emit_match leaves it off"
    elif block["loses_coverage"]:
        block["detail"] += (
            f". LOSES COVERAGE: {m['covered_frac'] * 100:.1f} % of the band "
            f"behind the match against {b['covered_frac'] * 100:.1f} % bare — it tunes "
            f"f0 and narrows the window; emit_match leaves it off")
    block["thin_margin"] = _thin_margin(m, rb)
    block["detail"] += (_parts_note(pick) + _thin_note(block)
                        + _sensitive_note(block.get("real_part")))
    return block


def emit_refusal(lm: dict | None) -> str | None:
    """Why ``emit_match=True`` leaves the board bare, or ``None`` to emit:
    no usable block, a FRAGILE match (SR-2625), one that loses band coverage
    against the bare antenna (SR-2775), or one whose gain over bare does not
    survive the tuner↔gate impedance error (SR-2763) — unless it meets the bar
    throughout that error and the bare port misses it as solved (#513). With real
    parts (#150) all of it is read on the real-part grade; REAL-PART SENSITIVE by
    itself refuses nothing (:func:`.ifa_match_search.real_part_caution`)."""
    if not (lm or {}).get("ok"):
        return ("emit_match=True but the tune carries no usable lumped_match "
                "(objective met, no sweep, or no L section) — the board is bare")
    if (lm.get("robustness") or {}).get("fragile"):
        # SR-2625: a match that a few % of tuner↔gate detuning undoes is not
        # put on the board; the block still says what it predicted.
        return ("emit_match=True but the lumped_match is FRAGILE "
                "(lumped_match.robustness) — the board is bare")
    if lm.get("loses_coverage"):
        m, b = lm["matched"], lm["bare"]
        if "delivered" in m:
            return (f"emit_match=True but the lumped_match {_loses_text(m, b)} — the board "
                    f"is bare")
        return (f"emit_match=True but the lumped_match covers less of the band "
                f"than the bare antenna ({m['covered_frac'] * 100:.1f} % vs "
                f"{b['covered_frac'] * 100:.1f} %) — the board is bare")
    rb = lm.get("robustness") or {}
    if _gain_refused(rb):
        return (f"emit_match=True but the lumped_match's coverage gain does not "
                f"survive a ±{rb['z_error_ohm']:g} Ω error in Z (worst "
                f"{rb['gain_min'] * 100:+.1f} points over bare) — the board is bare")
    return None


def emit_caution(lm: dict | None) -> str | None:
    """The warning that goes out WITH an emitted match, or ``None``: a margin the
    tuner↔gate impedance error uses up (#114), part models that disagree (#150)."""
    said = [t for t in (_thin_caution(lm), real_search.real_part_caution(lm or {})) if t]
    return "; ".join(said) or None


def _thin_caution(lm: dict | None) -> str | None:
    if not (lm or {}).get("thin_margin"):
        return None
    rb = lm["robustness"]
    return (f"the emitted match has a THIN MARGIN: predicted worst point "
            f"{lm['matched']['worst_db']:+.2f} dB is "
            f"{_margin_text(lm['matched']['margin_db'])}, and a "
            f"±{rb['z_error_ohm']:g} Ω error in Z leaves it "
            f"{_margin_text(rb['margin_db_min'])} — the gate may refuse this "
            f"board. This is already the best-ranked candidate: room comes from "
            f"the antenna (the LTE-mid boards that passed were taller, with a "
            f"wider trace), not from another L match on this port")


# ---------------------------------------------------------------------------
# on a tune result
# ---------------------------------------------------------------------------

def _objective_unmet(result: dict, *, bar_db: float) -> bool:
    if not result.get("converged"):
        return True
    cov = result.get("coverage") or {}
    if cov.get("covered") is False:
        return True
    s = ((result.get("best") or {}).get("resonance") or {}).get("s11_at_f0_db")
    return s is not None and float(s) > bar_db


def real_part_kw(parts_model: str, kw: dict) -> dict:
    """#82: ``apply_lumped_match``'s real-part arguments from ``tune_ifa``'s
    solve keywords (the pads sit on the IFA's own substrate); an unknown
    ``parts_model`` is a ``ValueError`` here, before any solve."""
    from .ifa_real_part import check_parts_model
    return {"parts_model": check_parts_model(parts_model),
            "stack": (kw.get("eps_r", 4.4), kw.get("h_mm", 0.8))}


def apply_lumped_match(result: dict, *, f0_hz: float, band_hz=None,
                       bar_db: float = -10.0, x_tol_ohm: float = 10.0,
                       z0: float = 50.0, parts_model: str = "ideal",
                       stack: tuple = (4.4, 1.0)) -> None:
    """Attach ``lumped_match`` to a ``tune_ifa`` result when its objective is
    not met (not converged, band not covered, or the bar missed at f0) and,
    when the run did not converge, lead ``stop_reason`` with what two parts
    would buy. Mutates ``result``; a met objective leaves it untouched."""
    best = result.get("best")
    if not result.get("ok") or not best or not _objective_unmet(result, bar_db=bar_db):
        return
    rig = (result.get("best_pick") or {}).get("rig") or (
        "polish" if result.get("polish", {}).get("ok") else "tuner")
    block = lumped_match_block(best.get("resonance"), f0_hz=f0_hz, band_hz=band_hz,
                               bar_db=bar_db, z0=z0, x_tol_ohm=x_tol_ohm, rig=rig,
                               parts_model=parts_model, stack=stack)
    result["lumped_match"] = block
    if block.get("ok") and not result.get("converged"):
        m, b = block["matched"], block["bare"]
        better = ((m["covered_frac"] or 0) > (b["covered_frac"] or 0)
                  if b["covered_frac"] is not None
                  else m["s11_at_f0_db"] < b["s11_at_f0_db"])
        if better and not block["loses_coverage"]:
            result["stop_reason"] = (
                f"LUMPED MATCH: {block['detail']} — then: "
                f"{result.get('stop_reason')}")


def _verify_solve(result: dict, *, f0_hz: float, kw: dict, sim_dir: str | None,
                  res_bg_mm: float | None, res_fine_mm: float | None, mesher: str,
                  solve) -> tuple[dict | None, dict]:
    """The solve ``verify_lumped_match`` grades: the kept ``best`` itself when
    it already is a solve on the verdict rig (a polished result — MEASURED on
    B, 2026-11-05: the re-solve returned the same 1,646,892 cells and the
    same sweep to the bit, gap 0.00 dB, because the engine is deterministic),
    else one fresh solve of its geometry on that rig, appended to
    ``history``. Returns ``(run or None, info)``."""
    import time

    from .farfield import lambda0_mm
    from .ifa_tune import solve_cost, solve_dir
    best = result["best"]
    dims, lay = best["dims"], best.get("layout") or {}
    reuse = (bool((result.get("polish") or {}).get("ok"))
             and (best.get("setup") or {}).get("mesher") == mesher
             and sweep_of(best.get("resonance")) is not None)
    if reuse:
        return best, {"solve_reused": True,
                      "iter": int(best.get("iter", len(result.get("history") or []))),
                      "note": ("best was already solved on the verdict rig (polish, "
                               "same mesher) and the engine is deterministic — its "
                               "sweep is re-graded, no solve spent; the independent "
                               "check is the gate on the emitted board")}
    pkw = dict(kw)
    if res_bg_mm:
        pkw["lambda_frac"] = lambda0_mm(f0_hz) / float(res_bg_mm)
    if res_fine_mm:
        pkw["res_fine_mm"] = float(res_fine_mm)
    pkw["mesher"] = mesher
    pkw["band_trace"] = True
    pkw["height_mm"] = float(dims.get("height_mm", pkw.get("height_mm", 5.0)))
    if kw.get("meander") and lay.get("feed_arc_mm") is not None:
        pkw["feed_arc_mm"] = lay["feed_arc_mm"]
    arm = float(dims["arm_mm"])
    ff = (float(dims["feed_offset_mm"]) / arm
          if arm and dims.get("feed_offset_mm") is not None else 0.25)
    t0 = time.monotonic()
    try:
        run = solve(f0_hz=f0_hz, arm_mm=arm, feed_frac=ff,
                    sim_dir=solve_dir(sim_dir, "_verify_match", 0),   # SR-2366 layout
                    track_hz=best["resonance"]["f_res_hz"], **pkw)
    except ValueError as exc:
        run = {"ok": False, "error": str(exc)}
    if not run.get("ok"):
        return None, {"solve_reused": False, "error": run.get("error")}
    n = len(result.get("history") or [])
    run["iter"] = n
    res = run["resonance"]
    cov = res.get("coverage") or {}
    result.setdefault("history", []).append({
        "iter": n, "arm_mm": run["dims"]["arm_mm"], "feed_frac": ff,
        "f_res_hz": res["f_res_hz"], "detuning_pct": res["detuning_pct"],
        "s11_at_f0_db": res["s11_at_f0_db"], "s11_min_db": res.get("s11_min_db"),
        "r_at_res_ohm": res.get("r_at_res_ohm"), "height_mm": pkw["height_mm"],
        "knob": "verify_match", "rig": "verify_match",
        "bw_10db_hz": res.get("bw_10db_hz"), "f_res_from": res.get("f_res_from"),
        "feed_arc_mm": run.get("layout", {}).get("feed_arc_mm"),
        "sim_path": run.get("sim_path"),
        "covered_frac": cov.get("covered_frac"), "worst_db": cov.get("worst_db"),
        **solve_cost(run, time.monotonic() - t0),      # SR-2366: solver_time sums it
    })
    result["solves"] = result["iterations"] = len(result["history"])
    return run, {"solve_reused": False, "iter": n}


def verify_lumped_match(result: dict, *, f0_hz: float, band_hz=None,
                        bar_db: float = -10.0, sim_dir: str | None, kw: dict,
                        res_bg_mm: float | None, res_fine_mm: float | None,
                        mesher: str = "gate", z0: float = 50.0,
                        resonance_tol_pct: float | None = None,
                        solve=None) -> None:
    """One re-solve of the kept ``best`` on the verdict mesh — or, when
    ``best`` already IS a solve on that rig (a polished result; the engine is
    deterministic, measured gap 0.00 dB), its kept sweep — the picked
    network cascaded on that sweep and graded with the SR-767 gate rules
    (:func:`~.antenna_gate.antenna_verdict`). Writes
    ``lumped_match["verified"]`` and ``result["matched_verified"]``; the gap
    between the arithmetic and the verified solve is reported at f0 and on
    coverage. No block, no network → nothing runs. Mutates ``result``.
    ``solve`` is the solver to call — :func:`~.ifa_tune.tune_ifa` passes its
    own binding of ``simulate_ifa`` so the seam a test patches is one."""
    from .antenna_gate import DEFAULT_RESONANCE_TOL_PCT, antenna_verdict
    if solve is None:
        from .ifa_sim import simulate_ifa as solve
    block = result.get("lumped_match")
    if not block or not block.get("ok") or not block.get("elements"):
        return
    tol = DEFAULT_RESONANCE_TOL_PCT if resonance_tol_pct is None else resonance_tol_pct
    verified: dict = {"rig": {"mesher": mesher, "res_bg_mm": res_bg_mm,
                              "res_fine_mm": res_fine_mm},
                      "elements": block["elements"]}
    run, info = _verify_solve(result, f0_hz=f0_hz, kw=kw, sim_dir=sim_dir,
                              res_bg_mm=res_bg_mm, res_fine_mm=res_fine_mm,
                              mesher=mesher, solve=solve)
    verified.update(info)
    sw = sweep_of((run or {}).get("resonance"))
    if run is None or sw is None:
        verified.update({"ok": False, "error": info.get("error")
                         or "the verify solve kept no band_trace"})
        block["verified"] = verified
        result["matched_verified"] = False
        return
    res = run["resonance"]
    f, z = sw
    parts = real_search.rig_from_record(block)      # #150: the parts it was picked with
    g = grade_network_on_sweep(f, z, block["elements"], f0_hz=f0_hz, band_hz=band_hz,
                               bar_db=bar_db, z0=z0, rig=parts)
    bare = _summary(grade_network_on_sweep(f, z, [], f0_hz=f0_hz, band_hz=band_hz,
                                           bar_db=bar_db, z0=z0))
    v = antenna_verdict(f, np.real(g["z_in_ohm"]), np.imag(g["z_in_ohm"]), f0_hz=f0_hz,
                        band_hz=list(band_hz) if band_hz else None, z_ref_ohm=z0,
                        s11_max_db=bar_db, resonance_tol_pct=tol)
    a = block["matched"]
    verified.update({
        "ok": True,
        "parts_model": parts.model if parts else "ideal",
        "solve": {"iter": info.get("iter"), "sim_path": run.get("sim_path"),
                  "cells": (run.get("setup") or {}).get("cells"),
                  "f_res_hz": res["f_res_hz"], "detuning_pct": res["detuning_pct"],
                  "control_passed": (run.get("control") or {}).get("passed"),
                  "reused": info.get("solve_reused")},
        "bare": bare,
        "matched": _summary(g),
        "passed": v["passed"],
        "reasons": v["reasons"],
        "gate_s11": v["s11"],
        "gate_resonance": v["resonance"],
        "resonance_tol_pct": tol,
        "gap_db_at_f0": round(float(g["s11_at_f0_db"]) - float(a["s11_at_f0_db"]), 2),
        "gap_covered_frac": (round(float(g["covered_frac"]) - float(a["covered_frac"]), 4)
                             if g["covered_frac"] is not None and a["covered_frac"] is not None
                             else None),
        "same_rig_as_arithmetic": bool(info.get("solve_reused")),
    })
    verified["agree_within_1db"] = abs(verified["gap_db_at_f0"]) <= 1.0
    block["verified"] = verified
    result["matched_verified"] = bool(v["passed"])


# ---------------------------------------------------------------------------
# the board carries the parts
# ---------------------------------------------------------------------------

def _r6(v: float) -> float:
    return round(float(v), 6)


def match_footprints(lay: dict, elements: list, *, antenna_ref: str,
                     uuid_fn, source: str, net_ids: dict) -> dict:
    """The two 0402 footprints (and the shunt's ground via / the source-side
    stub) as ``.kicad_pcb`` lines, placed at the FEED PORT so the gate's
    one-port plane is the network's reference plane.

    Geometry (board coordinates, +y toward the antenna): the feed microstrip
    starts at ``port_at`` and runs to the ground edge. The SERIES element sits
    across the port plane — its antenna pad overlaps the strip's first
    0.6 mm, its source pad 0.4 mm behind the plane on net ``RF_IN`` — so in
    the gate's solve everything behind the plane is isolated from the
    measured structure by the part's own gap. The SHUNT element sits beside
    the strip, pad 1 overlapping the strip edge, pad 2 on a via to the
    counterpoise: just above the plane when the network is
    ``shunt_at_antenna``, beside the series part's source pad (joined by a
    short ``RF_IN`` segment) when ``shunt_at_source``.

    ``net_ids`` maps ``RF_ANT`` / ``GND`` / ``RF_IN`` to the board's net
    numbers. Returns ``{lines, parts, nets_used}``; ``parts`` is the BOM view
    (ref, value, footprint, role, kind, value_si)."""
    x_feed, y_port = (float(v) for v in lay["port_at"])
    fw = float(lay["feed_width_mm"])
    half = _PAD / 2.0
    lines: list[str] = []
    parts: list[dict] = []
    counters = {"L": 0, "C": 0}
    nets_used = {"RF_ANT"}

    def prop(ref, name, value, *, layer="F.Fab", hide=True, at="0 0 0"):
        return (f'\t\t(property {sexpr.quote(name)} {sexpr.quote(value)}'
                f' (at {at}) (layer "{layer}")'
                + (" (hide yes)" if hide else "")
                + f' (uuid "{uuid_fn(f"match/{ref}/prop/{name}")}") '
                f'(effects (font (size 0.5 0.5) (thickness 0.08))))')

    def pad(ref, num, lx, ly, net):
        return (f'\t\t(pad {sexpr.quote(num)} smd rect (at {_r6(lx)} {_r6(ly)}) '
                f'(size {_PAD} {_PAD}) '
                f'(layers "F.Cu" "F.Paste" "F.Mask") (net {net_ids[net]} "{sexpr.escape(net)}") '
                f'(uuid "{uuid_fn(f"match/{ref}/pad{num}")}"))')

    def footprint(el, order, cx, cy, rot, pad_nets):
        kind = el["kind"]
        counters[kind] += 1
        ref = f"{kind}{counters[kind]}"
        order_note = real_search.stock_note(kind, float(el["value_si"]))
        value = el.get("label") or label_of(kind, el["value_si"])
        lines.extend([
            f'\t(footprint "{_FOOTPRINT[kind]}"',
            '\t\t(layer "F.Cu")',
            f'\t\t(uuid "{uuid_fn(f"match/{ref}")}")',
            f"\t\t(at {_r6(cx)} {_r6(cy)} {rot})",
            "\t\t(attr smd)",
            prop(ref, "Reference", ref, layer="F.SilkS", hide=False, at="0 -0.9 0"),
            prop(ref, "Value", value, hide=False, at="0 0.9 0"),
            prop(ref, MATCH_PROPERTY, antenna_ref),
            prop(ref, "Antenna_Match_Role", el["role"]),
            prop(ref, "Antenna_Match_Kind", kind),
            prop(ref, "Antenna_Match_Value_SI", f"{el['value_si']:.6g}"),
            prop(ref, "Antenna_Match_Order", str(order)),
            prop(ref, "Antenna_Match_Source", source),
            # pad 1 at −pitch/2, pad 2 at +pitch/2 along the part's axis
            pad(ref, "1", -_PITCH / 2.0, 0.0, pad_nets[0]),
            pad(ref, "2", _PITCH / 2.0, 0.0, pad_nets[1]),
            "\t\t(embedded_fonts no)",
            "\t)",
        ])
        nets_used.update(pad_nets)
        parts.append({"ref": ref, "value": value, "footprint": _FOOTPRINT[kind],
                      "role": el["role"], "kind": kind, "value_si": el["value_si"],
                      "order": order, "at": [_r6(cx), _r6(cy)], "rotation": rot,
                      "nets": list(pad_nets),
                      # #150: what the BOM line must say about ordering this value.
                      **({"stock_note": order_note} if order_note else {})})
        return ref

    series = [(i, e) for i, e in enumerate(elements) if e["role"] == "series"]
    shunts = [(i, e) for i, e in enumerate(elements) if e["role"] == "shunt"]
    # A shunt alone sits on the strip: with no series part nothing joins RF_IN to it.
    shunt_at_antenna = bool(elements) and (not series or elements[0]["role"] == "series")
    # The series element across the port plane: axis along y. KiCad rotates a
    # footprint's local frame by −rot (y down), so rot 270 puts pad 1 (local
    # −x) at −y, the source side, and pad 2 at +y on the strip. Pad 2 spans
    # [y_port, y_port + 0.6]; pad 1 spans [y_port − 1.0, y_port − 0.4].
    y_src = _r6(y_port + half - _PITCH)              # pad 1 centre: y_port − 0.7
    if series:
        order, el = series[0]
        cy = _r6(y_port + half - _PITCH / 2.0)      # centre: y_port − 0.2
        footprint(el, order, x_feed, cy, 270, ("RF_IN", "RF_ANT"))
    # The shunt element beside the strip, axis along x: pad 1 over the strip
    # edge (centre 0.1 mm inside it), pad 2 one pitch outward on a via.
    x_sh_pad1 = x_feed + fw / 2.0 - 0.1
    cx_sh = _r6(x_sh_pad1 + _PITCH / 2.0)
    x_via = _r6(x_sh_pad1 + _PITCH)
    if shunts:
        order, el = shunts[0]
        if shunt_at_antenna:
            cy = _r6(y_port + half + _PAD)          # pad spans [y_port+0.3, +0.9]
            footprint(el, order, cx_sh, cy, 0, ("RF_ANT", "GND"))
        else:
            cy = y_src
            footprint(el, order, cx_sh, cy, 0, ("RF_IN", "GND"))
            # join the series part's source pad to the shunt's pad 1
            lines.append(
                f'\t(segment (start {_r6(x_feed)} {cy}) (end {_r6(x_sh_pad1)} {cy}) '
                f'(width {_PAD}) (layer "F.Cu") (net {net_ids["RF_IN"]}) '
                f'(uuid "{uuid_fn("match/rf-in-stub")}"))')
        lines.append(
            f'\t(via (at {x_via} {cy}) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") '
            f'(net {net_ids["GND"]}) (uuid "{uuid_fn("match/shunt-via")}"))')
    return {"lines": lines, "parts": parts, "nets_used": sorted(nets_used),
            "reference_plane": {"at": [x_feed, y_port], "note": (
                "the series element's antenna pad sits on the feed port plane; "
                "the gate's one-port measurement and the cascade share it")}}


def match_network_from_board(pcb_path, antenna_ref: str) -> dict | None:
    """The match network a board carries for ``antenna_ref`` — footprints
    whose ``Antenna_Match_Of`` property names it — as ``{elements, parts,
    source}`` in source → antenna order, or ``None`` when it carries none or
    one that cannot be graded (:func:`board_match_findings` says which)."""
    return board_match_findings(pcb_path, antenna_ref)["network"]


def board_match_findings(pcb_path, antenna_ref: str) -> dict:
    """``{network, warnings, problems, untagged}`` of the match ``pcb_path`` carries (#636).

    A part's Value and its do-not-populate attribute are what gets ordered, so
    they win over the emitter's record (``Antenna_Match_Value_SI`` / ``_Kind``),
    which stands in only for a Value that is a part number. Where the parts sit is
    read off the nets on their pads, and must be what the record says; where the board
    does not show the antenna's net, the tags alone are graded. ``warnings`` say so, and
    where the values differ. With ``problems`` the match cannot be graded: ``network`` is
    ``None``, and that is not a board without one. ``untagged`` is :func:`_untagged`."""
    from .chip_antenna_static import _property
    from .match_board import feed_parts
    from .match_tuner import DNP
    found: list[tuple] = []
    warnings: list[str] = []
    problems: list[str] = []
    start, rows = feed_parts(sexpr.load(pcb_path), antenna_ref)
    tagged = [r for r in rows if r["match_of"] == antenna_ref]
    for row in tagged:
        fp = row["fp"]
        try:
            element, note = _board_element(fp)
            order = int(_property(fp, "Antenna_Match_Order") or (-1 if start else len(found)))
            if start and row["part"] != DNP:
                _check_place(row, (_property(fp, "Antenna_Match_Role") or "").lower(), antenna_ref)
        except ValueError as exc:
            problems.append(f"{row['ref']}: {exc}")
            continue
        warnings += [note] if note else []
        if row["part"] != DNP:
            found.append((order, row, element))
    if tagged and not start:
        warnings.append(f"no pad of {antenna_ref} is on a signal net: where its match parts "
                        f"({_some([r['ref'] for r in tagged])}) sit is not checked")
    untagged = _untagged([r for r in rows if r["match_of"] != antenna_ref and r["part"] != DNP],
                         antenna_ref)
    warnings += untagged["warnings"]
    if any(order < 0 for order, *_ in found):       # tagged by hand: the nets say it
        found.sort(key=lambda t: -t[1]["place"])
    else:
        found.sort(key=lambda t: t[0])
    if start and not problems and (out := _out_of_order(found)):
        problems.append(out)
    return {"network": None if problems else _network([e for *_, e in found if e]),
            "warnings": warnings, "problems": problems, "untagged": untagged}


def _untagged(rows: list[dict], antenna_ref: str) -> dict:
    """``{warnings, elements}`` of the fitted parts on the feed no tag names: one warning
    with all of them, and the network their L / C / R parts would make, source to antenna."""
    from .match_tuner import DNP, JUMPER
    said = _some([f"{r['ref']} ({r['value']}) on {r['net']!r}" for r in rows])
    els = [(r["role"], r["part"] or DNP) for r in sorted(rows, key=lambda r: -(r["place"] or 0))
           if r["lcr"]]
    return {"warnings": [(f"on the feed and not read as the board's match, for want of the "
                          f"properties {MATCH_PROPERTY} ({antenna_ref}) and Antenna_Match_Role "
                          f"(series or shunt): {said}")] if rows else [],
            "elements": [{"role": role, "kind": part.kind, "value_si": part.value_si}
                         for role, part in els if (role, part) != ("series", JUMPER)]}


def _some(names: list[str], shown: int = 6) -> str:
    more = f" and {len(names) - shown} more" if len(names) > shown else ""
    return ", ".join(names[:shown]) + more


def _check_place(row: dict, role: str, antenna_ref: str) -> None:
    """#636: a tagged part's recorded role must be what the nets on its pads make it."""
    nets = " and ".join(repr(n) if n else "no net" for n in row["nets"]) or "no pads"
    if row["net"] is None:
        msg = (f"tagged as a match part of {antenna_ref} and not on its feed: it is between "
               f"{nets}")
        raise ValueError(msg)
    if row["role"] != role:
        msg = (f"tagged as {role} in the match of {antenna_ref}, and its pads ({nets}) make it "
               f"{row['role'] or 'neither series nor shunt'}")
        raise ValueError(msg)


def _out_of_order(found: list[tuple]) -> str | None:
    """Why the parts, in their recorded order (source to antenna), are not a chain on the
    board's nets: a shunt moved to the other side, or two series parts side by side."""
    for (_, a, _), (_, b, _) in itertools.pairwise(found):
        if b["place"] > a["place"] or (b["place"] == a["place"] and a["role"] == "series"):
            return (f"{a['ref']} and {b['ref']} are not one after the other, from the source to "
                    "the antenna, on the board's nets as the match records them")
    return None


def _network(els: list[dict]) -> dict | None:
    if not els:
        return None
    return {"source": "board", "order": "source_to_antenna",
            "topology": ("l" if len(els) == 2 else
                         (els[0]["role"] if len(els) == 1 else "ladder")),
            "elements": [{k: e[k] for k in ("role", "kind", "value_si", "label")} for e in els],
            "parts": [{"ref": e["ref"], "value": e["label"], "role": e["role"],
                       "kind": e["kind"], "value_si": e["value_si"]} for e in els],
            "ideal": True}


def _recorded_value(fp) -> tuple[str, float] | None:
    """``(kind, SI value)`` as the emitter wrote them, or ``None``."""
    from .chip_antenna_static import _property
    kind = (_property(fp, "Antenna_Match_Kind") or "").upper()
    try:
        value = float(_property(fp, "Antenna_Match_Value_SI") or "nan")
    except ValueError:
        return None
    return (kind, value) if kind in ("L", "C") and 0 < value < math.inf else None


def _board_element(fp) -> tuple[dict | None, str | None]:
    """``(element, warning)`` of one tagged part; no element for one that is open or
    a jumper. ``ValueError`` when the match cannot be graded with it."""
    from .chip_antenna_static import _property
    from .match_board import is_dnp
    from .match_tuner import DNP, read_value
    ref, text = _property(fp, "Reference"), (_property(fp, "Value") or "").strip()
    role = (_property(fp, "Antenna_Match_Role") or "").lower()
    if role not in ("series", "shunt"):
        msg = f"Antenna_Match_Role {role!r} is not 'series' or 'shunt'"
        raise ValueError(msg)
    record = _recorded_value(fp)
    part = DNP if is_dnp(fp) else read_value(
        text, hint=record[0] if record else str(ref)[:1].upper())
    if part is not None and not part.counts:
        return None, _left_out(ref, role, part.kind, recorded=record is not None,
                               said="DNP" if is_dnp(fp) else text)
    if part is None and record is None:
        msg = f"neither its Value {text!r} nor Antenna_Match_Value_SI gives an L or a C"
        raise ValueError(msg)
    used, note = record, None
    if part is None:
        note = (f"{ref}: its Value {text!r} is not an inductance or a capacitance; graded as "
                f"{label_of(*record)}, the board's Antenna_Match_Value_SI")
    elif record is None or part.kind != record[0] or (
            abs(part.value_si - record[1]) > VALUE_TOL_FRAC * record[1]):
        used = (part.kind, part.value_si)
        note = (f"{ref}: its Value is {text!r} and its Antenna_Match_Value_SI says "
                f"{label_of(*record) if record else 'nothing readable'}; graded with the Value")
    return {"role": role, "kind": used[0], "value_si": used[1],
            "label": label_of(*used) if part is None else text, "ref": ref}, note


def _left_out(ref: str | None, role: str, kind: str, *, recorded: bool,
              said: str) -> str | None:
    """What to say of a part that is not fitted or a 0R. ``apply_antenna_match``
    blanks the record of one it wrote on purpose: nothing to say."""
    if role == "series" and kind == "DNP":
        msg = f"in series with the antenna and not fitted ({said}): the feed is open"
        raise ValueError(msg)
    if role == "shunt" and kind == "0R":
        msg = "a 0R from the feed to ground: the feed is shorted"
        raise ValueError(msg)
    if not recorded:
        return None
    return (f"{ref} is not fitted ({said}): left out of the graded match" if kind == "DNP" else
            f"{ref} is a 0R: a through in the graded match")


def behind_plane_nets(pcb_path, antenna_ref: str) -> list:
    """Nets that only the match parts touch — on the emitted board, ``RF_IN``
    (SR-2624). The gate's port sits at the network's reference plane and the
    parts are cascaded on its sweep, not solved, so copper on these nets is
    behind the measured one-port: modelled as a floating stub at most."""
    from .chip_antenna_static import _property
    from .match_board import is_ground_name, pad_nets
    doc = sexpr.load(pcb_path)
    names = _net_tables(doc)[0]
    match_nets: set = set()
    antenna_nets: set = set()
    for fp in sexpr.find_all(doc, "footprint"):
        if _property(fp, MATCH_PROPERTY) == antenna_ref:
            match_nets.update(pad_nets(fp, names))
        elif _property(fp, "Reference") == antenna_ref:
            antenna_nets.update(pad_nets(fp, names))
    return sorted(n for n in match_nets - antenna_nets if n and not is_ground_name(n))


def gate_match_view(pcb_path, antenna_ref: str, matching, zf: dict, *, f0_hz: float,
                    band_hz, z0: float, s11_max_db: float, resonance_tol_pct: float,
                    bare_verdict: dict, parts_model: str = "ideal",
                    stack: tuple | None = None,
                    feature_band_hz: list | None = None) -> dict | None:
    """The SR-767 gate's view of a matched board (SR-2415): resolve the network —
    ``"board"`` reads the ``Antenna_Match_Of`` footprints, a string or list is
    the caller's network as SR-2251 spells it (source → antenna), ``None`` /
    ``"none"`` grades the bare feed — cascade it on the gate's own swept
    ``Z(f)`` and grade with :func:`~.antenna_gate.antenna_verdict`. Returns
    ``{match: "lumped", verdict, block, bare}`` or ``None`` when no network
    applies, so the gate's ``passed`` is the matched figure and ``bare``
    keeps the raw one beside it. ``parts_model="typical_0402"`` (#82) adds
    ``block["real_part"]``, the same sweep graded with real 0402 parts and
    ``stack`` = ``(eps_r, h_mm)`` pads — report-only, ``passed`` stays ideal."""
    if matching is None or matching is False or (
            isinstance(matching, str) and matching.strip().lower() in ("", "none", "off")):
        return None
    if isinstance(matching, str) and matching.strip().lower() == "board":
        net = match_network_from_board(pcb_path, antenna_ref)
    else:
        from .chip_matching import resolve_network
        net, _reason = resolve_network(None, matching)
        if net is not None:
            net = {**net, "source": "caller"}
    if not net or not net.get("elements"):
        return None
    from .antenna_gate import antenna_verdict
    f = np.asarray(zf["freq_hz"], dtype=float)
    z = np.asarray(zf["re"], dtype=float) + 1j * np.asarray(zf["im"], dtype=float)
    g = grade_network_on_sweep(f, z, net["elements"], f0_hz=f0_hz, band_hz=band_hz,
                               bar_db=s11_max_db, z0=z0)
    v = antenna_verdict(f, np.real(g["z_in_ohm"]), np.imag(g["z_in_ohm"]), f0_hz=f0_hz,
                        band_hz=list(band_hz) if band_hz else None, z_ref_ohm=z0,
                        s11_max_db=s11_max_db, resonance_tol_pct=resonance_tol_pct,
                        feature_band_hz=feature_band_hz)
    k0 = int(np.argmin(np.abs(f - f0_hz)))
    block = {
        "applied": True,
        "source": net.get("source"),
        "topology": net.get("topology"),
        "elements": net["elements"],
        "parts": net.get("parts"),
        "reference_plane": "port",
        "z_port_at_f0_ohm": [round(float(z[k0].real), 2), round(float(z[k0].imag), 2)],
        "z_in_at_f0_ohm": g["z_at_f0_ohm"],
        "caveat": _CAVEAT,
        "parts_model": parts_model,
    }
    if parts_model != "ideal":
        if stack is None:
            from .run_board import _dielectric_gap
            stack = _dielectric_gap(pcb_path, "F.Cu")
        block["real_part"] = _gate_real_part(f, z, net["elements"], verdict=v, stack=stack,
                                             kw={"f0_hz": f0_hz, "band_hz": band_hz,
                                                 "z_ref_ohm": z0, "s11_max_db": s11_max_db,
                                                 "resonance_tol_pct": resonance_tol_pct,
                                                 "feature_band_hz": feature_band_hz})
    bare = {k: bare_verdict.get(k) for k in (
        "passed", "reasons", "s11", "coverage", "resonance", "nearest_feature")}
    return {"match": "lumped", "verdict": v, "block": block, "bare": bare}


def _gate_real_part(f, z, elements: list, *, verdict: dict, stack: tuple, kw: dict) -> dict:
    """#82: the gate's matched sweep re-graded with real 0402 parts — the
    whole :func:`~.antenna_gate.antenna_verdict`, not just the in-band bar."""
    from .antenna_gate import antenna_verdict
    from .ifa_real_part import real_part_report

    def judge(zin):
        v = antenna_verdict(f, np.real(zin), np.imag(zin), **{
            **kw, "band_hz": list(kw["band_hz"]) if kw["band_hz"] else None})
        cov = v.get("coverage") or {}
        return {"passed": bool(v["passed"]), "covered_frac": cov.get("covered_frac"),
                "worst_db": cov.get("worst_db"), "reasons": v["reasons"]}
    cov = verdict.get("coverage") or {}
    return real_part_report(f, z, elements, f0_hz=kw["f0_hz"], band_hz=kw["band_hz"],
                            stack=stack, judge=judge, z_tol_ohm=ROBUST_Z_OHM,
                            ideal={"passed": bool(verdict["passed"]),
                                   "covered_frac": cov.get("covered_frac"),
                                   "worst_db": cov.get("worst_db")})
