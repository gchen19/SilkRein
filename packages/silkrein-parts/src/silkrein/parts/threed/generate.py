"""Generate-and-attach a parametric 3D body for a footprint (Phase 10c V2).

V1 (:mod:`.resolve` + :mod:`.attach`) attaches an *existing* STEP pulled from
the bundled KiCad libraries or a UL fetch. When neither has the part — the
long-tail coverage gap V2 exists to close — this module *synthesises* a simple
parametric body with :mod:`.bodies` (pure Python, no FreeCAD / cadquery /
OpenCASCADE), writes it as a deterministic VRML2 ``.wrl``, and hangs it on the
footprint through V1's :func:`.attach.attach_model` (kiprjmod path style by
default, so the body travels with the per-slug bundle).

The family → primitive mapping mirrors the dimension inputs the Phase 10a
footprint generators already take, read off a :class:`.resolve.FootprintSpec`:

- box families (SOIC / SOP / QFN / QFP / SOT / DFN / TSSOP / …) →
  :func:`.bodies.rectangular_body`, with a pin-1 chamfer and — when pitch +
  pincount are known — gull-wing lead stubs down the two long sides.
- cylindrical families (radial cap ``CP_Radial`` / ``TO-92`` / ``D_Radial``) →
  :func:`.bodies.cylindrical_body`.
- everything else (incl. BGA, which has no simple hand-rollable bump field
  worth the bytes) → a flat extruded box fallback via
  :func:`.bodies.rectangular_body` sized from whatever body dims we have, so
  the part is never left with *nothing* in the 3D viewer.

Determinism: the WRL bytes depend only on the spec, never on a clock/random.
Mesh→STEP stays an honest stub (:class:`.bodies.StepNotImplemented`); real
parametric STEP *solids* for the box family live in :mod:`.solids` behind
the optional ``[solids]`` extra, sharing :func:`rect_body_params` so the two
formats derive from the same numbers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from silkrein.parts.footprints.owned import choose, record

from .attach import PATH_STYLE_KIPRJMOD, AttachResult, attach_model
from .bodies import (
    BodyGeometry,
    cylindrical_body,
    rectangular_body,
    validate_wrl_geometry,
    write_wrl,
)
from .resolve import FootprintSpec, ModelEntry, resolve

# Default fallback dimensions (mm) when a spec is missing body dims entirely.
# Deliberately small — a placeholder block, not a claim about real geometry.
_FALLBACK_L_MM = 3.0
_FALLBACK_W_MM = 3.0
_FALLBACK_H_MM = 1.0
_DEFAULT_STANDOFF_MM = 0.1

# Families whose canonical prefix maps to a cylindrical body.
_CYL_PREFIXES = frozenset({"CP", "TO92", "TO", "D"})
_CYL_FAMILY_TOKENS = ("RADIAL", "TO-92", "TO92")


@dataclass(frozen=True)
class ModelProvenance:
    """Where the attached model came from (SR-93 session 3).

    ``source="vendor"`` — an existing STEP resolved from the model index
    (KiCad-bundled / UL / user); ``detail`` carries the index entry's source
    and stem. ``source="generated"`` — this module's parametric body;
    ``detail`` carries the emitted formats and, when the STEP solid was
    built, its ``geometry_hash`` + normalised-file ``fingerprint`` so a
    later vendor upgrade can prove what it replaced.
    """

    source: str                      # "vendor" | "generated"
    model_path: Optional[Path]       # the file the (model …) block points at
    detail: dict


@dataclass(frozen=True)
class GenerateResult:
    """Outcome of generate(+attach)."""

    ok: bool
    shape: str                       # "rect" | "cyl" | "vendor"
    wrl_path: Optional[Path]
    geometry: Optional[BodyGeometry]
    attach: Optional[AttachResult]   # None when attach was not requested
    self_valid: bool                 # round-trip self-validation passed
    warnings: tuple[str, ...] = ()
    error: Optional[str] = None
    step_path: Optional[Path] = None          # parametric STEP solid, when emitted
    provenance: Optional[ModelProvenance] = None


# ---------------------------------------------------------------------------
# spec → geometry
# ---------------------------------------------------------------------------


def _is_cylindrical(spec: FootprintSpec) -> bool:
    canon = (spec.family_canonical or "").upper()
    for tok in _CYL_FAMILY_TOKENS:
        if tok in canon:
            return True
    m = re.match(r"^([A-Z0-9]+)", canon.replace("-", ""))
    prefix = m.group(1) if m else canon
    # Strip a trailing pincount digits run for prefix families like TO92.
    prefix_alpha = re.sub(r"\d+$", "", prefix)
    if prefix_alpha == "D":
        # Bare "D" (diode) is only cylindrical when explicitly radial; SMD
        # diode bodies (D_SOD, D_SMA, …) are boxes.
        return "RADIAL" in canon
    return prefix_alpha in _CYL_PREFIXES


def _effective_dims(spec: FootprintSpec) -> tuple[float, float, float]:
    """``(length, width, height)`` in mm with the documented fallbacks."""
    l_mm = spec.body_l_mm or spec.body_w_mm or _FALLBACK_L_MM
    w_mm = spec.body_w_mm or spec.body_l_mm or _FALLBACK_W_MM
    h_mm = spec.body_h_mm or _FALLBACK_H_MM

    if l_mm <= 0:
        l_mm = _FALLBACK_L_MM
    if w_mm <= 0:
        w_mm = _FALLBACK_W_MM
    if h_mm <= 0:
        h_mm = _FALLBACK_H_MM
    return l_mm, w_mm, h_mm


def rect_body_params(spec: FootprintSpec) -> dict:
    """Spec → keyword arguments for the box-family body, derived ONCE.

    These are exactly the kwargs :func:`.bodies.rectangular_body` takes; the
    STEP solid builder (:func:`kicad_mcp.threed.solids.box_family_solid`)
    consumes the same dict, so the WRL mesh and the STEP solid are two
    serialisations of one parameter derivation and can never disagree about
    dimensions, chamfer, or lead layout.
    """
    l_mm, w_mm, h_mm = _effective_dims(spec)

    # Derive lead stubs when we know pitch + pincount.
    lead_count_per_side = 0
    lead_pitch = spec.pitch_mm or 0.0
    if spec.pincount and spec.pincount >= 2 and lead_pitch > 0:
        # Two-row packages (SOIC/SOP/SOT) put pincount/2 leads per long side.
        lead_count_per_side = max(0, spec.pincount // 2)
        # Keep the lead row ON the body. The two-row approximation of a
        # 4-sided package (QFN/QFP) can ask for a wider row than the body is
        # long — the overflow stubs would float past the body corners:
        # detached tabs in the WRL mesh, disconnected solids in STEP (the
        # solid self-check refuses those). Clamp to what physically fits.
        lead_width = 0.45 * lead_pitch
        max_fit = int((l_mm - lead_width) // lead_pitch) + 1
        lead_count_per_side = max(0, min(lead_count_per_side, max_fit))

    # Pin-1 chamfer: a small, dimension-proportional indent (capped).
    chamfer = min(0.4, 0.15 * min(l_mm, w_mm))

    return {
        "body_length_mm": l_mm,
        "body_width_mm": w_mm,
        "body_height_mm": h_mm,
        "standoff_mm": _DEFAULT_STANDOFF_MM,
        "pin1_chamfer_mm": chamfer,
        "lead_count_per_side": lead_count_per_side,
        "lead_pitch_mm": lead_pitch,
        "lead_width_mm": (0.45 * lead_pitch) if lead_pitch else 0.0,
        "lead_length_mm": (0.6 if lead_count_per_side else 0.0),
    }


def cyl_body_params(spec: FootprintSpec) -> dict:
    """Spec → :func:`.bodies.cylindrical_body` kwargs (diameter from the
    larger body dim, height from body_h). The STEP solid builder
    (:func:`kicad_mcp.threed.solids.cylindrical_family_solid`) consumes the
    same dict, so the WRL prism and the STEP cylinder are two renderings of
    identical numbers — the same sharing contract as :func:`rect_body_params`.
    """
    l_mm, w_mm, h_mm = _effective_dims(spec)
    return {
        "diameter_mm": max(l_mm, w_mm),
        "height_mm": h_mm,
        "standoff_mm": _DEFAULT_STANDOFF_MM,
    }


def body_for_spec(spec: FootprintSpec) -> BodyGeometry:
    """Map a :class:`FootprintSpec` to a concrete :class:`BodyGeometry`.

    Pure geometry — does not touch disk. The same spec always yields the same
    bytes (deterministic), so it round-trips cleanly through
    :func:`.bodies.validate_wrl_geometry`.
    """
    if _is_cylindrical(spec):
        return cylindrical_body(**cyl_body_params(spec))

    return rectangular_body(**rect_body_params(spec))


# ---------------------------------------------------------------------------
# generate (+ optional attach)
# ---------------------------------------------------------------------------


def generate_body(
    spec: FootprintSpec,
    out_wrl: Path | str,
) -> GenerateResult:
    """Synthesise a parametric body for ``spec`` and write it as ``out_wrl``.

    Does NOT attach — use :func:`generate_and_attach` for the full flow, or
    call :func:`.attach.attach_model` yourself. Always self-validates the
    emitted WRL (round-trip parse + bbox check) and reports the result.
    """
    try:
        geom = body_for_spec(spec)
    except ValueError as exc:
        return GenerateResult(
            ok=False, shape="", wrl_path=None, geometry=None,
            attach=None, self_valid=False, error=str(exc),
        )

    wrl_path = write_wrl(geom, out_wrl)
    expected = geom.extents
    self_valid, warns = validate_wrl_geometry(geom, expected_extents=expected)

    return GenerateResult(
        ok=True,
        shape=geom.shape,
        wrl_path=wrl_path,
        geometry=geom,
        attach=None,
        self_valid=self_valid,
        warnings=warns,
    )


def generate_and_attach(
    spec: FootprintSpec,
    kicad_mod_path: Path | str,
    *,
    out_wrl: Optional[Path | str] = None,
    path_style: str = PATH_STYLE_KIPRJMOD,
    project_root: Optional[Path | str] = None,
    model_index: Optional[dict] = None,
    emit_step: bool = False,
    out_step: Optional[Path | str] = None,
) -> GenerateResult:
    """Synthesise (or resolve) a body for ``spec`` and attach it to
    ``kicad_mod_path``.

    ``out_wrl`` defaults to a ``.wrl`` next to the footprint with the same
    stem (per-slug bundle convention), beside a file of that name that is not
    ours. The attach reuses V1's
    :func:`.attach.attach_model` so the ``(model …)`` block, idempotency, and
    path-style handling are identical to the bundled-asset path.

    SR-93 session 3 — generated-vs-vendor provenance:

    - ``model_index`` (a :func:`.index.build_index` mapping): when given, a
      VENDOR model that :func:`.resolve.resolve` finds for this spec wins
      over synthesis — the vendor STEP is attached directly and the result
      carries ``provenance.source == "vendor"`` (no ``.wrl`` is written).
      No index, or no hit → the parametric path below, exactly as before.
    - ``emit_step``: additionally build the real parametric STEP solid
      (:func:`kicad_mcp.threed.solids.generate_step_solid`, needs the
      ``[solids]`` extra) next to the WRL and attach the STEP instead of
      the WRL (a mechanical pipeline can consume it; KiCad renders both).
      Kernel missing → graceful degrade to the WRL attach with a warning,
      mirroring the module contract. ``out_step`` defaults to ``.step``
      next to the footprint.

    Every attached model carries a :class:`ModelProvenance` so a bundle can
    prove whether its 3D body is vendor truth or a parametric approximation.
    """
    mod = Path(kicad_mod_path)

    # --- vendor-first: an index hit is strictly better than synthesis -----
    if model_index is not None:
        rr = resolve(spec, model_index)
        if rr.entry is not None:
            entry: ModelEntry = rr.entry
            att = attach_model(
                mod,
                entry.path,
                path_style=path_style,
                project_root=project_root,
            )
            return GenerateResult(
                ok=att.ok,
                shape="vendor",
                wrl_path=None,
                geometry=None,
                attach=att,
                self_valid=True,
                warnings=att.warnings or (),
                error=att.error,
                provenance=ModelProvenance(
                    source="vendor",
                    model_path=entry.path,
                    detail={
                        "stem": entry.stem,
                        "library": entry.library,
                        "index_source": entry.source,
                        "candidates_tried": list(rr.candidates_tried),
                    },
                ),
            )

    # A default name beside the footprint may be somebody's own model (#59); a path the
    # caller gave is the caller's choice.
    part = spec.part_number or mod.stem
    kept: list[str] = []
    wrl = Path(out_wrl) if out_wrl else choose(mod.with_suffix(".wrl"), part=part, notes=kept)

    gen = generate_body(spec, wrl)
    if not gen.ok or gen.wrl_path is None:
        return gen
    record(gen.wrl_path, part=part)

    # --- optional parametric STEP solid, attached in preference to the WRL
    step_path: Optional[Path] = None
    step_detail: dict = {}
    warnings: tuple[str, ...] = ()
    if emit_step:
        from .solids import SolidsUnavailable, generate_step_solid

        try:
            sres = generate_step_solid(spec, Path(out_step) if out_step else choose(
                mod.with_suffix(".step"), part=part, notes=kept))
        except SolidsUnavailable as exc:
            warnings += (f"emit_step requested but no kernel: {exc}",)
        else:
            if sres.ok and sres.step_path is not None:
                step_path = sres.step_path
                record(step_path, part=part)
                step_detail = {
                    "backend": sres.backend,
                    "geometry_hash": sres.geometry_hash,
                    "fingerprint": sres.fingerprint,
                }
            else:
                warnings += (
                    f"parametric STEP solid failed ({sres.error}); "
                    "attaching the WRL mesh instead",)

    model_target = step_path if step_path is not None else gen.wrl_path
    att = attach_model(
        mod,
        model_target,
        path_style=path_style,
        project_root=project_root,
    )
    return GenerateResult(
        ok=gen.ok and att.ok,
        shape=gen.shape,
        wrl_path=gen.wrl_path,
        geometry=gen.geometry,
        attach=att,
        self_valid=gen.self_valid,
        warnings=(*gen.warnings, *kept, *warnings, *(att.warnings or ())),
        error=att.error,
        step_path=step_path,
        provenance=ModelProvenance(
            source="generated",
            model_path=model_target,
            detail={
                "generator": "kicad_mcp.threed",
                "shape": gen.shape,
                "formats": ("wrl", "step") if step_path else ("wrl",),
                **step_detail,
            },
        ),
    )


__all__ = [
    "GenerateResult",
    "ModelProvenance",
    "body_for_spec",
    "cyl_body_params",
    "generate_and_attach",
    "generate_body",
    "rect_body_params",
]
