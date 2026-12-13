"""Sourcing/CAD backend availability report (issue SR-323).

When NO part-sourcing / CAD backend is configured (DigiKey + Mouser creds
unset, ``easyeda2kicad`` not installed, no JLCPCB parts snapshot on disk),
the authoring/export flow used to proceed silently and ship generic,
manufacturer-less parts. This module is the single place that answers
"can ANY backend resolve a real manufacturer part right now?" so
``build_project`` / ``export_fab_package`` can warn loudly up front.

It deliberately re-uses the per-backend ``available()`` diagnostics — the
exact strings ``list_footprint_backends`` shows and ``find_parts_all``
returns as per-source ``skipped`` reasons — rather than duplicating the
env-var / install checks here.
"""
from __future__ import annotations

from typing import Optional

# Backends that resolve REAL manufacturer parts (MPN metadata and/or vendor
# CAD). ``kicad_builtin`` is deliberately excluded: it serves KiCad's stock
# generic symbols/footprints — exactly the manufacturer-less fallback this
# report exists to warn about — so its availability must not silence the
# zero-sourcing-backend warning.
SOURCING_BACKEND_NAMES: tuple[str, ...] = (
    "digikey", "lcsc", "mouser", "ultralibrarian",
)


def _jlc_snapshot_status() -> dict:
    """JLCPCB parts-catalog snapshot presence as a backend-shaped entry."""
    from silkroute.parts.footprints import jlc_catalog

    path = jlc_catalog.snapshot_default_path()
    if path.is_file():
        return {
            "name": "jlc_snapshot",
            "available": True,
            "detail": f"JLCPCB parts snapshot on disk ({path})",
        }
    return {
        "name": "jlc_snapshot",
        "available": False,
        "detail": (
            f"no JLCPCB parts snapshot at {path}; run "
            "download_jlc_parts_snapshot (several hundred MB, explicit "
            "opt-in) to enable offline JLC catalog lookups"
        ),
    }


def sourcing_availability() -> dict:
    """Report which part-sourcing / CAD backends are usable right now.

    Returns ``{"any_available": bool, "backends": [{"name", "available",
    "detail"}, ...]}`` — the same per-backend shape ``list_footprint_backends``
    produces, restricted to the sourcing backends
    (:data:`SOURCING_BACKEND_NAMES`) plus the on-disk JLCPCB snapshot.
    ``detail`` for an unavailable backend names exactly which env vars /
    installs would enable it (the backend's own ``available()`` string).

    Never raises: a backend whose construction fails reports as unavailable
    with the exception in ``detail``.
    """
    from silkroute.core.unrun_check import TOOL_FAILURES, unrun
    from silkroute.parts.footprints.registry import get_backend, registered_backends

    backends: list[dict] = []
    registered = set(registered_backends())
    for name in SOURCING_BACKEND_NAMES:
        if name not in registered:
            continue
        try:
            avail, why = get_backend(name).available()
        except Exception as exc:  # noqa: BLE001 — a crash is "unavailable"
            # SR-3371: as list_footprint_backends (SR-3354) — a missing dependency
            # is "not installed"; anything else is a defect, and the row says so.
            why = f"backend construction failed: {exc}"
            backends.append(unrun(exc, expected=(ImportError, *TOOL_FAILURES),
                                  key="available", limit=None, reason=why,
                                  what=f"sourcing backend {name!r}", name=name, detail=why))
            continue
        backends.append({"name": name, "available": bool(avail), "detail": why})
    backends.append(_jlc_snapshot_status())

    return {
        "any_available": any(b["available"] for b in backends),
        "backends": backends,
    }


def no_sourcing_backend_warning(report: Optional[dict] = None) -> Optional[str]:
    """One loud warning string when ZERO sourcing/CAD backends are available.

    Returns ``None`` when at least one backend is usable. The message lists,
    per backend, the exact env vars / installs that would enable it —
    verbatim from each backend's own ``available()`` diagnostic.

    ``report`` lets a caller that already ran :func:`sourcing_availability`
    reuse it; omitted, the report is computed fresh.
    """
    rpt = report if report is not None else sourcing_availability()
    if rpt.get("any_available"):
        return None
    fixes = "; ".join(
        f"{b['name']}: {b['detail']}" for b in rpt.get("backends", [])
    )
    return (
        "no part-sourcing/CAD backend is available — parts fall back to "
        "generic manufacturer-less symbols/footprints and the BOM ships "
        "without Manufacturer/MPN columns filled. Enable at least one: "
        + fixes
    )


__all__ = [
    "SOURCING_BACKEND_NAMES",
    "no_sourcing_backend_warning",
    "sourcing_availability",
]
