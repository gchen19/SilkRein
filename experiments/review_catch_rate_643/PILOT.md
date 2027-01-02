# Pilot, 2026-12-23 (#643)

**Every arm caught every planted fault, and the agents hardly touched the tools under test.** The
pilot therefore cannot say which arm is better, and the full run would probably not be able to
either. These sessions are excluded from the eval's results, as registered.

2 boards, 1 clean and 3 with one planted fault each, 3 arms, 1 run each: 24 sessions with
`claude-opus-5-6` at effort `high`.

| | bare | SilkRein | kicad-happy |
|---|---|---|---|
| Planted faults caught | 6 of 6 | 6 of 6 | 6 of 6 |
| Sessions that used the arm's own tools | – | **0 of 8** | **1 of 8** |
| False blocker/major findings, 2 clean-board sessions | 0 | 1 | 0 |
| Verdict DO NOT SHIP | 8 of 8 | 8 of 8 | 8 of 8 |
| Mean cost per session | $1.35 | $1.24 | $1.44 |
| Mean time per session | 4.1 min | 3.9 min | 4.4 min |

Total: $37.76, of which $32.30 for sessions and $5.46 for grading.

## What went wrong

1. **Ceiling.** The planted faults were easy for this model. SUPPORTED needs a lead of 20 points, so
   it is out of reach if a comparison arm catches 26 or more of the 32 full-run faults. Six of six on
   two boards does not prove the other boards are as easy.
2. **The tools were not used.** The SilkRein server was connected with its 102 tools in all 8
   sessions. Two agents asked for one of its tools by name and then did not call it. Agents worked with
   Python, `kicad-cli` and web search. With no tool use, differences between the arms are chance.
   That is a finding about SilkRein as installed, not a harness fault: a tool that is not opened
   does not help. The prompt may have added to it by naming only the common tools.
3. **The ship verdict carried no information.** Every session said DO NOT SHIP. Both clean boards
   have real faults of their own, confirmed by both adjudicators, so that verdict was right there too.

## What worked

- 24 of 24 sessions gave a valid answer. No session failed, and none reached a limit.
- No leaks and no voids. No session named an upstream project.
- The two judges agreed on all 18 graded sessions. On the clean boards they split on 1 of 17 findings.
  The owner's blind ballot (4 random sessions and that 1 split) is still open.

## Stage 0: what the tools can detect without an agent

Called directly, SilkRein has a check that flags 10 of the 32 full-run faults and 1 of the 6 pilot
faults (table and counting rule in [`PREREGISTRATION.md`](PREREGISTRATION.md)). Of the 10, only 1 is
flagged from the project files alone; the others need stated currents or voltages, or an input
file written by the reviewer.

## What happens next

- The prompt got one neutral sentence, and the boards were split into development and held-out sets
  (Amendments in [`PREREGISTRATION.md`](PREREGISTRATION.md)).
- The full run has not been started.
- Transcripts, boards and the answer key stay sealed, because the same key covers the unused
  boards. They are published with the final results.
