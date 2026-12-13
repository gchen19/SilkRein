"""Phase 3 — the declarative lever REGISTRY (THE selector since slice 6).

Replaced the 8-stage override cascade (deleted from ``selection.py`` in slice 6
after the (C) differential proved combo-identity on the full corpus) with lever
DECLARATIONS: each lever is data — ``{rank, trigger, candidates, improvement,
guard}`` — and one generic fold applies them. The fold result is **independent of
the order the levers are HANDED to the selector** (the (D) gate): stage priority
is the declared ``rank``, not list position, so shuffling the registry yields an
identical pick. Adding a lever = adding a declaration, not another bespoke stage.

⚠ SELECTION-PRESERVING (the Phase-3 hard constraint, PR SR-49 E2×E5): every
predicate below replicated its cascade stage EXACTLY when the cascade existed,
and the (C) differential gate asserted combo-identity on the full corpus before
the cascade's deletion (slice 6). The recorded combo goldens
(tests/goldens/sch_gd_emit/*.combo.json) are the selection lock now. Do NOT
"improve" a guard here without reading the kickoff's E2×E5 section
(design/_archive/sch_gd_phase3_registry_kickoff_2026-06-09.md).

On the fold being a faithful reformulation: the cascade is sequential, but its
per-stage state is exactly ``(chosen build, its combo)`` — every stage's trigger,
candidates, and acceptance read ONLY the current chosen (plus spec/circuit
constants). The comb stage's mid-stage ``cur_*`` rebasing is the same thing: it
re-reads the chosen after each accepted candidate. So "fold levers in rank order,
each candidate judged against the CURRENT chosen" reproduces the cascade
verbatim, while the rank lives in data. What stays genuinely sequential is the
rank ORDER itself (orient before comb before the merge stages) — that ordering is
load-bearing semantics the cascade encoded as code position; here it is one
integer per lever, visible and testable.

Build memo: ``_run_once`` is a pure function of ``(spec, combo)`` (Phase 0a), so
the registry memoizes build tuples per (spec, combo) content key. This is what
makes the (D) permutation gate (8 selector runs) and the (C) differential (two
selectors) affordable — repeated candidates cost one build. The cached RunResult
is shared read-only (same contract as verification/emit_cache);
``_auto_select_levers`` re-runs ``_run_once`` fresh for the returned build, so no
caller ever mutates a memoized result.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import replace as _dc_replace
from typing import Callable, Optional

from silkroute.parts.authoring.pcb.spec_parse import parse_spec

from . import lethal_floor
from . import name_lens as _name_lens
from .layer3_judgment.detectors import (
    _BUS_ALIGNED_CEIL_MM,
    _BUS_SCATTER_TRIGGER_MM,
    _coupled_pair_for_mirror,
    _current_mirror_pair,
    _dropped_port_nets,
    _has_comb_bank,
    _has_compensation_network,
    _has_fb_divider,
    _has_fb_divider_column,
    _has_indicator_motif,
    _signal_bus_scatter,
)

# SR-1820: the implementation moved VERBATIM into sibling modules, cut along this
# file's dependency seams (frames -> levers -> select -> rescue). Every moved
# name is re-exported so ``registry.X`` keeps resolving for every import site.
# Rebinding a MOVED name HERE changes nothing the moved code calls: each
# sibling binds what it uses at import, so a monkeypatch must target the module
# whose code makes the call (e.g.
# ``registry_frames._final_frame_lethal_kinds``).
# ruff: noqa: F401
from .registry_frames import (
    _BUILD_CACHE,
    _DIAG_LEX_FINAL_CACHE,
    _FINAL_LETHAL_CACHE,
    _FINAL_SHORTS_CACHE,
    _REGISTRY_COMBO_CACHE,
    _Budget,
    _budgeted_build,
    _cached_build,
    _cleaner_built_alternative,
    _default_is_lethal_cleaner,
    _diag_lex_final,
    _family,
    _final_frame_detail,
    _final_frame_lethal_kinds,
    _final_frame_overlay,
    _final_frame_shorts,
    _lethal_kinds_cleaner,
    _netlist_preserved,
    _netlist_preserved_or_unknown,
    _pick_raises_shorts,
    _ship_shorts_cleaner,
)
from .registry_levers import (
    LEVERS,
    WIRE_GUARD_ALL,
    WIRE_PREFER,
    WIRE_PREFER_MIN_GAIN,
    GuardPolicy,
    Improvement,
    Lever,
    _avoid_wire_trigger,
    _bus_trigger,
    _caption_trigger,
    _comb_trigger,
    _compensation_network_improves,
    _compensation_network_trigger,
    _connector_ic_improves,
    _connector_ic_trigger,
    _Ctx,
    _current_mirror_trigger,
    _fb_divider_improves,
    _fb_divider_trigger,
    _fb_trigger,
    _glyph_only_count,
    _hop_trigger,
    _lane_improves,
    _lane_trigger,
    _merge,
    _metrics,
    _mirror_trigger,
    _multi_channel_repeat_improves,
    _multi_channel_repeat_trigger,
    _orient_trigger,
    _port_trigger,
    _pullup_improves,
    _pullup_trigger,
)
from .registry_rescue import (
    _LEGIBILITY_RESCUE_LADDER,
    _RESCUE_COMBO_CACHE,
    _RESCUE_GUARD_POLICY,
    _final_frame_legibility,
    _rung_manufactures_lethal,
    _shipped_tuple,
    _try_rescue_rung,
    rescue_levers,
)
from .registry_select import (
    _fold,
    select_lever_combo_registry,
)
from .scoring import (
    _orient_override_metrics,
    _serialized_caption_overlaps,
    selection_lens_kwargs,
)
from .selection import (
    _AUTO_LEVER_CANDIDATES,
    _build_candidate,
    _override_holds,
    _pick_best_lever_run,
    _spec_key,
    candidate_cost_units,
)
