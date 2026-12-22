"""Phase 7c — full-wave SI via openEMS (FDTD).

Linux- *and* macOS-capable (the engine builds from source on both; see
``design/phase_7c_openems_scope.md`` for the verified install recipe — the
openEMS docs' Homebrew formula is broken). The Python bindings (``CSXCAD`` +
``openEMS``) are imported lazily so this package stays importable everywhere;
``OpenEMSBackend.available()`` reports whether they're actually installed,
mirroring ``SpiceBackend`` / ``FreeroutingJarBackend``.

Current surface: ``OpenEMSBackend`` (discovery), ``export_to_csxcad`` (the
KiCad→CSXCAD geometry bridge), ``simulate_microstrip`` (the validated full-wave
Z0 / S-parameter run cross-checked against ``analyze_impedance``),
``simulate_ports`` (general N-port S-parameters of an arbitrary routed board via
lumped ports — validated on the microstrip known-answer),
``rf_net_sparams`` (issue SR-95 — the one-call plan → solve → health-gate
productization of the SR-288 general-board recipe; ``health_verdict`` is its
measured trust rule), the crosstalk calibration oracle in :mod:`.xtalk` (issues
SR-91/SR-590 — ``emit_coupled_pair_pcb`` → ``run_calibration_point`` →
``crosstalk_calibration_report``: the loop that measures the coupling model the
router's clearance rules are written from), and ``register(mcp)`` (attaches the
openEMS MCP tools to the main server).
"""
from .backend import OpenEMSBackend
from .debye import (
    DIELECTRIC_MODELS,
    MAX_POLE_SPACING_DECADES,
    DebyeParams,
    attach_debye_material,
    constant_kappa_tan_delta,
    debye_eps,
    debye_params_from_dk_df,
    debye_tan_delta,
    djordjevic_sarkar_params,
    min_poles_for_band,
    resolve_df_band,
)
from .diagnose import (
    check_net_connectivity,
    check_rasterized_connectivity,
    parse_pec_dump,
)
from .export import ExportedModel, export_to_csxcad
from .mesh import MeshBudgetError
from .run import (
    _analytic_alpha as analytic_microstrip_loss,
)
from .run import (
    auto_ports,
    find_open_ends,
    mixed_mode_transform,
    simulate_coupled_lines,
    simulate_microstrip,
    simulate_net,
    simulate_ports,
)
from .server import register
from .sparams import health_verdict, rf_net_sparams
from .xtalk import (
    CALIBRATED_ENVELOPE,
    CALIBRATED_ENVELOPES,
    MODEL_CAVEATS,
    coupling_model_errors,
    crosstalk_calibration_report,
    emit_coupled_pair_pcb,
    emit_coupled_stripline_pcb,
    envelope_check,
    fit_coupling_ab,
    next_fext_from_result,
    run_calibration_point,
)

__all__ = [
    "OpenEMSBackend", "ExportedModel", "export_to_csxcad", "MeshBudgetError",
    "simulate_microstrip", "simulate_ports", "simulate_net",
    "rf_net_sparams", "health_verdict",
    "check_rasterized_connectivity", "check_net_connectivity",
    "parse_pec_dump",
    "emit_coupled_pair_pcb", "emit_coupled_stripline_pcb",
    "run_calibration_point", "next_fext_from_result",
    "fit_coupling_ab", "coupling_model_errors", "crosstalk_calibration_report",
    "envelope_check", "MODEL_CAVEATS", "CALIBRATED_ENVELOPE",
    "CALIBRATED_ENVELOPES",
    "auto_ports", "find_open_ends",
    "mixed_mode_transform", "simulate_coupled_lines", "analytic_microstrip_loss",
    "DebyeParams", "debye_params_from_dk_df", "debye_eps", "debye_tan_delta",
    "constant_kappa_tan_delta", "attach_debye_material", "djordjevic_sarkar_params",
    "DIELECTRIC_MODELS", "resolve_df_band",
    "min_poles_for_band", "MAX_POLE_SPACING_DECADES",
    "register",
]
