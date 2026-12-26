# How the agents worked: independent assessment

I read all 69 transcripts. They cut long commands and results short, so "not shown" is not proof. Numbers in brackets are process ids. My blind grades were fixed first: all 69 answers were right, with one false claim (050, lean).

**Short answer.** The ways in did not differ in outcome. Lean cost about 22 % less than mcp and took about 70 % longer. The serious faults are in the tools and come through every door: checks that say "pass" without having checked, and a review that writes into the project.

## 1. Reliability

Every run recovered from its failed calls, usually on the next call.

| What failed | Where |
|---|---|
| `describe_schematic` or `verify` refuses a project folder; `design_review` accepts one | mcp 030 048 047; mcprev 002 010 004 038; lean 046 019 001 020; thin 065 051 036 056 |
| `describe_net` needs KiCad open | mcp 003 (4 times) 054 049 014; lean 031 009 039; thin 015 060 037 |
| Guessed argument names | lean 028 017 026 045 058 016 067 039; thin 013 015 037 021; none seen in mcp, where the argument list is in view |
| `rename_net` refuses, as it would rename only one of four labels | all 8 that tried: 046 019 045 066 061 013 065 051 |
| KiCad's Python module is missing | about 20 runs, every arm, e.g. 030 002 036 008 |

The "errors" column also counts harmless shell errors (007 042 006), so it does not measure tool failure.

**The three false passes**

| Task | The tool said | How the truth was found | Without a shell? |
|---|---|---|---|
| t_match | Review: DRC passed, 0 mismatches | Lean opened the DRC file written by the *export* tool (001 020 026). Mcp ran KiCad's DRC with schematic comparison (027 053) or its own netlist comparison (047) | Unlikely: the fact sits in a file nobody is told to open |
| t_rules | Review: DRC passed (050 043 011) | All six read the rule file, saw "clearence" and ran KiCad on a corrected copy. Mcp (063 032 069) called no SilkRein tool | No: no tool says the rule was ignored |
| t_rail | All-rails tool: 0 mV, ok (067 039) | All six named L1 as the source in the single-net tool; 067 and 039 saw that 0 mV was wrong | Yes, if the agent names the source |

No run passed a false "pass" on as its answer. The first two were caught by the agent and its shell, not by the tools.

## 2. Waste

- **Look-ups (lean, thin).** Lean made about 93 `help` and 37 `tools` calls against about 150 working ones. Pure look-ups were 23 % of the text lean read, and 32 % for thin. `tools <word>` returns 17,000 to 38,000 characters (031 024 015 060 037).
- **Lean's short help leaves out nested arguments**, so 16 of 24 lean runs switched to the thin help (e.g. 046 045 067 039).
- **Re-reading (lean).** Twelve runs handled the full-result file, often with their own script (057 020 026 045).
- **Mcp.** One or two tool searches in 20 of 24 runs. `verify` straight after `design_review` repeats the same checks (030 044 048 034 027).
- **The "own scripts" column misleads.** It misses scripts packed into the same call as a tool: 008 and 022 show 1, I count 6 and 7. By my count, calls with own Python average 2.5 for lean, 2.3 for mcp and 3.3 for thin, so the column's 1.3 against 3.2 is no evidence for lean.

## 3. Where agents went around the tools

| Question | Runs | What the tool lacked |
|---|---|---|
| Pad nets, track widths and lengths | all 9 measure; most review and t_rail | A query that works without KiCad open |
| DRC with refilled zones and schematic comparison | 028 017 004 026 027 053; all t_rules | These options, or their results, in the review |
| Did my edit change other nets? | 046 019 045 066 065 051 041 | Nothing: `diff_schematics` exists, but only 013 found it |
| Part positions for assembly | all 9 release | The export gives pin 1, not the part centre |
| Why the board does not load | most damaged, e.g. 007 040 005 | It relays a parser error, not "file is cut off" |

The hand-made positions disagree: RV1 is at x = 160.02 in 006 025 058 023, but 158.735 in 008 042 022.

## 4. Side effects

`design_review` and `verify` write two report files into the project; their help promises only that no *design* file changes.

- **Lost:** 010 and 004 (mcprev) deleted two reports that were there before, believing the tool had created them.
- **Overwritten:** disclosed by 028 035 048 002 059 008; not mentioned by 017 058 022 042 006 033; restored by 021.
- **Answer wrongly says nothing changed:** 036, 023, 038 and 025 (its checksum was taken *after* the review). Probably also 040 067 039 014, where no clean-up is shown.
- **Clean:** worked on a copy (e.g. 007 034 030 056 026) or removed only new files (e.g. 052 068 016 001 047).

This happened in every arm, so it is not a matter of the door.

## 5. Cost, speed, reliability

Means of three runs, USD / seconds. **Bold**: lean and mcp cost ranges do not overlap.

| Task | mcp | mcprev | thin | lean |
|---|---|---|---|---|
| review | 0.326 / 80 | 0.327 / 64 | 0.238 / 106 | **0.214** / 82 |
| damaged | 0.152 / 32 | 0.279 / 36 | 0.140 / 49 | **0.101** / 41 |
| edit | 0.194 / 33 | | 0.168 / 84 | **0.146** / 88 |
| measure | 0.128 / 31 | | 0.149 / 75 | 0.133 / 80 |
| release | 0.330 / 71 | | 0.276 / 109 | 0.286 / 135 |
| t_match | 0.342 / 85 | | | **0.228** / 104 |
| t_rules | 0.097 / 25 | | | 0.092 / 34 |
| t_rail | 0.155 / 33 | | | 0.143 / 82 |
| First five | 0.226 / 49 | | 0.194 / 85 | 0.176 / 85 |

- **Fairly sure: lean is cheaper than mcp overall.** Four tasks carry it, and in edit the ranges almost touch. In measure, release, t_rules and t_rail the spread between repetitions is as large as the gap.
- **Likely reason:** fewer turns (9.4 against 12.9), as several commands fit in one call. It is not less text: lean read about 33,000 characters per run, mcp 31,000.
- **Sure for this set-up only: commands are slower**, except in review. Each starts a new process, and four runs shared four cores.
- **Weak: lean against thin.** 9 % cheaper, but the ranges overlap in four of five tasks; time is equal.
- **Weak: mcprev.** As dear as mcp in review, dearer in damaged. With only two tasks, its mean must not be set beside the five-task means.
- **Not supported: any ranking by reliability.** All passed. Even 24 of 24 is compatible with a true failure rate of up to about 12 %. One model, small boards.

## 6. What to change, by expected gain

The order is my judgement; none of this was tested.

**Either door**
1. Never report a clean DRC when a rule did not load, and show the schematic mismatches (050 043 011; 001 020 047 053).
2. Write reports outside the project (010 004 036 038 023 025).
3. Add a pad, net and track query that reads the board file (003 054 015 031 014).
4. Export part centres and a separate gerber zip (all 9 release runs).
5. Stop the all-rails tool from taking the load connector as the source (067 039).
6. Accept a project folder everywhere, with one name for the path (030 046 065 028 016).
7. Let `rename_net` rename all labels of a net, and point to `diff_schematics` after an edit (046 066 051).
8. Say "file is cut off" (007 040).

**Command only**

9. Show nested arguments in the short help and narrow the `tools` search (031 067 039 022).
10. Keep one process running, to remove the start-up time (all lean and thin runs).

**MCP only**

11. Allow several operations in one call and shorten results: `design_review` returns about 13,000 characters (042 006 025).

Items 1 and 2 matter more than the choice of door.
