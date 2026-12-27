"""Rail derivation (minimum rail set, recorded decisions) and the consumption budget.

Split out of :mod:`power_synthesis` (SR-1667); re-exported there.
"""
from __future__ import annotations

import math
from collections import Counter
from typing import Optional

from silkrein.authoring.authoring.power_synth_spec import (
    RailNeed,
    _format_rail_voltage,
    _parse_source,
    parse_supply_spec,
)
from silkrein.core.legacy_emit import legacy_emit_classify_net, legacy_emit_rail_voltage

# ---------------------------------------------------------------------------
# Rail derivation (session 1): minimum rail set with recorded rationale
# ---------------------------------------------------------------------------



_FAM_ORDER = {"digital": 0, "analog": 1, "reference": 2}
_FAM_SUFFIX = {"digital": "", "analog": "_A", "reference": "_REF"}

_FAM_SEPARATION_REASON = {
    ("analog", "digital"):
        "analog-clean supplies are never merged with noisy digital loads",
    ("reference", "digital"):
        "reference rails carry accuracy semantics and are never shared "
        "with general loads",
    ("reference", "analog"):
        "reference rails carry accuracy semantics and are never shared "
        "with general loads",
}


def _need_family(need: RailNeed) -> str:
    if need.role == "reference":
        return "reference"
    return "analog" if need.analog_clean else "digital"


def _pick_target(lo: float, hi: float, nominals: list[float]) -> float:
    """Choose the rail target inside the window intersection [lo, hi].

    Prefer the most common member nominal that fits; ties break toward the
    window midpoint. Fall back to a 2-decimal voltage inside the window
    (2 decimals keeps the generated rail name's implied voltage exact).
    """
    mid = (lo + hi) / 2.0
    inside = [v for v in nominals if lo - 1e-9 <= v <= hi + 1e-9]
    if inside:
        counts = Counter(inside)
        best = sorted(
            counts, key=lambda v: (-counts[v], abs(v - mid), v))[0]
        rounded = round(best, 2)
        if lo - 1e-9 <= rounded <= hi + 1e-9 and abs(rounded - best) < 5e-3:
            return rounded
        if abs(round(best, 2) - best) < 1e-9:
            return best
    # Walk 10 mV steps across the window for a 2-decimal value.
    start = math.ceil((lo - 1e-9) * 100) / 100.0
    if start <= hi + 1e-9:
        candidate = min(
            (round(start + 0.01 * k, 2)
             for k in range(int((hi - start) / 0.01) + 1)),
            key=lambda v: abs(v - mid),
        )
        if lo - 1e-9 <= candidate <= hi + 1e-9:
            return candidate
    raise ValueError(
        f"no representable rail target inside window [{lo}, {hi}] "
        "(window narrower than 10 mV)")


def _rail_name(target: float, fam: str, used: set[str]) -> str:
    """Extractor-legible unique rail name for a derived rail.

    Positive rails encode their voltage (``+3V3``, ``+3V3_A``, ``+2V5_REF``)
    and are asserted to round-trip through ``legacy_emit_rail_voltage``. Negative
    rails use ``VEE``-style names (power-classified; voltage is enriched by
    the verifier since name inference cannot express negative voltages).
    """
    if target < 0:
        base = "VEE" + ("_A" if fam == "analog" else "")
    else:
        base = f"+{_format_rail_voltage(target)}{_FAM_SUFFIX[fam]}"
    name = base
    suffix = ord("B")
    while name in used:
        name = f"{base}_{chr(suffix)}"
        suffix += 1
    if legacy_emit_classify_net(name) != "power":  # contract with the extractor
        raise AssertionError(f"generated rail name {name!r} not power-classified")
    if target > 0:
        implied = legacy_emit_rail_voltage(name)
        if implied is None or abs(implied - target) > 5e-3:
            raise AssertionError(
                f"generated rail name {name!r} implies {implied} V, "
                f"target {target} V")
    used.add(name)
    return name


def derive_rails(parts: list, source: Optional[dict] = None) -> list[dict]:
    """Cluster device rail needs into the minimum sensible rail set.

    ``parts``: list of ``{"ref", "value"?, "supply_spec"}`` dicts.
    ``source``: optional normalized/raw source dict — when given and
    ``regulated``, compatible noisy-digital rails whose windows cover the
    whole source window are marked ``direct`` and named after the source.

    Merging is minimum interval piercing per domain (sign × noise family):
    sort by window top, greedily group everything whose window contains the
    group's lowest top. Optimal for interval graphs and deterministic.

    Returns rail dicts with ``members`` and per-rail ``rationale`` (the
    merge/don't-merge contract).
    """
    src = _parse_source(source) if source is not None else None
    needs: list[tuple[str, RailNeed]] = []
    seen: set[str] = set()
    for i, p in enumerate(parts):
        if not isinstance(p, dict) or not p.get("ref"):
            raise ValueError(f"parts[{i}] needs a 'ref'")
        ref = str(p["ref"])
        if ref in seen:
            raise ValueError(f"duplicate part ref {ref!r}")
        seen.add(ref)
        spec = parse_supply_spec(p.get("supply_spec"))
        needs.extend((ref, n) for n in spec.rails)

    # --- cluster per domain ---
    domains: dict[tuple[str, str], list[tuple[str, RailNeed]]] = {}
    for ref, need in needs:
        key = ("negative" if need.negative else "positive", _need_family(need))
        domains.setdefault(key, []).append((ref, need))

    rails: list[dict] = []
    for (sign, fam) in sorted(domains, key=lambda k: (
            k[0] != "positive", _FAM_ORDER[k[1]])):
        members = sorted(
            domains[(sign, fam)],
            key=lambda rn: (rn[1].v_max, rn[1].v_min, rn[0], rn[1].name))
        group: list[tuple[str, RailNeed]] = []
        group_hi = 0.0
        groups: list[list[tuple[str, RailNeed]]] = []
        for item in members:
            need = item[1]
            if not group:
                group = [item]
                group_hi = need.v_max
                continue
            if need.v_min <= group_hi + 1e-9:
                group.append(item)  # window contains the group's piercing top
            else:
                groups.append(group)
                group = [item]
                group_hi = need.v_max
        if group:
            groups.append(group)

        for g in groups:
            lo = max(n.v_min for _, n in g)
            hi = min(n.v_max for _, n in g)
            target = _pick_target(lo, hi, [n.v_nom for _, n in g])
            member_dicts = [
                {"ref": ref, "rail": n.name, "v_nom": n.v_nom,
                 "v_min": n.v_min, "v_max": n.v_max,
                 "i_quiescent_a": n.i_quiescent_a,
                 "i_active_a": n.i_active_a, "role": n.role}
                for ref, n in g
            ]
            tags = ", ".join(f"{m['ref']}.{m['rail']}" for m in member_dicts)
            rationale = []
            if len(g) > 1:
                rationale.append(
                    f"merged {tags}: voltage windows intersect at "
                    f"[{lo:.2f}, {hi:.2f}] V → shared target {target} V")
            else:
                rationale.append(
                    f"single consumer {tags}: window [{lo:.2f}, {hi:.2f}] V "
                    f"→ target {target} V")
            if fam == "analog":
                rationale.append(
                    "analog-clean rail: kept separate from noisy digital "
                    "rails; regulator selection will force a linear final "
                    "stage")
            if fam == "reference":
                rationale.append(
                    "reference rail: accuracy semantics — its own domain, "
                    "served by a series voltage reference")
            if sign == "negative":
                rationale.append(
                    "negative (below-ground) rail: requires an inverting "
                    "topology; never merged with positive rails")
            rails.append({
                "name": None,  # assigned below (direct-awareness first)
                "v_target": target,
                "v_window": [round(lo, 6), round(hi, 6)],
                "domain": fam if sign == "positive" else f"negative_{fam}",
                "analog_clean": fam in ("analog", "reference"),
                "negative": sign == "negative",
                "direct": False,
                "members": member_dicts,
                "rationale": rationale,
            })

    # --- direct-connection detection (needs the source) + naming ---
    used_names: set[str] = {"GND"}
    if src is not None:
        used_names.add(src["name"])
    for rail in rails:
        lo, hi = rail["v_window"]
        if (src is not None and src["regulated"]
                and rail["domain"] == "digital"
                and lo <= src["v_min"] and src["v_max"] <= hi):
            rail["direct"] = True
            rail["name"] = src["name"]
            rail["v_target"] = src["v_nom"]
            rail["rationale"].append(
                f"direct connection to source {src['name']}: source is "
                f"regulated and its whole window [{src['v_min']:.2f}, "
                f"{src['v_max']:.2f}] V fits inside the rail window "
                f"[{lo:.2f}, {hi:.2f}] V; no regulator needed")
        else:
            if (src is not None and src["regulated"]
                    and rail["domain"] == "digital"
                    and lo <= src["v_nom"] <= hi):
                rail["rationale"].append(
                    f"direct connection rejected: source window "
                    f"[{src['v_min']:.2f}, {src['v_max']:.2f}] V is not "
                    f"contained in the rail window [{lo:.2f}, {hi:.2f}] V")
            fam = rail["domain"].replace("negative_", "")
            rail["name"] = _rail_name(rail["v_target"], fam, used_names)

    # --- cross-rail don't-merge rationale (the explainability contract) ---
    for i, a in enumerate(rails):
        for b in rails[i + 1:]:
            a_lo, a_hi = a["v_window"]
            b_lo, b_hi = b["v_window"]
            overlap = max(a_lo, b_lo) <= min(a_hi, b_hi)
            if a["negative"] != b["negative"]:
                continue  # opposite signs: nothing to explain
            if a["domain"] == b["domain"]:
                a["rationale"].append(
                    f"not merged with {b['name']}: voltage windows disjoint "
                    f"([{a_lo:.2f}, {a_hi:.2f}] vs [{b_lo:.2f}, {b_hi:.2f}] V)")
            elif overlap:
                fam_a = a["domain"].replace("negative_", "")
                fam_b = b["domain"].replace("negative_", "")
                reason = (_FAM_SEPARATION_REASON.get((fam_a, fam_b))
                          or _FAM_SEPARATION_REASON.get((fam_b, fam_a))
                          or "different noise domains")
                a["rationale"].append(
                    f"not merged with {b['name']} despite overlapping "
                    f"windows: {reason}")
                b["rationale"].append(
                    f"not merged with {a['name']} despite overlapping "
                    f"windows: {reason}")
    return rails


# ---------------------------------------------------------------------------
# Consumption budget (session 2)
# ---------------------------------------------------------------------------

def _budget_rail(rail: dict, headroom: float) -> dict:
    i_q = sum(m["i_quiescent_a"] for m in rail["members"])
    i_a = sum(m["i_active_a"] for m in rail["members"])
    i_load = i_q + i_a
    i_budget = i_load * (1.0 + headroom)
    v = abs(rail["v_target"])
    return {
        "i_quiescent_a": round(i_q, 6),
        "i_active_a": round(i_a, 6),
        "i_load_a": round(i_load, 6),
        "headroom_fraction": headroom,
        "i_budget_a": round(i_budget, 6),
        "p_load_w": round(v * i_load, 6),
        "p_budget_w": round(v * i_budget, 6),
    }
