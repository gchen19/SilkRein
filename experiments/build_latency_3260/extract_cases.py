"""SR-3260 — cut the replay cases out of ``builds_index.json`` (see ``index_builds.py``).

A case is a CHAIN: every ``build_project`` call a run made into one ``out_dir`` up to
and including the slow (or refused) one, in order. The earlier builds are replayed
because ``preserve_edits`` (default on) reads the lock file and schematic the previous
build left; no tool between them writes the schematic (``verify`` / ``render_*`` only).

    python extract_cases.py builds_index.json
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# case id -> (scenario, run-dir fragment, index of the target build within the run)
CASES = {
    "usb_hs_si": ("usb_hs_si", "20261204_160955Z", 3),
    "respin_change_request": ("respin_change_request", "20261204_154936Z", 2),
    "connector_elicited": ("connector_elicited", "20261204_132547Z", 1),
    "buck_5v_2a": ("buck_5v_2a", "20261204_125025Z", 0),
    "connector_constrained": ("connector_constrained", "20261204_131356Z", 1),
    "soc_bringup_straps": ("soc_bringup_straps", "20261204_165800Z", 2),
    "ne555_pwm_tht": ("ne555_pwm_tht", "20261204_123145Z", 0),
}


def main() -> None:
    rows = json.load(open(sys.argv[1]))
    os.makedirs(os.path.join(HERE, "cases"), exist_ok=True)
    for cid, (scenario, frag, last) in CASES.items():
        run = [r for r in rows if r["scenario"] == scenario and frag in r["run"]]
        target_dir = run[last]["input"]["out_dir"]
        chain = []
        for r in run[:last + 1]:
            inp = dict(r["input"])
            if inp.pop("out_dir") != target_dir:
                continue
            spec = inp.pop("spec")
            chain.append({
                "n": r["n"], "ts": r["ts"], "eval_s": r["duration_s"], "eval_ok": r["ok"],
                "eval_error": (r["error"] or "")[:200] or None,
                "eval_result_ok": '"ok": true' in (r["result_head"] or "")[:40],
                "eval_pipeline_runs": r["pipeline_runs"], "eval_lever_work": r["lever_work"],
                "kwargs": inp, "spec": json.loads(spec) if isinstance(spec, str) else spec})
        case = {"id": cid, "scenario": scenario, "repo_rev": run[last]["repo_rev"],
                "run": os.path.basename(run[last]["run"]), "builds": chain}
        with open(os.path.join(HERE, "cases", f"{cid}.json"), "w") as fh:
            json.dump(case, fh, indent=1)
        print(cid, [(b["n"], b["eval_s"], b["eval_ok"]) for b in chain])


if __name__ == "__main__":
    main()
