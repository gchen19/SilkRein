"""Footprint authoring: deterministic parametric generators + external backends.

Two surfaces:
  - ``generators``: exact-dimension inputs → ``writer.Footprint`` for common
    package families (SOIC/SOP, QFN, two-terminal passives). Zero guessing.
  - ``backends``: protocol for "give me a part number, get a footprint" — the
    external-tool slot (SnapEDA, Ultra Librarian, etc.). Stubbed for now.

A library helper saves any Footprint into a ``.pretty`` directory that KiCad
can load directly.
"""
from silkrein.parts.footprints.availability import (
    SOURCING_BACKEND_NAMES,
    no_sourcing_backend_warning,
    sourcing_availability,
)
from silkrein.parts.footprints.backends import FootprintArtifact, FootprintBackend, FootprintQuery
from silkrein.parts.footprints.cern import CernBackend
from silkrein.parts.footprints.diff import (
    DEFAULT_TOLERANCES,
    DimensionCheck,
    FidelityTolerances,
    FootprintFidelityDiff,
    diff_footprint,
)
from silkrein.parts.footprints.digikey import DigiKeyBackend
from silkrein.parts.footprints.drc_runner import DrcResult, DrcViolation, run_drc
from silkrein.parts.footprints.generators import (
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
    vqfn_rhl0020a,
    wqfn_fcrlf33,
)
from silkrein.parts.footprints.kicad_builtin import KicadBuiltinBackend
from silkrein.parts.footprints.land_patterns_adi import qfn18_udcf_05081617
from silkrein.parts.footprints.land_patterns_ti import (
    vqfn20_rhl0020a,
    vqfn_hr9_rwl0009a,
    vqfn_hr10_rpa0010a,
    wqfn_fcrlf33_vbd0033a,
)
from silkrein.parts.footprints.lcsc import LCSCBackend
from silkrein.parts.footprints.library import (
    save_current_format,
    save_to_pretty,
    upgrade_saved_footprint,
)
from silkrein.parts.footprints.mount_agreement import (
    MOUNT_SMD,
    MOUNT_THT,
    PartMountCheck,
    check_mount_agreement,
    footprint_mount_class,
    footprint_package_family,
    package_mount_class,
)
from silkrein.parts.footprints.mouser import MouserBackend, MouserPartListing, MouserRateLimitError
from silkrein.parts.footprints.registry import (
    DEFAULT_BACKEND_ORDER,
    FetchResult,
    adopt_artifact,
    fetch_footprint,
    get_backend,
    register_backend,
    registered_backends,
    write_provenance,
)
from silkrein.parts.footprints.snapeda import SnapedaBackend
from silkrein.parts.footprints.ultralibrarian import UltraLibrarianBackend
from silkrein.parts.footprints.validate import (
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
    "CernBackend",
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
    "qfn18_udcf_05081617",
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
    "vqfn20_rhl0020a",
    "vqfn_hr10_rpa0010a",
    "vqfn_hr9_rwl0009a",
    "vqfn_rhl0020a",
    "wqfn_fcrlf33",
    "wqfn_fcrlf33_vbd0033a",
]
