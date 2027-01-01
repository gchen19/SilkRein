"""3D model attachment, validation, and mirroring into the library's ``.3dshapes``.

Split out of :mod:`generate_part` (SR-1788); re-exported there.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from silkrein.core.module_command import python_m
from silkrein.parts.extraction.generate_part_result import (
    GeneratePartResult,
)

# --- 3D model attachment helper -------------------------------------------


def _attach_3d_to_result(
    result: GeneratePartResult,
    *,
    out_root: Path,
    library_dir: Optional[Path],
    footprint_lib_namespace: str,
    extraction: Optional["FootprintExtraction"] = None,   # noqa: F821
    artifact_step_path: Optional[Path] = None,
    threed_index: Optional[dict] = None,
    bundle_meta: dict | None = None,
) -> None:
    """Best-effort 3D-model attachment for the part written into ``result``.

    Two source paths:
      1. ``artifact_step_path`` set (DigiKey UL bundle ships a STEP) — attach
         the on-disk file directly under source ``"ul_inline"``.
      2. Otherwise build a :class:`FootprintSpec` (from ``extraction`` when
         we have one, or from the part-number when we don't), look up the
         model via the shared index, copy the STEP into ``out_root/<slug>/``,
         and attach.

    Result of the lookup lands in ``result.kicad_3d_path`` /
    ``result.kicad_3d_source``. Misses, validator warnings, and any
    file-copy errors are appended to ``result.warnings`` — never flip
    ``result.ok`` to False (3D is best-effort).

    When ``library_dir`` is set, the chosen STEP is ALSO copied into
    ``<library_dir>/<namespace>.3dshapes/`` and the shared-library copy of
    the .kicad_mod gets its ``(model …)`` block rewritten to use the
    ``${KICAD10_3DMODEL_DIR}/…`` path style. The per-slug ``.kicad_mod``
    keeps its ``${KIPRJMOD}/…`` reference.

    ``bundle_meta`` is a local-bundle artifact's ``raw_metadata``. When the
    footprint is the caller's own bundle file (``adopted_in_place``) nothing is
    attached to it and no STEP is copied beside it; a library copy still gets
    the bundle's model (SR-3071).
    """
    if result.kicad_mod_path is None or not Path(result.kicad_mod_path).is_file():
        return

    if (bundle_meta or {}).get("adopted_in_place"):
        _skip_callers_footprint(
            result, artifact_step_path, library_dir,
            footprint_lib_namespace, bundle_meta)
        return

    from silkrein.parts.footprints.owned import place_copy
    from silkrein.parts.threed import (
        PATH_STYLE_KICAD_3D,
        PATH_STYLE_KIPRJMOD,
        FootprintSpec,
        attach_model,
        build_index,
        discover_ul_roots,
        resolve,
        spec_from_extraction,
        validate_aabb,
    )

    mod_path = Path(result.kicad_mod_path)
    slug_dir = mod_path.parent if mod_path.parent.name.endswith(".pretty") else mod_path.parent
    # Footprints written into <out>/<name>.pretty/ stage the STEP one level up
    # so ${KIPRJMOD} resolves cleanly to the per-slug bundle dir.
    target_dir = slug_dir.parent if slug_dir.name.endswith(".pretty") else slug_dir
    target_dir.mkdir(parents=True, exist_ok=True)

    # Path A: artifact ships its own STEP — DigiKey UL bundle.
    if artifact_step_path is not None and Path(artifact_step_path).is_file():
        src = Path(artifact_step_path)
        dest = place_copy(src, target_dir / src.name, part=result.part_number,
                          notes=result.warnings, reuse=True)
        _attach_and_validate(
            mod_path=mod_path, step_path=dest,
            result=result, source_label="ul_inline",
            path_style=PATH_STYLE_KIPRJMOD,
            project_root=target_dir,
            attach_model=attach_model,
            validate_aabb=validate_aabb,
        )
        if library_dir is not None:
            _mirror_to_library_3dshapes(
                step_path=dest,
                library_dir=library_dir,
                footprint_lib_namespace=footprint_lib_namespace,
                result=result,
                attach_model=attach_model,
                bundle_meta=bundle_meta,
            )
        return

    # Path B: index lookup.
    index = threed_index or build_index(
        ul_roots=discover_ul_roots(out_root),
    )
    if not index:
        result.warnings.append(
            "3d: no index — set KICAD10_3DMODEL_DIR or run "
            f"`{python_m('silkrein.parts.threed')} install` to enable model lookup"
        )
        return

    if extraction is not None:
        spec = spec_from_extraction(extraction)
    else:
        # Tier 4 (LCSC) — no structured extraction. Minimal spec built
        # from what the result already carries; family inference best-effort.
        spec = FootprintSpec(
            family_canonical=(result.family_canonical or "").upper(),
            part_number=result.part_number,
            pincount=result.pin_count or None,
        )

    r = resolve(spec, index)
    if r.entry is None:
        result.warnings.append(
            f"3d: no model found for {spec.family_canonical or '<unknown>'} "
            f"(tried {len(r.candidates_tried)} candidates)"
        )
        return

    try:
        dest = place_copy(r.entry.path, target_dir / r.entry.path.name,
                          part=result.part_number, notes=result.warnings, reuse=True)
    except OSError as exc:
        result.warnings.append(f"3d: copy failed: {exc}")
        return

    _attach_and_validate(
        mod_path=mod_path, step_path=dest,
        result=result, source_label=r.entry.source,
        path_style=PATH_STYLE_KIPRJMOD,
        project_root=target_dir,
        attach_model=attach_model,
        validate_aabb=validate_aabb,
    )

    if library_dir is not None:
        _mirror_to_library_3dshapes(
            step_path=dest,
            library_dir=library_dir,
            footprint_lib_namespace=footprint_lib_namespace,
            result=result,
            attach_model=attach_model,
        )


def _skip_callers_footprint(
    result: GeneratePartResult,
    step_path: Path | None,
    library_dir: Path | None,
    footprint_lib_namespace: str,
    bundle_meta: dict | None,
) -> None:
    """Say the 3D step was skipped; a library copy, which is ours, is served."""
    step = Path(step_path) if step_path and Path(step_path).is_file() else None
    what = f"{step.name} was not attached" if step else "no 3D model was looked up"
    result.warnings.append(
        f"3d: {what}: {result.kicad_mod_path} is the bundle's own file, not a "
        f"copy; choose an out_dir outside the bundle")
    if step and library_dir is not None:
        from silkrein.parts.threed import attach_model
        _mirror_to_library_3dshapes(
            step_path=step, library_dir=library_dir,
            footprint_lib_namespace=footprint_lib_namespace, result=result,
            attach_model=attach_model, bundle_meta=bundle_meta)


def _attach_and_validate(
    *,
    mod_path: Path,
    step_path: Path,
    result: GeneratePartResult,
    source_label: str,
    path_style: str,
    project_root: Path,
    attach_model,
    validate_aabb,
) -> None:
    """Inner-loop helper used by both attachment paths."""
    from silkrein.parts.footprints.owned import editing
    with editing(mod_path):
        ar = attach_model(
            mod_path, step_path,
            path_style=path_style,
            project_root=project_root,
        )
    if not ar.ok:
        result.warnings.append(f"3d: attach failed: {ar.error}")
        return
    result.kicad_3d_path = step_path
    result.kicad_3d_source = source_label
    result.warnings.extend(f"3d: {w}" for w in ar.warnings)

    vr = validate_aabb(step_path, mod_path)
    for w in vr.warnings:
        result.warnings.append(f"3d-validate: {w}")


def _mirror_to_library_3dshapes(
    *,
    step_path: Path,
    library_dir: Path,
    footprint_lib_namespace: str,
    result: GeneratePartResult,
    attach_model,
    bundle_meta: dict | None = None,
) -> None:
    """Copy the chosen STEP into ``<library_dir>/<namespace>.3dshapes/`` and
    rewrite the library-side .kicad_mod to use ``${KICAD10_3DMODEL_DIR}/…``."""
    from silkrein.parts.footprints.adopted import is_bundle_original
    from silkrein.parts.footprints.owned import editing, place_copy
    from silkrein.parts.threed import PATH_STYLE_KICAD_3D

    shared_3d = library_dir / f"{footprint_lib_namespace}.3dshapes"
    shared_3d.mkdir(parents=True, exist_ok=True)
    shared_dest = shared_3d / step_path.name
    if not is_bundle_original(shared_dest, bundle_meta):
        shared_dest = place_copy(step_path, shared_dest, part=result.part_number,
                                 notes=result.warnings, reuse=True)

    # The shared-library copy of the .kicad_mod lives under
    # <library_dir>/<namespace>.pretty/. Rewrite its (model …) to use the
    # env-var path; this is what KiCad's HTTP library resolves against.
    shared_mod = result.library_mod_path
    if shared_mod is not None and shared_mod.is_file():
        with editing(shared_mod):
            ar = attach_model(
                shared_mod, shared_dest,
                path_style=PATH_STYLE_KICAD_3D,
                library_subdir=f"{footprint_lib_namespace}.3dshapes",
            )
        result.warnings.extend(f"3d: library copy: {w}" for w in ar.warnings)
