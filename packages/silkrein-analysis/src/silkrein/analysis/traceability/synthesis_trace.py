"""SR-2644 — ``synthesize_design(trace_path=…)`` records itself in a trace.

Before this the agent had to make two calls after ``synthesize_design``:
``trace_requirements(design_requirements=…)`` and ``record_trace_check`` with
the result's ``mask_check``. :func:`record_synthesis` does both from the same
intake and result, by the same code paths (``requirements_from_design_intake``,
:func:`model.record_check`), so the record is the one the two calls would
have written:

* the intake becomes requirements (``<prefix>-FILTER-MASK``, ``-GAIN`` …);
* when the run produced a ``mask_check`` (``out_dir`` given and the build got
  as far as the AC sweep of the BUILT schematic), one check is recorded
  against ``<prefix>-FILTER-MASK``: verdict ``mask_check.ok``, the per-band
  margins and the simulated model's identity as key
  numbers, the design files of the emitted project as design
  inputs (so editing the schematic later stales it);
* otherwise nothing is recorded as evidence, and ``recorded`` says why — a
  mask that was never measured is not a verified mask.

Only the mask is verified by the run: gain, SNR and the rest stay
``unverified`` until a check of their own is recorded.
"""
from __future__ import annotations

from pathlib import Path

from silkrein.analysis.traceability import model
from silkrein.analysis.traceability.suggest import requirements_from_design_intake

__all__ = ["record_synthesis"]


def _key_fields(result: dict) -> list[str]:
    bands = (result.get("mask_check") or {}).get("bands") or []
    model = result.get("simulation_model") or {}
    return [f"simulation_model.{key}" for key in ("fidelity", "model") if key in model] + [
            f"mask_check.bands.{i}.{key}" for i, band in enumerate(bands)
            for key in ("pass", "ok", "margin_db", "worst_margin_db")
            if isinstance(band, dict) and isinstance(band.get(key), (int, float, bool))]


def _note(result: dict) -> str:
    """The check's note: which model the evidence comes from."""
    note = "recorded by synthesize_design(trace_path=…)"
    model = result.get("simulation_model") or {}
    if model.get("fidelity") != "generic":
        return note
    parts = ", ".join(f"{ref} ({value})" for ref, value in model["stands_in_for"].items())
    return (f"{note}; simulated with the generic op-amp {model['model']} standing in "
            f"for {parts}, not with the parts' own models")


def record_synthesis(trace_path: Path | str, requirements: dict, result: dict,
                     parameters: dict, *, prefix: str = "REQ",
                     tool_version: dict | None = None,
                     tool_registered: bool | None = None,
                     validate) -> dict:
    """Create or update the trace at ``trace_path`` from one
    ``synthesize_design`` run; returns ``{trace_path, created, delta,
    recorded, check_id?, outcome?, why?}``. ``validate`` is the intake
    validator, as for :func:`requirements_from_design_intake`."""
    path = Path(trace_path)
    created = not path.exists()
    files = result.get("files") or {}
    emitted = [Path(v) for v in (files.values() if isinstance(files, dict) else files)
               if isinstance(v, str) and v.endswith((".kicad_pro", ".kicad_sch"))]
    project = min(emitted, key=lambda p: p.suffix != ".kicad_pro") if emitted else None
    if created:
        trace = model.new_trace(
            parameters.get("project_name") or model.trace_stem(path),
            project={"name": project.stem, "path": str(project.parent)} if project else None,
            generator=tool_version)
    else:
        trace = model.load(path)
    mapped = requirements_from_design_intake(requirements, prefix=prefix,
                                             validate=validate)
    delta = model.upsert_requirements(trace, mapped["requirements"])
    out: dict = {"trace_path": str(path), "created": created, "delta": delta,
                 "skipped": mapped["skipped"]}
    mask_id = f"{prefix}-FILTER-MASK"
    if not isinstance(result.get("mask_check"), dict) or "ok" not in result["mask_check"]:
        out.update(recorded=False, why=(
            "the run produced no mask_check (out_dir not given, or it stopped before "
            f"the AC sweep of the built schematic: status {result.get('status')!r}); "
            f"{mask_id} stays unverified"))
        model.save(trace, path)
        return out
    design = None
    if project is not None:
        from silkrein.analysis.traceability.design_inputs import collect
        design = collect(trace, path, None, [str(project.parent)])
    check = model.record_check(
        trace, path, tool="synthesize_design", result=result,
        verdict_field="mask_check.ok", requirement_ids=[mask_id], parameters=parameters,
        key_fields=_key_fields(result), note=_note(result),
        tool_version=tool_version, tool_registered=tool_registered, design_inputs=design)
    model.save(trace, path)
    out.update(recorded=True, check_id=check["id"],
               outcome=check["evidence"]["verdict"]["outcome"],
               design_files=[r["path"] for r in (design or {}).get("files", [])])
    return out
