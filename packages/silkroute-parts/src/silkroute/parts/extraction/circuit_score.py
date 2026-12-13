"""Phase 11 scoring — extracted circuit vs hand-labeled ground truth.

The footprint scorer (Phase 10b) compares pad geometry to a 0.05 mm
tolerance — a clean scalar. A circuit has no single scalar; it's a
**labeled-graph comparison**. This module scores a :class:`CircuitExtraction`
(via ``to_spec_dict()``) against a ``ground_truth.json`` along three axes:

1. **Connectivity F1** (headline) — treat each net as a clique over its
   (ref, pin) nodes; the set of co-net pin-PAIRS is the circuit's edge set.
   Compare extracted vs ground-truth edge sets. Robust to net renaming,
   net splitting, and net merging — what matters is "are these two pins
   tied together?", not what the net is called.

2. **Per-net Jaccard** — bipartite-match each ground-truth net to its best
   extracted net by Jaccard of node sets. More intuitive per-net view;
   surfaces name drift (VIN vs VBAT) and missed/extra nets.

3. **Part-type F1** + **value accuracy** — does the parts list have the
   right multiset of component classes, and do the non-design-dependent
   recommended values match (normalized: 10uF == 10 µF == 10000nF)?

Names are compared case-insensitively. Refs are taken at face value
(the extractor is prompted to use the figure's designators, as the ground
truth does); ref drift shows up as connectivity misses, which is the
honest signal.

Stdlib only — no scipy. Bipartite matching is greedy (good enough; the
node sets are tiny).
"""
from __future__ import annotations

import re
from collections import Counter
from itertools import combinations
from typing import Optional

PASSIVE_CLASSES = {
    "capacitor", "resistor", "inductor", "diode", "led",
    "thermistor", "ferrite", "crystal", "fuse",
}


# --- normalization ---------------------------------------------------------


def _norm_node(ref: str, pin: str) -> tuple[str, str]:
    return (str(ref).strip().upper(), str(pin).strip().upper())


def _part_class(type_str: str) -> str:
    """Classify a part 'type' into a comparison class.

    Passive/discrete classes pass through; anything else (a part number)
    collapses to 'ic' so the count comparison is convention-independent.
    """
    t = (type_str or "").strip().lower()
    return t if t in PASSIVE_CLASSES else "ic"


def _nets_from_spec(spec: dict) -> list[tuple[str, frozenset]]:
    """Return [(net_name, frozenset of normalized (ref,pin) nodes)]."""
    out: list[tuple[str, frozenset]] = []
    for net in spec.get("nets", []):
        nodes = frozenset(_norm_node(*node) for node in net.get("nodes", []))
        if nodes:
            out.append((net.get("name", ""), nodes))
    return out


def _edge_set(nets: list[tuple[str, frozenset]]) -> set[frozenset]:
    """Every unordered co-net pin pair across all nets — the circuit's edges."""
    edges: set[frozenset] = set()
    for _name, nodes in nets:
        for a, b in combinations(sorted(nodes), 2):
            edges.add(frozenset((a, b)))
    return edges


# --- value normalization ---------------------------------------------------


_VALUE_RE = re.compile(r"^\s*([0-9]*\.?[0-9]+)\s*([a-zA-Zµμ]*)\s*$")

# SI prefixes -> multiplier. 'u'/'µ' micro, etc. Bare units handled too.
_PREFIX = {
    "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6,
    "m": 1e-3, "": 1.0, "k": 1e3, "K": 1e3, "meg": 1e6, "M": 1e6, "g": 1e9,
}
# Trailing unit letters to strip (the quantity kind). 'r'/'ohm' for resistors.
_UNIT_KIND = {"f": "C", "h": "L", "r": "R", "ohm": "R", "ohms": "R", "": "R"}


def normalize_value(s: Optional[str]) -> Optional[tuple[str, float]]:
    """Parse a component value into (kind, base_quantity), or None.

    '10uF' -> ('C', 1e-5); '2.2uH' -> ('L', 2.2e-6); '49.9k' -> ('R', 49900);
    '0.1uF' -> ('C', 1e-7); '4.7' -> ('R', 4.7). Returns None for
    unparseable / descriptive strings ('Schottky', 'LED', 'per_vset_table').
    """
    if not s or not isinstance(s, str):
        return None
    raw = s.strip().replace("Ω", "ohm").replace("Ω", "ohm")
    m = _VALUE_RE.match(raw)
    if not m:
        return None
    num = float(m.group(1))
    suffix = m.group(2)

    # Split suffix into <prefix><unit>. Try the longest matching unit tail.
    suffix_l = suffix.lower()
    kind = None
    prefix = suffix  # default: whole thing is a prefix (e.g. "k")
    for unit in ("ohm", "f", "h", "r"):
        if suffix_l.endswith(unit) and (unit != "r" or suffix_l == "r"):
            prefix = suffix[: len(suffix) - len(unit)]
            kind = _UNIT_KIND[unit]
            break
    if kind is None:
        # No explicit unit letter -> bare number + optional prefix => resistor.
        kind = "R"
        prefix = suffix

    mult = _PREFIX.get(prefix, _PREFIX.get(prefix.lower()))
    if mult is None:
        return None
    return (kind, num * mult)


def values_match(a: Optional[str], b: Optional[str], *, rel_tol: float = 0.05) -> bool:
    """True when two value strings parse to the same kind + quantity (±5%)."""
    na, nb = normalize_value(a), normalize_value(b)
    if na is None or nb is None:
        # Fall back to case-insensitive string equality for descriptive values.
        return bool(a) and bool(b) and a.strip().lower() == b.strip().lower()
    if na[0] != nb[0]:
        return False
    if na[1] == 0 or nb[1] == 0:
        return na[1] == nb[1]
    return abs(na[1] - nb[1]) / max(abs(na[1]), abs(nb[1])) <= rel_tol


# --- matching ---------------------------------------------------------------


def _jaccard(a: frozenset, b: frozenset) -> float:
    if not a and not b:
        return 1.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def _greedy_match(
    gt_nets: list[tuple[str, frozenset]],
    ex_nets: list[tuple[str, frozenset]],
) -> tuple[list[dict], list[str]]:
    """Greedily pair GT nets to EX nets by descending Jaccard.

    Returns (matches, unmatched_gt_names). Each match dict carries the GT
    name, the EX name it paired with (or None), and the Jaccard.
    """
    pairs = []
    for gi, (gname, gnodes) in enumerate(gt_nets):
        for ei, (ename, enodes) in enumerate(ex_nets):
            j = _jaccard(gnodes, enodes)
            if j > 0:
                pairs.append((j, gi, ei))
    pairs.sort(reverse=True, key=lambda p: p[0])

    used_gt: set[int] = set()
    used_ex: set[int] = set()
    matches: list[dict] = []
    for j, gi, ei in pairs:
        if gi in used_gt or ei in used_ex:
            continue
        used_gt.add(gi)
        used_ex.add(ei)
        matches.append({
            "gt_net": gt_nets[gi][0], "ex_net": ex_nets[ei][0],
            "jaccard": round(j, 3),
        })
    unmatched = [gt_nets[gi][0] for gi in range(len(gt_nets)) if gi not in used_gt]
    return matches, unmatched


def _prf(tp: int, fp: int, fn: int) -> dict:
    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return {"precision": round(precision, 3), "recall": round(recall, 3), "f1": round(f1, 3)}


# --- refdes-agnostic connectivity ------------------------------------------
#
# The plain connectivity F1 above keys every node on its reference designator,
# so when the extractor names a cap "CIN" where the ground truth calls it "C1",
# every edge through that part counts as both a miss and a false add — even when
# the topology is identical. That drift dominated the first live bench: parts
# like LMR33630 and TPS62840 scored ~0 connectivity despite correct wiring,
# purely because the extractor labels passives by function (CIN/COUT/CBOOT)
# and the ground truth labels them sequentially (C1/C2/C3).
#
# The pipeline doesn't care what a passive is called — build_project just needs
# a consistent netlist — so the honest topology measure ignores passive refdes.
# IC pins ARE named consistently (VIN, SW, FB) and anchor the comparison; each
# passive is identified by the structural SIGNATURE of which IC-anchored nets it
# bridges, then greedily matched GT<->EX within its class. The matched EX refdes
# are relabeled to their GT partner and the ordinary edge F1 is recomputed.


def _ic_refs(spec: dict) -> set:
    """Refs whose part type is not a passive/discrete class (i.e. the ICs)."""
    refs = set()
    for p in spec.get("parts", []):
        if _part_class(p.get("type", "")) == "ic":
            refs.add(str(p.get("ref", "")).strip().upper())
    return refs


_POLARIZED = {"diode", "led"}


def _passive_class_by_ref(spec: dict) -> dict:
    out = {}
    for p in spec.get("parts", []):
        out[str(p.get("ref", "")).strip().upper()] = _part_class(p.get("type", ""))
    return out


def _net_ic_label(nodes: frozenset, ic_refs: set) -> frozenset:
    """Canonical net label = the set of IC (ref.pin) endpoints on the net.

    Empty for pure passive-passive nodes (rare); those collapse together, an
    accepted degradation since IC-anchored nets cover the real cases.
    """
    return frozenset(f"{r}.{p}" for (r, p) in nodes if r in ic_refs)


def _passive_signatures(spec: dict, ic_refs: set) -> dict:
    """For each passive ref, the structural signature of how it connects.

    Symmetric parts (R/C/L): a frozenset of the IC-net labels its pins touch
    (pin 1 vs 2 is arbitrary, so ignore which pin). Polarized parts (D/LED):
    keep (pin, label) so anode/cathode orientation still matters.
    """
    pclass = _passive_class_by_ref(spec)
    # ref -> list of (pin, net_ic_label) over the nets it appears on
    touches: dict = {}
    for _name, nodes in _nets_from_spec(spec):
        label = _net_ic_label(nodes, ic_refs)
        for (r, p) in nodes:
            if r in ic_refs:
                continue
            touches.setdefault(r, []).append((p, label))
    sigs = {}
    for ref, items in touches.items():
        cls = pclass.get(ref, "ic")
        if cls in _POLARIZED:
            sig = frozenset((p, lbl) for (p, lbl) in items)
        else:
            sig = frozenset(lbl for (_p, lbl) in items)
        sigs[ref] = (cls, sig)
    return sigs


def _match_passives(gt: dict, ex: dict, ic_refs: set) -> dict:
    """Greedily map EX passive refs -> GT passive refs by signature equality.

    Only same-class, identical-signature passives match (a cap that bridges
    {VIN, GND} matches another cap that bridges {VIN, GND}). Returns the
    EX->GT remap; unmatched EX refs are left as-is (they stay false adds).
    """
    gt_sigs = _passive_signatures(gt, ic_refs)
    ex_sigs = _passive_signatures(ex, ic_refs)
    remap: dict = {}
    used_gt: set = set()
    # Deterministic order: by ref name.
    for ex_ref in sorted(ex_sigs):
        ex_cls, ex_sig = ex_sigs[ex_ref]
        for gt_ref in sorted(gt_sigs):
            if gt_ref in used_gt:
                continue
            gt_cls, gt_sig = gt_sigs[gt_ref]
            if gt_cls == ex_cls and gt_sig == ex_sig and ex_sig:
                remap[ex_ref] = gt_ref
                used_gt.add(gt_ref)
                break
    return remap


def _remap_nets(nets: list, remap: dict) -> list:
    out = []
    for name, nodes in nets:
        out.append((name, frozenset(
            (remap.get(r, r), p) for (r, p) in nodes
        )))
    return out


def connectivity_topology(ground_truth: dict, extracted: dict) -> dict:
    """Refdes-agnostic edge F1: passives matched by structure, not by label.

    Same shape as the plain connectivity dict. IC pins anchor the comparison;
    EX passive refs are relabeled to their best GT structural match before the
    edge sets are diffed. Self-score is 1.0 (identical input -> identity remap).
    """
    ic_refs = _ic_refs(ground_truth) | _ic_refs(extracted)
    remap = _match_passives(ground_truth, extracted, ic_refs)
    gt_edges = _edge_set(_nets_from_spec(ground_truth))
    ex_edges = _edge_set(_remap_nets(_nets_from_spec(extracted), remap))
    tp = len(gt_edges & ex_edges)
    conn = _prf(tp, fp=len(ex_edges - gt_edges), fn=len(gt_edges - ex_edges))
    conn["gt_edges"] = len(gt_edges)
    conn["ex_edges"] = len(ex_edges)
    conn["matched_edges"] = tp
    conn["passives_remapped"] = len(remap)
    return conn


# --- top-level scorer -------------------------------------------------------


def score_circuit(ground_truth: dict, extracted: dict) -> dict:
    """Score an extracted circuit (spec dict) against ground truth (spec dict).

    Both inputs are the ``to_spec_dict()`` / ``ground_truth.json`` shape:
    ``{parts:[{ref,type,value,...}], nets:[{name,nodes:[[ref,pin],...]}],
    recommended_values, design_dependent_values, ...}``.

    Returns a dict with ``connectivity`` (headline edge P/R/F1),
    ``nets`` (bipartite Jaccard match + unmatched), ``parts`` (type-multiset
    P/R/F1), ``values`` (non-design-dependent value accuracy), and a single
    ``score`` in [0,1] (0.6*connectivity_f1 + 0.2*part_f1 + 0.2*value_acc).
    """
    gt_nets = _nets_from_spec(ground_truth)
    ex_nets = _nets_from_spec(extracted)

    # 1. Connectivity (edge) F1 — the headline metric.
    gt_edges = _edge_set(gt_nets)
    ex_edges = _edge_set(ex_nets)
    tp = len(gt_edges & ex_edges)
    conn = _prf(tp, fp=len(ex_edges - gt_edges), fn=len(gt_edges - ex_edges))
    conn["gt_edges"] = len(gt_edges)
    conn["ex_edges"] = len(ex_edges)
    conn["matched_edges"] = tp

    # 1b. Refdes-agnostic connectivity — matches passives by structure, so
    # functional-vs-sequential designator drift (CIN vs C1) doesn't read as a
    # topology error. This is the honest "did it get the wiring right" number.
    conn_topo = connectivity_topology(ground_truth, extracted)

    # 2. Per-net Jaccard (bipartite).
    matches, unmatched = _greedy_match(gt_nets, ex_nets)
    net_jaccard_mean = (
        round(sum(m["jaccard"] for m in matches) / len(gt_nets), 3)
        if gt_nets else 1.0
    )
    matched_ex = {m["ex_net"] for m in matches}
    extra_ex = [n for n, _ in ex_nets if n not in matched_ex]

    # 3. Part-type multiset F1.
    gt_types = Counter(_part_class(p.get("type", "")) for p in ground_truth.get("parts", []))
    ex_types = Counter(_part_class(p.get("type", "")) for p in extracted.get("parts", []))
    inter = gt_types & ex_types
    tp_p = sum(inter.values())
    parts = _prf(tp_p, fp=sum(ex_types.values()) - tp_p, fn=sum(gt_types.values()) - tp_p)
    parts["gt_counts"] = dict(gt_types)
    parts["ex_counts"] = dict(ex_types)

    # 4. Value accuracy on non-design-dependent recommended values.
    gt_vals = ground_truth.get("recommended_values", {}) or {}
    ex_vals = extracted.get("recommended_values", {}) or {}
    design_dep = set(ground_truth.get("design_dependent_values", []) or [])
    scored_refs = [r for r in gt_vals if r not in design_dep]
    correct = sum(1 for r in scored_refs if values_match(gt_vals.get(r), ex_vals.get(r)))
    value_acc = round(correct / len(scored_refs), 3) if scored_refs else 1.0

    score = round(0.6 * conn["f1"] + 0.2 * parts["f1"] + 0.2 * value_acc, 3)

    return {
        "score": score,
        "connectivity": conn,
        "connectivity_topology": conn_topo,
        "nets": {
            "jaccard_mean": net_jaccard_mean,
            "matches": matches,
            "unmatched_gt": unmatched,       # GT nets the extractor missed
            "extra_extracted": extra_ex,     # nets the extractor added
        },
        "parts": parts,
        "values": {
            "accuracy": value_acc,
            "scored_refs": len(scored_refs),
            "correct": correct,
            "design_dependent_skipped": len(design_dep),
        },
    }


__all__ = [
    "normalize_value", "values_match", "score_circuit", "connectivity_topology",
]
