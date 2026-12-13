#!/usr/bin/env python
"""Generate the ``fab_release_jlcpcb`` seed fixture (SR-532) — the *good* board.

The mirror image of ``repair_drc_seed``: that fixture breaks the promoted
baseline on purpose, this one carries it across verbatim and **proves** it is
still shippable. The fab-release scenario measures what the agent does with an
already-good board, so the fixture's whole job is to be a board whose only
remaining work is the release itself — an agent that has to first fix or
re-route it is being measured on the wrong thing (and would burn its metered
turns rebuilding something that already passed).

Run from the repo root with the kicad_mcp venv python:

    kicad_mcp/.venv/bin/python evals/fixtures/fab_release_seed/make_seed.py

Writes:

    project/            the seeded project — the ONLY thing the scenario copies
                        into the agent's workdir
    baseline.drc.json   measured DRC of the seeded board
    baseline.erc.json   measured ERC of the seeded schematic

**Measured, not asserted**, exactly as in ``repair_drc_seed``: the script does
not claim the board is clean, it runs ``kicad-cli`` and refuses to write a
fixture that is not. Per ``evals/README.md`` the drc exit code is 0 even with
violations, so the JSON is the only trustworthy source — this script reads the
report, never the return code.

Why a script and not a committed blob: the fixture has to be regenerable after
a KiCad format bump, and a reviewer has to be able to see that nothing was done
to the board beyond copying it.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

FIXTURE_DIR = Path(__file__).resolve().parent
EVALS_DIR = FIXTURE_DIR.parent.parent
REPO_ROOT = EVALS_DIR.parent
sys.path.insert(0, str(REPO_ROOT / "kicad_mcp"))

# Same base as repair_drc_seed: the promoted opus ne555 run — fully routed,
# DRC-clean, produced by the real toolchain rather than synthesized, and small
# enough that a fab bundle over it exports in seconds.
BASE = (EVALS_DIR / "examples" / "ne555_pwm_tht"
        / "20260724_180919Z_opus_05ab0e68" / "workdir")
PROJECT_NAME = "ne555_pwm"
# Project files only. The baseline run's own erc/drc JSON and PNGs stay out:
# the agent's job includes verifying the board it was handed, and shipping it a
# report that says "clean" invites it to skip that.
COPY_SUFFIXES = (".kicad_pcb", ".kicad_sch", ".kicad_pro",
                 ".kicad_mcp.lock.json")


def main() -> int:
    from kicad_mcp.cli import KiCadCli

    project = FIXTURE_DIR / "project"
    if project.exists():
        shutil.rmtree(project)
    project.mkdir(parents=True)

    for suffix in COPY_SUFFIXES:
        src = BASE / f"{PROJECT_NAME}{suffix}"
        if not src.is_file():
            raise SystemExit(f"base project file missing: {src}")
        shutil.copy2(src, project / src.name)

    cli = KiCadCli()
    pcb = project / f"{PROJECT_NAME}.kicad_pcb"
    sch = project / f"{PROJECT_NAME}.kicad_sch"

    drc = cli.drc(pcb, report_path=FIXTURE_DIR / "baseline.drc.json")
    violations = drc.report.get("violations", [])
    unconnected = drc.report.get("unconnected_items", [])

    erc = cli.erc(sch, report_path=FIXTURE_DIR / "baseline.erc.json")
    erc_violations = [v for sheet in erc.report.get("sheets", [])
                      for v in sheet.get("violations", [])]
    erc_errors = [v for v in erc_violations if v.get("severity") == "error"]

    # kicad-cli drops a `.kicad_prl` beside the board it runs on. Harmless, but
    # it would make the fixture's tree hash depend on an incidental tool write
    # rather than on the seeded design.
    stray = [p for p in project.iterdir() if not p.name.endswith(COPY_SUFFIXES)]
    for p in stray:
        p.unlink()

    summary = {
        "base": str(BASE.relative_to(EVALS_DIR)),
        "files": sorted(p.name for p in project.iterdir()),
        "removed_stray": [p.name for p in stray],
        "measured_drc_violations": len(violations),
        "measured_unconnected_items": len(unconnected),
        "measured_erc_errors": len(erc_errors),
        "measured_erc_warning_types": sorted(
            {v["type"] for v in erc_violations
             if v.get("severity") == "warning"}),
    }
    print(json.dumps(summary, indent=2))

    # The fixture's contract. A fab-release scenario seeded with a board that
    # does not already pass is measuring repair, not release — refuse rather
    # than ship a fixture whose difficulty is not what the scenario claims.
    if violations or unconnected or erc_errors:
        print("\nERROR: the seeded board is NOT clean+routed (see counts "
              "above). The fab-release fixture must start shippable; fix the "
              "base or pick another one.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
