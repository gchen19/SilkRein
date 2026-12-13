"""Seam C benchmark: cluster-first vs two-phase placement on solar_charger.

Builds each solar_charger sheet twice — once with two-phase placement
(today's default for dense sheets) and once with the new cluster-first
path — and reports the ``boundary_score`` lex tuple delta. The Seam C
prediction from the design plan
(~/.claude/plans/investigation-design-a-spicy-moonbeam.md) is that HARD
wire_through_body on inter-cluster nets disappears for any sheet with
>=2 clusters; this script is the empirical check.

Inputs:
  - solar_charger/extracted_with_purposes.json (parts + nets per sheet)
  - solar_charger/cluster_assignments.json (Seam A: ref -> subsystem)

Outputs:
  - renders/cluster_first/two_phase-<YYYY-MM-DD>/<sheet>.kicad_sch
  - renders/cluster_first/cluster_first-<YYYY-MM-DD>/<sheet>.kicad_sch
  - prints per-sheet lex tuple comparison

Date-stamped output dirs per CLAUDE.md's render-dir convention so
re-runs on different days don't silently overwrite prior evidence.
"""
from __future__ import annotations

import datetime
import json
import sys
from dataclasses import replace
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "kicad_mcp"))

from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.sch.boundary_score import score_schematic
from kicad_mcp.authoring.sch_extractor import extract_spec
from kicad_mcp.authoring.sch_writer import build_sch

ASSIGN = REPO / "solar_charger" / "cluster_assignments.json"
SOURCE_SHEETS = {
    "mcu_touch_display": REPO / "solar_charger" / "mcu_touch_display.kicad_sch",
    "charger_and_usb_pd": REPO / "solar_charger" / "charger_and_usb_pd.kicad_sch",
}


def circuit_from_sch(
    sheet_name: str, sch_path: Path, cluster_map: dict[str, str],
):
    spec = extract_spec(sch_path)
    for p in spec["parts"]:
        ref = p["ref"]
        p["subsystem"] = cluster_map.get(ref, sheet_name)
    circuit = pcb_writer.parse_spec(spec, strict=False)
    return circuit, spec.get("_lib_symbols", {})


def score_one(path: Path) -> tuple[tuple[int, int, int, int], dict]:
    score = score_schematic(path)
    return score.lex_tuple(), {
        "lethal": len(score.lethal),
        "hard": len(score.hard),
        "soft": len(score.soft),
        "cosmetic": len(score.cosmetic),
    }


def build_and_score(
    sheet_name: str, circuit, lib_symbols: dict, out_dir: Path, *, mode: str,
) -> tuple[Path, dict]:
    out_dir.mkdir(parents=True, exist_ok=True)
    sch_path = out_dir / f"{sheet_name}.kicad_sch"
    kwargs = dict(
        preserve_edits=False, strict_footprints=False,
        extra_lib_symbols=lib_symbols,
    )
    if mode == "two_phase":
        kwargs["use_two_phase_placement"] = True
    elif mode == "cluster_first":
        kwargs["use_cluster_first_placement"] = True
    elif mode == "cluster_first+local":
        # Cluster-first placer PLUS the pre-existing
        # use_cluster_local_routing flag that demotes inter-cluster
        # nets to labels. This is the configuration the design plan
        # actually predicts a score win on - Seam C alone is
        # infrastructure; Seam D wires the label discipline. The
        # cluster_local_routing flag already gives us the slice of
        # Seam D we need to validate the architecture.
        kwargs["use_cluster_first_placement"] = True
        kwargs["use_cluster_local_routing"] = True
    elif mode == "cluster_architecture":
        # Seam D umbrella flag - turns on placement + label-by-
        # construction in one call, via the formal topology
        # classifier and Cluster.ports machinery.
        kwargs["use_cluster_architecture"] = True
    else:
        raise ValueError(mode)
    build_sch(circuit, sch_path, **kwargs)
    lex, counts = score_one(sch_path)
    return sch_path, {"lex": lex, **counts}


def main() -> int:
    assigns = json.loads(ASSIGN.read_text())

    stamp = datetime.date.today().isoformat()
    tp_dir = REPO / "renders" / "cluster_first" / f"two_phase-{stamp}"
    cf_dir = REPO / "renders" / "cluster_first" / f"cluster_first-{stamp}"
    cfl_dir = REPO / "renders" / "cluster_first" / f"cluster_first+local-{stamp}"
    ca_dir = REPO / "renders" / "cluster_first" / f"cluster_architecture-{stamp}"

    # Two-phase placement is non-deterministic across processes (FR
    # random seeding has process entropy). Run the two-phase baseline
    # N times and report min / median / max so the cluster-first
    # comparison isn't measured against an unlucky single sample.
    n_trials = 5

    print(f"Boundary score: two-phase vs cluster-first ({stamp})")
    print("=" * 78)
    def stat_summary(samples: list[dict]) -> str:
        L = sorted(s["lethal"] for s in samples)
        H = sorted(s["hard"] for s in samples)
        return (
            f"L=[{L[0]:3d}|{L[len(L)//2]:3d}|{L[-1]:3d}] "
            f"H=[{H[0]:3d}|{H[len(H)//2]:3d}|{H[-1]:3d}]"
        )

    for sheet_name, sch_src in SOURCE_SHEETS.items():
        cluster_map = assigns["sheets"].get(sheet_name, {})
        circuit, lib_symbols = circuit_from_sch(sheet_name, sch_src, cluster_map)

        # Two-phase: run n_trials to capture its variance.
        tp_samples = [
            build_and_score(
                sheet_name, circuit, lib_symbols, tp_dir, mode="two_phase",
            )[1] for _ in range(n_trials)
        ]
        # Cluster-first variants are deterministic; one run suffices,
        # but run twice anyway as a determinism sanity check.
        cf_samples = [
            build_and_score(
                sheet_name, circuit, lib_symbols, cf_dir, mode="cluster_first",
            )[1] for _ in range(2)
        ]
        ca_samples = [
            build_and_score(
                sheet_name, circuit, lib_symbols, ca_dir,
                mode="cluster_architecture",
            )[1] for _ in range(2)
        ]

        assert ca_samples[0]["lex"] == ca_samples[1]["lex"], (
            "cluster_architecture must be deterministic"
        )

        print(f"\n{sheet_name}  (two-phase: {n_trials} trials, "
              f"cluster: 2 trials)")
        print(f"  two-phase             : {stat_summary(tp_samples)}  "
              f"[min|median|max]")
        print(f"  cluster-first         : {stat_summary(cf_samples)}")
        print(f"  cluster_architecture  : {stat_summary(ca_samples)}")

        tp_med_L = sorted(s["lethal"] for s in tp_samples)[len(tp_samples)//2]
        ca_L = ca_samples[0]["lethal"]
        delta_pct = (ca_L - tp_med_L) / tp_med_L * 100.0 if tp_med_L else 0.0
        print(
            f"  vs two-phase median   : L {tp_med_L} -> {ca_L} "
            f"({delta_pct:+.0f}%)"
        )

    print(f"\nOutput sch files under:")
    for d in (tp_dir, cf_dir, cfl_dir, ca_dir):
        print(f"  {d.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
