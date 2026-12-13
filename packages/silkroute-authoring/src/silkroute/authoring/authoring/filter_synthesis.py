"""Filter synthesis: response spec → component values → verified design.

Closes the missing analysis→design direction (issue SR-96): from a desired
filter response (kind, family, corner/center, order or attenuation targets,
impedance), synthesize component values for a chosen topology, snap them to
E-series preferred values, verify the resulting response analytically, and
emit a buildable ``CircuitSpec`` plus a SPICE deck for ngspice round-trip.

Families
    butterworth   maximally flat; cutoff = −3 dB point
    chebyshev     equiripple; cutoff = ripple-band edge (NOT −3 dB)
    bessel        maximally flat group delay; cutoff = −3 dB point.
                  Active topologies only (ladder g-values would need
                  network synthesis — deferred).

Topologies
    passive_lc    doubly-terminated LC ladder (shunt-first), LP/HP/BP/BS
    sallen_key    unity-gain Sallen-Key biquad cascade, LP/HP
    mfb           multiple-feedback biquad cascade, LP (inverting) and BP
    rc            single first-order RC, LP/HP

All math is closed-form or numpy — no scipy, no ngspice required. The
analytic verifier recomputes the response from the *snapped* component
values (ABCD chain matrices for ladders, biquad products from the achieved
f0/Q for cascades), so a wrong design formula cannot pass its own tests.

Chebyshev even-order ladders require an unequal load termination
(g_{n+1} = coth²(β/4)); the required load is reported as ``load_ohm``.

Stage design equations were derived by nodal analysis of the emitted
netlists (same conventions as TI SLOA024/SLOA049):
    SK LP  (R1 in→A, R2 A→B+, C1 A→out, C2 B→gnd):
        den = s²R1R2C1C2 + sC2(R1+R2) + 1 ; needs C1 ≥ 4Q²·C2
    SK HP  (C1 in→A, C2 A→B+, R1 A→out, R2 B→gnd), equal C:
        den = s²R1R2C² + sR1·2C + 1 ; Q = √(R2/R1)/2 (always solvable)
    MFB LP (R1 in→A, R2 A→out, R3 A→inv, C1 A→gnd, C2 inv→out):
        den = s²C1C2R2R3 + sC2(R2 + R3 + R2R3/R1) + 1
        needs C1 ≥ 4Q²(1+H0)·C2 ; gain = −R2/R1
    MFB BP (R1 in→A, R3 A→gnd, C1 A→inv, C2 A→out, R2 inv→out), equal C:
        ω0² = (1/R1+1/R3)/(C²R2) ; Q = ω0R2C/2 ; center gain = R2/(2R1)
        needs H0 < 2Q²
"""

from __future__ import annotations

import math
from typing import Optional

import numpy as np

__all__ = [
    "synthesize_filter",
    "check_bode_mask",
    "snap_e_series",
    "e_series_values",
    "required_order",
    "butterworth_g",
    "chebyshev_g",
    "lowpass_poles",
    "format_value",
]

# SR-1681: the implementation moved VERBATIM into sibling modules, cut along this
# file's dependency seams (values -> prototype -> ladder -> biquad -> verify ->
# opamp -> emit -> design). Every name it used to define is re-exported so
# ``filter_synthesis.X`` keeps resolving for every import site. Rebinding a
# name HERE changes nothing the code calls: each sibling binds what it uses at
# import, so a monkeypatch must target the module whose code makes the call
# (e.g. ``filter_synth_opamp._check_opamp``).
# ruff: noqa: F401
from silkroute.analysis.authoring.filter_synth_values import (
    _E12,
    _E24,
    _PREFIXES,
    _SERIES,
    _geometric_series,
    e_series_values,
    format_value,
    snap_e_series,
)
from silkroute.authoring.authoring.filter_synth_biquad import (
    _biquad_response,
    _geffe_bp_pairs,
    _mfb_bp,
    _mfb_lp,
    _rc_stage,
    _sallen_key_hp,
    _sallen_key_lp,
    _snap_cap_at_least,
)
from silkroute.authoring.authoring.filter_synth_design import (
    synthesize_filter,
)
from silkroute.authoring.authoring.filter_synth_emit import (
    _OPAMP_SPICE,
    _active_circuit_spec,
    _emit_element,
    _passive_circuit_spec,
    _spice_deck,
)
from silkroute.authoring.authoring.filter_synth_ladder import (
    _ladder_denormalize,
    _ladder_response,
)
from silkroute.authoring.authoring.filter_synth_opamp import (
    _4KT,
    _analysis_grid,
    _cascade_finite,
    _check_opamp,
    _opamp_open_loop,
    _opamp_requirements,
    _passband_deviation_db,
    _passband_mask,
    _required_gbw,
    _signal_spec,
    _stage_noise_gain,
    _stage_response_finite,
)
from silkroute.authoring.authoring.filter_synth_prototype import (
    _FAMILIES,
    _KINDS,
    _TOPOLOGIES,
    _bessel_poles,
    butterworth_g,
    chebyshev_g,
    lowpass_poles,
    required_order,
)
from silkroute.authoring.authoring.filter_synth_verify import (
    _EDGE_3DB,
    _edge_down,
    _edge_up,
    _interp_crossing,
    _verify,
    check_bode_mask,
)
