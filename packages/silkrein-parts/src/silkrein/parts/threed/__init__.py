"""3D model attachment for generated footprints.

V1 = library-lookup tier: index the bundled KiCad ``3dmodels/`` tree plus
any ``ul_*/`` directories from prior DigiKey fetches, then attach the
right ``.step`` to each ``.kicad_mod`` via a ``(model …)`` block.

Hand-rolled body emission (V2) is intentionally out of scope here — see
``design/phase_10c_3d_models.md``.
"""

from silkrein.parts.threed.attach import (
    PATH_STYLE_ABSOLUTE,
    PATH_STYLE_KICAD_3D,
    PATH_STYLE_KIPRJMOD,
    AttachResult,
    attach_model,
    infer_project_root,
)
from silkrein.parts.threed.bodies import (
    BodyGeometry,
    ParsedWrl,
    StepNotImplemented,
    cylindrical_body,
    extruded_prism,
    parse_wrl,
    rectangular_body,
    validate_wrl_geometry,
    write_step,
    write_wrl,
)
from silkrein.parts.threed.generate import (
    GenerateResult,
    ModelProvenance,
    body_for_spec,
    cyl_body_params,
    generate_and_attach,
    generate_body,
    rect_body_params,
)
from silkrein.parts.threed.index import (
    ModelEntry,
    build_index,
    detect_kicad_3dmodel_dir,
    discover_ul_roots,
)
from silkrein.parts.threed.install import (
    DEFAULT_CACHE_DIR,
    ExtractResult,
    extract_appimage_models,
    find_kicad_appimage,
)
from silkrein.parts.threed.resolve import (
    FootprintSpec,
    ResolveResult,
    resolve,
    spec_from_extraction,
)
from silkrein.parts.threed.solids import (
    SolidBackend,
    SolidsUnavailable,
    SolidValidationError,
    StepGenerateResult,
    generate_step_solid,
    get_solid_backend,
    solids_available,
    step_fingerprint,
)
from silkrein.parts.threed.validate import (
    DEFAULT_TOLERANCE_PCT,
    AabbCheckResult,
    courtyard_aabb,
    step_aabb,
    validate_aabb,
)

__all__ = [
    # bodies (V2 parametric geometry)
    "BodyGeometry",
    "ParsedWrl",
    "StepNotImplemented",
    "cylindrical_body",
    "extruded_prism",
    "parse_wrl",
    "rectangular_body",
    "validate_wrl_geometry",
    "write_step",
    "write_wrl",
    # generate (V2 generate + attach hook)
    "GenerateResult",
    "ModelProvenance",
    "body_for_spec",
    "cyl_body_params",
    "generate_and_attach",
    "generate_body",
    "rect_body_params",
    # solids (real STEP via CAD kernel, [solids] extra — issue SR-93)
    "SolidBackend",
    "SolidValidationError",
    "SolidsUnavailable",
    "StepGenerateResult",
    "generate_step_solid",
    "get_solid_backend",
    "solids_available",
    "step_fingerprint",
    # attach
    "AttachResult",
    "PATH_STYLE_ABSOLUTE",
    "PATH_STYLE_KICAD_3D",
    "PATH_STYLE_KIPRJMOD",
    "attach_model",
    "infer_project_root",
    # index
    "ModelEntry",
    "build_index",
    "detect_kicad_3dmodel_dir",
    "discover_ul_roots",
    # install
    "DEFAULT_CACHE_DIR",
    "ExtractResult",
    "extract_appimage_models",
    "find_kicad_appimage",
    # resolve
    "FootprintSpec",
    "ResolveResult",
    "resolve",
    "spec_from_extraction",
    # validate
    "AabbCheckResult",
    "DEFAULT_TOLERANCE_PCT",
    "courtyard_aabb",
    "step_aabb",
    "validate_aabb",
]
