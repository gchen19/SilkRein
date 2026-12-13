"""Re-record the L6 legibility floor baseline (SR-878).

Measures every ENROLLED fixture (the keys already in
``tests/goldens/sch_gd_emit/legibility_floor_baseline.json``) through the gate's
own function — ``legibility_measure(load_spec(fx), <shipped combo>)`` — at the
combo the auto-selector ships (``tests/goldens/sch_gd_emit/<fx>.combo.json``,
the frame ``test_legibility_floor.py`` derives at test time), and rewrites the
baseline with counts only. Never take numbers from a lever sweep's rows
(feedback: regen_goldens_from_the_gate_not_the_sweep).

Ratchet discipline: a re-record is only legitimate when the ratchet test told
you to lower an entry, or a selection regen moved a fixture's shipped combo.
Any entry whose (lethal, hard, soft) tier RISES is refused unless
``--bless-up fx1,fx2`` names it — and a blessed rise still needs a render and
a named cause in the PR (issue SR-878's acceptance bar).

``--hold fx1,fx2`` is the THIRD answer, and SR-1429 is why it exists. A fixture
whose rise is a DECLARED red owned by another lane (``bus_with_third_consumer``
→ SR-1274, entered in ``.github/ci_deselect.py`` with "deliberately NOT
re-baselined") blocked every re-record of this file: the rise refuses the write,
and the only escape was ``--bless-up``, which writes the raised numbers in and
hides exactly the defect the ledger is keeping visible. ``--hold`` measures the
fixture and prints its delta like any other, then keeps the COMMITTED entry —
so the declared red stays declared and the unrelated improvements can still
ratchet down. It neither raises a baseline nor hides a defect; use it only for a
rise that is already declared somewhere, and say where in the PR.

Usage (from ``kicad_mcp/``):
    .venv/bin/python scripts/gen_legib_baseline.py [--bless-up fx1,fx2] [--hold fx1,fx2]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd.verification.legibility_floor import (  # noqa: E402
    legibility_measure, legibility_total, tier_lex)

GOLDEN_DIR = Path(__file__).resolve().parents[1] / "tests/goldens/sch_gd_emit"
BASELINE_PATH = GOLDEN_DIR / "legibility_floor_baseline.json"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bless-up", default="",
                    help="comma-separated fixtures allowed to RAISE their tier "
                         "(each needs a render + named cause in the PR)")
    ap.add_argument("--hold", default="",
                    help="comma-separated fixtures whose COMMITTED entry is kept "
                         "verbatim — for a rise that is a declared red owned by "
                         "another lane (name the declaration in the PR)")
    args = ap.parse_args()
    bless = {fx for fx in args.bless_up.split(",") if fx}
    held = {fx for fx in args.hold.split(",") if fx}
    if bless & held:
        print(f"--bless-up and --hold name the same fixture(s): "
              f"{', '.join(sorted(bless & held))} — pick one")
        return 2
    unknown = (bless | held) - set(json.loads(BASELINE_PATH.read_text()))
    if unknown:
        print(f"not enrolled in the baseline: {', '.join(sorted(unknown))}")
        return 2

    old = json.loads(BASELINE_PATH.read_text())
    new: dict[str, dict] = {}
    failed, rose = [], []
    for fx in sorted(old):
        combo = json.loads((GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
        ok, counts = legibility_measure(load_spec(fx), combo)
        if not ok:
            failed.append(fx)
            print(f"{fx:34} EMIT FAILED — keeping old entry", flush=True)
            new[fx] = old[fx]
            continue
        was, now = tier_lex(old[fx]["counts"]), tier_lex(counts)
        mark = "=" if now == was else ("^" if now > was else "v")
        note = "  HELD (committed entry kept)" if fx in held else ""
        print(f"{fx:34} {was} {mark} {now}  {counts}{note}", flush=True)
        if fx in held:
            new[fx] = old[fx]
            continue
        if now > was and fx not in bless:
            rose.append(fx)
        new[fx] = {"counts": counts, "total": legibility_total(counts)}
        # SR-1870: carry forward any ``note_*`` the entry already carries. A
        # blessed rise has to say WHY in the file itself (the SR-878 bar asks for
        # a named cause, and a cause recorded only in a PR body is gone by the
        # next regen) — before this, the rewrite dropped every key but
        # counts/total, so the justification could not survive one re-record.
        # Same convention as tests/goldens/demo_regen/baseline.json's note_NNNN.
        new[fx].update({k: v for k, v in old[fx].items()
                        if k.startswith("note_")})

    if rose:
        print(f"\nREFUSED — tier rose without --bless-up on: {', '.join(rose)}. "
              f"That is a regression to fix, not a baseline to raise.")
        return 1
    if failed:
        print(f"\nWARNING — emit failed on: {', '.join(failed)} (old entries kept)")
    if held:
        print(f"HELD — committed entries kept verbatim for: {', '.join(sorted(held))}")
    BASELINE_PATH.write_text(json.dumps(new, indent=1, sort_keys=True) + "\n")
    print(f"\nwrote {BASELINE_PATH} ({len(new)} fixtures)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
