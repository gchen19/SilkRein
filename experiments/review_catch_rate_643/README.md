# Review catch rate (#643)

Does SilkRein help an agent find board faults that ERC and DRC miss, compared with a bare agent and
with kicad-happy? Rules, decision criteria and hashes: [`PREREGISTRATION.md`](PREREGISTRATION.md).
Pilot, 2026-12-23: all arms at the ceiling, tools unused, full run not started: [`PILOT.md`](PILOT.md).
To improve SilkRein with a small development set: [`ITERATING.md`](ITERATING.md).
The boards and the answer key stay outside the repository until the results are published.

`REVIEW_EVAL_HOME` names the directory outside the checkout that holds the pinned tools (`opt/`), the
sealed fixtures and the runs. The harness needs bubblewrap, KiCad 10.0.9 and openEMS.

| step | command |
|---|---|
| test the harness, free | `python harness/selftest.py` |
| check and hash the fixtures | `python harness/freeze.py --sealed SEALED` |
| call SilkRein's tools without a model | `python harness/call_tools.py BOARD calls.json out.json` |
| plan and run sessions | `python harness/run_batch.py plan ...`, then `run ... --max-usd N < /dev/null` |
| find voids | `python harness/leak_check.py` |
| grade blind, make the owner's ballot | `python harness/grade.py pack`, `judge`, `ballot`, `scores` |
| check alarms on clean boards | `python harness/adjudicate.py run`, `tally` |
| verdict | `python harness/stats.py` |
