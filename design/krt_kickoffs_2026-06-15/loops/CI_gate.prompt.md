# RALPH LOOP — Item CI: local validation gate for KRT (this machine)

Every iteration, FIRST read (your memory + rules):
1. `…/krt_kickoffs_2026-06-15/loops/_SHARED.md`
2. `…/krt_kickoffs_2026-06-15/06_local_ci_gate.md` (your spec — authority)
3. `loops/LEDGER.md` row **CI**, and recent `git log` on silkroute.

Then shared setup (§1) and continue CI's plan. Stand up a deterministic
one-command gate:
1. `scripts/ci_local.sh` (in the KRT submodule): create venv if missing, build the
   router, run `pytest tests/ -q`, then a **fast corpus loop** on a fixed board set
   (interf_u + sonde_u + flat_hierarchy: route → repair passes → check_drc +
   check_connected + check_orphan_stubs; assert 0 DRC / fully-connected / orphans
   within budget). Exit non-zero on any failure. No network.
2. Tiers: `--fast` (unit + interf_u only, target ~30 s **but see SLOW BOX, §2 —
   give generous timeouts**) and `--full` (adds the kit single-ended floor check).
   One-line PASS/FAIL summary.
3. `.github/workflows/krt-ci.yml`: ubuntu runner, Python+Rust, `build_router.py
   --from-source`, run `scripts/ci_local.sh --fast` (cache cargo).
4. Document running it locally (`act` or `scripts/ci_local.sh` directly) + a
   `pre-push` hook that runs `--fast`.

The kit full route is >180 s here — gate the kit floor behind `--full` with a
generous timeout; keep `--fast` deterministic. The floor-assert: `--full` fails if
kit single-ended drops below the current shipped floor (184, or A1's higher number
once landed — read the ledger for the live floor).

**DONE** (spec §DONE): `scripts/ci_local.sh --fast` exits **0** on current
silkroute HEAD and **non-zero** when you deliberately break a test (verify BOTH);
the workflow file exists and runs the same script (validate with `act` locally, or
note Actions is not enabled); `--full` enforces the kit floor.
**STOP:** if Actions can't run on this self-hosted box, ship `ci_local.sh` + the
pre-push hook and leave the workflow file for a future hosted runner — don't block
on infra. → finish flow (_SHARED §5), ledger+doc, promise.

When DONE or honest STOP is recorded per _SHARED §5/§6:
<promise>CI LOOP COMPLETE</promise>
