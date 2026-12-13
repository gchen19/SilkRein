"""SR-3598 — for every base sheet x defect kind, list the injections the oracle accepts.

usage (repo root): PYTHONPATH=kicad_mcp kicad_mcp/.venv/bin/python experiments/human_anchor_sch3_3598/search.py
       [FIXTURE ...] [--kinds k1,k2]

Emits each base fixture's golden sheet (golden.emit_fixed under its recorded combo; refuses unless the
canonical form equals the committed golden), then runs every generator in inject.GENERATORS over it and
keeps the candidates `inject.verdict` accepts. Writes STORE/work/clean/<fixture>.kicad_sch and
STORE/work/candidates.json ({fixture: {kind: [{"ops": [...], "tier": t, "new": [...]}, ...]}}).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
STORE = Path.home() / "silkroute-eval-data/sch_ballot3_3598"
G = HERE.parents[1] / "kicad_mcp/tests/goldens/sch_gd_emit"

# Nine clean sheets searched for every kind (no lethal/hard in the shipped frame under diagnose), chosen for variety:
BASES = {
    "common_source_amp": "analog, discrete MOSFET stage",
    "opamp_sallen_key": "analog, op-amp filter",
    "mcu_quad_decoupling": "MCU + decoupling caps",
    "crystal_load_caps": "MCU + crystal and load caps",
    "debug_header_cortex10": "connector header (SWD)",
    "usb_front_end_c": "connector (USB-C) + ESD + MCU",
    "ldo_3v3_board": "power: LDO with headers",
    "flasher_astable": "mixed: two-transistor astable with LEDs",
    "i2c_bidir_ports": "bus: I2C pull-ups and level ports (added: a third label_over_label carrier)",
}
# Searched for label_over_label ONLY (`search.py debug_header_bdm26 --kinds label_over_label`): once
# same-text covers are skipped (select_pairs.same_text_cover), usb_front_end_c has no such candidate left.
LABEL_ONLY = {"debug_header_bdm26": "connector header (BDM-26), many labels"}
MAX_KEEP = 60


def clean_text(fx: str) -> str:
    from kicad_mcp.authoring.sch_gd.verification import golden as gh
    combo = json.loads((G / f"{fx}.combo.json").read_text())["combo"]
    txt = gh.emit_fixed(fx, combo)
    if gh.canonicalize(txt) != (G / f"{fx}.canon.sch").read_text():
        raise SystemExit(f"{fx}: emit is not the committed golden")
    return txt


def spec_of(fx: str):
    from kicad_mcp.authoring.sch_gd.verification import golden as gh
    from silkroute.parts.authoring.pcb.spec_parse import parse_spec
    return parse_spec(gh.load_spec(fx), strict=False)


def main():
    import kicad_mcp
    print("kicad_mcp from", kicad_mcp.__path__[0])
    import inject
    out = {}
    (STORE / "work/clean").mkdir(parents=True, exist_ok=True)
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("fixtures", nargs="*")
    ap.add_argument("--kinds", help="comma list; default every generator (merged into candidates.json)")
    a = ap.parse_args()
    kinds = a.kinds.split(",") if a.kinds else list(inject.GENERATORS)
    path = STORE / "work/candidates.json"
    out = json.loads(path.read_text()) if path.exists() else {}
    for fx in (a.fixtures or BASES):
        txt = clean_text(fx)
        (STORE / f"work/clean/{fx}.kicad_sch").write_text(txt)
        spec = spec_of(fx)
        base = inject.violations(txt, spec)
        bad = [v for v in base if v["tier"] in ("lethal", "hard")]
        if bad:
            raise SystemExit(f"{fx}: not clean: {[v['kind'] for v in bad]}")
        sheet = inject.Sheet(txt)
        out.setdefault(fx, {})
        for kind in kinds:
            gen = inject.GENERATORS[kind]
            keep, n = [], 0
            for op in gen(sheet):
                n += 1
                op = {k: v for k, v in op.items() if not k.startswith("_")}
                try:
                    t2 = inject.apply_ops(txt, [op], tag=fx)
                    new = inject.new_violations(base, inject.violations(t2, spec))
                except Exception as e:  # noqa: BLE001 — a candidate the scorer cannot read is just not kept
                    print(f"  {fx} {kind}: candidate failed: {e!r}")
                    continue
                ok, tier = inject.verdict(new, kind)
                if ok:
                    keep.append({"ops": [op], "tier": tier,
                                 "new": sorted(f"{v['tier']}:{v['kind']}" for v in new)})
                    if len(keep) >= MAX_KEEP:
                        break
            out[fx][kind] = keep
            print(f"{fx:24s} {kind:32s} tried {n:5d} kept {len(keep)}", flush=True)
        path.write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
