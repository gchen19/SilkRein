"""Derive ``layout_considerations`` from what a recipe **already declares** (SR-1014).

21 of 29 library recipes carried zero ``layout_considerations``, which makes the
rule-primary placement path (SR-1010) inert on most of the corpus: a scorer that
enumerates rules scores nothing when there are no rules. Reading 21 datasheets is
the *transcription* half of that lane; this module is the other half — the
observation that most of a switcher's layout rules are **already implied by the
recipe's own metadata**, and can be lifted mechanically.

That is the MAGICAL/ALIGN precedent for analog layout automation: extract layout
constraints by analysing the netlist + part roles rather than copying a reference
layout. Every mapping below reads a field the recipe already carries:

============  =========================================================
type          derived from
============  =========================================================
``loop_min``  ``hot_loop`` — the last two roles are (power node, return)
``decouple``  each ``companions`` entry with role ``decouple``/``boot``
              and a ``max_dist_mm`` (that distance IS the budget); plus
              ``output`` when the recipe declares no switching node
``isolation`` each ``keepout`` aggressor→victim pair (the constraint the
              compiler already stamps, lifted to a score)
``node_min``  the switching-node role (the keepout aggressor, else a
              ``wide_nets`` role named SW/LX/PH/SWH…)
``path_short``the ``wide_nets`` power-path roles, minus the switching
              node (which ``node_min`` governs) and minus grounds
``plane``     each ground-role entry in ``pours``
``thermal``   ``_thermal_via_field`` — the ``EP`` pad's via field
============  =========================================================

**Derived is not transcribed.** Every rule this module emits carries
``derived="<source-field>"`` and an empty ``cite``. The distinction is
load-bearing in two places:

* provenance — a transcribed rule quotes a numbered datasheet §; a derived rule
  claims only "the recipe already says this". The over-reach this repo already
  recorded (``tps61235`` given an SW-inner rule because a *figure* showed inner
  SW pours, while SLVSCK4A p27's text mandates no such thing) is exactly what an
  untagged derivation would re-introduce at scale.
* placement identity — ``compiler`` treats ``layout_considerations`` as evidence
  of a validated hand-layout reference (it suppresses the no-gold ``tuck_bare``
  path). A *derived* rule is no such evidence: it is the recipe restating itself,
  so it must not flip that switch. See ``transcribed_considerations``.

The deriver deliberately **under-claims** where the hand transcriptions disagree
with each other. ``decouple`` is the clearest case: the eight hand-transcribed
recipes variously do and don't raise a rule for ``bulk``/``output`` companions,
because they follow what each datasheet's text enumerated. Deriving only
``decouple``/``boot`` reproduces the rules every hand recipe agreed on and skips
the ones only some datasheets called out.
"""
from __future__ import annotations

from typing import Any

# Ground-ish net roles — the return leg of a loop, the net a plane pours.
_GROUND_ROLES = frozenset({
    "GND", "PGND", "AGND", "DGND", "SGND", "GNDA", "GNDD", "VSS", "GND_EARTH",
})

# Companion roles whose proximity budget is a decoupling rule on every hand
# transcription that has one. ``bulk``/``output`` are deliberately excluded — the
# hand recipes disagree on those (see the module docstring).
_DECOUPLE_ROLES = ("decouple", "boot")

# Switching-node role name prefixes (the high-dv/dt node whose copper area
# ``node_min`` bounds): SW, SW1.., LX.., PH.., SWH/SWL, DRVH/DRVL are the driver
# outputs of an external-FET stage.
_SWITCH_PREFIXES = ("SW", "LX", "PH")

# Derived-isolation budget (mm). The ``keepout`` schema carries no clearance —
# it is a boolean "route victims away from aggressor" constraint — so a derived
# rule needs a stated budget or the grader silently applies its own 2.0 mm
# default. 1.5 mm is the midpoint of the hand-transcribed range (1.0 mm on the
# small integrated parts, 2.0 mm on lmr33630) and is flagged as derived, so a
# later transcription overrides it with the datasheet's number.
DERIVED_ISOLATION_CLEARANCE_MM = 1.5


def _is_ground(role: str | None) -> bool:
    return bool(role) and role.upper() in _GROUND_ROLES


def _is_switch_node(role: str | None) -> bool:
    """A high-dv/dt switching node by role NAME. Deliberately name-based: the
    recipe's role vocabulary is the only switch-node signal a recipe carries."""
    if not role:
        return False
    r = role.upper()
    if r.startswith(("SWH", "SWL", "DRVH", "DRVL")):
        return True
    # ``SW``/``LX``/``PH`` bare or channel-numbered (SW1, LX3) — never a longer
    # word that merely starts with those letters (``SWITCH``, ``PHASE_OK``).
    return any(r == pre or (r.startswith(pre) and r[len(pre):].isdigit())
               for pre in _SWITCH_PREFIXES)


def _declares_switch_node(recipe_dict: dict[str, Any]) -> bool:
    """Does this recipe name a high-dv/dt switching node anywhere — a ``keepout``
    aggressor, a ``wide_nets`` role, or a companion net role? Distinguishes a
    switcher from a linear regulator / charge pump / load switch."""
    ko = recipe_dict.get("keepout")
    ko_list = ko if isinstance(ko, list) else ([ko] if ko else [])
    roles = [e.get("aggressor") for e in ko_list]
    roles += [w.get("net_role") for w in (recipe_dict.get("wide_nets") or [])]
    roles += [c.get("net_role") for c in (recipe_dict.get("companions") or [])]
    return any(_is_switch_node(r) for r in roles)


def transcribed_considerations(recipe_dict: dict[str, Any]) -> list[dict]:
    """The recipe's **transcribed** (datasheet-cited) considerations — the subset
    that is evidence of a validated layout reference. A rule tagged ``derived``
    is the recipe restating its own metadata and is excluded."""
    return [c for c in (recipe_dict.get("layout_considerations") or [])
            if not c.get("derived")]


def _derive_decouple(recipe_dict: dict[str, Any], hot: list[str]):
    """``(loop_roles, decouple rules)`` — a companion's proximity budget IS the rule.

    A recipe with NO switching node is a linear regulator / charge pump, and
    there its OUTPUT cap proximity is a stability rule the datasheets do state
    (ams1117 VOUT, lm2662 OUT). On a switcher the output cap is bulk storage
    governed by ``path_short``, and no hand transcription raises a decouple rule
    for it — so ``output`` is derived only in the no-switch-node case.

    ``loop_roles`` (also returned, because ``path_short`` needs it) is non-empty
    only for a FLYING-cap loop (charge pump: the hot loop's return leg is not a
    ground role, e.g. lm2662's CAP+↔CAP-). Such a loop has no separate decoupling
    leg — its nets are wholly governed by ``loop_min`` — so a second proximity
    rule on them would double-count the same physics. A normal power→ground
    commutation loop does NOT suppress its input-cap rule (that rule is the
    loop's own power leg — lmr33630 §10.1 pt1).
    """
    has_switch = _declares_switch_node(recipe_dict)
    dec_roles = _DECOUPLE_ROLES if has_switch else (*_DECOUPLE_ROLES, "output")
    flying = bool(hot) and not _is_ground(hot[-1])
    loop_roles = set(hot) if flying else set()
    rules: list[dict] = []
    seen_dec: set[tuple[str, str]] = set()
    for comp in (recipe_dict.get("companions") or []):
        role = comp.get("role")
        net_role = comp.get("net_role")
        dist = comp.get("max_dist_mm")
        if role not in dec_roles or not net_role or dist is None:
            continue
        if str(net_role) in loop_roles:
            continue
        key = (str(net_role), str(role))
        if key in seen_dec:
            continue          # same pair at several ``order``s → one rule
        seen_dec.add(key)
        rules.append({"type": "decouple", "net_role": str(net_role),
                      "role": str(role), "max_dist_mm": float(dist),
                      "derived": "companions"})
    return loop_roles, rules


def derive_layout_considerations(recipe_dict: dict[str, Any]) -> list[dict]:
    """Derive the considerations implied by ``recipe_dict``'s own fields.

    Returns rule dicts (JSON-shaped, ready to write into the recipe file), each
    tagged ``derived=<source field>`` with an empty ``cite``. Ordering is stable
    and follows the taxonomy's weight order — loop, decouple, isolation,
    node_min, path_short, plane, thermal — so re-running the deriver on an
    unchanged recipe is a no-op diff. ``rule`` numbers are NOT emitted: a rule
    number is a datasheet's numbering, and a derived rule has no datasheet."""
    out: list[dict] = []

    # --- loop_min: the hot loop's (power node, return) pair ------------------
    hot = [str(r) for r in (recipe_dict.get("hot_loop") or [])]
    if len(hot) >= 2:
        # The last two roles are the loop's power node and its return: a recipe
        # may list the whole chain (bq25622 ships VBUS→PMID→PGND) but the
        # commutation loop that carries di/dt is the final pair.
        out.append({"type": "loop_min", "nets": hot[-2:], "derived": "hot_loop"})

    # --- decouple: a companion's proximity budget IS the rule ----------------
    loop_roles, dec = _derive_decouple(recipe_dict, hot)
    out.extend(dec)

    # --- isolation: each keepout pair, lifted from constraint to score -------
    ko = recipe_dict.get("keepout")
    ko_list = ko if isinstance(ko, list) else ([ko] if ko else [])
    switch_nodes: list[str] = []
    seen_iso: set[tuple[str, str]] = set()
    for entry in ko_list:
        aggressor = str(entry.get("aggressor") or "")
        if not aggressor:
            continue
        if _is_switch_node(aggressor) and aggressor not in switch_nodes:
            switch_nodes.append(aggressor)
        for victim in (entry.get("victims") or []):
            key = (str(victim), aggressor)
            if key in seen_iso:
                continue
            seen_iso.add(key)
            out.append({"type": "isolation", "sensitive": str(victim),
                        "noisy": aggressor,
                        "min_clearance_mm": DERIVED_ISOLATION_CLEARANCE_MM,
                        "derived": "keepout"})

    # --- node_min / path_short: the wide power nets --------------------------
    wide_roles = [str(w.get("net_role")) for w in (recipe_dict.get("wide_nets") or [])
                  if w.get("net_role")]
    for role in wide_roles:
        if _is_switch_node(role) and role not in switch_nodes:
            switch_nodes.append(role)
    _aggressors = {str(e.get("aggressor")) for e in ko_list}
    out.extend({"type": "node_min", "net": role,
                "derived": "keepout" if role in _aggressors else "wide_nets"}
               for role in switch_nodes)

    # A flying-cap loop's own nets (CAP+/CAP-) are a commutation loop, not a
    # source→load power path — ``loop_min`` governs them; ``path_short`` would
    # grade their MST against a floor that means nothing here.
    path_roles = [r for r in wide_roles
                  if r not in switch_nodes and not _is_ground(r)
                  and r not in loop_roles]
    # dedupe, preserve declaration order
    path_roles = list(dict.fromkeys(path_roles))
    if path_roles:
        out.append({"type": "path_short", "nets": path_roles,
                    "derived": "wide_nets"})

    # --- plane: each ground pour --------------------------------------------
    seen_plane: set[str] = set()
    for pour in (recipe_dict.get("pours") or []):
        role = pour.get("net_role")
        if not _is_ground(role) or str(role) in seen_plane:
            continue
        seen_plane.add(str(role))
        out.append({"type": "plane", "net": str(role), "derived": "pours"})

    # --- thermal: the declared via field under the exposed pad ---------------
    if recipe_dict.get("_thermal_via_field"):
        out.append({"type": "thermal", "pad": "EP",
                    "derived": "_thermal_via_field"})

    return out


__all__ = ["DERIVED_ISOLATION_CLEARANCE_MM", "derive_layout_considerations",
           "transcribed_considerations"]
