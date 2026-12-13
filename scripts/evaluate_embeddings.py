"""Decision #2 empirical model selection — MiniLM vs mpnet on solar_charger.

Per design/phase_4c_text_strategy.md, Phase 4c-text-3 first action:

1. Embed each part's ``purpose + role + subsystem`` with both models.
2. Cluster via cosine-distance hierarchical clustering, cut at K
   clusters where K = the number of author-assigned subsystems
   (here: 2, matching the 2 sheets of solar_charger).
3. Score: how many parts land in their author-assigned cluster?
   Use cluster-purity / Hungarian-matching to map cluster IDs to
   subsystem labels (clustering returns arbitrary IDs; we need the
   best label assignment).
4. Whichever scores ≥ 90 % wins. If both pass, prefer MiniLM
   (smaller, faster — 80 MB vs 420 MB; ~0.3 s vs ~1.5 s for 100
   parts on CPU). If neither passes, embedding is the wrong tool
   for this domain and we fall back to Louvain on the net graph.

Reads: solar_charger/extracted_with_purposes.json
Writes: design/_archive/phase_4c_text_3_model_selection.md
"""
from __future__ import annotations

import itertools
import json
import time
from collections import Counter
from pathlib import Path
from typing import Iterable

import numpy as np
from sentence_transformers import SentenceTransformer
from sklearn.cluster import AgglomerativeClustering

REPO = Path("/Users/user/SilkRoute")
CORPUS_PATH = REPO / "solar_charger" / "extracted_with_purposes.json"
REPORT_PATH = REPO / "design" / "phase_4c_text_3_model_selection.md"

MODELS = [
    ("MiniLM", "all-MiniLM-L6-v2", "80 MB / 384-d"),
    ("mpnet",  "all-mpnet-base-v2", "420 MB / 768-d"),
]


def feature_string(part: dict) -> str:
    """Concatenation per the strategy doc protocol."""
    purpose = part.get("purpose", "")
    # Use lib_id as a coarse role proxy (corpus doesn't have explicit
    # ``role`` field — annotate_solar_charger.py wrote subsystem only).
    lib_id = part.get("lib_id", "")
    subsystem = part.get("subsystem", "")
    return f"{purpose} | role:{lib_id} | subsystem:{subsystem}"


def best_label_assignment(
    cluster_ids: Iterable[int], true_labels: Iterable[str],
) -> tuple[float, dict[int, str]]:
    """Hungarian-style best assignment of cluster IDs → true labels.

    Returns (accuracy, mapping). Tries every permutation of
    ``cluster_id → label`` (small K so this is cheap) and picks the
    permutation that maximizes correctly-classified count.
    """
    cluster_ids = list(cluster_ids)
    true_labels = list(true_labels)
    distinct_clusters = sorted(set(cluster_ids))
    distinct_labels = sorted(set(true_labels))
    best_acc, best_map = 0.0, {}
    # Permute labels onto clusters (assumes K_clusters == K_labels for
    # a clean mapping; if mismatch, only the first min(K) get mapped).
    for perm in itertools.permutations(distinct_labels):
        mapping = dict(zip(distinct_clusters, perm))
        correct = sum(
            1 for cid, true in zip(cluster_ids, true_labels)
            if mapping.get(cid) == true
        )
        acc = correct / len(true_labels)
        if acc > best_acc:
            best_acc, best_map = acc, mapping
    return best_acc, best_map


def evaluate(model_short: str, model_id: str, parts: list[dict]) -> dict:
    """Embed + cluster + score for one model."""
    print(f"\n--- {model_short} ({model_id}) ---")
    print(f"  loading model...")
    t0 = time.perf_counter()
    model = SentenceTransformer(model_id)
    load_time = time.perf_counter() - t0
    print(f"  load_time: {load_time:.2f}s")

    feats = [feature_string(p) for p in parts]
    print(f"  embedding {len(feats)} strings...")
    t0 = time.perf_counter()
    embs = model.encode(feats, normalize_embeddings=True, show_progress_bar=False)
    embed_time = time.perf_counter() - t0
    print(f"  embed_time: {embed_time:.2f}s ({1000*embed_time/len(feats):.1f}ms/string)")

    # Hierarchical clustering on cosine distance, cut at K=2.
    # AgglomerativeClustering with metric='cosine' + linkage='average'
    # is the standard sentence-embedding clustering combo.
    K = len(set(p["subsystem"] for p in parts))
    print(f"  clustering at K={K}...")
    clusterer = AgglomerativeClustering(
        n_clusters=K, metric="cosine", linkage="average",
    )
    cluster_ids = clusterer.fit_predict(embs)

    true_labels = [p["subsystem"] for p in parts]
    accuracy, mapping = best_label_assignment(cluster_ids, true_labels)
    print(f"  accuracy: {100*accuracy:.1f}% ({mapping})")

    # Per-subsystem confusion: for each true subsystem, how many parts
    # in each cluster?
    confusion: dict[str, Counter] = {}
    for part, cid in zip(parts, cluster_ids):
        confusion.setdefault(part["subsystem"], Counter())[cid] += 1

    # Misclassified parts (under best mapping) — the diagnostic that
    # tells us which parts the embedding got wrong. The author should
    # eyeball these to judge whether the misclassifications are
    # reasonable (parts that genuinely span subsystems) or bugs.
    miscls = []
    for part, cid in zip(parts, cluster_ids):
        if mapping.get(cid) != part["subsystem"]:
            miscls.append({
                "ref": part["ref"],
                "true_subsystem": part["subsystem"],
                "predicted_subsystem": mapping.get(cid),
                "purpose_excerpt": part.get("purpose", "")[:80],
            })

    return {
        "model": model_short,
        "model_id": model_id,
        "load_time_s": load_time,
        "embed_time_s": embed_time,
        "embed_ms_per_string": 1000 * embed_time / len(feats),
        "accuracy": accuracy,
        "n_parts": len(parts),
        "n_misclassified": len(miscls),
        "cluster_label_mapping": {str(k): v for k, v in mapping.items()},
        "confusion": {sub: dict(cnt) for sub, cnt in confusion.items()},
        "misclassified": miscls,
    }


def main() -> None:
    corpus = json.loads(CORPUS_PATH.read_text())
    parts = []
    for sheet in corpus["sheets"].values():
        for p in sheet["parts"]:
            parts.append(p)
    print(f"Loaded {len(parts)} parts from {CORPUS_PATH.name}")
    print(f"Subsystems: {sorted(set(p['subsystem'] for p in parts))}")

    results = []
    for short, model_id, size_desc in MODELS:
        r = evaluate(short, model_id, parts)
        r["size_desc"] = size_desc
        results.append(r)

    # Pick winner per Decision #2 protocol
    passing = [r for r in results if r["accuracy"] >= 0.90]
    if not passing:
        winner = None
        verdict = ("FAIL — neither model scores ≥ 90 %. Embedding is "
                   "the wrong tool for this domain at this corpus size; "
                   "fall back to Louvain on the net graph (Phase 4c-4 "
                   "original plan).")
    elif len(passing) == 1:
        winner = passing[0]["model"]
        verdict = f"PASS — only {winner} reaches the 90 % threshold."
    else:
        # Both pass — prefer MiniLM per the strategy doc tiebreak.
        winner = "MiniLM"
        verdict = ("PASS — both models reach the 90 % threshold; "
                   "MiniLM wins the tiebreak (smaller, faster).")

    # Write report
    lines = [
        "# Phase 4c-text-3 — Embedding-model selection (Decision #2)",
        "",
        "Empirical evaluation per `design/phase_4c_text_strategy.md`, "
        "Decision #2.",
        "",
        f"**Corpus:** `{CORPUS_PATH.relative_to(REPO)}` — "
        f"{len(parts)} parts across {len(set(p['subsystem'] for p in parts))} "
        "author-assigned subsystems (`mcu_touch_display`, "
        "`charger_and_usb_pd`).",
        "",
        f"**Verdict:** {verdict}",
        "",
        f"**Winner:** `{winner}`" if winner else "**Winner:** none",
        "",
        "## Scores",
        "",
        "| Model | Size / dim | Load time | Embed time (115 strings) | Accuracy | Misclassified |",
        "|---|---|---|---|---|---|",
    ]
    for r in results:
        marker = " ← winner" if r["model"] == winner else ""
        lines.append(
            f"| `{r['model']}`{marker} | {r['size_desc']} | "
            f"{r['load_time_s']:.2f}s | "
            f"{r['embed_time_s']:.2f}s ({r['embed_ms_per_string']:.1f} ms/string) | "
            f"**{100*r['accuracy']:.1f} %** | {r['n_misclassified']} / {r['n_parts']} |"
        )

    lines += [
        "",
        "## Per-model detail",
        "",
    ]
    for r in results:
        lines += [
            f"### `{r['model']}`",
            "",
            f"- Cluster→label mapping: `{r['cluster_label_mapping']}`",
            f"- Confusion (true subsystem → predicted cluster counts): "
            f"`{r['confusion']}`",
            "",
        ]
        if r["misclassified"]:
            lines += [
                "**Misclassified parts** (best-mapping accuracy):",
                "",
                "| ref | true → predicted | purpose excerpt |",
                "|---|---|---|",
            ]
            for m in r["misclassified"]:
                lines.append(
                    f"| `{m['ref']}` | `{m['true_subsystem']}` → "
                    f"`{m['predicted_subsystem']}` | {m['purpose_excerpt']} |"
                )
            lines.append("")
        else:
            lines += ["No misclassifications.", ""]

    lines += [
        "## Decision",
        "",
    ]
    if winner:
        lines += [
            f"Lock `{winner}` as the embedding model for "
            "`infer_subsystems_from_purposes` and any future text-driven "
            "subsystem-clustering work in 4c-text-3.",
            "",
            "Update `design/phase_4c_text_strategy.md` Decision #2 status "
            f"from `pending` to `locked: {winner}`.",
        ]
    else:
        lines += [
            "Embedding is not the right tool for this domain at this "
            "corpus size. Per the strategy doc fallback: use Louvain "
            "modularity on the net graph (Phase 4c-4 original plan) "
            "for subsystem inference. Decision #2 transitions from "
            "`pending` to `failed: fall back to Louvain`.",
        ]

    REPORT_PATH.write_text("\n".join(lines) + "\n")
    print(f"\nReport: {REPORT_PATH}")
    print(f"Verdict: {verdict}")


if __name__ == "__main__":
    main()
