"""#150: the L match picked with ideal and with real parts, on the recorded sweeps.

Prints the table of ``design/openems_150_real_part_search_2026-12-25.md`` from
the fixtures under ``kicad_mcp/tests/fixtures/openems_*``. No solve.

    python kicad_mcp/scripts/real_part_match_3394/pick_table_150.py
"""
from __future__ import annotations

import json
from pathlib import Path

from silkrein.em.openems.ifa_lumped_match import emit_refusal, lumped_match_block

FIX = Path(__file__).resolve().parents[2] / "tests" / "fixtures"
STACK = (4.4, 1.0)      # the study's reference: pads over 1.0 mm FR4


def cases():
    for p in sorted(FIX.glob("openems_*/*.ifa_result.json")):
        r = json.loads(p.read_text())
        r = r.get("result", r)
        lm = r.get("lumped_match") or {}
        if lm.get("band_hz"):
            yield (f"{p.parent.name[8:]}/{p.name.split('.')[0]}", r["best"]["resonance"],
                   {k: lm[k] for k in ("f0_hz", "band_hz", "bar_db")})
    for p in sorted((FIX / "openems_82").glob("r9_*.json")):
        b = json.loads(p.read_text())
        g = b["gate_sweep"]
        yield (f"82/{p.stem} (gate sweep)",
               {"band_trace": {"f_hz": g["freq_hz"], "re_z_ohm": g["re"], "im_z_ohm": g["im"]}},
               {"f0_hz": b["f0_hz"], "band_hz": b["band_hz"],
                "bar_db": b["thresholds"]["s11_max_db"]})


def _grade(d: dict) -> str:
    return f"{d['covered_frac'] * 100:.1f} / {d['worst_db']:.2f}"


def _parts(block: dict) -> str:
    return " + ".join(e["label"] for e in block["elements"])


def main() -> None:
    print("| board | bare | ideal pick | graded ideal | graded real | real pick | graded ideal "
          "| graded real | delivered | parts keep dB | ΔZ(f0) Ω | emit, ideal → real |")
    print("|" + "---|" * 12)
    for name, res, ask in cases():
        old = lumped_match_block(res, **ask)
        new = lumped_match_block(res, parts_model="typical_0402", stack=STACK, **ask)
        if not old.get("ok"):
            continue
        rp, got = new["real_part"], new["matched"]["delivered"]
        emits = ["off" if emit_refusal(b) else "on" for b in (old, new)]
        print("| " + " | ".join([
            name, _grade(new["bare"]), _parts(old), _grade(rp["ideal_pick"]["ideal"]),
            _grade(rp["ideal_pick"]["typical"]), _parts(new), _grade(rp["ideal"]),
            _grade(rp["typical"]), _grade(got), f"{got['loss_db_max_in_band']:.2f}",
            f"{rp['z_error_ohm']:.1f}", " → ".join(emits)]) + " |")


if __name__ == "__main__":
    main()
