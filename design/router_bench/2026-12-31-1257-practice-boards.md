# Practice boards, and exact distances on each object: does either help an agent write a router? (#1257)

**Neither is shown to help.** 24 agents, 60 minutes each, 288 graded runs on twelve boards that they never saw.

| question | faults, with / without | p |
| --- | --- | --- |
| four practice boards instead of one, in the same hour | x 1.05 [0.76, 1.45] | 0.68 |
| distances on each object instead of rules where KiCad keeps them | x 1.04 [0.76, 1.43] | 0.76 |

These are the runs with a fault of the test files put right after the results were seen (a missing list of pairs). As planned
beforehand: x 0.85 [0.60, 1.21] and x 1.22 [0.82, 1.84], also not shown. The corrected runs met a loaded machine, all
groups about alike; the planned ones did not. Three more fields that the text explains (which layers are for signals, the nets of
planes, the role of a net) were missing in both sets of runs, for all agents alike; the effect was not measured.

- A file has to hold **all** rules. Whether they stand on each object or once in a table made no visible difference to agents
  that write a new router.
- Agents make test boards of their own when the brief says that only unseen boards count. That may be why more boards added nothing.
- Three things in the problem file are worth a look: openings in the solder mask from texts are missing, `edge_lines` have no width, and
  the box round a copper text is too large.

Plan, results, leads and departures: `experiments/router_practice_1257/TRIAL.md`. Beside this file, in the folder of the same
name: rows and reports of both sets of runs, the key, and the checksums taken before the first agent started.
