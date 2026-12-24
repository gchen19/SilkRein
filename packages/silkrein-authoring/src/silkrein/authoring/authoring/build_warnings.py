"""Non-fatal warning collectors surfaced in ``build_project``'s result:
sourcing-backend availability (SR-323), pin/pad agreement, and the
controlled-impedance back-solve (SR-493).

Split out of ``authoring/__init__.py`` in SR-604 — moved verbatim.
"""
from typing import TYPE_CHECKING

from silkrein.core.unrun_check import TOOL_FAILURES, mark

#: Why a probe below legitimately does not run (SR-3354): an optional dependency
#: is not installed, or a file / tool it reads is missing. Anything else is a defect.
PROBE_UNAVAILABLE = (ImportError, *TOOL_FAILURES)

# Phase 16 Thread C, slice 5 — opt-in post-route return-path stitch via. Not a
# build_pcb path (build_pcb emits unrouted boards); a standalone callable.

if TYPE_CHECKING:
    # SR-601: both are named in build_project's string annotations below.
    # TYPE_CHECKING-only to keep the runtime import graph unchanged.
    pass


# Default "wide" width when a wide_net gives no explicit ``width_mm`` — a modest
# multiple of the fab default track. Kept conservative (2×) so the fallback stays
# routable on dense fine-pitch escapes; a curated recipe should set ``width_mm``.



# Sourcing-identity property keys (case-insensitive) a part can carry in its
# ``properties`` dict. A part with none of these ships as a generic
# manufacturer-less symbol/footprint — fine when a backend could have been
# asked and simply had no match, silent data-loss when NO backend was even
# available (issue SR-323).
_SOURCING_PROPERTY_KEYS = ("mpn", "manufacturer", "lcsc")


def _part_has_sourcing_identity(part) -> bool:
    """Does ``part`` carry any Manufacturer / MPN / LCSC property?"""
    props = getattr(part, "properties", None) or {}
    lowered = {str(k).lower(): v for k, v in props.items()}
    return any(
        str(lowered.get(k) or "").strip() for k in _SOURCING_PROPERTY_KEYS
    )


def _backend_availability_warnings(circuit) -> list:
    """Issue SR-323: loud upfront warnings when ZERO sourcing/CAD backends are
    configured (DigiKey/Mouser creds unset, easyeda2kicad not installed, no
    JLCPCB snapshot on disk) — the silent generic-part fallback.

    Returns ``[]`` when at least one backend is available. Otherwise returns
    the zero-backend warning (naming exactly which env vars / installs enable
    each backend, verbatim from their ``available()`` diagnostics) plus, when
    the circuit ships parts with no Manufacturer/MPN/LCSC identity, one
    aggregated per-part escalation — explicitly distinct from
    "searched but not found": no backend could even be asked.

    Never raises — an availability-probe crash must not sink an emit.
    """
    try:
        from silkrein.parts.footprints.availability import (
            no_sourcing_backend_warning,
            sourcing_availability,
        )
        headline = no_sourcing_backend_warning(sourcing_availability())
    except Exception as exc:
        return [f"sourcing-backend availability probe failed: {exc}",
                *mark({}, exc, expected=PROBE_UNAVAILABLE, what="sourcing-backend probe")]
    if headline is None:
        return []
    warnings = [headline]
    unsourced = sorted(
        p.ref for p in circuit.parts if not _part_has_sourcing_identity(p)
    )
    if unsourced:
        warnings.append(
            f"{len(unsourced)} part(s) carry no Manufacturer/MPN/LCSC identity "
            "and no sourcing backend was available to resolve one (generic "
            "fallback because backends are UNCONFIGURED — not searched-and-"
            "not-found): " + ", ".join(unsourced)
        )
    return warnings


def _pin_pad_agreement_warnings(circuit) -> list:
    """Issue SR-415: warn when a part's symbol pin numbers disagree with its
    footprint's pad names (Phase 11e ``check_pin_pad_agreement``).

    The motif_test AFE bug class: a 3-pin power header assigned an 8-pad
    SOIC-8 land, accepted silently. ``pads > pins`` is the direction that
    matters most in practice — unused lands mean the part physically does not
    fit its footprint.

    Warning-only by design: the corpus still carries known mismatched fixtures
    (triaged in ``design/phase_11e_symbol_resolution_2026-07-20.md``), so a
    strict-error flag is deferred until the corpus is clean. An unresolvable
    symbol or footprint stays silent — unknown is not wrong.

    Never raises — an agreement probe crash must not sink an emit.
    """
    warnings: list = []
    try:
        from silkrein.layout.authoring.pcb_writer import default_symbol_for
        from silkrein.parts.authoring.symbol_resolver import check_pin_pad_agreement

        for part in circuit.parts:
            footprint = getattr(part, "footprint", None) or ""
            if not footprint:
                continue
            lib_id = getattr(part, "symbol", None) or default_symbol_for(
                part.ref, footprint)
            reason = check_pin_pad_agreement(
                lib_id, footprint, pin_map=getattr(part, "pin_map", None))
            if reason:
                warnings.append(f"pin/pad mismatch on {part.ref}: {reason}")
    except Exception as exc:
        return [f"pin/pad agreement probe failed: {exc}",
                *mark({}, exc, expected=PROBE_UNAVAILABLE, what="pin/pad agreement probe")]
    return warnings


def _controlled_impedance_warnings(pcb_result: dict) -> list:
    """Issue SR-493: promote the controlled-impedance back-solve's warnings.

    ``build_pcb`` returns them nested under ``controlled_impedance.warnings``,
    which ``build_project`` did not forward at all — so an agent that checked
    ``result["warnings"]`` (the obvious place, and the only list documented as
    carrying user-facing notices) saw an empty list while the emitter had just
    written a 0.31 mm board that no fab will laminate.
    """
    ci = pcb_result.get("controlled_impedance") or {}
    return list(ci.get("warnings") or [])


