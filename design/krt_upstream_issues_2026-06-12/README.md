# Status: NOT filed upstream — fixed in the fork instead (2026-06-12)

Decision (user): don't open issues against `drandyhaas/KiCadRoutingTools` (a
solo maintainer) — make the changes in our fork `gchen19/KiCadRoutingTools`.

These two drafts were written before that decision and are kept as the
root-cause analysis record. What happened to each:

- **`02_new_issue_via_clearance.md` — FIXED in the fork.** Deeper investigation
  found the true root cause was not via-obstacle sizing but that the parser
  *silently dropped user-locked copper* (the `(locked yes)` token broke the
  strict regex). Fixed on branch `silkroute` (commit cc96f8e):
  locked tracks/vias now parse and act as obstacles. The large foreign-via
  clearance violations are gone and routability improved (bench: 4 → 3
  unconnected). See `../autorouter_bench_krt_2026-06-12.md` §"Fork fix".

- **`01_comment_on_issue_70.md` — NOT actioned.** This is the SR-70 sub-cell
  quantization class. We did NOT fix it: a blunt floor→ceil over-blocks
  fine-pitch corridors and would break routability, and SR-70 is already open
  upstream with the maintainer's own plan. Left alone by design. It does not
  affect our `diagnose_routability` use (we discard routed copper).
