"""Power-rail & consumption synthesis — the inverse of ``analysis/power_tree``.

SR-100, sessions 1–2. Given the *active* parts a design architect chose — each
carrying a **declared** ``supply_spec`` (rails needed, voltage window per
rail, Iq + I_active, analog-clean flag, split/negative-rail needs) — derive:

1. the minimum sensible **rail set**: rails merge only where their voltage
   windows intersect; analog-clean never merges with noisy digital; reference
   rails stay apart (accuracy semantics); negative rails are their own
   domain. The merge/don't-merge rationale is recorded **per rail** —
   explainability is the contract.
2. the per-rail **consumption budget**: ΣIq + ΣI_active with an explicit,
   documented, overridable headroom policy; totals surfaced for source and
   thermal sizing.
3. a **regulator per rail** from an explicit LDO-vs-switcher decision table:
   real dissipation watts ``(Vin_max−Vout)·I`` checked against package-realistic
   θJA limits, noise-sensitive analog → LDO (LDO-post-switcher when the drop
   is large), an efficiency floor for meaningful currents. Every decision
   carries its rationale and a plain-dict part requirement in the SR-89
   interchange shape (``part_class`` / ``constraints`` / ``package_ceiling``
   / ``availability`` / ``priorities``) — no import of the triage engine.
4. a **round-trip verification** (the free oracle): the synthesized power
   delivery is built into the ``describe_project``-shaped circuit that
   ``analysis/power_tree.py`` walks, the extractor runs on it, and the
   extracted tree must match the derived one (sources → regulators → rails →
   consumers). The same circuit is graded by ``analysis/pin_voltage.py`` with
   every consumer pin's *declared* window as an override; zero violations and
   zero warnings is the bar. Synthesis and extraction are inverses, so the
   round trip costs nothing and catches everything structural.

The supply spec is *declared* input data — deterministic and testable.
Datasheet extraction of supply specs is a separate, later concern (the
SR-86-shaped hard problem; explicitly out of scope here). The schema lives in
this module rather than on ``pcb_writer.PartSpec`` because supply synthesis
runs *upstream* of spec emission (architect phase, like ``filter_synthesis``
and ``matching_network``, which take the same plain-dict requests): a
``PartSpec`` models a part already committed to a board; a ``supply_spec``
describes what a candidate part *needs* before any board exists.

Naming contract with the extractor: every generated rail name must be
legible to ``analysis.annotate`` — ``classify_net(name) == "power"`` and,
for positive rails, ``infer_rail_voltage(name)`` must equal the derived
target (asserted at synthesis time). Negative rails are named ``VEE*``
(power-classified but voltage-opaque to name inference, which cannot express
negative rails); the verifier enriches their ``voltage_nominal_v`` from the
design and reports them in ``enriched_rails``.

Session 3 (mid-supply bias networks, SR-100): a ``role="bias"`` rail whose
members are all bias consumers is synthesized as a passive two-resistor
divider **descriptor** off its parent rail (:func:`_bias_network`) instead of
a regulator — ratio-exact legs, an RC-corner decoupling cap, and a
``buffer_required`` flag that trips when the consumer DC draw would sag the
divider. The buffered op-amp sub-circuit that flag calls for is **not** emitted
here (deferred). Reference rails remain ``role="reference"`` needs that select
a series voltage reference. The SR-98 architect hookup stays out of this module.

Rail sequencing (SR-100, final slice): parts *declare* ordering requirements on
their ``supply_spec`` (``sequencing: [{"first", "then", ...}]`` between their
own rail names — "core before IO", "AVDD after DVDD", optional min/max delay).
A part with no declared requirement contributes none — requirements are never
invented. :func:`synthesize_rail_sequencing` maps the declared constraints
onto the derived rails and topologically sorts them into a power-up (and
power-down, per-constraint policy, default reverse) step order with a
deterministic tiebreak. Conflicts are reported explicitly — a constraint
between two part rails that merged into one physical rail, a cycle, or a
min-delay chain that already exceeds a declared max delay yields an
``ok=False`` verdict naming the offending constraints, never a forced pick.
Each ordered rail carries an **enable-chain descriptor** (rail N's first-stage
regulator EN driven by rail N-1's power-good) — descriptor-level, like the
bias network started. :func:`verify_rail_sequencing` is the round-trip oracle:
the synthesized order is realized as ``analysis/graph.CausalityGraph`` enable
edges and both checked by ``analysis/sequence.verify_boot_sequence`` and
re-derived by ``derive_boot_sequence`` — synthesis and analysis are inverses.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Optional

from silkroute.analysis.analysis.annotate import annotate, classify_net, infer_rail_voltage
from silkroute.analysis.analysis.graph import CausalityGraph, NetGraph
from silkroute.analysis.analysis.pin_voltage import (
    build_pin_voltage_overlay,
    check_pin_voltage_tolerance,
)
from silkroute.analysis.analysis.power_tree import _REGULATOR_RE, build_power_tree
from silkroute.analysis.analysis.sequence import derive_boot_sequence, verify_boot_sequence

__all__ = [
    "RailNeed",
    "SequenceRequirement",
    "SupplySpec",
    "parse_supply_spec",
    "opamp_supply_spec",
    "adc_supply_spec",
    "mcu_supply_spec",
    "derive_rails",
    "bias_subcircuit_spec",
    "synthesize_power_tree",
    "synthesize_rail_sequencing",
    "verify_power_design",
    "verify_rail_sequencing",
    "DEFAULT_HEADROOM_FRACTION",
    "DEFAULT_EFFICIENCY_FLOOR",
    "PACKAGE_THERMAL_TABLE",
    "BIAS_DIVIDER_TOTAL_OHMS",
    "BIAS_DECOUPLE_CORNER_HZ",
    "BIAS_LOAD_CURRENT_FRACTION",
]

# SR-1667: the implementation moved VERBATIM into sibling modules, cut along this
# file's dependency seams (policy -> spec -> rails -> stages -> bias ->
# describe -> sequencing -> design). Every name it used to define is
# re-exported so ``power_synthesis.X`` keeps resolving for every import site.
# Rebinding a name HERE changes nothing the code calls: each sibling binds what
# it uses at import, so a monkeypatch must target the module whose code makes
# the call (e.g. ``power_synth_stages._pick_package``).
# ruff: noqa: F401
from silkroute.authoring.authoring.power_synth_bias import (
    _bias_network,
    _fmt_farads,
    _fmt_ohms,
    bias_subcircuit_spec,
)
from silkroute.authoring.authoring.power_synth_describe import (
    _design_to_describe,
)
from silkroute.authoring.authoring.power_synth_design import (
    synthesize_power_tree,
    verify_power_design,
)
from silkroute.authoring.authoring.power_synth_policy import (
    _DEFAULT_AVAILABILITY,
    _RAIL_ROLES,
    ANALOG_NOISE_UVRMS_MAX,
    ANALOG_PSRR_1KHZ_DB_MIN,
    BIAS_DECOUPLE_CORNER_HZ,
    BIAS_DIVIDER_TOTAL_OHMS,
    BIAS_LOAD_CURRENT_FRACTION,
    DEFAULT_EFFICIENCY_FLOOR,
    DEFAULT_HEADROOM_FRACTION,
    EFFICIENCY_CURRENT_THRESHOLD_A,
    LDO_DROPOUT_V,
    LDO_GROUND_CURRENT_A,
    PACKAGE_THERMAL_TABLE,
    POST_LDO_INPUT_MARGIN_V,
    SWITCHER_EFFICIENCY,
    T_AMBIENT_C,
    T_JUNCTION_MAX_C,
    THERMAL_DERATING,
    junction_c,
    package_usable_w,
)
from silkroute.authoring.authoring.power_synth_rails import (
    _FAM_ORDER,
    _FAM_SEPARATION_REASON,
    _FAM_SUFFIX,
    _budget_rail,
    _need_family,
    _pick_target,
    _rail_name,
    derive_rails,
)
from silkroute.authoring.authoring.power_synth_sequencing import (
    _chain_stages,
    _topo_steps,
    synthesize_rail_sequencing,
    verify_rail_sequencing,
)
from silkroute.authoring.authoring.power_synth_spec import (
    _POWER_DOWN_POLICIES,
    RailNeed,
    SequenceRequirement,
    SupplySpec,
    _format_rail_voltage,
    _parse_sequencing,
    _parse_source,
    adc_supply_spec,
    mcu_supply_spec,
    opamp_supply_spec,
    parse_supply_spec,
)
from silkroute.authoring.authoring.power_synth_stages import (
    _EXPECTED_KIND_GUESS,
    _LINEAR_KINDS,
    _PART_CLASS,
    _max_drop,
    _pick_package,
    _pre_window,
    _rail_name_intermediate,
    _requirement,
    _select_stages,
    _stage,
    stage_thermal,
    thermal_warning,
)
