#!/usr/bin/env python3
"""Corpus discriminator harness — the 'how do we know it's good' test.

For every hand_authored_references fixture that has BOTH an autoplaced
output and a hand_wired reference, extract reference-free quality features
and run the GOLD-WINS TEST: does the human hand_wired layout score at least
as well as the autoplacer's output on the objective?

A calibrated objective MUST rank the gold >= the machine. The current lex
objective fails this on some fixtures (the smoking gun). We add an
orientation feature (perpendicular-to-wire fraction) and show the gold's
margin under a combined score, then chart it.

Outputs renders/.../corpus_discriminator_<date>.png and prints the table.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "kicad_mcp"))

from kicad_mcp.authoring import pcb_writer  # noqa: E402
from kicad_mcp.authoring.pcb_writer import PartSpec  # noqa: E402
from kicad_mcp.authoring.sch.boundary_score import score_schematic  # noqa: E402
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog  # noqa: E402
from kicad_mcp.authoring.sch_extractor import extract_spec  # noqa: E402
from kicad_mcp.authoring.sch.placement.decoupler_snap import (  # noqa: E402
    _resolve_consumer, _shared_power_net, _consumer_pin_world,
    _looks_like_decoupler, _pin_count_per_ref,
)
from kicad_mcp.authoring.sch.oscillator_template import (  # noqa: E402
    detect_oscillator_motifs,
)

REFS = ROOT / "kicad_mcp" / "tests" / "datasets" / "hand_authored_references"


def _placed_from_sch(sch_path: Path, circuit, catalog) -> dict:
    """{ref: PartSpec} with positions/rotations from the BUILT sch but
    role/subsystem/symbol from the spec (the netlist is shared)."""
    spec_by_ref = {p.ref: p for p in circuit.parts}
    placed = {}
    for r in extract_spec(sch_path)["parts"]:
        ref = r["ref"]
        base = spec_by_ref.get(ref)
        if base is None:
            continue
        placed[ref] = PartSpec(
            ref=ref, value=base.value, footprint=base.footprint,
            at_mm=tuple(r["at_mm"]), rotation_deg=float(r.get("rotation_deg", 0.0)),
            symbol=base.symbol, subsystem=base.subsystem, role=base.role,
        )
    return placed


def perp_frac(sch_path: Path, circuit, catalog) -> tuple[float, int]:
    """Fraction of decouplers whose cap axis is PERPENDICULAR to its
    connection wire (the bypassed pin's outward axis). Returns
    (fraction, n_decouplers)."""
    placed = _placed_from_sch(sch_path, circuit, catalog)
    nets = circuit.nets
    pin_counts = _pin_count_per_ref(nets)
    positions = {r: [ps.at_mm[0], ps.at_mm[1]] for r, ps in placed.items()}
    # Exclude oscillator load caps — they tap the crystal legs in PARALLEL
    # by design (owned by the oscillator template), not the decoupler rule.
    osc_caps = set()
    for m in detect_oscillator_motifs(circuit, catalog):
        osc_caps |= {m.cap_in_ref, m.cap_out_ref}
    perp = total = 0
    for dref, dpart in placed.items():
        if dref in osc_caps:
            continue
        if not (dpart.role == "decoupling"
                or (dpart.role is None and _looks_like_decoupler(dref, nets))):
            continue
        try:
            consumer = _resolve_consumer(
                dref, dpart.subsystem, nets, pin_counts, placed, prefer_ic=True)
        except KeyError:
            continue
        if consumer is None:
            continue
        net = _shared_power_net(dref, consumer, nets)
        if net is None:
            continue
        cx, cy = positions[dref]
        cands = []
        for (r, pin) in net.nodes:
            if r != consumer:
                continue
            pw = _consumer_pin_world(consumer, pin, positions, placed, catalog)
            if pw is not None:
                cands.append(pw)
        if not cands:
            continue
        # The connection-wire direction is the cap → its bound consumer pin
        # vector (NOT the pin's outward — a cap placed away from the pin
        # connects via a bent wire whose segment AT the cap runs toward the
        # consumer). The cap should be perpendicular to THAT.
        (pwx, pwy), _o = min(
            cands, key=lambda pw: (pw[0][0]-cx)**2 + (pw[0][1]-cy)**2)
        wx, wy = (pwx - cx, pwy - cy)
        rot = round(dpart.rotation_deg) % 360
        horiz_wire = abs(wx) >= abs(wy)
        is_perp = (rot in (0, 180)) if horiz_wire else (rot in (90, 270))
        total += 1
        perp += 1 if is_perp else 0
    return (perp / total if total else float("nan"), total)


def lex_wins(hand, auto) -> str:
    """Lexicographic: lower is better. Who wins (>= for gold)?"""
    if hand == auto:
        return "tie"
    return "GOLD" if hand < auto else "machine"


def main() -> int:
    pairs = sorted(
        d.name for d in REFS.iterdir()
        if (d / "hand_wired.kicad_sch").exists()
        and (d / "autoplaced.kicad_sch").exists()
    )
    rows = []
    for name in pairs:
        fx = REFS / name
        spec = json.loads((fx / "spec.json").read_text())
        circuit = pcb_writer.parse_spec(spec, strict=False)
        cat = SymbolCatalog(preloaded=spec.get("_lib_symbols", {}))
        hw, ap = fx / "hand_wired.kicad_sch", fx / "autoplaced.kicad_sch"
        lex_h = score_schematic(hw, spec=circuit, detect_net_merge=True).lex_tuple()
        lex_a = score_schematic(ap, spec=circuit, detect_net_merge=True).lex_tuple()
        ph, nh = perp_frac(hw, circuit, cat)
        pa, na = perp_frac(ap, circuit, cat)
        rows.append((name, lex_h, lex_a, ph, pa, nh))
        print(f"{name:22s} lex gold={lex_h} machine={lex_a} "
              f"-> {lex_wins(lex_h, lex_a):7s} | perp gold={ph:.2f} machine={pa:.2f} (n={nh})")

    gold_wins = sum(1 for r in rows if lex_wins(r[1], r[2]) == "GOLD")
    machine_wins = sum(1 for r in rows if lex_wins(r[1], r[2]) == "machine")
    print(f"\nGOLD-WINS TEST on current lex objective: gold wins {gold_wins}/"
          f"{len(rows)}, MACHINE BEATS GOLD on {machine_wins} "
          f"(a calibrated objective must have 0).")

    # ---- chart: perp_frac gold vs machine + lex gold-wins markers ----
    names = [r[0].replace("_", "\n") for r in rows]
    ph = [r[3] for r in rows]
    pa = [r[4] for r in rows]
    x = range(len(rows))
    fig, ax = plt.subplots(figsize=(13, 6))
    w = 0.38
    ax.bar([i - w/2 for i in x], ph, w, label="hand_wired (gold)", color="#2a7d2a")
    ax.bar([i + w/2 for i in x], pa, w, label="autoplaced (machine)", color="#b03030")
    ax.set_ylabel("perp_frac — decouplers ⟂ to their wire (1.0 = ideal)")
    ax.set_ylim(0, 1.08)
    ax.set_xticks(list(x))
    ax.set_xticklabels(names, fontsize=8)
    ax.set_title("Corpus discriminator — orientation feature (gold vs machine)\n"
                 f"lex gold-wins test: MACHINE BEATS GOLD on {machine_wins}/{len(rows)} "
                 "fixtures (objective miscalibrated)")
    ax.legend()
    ax.grid(axis="y", alpha=0.3)
    for i, r in enumerate(rows):
        mark = "gold✔" if lex_wins(r[1], r[2]) == "GOLD" else (
            "MACHINE✗" if lex_wins(r[1], r[2]) == "machine" else "tie")
        ax.text(i, 1.02, mark, ha="center", fontsize=7,
                color="#2a7d2a" if mark.startswith("gold") else "#b03030")
    out = ROOT / "renders" / "column-raking" / "discriminator-20260525"
    out.mkdir(parents=True, exist_ok=True)
    png = out / "corpus_discriminator.png"
    fig.tight_layout()
    fig.savefig(png, dpi=130)
    print(f"\nPNG: {png}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
