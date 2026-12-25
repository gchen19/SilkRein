"""Board density / technology class (SR-352): passive-size policy and the component-size check.

Split out of :mod:`board_spec` (SR-1684); re-exported there.
"""
from __future__ import annotations

from typing import Optional

from .board_spec_fabs import (
    _PASSIVE_SIZE_ORDER,
    can_assemble_package,
)
from .board_spec_model import (
    DesignRules,
)
from .board_spec_profiles import (
    FabProfile,
)
from .fab_capabilities import fab_floor

# --- board density / technology class (issue SR-352) --------------------------
#
# ``BoardSpec.density`` selects an IPC-2222 producibility level, which maps to
# the default chip-passive package per value class. Only the two-pad chip
# classes are density-steered (R / C / L / thermistor / ferrite); diode, LED
# and crystal keep the authoring default — their real packages aren't imperial
# chip sizes, and the V1 mapping is a placeholder either way (11c).
#
# Level "B" is EXACTLY the repo's historical defaults (the same IPC "density
# B" nominal the footprint generators bake in), so ``density: "B"`` is a
# stated no-op and ``density: None`` (legacy) never consults this table at
# all — the no-density path stays byte-identical.
#
# No level maps to 01005: its 0.10 mm inter-pad gap is below every standard
# profile's clearance floor (finest is JLCPCB's 0.127 mm), so a default policy
# must not pick it. An agent can still request 01005 explicitly per part —
# and :func:`validate_against_fab` will reject it under a standard profile
# (see :func:`check_component_sizes`; HDI profiles are issue SR-371).

PASSIVE_DENSITY_LEVELS: tuple[str, ...] = ("A", "B", "C")

PASSIVE_DENSITY_POLICY: dict[str, dict[str, str]] = {
    # A — general producibility: >= 0603 chip parts (hand-rework friendly).
    "A": {"resistor": "0603", "capacitor": "0805", "inductor": "1206",
          "thermistor": "0805", "ferrite": "0805"},
    # B — moderate density: the historical authoring defaults, verbatim.
    "B": {"resistor": "0402", "capacitor": "0805", "inductor": "1206",
          "thermistor": "0805", "ferrite": "0805"},
    # C — high density: the finest packages every standard-tier fab profile
    # can both etch (0201 gap 0.18 mm > 0.127 mm floor) and assemble
    # (JLCPCB standard SMT places down to 0201).
    "C": {"resistor": "0201", "capacitor": "0402", "inductor": "0805",
          "thermistor": "0201", "ferrite": "0402"},
}


def normalize_density(value) -> Optional[str]:
    """Canonicalize a ``density`` value: ``None`` passes through; a level
    letter is upper-cased and checked against :data:`PASSIVE_DENSITY_LEVELS`.
    Raises ``ValueError`` on anything else (typos must not silently fall back
    to the default policy)."""
    if value is None:
        return None
    level = str(value).strip().upper()
    if level not in PASSIVE_DENSITY_LEVELS:
        raise ValueError(
            f"density {value!r} not recognized "
            f"(accepted: {list(PASSIVE_DENSITY_LEVELS)}, or omit for the "
            f"legacy defaults)")
    return level


def density_passive_sizes(density: Optional[str]) -> Optional[dict[str, str]]:
    """The per-class chip-passive package map for a density level; ``None``
    for no density (legacy defaults apply). Raises on an unknown level."""
    level = normalize_density(density)
    if level is None:
        return None
    return dict(PASSIVE_DENSITY_POLICY[level])


def density_smallest_package(density: Optional[str]) -> Optional[str]:
    """The smallest package a density level's policy will pick (the value the
    fab's assembly/clearance floors must clear), or ``None`` for no density."""
    sizes = density_passive_sizes(density)
    if not sizes:
        return None
    return max(sizes.values(), key=_PASSIVE_SIZE_ORDER.index)


def _passive_pad_gaps() -> dict[str, float]:
    """Emitter family -> inter-pad copper gap (mm), SR-363's ``min_pad_gap_mm``,
    read from the land table the emitter builds its pads from (SR-3087)."""
    from .passive_lands import passive_pad_gaps
    return passive_pad_gaps()


def check_component_sizes(
    profile: FabProfile,
    packages: list[str] | tuple[str, ...] | set[str],
    *,
    design_rules: Optional[DesignRules] = None,
) -> tuple[list[dict], list[dict]]:
    """Check chip-passive ``packages`` against a fab profile's component floors.

    Returns ``(violations, warnings)`` in the :func:`validate_against_fab`
    item shape. Two independent axes per package:

    * **Assembly** — :func:`can_assemble_package` against the profile's
      ``min_component_size_metric`` (``False`` ⇒ error; ``None`` = no claim ⇒
      advisory warning for sub-0402 packages only, where it actually matters).
    * **Copper** — the package's inter-pad gap vs the clearance rule a build on
      the profile emits (gap below it ⇒ error: KiCad's DRC reports every such
      part; the fab's published track clearance does not apply between two SMD
      pads, for which JLCPCB asks for more) and vs the emitted Default clearance (gap below
      the emitted clearance but above the floor ⇒ warning: tighten
      ``design_rules.default_clearance_mm``).

    01005 (0.10 mm gap) therefore fails every standard profile —
    the actionable fix is an advanced/HDI profile (issue SR-371, e.g.
    ``jlcpcb_hdi_6layer`` / ``pcbway_hdi_multilayer``) or a larger package.
    """
    violations: list[dict] = []
    warnings: list[dict] = []
    if not packages:
        return violations, warnings
    gaps = _passive_pad_gaps()
    smallest = fab_floor(profile, "min_component_size_metric")
    hdi_hint = ("choose an advanced/HDI fab profile (e.g. "
                "'jlcpcb_hdi_6layer' or 'pcbway_hdi_multilayer') or a larger "
                "package")
    for pkg in sorted(set(str(p) for p in packages)):
        gap = gaps.get(pkg)
        assemble = can_assemble_package(profile, pkg)
        if assemble is False:
            violations.append({
                "rule": "min component size",
                "requested": pkg,
                "minimum": smallest,
                "severity": "error",
                "message": (
                    f"{pkg} is below {profile.key}'s smallest assemblable "
                    f"package ({smallest}); "
                    f"{hdi_hint}"
                ),
            })
        elif assemble is None and pkg in _PASSIVE_SIZE_ORDER \
                and _PASSIVE_SIZE_ORDER.index(pkg) > _PASSIVE_SIZE_ORDER.index("0402"):
            warnings.append({
                "rule": "min component size",
                "severity": "warning",
                "message": (
                    f"{profile.key} makes no assembly-capability claim "
                    f"(min_component_size_metric unset); verify the assembler "
                    f"can place {pkg} before ordering"
                ),
            })
        if gap is None:
            continue
        if gap < profile.min_clearance_mm - 1e-9:
            violations.append({
                "rule": "component pad gap",
                "requested": gap,
                "minimum": profile.min_clearance_mm,
                "severity": "error",
                "message": (
                    f"{pkg} inter-pad gap {gap}mm is below {profile.key}'s "
                    f"{profile.min_clearance_mm}mm clearance floor — the land "
                    f"pattern cannot be DRC-clean on this process; {hdi_hint}"
                ),
            })
        elif design_rules is not None \
                and design_rules.default_clearance_mm is not None \
                and gap < design_rules.default_clearance_mm - 1e-9:
            warnings.append({
                "rule": "component pad gap",
                "severity": "warning",
                "message": (
                    f"{pkg} inter-pad gap {gap}mm is below the emitted "
                    f"Default clearance {design_rules.default_clearance_mm}mm "
                    f"— set board.design_rules.default_clearance_mm <= {gap} "
                    f"(the {profile.key} floor is "
                    f"{profile.min_clearance_mm}mm) or DRC will flag the pads"
                ),
            })
    return violations, warnings
