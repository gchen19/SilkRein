"""Seam A: assign sub-cluster labels to solar_charger parts via net affinity.

Reads solar_charger/extracted_with_purposes.json, identifies anchor parts
(active ICs + many-pin connectors), and assigns every non-anchor part to
the anchor it shares the most *signal* nets with. Signal nets are
non-power, non-bus (<= MAX_SIGNAL_NET_SIZE nodes); power rails and busses
carry no clustering information. Ties break by Euclidean distance using
``at_mm``.

Output:
  - solar_charger/cluster_assignments.json — {sheet: {ref: cluster_name}}
  - prints a human-readable report

This is Seam A of the cluster-first-class refactor (see
~/.claude/plans/investigation-design-a-spicy-moonbeam.md). Measurable
deliverable: hierarchy._cross_cluster_nets goes from 0 to a meaningful
non-zero integer per sheet once the resulting assignments are applied to
a part_cluster_map.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Iterable

REPO = Path(__file__).resolve().parents[1]
SOURCE_JSON = REPO / "solar_charger" / "extracted_with_purposes.json"
OUT_JSON = REPO / "solar_charger" / "cluster_assignments.json"

MAX_SIGNAL_NET_SIZE = 6
ANCHOR_REF_PREFIXES = ("U",)
# Connectors with at least this many pin-connections become anchors too —
# multi-pin connectors (USB-C receptacles, panel headers) anchor their
# own cluster (USB input, USB output, display panel).
CONNECTOR_PIN_ANCHOR_MIN = 4


def is_power_net(name: str) -> bool:
    if not name:
        return False
    n = name.strip()
    if n.upper() in {"GND", "AGND", "DGND", "VSS", "VSSA"}:
        return True
    return n.startswith(("+", "-"))


def part_net_index(nets: list[dict]) -> dict[str, set[str]]:
    """ref → set of net names containing that ref."""
    out: dict[str, set[str]] = {}
    for net in nets:
        for ref, _pad in net.get("nodes", []):
            out.setdefault(ref, set()).add(net["name"])
    return out


def signal_nets(nets: list[dict]) -> list[dict]:
    return [
        n for n in nets
        if not is_power_net(n.get("name", ""))
        and 2 <= len(n.get("nodes", [])) <= MAX_SIGNAL_NET_SIZE
    ]


def pin_count(ref: str, nets: list[dict]) -> int:
    return sum(
        1 for net in nets for r, _ in net.get("nodes", []) if r == ref
    )


def select_anchors(parts: list[dict], nets: list[dict]) -> list[str]:
    """Anchors = all U-refs + connectors (J) with >= CONNECTOR_PIN_ANCHOR_MIN pins."""
    anchors: list[str] = []
    for p in parts:
        ref = p["ref"]
        if ref.startswith(ANCHOR_REF_PREFIXES):
            anchors.append(ref)
        elif ref.startswith("J") and p.get("value", "") not in {"DNP", ""}:
            if pin_count(ref, nets) >= CONNECTOR_PIN_ANCHOR_MIN:
                anchors.append(ref)
    return sorted(anchors)


def affinity_score(
    part_ref: str, anchor_ref: str, sig_nets: list[dict]
) -> float:
    """Sum of 1/(N-1) over signal nets jointly containing both refs."""
    score = 0.0
    for net in sig_nets:
        refs = {r for r, _ in net["nodes"]}
        if part_ref in refs and anchor_ref in refs:
            score += 1.0 / max(len(refs) - 1, 1)
    return score


def distance(p1: dict, p2: dict) -> float:
    a, b = p1.get("at_mm") or [0, 0], p2.get("at_mm") or [0, 0]
    return math.hypot(a[0] - b[0], a[1] - b[1])


def assign_one_sheet(
    sheet_data: dict,
) -> tuple[dict[str, str], dict[str, dict]]:
    """Return (ref→cluster_name, audit_info_by_ref)."""
    parts = sheet_data["parts"]
    nets = sheet_data["nets"]
    by_ref = {p["ref"]: p for p in parts}

    anchors = select_anchors(parts, nets)
    sig_nets = signal_nets(nets)

    cluster_of_anchor = {a: f"cluster_{a.lower()}" for a in anchors}

    assignments: dict[str, str] = {a: cluster_of_anchor[a] for a in anchors}
    audit: dict[str, dict] = {
        a: {"role": "anchor", "score": None, "ties": []} for a in anchors
    }

    for p in parts:
        ref = p["ref"]
        if ref in assignments:
            continue
        scores = {a: affinity_score(ref, a, sig_nets) for a in anchors}
        max_score = max(scores.values()) if scores else 0.0
        if max_score > 0:
            top = [a for a, s in scores.items() if s == max_score]
            if len(top) == 1:
                pick = top[0]
                audit[ref] = {
                    "role": "affinity",
                    "score": max_score,
                    "ties": [],
                }
            else:
                pick = min(top, key=lambda a: distance(p, by_ref[a]))
                audit[ref] = {
                    "role": "affinity+distance",
                    "score": max_score,
                    "ties": top,
                }
        else:
            # No signal-net affinity (likely just on power rails or 1-node).
            # Fall back to nearest anchor by Euclidean distance.
            if anchors:
                pick = min(anchors, key=lambda a: distance(p, by_ref[a]))
                audit[ref] = {
                    "role": "geometry",
                    "score": 0.0,
                    "ties": [],
                    "nearest": pick,
                }
            else:
                pick = "cluster_unassigned"
                audit[ref] = {"role": "orphan", "score": 0.0, "ties": []}
        assignments[ref] = cluster_of_anchor.get(pick, pick)
    return assignments, audit


def main() -> int:
    with SOURCE_JSON.open() as f:
        corpus = json.load(f)

    out: dict = {
        "_meta": {
            "source": str(SOURCE_JSON.relative_to(REPO)),
            "algorithm": "net-affinity (signal nets, inverse-popularity)",
            "max_signal_net_size": MAX_SIGNAL_NET_SIZE,
            "anchor_ref_prefixes": list(ANCHOR_REF_PREFIXES),
            "connector_pin_anchor_min": CONNECTOR_PIN_ANCHOR_MIN,
        },
        "sheets": {},
    }

    print("Cluster assignment report")
    print("=" * 60)
    for sheet_name, sheet_data in corpus["sheets"].items():
        assignments, audit = assign_one_sheet(sheet_data)
        out["sheets"][sheet_name] = assignments

        from collections import Counter
        cluster_sizes = Counter(assignments.values())
        anchors = [r for r, info in audit.items() if info["role"] == "anchor"]

        print(f"\n=== {sheet_name} ===")
        print(f"  parts            : {len(sheet_data['parts'])}")
        print(f"  anchors          : {len(anchors)} → {sorted(anchors)}")
        print(f"  clusters         : {len(cluster_sizes)}")
        print(f"  cluster sizes    :")
        for cl, n in sorted(
            cluster_sizes.items(), key=lambda kv: -kv[1]
        ):
            members = sorted(
                ref for ref, c in assignments.items() if c == cl
            )
            print(f"    {cl:18s} (n={n:2d}) {' '.join(members)}")

    OUT_JSON.write_text(json.dumps(out, indent=2) + "\n")
    print(f"\nWrote {OUT_JSON.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
