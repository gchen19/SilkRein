"""Density-driven back-side relocation policy.

Decide ALGORITHMICALLY which parts may move to the board's BACK side to free
top-side routing channels — by CRITICALITY / priority, not by hand
(design/auto_backside_density_scope_2026-06-23.md). The motivating bug: on
max38641 the inductor's VOUT pad has to cross the whole board to reach the output
cluster, and top-side congestion from the non-critical config resistors blocks
that critical net (1 unrouted). Moving the non-critical parts to the back frees
the lane and the route completes.

Two coupled rules:

1. **Eligibility by criticality.** Critical parts — the inductor, hot-loop decaps,
   output caps, and AC-sensitive feedback/sense passives — stay top-side beside the
   IC where their loops must be short and single-layer. Non-critical parts —
   config / strap / pull-up resistors and bulk reservoirs — are eligible to move,
   lowest-criticality first (:func:`select_backside_relocations`).
2. **Via-preservation when relocated.** A relocated part's net crosses layers; size
   the transition via cluster so the net's resistance/ampacity is preserved — N
   parallel vias for a current-bearing net, 1 for a signal/strap
   (:func:`preservation_via_count`).

Pure functions over the bound recipe(s) + circuit — no placer/router dependency,
so they unit-test in isolation. The placer consumes
:func:`select_backside_relocations` to extend its ``backside_refs``; default OFF
(byte-identical) until a build opts in.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from ..recipes.schema import GROUND_ROLE_ALIASES

# Recipe companion roles that MUST stay top-side: their loop is the whole point of
# a short, single-layer path beside the IC.
_HOTLOOP_ROLES = frozenset({"inductor", "decouple", "output", "boot"})
# Recipe companion roles that MAY relocate (no short-loop requirement).
_ELIGIBLE_ROLES = frozenset({"pullup", "resistor", "bulk"})

# Net-name tokens marking an AC-sensitive / high-impedance node (feedback divider,
# compensation, current-sense, soft-start, reference): a layer hop + via stub adds
# pickup, so even a *resistor* on one of these stays top-side. Matched as an
# upper-cased substring of the net's role tail. NOTE: a DC config/select strap
# (RSEL, a voltage-program resistor to GND) is NOT sensitive — moving it to the
# back actually *increases* its isolation from the switch node.
_SENSITIVE_TOKENS = ("FB", "FEEDBACK", "COMP", "VSENSE", "SENSE", "SET", "REF",
                     "SOFTSTART")

# Criticality score: higher = more critical = keep top-side. Used to ORDER the
# eligible parts (move the least critical first) and to report *why*.
_CRIT_IC = 100.0
_CRIT_UNKNOWN = 90.0
_CRIT = {"inductor": 60.0, "decouple": 50.0, "output": 50.0, "boot": 45.0,
         "sensitive": 40.0, "cap": 30.0, "bulk": 20.0,
         "resistor": 10.0, "pullup": 10.0}

# Ref-prefix → coarse kind, for parts the recipe does NOT cover as a companion
# (e.g. an EN pull-up the recipe never declared). The netlist still names them.
_PREFIX_KIND = {"R": "resistor", "C": "cap", "L": "inductor", "U": "ic",
                "Q": "transistor", "D": "diode", "J": "connector", "Y": "crystal"}


@dataclass(frozen=True)
class BacksideClass:
    """One part's back-side verdict: whether it MAY relocate, its criticality
    (higher = keep top; the relocation order key), and the human reason."""
    ref: str
    eligible: bool
    criticality: float
    reason: str


def _prefix_kind(ref: str) -> str:
    pre = "".join(ch for ch in ref if ch.isalpha())[:1].upper()
    return _PREFIX_KIND.get(pre, "unknown")


def _is_sensitive(net_name: str) -> bool:
    tail = net_name.rsplit("/", 1)[-1].upper()
    return any(tok in tail for tok in _SENSITIVE_TOKENS)


def _nonground_nets(circuit, ref: str) -> list[str]:
    """Net names the part connects to, excluding ground (a global return that is
    available on both layers, so it never blocks back-side eligibility)."""
    out = []
    for n in getattr(circuit, "nets", []):
        if n.name.rsplit("/", 1)[-1].upper() in GROUND_ROLE_ALIASES:
            continue
        if any(str(r) == ref for (r, _pd) in n.nodes):
            out.append(n.name)
    return out


def _roles_for_ref(bound_list, ref: str) -> set[str]:
    roles: set[str] = set()
    for b in bound_list or []:
        for bc in getattr(b, "companions", []):
            if bc.ref == ref and bc.role:
                roles.add(bc.role)
    return roles


def classify_backside(bound_list, circuit) -> dict[str, BacksideClass]:
    """Verdict per circuit part. A part is BACK-ELIGIBLE iff none of its
    (non-ground) nets is AC-sensitive AND it is not a hot-loop member:

    * ❌ IC anchor, inductor, hot-loop decap / output cap, boot cap, any part on an
      AC-sensitive net (FB/SET/SENSE/COMP/REF/soft-start), and — conservatively —
      caps on a non-bulk role and parts of unknown kind.
    * ✅ config / strap / pull-up resistors (high-Z, no short-loop need) and bulk
      reservoir caps.

    Role comes from the recipe companion binding when present; for parts the recipe
    never declared (a stray EN pull-up), it is inferred from the ref prefix.
    """
    ic_refs = {b.ic_ref for b in (bound_list or [])}
    out: dict[str, BacksideClass] = {}
    for part in getattr(circuit, "parts", []):
        ref = part.ref
        kind = _prefix_kind(ref)
        roles = _roles_for_ref(bound_list, ref)
        nets = _nonground_nets(circuit, ref)
        sensitive = any(_is_sensitive(n) for n in nets)

        if ref in ic_refs or kind == "ic":
            out[ref] = BacksideClass(ref, False, _CRIT_IC, "IC anchor")
            continue
        if "inductor" in roles or kind == "inductor":
            out[ref] = BacksideClass(ref, False, _CRIT["inductor"],
                                     "inductor (SW node — short loop)")
            continue
        hot = roles & {"decouple", "output", "boot"}
        if hot:
            r = max(hot, key=lambda x: _CRIT[x])
            out[ref] = BacksideClass(ref, False, _CRIT[r],
                                     f"{r} (hot-loop member — short loop)")
            continue
        if sensitive:
            out[ref] = BacksideClass(ref, False, _CRIT["sensitive"],
                                     "AC-sensitive net (FB/SET/SENSE) — pickup risk")
            continue
        if "bulk" in roles:
            out[ref] = BacksideClass(ref, True, _CRIT["bulk"],
                                     "bulk reservoir (far from hot loop)")
            continue
        if (roles & {"resistor", "pullup"}) or kind == "resistor":
            out[ref] = BacksideClass(ref, True, _CRIT["resistor"],
                                     "config/strap/pull resistor (high-Z, no short loop)")
            continue
        if kind == "cap":
            out[ref] = BacksideClass(ref, False, _CRIT["cap"],
                                     "cap on non-bulk role — keep top (conservative)")
            continue
        out[ref] = BacksideClass(ref, False, _CRIT_UNKNOWN,
                                 "unknown part kind — keep top (conservative)")
    return out


def select_backside_relocations(bound_list, circuit, *,
                                max_parts: Optional[int] = None) -> list[str]:
    """The eligible parts to relocate to the back, ORDERED by ascending
    criticality (least critical first) then ref (deterministic). ``max_parts``
    caps how many are returned — for a congestion-budgeted relocation, take only
    as many of the least-critical parts as needed."""
    cls = classify_backside(bound_list, circuit)
    elig = [c for c in cls.values() if c.eligible]
    elig.sort(key=lambda c: (c.criticality, c.ref))
    refs = [c.ref for c in elig]
    return refs if max_parts is None else refs[:max_parts]


def preservation_via_count(current_a: Optional[float], *,
                           via_ampacity_a: float = 1.0) -> int:
    """N parallel vias to carry a relocated net across the layer hop while
    preserving its budget (the user's "multiple via holes to reduce resistance so
    trace thickness/length is preserved").

    * signal / strap / pull-up (no ``current_a``) → **1** — resistance is
      irrelevant; the router's single via is electrically fine.
    * current-bearing → **ceil(current_a / via_ampacity_a)**, floored at **2** so a
      relocated power rail never crosses on a single via. ``via_ampacity_a`` is the
      conservative per-via current a standard 0.3 mm-drill via carries (~1 A);
      lower it for finer vias. Monotonic non-decreasing in ``current_a``.
    """
    if not current_a or current_a <= 0:
        return 1
    return max(2, math.ceil(current_a / max(via_ampacity_a, 1e-9)))


__all__ = ["BacksideClass", "classify_backside", "select_backside_relocations",
           "preservation_via_count"]
