"""``resolve_stackup`` and the controlled-impedance auto-stackup behind it (Phase 14d, Thread B).

Split out of :mod:`board_spec` (SR-1684); re-exported there.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Optional

from .board_spec_fabs import (
    _DEFAULT_PROFILE_KEY,
    FAB_PROFILES,
)
from .board_spec_model import (
    BoardSpec,
    DesignRules,
    StackupLayer,
)
from .board_spec_profiles import (
    FabProfile,
)
from .board_spec_rules import (
    _base_stackup,
    resolve_design_rules,
)
from .fab_capabilities import fab_floor
from .impedance_width import back_solves_heights, holds_stackup, solve_impedance_widths


def resolve_stackup(board: BoardSpec) -> list[StackupLayer]:
    """The stackup the emitter writes: the base stackup, with dielectric heights
    back-solved to hit each ``impedance_target`` when ``controlled_impedance``
    is set. With no targets (or CI off) this is the base stackup unchanged, so
    the byte-identical canary holds; so is ``impedance_solve: "width"`` (SR-2555)."""
    if back_solves_heights(board):
        return solve_impedance_stackup(board)["stackup"]
    return _base_stackup(board)


# --- controlled-impedance auto-stackup (Phase 14d, Thread B) ---------------

# Dielectric height bounds for a sane FR4 stackup. A solved height outside this
# range is emitted anyway but flagged — the fab can't laminate sub-30µm prepreg
# or a 3mm single dielectric on a normal board.
_MIN_DIELECTRIC_MM = 0.03
_MAX_DIELECTRIC_MM = 3.0
# Floor an absorbing (thickness-preserving) dielectric can't drop below.
_ABSORBER_FLOOR_MM = 0.05
# A solved net is "on target" within this band. The models are within 1.5 % of
# a 2-D solver (SR-3037); the band also covers what they leave out (solder mask,
# etch shape), so it is not tightened to the models' own accuracy.
_CI_TOLERANCE_PCT = 10.0


def _target_field(t: dict, *names: str, default=None):
    """First present key among ``names`` in a target dict (forgiving aliases)."""
    for n in names:
        if n in t and t[n] is not None:
            return t[n]
    return default


def _dielectric_span(stackup: list[StackupLayer], a_idx: int, b_idx: int
                     ) -> tuple[float, list[int], Optional[float]]:
    """(total dielectric thickness, dielectric indices, mean εr) strictly
    between two copper indices."""
    lo, hi = sorted((a_idx, b_idx))
    total, idxs, eps_vals = 0.0, [], []
    for k in range(lo + 1, hi):
        if stackup[k].kind == "dielectric":
            total += stackup[k].thickness_mm
            idxs.append(k)
            if stackup[k].epsilon_r:
                eps_vals.append(stackup[k].epsilon_r)
    eps = sum(eps_vals) / len(eps_vals) if eps_vals else None
    return total, idxs, eps


def solve_impedance_stackup(board: BoardSpec, *,
                            design_rules: Optional[DesignRules] = None) -> dict:
    """Back-solve dielectric heights so each ``impedance_target`` net hits its
    target Z0, then preserve total board thickness by absorbing the delta.

    Each target is ``{"net", "z0", "kind"?, "layer"?, "width_mm"?}``:

    * ``net`` — the net name (informational; the geometry is per *layer*).
    * ``z0`` — target characteristic impedance in Ω.
    * ``layer`` — the signal copper layer (default ``"F.Cu"``). An **outer**
      copper layer is solved as microstrip (the single dielectric to the
      adjacent plane is set); an **interior** layer is solved as symmetric
      stripline (the two flanking dielectrics are set to ``(b−t)/2`` each).
    * ``width_mm`` — the routed trace width; defaults to the resolved Default
      net-class track width (the width the autorouter will use).
    * ``kind`` — informational/override; the model is otherwise picked from the
      layer's position (outer→microstrip, interior→stripline).

    Returns ``{stackup, base_thickness_mm, thickness_mm, targets, warnings}``.
    ``targets`` carries each net's solved height, the dielectric(s) it set, and
    the *achieved* Z0 (recomputed from the final geometry) with an ``ok`` flag.
    The returned ``stackup`` is a fresh list — the shared profile defaults are
    never mutated.

    ``board.impedance_solve: "width"`` (SR-2555) holds the stackup and solves the
    widths instead (:func:`.impedance_width.solve_impedance_widths`).
    """
    if holds_stackup(board):
        return solve_impedance_widths(board, design_rules=design_rules)
    from ..analysis.tline import (  # lazy: avoid import cycle at module load
        OutsideModelRange, layer_geometry, line_reading, solve_height_for_z0,
        solved_for_fields,
    )
    from .board_spec_mask import analysis_stack, resolve_mask

    mask = resolve_mask(board)

    dr = design_rules or resolve_design_rules(board)
    default_w = dr.default_track_width_mm or 0.2

    # Work on a deep copy so the profile's shared default stackup is untouched.
    stackup = [replace(l) for l in _base_stackup(board)]
    base_thickness = sum(l.thickness_mm for l in stackup)
    copper_idx = [i for i, l in enumerate(stackup) if l.kind == "copper"]
    name_to_idx = {stackup[i].name: i for i in copper_idx}

    warnings: list[str] = []
    # demanded[diel_index] = (thickness_mm, owning_net) — first writer wins.
    demanded: dict[int, tuple[float, str]] = {}
    pending: list[dict] = []  # per-target bookkeeping for the final report

    from .diff_pair_impedance import is_differential_target
    for t in board.impedance_targets:
        if is_differential_target(t):
            continue        # SR-2641: a pair's width is solved per class, not here
        net = str(_target_field(t, "net", "name", default="?"))
        z0_raw = _target_field(t, "z0", "z0_ohm", "impedance_ohm")
        if z0_raw is None:
            warnings.append(f"impedance target for {net!r} has no 'z0' — skipped")
            continue
        z0 = float(z0_raw)
        layer = str(_target_field(t, "layer", default="F.Cu"))
        width = float(_target_field(t, "width_mm", "width", default=default_w))

        idx = name_to_idx.get(layer)
        if idx is None:
            warnings.append(
                f"impedance target {net!r}: layer {layer!r} not a copper layer "
                f"in the stackup — skipped")
            continue
        pos = copper_idx.index(idx)
        t_cu = stackup[idx].thickness_mm or 0.035
        outer = pos == 0 or pos == len(copper_idx) - 1

        if outer:
            neighbour = copper_idx[1] if pos == 0 else copper_idx[-2]
            _, diel_idxs, eps = _dielectric_span(stackup, idx, neighbour)
            if len(diel_idxs) != 1 or eps is None:
                warnings.append(
                    f"impedance target {net!r}: cannot resolve a single "
                    f"microstrip dielectric under {layer!r} — skipped")
                continue
            # SR-3120: under a declared mask the height is solved for the
            # masked impedance — the line's.
            h = solve_height_for_z0(z0, width, t_cu, eps, kind="microstrip", mask=mask)
            demands = {diel_idxs[0]: h}
            kind, solved = "microstrip", h
        else:
            above, below = copper_idx[pos - 1], copper_idx[pos + 1]
            _, up_idxs, eps_a = _dielectric_span(stackup, above, idx)
            _, dn_idxs, eps_b = _dielectric_span(stackup, idx, below)
            if len(up_idxs) != 1 or len(dn_idxs) != 1 or eps_a is None or eps_b is None:
                warnings.append(
                    f"impedance target {net!r}: cannot resolve a symmetric "
                    f"stripline cavity around {layer!r} — skipped")
                continue
            eps = (eps_a + eps_b) / 2.0
            b = solve_height_for_z0(z0, width, t_cu, eps, kind="stripline")
            half = max((b - t_cu) / 2.0, _MIN_DIELECTRIC_MM)
            demands = {up_idxs[0]: half, dn_idxs[0]: half}
            kind, solved = "stripline", b

        # First-writer-wins on any shared dielectric; later conflicts warn.
        applied = True
        for di, th in demands.items():
            if di in demanded and abs(demanded[di][0] - th) > 1e-6:
                warnings.append(
                    f"impedance target {net!r}: dielectric {stackup[di].name!r} "
                    f"already set by net {demanded[di][1]!r} to a different "
                    f"height — keeping the first; {net!r} not fully applied")
                applied = False
            else:
                demanded.setdefault(di, (th, net))
        if not (_MIN_DIELECTRIC_MM <= solved <= _MAX_DIELECTRIC_MM):
            warnings.append(
                f"impedance target {net!r}: solved {kind} height "
                f"{solved:.4f}mm is outside the manufacturable range "
                f"[{_MIN_DIELECTRIC_MM}, {_MAX_DIELECTRIC_MM}]mm")
        pending.append({
            "net": net, "z0_ohm": z0, "kind": kind, "layer": layer,
            "width_mm": width, "solved_height_mm": round(solved, 4),
            "dielectrics": [stackup[di].name for di in demands],
            "applied": applied,
        })

    # Apply the demanded heights onto the copied stackup.
    for di, (th, _net) in demanded.items():
        stackup[di] = replace(stackup[di], thickness_mm=th)

    # Preserve total board thickness: absorb the net delta into the thickest
    # dielectric NOT pinned by a target (typically the core). If none exists or
    # it would underflow, let the thickness float and say so.
    delta = sum(l.thickness_mm for l in stackup) - base_thickness
    if abs(delta) > 1e-9:
        free = [i for i, l in enumerate(stackup)
                if l.kind == "dielectric" and i not in demanded]
        absorber = max(free, key=lambda i: stackup[i].thickness_mm, default=None)
        if absorber is None:
            warnings.append(
                "no free dielectric to preserve board thickness — total "
                f"thickness drifted to {base_thickness + delta:.4f}mm")
        else:
            new_th = stackup[absorber].thickness_mm - delta
            if new_th < _ABSORBER_FLOOR_MM:
                warnings.append(
                    f"absorbing dielectric {stackup[absorber].name!r} would go "
                    f"below {_ABSORBER_FLOOR_MM}mm — total thickness drifted to "
                    f"{base_thickness + delta:.4f}mm")
            else:
                stackup[absorber] = replace(stackup[absorber], thickness_mm=new_th)

    # Recompute the achieved Z0 of each target from the final geometry — the
    # honest "what did we actually emit" measurement (the oracle, in-process).
    si_stack = analysis_stack(board, stackup)
    targets_report: list[dict] = []
    for p in pending:
        geo = layer_geometry(si_stack, p["layer"])
        achieved = None
        refused: dict = {}
        basis: dict = {}
        if geo is not None:
            # SR-3037: read back with the model every other reader uses, at the
            # trace's real offset — a cavity a shared dielectric left lopsided
            # is reported as what it is, not as the centred line that was asked.
            try:
                reading = line_reading(geo, p["width_mm"])
                achieved, basis = reading["line_ohm"], solved_for_fields(reading)
            except OutsideModelRange as exc:
                refused = {"status": exc.status, "reason": "; ".join(exc.reasons)}
                warnings.append(
                    f"impedance target {p['net']!r}: the solved geometry is "
                    f"outside the impedance model's validated range "
                    f"({refused['reason']}) — no achieved Z0 is reported")
        ok = (achieved is not None
              and abs(achieved - p["z0_ohm"]) / p["z0_ohm"] * 100.0 <= _CI_TOLERANCE_PCT)
        targets_report.append({
            **p,
            "achieved_z0_ohm": round(achieved, 2) if achieved is not None else None,
            "ok": bool(ok),
            **basis,
            **refused,
        })

    # SR-493: nothing above bounds the BOARD, only the dielectrics — so a
    # plausible request can be satisfied by making the board thinner than rigid
    # FR4 is manufactured in. Check the back-solved total against the fab's
    # laminate floor and say so loudly, with the width that WOULD work at that
    # floor (the actionable half — "that width is not achievable on 2 layers at
    # a buildable thickness, use this one instead").
    final_thickness = sum(l.thickness_mm for l in stackup)
    profile = FAB_PROFILES.get(board.fab_profile or _DEFAULT_PROFILE_KEY)
    thinnest = fab_floor(profile, "min_board_thickness_mm") if profile is not None else None
    if thinnest is not None and final_thickness < thinnest - 1e-9:
        hint = _impedance_thickness_hint(board, profile)
        warnings.append(
            f"back-solved board thickness {final_thickness:.4f}mm is BELOW the "
            f"{profile.key} laminate floor of {thinnest}mm "
            f"— rigid FR4 is not made this thin, so this stackup cannot be "
            f"manufactured as specified" + (f"; {hint}" if hint else "")
        )

    return {
        "stackup": stackup,
        "base_thickness_mm": round(base_thickness, 4),
        "thickness_mm": round(final_thickness, 4),
        "manufacturable_thickness": (
            thinnest is None or final_thickness >= thinnest - 1e-9),
        "min_board_thickness_mm": thinnest,
        "targets": targets_report,
        "warnings": warnings,
    }


def _impedance_thickness_hint(board: BoardSpec, profile: FabProfile) -> str:
    """Issue SR-493 — "that width is not achievable at a buildable thickness; use
    this one instead".

    For each impedance target, the trace width that WOULD hit its Z0 if the
    board were built at the profile's thinnest laminate. Never raises: this is
    an error-message garnish, and a failure to compute it must not replace a
    clear thickness violation with a traceback.
    """
    try:
        from ..analysis.tline import layer_geometry, solve_width_for_z0
        from .board_spec_mask import analysis_stack

        stackup = _base_stackup(board)
        copper_total = sum(l.thickness_mm for l in stackup if l.kind == "copper")
        thinnest = fab_floor(profile, "min_board_thickness_mm")
        headroom = thinnest - copper_total
        if headroom <= 0.0:
            return ""
        si = analysis_stack(board, stackup)
        parts: list[str] = []
        for t in board.impedance_targets:
            z0_raw = _target_field(t, "z0", "z0_ohm", "impedance_ohm")
            if z0_raw is None:
                continue
            net = str(_target_field(t, "net", "name", default="?"))
            layer = str(_target_field(t, "layer", default="F.Cu"))
            width = _target_field(t, "width_mm", "width")
            geo = layer_geometry(si, layer)
            if geo is None:
                continue
            achievable = solve_width_for_z0(
                float(z0_raw), headroom, geo["copper_thickness_mm"],
                geo["eps_r"], kind=geo["kind"])
            asked = f" (not {float(width):g}mm)" if width is not None else ""
            parts.append(
                f"{net!r} needs ~{achievable:.2f}mm of width{asked} to hit "
                f"{float(z0_raw):g}Ω at {thinnest}mm")
        return "; ".join(parts)
    except Exception:  # noqa: BLE001 — a hint must never sink the real error
        return ""
