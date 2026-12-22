"""The conductor model a solve ACTUALLY ran on (issue SR-1613).

``export_to_csxcad`` builds lossy copper as a ``ConductingSheet`` property —
but openEMS's conducting-sheet extension is a surface-impedance model that only
applies to **2-D** primitives. Handed a 3-D one it logs ``… with dimension: 3
found, fallback to PEC!`` per Yee edge and grades that primitive as perfect
metal, then exits clean. Before SR-1613 every copper primitive was an extrusion,
so every σ = 5.8e7 SR-767 verdict was a PEC solve (port probes bit-identical to
the PEC arm) whose sidecar said ``copper: "ConductingSheet"``.

So the record must be read off the RUN, not off the export's request:

* :func:`sheet_census` — a static census of the ``ConductingSheet``
  primitives in a CSX: how many, how many are planar (the extension can use
  them) and how many are solid (it cannot), by primitive kind.
* :func:`effective_loss_model` — a solve's ``loss_model`` corrected by the
  engine log's :func:`~.health.conductor_fallback` counts: ``copper`` becomes
  ``"PEC (…)"`` when every sheet fell back and ``"partial ConductingSheet
  (…)"`` when some did, and ``copper_engine_fallback`` records the evidence
  (zeros included — a lossy record WITHOUT that key predates SR-1613 and was
  graded as PEC; :func:`predates_engine_check` names that case).
* :func:`fallback_warnings` — the warning a result carries when it happened.

Pure dict logic apart from :func:`sheet_census`, which only walks a CSX.
"""
from __future__ import annotations

from typing import Any

from .conductor_loss import EXPORT_SHEET_LOSS_CAVEAT

__all__ = ["effective_loss_model", "fallback_warnings",
           "predates_engine_check", "sheet_census"]

#: The ``copper`` value export records for a lossy request.
_SHEET = "ConductingSheet"


def sheet_census(csx: Any) -> dict:
    """``{primitives, planar, solid, solid_kinds}`` over every
    ``ConductingSheet`` property in ``csx``.

    ``planar`` are the dimension-2 primitives the extension can apply its
    surface impedance to; ``solid`` are the ones it will grade as PEC (by
    primitive type name, e.g. ``{"LinPoly": 13}`` for the pre-SR-1613 extruded
    copper, ``{"Cylinder": 4}`` for a via drawn on a sheet property). This is a
    PREDICTION from the geometry — the engine log is the authority, and
    :func:`effective_loss_model` prefers it.
    """
    total = planar = 0
    solid: dict[str, int] = {}
    for prop in csx.GetAllProperties():
        if prop.GetTypeString() != _SHEET:
            continue
        for prim in prop.GetAllPrimitives():
            total += 1
            if prim.GetDimension() == 2:
                planar += 1
            else:
                kind = prim.GetTypeName()
                solid[kind] = solid.get(kind, 0) + 1
    return {"primitives": total, "planar": planar,
            "solid": sum(solid.values()), "solid_kinds": solid}


def _requested_lossy(lm: dict) -> bool:
    """Did the solve ASK for finite-σ copper? Both sidecar shapes:
    ``simulate_ports`` records ``copper``, ``simulate_ifa`` ``pec_conductor``."""
    if lm.get("copper") is not None:
        return lm["copper"] == _SHEET
    return lm.get("pec_conductor") is False


def effective_loss_model(loss_model: dict | None,
                         engine_health: dict | None,
                         census: dict | None = None) -> dict:
    """``loss_model`` with the conductor half set to what the engine did.

    A PEC request is returned unchanged (nothing to correct, and the PEC path
    stays byte-identical). A lossy request always gains
    ``copper_engine_fallback`` — ``{primitives, of, lines, dimensions,
    full}`` — so a record says it was CHECKED. Whenever the sheets did reach
    the solve (zero or partial fallback) it also gains ``conductor_caveat``
    (SR-1762's :data:`~.conductor_loss.EXPORT_SHEET_LOSS_CAVEAT`: magnitude and
    mesh dependence of the sheet on this path); a full fallback does not — no
    sheet loss was applied to caveat. With fallbacks:

    * **full** (every sheet primitive, or no planar one existed, or the census
      is unknown): ``copper`` → ``"PEC (engine fell back …)"``,
      ``copper_conductivity_s_per_m`` → ``None`` (the requested σ moves to
      ``copper_conductivity_requested_s_per_m``), ``pec_conductor`` → True.
      Unknown census counts as full on purpose: the record must never claim
      loss it cannot show was applied.
    * **partial**: ``copper`` → ``"partial ConductingSheet (…)"``; σ is kept
      (it did reach the planar sheets) and the stale check reads the
      fallback block.
    """
    lm = dict(loss_model or {})
    if not _requested_lossy(lm):
        return lm
    fb = (engine_health or {}).get("conductor_fallback") or {}
    n = int(fb.get("primitives") or 0)
    of = (census or {}).get("primitives")
    if census is not None:
        lm["copper_sheets"] = dict(census)
    if not fb.get("fell_back"):
        lm["copper_engine_fallback"] = {"primitives": 0, "of": of, "lines": 0,
                                        "dimensions": [], "full": False}
        lm.setdefault("conductor_caveat", EXPORT_SHEET_LOSS_CAVEAT)  # SR-1762
        return lm
    full = (census is None or not census.get("planar")
            or (of is not None and n >= of))
    lm["copper_engine_fallback"] = {
        "primitives": n, "of": of, "lines": int(fb.get("lines") or 0),
        "dimensions": list(fb.get("dimensions") or []), "full": full}
    lm["copper_requested"] = _SHEET
    if full:
        what = f"all {of}" if of is not None else f"{n}"
        lm["copper"] = (f"PEC (engine fell back on {what} ConductingSheet "
                        f"primitive(s))")
        lm["copper_conductivity_requested_s_per_m"] = lm.get(
            "copper_conductivity_s_per_m")
        lm["copper_conductivity_s_per_m"] = None
        lm["pec_conductor"] = True
    else:
        lm["copper"] = (f"partial ConductingSheet (engine fell back to PEC on "
                        f"{n} of {of} primitives)")
        lm.setdefault("conductor_caveat", EXPORT_SHEET_LOSS_CAVEAT)  # SR-1762
    return lm


def predates_engine_check(loss_model: dict | None) -> bool:
    """A lossy ``simulate_ports`` record with no ``copper_engine_fallback`` —
    written before SR-1613, when every copper primitive was extruded and the
    engine graded all of it as PEC whatever the record says."""
    lm = loss_model or {}
    return lm.get("copper") == _SHEET and "copper_engine_fallback" not in lm


def fallback_warnings(loss_model: dict | None) -> list[str]:
    """The warning a result carries when declared lossy copper fell back."""
    fb = (loss_model or {}).get("copper_engine_fallback") or {}
    if not fb.get("primitives") and not fb.get("lines"):
        return []
    scope = ("EVERY" if fb.get("full") else
             f"{fb.get('primitives')} of {fb.get('of')}")
    return [(f"conductor model: openEMS graded {scope} ConductingSheet "
             f"primitive(s) as PEC ({fb.get('lines')} edge(s), dimension "
             f"{fb.get('dimensions')} — the extension only accepts 2-D sheets). "
             f"The declared copper loss was NOT applied there; "
             f"loss_model.copper records what the run used")]
