#!/usr/bin/env python3
"""SR-1548 — what the ink-overlap ruler does to the SELECTOR's pick.

For each fixture: the recorded combo (the OFF pick, from ``<fx>.combo.json`` — the
selector's own answer today, re-derived by the goldens) against the combo the
selector picks with ``scoring.SELECTOR_INK_RULER`` ON. Both emits are then scored in
BOTH frames, so a moved pick can be read as "better/worse by the new ruler" and
"better/worse by what ships".

One process per fixture (``--fixture``) so a hung or pathological selection costs one
row, and so the ON arm cannot inherit OFF's memo caches. Rows are JSONL, flushed as
they land::

    python scripts/probe_1548_flip.py --fixture lm2662 --out rows.jsonl
    python scripts/probe_1548_flip.py --list guard11        # the fixture names
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
for p in (str(PKG), str(HERE), str(PKG / "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

#: The ten fixtures where SR-1548's baseline judges prefer `{}` over the pick
#: (design/sch_gd_1548_vlm_baseline_2026-09-14.md) — what the flip must shrink.
JUDGE_PREFERS_EMPTY = ("signal_bus_crossing", "bjt_current_mirror", "i2c_bidir_ports",
                       "t_filter", "mcu_dec_bank", "mosfet_high_side_switch",
                       "opamp_sallen_key", "push_pull_output", "qspi_flash_quad",
                       "tps7h4012")
#: The picks SR-1548's body records the naive flip moving to worse sheets.
KNOWN_MOVERS = ("regulator_with_fb_and_indicator", "same_net_doubled_wire", "lm2662")
#: SR-126's eleven (the guard's measured set).
GUARD_11 = ("back_to_back_fet", "bjt_current_mirror", "current_source",
            "dual_ic_star_ground", "led_bank4", "max38641", "mcu_dec_bank",
            "mcu_decoupling_congestion", "mosfet_high_side_switch",
            "same_net_doubled_wire", "tps59124")

SETS = {"judge_empty": JUDGE_PREFERS_EMPTY, "movers": KNOWN_MOVERS, "guard11": GUARD_11}


def _lex(sch_text: str, spec, *, ruler: bool) -> list:
    """Score a serialized emit under the pinned frame (``ruler=False``) or the
    production/adopted one (``ruler=True``)."""
    import tempfile

    from kicad_mcp.authoring.sch.boundary_score import score_schematic
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "s.kicad_sch"
        p.write_text(sch_text)
        kw = ({} if ruler else
              {"detect_ink_overlaps": False, "detect_text_eclipse": False,
               "detect_overlay_short": False})
        return list(score_schematic(p, spec=spec, **kw).lex_tuple())


#: Which half of the adopted ruler an arm turns on. ``full`` is the switch;
#: the single-detector arms say WHICH detector moves a pick (SR-1548: the full flip
#: drops ``port_labels`` on 5 of 7 movers, so the label-priced half is the suspect).
ARMS = {
    "full": {"detect_ink_overlaps": True, "detect_text_eclipse": True,
             "detect_overlay_short": True},
    "ink": {"detect_ink_overlaps": True, "detect_text_eclipse": False,
            "detect_overlay_short": False},
    "eclipse": {"detect_ink_overlaps": False, "detect_text_eclipse": True,
                "detect_overlay_short": False},
    "overlay": {"detect_ink_overlaps": False, "detect_text_eclipse": False,
                "detect_overlay_short": True},
}


def _pin_arm(scoring, arm: str) -> None:
    """Make ``selection_lens_kwargs`` answer for ``arm`` instead of the switch, so
    one detector can be measured without six edits."""
    flags = ARMS[arm]

    def _kwargs(*, overlay_short=None):
        kw = dict(flags)
        if overlay_short is not None:
            kw["detect_overlay_short"] = overlay_short
        return kw

    scoring.selection_lens_kwargs = _kwargs
    for mod in ("registry", "glue"):
        m = __import__(f"kicad_mcp.authoring.sch_gd.{mod}", fromlist=[mod])
        if hasattr(m, "selection_lens_kwargs"):
            m.selection_lens_kwargs = _kwargs


def run_one(fixture: str, arm: str = "full") -> dict:
    from kicad_mcp.authoring.sch_gd import scoring
    from kicad_mcp.authoring.sch_gd.verification.golden import (
        GOLDEN_DIR,
        emit_fixed,
        load_spec,
        select_combo,
    )
    row: dict = {"fixture": fixture, "arm": arm}
    spec = load_spec(fixture)
    recorded = json.loads((GOLDEN_DIR / f"{fixture}.combo.json").read_text())["combo"]
    row["off_combo"] = recorded
    t0 = time.time()
    if arm == "full":
        scoring.SELECTOR_INK_RULER = True
    else:
        _pin_arm(scoring, arm)
    try:
        row["on_combo"] = select_combo(fixture)
    finally:
        scoring.SELECTOR_INK_RULER = False
    row["select_secs"] = round(time.time() - t0, 1)
    row["moved"] = row["on_combo"] != recorded
    off_sch, on_sch = emit_fixed(fixture, recorded), emit_fixed(fixture, row["on_combo"])
    row["byte_identical"] = off_sch == on_sch
    for side, txt in (("off", off_sch), ("on", on_sch)):   # not `arm` — that is the flag set
        row[f"{side}_lex_pinned"] = _lex(txt, spec, ruler=False)
        row[f"{side}_lex_ruler"] = _lex(txt, spec, ruler=True)
    return row


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixture")
    ap.add_argument("--arm", choices=list(ARMS), default="full")
    ap.add_argument("--out")
    ap.add_argument("--list", choices=[*SETS, "all"])
    a = ap.parse_args(argv)
    if a.list:
        if a.list == "all":
            from kicad_mcp.authoring.sch_gd.verification.golden import (
                GOLDEN_DIR,
                list_fixtures,
            )
            routine = set(list_fixtures())
            names = sorted(p.name[:-len(".combo.json")]
                           for p in GOLDEN_DIR.glob("*.combo.json"))
            print("\n".join(n for n in names if n in routine))
        else:
            print("\n".join(dict.fromkeys(SETS[a.list])))
        return 0
    if not a.fixture:
        ap.error("--fixture or --list")
    try:
        row = run_one(a.fixture, a.arm)
    except Exception as e:  # noqa: BLE001 — one fixture's crash is one row
        row = {"fixture": a.fixture, "arm": a.arm, "error": f"{type(e).__name__}: {e}"}
    line = json.dumps(row, default=str)
    print(line, flush=True)
    if a.out:
        with open(a.out, "a") as fh:
            fh.write(line + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
