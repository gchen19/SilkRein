"""SR-3115 — harness/judge_api.py with the PROPOSED PCB prompt, the production prompt untouched.

usage: run_judge.py <judge_api.py arguments>

judge_api.py reads prompts/judge_<modality>.md next to the harness. This points it at
judging/prompt3_3115/prompts/ instead (which holds judge_pcb.md only, so a schematic pair fails
loudly) and changes nothing else: the request, the stimulus check, the cost bound and the run log
are judge_api's. Before anything is submitted it refuses unless the prompt it would send hashes to
PROPOSED_SHA256 — the wording fixed in PREREGISTRATION.md — and differs from the production one.
"""
import hashlib
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "harness"))
import judge_api  # noqa: E402

PROPOSED_SHA256 = "929abdb08ab0e33791ec901b3847cd9552e7e1fd642abc7b03f02558c87c3a8b"


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def main(argv=None):
    production = sha(judge_api.system_prompt("pcb"))
    judge_api.PROMPTS = os.path.join(HERE, "prompts")
    proposed = sha(judge_api.system_prompt("pcb"))
    if proposed != PROPOSED_SHA256 or proposed == production:
        raise SystemExit(f"REFUSED: prompts/judge_pcb.md hashes to {proposed}, not the pre-registered "
                         f"{PROPOSED_SHA256} (production: {production}); nothing submitted")
    print(f"system prompt: proposed {proposed[:8]} (production {production[:8]})", flush=True)
    return judge_api.main(argv)


if __name__ == "__main__":
    sys.exit(main())
