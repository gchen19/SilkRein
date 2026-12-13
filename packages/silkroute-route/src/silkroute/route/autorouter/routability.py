"""Routability diagnostics via KiCadRoutingTools (KRT) — READ-ONLY probe.

KRT (github.com/drandyhaas/KiCadRoutingTools, MIT) is a fast Rust-accelerated
A* router that operates directly on ``.kicad_pcb``. *This module* uses it only
as a read-only probe — but KRT is also a **production routing arm**: since
SR-1451/SR-1456 :mod:`.engines` routes the same board through Freerouting and KRT
0.22 (``krt``, ``krt_then_fr``, ``krt_guarded``) and keeps the better board by
KiCad's DRC (``design/router_bench/2026-09-06.md``). The older framing — "not a
production router", from the June 2026 bench on KRT 0.15.11
(``design/autorouter_bench_krt_2026-06-12.md``) — no longer holds at the pin.
What KRT does *better than anything else we have* is **explain why a
net can't route**: its blocking analysis names the obstacle pads/nets and
classifies each failure as placement-bound ("boxed in by static obstacles —
no rippable blockers") vs congestion ("previously-routed nets blocking"), and
it does so in 1-2 s — fast enough to score a placement iteration loop, where a
15-30 s Freerouting round-trip cannot.

So this module exposes KRT purely as a *diagnostic backend*:
``diagnose_routability`` runs ``route.py`` against a temp output (the input
board is never modified, the routed output is discarded) and returns the
structured failure set — which nets/pads couldn't route, what blocks each, and
whether the blocker is placement (the actionable signal for the placer) or
congestion (a routing-order signal). This directly serves the
datasheet-equivalence mainline, where loose placement — not the router — is the
named root cause of the residual unconnected pads.

External-tool discovery mirrors the Freerouting backend: set
``KICAD_ROUTING_TOOLS_DIR`` (the KRT checkout) and optionally
``KICAD_ROUTING_TOOLS_PYTHON`` (an interpreter with numpy/scipy/shapely +
the built ``rust_router/grid_router.so``). Unset, they default to the pinned
``references/KiCadRoutingTools`` submodule and its own ``.venv`` — refused, not
substituted, when that pin is unprovisioned (SR-1567) — and only a tree with no
submodule at all falls back to ``~/.local/opt/KiCadRoutingTools``.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .base import AutorouterResult, BackendCapabilities
from .krt_deps import _KRT_DEPS_CACHE, _krt_deps_problem
from .routability_backend import (
    KiCadRoutingToolsBackend,
)
from .routability_board_rules import (
    _DIFF_PAIR_GAP_MARGIN_MM,
    _KICAD_DEFAULT_DIFF_PAIR_GAP,
    _KICAD_DEFAULT_HOLE_CLEARANCE_MM,
    _KICAD_DEFAULT_VIA_MM,
    _board_diff_pair_rules,
    _board_net_names,
    _board_netclass_rules,
    _default_netclass,
    _has_zones,
    _refill_zones,
    _restore_project_rules,
    _snapshot_project_rules,
    _stage_project_file,
    board_hole_rules,
    hole_clearance_guard,
    hole_clearance_risk,
)
from .routability_diagnose import (
    diagnose_routability,
)

# SR-1686: the implementation moved VERBATIM into sibling modules, cut along this
# file's dependency seams (krt_install -> summary -> board_rules -> backend ->
# diagnose). Every name it used to define is re-exported so ``routability.X``
# keeps resolving for every import site. Rebinding a name HERE changes nothing
# the code calls: each sibling binds what it uses at import, so a monkeypatch
# must target the module whose code makes the call (e.g.
# ``routability_board_rules._refill_zones``).
# ruff: noqa: F401
from .routability_krt_install import (
    _DEFAULT_KRT_DIR,
    _SCRIPT_ALIASES,
    _SCRIPT_DIRS,
    _find_krt_dir,
    _find_krt_python,
    _has_rust_core,
    _inrepo_krt,
    _krt_pin_shas,
    _krt_version,
    _resolve_script,
    _version_tuple,
    krt_pin_status,
    krt_pin_warning,
)
from .routability_summary import (
    _BLOCKER_TOKEN_RE,
    _BLOCKING_RE,
    _HINT_RE,
    _NET_HEADER_RE,
    _RECONCILE_MARKER_RE,
    _RECONCILE_NOTE_RE,
    _ROUTE_NET_KEYS,
    FailedNet,
    _apply_reconcile_subset,
    _classify_block,
    _decode,
    _is_reconcile_subset,
    _merge_failures,
    _merge_rescue,
    _parse_json_summary,
    _prune_int,
    _reconciled_summary,
    _split_net_blocks,
    _sub_rule_rescued,
    _summary_net_names,
)
