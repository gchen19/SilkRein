# DRAFT — Freerouting upstream issue (bq6 shape-tree crash)

Target: https://github.com/freerouting/freerouting/issues
Status: DRAFT for review — not submitted. Search existing issues for
`PolylineTrace.normalize` / `max normalization depth` / `ShapeSearchTree`
before filing; add as a comment if a matching report exists.
Repro artifacts: `kicad_mcp/scratch/fr_bq6_repro/` (`bq6.dsn`, `bq6_pad5.dsn`,
`freerouting_pad5_hang.head.log`, README).

⚠ Before submitting: (1) attach the two DSNs (`bq6.dsn`, `bq6_pad5.dsn`) and,
ideally, a snippet of `freerouting.log`; (2) trim this repo-specific framing —
maintainers want the minimal repro, not our pipeline story; (3) re-confirm the
DEBUG log line is reachable in a stock build (we run the plugin jar, which logs
at DEBUG to the file under `--user_data_path`).

---

## Title
Router hangs in a non-terminating `PolylineTrace.normalize` loop on one net when clearances are raised ~5 µm — same board routes fine unbumped [2.2.4]

## Environment
- Freerouting **2.2.4** (build-date 2026-05-13), the KiCad 10 plugin jar
- JDK **25** (Temurin), Linux x86-64
- Invocation (headless CLI): `java -jar freerouting-2.2.4.jar -de board.dsn -do board.ses --user_data_path=<dir> -host kicad-mcp -mt 1 -mp 25`

## Summary
On a 6-layer board, the autorouter routes the exported DSN as-is, but **hangs**
(never completes auto-router pass #1, never writes `.ses`) when every plain
`(clearance N)` value in the *same* DSN is raised by ~5 µm. The geometry is
otherwise identical — only the netclass clearance numbers change. It gets stuck
in a **non-terminating trace-normalization loop on a single net**: the log fills
with `PolylineTrace.normalize: max normalization depth (16) reached … on net 4`
indefinitely, the internal trace counter runs into the **millions**, and the
process must be killed.

This makes a small clearance margin — which a host adds so routed copper lands
inside the netclass clearance after the router's internal rounding — push the
router into a hang instead of merely constraining the route.

## Steps to reproduce
1. Route the attached `bq6.dsn` as-is:
   `java -jar freerouting-2.2.4.jar -de bq6.dsn -do bq6.ses --user_data_path=/tmp/fr -host x -mt 1 -mp 25`
   → **routes**, writes `bq6.ses`, leaves ~9–12 nets unrouted, `rc=0`, ~10 s.
2. Route `bq6_pad5.dsn` — byte-identical to `bq6.dsn` except every plain
   `(clearance N)` is `N + 5` (µm; the DSN is in `(unit um)`):
   → **hangs**. After `Starting routing … on 1 thread`, pass #1 never completes;
   `freerouting.log` floods with the `max normalization depth (16) reached on
   net 4` line (≈86 k such lines in 300 s, trace ids SR-200 → ~#2.9 M). No `.ses`.

Deterministic: the +5 µm DSN fails (hang or, via a host harness that caps the
route, an SES-less `rc != 0`) every run; the unbumped DSN routes every run.
Single thread (`-mt 1`) — not a multi-thread race.

## Expected
Route the (very slightly looser) board, or terminate normalization and move on —
not loop forever generating millions of degenerate traces on one net.

## Observed log (+5 µm DSN)
Onset (~1.2 s after routing starts), then the same line forever:
```
... INFO   [..] Starting routing of 'bq6_pad5' on 1 thread...
... DEBUG  ShapeSearchTree45Degree.complete_shape: non-IntOctagon contained shape, using bounding octagon approximation   (×8)
... DEBUG  PolylineTrace.normalize: max normalization depth (16) reached for trace SR-200 on net 4 — stopping recursion, trace kept as-is.
... DEBUG  PolylineTrace.normalize: max normalization depth (16) reached for trace SR-234 on net 4 — stopping recursion, trace kept as-is.
   … (repeats unbounded; trace id climbs to ~#2,932,000 by the 300 s kill) …
```
86,240 of 86,353 log lines are this one message; **all on net 4**; no
`Auto-router pass #1 … completed` line is ever reached.

## Notes / scoping
- It's a hang/livelock in trace normalization, not a parse error: the unbumped
  DSN (identical topology) routes fine, so the trigger is the clearance values,
  not the netlist/shapes themselves.
- The `non-IntOctagon contained shape, using bounding octagon approximation`
  lines from `ShapeSearchTree45Degree.complete_shape` immediately precede the
  runaway — the +5 µm clearance appears to produce a shape the 45° search tree
  can only bound-approximate, which then feeds the normalization that never
  converges.
- FR **2.1.0** routes *both* DSNs without hanging → looks like a 2.2.x
  regression.
- A second, separate failure (a larger 115-part board that times out / throws
  `InteractiveActionThread.run(InteractiveActionThread.java:274)`) will be filed
  separately once reduced; this issue is only the deterministic clearance-margin
  hang.
