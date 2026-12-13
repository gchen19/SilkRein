#!/usr/bin/env python
"""SR-1260 — how much of the sch_gd SOFT tier is a keepout for text KiCad never draws?

Emits every corpus fixture in the SHIP frame at its recorded combo and scores it
twice: with the production defaults, and with ``drop_hidden_pin_names=True`` —
the single ``faithful_pin_text`` behaviour that carries the whole
``score_schematic`` vs ``diagnose`` divergence (see
``design/sch_gd_1260_soft_tier_adjudication_2026-08-29.md``).

A symbol with ``(pin_names (hide yes))`` renders NO pin-name glyph, but the
default pool registers a PIN_TEXT keepout there anyway, so a wire crossing blank
canvas scores ``wire_over_pin_text`` SOFT. This script measures how many.

Usage (from ``kicad_mcp/``):

    .venv/bin/python scripts/soft_tier_census_1260.py <out_dir> [fixture ...]

Writes ``<out_dir>/sweep.json`` (per-fixture lex + pin-text violations under
both configurations) and prints the corpus roll-up. ~10 min for all 101.
"""
from __future__ import annotations

import collections
import json
import sys
import traceback
from pathlib import Path

PIN_TEXT_KINDS = {"wire_over_pin_text", "label_over_pin_text",
                  "pin_text_over_pin_text"}


def _kind_counts(score) -> dict[str, int]:
    out: dict[str, int] = {}
    for tier in ("lethal", "hard", "soft", "cosmetic"):
        for v in getattr(score, tier):
            key = f"{tier}:{v.kind.value}"
            out[key] = out.get(key, 0) + 1
    return out


def _pin_text_records(score) -> list[dict]:
    return [{"tier": tier, "kind": v.kind.value,
             "area_mm2": round(v.overlap_area_mm2, 4), "desc": v.description}
            for tier in ("lethal", "hard", "soft", "cosmetic")
            for v in getattr(score, tier) if v.kind.value in PIN_TEXT_KINDS]


def census(out_dir: Path, fixtures: list[str] | None = None) -> list[dict]:
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.boundary_score import score_schematic
    from kicad_mcp.authoring.sch_gd.verification import golden

    out_dir.mkdir(parents=True, exist_ok=True)
    fixtures = fixtures or golden.list_fixtures()
    rows: list[dict] = []
    for i, fx in enumerate(fixtures, 1):
        try:
            combo = json.loads(golden._combo_path(fx).read_text()).get("combo", {})
            sch = out_dir / f"{fx}.kicad_sch"
            sch.write_text(golden.emit_fixed(fx, combo))
            spec = parse_spec(golden.load_spec(fx), strict=False)

            prod = score_schematic(sch, spec=spec)
            drop = score_schematic(sch, spec=spec, drop_hidden_pin_names=True)
            rows.append({
                "fixture": fx, "combo": combo,
                "lex_prod": list(prod.lex_tuple()), "lex_drop": list(drop.lex_tuple()),
                "kinds_prod": _kind_counts(prod), "kinds_drop": _kind_counts(drop),
                "pin_text_prod": _pin_text_records(prod),
                "pin_text_drop": _pin_text_records(drop),
            })
            print(f"[{i:3d}/{len(fixtures)}] {fx:36s} prod={prod.lex_tuple()} "
                  f"drop_hidden={drop.lex_tuple()}", flush=True)
        except Exception as e:  # noqa: BLE001 — one bad fixture must not kill the census
            print(f"[{i:3d}/{len(fixtures)}] ERR {fx}: {e!r}", flush=True)
            traceback.print_exc()
            rows.append({"fixture": fx, "error": repr(e)})
    (out_dir / "sweep.json").write_text(json.dumps(rows, indent=2) + "\n")
    return rows


def report(rows: list[dict]) -> None:
    ok = [r for r in rows if "error" not in r]
    if not ok:
        print("no fixtures scored")
        return
    print(f"\n{len(ok)} fixtures scored\n")
    print("                production -> +drop_hidden_pin_names")
    for slot, name in enumerate(("LETHAL", "HARD", "SOFT", "COSMETIC")):
        p = sum(r["lex_prod"][slot] for r in ok)
        d = sum(r["lex_drop"][slot] for r in ok)
        pct = f"   ({p - d} removed, {100 * (p - d) / p:.1f} %)" if p and p != d else ""
        print(f"  {name:9s} {p:6d} -> {d:6d}{pct}")

    kp, kd = collections.Counter(), collections.Counter()
    for r in ok:
        kp.update(r["kinds_prod"])
        kd.update(r["kinds_drop"])
    print("\n  SOFT composition")
    for key in sorted(k for k in set(kp) | set(kd) if k.startswith("soft:")):
        print(f"    {key[5:]:24s} {kp[key]:6d} -> {kd[key]:6d}")

    full = sum(1 for r in ok if r["lex_prod"][2] > 0 and r["lex_drop"][2] == 0)
    part = sum(1 for r in ok if r["lex_drop"][2] > 0 and r["lex_prod"][2] > r["lex_drop"][2])
    none = sum(1 for r in ok if r["lex_prod"][2] == r["lex_drop"][2])
    moved = [r["fixture"] for r in ok if r["lex_prod"][:2] != r["lex_drop"][:2]]
    print(f"\n  fixtures whose whole SOFT tier is phantom   {full:4d}")
    print(f"  fixtures with SOME phantom SOFT            {part:4d}")
    print(f"  fixtures with NO phantom SOFT              {none:4d}")
    print(f"  fixtures whose LETHAL/HARD slots move      {len(moved):4d}  {moved}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    report(census(Path(sys.argv[1]), sys.argv[2:] or None))
