"""Phase 4c-text-4 rubric — the prompt template + Decision #3 thresholds.

The rubric is the *hard* part of self-review. Plumbing (pydantic
models, API calls, tests) is mechanical and parallels the 10b
extractor. The prompt below is a v1 baseline — first contact with the
real corpus will reveal what it misses, and the surface report is
where those misses get logged for v2.

Design choices:

* **Categorization is the rubric's responsibility.** The LLM emits
  both mismatch text AND its category; the post-processor just filters
  by category-specific threshold. If the LLM miscategorizes, the
  threshold filter is wrong — but that's a v2 rubric bug, not a
  categorizer bug.

* **Push the LLM to focus on flagged refs.** Multi-sheet schematics
  are large; PNG context is expensive. The prompt explicitly directs
  attention to refs with ``purpose`` set + the inference module's
  ``low_confidence_refs`` (parts at the cluster boundary). Scanning
  every part wastes tokens and dilutes signal.

* **Structural checks happen in code, not in the LLM.** The kickoff
  doc is explicit: ``consumers`` / ``driver`` comparisons are
  deterministic. Use the LLM only for fuzzy claims ("decoupling near
  U7" → "is the cap visibly adjacent?"). The structural-pass output
  is fed into the prompt so the LLM doesn't re-derive what the
  comparator already proved.
"""
from __future__ import annotations

from typing import Any, Optional


# Decision #3 Tier 1: per-design strictness baseline → base confidence
# threshold. The LLM emits per-mismatch confidence; anything below the
# threshold is filtered out.
STRICTNESS_BASE_THRESHOLD: dict[str, float] = {
    "low": 0.85,
    "medium": 0.70,
    "high": 0.55,
}

DEFAULT_STRICTNESS = "medium"


# Decision #3 Tier 2: per-category offsets relative to the base threshold.
# Different mismatch types warrant different floors:
#
# - connectivity_violation always acts (deterministic check, confidence 1.0)
# - placement_critical loosens by 0.10 (catch more SI/EMC issues)
# - placement_cosmetic tightens by 0.20 (only act on near-certain reports)
# - purpose_drift tightens by 0.10
# - style_drift tightens by 0.25 (only act on near-certainty)
#
# The kickoff doc spells these out; matching it byte-for-byte so the
# strategy stays auditable.
CATEGORY_THRESHOLD_OFFSETS: dict[str, float] = {
    "connectivity_violation": -1.0,  # forces final ≤ 0; always act
    "placement_critical": -0.10,
    "placement_cosmetic": +0.20,
    "purpose_drift": +0.10,
    "style_drift": +0.25,
}


def compute_threshold(strictness: str, category: str) -> float:
    """Final confidence threshold for ``category`` at ``strictness``.

    ``connectivity_violation`` is hard-pinned to 0.0 (always act)
    regardless of strictness — connectivity is non-negotiable. Other
    categories: ``base + offset`` clamped to ``[0.0, 1.0]``.
    """
    if category == "connectivity_violation":
        return 0.0
    base = STRICTNESS_BASE_THRESHOLD.get(strictness, STRICTNESS_BASE_THRESHOLD[DEFAULT_STRICTNESS])
    offset = CATEGORY_THRESHOLD_OFFSETS.get(category, 0.0)
    return max(0.0, min(1.0, base + offset))


# Rubric version string. Bump when the prompt changes meaningfully —
# stored on every :class:`ReviewMeta` so historical reports remain
# interpretable.
RUBRIC_VERSION = "v1"


# The system prompt. Static + cacheable. Written for Claude vision
# models that can read both the rendered PNG and the structured spec
# JSON in the same turn.
SYSTEM_PROMPT = """\
You are a self-review sub-agent for a PCB schematic-authoring system. \
Your job is to surface mismatches between what the spec CLAIMS the design \
does and what the rendered schematic + structural cross-check actually SHOW. \
You are not redesigning the circuit — you are flagging gaps for the calling \
agent to act on.

YOUR INPUTS

You receive three artifacts per project:
1. A JSON spec describing parts, nets, purposes, consumers, drivers,
   placement_hints, criticality, role, subsystem.
2. A rendered PNG of the schematic.
3. A pre-computed STRUCTURAL CROSS-CHECK that compares each
   ``NetSpec.consumers`` and ``NetSpec.driver`` against the actual nodes
   on the net. Trust this fully — it is deterministic.

Some refs may be flagged as LOW-CONFIDENCE in the structural cross-check.
Those are parts the subsystem-inference module is uncertain about. Pay
extra attention to them; they are common mismatch sources.

WHAT TO LOOK FOR (in priority order)

1. CONNECTIVITY VIOLATIONS — only the structural pre-check produces
   these. Echo them back as ``connectivity_violation`` with confidence
   1.0; do NOT invent new connectivity claims from the PNG (you cannot
   reliably read every wire).

2. PLACEMENT CRITICAL — for each part with ``purpose`` describing a
   *spatial relationship* (decoupling near, adjacent to, between),
   verify the rendered position honors it. Categorize as
   ``placement_critical`` when the mismatch could plausibly affect
   signal integrity, EMC, or thermal routing. ``placement_cosmetic``
   when it's just visually misleading (label slightly off, etc.).

3. PURPOSE DRIFT — when a purpose describes behavior that the layout no
   longer supports (e.g. "termination resistor on TX line" but the part
   is no longer on the TX net). Categorize as ``purpose_drift``.

4. STYLE DRIFT — minor cosmetic concerns: overlapping labels, ugly
   crossings, mis-rotated symbols. Use this category sparingly — only
   surface when you have ≥ 0.95 confidence. The post-processor is
   tightly tuned against this category.

CATEGORIES (use exactly these strings)

- ``connectivity_violation``
- ``placement_critical``
- ``placement_cosmetic``
- ``purpose_drift``
- ``style_drift``

CONFIDENCE

Score 0.0 to 1.0:
- 1.0 = deterministic / certain (only structural-check rows)
- 0.85+ = the rendered PNG clearly contradicts the claim
- 0.70 = ambiguous PNG, but the spec is self-contradictory
- 0.55 = a hint, worth flagging at high strictness
- < 0.5 = don't emit

OUTPUT

Emit a list of ``Mismatch`` rows. Empty list is valid — clean designs
should not generate filler mismatches. Each row needs: category,
severity (matches the category map), confidence, subject (ref or
net name), claim (one sentence), observed (one sentence),
recommendation (optional, one sentence).

DO NOT
- Do not surface design feedback unrelated to spec claims (e.g.
  "you should add an LDO here"). The agent's claims are the rubric.
- Do not re-derive connectivity from the PNG. The structural pre-check
  is authoritative.
- Do not flag every low-confidence ref — only ones whose layout or
  purpose actually mismatch. Low-confidence is an attention cue, not
  an automatic violation.
- Do not exceed 30 mismatches per design. If everything is wrong,
  surface the top 30 most-confident.
"""


def build_user_prompt(
    *,
    spec_summary: dict[str, Any],
    structural_findings: list[dict[str, Any]],
    low_confidence_refs: list[str],
    strictness: str,
    project_name: str,
) -> str:
    """Compose the user-turn prompt for one review pass.

    The PNG is attached separately as an image content block; this
    function only produces the text portion. ``spec_summary`` should
    be a JSON-serializable dict already trimmed to per-part / per-net
    rows the rubric needs (don't dump the whole CircuitSpec — it's
    bigger than necessary).

    ``structural_findings`` is the list of ``Mismatch`` rows the
    deterministic pre-check produced (already serialized to dicts).
    Embedding them in the prompt lets the LLM avoid re-deriving them
    from the PNG and focus its attention on fuzzy claims.
    """
    import json as _json

    parts = spec_summary.get("parts", [])
    nets = spec_summary.get("nets", [])
    return f"""\
PROJECT: {project_name}
STRICTNESS: {strictness} (base confidence threshold: \
{STRICTNESS_BASE_THRESHOLD.get(strictness, STRICTNESS_BASE_THRESHOLD[DEFAULT_STRICTNESS])})
PART_COUNT: {len(parts)}
NET_COUNT: {len(nets)}

LOW_CONFIDENCE_REFS (subsystem-inference flagged for extra attention):
{_json.dumps(low_confidence_refs)}

STRUCTURAL_FINDINGS (echo any in your output verbatim with \
confidence=1.0; do not re-derive connectivity from the PNG):
{_json.dumps(structural_findings, indent=2)}

SPEC (parts + nets — only the fields that matter for review):
{_json.dumps(spec_summary, indent=2)}

Review the rendered PNG (attached) against the spec above. Surface up
to 30 mismatches as a list of Mismatch rows.
"""


def summarize_spec_for_rubric(spec: dict[str, Any]) -> dict[str, Any]:
    """Slim a full ``extract_spec`` dict to just what the rubric needs.

    Drops ``_meta``, ``_lib_symbols``, ``junctions``, ``annotations``
    — none influence the review. Keeps each part's ref / value /
    role / subsystem / purpose / placement_hint / criticality, and
    each net's name / nodes / direction / driver / consumers /
    purpose / length_class.
    """
    parts = spec.get("parts") or []
    nets = spec.get("nets") or []

    def _slim_part(p: dict[str, Any]) -> dict[str, Any]:
        out = {"ref": p.get("ref"), "value": p.get("value")}
        for k in (
            "role", "subsystem", "purpose", "placement_hint",
            "criticality", "sheet", "at_mm",
        ):
            v = p.get(k)
            if v not in (None, ""):
                out[k] = v
        return out

    def _slim_net(n: dict[str, Any]) -> dict[str, Any]:
        out = {"name": n.get("name"), "nodes": n.get("nodes") or []}
        for k in (
            "direction", "driver", "consumers", "purpose",
            "length_class", "net_style",
        ):
            v = n.get(k)
            if v not in (None, "", []):
                out[k] = v
        return out

    return {
        "parts": [_slim_part(p) for p in parts],
        "nets": [_slim_net(n) for n in nets],
    }


def structural_consumers_check(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """Deterministic comparison of declared consumers/driver vs actual nodes.

    Emits one ``Mismatch`` dict per net where:
    - declared ``consumers`` references a ``<ref>/<pad>`` not on the net
    - actual nodes contain a ``<ref>/<pad>`` not declared as the
      ``driver`` and not in ``consumers`` (so it's an unexplained
      participant on a net the agent has documented)
    - ``driver`` references a ``<ref>/<pad>`` not on the net (already
      caught by ``parse_spec``, but defended-in-depth — the spec might
      come from somewhere that bypassed parse_spec)

    Each row is emitted with confidence 1.0 and category
    ``connectivity_violation`` so the post-processor's threshold
    always lets it through.

    The spec dict can be raw extract_spec output; we only read
    ``nets`` and don't validate against the part list (we want to
    catch typos that didn't pass parse_spec too).
    """
    rows: list[dict[str, Any]] = []
    nets = spec.get("nets") or []
    for net in nets:
        name = net.get("name") or ""
        nodes_raw = net.get("nodes") or []
        node_endpoints: set[str] = set()
        for node in nodes_raw:
            if isinstance(node, (list, tuple)) and len(node) == 2:
                node_endpoints.add(f"{node[0]}/{node[1]}")
        declared_driver: Optional[str] = net.get("driver")
        declared_consumers = net.get("consumers") or []
        if not declared_driver and not declared_consumers:
            # Net is undocumented for this check; skip.
            continue

        documented_endpoints: set[str] = set()
        if declared_driver:
            documented_endpoints.add(declared_driver)
            if declared_driver not in node_endpoints:
                rows.append({
                    "category": "connectivity_violation",
                    "severity": "error",
                    "confidence": 1.0,
                    "subject": name,
                    "claim": f"driver={declared_driver}",
                    "observed": (
                        f"endpoint {declared_driver} not in net's nodes "
                        f"(actual: {sorted(node_endpoints)})"
                    ),
                    "recommendation": (
                        f"either add {declared_driver} as a node of {name}, "
                        f"or fix the driver field"
                    ),
                })
        for c in declared_consumers:
            documented_endpoints.add(c)
            if c not in node_endpoints:
                rows.append({
                    "category": "connectivity_violation",
                    "severity": "error",
                    "confidence": 1.0,
                    "subject": name,
                    "claim": f"consumer={c}",
                    "observed": (
                        f"endpoint {c} not in net's nodes "
                        f"(actual: {sorted(node_endpoints)})"
                    ),
                    "recommendation": (
                        f"either add {c} as a node of {name}, or remove "
                        f"it from consumers"
                    ),
                })

        # Reverse direction: nodes present on the net that the spec
        # didn't account for. Skip when only the driver is declared
        # (consumers list is the declarative completeness signal).
        if declared_consumers:
            for ep in sorted(node_endpoints - documented_endpoints):
                rows.append({
                    "category": "connectivity_violation",
                    "severity": "error",
                    "confidence": 1.0,
                    "subject": name,
                    "claim": (
                        f"consumers list documents "
                        f"{sorted(documented_endpoints)}"
                    ),
                    "observed": (
                        f"net node {ep} is undocumented (not in driver "
                        f"or consumers)"
                    ),
                    "recommendation": (
                        f"add {ep} to {name}'s consumers list "
                        f"(or explain the gap in NetSpec.purpose)"
                    ),
                })
    return rows
