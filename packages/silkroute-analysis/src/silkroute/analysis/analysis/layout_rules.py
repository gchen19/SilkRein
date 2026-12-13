"""Phase 12d — layout rules from net classification.

Consumes a ``NetGraph`` that's already been through :func:`annotate`
(Phase 12a) and emits a reviewable patch to the project's ``net_settings``
block:

* per-class track widths (power rails get thicker tracks; diff pairs get
  controlled-impedance geometry)
* per-class clearances (tighter for diff pairs, looser for high-voltage/
  high-current power rails)
* literal-name ``netclass_patterns`` entries so each annotated net lands in
  the right class without glob surprises

The output is a ``LayoutRulesPatch`` — a data object the agent can inspect,
modify, and then hand to :func:`apply_layout_rules_to_pro`, which merges it
into an existing ``.kicad_pro`` file. Nothing mutates without the caller's
explicit apply step; a round-trip through JSON is always possible.

**Switcher keep-outs (12d V1)**

:func:`derive_switcher_keepouts` adds a *structural* heuristic on top of the
net-class ladder: it finds switching regulators (a regulator IC with a
high-dV/dt ``SW``/``LX``/``PH``/``BOOT`` pin whose net also lands on an
inductor) and emits **reviewable guidance** — the noisy switch-node net(s),
the components in the switching loop, a suggested keep-out radius rationale,
and the sensitive nets (feedback / analog / reset / high-Z) that should be
routed away from the loop. The result rides along on the same
:class:`LayoutRulesPatch` (``patch.switcher_keepouts``) so it renders through
:func:`render_rules_report`. This stays *guidance*, not enforcement: KiCad
keep-out **zones** need geometry (x/y placement) that the net-only graph
doesn't carry — see the 12d "no switcher-keep-out zones" non-goal below and
the transverse placement-constraints slice. Picking *which* output rail is the
"noisy" one (vs. a clean post-LC supply) is Phase 12b / LLM territory; this
pass only reports the structural switching loop it can see.

**Deliberate non-goals for this slice**

* No *geometric* switcher-keep-out zones — only net-level guidance + netclass
  hints. Placement-aware keep-out polygons need the transverse
  placement-constraints layer (component x/y), which the 12a net graph lacks.
* No impedance-controlled stackup solving (needs dielectric/copper-thickness
  data — Phase 7's SI bridge territory).
* No class-by-class prioritization rules beyond KiCad's default "longer
  literal patterns win over shorter ones" tie-break.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from silkroute.analysis.analysis.annotate import _normalize_pin_name
from silkroute.analysis.analysis.graph import NetGraph
from silkroute.analysis.analysis.power_tree import identify_regulators

# SR-1682: the implementation moved VERBATIM into sibling modules, cut along this
# file's dependency seams (classes -> switcher -> derive -> dru -> crosstalk ->
# keepout -> length -> impedance -> output). Every name it used to define is
# re-exported so ``layout_rules.X`` keeps resolving for every import site.
# Rebinding a name HERE changes nothing the code calls: each sibling binds what
# it uses at import, so a monkeypatch must target the module whose code makes
# the call (e.g. ``layout_rules_keepout._board_pad_centres_by_net``).
# ruff: noqa: F401
from .layout_rules_classes import (
    _CURRENT_CLASS_CLEARANCE_MM,
    _CURRENT_CLASS_PRIORITY,
    _HIGH_CURRENT_RAIL_NAMES,
    _WIDTH_TIER_MM,
    DIFF_PAIR_CLASS,
    DIFF_PAIR_USB_CLASS,
    GROUND_CLASS,
    HIGH_CURRENT_POWER_CLASS,
    POWER_CLASS,
    NetClassDefinition,
    _current_driven_class,
    _rail_is_high_current,
    _width_tier,
    default_class_template,
)
from .layout_rules_crosstalk import (
    CrosstalkRule,
    _crosstalk_aggressors,
    _crosstalk_victims,
    crosstalk_dru_rules,
    derive_crosstalk_rules,
    render_crosstalk_dru,
)
from .layout_rules_derive import (
    _USB_POLARITY_TOKENS,
    LayoutRulesPatch,
    NetClassAssignment,
    _looks_like_usb,
    derive_layout_rules,
)
from .layout_rules_dru import (
    _dru_quote,
    _uniq_rule_name,
    render_kicad_dru,
)
from .layout_rules_impedance import (
    _DRU_IMPEDANCE_RULE_RE,
    ImpedanceWidthRule,
    check_impedance_widths,
    impedance_rules_from_dru,
    impedance_width_dru_rules,
    impedance_width_rules_from_board,
)
from .layout_rules_keepout import (
    _DRU_BOARD_KEEPOUT_RE,
    _DRU_EXCLUDED_NET_RE,
    _KEEPOUT_DISALLOW,
    SwitcherKeepoutArea,
    _board_pad_centres_by_net,
    _clip_half_plane,
    _dru_unquote,
    _named_keepout_regions,
    board_keepout_allow_nets_from_dru,
    board_keepout_dru_rules,
    board_keepouts_from_project,
    derive_layout_rules_with_keepouts,
    derive_switcher_keepouts,
    keepout_dru_rules,
    switcher_keepout_geometry,
    switcher_keepouts_by_name,
)
from .layout_rules_length import (
    LengthMatchRule,
    derive_length_match_rules,
    length_match_dru_rules,
)
from .layout_rules_output import (
    apply_layout_rules_to_pro,
    render_rules_report,
)
from .layout_rules_switcher import (
    _BOOTSTRAP_PIN_NAMES,
    _FEEDBACK_PIN_NAMES,
    _KEEPOUT_RADIUS_MM,
    _SWITCH_NODE_PIN_NAMES,
    SwitcherKeepout,
    _board_sensitive_nets,
    _inductor_refs_on_net,
)
