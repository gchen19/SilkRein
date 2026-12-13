"""Board-level configuration: stackup, outline, design rules, fab profiles.

Phase 14a. This is the input schema that turns the hard-coded 2-layer emitter
in :mod:`pcb_writer` into a parameterizable board. A :class:`BoardSpec` rides
on :class:`pcb_writer.CircuitSpec` as an optional ``board`` field; when absent
every existing spec emits byte-for-byte as before (the repo's strongest
invariant), so this module is purely additive.

Two ideas:

* **`BoardSpec`** — what the agent declares: layer count, board size + mounting
  holes, an explicit stackup (or "derive from the fab profile"), and design
  rules (or "inherit the fab profile floors").
* **Fab capability profiles** (:data:`FAB_PROFILES`) — named manufacturer
  capability sets (``jlcpcb_2layer`` / ``jlcpcb_4layer`` / ``generic_2layer``).
  A profile sets the *floors* (min trace / clearance / via / hole), seeds the
  default stackup per layer count, and lets :func:`validate_against_fab` reject
  a board that asks for tighter geometry than the fab supports.

The GENERIC stackup numbers are anchored on the in-tree, KiCad-10-native,
DRC-clean ``solar_charger/solar_charger.kicad_pcb`` (F.Cu/In1.Cu/In2.Cu/B.Cu,
prepreg + core dielectric, FR4 epsilon_r 4.5, loss_tangent 0.02) so an emitted
stackup round-trips through :func:`kicad_mcp.analysis.impedance.parse_stackup`.
Since SR-2553 the ``jlcpcb_2/4/6layer`` and ``oshpark_2/4/6layer`` profiles build
the fab's PUBLISHED stackup instead (:mod:`fab_stackup_catalog`, data in
``analysis/data/fab_stackups.json`` with a source URL and retrieval date per
entry); :func:`stackup_provenance` says which one a board got.

Design-rule floors are JLCPCB's published "Capabilities" page for standard 1-2
layer and 4-layer FR4 (min trace/space 0.127 mm = 5 mil, min via Ø 0.45 / drill
0.2 mm, min annular 0.13 mm, min hole 0.3 mm, 1 oz copper). A reviewer can
re-verify against https://jlcpcb.com/capabilities/pcb-capabilities — they are
the conservative "standard process" numbers, not the advanced/extra-cost tiers.
The via drill was 0.3 mm until SR-2577 read the page's via row (0.15 mm minimum,
0.2 mm at the standard price in a via of 0.45 mm or more); the hole floor, which
the emitted rules and via sizes come from, is unchanged.

Advanced-technology / HDI profiles (issue SR-371) add the sub-0.127 mm tiers:
``jlcpcb_hdi_6layer`` (3.5 mil / 0.0889 mm) and ``pcbway_hdi_multilayer``
(3 mil / 0.075 mm), with laser-microvia + via-in-pad capability and an
assembly axis (``min_component_size_metric``). They give fine-pitch parts a
manufacturable target — notably 01005 passives, whose inherent 0.10 mm
inter-pad gap is below every standard profile's clearance floor.

Electrical-test profiles (issue SR-761, epic SR-758) add the DFT axis:
:data:`TEST_PROFILES` names what a *test* process can physically reach — probe
tip / receptacle diameter, the smallest landable test pad, the test-point pitch
floor, whether a bare via counts as a probe target, and whether the fixture is
single-sided. ``flying_probe`` and ``bed_of_nails`` differ in every one of those
numbers, which is what makes the DFT verdict profile-driven rather than a
hard-coded rule; ``FabProfile.test_methods`` says which of them a given fab
offers.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Optional

from .board_spec_density import (
    PASSIVE_DENSITY_LEVELS,
    PASSIVE_DENSITY_POLICY,
    _passive_pad_gaps,
    check_component_sizes,
    density_passive_sizes,
    density_smallest_package,
    normalize_density,
)
from .board_spec_fabs import (
    _DEFAULT_PROFILE_KEY,
    _JLC_ADVANCED_FLOORS,
    _JLC_FLOORS,
    _JLC_PANEL,
    _PASSIVE_SIZE_ORDER,
    _PCBWAY_HDI_FLOORS,
    FAB_PROFILES,
    can_assemble_package,
    get_fab_profile,
    list_fab_profiles,
)
from .board_spec_impedance import (
    _ABSORBER_FLOOR_MM,
    _CI_TOLERANCE_PCT,
    _MAX_DIELECTRIC_MM,
    _MIN_DIELECTRIC_MM,
    _dielectric_span,
    _impedance_thickness_hint,
    _target_field,
    resolve_stackup,
    solve_impedance_stackup,
)

# SR-1684: the implementation moved VERBATIM into sibling modules, cut along this
# file's dependency seams (model -> profiles -> stackup -> fabs -> density ->
# rules -> impedance -> validate -> parse). Every name it used to define is
# re-exported so ``board_spec.X`` keeps resolving for every import site.
# Rebinding a name HERE changes nothing the code calls: each sibling binds what
# it uses at import, so a monkeypatch must target the module whose code makes
# the call (e.g. ``board_spec_validate._scan_routed_board``).
# ruff: noqa: F401
from .board_spec_model import (
    _MATERIALS,
    BoardSpec,
    DesignRules,
    Fiducial,
    Keepout,
    MountingHole,
    StackupLayer,
    resolve_material,
)
from .board_spec_parse import (
    _KEEPOUT_FLAG_NAMES,
    _MAX_COPPER_LAYERS,
    _parse_design_rules,
    _parse_fiducial,
    _parse_keepout,
    _parse_mounting_hole,
    _parse_stackup_layer,
    parse_board_spec,
)
from .board_spec_profiles import (
    _DEFAULT_TEST_METHOD,
    TEST_PROFILES,
    FabProfile,
    TestProfile,
    get_test_profile,
    list_test_profiles,
    resolve_test_profile,
)
from .board_spec_rules import (
    _base_stackup,
    board_design_rules,
    hdi_design_rules,
    point_in_polygon,
    resolve_design_rules,
    stackup_provenance,
)
from .board_spec_stackup import (
    _NLAYER_COPPER_MM,
    _NLAYER_MIN_CORE_MM,
    _NLAYER_OUTER_PREPREG_MM,
    _OZ_COPPER_MM,
    PlaneAssignment,
    _cu,
    _fr4,
    _resolve_copper_weights,
    _stackup_2layer,
    _stackup_4layer,
    _stackup_6layer,
    _stackup_nlayer,
    assign_planes,
    copper_layer_names,
    solve_target_thickness,
)
from .board_spec_validate import (
    _FiducialGeometry,
    _finding,
    _grade_fiducial_pad,
    _grade_fiducial_pattern,
    _node_at,
    _read_fiducial_geometry,
    _rot_y_down,
    _scan_routed_board,
    _sexpr_num,
    _violation,
    scan_fiducials,
    validate_against_fab,
)
