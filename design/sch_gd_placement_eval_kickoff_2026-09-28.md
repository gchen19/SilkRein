# sch_gd placement & evaluation — kickoff for the next session (2026-09-28)

Successor to `design/sch_gd_root_causes_kickoff_2026-09-19.md` (SR-1673). Between
2026-09-23 and 09-28 one session ran three measurement lanes under epic **SR-1640**
(root causes) and **SR-1555** (VLM-in-the-loop): **SR-1718** (factorial census),
**SR-1735** (placement search), **SR-1743** (a preference model fitted to blind judges,
ending in a **pre-registered** test). This note gives the verified results, what is on
main, where everything lives, and the lanes that remain, ranked.

Every number below is committed data on the branches named in §3. Re-check the live
state first (§7): four agents work adjacent code.

---

## 0. State (verified 2026-09-28, main @ `c8aee5b0`)

| item | state |
|---|---|
| SR-1640 lanes SR-1634 SR-1636 SR-1637 SR-1638 SR-1651 SR-1705 SR-1699 | **all MERGED to main** (09-27/28), each **opt-in / default off** except SR-1651, SR-1705 and SR-1699 (default-path fixes) |
| SR-1742 (a 180° part draws its field text across its own body) | **MERGED** `c8aee5b0` — found by SR-1735's search; `--no-180` is no longer needed |
| SR-1718 factorial census | OPEN, measured; branch unmerged |
| SR-1735 placement search | OPEN, measured (4 rounds); branch unmerged |
| SR-1743 preference model | OPEN, measured (6 rounds incl. pre-registered round 6); branch unmerged |
| SR-1635 placement (orientation / pin sides as variables) | OPEN, **unowned** — still the biggest unaddressed root cause |
| SR-1646 / SR-1647 / SR-1648 router + wire-vs-label | OPEN, unowned |
| PR SR-1765 (SR-1367 annotation stack), PR SR-1764 (SR-864 docs) | open, not from this arc |

The three experiment branches are **29–32 commits behind main** and carry an
experiment-only hook in `glue._run_once` (`_oracle_poses`, 3 lines, absent ⇒
byte-identical). Nothing from them is on main.

---

## 1. What was measured

### SR-1718 — which root cause dominates (101 fixtures × 28 cells)
`design/sch_gd_1718_factorial_census_2026-09-23.md` on `feat/1718-…`.
* **Hygiene is load-bearing:** turning `wire_hygiene` off is better 155 / worse 393
  paired cells, L* +407. It is the crossing resolver.
* **Maze router is neutral** on the lex (242/210) and adds ~3.1 k bends.
* **Placement dominates on IC sheets.** A hand placement pushed through the *generic*
  pipeline, judged blind against what ships: sheets with more than 7 parts go to the
  hand placement **9 / 0**; small sheets go to rec 14 / 4.
* The production lex agreed with the judges on 10 of 17 decided pairs — chance.

### SR-1735 — a lex-driven placement search
`design/sch_gd_1735_placement_search_2026-09-23.md` on `feat/1735-…`.
Coordinate descent over per-part rotation / mirror + grid moves, actuated through
`_oracle_poses`, 27 fixtures with more than 7 parts. The lex improved hugely (0
lethals); **the judges preferred rec** (7/11, then 9/17). The search found **SR-1742** —
KiCad flips field justification at 180°, and every lens modelled the unflipped box.

### SR-1743 — a preference model fitted to blind judgments
`design/sch_gd_1743_preference_model_2026-09-27.md` and
`design/sch_gd_1743_round6_preregistration_2026-09-28.md` on `feat/1743-…`.
* **Data:** 335 judged sheet pairs, 87 fixtures, two blind judges each (the second
  mirrored). The SR-1548 ledger's deleted sheets were re-emitted at `549e19e5` and kept
  only on an exact sha1 match.
* **Model:** L2 logistic regression on feature differences. The features that carry it
  are **text measured on KiCad's own ink** (`kicad-cli sch export svg -e`): field over
  wire, text over text, field/label over a body. Geometry adds body overlap, parts on
  foreign pin stubs, scatter and out-of-frame ink.
* **Held-out agreement:** 0.72–0.73 on the first 176 pairs. With the adversarial rounds
  added (236 decided pairs) it is 0.61–0.64, against the production lens's 0.59.
  **Paired McNemar vs the lens: p = 0.14–0.51 — the edge is NOT established.**
  (An external review, issue comment 5863943950, caught an overstatement of mine
  here; the correction is posted.)

**Search rounds** (27 large fixtures; judges, searched / rec):

| round | cost | searched / rec |
|---|---|---|
| SR-1735 s1 | lex | 7 / 11 |
| SR-1735 s2 | lex, no 180° | 9 / 17 |
| 3 | model v1 | 10 / 14 |
| 4 | model v2 AND production HARD/SOFT not worse | **14 / 8** |
| 5 | model v3 (includes the lens tiers) + guard | 8 / 16 — round 4 did not replicate |

**Round 6 — pre-registered** (design `77aa8972`, analysis script `576bada8`, both
committed before any verdict; result `60f7b632`). Sealed set = the 74 never-searched
fixtures (**small, 2–7 parts**). Model v4 = svg+geo only, fitted on 193 pairs with the
sealed fixtures excluded. Three blind judges.

```
searched vs rec: W=15 L=59 T=0 (unanimous 68/74); one-sided sign p = 1.0
null     vs rec: W=8  L=66
attribution (searched-not-null vs null-not-searched): 9 / 2, p = 0.065
control: 2 false preferences in 24 identical-pair votes
```

**Primary not supported; adoption rejected.**

---

## 2. What it means

1. **Every search optimised into its ruler's blind spot.** The lex → text piles and
   SR-1742. Model v1 → scatter and overlapping bodies (v1 scored 0.42 on its own search
   output). v3 → sheets that fooled the model *and* the lens (0.45 / 0.34). A
   conjunction of rulers helps only if they are independent.
2. **Search from the generic seed cannot beat rec on small sheets.** Its seed has
   templates and placement levers off, and SR-1718 measured rec over that seed at 123/18.
   Local moves do not recover what the Layer-2 templates give.
3. **Untested, and still the real question: large IC sheets**, where SR-1718 found
   placement dominates. All 27 large corpus fixtures are contaminated by five rounds,
   so there is no fresh set to test on.
4. The blind two-judge protocol is sound. Identical pairs draw 0/12 and 2/24 false
   preferences, and judges agree with each other 0.86. **Any placement change must be
   gated by it — never by the lex alone.**

---

## 3. Where things live

| what | where |
|---|---|
| census harness + data | `feat/1718-…`: `experiments/factorial_1718/` (`census.py`, `analyze.py`, `judge_pairs.py`, `data/cells.jsonl`) |
| `_oracle_poses` actuator | `kicad_mcp/authoring/sch_gd/oracle_pose.py` + 3 lines in `glue._run_once` (on all three branches) |
| search | `feat/1743-…`: `experiments/placement_search_1735/search.py` — `--order v1|v2|m1|m2`, `--no-180`, `SEARCH_MODEL=<json>`, writes `model_sha256` per row |
| blind pairs + judging | `judge_1735.py` (pairs), `judge_r6.py` (all fixtures, arms + identical controls, batches of 40), `analyze_r6.py` (sign test, attribution, gates) |
| preference model | `experiments/preference_1743/`: `features.py`, `dataset.py` (`build` / `features`), `fit.py`, `fit_sealed.py`, `blind_mix.py`; `data/pairs.jsonl`, `sheet_features_v2.jsonl`, `model_v1..v4*.json`, `model_null.json`, `judges_*/` |
| judged sheets | content-addressed `experiments/preference_1743/data/sheet_store/<sha1>.kicad_sch` — **gitignored, local to this box**; `dataset.py build` rebuilds it by rescanning every checkout |
| renders | `kicad_mcp/renders/schematic/2026-09-2{3,7,8}/17{18,35,43}-*` in each worktree (gitignored) |
| worktrees on this box | `~/SilkRoute-worktrees/1718-factorial`, `1735-placement-search`, `1743-preference` |

---

## 4. The judging protocol (reuse it as-is)

* Side-by-side composite per pair, arms in a seeded random order, never named. A
  mirrored copy (`*_m.png`) goes to one judge.
* Judges are `general-purpose` subagents with the fixed prompt (misleading
  connectivity > illegible text > flow/scatter; "tie if no real difference"). **Each
  judge writes its JSON to a file** — hand transcription produced a wrong letter once.
* **At most 40 images per judge** (≈ 100 k tokens). Three judges per batch; the
  majority decides.
* Shuffle in rec-vs-rec **identical** pairs as a control, and resolve letters through
  `key.json` (the mirrored judge's letters are flipped).
* Pre-register any adoption test: design + analysis script committed before a verdict
  is read.

---

## 5. Next lanes, ranked

1. **A fresh, sealed large-sheet test set.** The IC-sheet question is the one that
   matters and it has no clean fixtures. Carve 20–30 new sheets with more than 8 parts
   from real designs never used here — `solar_charger/` (115 parts; sheets
   `charger_and_usb_pd`, `eink_touch_display`, `mcu_touch_display`) is the obvious
   source. Those are hand-drawn sheets, not specs: derive each fixture's spec with
   `authoring/sch_extractor.extract_spec`, check netlist parity of an emit against the
   original, and seal the set before anyone reads a render. As a bonus, the originals
   are human references for the judges. Without this, no placement
   result on IC sheets is trustworthy.
2. **SR-1635 inside the pipeline, not after it.** Placement search *after* the pipeline
   loses the templates (round 6). The lever is orientation and pin-side as variables of
   the placer itself — multi-pin mirror/rotate in `orient.choose_orientations`, which
   today rotates 2-pin parts only — so templates and placement cooperate. Gate it with
   the §4 protocol on the sealed set from lane 1.
3. **Seed the search from rec** (the untested arm). Requires deciding what moves are
   legal for template-owned parts: moving one breaks the wires the template drew. Either
   restrict moves to parts no template owns, or re-run the template after the move.
   Smaller than lane 2 and answers "can local moves improve what ships?".
4. **Router / label defects the judges keep naming** regardless of placement: loops
   outside the frame, long detours, series-looking cap chains → SR-1646 (pin-facing
   escape leg), SR-1647 (gap-midpoint detours), SR-1648 (wire-vs-label by net role).
   Measurable with the census harness plus judges.
5. **The preference model only if it earns it.** Its edge over the lens is not
   significant. Before more investment: the features the judges keep naming (collinear
   2-pin chains, symbol orientation vs signal flow, frame loops); report McNemar vs the
   lens, never overlapping CIs; do not put lens tiers in a model that a lens-guarded
   search optimises.
6. **Housekeeping:** decide whether `_oracle_poses` + the harnesses go to main (as an
   experiment-only module) or stay on branches; rebase the branch you continue on onto
   main (SR-1742 is there — drop `--no-180`).

---

## 6. Traps this arc paid for

1. **A worktree's `.venv` is a symlink to main's**, so a script by path imports main's
   code. Run with `PYTHONPATH=<wt>/kicad_mcp` and assert `kicad_mcp.__path__`.
2. **`pgrep -f <pattern>` in a wait loop matches the loop itself** and never exits.
   Bracket a character (`runs_[m]3`).
3. **kicad-cli's SVG writes every string twice** with an identical box; dedupe it, or
   every string overlaps itself.
4. **Pool body items are named by lib_id, not by reference.** Attribute ownership by uuid
   prefix (`<symbol uuid>/pinstub/n`).
5. **`emit_cache` hashes combo values**, so a dict-valued combo fails. Call `_run_once`
   directly.
6. **One pose per reference cannot place multi-unit symbols** (op-amp power units,
   ltm4644). `read_poses` raises `MultiUnitSheet`; opamp_buffer was round 6's only gate
   failure.
7. **A cached path into another session's worktree goes stale** — that worktree got
   deleted mid-run. The sheet store is content-addressed for that reason.
8. **`claim.py --adopt` refuses while your own worktree has untracked files** (pilot
   files, logs). Commit them or gitignore `*.log`; don't `--force`.
9. **`gh` active account flips** when another session switches it (SR-1316):
   `gh auth switch --user gchen19`.
10. **Report paired tests, not overlapping CIs**, and re-check that a headline number
    comes from the current fit.

---

## 7. First hour

```bash
cd ~/SilkRoute && git fetch origin
gh issue view 1743 --comments | tail -60          # the review + round-6 result
gh pr list --state open --search "sch_gd"          # who is working adjacent code
python .github/claim.py status
git log origin/main --oneline -15 -- kicad_mcp/kicad_mcp/authoring/sch_gd
# lane 1: list candidate large sheets you have NOT seen rendered
ls solar_charger/*.kicad_sch
```
