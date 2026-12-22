"""Phase 17 — datasheet-driven layout recipes.

A *recipe* (:mod:`.schema`) is a per-part-type, pin-function-keyed transcription
of a power-IC datasheet's "Layout Guidelines". The *binder* (:mod:`.binder`)
resolves a recipe against a concrete ``CircuitSpec`` into a :class:`BoundRecipe`
of real refs/nets. A later slice (D3) compiles a :class:`BoundRecipe` into the
shipped Phase-16 emitters (relative anchors, pours, widths, keep-out/clearance,
the ``(type fix)`` hot loop).

The best-of-N placement sweeps (:mod:`.place_best`, :mod:`.place_nuisance`) and
the recipe extractor drive the whole ``build_project``, so they belong to
authoring, not layout, and this package no longer re-exports them (SR-3091):
import them from their own modules.
"""
from __future__ import annotations

from .binder import (
    BoundCompanion,
    BoundRecipe,
    Unresolved,
    bind_recipe,
)
from .compiler import CompiledRecipes, compile_recipes
from .considerations_grader import (
    ConsiderationCheck,
    ConsiderationScore,
    ConsiderationThresholds,
    score_layout_considerations,
)
from .coupling_grader import (
    CouplingComparison,
    CouplingGrade,
    compare_coupling,
    coupling_transfer_impedance,
    grade_ground_coupling,
)
from .datasheet_intent import (
    DatasheetIntentScore,
    IntentCheck,
    IntentThresholds,
    score_datasheet_intent,
)
from .grader import (
    CompanionGrade,
    CompanionSlack,
    GradeComparison,
    PlacementFidelity,
    PourGrade,
    RecipeGrade,
    RoutabilityAxis,
    SideFidelity,
    SideGrade,
    StrategicCompleteness,
    compare_grades,
    grade_placement_fidelity,
    grade_recipe_compliance,
    grade_side_fidelity,
    grade_strategic_completeness,
)
from .hot_loop import (
    generate_gate_escape_vias,
    generate_hot_loop_escape_wiring,
    generate_hot_loop_wiring,
    generate_inner_links,
    generate_island_spines,
    generate_pin_escape_stubs,
    generate_return_vias,
    generate_sense_vias,
    generate_sw_escape,
    generate_thermal_via_field,
    generate_via_in_pad_fanout,
    generate_wide_net_escapes,
    generate_wide_net_vias,
)
from .pour_grader import (
    IslandGrade,
    IslandPourGrade,
    grade_pour_compliance,
)
from .route_grader import (
    ClearanceGrade,
    NetContinuityGrade,
    RouteGrade,
    RouteGradeComparison,
    compare_route_grades,
    grade_route_compliance,
    keepout_crosstalk_rules,
)
from .schema import (
    Companion,
    Keepout,
    LayoutRecipe,
    PartMatch,
    PourSpec,
    RecipeSchemaError,
    WideNet,
    library_recipe,
    library_recipes,
    load_recipe,
    select_library_recipes,
)

__all__ = [
    "LayoutRecipe", "PartMatch", "Companion", "WideNet", "Keepout", "PourSpec",
    "RecipeSchemaError", "load_recipe", "library_recipe", "library_recipes",
    "select_library_recipes",
    "bind_recipe", "BoundRecipe", "BoundCompanion", "Unresolved",
    "compile_recipes", "CompiledRecipes", "generate_hot_loop_wiring",
    "generate_gate_escape_vias",
    "generate_hot_loop_escape_wiring", "generate_inner_links",
    "generate_pin_escape_stubs",
    "generate_island_spines", "generate_return_vias", "generate_sense_vias",
    "generate_via_in_pad_fanout",
    "generate_sw_escape", "generate_thermal_via_field",
    "generate_wide_net_escapes", "generate_wide_net_vias",
    "grade_recipe_compliance", "compare_grades", "RecipeGrade",
    "grade_strategic_completeness", "StrategicCompleteness",
    "grade_side_fidelity", "SideFidelity", "SideGrade",
    "grade_placement_fidelity", "PlacementFidelity", "CompanionSlack",
    "RoutabilityAxis",
    "CompanionGrade", "PourGrade", "GradeComparison",
    "grade_route_compliance", "compare_route_grades", "keepout_crosstalk_rules",
    "RouteGrade", "RouteGradeComparison", "NetContinuityGrade", "ClearanceGrade",
    "grade_pour_compliance", "IslandPourGrade", "IslandGrade",
    "grade_ground_coupling", "coupling_transfer_impedance", "compare_coupling",
    "CouplingGrade", "CouplingComparison",
    "score_datasheet_intent", "DatasheetIntentScore", "IntentCheck",
    "IntentThresholds",
    "score_layout_considerations", "ConsiderationScore", "ConsiderationCheck",
    "ConsiderationThresholds",
]
