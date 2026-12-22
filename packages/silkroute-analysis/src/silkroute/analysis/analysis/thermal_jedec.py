"""The known-answer control for the board thermal model — issues SR-617, SR-636, SR-669.

A published theta-JA is measured on a JEDEC test board. Model *that* board with
:func:`kicad_mcp.analysis.thermal.rank_via_arrays`, add the datasheet's
theta-JC, and the total should land on the published figure: the one check of
the board model against a measurement rather than another model.

The datasheet side (:class:`kicad_mcp.datasheets.thermal_table.ThermalData`)
is passed in. This module reads it through its methods and imports nothing of
the parser, so the board model does not depend on datasheet extraction. Moved
here from ``kicad_mcp.datasheets.thermal_table`` by SR-3092.
"""
from __future__ import annotations

from typing import Any

from silkroute.core.thermal_kinds import KIND_LABEL as _KIND_LABEL
from silkroute.core.thermal_kinds import THETA_JA, THETA_JC_BOTTOM

__all__ = ["jedec_board_spec", "jedec_cross_check"]

#: Via counts swept by jedec_cross_check to bound the test-board assumption.
_VIA_SWEEP = (0, 4, 9, 16, 25, 36)


def jedec_board_spec(standard: str = "JESD51-7") -> dict:
    """The JEDEC thermal test board a published theta-JA was measured on.

    This is what makes vendor theta-JA useful despite being non-composable:
    model *this* board in :func:`kicad_mcp.analysis.thermal.rank_via_arrays`,
    add the datasheet's theta-JC, and the total should land on the published
    theta-JA. That gates our board model against the vendor's measurement —
    the first check against something other than another model.

    * **JESD51-7** ("high-K", 2s2p) — 114.3 x 76.2 mm, 4 layers: two 1 oz
      internal planes, two 2 oz outer signal layers, 1.6 mm total.
    * **JESD51-3** ("low-K", 1s) — same outline, 2 layers, 2 oz outer copper
      only, no internal planes.

    Returns kwargs for ``rank_via_arrays`` / ``analyze_thermal``."""
    std = standard.upper().replace(" ", "")
    if std in ("JESD51-7", "JESD517", "2S2P", "HIGH-K", "HIGHK"):
        return {
            "standard": "JESD51-7", "description": "high-K (2s2p) thermal test board",
            "board_area_mm2": 114.3 * 76.2, "board_thickness_mm": 1.6,
            "copper_layers": 4, "outer_cu_um": 70.0, "inner_cu_um": 35.0,
            # ``rank_via_arrays`` takes ONE coverage for every layer, but a 2s2p
            # board is not uniform: the two outer layers are sparse 2 oz trace
            # fan-out, only the two inner layers are solid 1 oz planes. The
            # sheet-conductance-equivalent uniform coverage is
            #   [2*(70um*0.15) + 2*(35um*0.95)] / (2*70um + 2*35um) = 0.42
            # Derived from the JESD51-7 copper specification, NOT fitted to any
            # published theta-JA — see jedec_cross_check for what it then scores.
            "plane_coverage": 0.42,
            # JEDEC specifies still air in a ~1 ft^3 enclosure.
            "top_face_blocked_frac": 0.0,
        }
    if std in ("JESD51-3", "JESD513", "1S", "LOW-K", "LOWK"):
        return {
            "standard": "JESD51-3", "description": "low-K (1s) thermal test board",
            "board_area_mm2": 114.3 * 76.2, "board_thickness_mm": 1.6,
            # 2 layers, 2 oz outer copper, trace fan-out only and no planes.
            # Coverage here is an estimate of the standard trace pattern rather
            # than a computed equivalent, so the low-K control is weaker.
            "copper_layers": 2, "outer_cu_um": 70.0, "inner_cu_um": 35.0,
            "plane_coverage": 0.15,
            "top_face_blocked_frac": 0.0,
        }
    raise ValueError(
        f"unknown JEDEC board standard {standard!r} — use JESD51-7 or JESD51-3")


def jedec_cross_check(
    data: Any,
    pad_size_mm: tuple[float, float] | None = None,
    package: str | None = None,
    standard: str = "JESD51-7",
    n_vias: int = 9,
    has_exposed_pad: bool = True,
    tolerance_pct: float = 25.0,
    footprint_path: str | None = None,
) -> dict:
    """Score our board model against the vendor's own measurement.

    The only external check available to the thermal work: every other gate in
    SR-592 compares one model to another. Here we model the JEDEC board the
    datasheet's theta-JA was measured on, add the datasheet's theta-JC, and see
    whether the total lands on the published theta-JA.

    Note what this can and cannot resolve. The residual is dominated by two
    inputs we are *guessing*: the exposed-pad size and the test board's via
    count. Both are package data (SR-592's other missing input), so a miss here
    is not necessarily a board-model error. Treat it as a coarse sanity gate,
    not a calibration.

    ``data`` is a :class:`kicad_mcp.datasheets.thermal_table.ThermalData`;
    only its ``part``, ``of_kind`` and ``composable_theta_jc`` are read.

    Returns ``{ok, published_theta_ja, modelled_theta_ja, theta_jc, error_pct,
    within_tolerance, board, reason}``. ``ok`` is False when the datasheet lacks
    either half of the comparison."""
    from silkroute.analysis.analysis.thermal import rank_via_arrays

    # SR-636: prefer real geometry over a caller's guess. The assumed pad size was
    # the dominant residual here, and three of four guesses were wrong — two by
    # more than 3x — so a footprint, when available, replaces it outright.
    geom = None
    if footprint_path:
        from silkroute.analysis.analysis.thermal_geometry import thermal_geometry_from_footprint
        geom = thermal_geometry_from_footprint(footprint_path)
        pad_size_mm = tuple(geom.source_size_mm())
        has_exposed_pad = geom.has_exposed_pad
    if pad_size_mm is None:
        msg = "supply pad_size_mm or footprint_path"
        raise ValueError(msg)

    comp = data.composable_theta_jc(package=package, has_exposed_pad=has_exposed_pad)
    ja = data.of_kind(THETA_JA, package)
    if comp["entry"]:
        # The theta-JA beside that theta-JC, not another package's (#585).
        same = ("device", "package_code", "package", "pins")
        ja = [e for e in ja if all(getattr(e, k) == comp["entry"][k] for k in same)]
    # A legacy and a new die in one package, say.
    clash = sorted({e.value_k_w for e in ja if e.jedec_board == ja[0].jedec_board})
    if comp["entry"] and len(clash) > 1:
        return {"ok": False, "reason": (
                    "the datasheet gives several theta-JA figures for "
                    f"{ja[0].variant_label} ({', '.join(map(str, clash))} K/W) and nothing "
                    "says which one goes with its theta-JC"),
                "published_theta_ja": None, "theta_jc": comp["value_k_w"]}
    if comp["value_k_w"] is None or not ja:
        missing = "theta-JC" if comp["value_k_w"] is None else "theta-JA"
        why = f": {comp['reason']}" if comp["value_k_w"] is None else ""
        return {"ok": False, "reason": f"datasheet has no {missing} to compare{why}",
                "published_theta_ja": ja[0].value_k_w if ja else None,
                "theta_jc": comp["value_k_w"]}

    spec = jedec_board_spec(standard)
    kwargs = {k: v for k, v in spec.items() if k not in ("standard", "description")}
    modelled = rank_via_arrays(
        pad_size_mm=pad_size_mm, power_w=1.0, via_counts=[n_vias],
        theta_jc_k_w=comp["value_k_w"], **kwargs,
    )["candidates"][0]["theta_ja_k_w"]

    published = ja[0].value_k_w
    err = 100.0 * (modelled - published) / published

    # SR-669 — is this comparison even valid? Only for an exposed-pad part.
    # Backing the board out of published data (implied = theta_JA - theta_JC)
    # and comparing to what the board model produces:
    #   TPS61235P (EP, JC-bottom)   27.1 vs 27.3   0.99x
    #   TPS25810  (EP, JC-bottom)   35.1 vs 24.5   1.43x
    #   BQ25622   (no EP, JC-top)   18.0 vs 21.5   0.84x
    #   MAX38641  (no EP, JC unq.) 101.6 vs 22.8   4.46x
    # The model tracks the measurement where the composition is sound. Without
    # an exposed pad there is no composable quantity at all: heat leaves through
    # the leads and the junction-to-lead resistance is NOT published, while
    # theta-JC(top) describes the path up through the mould compound. So the
    # 0.84x/4.46x spread is the residual of composing a resistance that does not
    # belong in that series — not board-model error. Report it as a non-gate
    # rather than quoting an error_pct that reads like a verdict.
    gate_valid = bool(comp["kind"] == THETA_JC_BOTTOM)
    if gate_valid:
        gate_reason = ("exposed-pad part with a published theta-JC(bottom) — "
                       "the composed resistance is the real path into the board")
    else:
        gate_reason = (
            f"NOT a valid gate: composed {_KIND_LABEL.get(comp['kind'], comp['kind'])}, "
            "which is not the board path. Without an exposed pad the heat leaves "
            "through the leads and the junction-to-lead resistance is unpublished, "
            "so any error here is dominated by the missing term, not by the board "
            "model (observed 0.84x-4.46x on such parts). Treat error_pct as "
            "informational only.")

    # SR-636: with the pad geometry now read from the footprint, the test board's
    # via count is the dominant remaining unknown — and it is genuinely
    # per-package (each vendor uses that package's recommended land pattern).
    # Sweeping it is more honest than defending one guess: report the envelope,
    # and back out which count would reconcile with the published figure.
    sweep = []
    for nv in _VIA_SWEEP:
        val = rank_via_arrays(
            pad_size_mm=pad_size_mm, power_w=1.0, via_counts=[nv],
            theta_jc_k_w=comp["value_k_w"], **kwargs,
        )["candidates"][0]["theta_ja_k_w"]
        sweep.append({"n_vias": nv, "theta_ja_k_w": round(val, 2)})
    lo = min(s["theta_ja_k_w"] for s in sweep)
    hi = max(s["theta_ja_k_w"] for s in sweep)
    implied = min(sweep, key=lambda s: abs(s["theta_ja_k_w"] - published))
    bracketed = lo <= published <= hi

    return {
        "ok": True,
        "part": data.part,
        "package": ja[0].package,
        "published_theta_ja_k_w": published,
        "published_board": ja[0].jedec_board,
        "theta_jc_k_w": comp["value_k_w"],
        "theta_jc_kind": comp["kind"],
        "modelled_theta_ja_k_w": round(modelled, 2),
        "error_pct": round(err, 1),
        "within_tolerance": abs(err) <= tolerance_pct,
        "tolerance_pct": tolerance_pct,
        "via_sensitivity": {
            "sweep": sweep,
            "theta_ja_range_k_w": [lo, hi],
            "published_is_bracketed": bracketed,
            "implied_n_vias": implied["n_vias"],
            "note": ("the test board's via count is not published; the range is "
                     "what our model spans across plausible counts, and "
                     "implied_n_vias is the count that would reconcile"),
        },
        "board": {"standard": spec["standard"], "description": spec["description"],
                  "n_vias_assumed": n_vias, "pad_size_mm": list(pad_size_mm)},
        "geometry": (geom.to_dict() if geom else None),
        "geometry_source": ("footprint" if geom else "caller_assumption"),
        # SR-669: the comparison is only physically meaningful when the part has
        # an exposed pad, because only then is the composed theta-JC actually
        # the path into the board.
        "gate_valid": gate_valid,
        "gate_valid_reason": gate_reason,
        "caveat": (
            "test-board via count is still assumed; "
            + ("heat-source geometry was read from the footprint"
               if geom else
               "exposed-pad size is a caller assumption and dominates the residual")),
    }
