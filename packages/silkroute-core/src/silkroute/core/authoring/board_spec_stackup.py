"""Default 2/4/6/N-layer stackups, copper layer names, plane assignment, the target-thickness
solver.

Split out of :mod:`board_spec` (SR-1684); re-exported there.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

from .board_spec_model import (
    BoardSpec,
    StackupLayer,
)


def _fr4(name: str, thickness_mm: float, dtype: str) -> StackupLayer:
    """FR4 dielectric layer, solar_charger's material constants."""
    return StackupLayer(
        name=name, kind="dielectric", thickness_mm=thickness_mm,
        material="FR4", epsilon_r=4.5, loss_tangent=0.02, dielectric_type=dtype,
    )


def _cu(name: str) -> StackupLayer:
    """1 oz copper layer (0.035 mm), the solar_charger value."""
    return StackupLayer(name=name, kind="copper", thickness_mm=0.035)


def _stackup_2layer() -> list[StackupLayer]:
    # F.Cu / FR4 core ~1.53 / B.Cu — total ~1.6 mm.
    return [_cu("F.Cu"), _fr4("dielectric 1", 1.53, "core"), _cu("B.Cu")]


def _stackup_4layer() -> list[StackupLayer]:
    # Anchored on solar_charger: prepreg 0.1 / core 1.24 / prepreg 0.1 — ~1.6 mm.
    return [
        _cu("F.Cu"),
        _fr4("dielectric 1", 0.1, "prepreg"),
        _cu("In1.Cu"),
        _fr4("dielectric 2", 1.24, "core"),
        _cu("In2.Cu"),
        _fr4("dielectric 3", 0.1, "prepreg"),
        _cu("B.Cu"),
    ]


def _stackup_6layer() -> list[StackupLayer]:
    # Symmetric 6-copper stack (~1.51 mm): the 4-layer prepreg/core/prepreg
    # pattern extended with two more inner planes around a thick centre core.
    # Copper ordinals F=0/In1=4/In2=6/In3=8/In4=10/B=2 are written by
    # pcb_writer._emit_layers (verified against a real pcbnew 10.0.0 board).
    return [
        _cu("F.Cu"),
        _fr4("dielectric 1", 0.1, "prepreg"),   # F.Cu  → In1.Cu
        _cu("In1.Cu"),
        _fr4("dielectric 2", 0.2, "core"),      # In1.Cu → In2.Cu
        _cu("In2.Cu"),
        _fr4("dielectric 3", 0.7, "core"),      # In2.Cu → In3.Cu (centre)
        _cu("In3.Cu"),
        _fr4("dielectric 4", 0.2, "core"),      # In3.Cu → In4.Cu
        _cu("In4.Cu"),
        _fr4("dielectric 5", 0.1, "prepreg"),   # In4.Cu → B.Cu
        _cu("B.Cu"),
    ]


# Physical floors for the generic N-layer builder. A fab can't laminate
# arbitrarily-thin core between planes; 0.05 mm is a conservative floor
# (matches _ABSORBER_FLOOR_MM in the CI solver below).
_NLAYER_OUTER_PREPREG_MM = 0.1
_NLAYER_MIN_CORE_MM = 0.05
_NLAYER_COPPER_MM = 0.035


def _stackup_nlayer(n: int, target_thickness_mm: float = 1.6) -> list[StackupLayer]:
    """Symmetric N-copper FR4 stackup aiming at ``target_thickness_mm``.

    Pattern: 0.1 mm prepreg behind each outer copper, the remaining
    (n−3) dielectrics equal-thickness cores splitting what's left of the
    target. Cores are floored at 0.05 mm — very high counts therefore come
    out thicker than the target rather than physically impossible (the
    result's real total is whatever the layers sum to; a target-thickness
    *solver* is a separate SR-92 increment).

    The hand-tuned 2/4/6 stacks (anchored on solar_charger and the pcbnew
    reference board) are kept verbatim in ``default_stackups``; this builder
    serves N ≥ 8 and explicit calls.
    """
    # Even counts only — that is KiCad's own constraint, not ours: the
    # .kicad_pcb copper-layer table takes even counts 2-32, so an odd stack
    # could never be emitted. (The issue SR-92 "odd where a fab allows" residual
    # closes against this; asymmetric dielectric DISTRIBUTIONS are already
    # covered by an explicit ``stackup`` list + the target-thickness solver.)
    if n < 2 or n % 2 != 0:
        raise ValueError(f"n-layer stackup needs an even copper count >= 2, got {n}")
    copper_total = n * _NLAYER_COPPER_MM
    if n == 2:
        core = max(target_thickness_mm - copper_total, _NLAYER_MIN_CORE_MM)
        return [_cu("F.Cu"), _fr4("dielectric 1", round(core, 4), "core"),
                _cu("B.Cu")]
    n_cores = n - 3
    core_budget = (target_thickness_mm - copper_total
                   - 2 * _NLAYER_OUTER_PREPREG_MM)
    core_mm = max(core_budget / n_cores, _NLAYER_MIN_CORE_MM)
    names = (["F.Cu"] + [f"In{i}.Cu" for i in range(1, n - 1)] + ["B.Cu"])
    out: list[StackupLayer] = []
    for i, name in enumerate(names):
        out.append(_cu(name))
        if i == len(names) - 1:
            break
        first_or_last = i == 0 or i == len(names) - 2
        out.append(_fr4(
            f"dielectric {i + 1}",
            _NLAYER_OUTER_PREPREG_MM if first_or_last else round(core_mm, 4),
            "prepreg" if first_or_last else "core",
        ))
    return out


# --- SR-92 session 2: plane-assignment policy ---------------------------------


def copper_layer_names(layer_count: int) -> list[str]:
    """Copper layer names top→bottom for any even ``layer_count`` — F.Cu,
    In1..In(N−2).Cu in stack order, then B.Cu (KiCad-10 naming). The
    authoritative copy (``pcb_writer._copper_layer_names`` delegates here)."""
    inner = [f"In{i}.Cu" for i in range(1, max(layer_count - 1, 1))]
    return ["F.Cu"] + inner + ["B.Cu"]


@dataclass(frozen=True)
class PlaneAssignment:
    """Which copper layers the pour generator treats as planes vs signal.

    ``gnd_layers`` — layers that get the GND return-plane pour.
    ``power_layers`` — layers designated for a power-rail plane (at most one
        today: the dominant rail; empty when power planes weren't requested or
        the board has no inner layers).
    ``signal_layers`` — everything else, top→bottom.
    ``policy`` — ``"legacy"`` (the pre-SR-92 hand assignment, kept verbatim for
        2/4/6-layer byte-identity) or ``"gnd_adjacency"`` (N ≥ 8).
    """
    layers: int
    gnd_layers: tuple[str, ...]
    power_layers: tuple[str, ...]
    signal_layers: tuple[str, ...]
    policy: str

    def to_dict(self) -> dict:
        return {
            "layers": self.layers,
            "policy": self.policy,
            "gnd_layers": list(self.gnd_layers),
            "power_layers": list(self.power_layers),
            "signal_layers": list(self.signal_layers),
        }


def assign_planes(layer_count: int, *, want_power: bool = False) -> PlaneAssignment:
    """Deterministic plane assignment over ``layer_count`` copper layers.

    **2/4/6-layer (policy ``"legacy"``)** reproduces the pre-SR-92 hardcoded
    behavior exactly (the byte-identity canary): 2-layer pours GND on B.Cu;
    4/6-layer pour GND on In1.Cu (adjacent to the F.Cu signal layer) and, when
    ``want_power``, the dominant power rail on In2.Cu.

    **N ≥ 8 (policy ``"gnd_adjacency"``)** generalizes that convention:

    * In1.Cu and In(N−2).Cu are GND — the symmetric outer pair, so both
      external signal layers have an adjacent return plane.
    * ``want_power`` puts the power plane on In2.Cu, tightly paired with the
      In1.Cu GND plane (interplane capacitance), extending the 4/6-layer
      convention.
    * Remaining inner layers are signal, except that a greedy top→down sweep
      inserts additional GND planes so **every signal layer is adjacent to a
      GND plane** (a signal layer whose neighbours are both non-GND converts
      its lower neighbour to GND — the classic interval cover, deterministic).

    8-layer with power therefore comes out SIG/GND/PWR/SIG/GND/SIG/GND/SIG —
    a standard fab stack. Purely a *pour policy*: it never changes the layer
    table or stackup, only which layers ``generate_pours`` fills.
    """
    if layer_count < 2 or layer_count % 2 != 0:
        raise ValueError(
            f"plane assignment needs an even layer count >= 2, got {layer_count}")
    names = copper_layer_names(layer_count)
    if layer_count == 2:
        return PlaneAssignment(
            layers=2, gnd_layers=("B.Cu",), power_layers=(),
            signal_layers=("F.Cu",), policy="legacy")
    if layer_count in (4, 6):
        power = ("In2.Cu",) if want_power else ()
        signal = tuple(n for n in names
                       if n != "In1.Cu" and n not in power)
        return PlaneAssignment(
            layers=layer_count, gnd_layers=("In1.Cu",), power_layers=power,
            signal_layers=signal, policy="legacy")

    # N >= 8: GND-adjacency cover over the inner layers In1..InM (M = N-2).
    m = layer_count - 2
    role = {k: "signal" for k in range(1, m + 1)}
    role[1] = role[m] = "gnd"
    if want_power:
        role[2] = "power"
    for k in range(2, m):
        if (role[k] == "signal"
                and role[k - 1] != "gnd" and role[k + 1] != "gnd"):
            role[k + 1] = "gnd"
    gnd = tuple(f"In{k}.Cu" for k in range(1, m + 1) if role[k] == "gnd")
    power = tuple(f"In{k}.Cu" for k in range(1, m + 1) if role[k] == "power")
    signal = tuple(n for n in names if n not in gnd and n not in power)
    return PlaneAssignment(
        layers=layer_count, gnd_layers=gnd, power_layers=power,
        signal_layers=signal, policy="gnd_adjacency")


# --- SR-92 session 2/3: target-thickness solver + per-layer copper weight -----

# 1 oz/ft² copper plates to ~35 µm — the constant every default stack uses.
_OZ_COPPER_MM = 0.035


def _resolve_copper_weights(board: BoardSpec,
                            stackup: list[StackupLayer]) -> list[StackupLayer]:
    """Apply per-layer / board-level copper weights onto ``stackup``.

    Resolution per copper layer: its own ``copper_weight_oz``, else the
    board's ``inner_copper_weight_oz`` (inner layers) / ``copper_weight_oz``
    (outer layers, and the inner fallback), else keep the layer's explicit
    thickness. Returns the input list unchanged when nothing resolves (the
    byte-identity fast path); otherwise a fresh list — shared profile
    defaults are never mutated.
    """
    copper_idx = [i for i, l in enumerate(stackup) if l.kind == "copper"]
    outer = {copper_idx[0], copper_idx[-1]} if copper_idx else set()
    out: list[StackupLayer] = list(stackup)
    changed = False
    for i in copper_idx:
        layer = stackup[i]
        oz = layer.copper_weight_oz
        if oz is None:
            if i in outer:
                oz = board.copper_weight_oz
            else:
                oz = (board.inner_copper_weight_oz
                      if board.inner_copper_weight_oz is not None
                      else board.copper_weight_oz)
        if oz is None:
            continue
        th = round(_OZ_COPPER_MM * float(oz), 4)
        if abs(th - layer.thickness_mm) > 1e-9 or layer.copper_weight_oz != oz:
            out[i] = replace(layer, thickness_mm=th, copper_weight_oz=float(oz))
            changed = True
    return out if changed else stackup


def solve_target_thickness(stackup: list[StackupLayer],
                           target_mm: float) -> list[StackupLayer]:
    """Re-derive dielectric heights so the stack total hits ``target_mm``.

    Copper thicknesses are fixed (they're set by weight/process, not by the
    lamination budget); every dielectric scales **proportionally** — which
    preserves a symmetric stack's symmetry — subject to the 0.05 mm
    per-dielectric floor from the generic builder. Dielectrics that would
    scale below the floor are pinned there and the remaining budget is
    redistributed over the rest (iterative water-filling). The final rounding
    residue (layers are rounded to 4 decimals) is absorbed into the middle
    dielectric so the emitted total matches the target exactly whenever the
    floor allows.

    Raises ``ValueError`` when the target is infeasible for this stack — the
    message reports the feasible minimum (copper + floors).
    """
    n_copper = sum(1 for l in stackup if l.kind == "copper")
    copper_total = sum(l.thickness_mm for l in stackup if l.kind == "copper")
    diel_idx = [i for i, l in enumerate(stackup) if l.kind == "dielectric"]
    if not diel_idx:
        raise ValueError("stackup has no dielectric layers to solve")
    min_total = copper_total + len(diel_idx) * _NLAYER_MIN_CORE_MM
    if target_mm < min_total - 1e-9:
        raise ValueError(
            f"target_thickness_mm {target_mm:g} is infeasible for this "
            f"{n_copper}-copper stack: feasible minimum is {min_total:.4f} mm "
            f"({copper_total:.4f} copper + {len(diel_idx)} dielectrics at the "
            f"{_NLAYER_MIN_CORE_MM} mm floor)")

    budget = target_mm - copper_total
    # Degenerate zero-thickness dielectrics can't scale proportionally —
    # weight them equally instead.
    base = {i: (stackup[i].thickness_mm if stackup[i].thickness_mm > 0 else 1.0)
            for i in diel_idx}
    free = set(diel_idx)
    pinned: dict[int, float] = {}
    scale = 1.0
    while free:
        wsum = sum(base[i] for i in free)
        remaining = budget - sum(pinned.values())
        scale = remaining / wsum
        newly = [i for i in free
                 if base[i] * scale < _NLAYER_MIN_CORE_MM - 1e-12]
        if not newly:
            break
        for i in newly:
            free.remove(i)
            pinned[i] = _NLAYER_MIN_CORE_MM
    solved = dict(pinned)
    for i in free:
        solved[i] = round(base[i] * scale, 4)

    # Absorb the rounding residue into the middle dielectric (keeps a
    # palindromic stack palindromic — the dielectric count is odd on every
    # alternating copper/dielectric stack).
    total = copper_total + sum(solved.values())
    residue = round(target_mm - total, 4)
    if abs(residue) >= 5e-5:
        mid = diel_idx[len(diel_idx) // 2]
        bumped = round(solved[mid] + residue, 4)
        if bumped >= _NLAYER_MIN_CORE_MM - 1e-12:
            solved[mid] = bumped

    return [replace(l, thickness_mm=solved[i]) if i in solved else l
            for i, l in enumerate(stackup)]
