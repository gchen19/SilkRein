"""Run a full-wave FDTD simulation and post-process to Z0 + S-parameters.

V1 target: the single-ended microstrip validation. ``simulate_microstrip``
reads the trace + stackup straight off a routed ``.kicad_pcb`` (via the same
parsers the analytical tools use), builds the FDTD-idiomatic model (dielectric
substrate, thin PEC trace, ground = z-min PEC boundary — the canonical openEMS
microstrip recipe), meshes it (thirds rule + λ/N), drops an MSL port at each
trace end, runs the engine, and extracts the line's characteristic impedance,
effective permittivity, and S11/S21.

This is deliberately microstrip-specific: it's the *validation* milestone that
cross-checks the field solver against the closed-form ``analyze_impedance``.
Meshing an arbitrary routed board (the general exporter CSX from
:mod:`export`) is the open research-grade problem and a later increment.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

import numpy as np
from silkroute.analysis.analysis.impedance import (
    differential_z0_microstrip,
    differential_z0_stripline,
    microstrip_eps_eff,
    microstrip_z0,
    parse_stackup,
)
from silkroute.analysis.analysis.pdn import _parse_pcb

from .backend import OpenEMSBackend
from .conductor_loss import NP_TO_DB, SHEET_LOSS_CAVEAT, wheeler_alpha_c_np
from .conductor_model import effective_loss_model, fallback_warnings, sheet_census
from .debye import (
    DIELECTRIC_MODELS,
    DebyeParams,
    attach_debye_material,
    debye_params_from_dk_df,
    debye_tan_delta,
    djordjevic_sarkar_params,
    resolve_df_band,
    tan_delta_profile,
)
from .export import export_to_csxcad
from .mesh import (
    MeshBudgetError,
    add_edge,
    build_general_mesh,
    lambda_resolution_mm,
    snap_lines_to,
)
from .ports import (
    add_lumped_port,
    add_msl_port_pair,
    set_microstrip_boundaries,
    set_open_boundaries,
    set_stripline_boundaries,
)

# SR-1832: the implementation moved VERBATIM into sibling modules, cut along this
# file's dependency seams (board -> microstrip -> ports -> nets -> sparams ->
# coupled). Every moved name is re-exported so ``run.X`` keeps resolving for
# every import site. Rebinding a MOVED name HERE changes nothing the moved code
# calls: each sibling binds what it uses at import, so a monkeypatch must
# target the module whose code makes the call (e.g.
# ``run_ports._prepare_sim``).
# ruff: noqa: F401
from .run_board import (
    _C0,
    _COPPER_SIGMA,
    _EPS0,
    _FR4_TAN_DELTA,
    _NEED_HEIGHT,
    _analytic_alpha,
    _copper_thickness_mm,
    _dielectric_gap,
    _extract_microstrip,
    _new_fdtd,
    _require_backend,
    _resolve_dielectric,
    _resolve_net_id,
    _stripline_gap,
)
from .run_coupled import (
    _extract_coupled_lines,
    simulate_coupled_lines,
)
from .run_microstrip import (
    simulate_microstrip,
)
from .run_nets import (
    auto_ports,
    find_open_ends,
    pad_ports,
    simulate_net,
)
from .run_ports import (
    _band_centre_hz,
    _ensure_port_mesh_lines,
    _prepare_sim,
    _resolve_port,
    simulate_ports,
)
from .run_sparams import (
    _M,
    _M_INV,
    _SQRT2,
    mixed_mode_transform,
    renormalize_sparams,
)
from .workdir import manages_sim_workdir, preserve_cwd
