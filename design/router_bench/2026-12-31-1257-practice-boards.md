# Practice boards, and exact distances on each object: does either help an agent write a router? (#1257)

**Neither is shown to help.** 24 agents, 60 minutes each, 288 graded runs on twelve boards that they never saw.

| question | faults, with / without | p |
| --- | --- | --- |
| four practice boards instead of one, in the same hour | x 1.05 [0.79, 1.40] | 0.69 |
| distances on each object instead of rules where KiCad keeps them | x 1.02 [0.75, 1.42] | 0.85 |

These are the third set of runs of the same 24 routers. In the first, as planned, the files explained four fields that they did not
have (the list of pairs, which layers are for signals, the nets of planes, the role of a net): x 0.85 [0.60, 1.21] and
x 1.22 [0.82, 1.84]. In the second only the list of pairs was put back, on a loaded machine: x 1.05 and x 1.04. None of the three
shows an effect.

- A file has to hold **all** rules. Whether they stand on each object or once in a table made no visible difference to agents
  that write a new router.
- Agents make test boards of their own when the brief says that only unseen boards count. That may be why more boards added nothing.
- Three things in the problem file are worth a look: openings in the solder mask from texts are missing, `edge_lines` have no width, and
  the box round a copper text is too large.

Plan, results, leads and departures: `experiments/router_practice_1257/TRIAL.md`. Beside this file, in the folder of the same
name: rows and reports of the three sets of runs, the key, and the checksums taken before the first agent started.
