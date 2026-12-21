"""Footprint authoring: deterministic parametric generators + external backends.

Two surfaces:
  - ``generators``: exact-dimension inputs → KicadModTree Footprint for common
    package families (SOIC/SOP, QFN, two-terminal passives). Zero guessing.
  - ``backends``: protocol for "give me a part number, get a footprint" — the
    external-tool slot (SnapEDA, Ultra Librarian, etc.). Stubbed for now.

A library helper saves any Footprint into a ``.pretty`` directory that KiCad
can load directly.
"""
from silkroute.parts.footprints.availability import (
    SOURCING_BACKEND_NAMES,
    no_sourcing_backend_warning,
    sourcing_availability,
)
from silkroute.parts.footprints.backends import FootprintArtifact, FootprintBackend, FootprintQuery
from silkroute.parts.footprints.diff import (
    DEFAULT_TOLERANCES,
    DimensionCheck,
    FidelityTolerances,
    FootprintFidelityDiff,
    diff_footprint,
)
from silkroute.parts.footprints.digikey import DigiKeyBackend
from silkroute.parts.footprints.drc_runner import DrcResult, DrcViolation, run_drc
from silkroute.parts.footprints.generators import (
    PadSite,
    bga,
    dip,
    do214,
    land_pattern,
    lqfp,
    parse_jedec_row_range,
    qfn,
    qfn18_udcf,
    sod,
    soic,
    sot23,
    to92,
    to220,
    to252,
    twopad,
    vqfn_hr10_rpa,
    vqfn_rhl0020a,
    wqfn_fcrlf33,
)
from silkroute.parts.footprints.kicad_builtin import KicadBuiltinBackend
from silkroute.parts.footprints.land_patterns_ti import vqfn_hr9_rwl0009a
from silkroute.parts.footprints.lcsc import LCSCBackend
from silkroute.parts.footprints.library import (
    save_current_format,
    save_to_pretty,
    upgrade_saved_footprint,
)
from silkroute.parts.footprints.mount_agreement import (
    MOUNT_SMD,
    MOUNT_THT,
    PartMountCheck,
    check_mount_agreement,
    footprint_mount_class,
    footprint_package_family,
    package_mount_class,
)
from silkroute.parts.footprints.mouser import MouserBackend, MouserPartListing, MouserRateLimitError
from silkroute.parts.footprints.registry import (
    DEFAULT_BACKEND_ORDER,
    FetchResult,
    adopt_artifact,
    fetch_footprint,
    get_backend,
    register_backend,
    registered_backends,
    write_provenance,
)
from silkroute.parts.footprints.snapeda import SnapedaBackend
from silkroute.parts.footprints.ultralibrarian import UltraLibrarianBackend
from silkroute.parts.footprints.validate import (
    FootprintValidationIssue,
    FootprintValidationReport,
    PadOverlap,
    check_kicad_mod,
    find_mask_paste_issues,
    find_pad_overlaps,
    find_silk_over_holes,
    find_silk_over_pads,
    has_courtyard,
    validate_footprint,
)

__all__ = [
    "DEFAULT_BACKEND_ORDER",
    "DEFAULT_TOLERANCES",
    "DigiKeyBackend",
    "DimensionCheck",
    "DrcResult",
    "DrcViolation",
    "FetchResult",
    "FidelityTolerances",
    "FootprintArtifact",
    "FootprintBackend",
    "FootprintFidelityDiff",
    "FootprintQuery",
    "FootprintValidationIssue",
    "FootprintValidationReport",
    "KicadBuiltinBackend",
    "LCSCBackend",
    "MOUNT_SMD",
    "MOUNT_THT",
    "MouserBackend",
    "MouserPartListing",
    "MouserRateLimitError",
    "PadOverlap",
    "PadSite",
    "PartMountCheck",
    "SOURCING_BACKEND_NAMES",
    "SnapedaBackend",
    "UltraLibrarianBackend",
    "adopt_artifact",
    "bga",
    "check_kicad_mod",
    "check_mount_agreement",
    "diff_footprint",
    "dip",
    "do214",
    "fetch_footprint",
    "find_mask_paste_issues",
    "find_pad_overlaps",
    "find_silk_over_holes",
    "find_silk_over_pads",
    "footprint_mount_class",
    "footprint_package_family",
    "get_backend",
    "has_courtyard",
    "land_pattern",
    "lqfp",
    "no_sourcing_backend_warning",
    "package_mount_class",
    "parse_jedec_row_range",
    "qfn",
    "qfn18_udcf",
    "register_backend",
    "registered_backends",
    "run_drc",
    "save_current_format",
    "save_to_pretty",
    "upgrade_saved_footprint",
    "write_provenance",
    "sod",
    "soic",
    "sourcing_availability",
    "sot23",
    "to220",
    "to252",
    "to92",
    "twopad",
    "validate_footprint",
    "vqfn_hr10_rpa",
    "vqfn_hr9_rwl0009a",
    "vqfn_rhl0020a",
    "wqfn_fcrlf33",
]
