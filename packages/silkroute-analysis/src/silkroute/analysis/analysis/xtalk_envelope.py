"""Where the coupling models were measured, and whether a geometry is inside it.

Moved out of ``openems/xtalk.py`` in SR-3088 (epic SR-3084) so the impedance
calculator (``analysis.impedance``) can report the envelope without importing
the openEMS package, which sits a layer above it. ``openems.xtalk`` re-exports
both names, so ``kicad_mcp.openems.xtalk.envelope_check`` still works.

Pure data and pure math: the table holds the extremes of grids that were
really solved, and :func:`envelope_check` compares a geometry against them.
"""
from __future__ import annotations

__all__ = ["CALIBRATED_ENVELOPES", "envelope_check"]

#: Where the coupling terms were actually measured, per kind.  These are the
#: extremes of grids that were really solved — not theoretical validity claims.
#: Outside them the model is extrapolating, which is exactly where the
#: width-blindness bites.  Stripline was added by SR-590 item 2; before that it
#: had no measured points at all and this structure had no stripline entry.
CALIBRATED_ENVELOPES: dict[str, dict] = {
    "microstrip": {
        "s_over_h": (0.5, 3.0),
        "w_over_h": (0.5, 2.0),
        "source": ("design/openems_next_fext_calibration_2026-07-11.md + "
                   "design/xtalk_width_grid_2026-07-27.md (item 4)"),
        "caveat": ("the s/h = 3 edge sits only ~7x above the measured "
                   "instrument floor — see MEASURED_NEXT_FLOOR_LIN"),
    },
    "stripline": {
        # SR-590 item 2 — the first stripline points ever measured (16-point grid
        # on the SR-609 rig). s/b stops at 2.0 because that is where the
        # INSTRUMENT stops being trustworthy (at 3.0 reciprocity degrades past
        # 1 dB), not where the physics stops.
        "s_over_h": (0.25, 2.0),
        "w_over_h": (0.25, 1.0),
        "source": "design/xtalk_stripline_grid_2026-07-27.md (item 2)",
        "caveat": ("the SHIPPED IPC terms over-predict here by 24-351%; use "
                   "impedance.coupled_stripline_coupling_width_aware"),
    },
}


def envelope_check(width_mm: float, gap_mm: float, h_mm: float,
                   *, kind: str = "microstrip") -> dict:
    """Is this geometry inside the region the coupling model was measured on?

    Compares (s/h, w/h) — or (s/b, w/b) for stripline — against the measured
    span for that kind in :data:`CALIBRATED_ENVELOPES`. Outside it the model is
    extrapolating, which is exactly where the width-blind form's residual bites.
    Pure math.

    Both kinds now have measured envelopes: microstrip from SR-91 + the SR-590
    width grid, stripline from the SR-590 item-2 grid on the SR-609 rig. An
    unrecognised ``kind`` is reported as uncalibrated rather than assumed safe.

    Returns ``{within, kind, s_over_h, w_over_h, envelope, violations}``, where
    ``violations`` is a list of human-readable reasons (empty when ``within``).
    """
    if h_mm <= 0 or width_mm <= 0 or gap_mm < 0:
        raise ValueError("width_mm/h_mm must be > 0 and gap_mm >= 0")
    s_over_h = gap_mm / h_mm
    w_over_h = width_mm / h_mm
    violations: list[str] = []
    env = CALIBRATED_ENVELOPES.get(kind)
    if env is None:
        violations.append(
            f"kind={kind!r} has no measured envelope; calibrated kinds are "
            f"{sorted(CALIBRATED_ENVELOPES)}")
        env = {}
    for label, val in (("s_over_h", s_over_h), ("w_over_h", w_over_h)):
        if label not in env:
            continue
        lo, hi = env[label]
        if not (lo <= val <= hi):
            violations.append(
                f"{label}={val:.3f} outside the measured [{lo}, {hi}] for "
                f"{kind} — the model is extrapolating here")
    return {
        "within": not violations,
        "kind": kind,
        "s_over_h": round(s_over_h, 4),
        "w_over_h": round(w_over_h, 4),
        "envelope": {k: (list(v) if isinstance(v, tuple) else v)
                     for k, v in dict(env, kind=kind).items()},
        "violations": violations,
    }
