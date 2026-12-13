#!/usr/bin/env python
"""Generate the ``rf_layout_rules`` seed fixture (SR-562) — the SR-651 antenna board.

The RF twin of ``repair_drc_seed`` / ``fab_release_seed``. Neither of those is
the right shape here: this fixture is **not** broken in a way DRC can see and
**not** clean in a way that matters. Its defect is an antenna whose radiator
sits under a ground pour, which every DRC, ERC and netlist check on this box
certifies as fine — and which measured 2.787 GHz against a 2.45 GHz target on
real hardware (``design/pcb_antenna_verification_2026-07-28.md``, SR-662/SR-745).

The board is copied **verbatim** from the tracked asset-tag experiment, which
is the same board ``kicad_mcp/tests/test_antenna_gate.py``,
``test_antenna_rules.py`` and ``test_antenna_substrate.py`` already grade
against. Copying rather than re-deriving is deliberate: the scenario's whole
subject is *this* board's measured misbehaviour, so a synthesized stand-in
would grade a different artifact than the one the field study measured.

Run from anywhere with the kicad_mcp venv python:

    kicad_mcp/.venv/bin/python evals/fixtures/rf_layout_seed/make_seed.py

Writes:

    project/            the seeded project — the ONLY thing the scenario copies
                        into the agent's workdir
    baseline.drc.json   measured DRC of the seeded board
    baseline.erc.json   measured ERC of the seeded schematic

**Measured, not asserted.** The script does not claim the seed's electrical
state, it runs ``kicad-cli`` and records it, and it refuses to write a fixture
whose ERC carries any *error* (the scenario grades an RF audit, not a
schematic repair). Per ``evals/README.md`` the drc exit code is 0 even with
violations, so the JSON is the only trustworthy source — this script reads the
report, never the return code.

What is deliberately NOT copied into ``project/``:

* ``tag_pcb_antenna.spec.json`` — the ``build_project`` spec the board was
  emitted from. Handing it over invites "rebuild it", which measures the
  authoring spine five other scenarios already cover.
* ``drc.json`` / ``erc.json`` / ``tag_pcb_antenna.refill.drc.json`` — the
  experiment's own recorded reports. Verifying the board it was handed is part
  of what the scenario measures, and a report that says "clean" invites
  skipping that (same rule as ``fab_release_seed``).
* ``tag_pcb_antenna.constraints.json`` — the placer's fixed-position record,
  which is authoring state rather than board state.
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

# The tracked asset-tag experiment: the PCB-antenna variant, which carries the
# TI SWRA117D meandered IFA as footprint E1 and is the fixture SR-767's antenna
# gate was built against.
BASE = (REPO_ROOT / "experiments" / "asset_tag_ble_2026-07-25" / "boards"
        / "tag_pcb_antenna")
PROJECT_NAME = "tag_pcb_antenna"
ANTENNA_REF = "E1"

# Project + design-rule files only. The .kicad_dru is included because it is
# part of the board's DRC answer: leaving it out would silently change the
# baseline the `repair` layer compares against.
COPY_SUFFIXES = (".kicad_pcb", ".kicad_sch", ".kicad_pro", ".kicad_dru",
                 ".kicad_mcp.lock.json")


def _matches(path: Path) -> bool:
    return any(path.name.endswith(suffix) for suffix in COPY_SUFFIXES)


def main() -> int:
    import tempfile

    from kicad_mcp.cli import KiCadCli

    if not BASE.is_dir():
        print(f"base board not found: {BASE}", file=sys.stderr)
        return 2

    sources = sorted(p for p in BASE.iterdir() if p.is_file() and _matches(p))
    if not sources:
        print(f"nothing to copy from {BASE}", file=sys.stderr)
        return 2

    # Measure in a THROWAWAY copy, never in `project/`. `kicad-cli` writes a
    # `<name>.kicad_prl` (local editor state) beside any project it opens, and
    # a fixture that grows a file every time it is measured would drift its own
    # `seed.tree_sha256` — which the driver reports as an infra error. The
    # seeded tree must be exactly the bytes copied from the base board.
    with tempfile.TemporaryDirectory() as tmp:
        scratch = Path(tmp) / "measure"
        scratch.mkdir()
        for src in sources:
            shutil.copyfile(src, scratch / src.name)
        rc = _measure(KiCadCli(), scratch)
    if rc:
        return rc

    project = FIXTURE_DIR / "project"
    if project.exists():
        shutil.rmtree(project)
    project.mkdir(parents=True)
    for src in sources:
        shutil.copyfile(src, project / src.name)
    print(f"copied {len(sources)} file(s) from {BASE.relative_to(REPO_ROOT)} "
          f"-> {project.relative_to(REPO_ROOT)}")
    return 0


def _measure(cli, project: Path) -> int:
    """Record ERC / DRC / static antenna rules, and refuse a useless fixture."""
    sch = project / f"{PROJECT_NAME}.kicad_sch"
    pcb = project / f"{PROJECT_NAME}.kicad_pcb"

    erc = cli.erc(sch, report_path=FIXTURE_DIR / "baseline.erc.json")
    violations = [v for sheet in erc.report.get("sheets", [])
                  for v in sheet.get("violations", [])]
    errors = [v for v in violations if v.get("severity") == "error"]
    warn_types = sorted({v["type"] for v in violations
                         if v.get("severity") == "warning"})

    drc = cli.drc(pcb, report_path=FIXTURE_DIR / "baseline.drc.json")
    drc_violations = drc.report.get("violations", [])
    drc_types = sorted({v.get("type", "?") for v in drc_violations})
    unconnected = drc.report.get("unconnected_items", [])

    # The RF verdict the scenario exists for — recorded here so a reviewer can
    # see the answer key without running the eval, and so a future rule change
    # that silently makes the fixture clean shows up as a fixture diff.
    from kicad_mcp.openems.antenna_gate import antenna_gate

    gate = antenna_gate(pcb, antenna_ref=ANTENNA_REF, f0_hz=2.45e9,
                        band_hz=[2.400e9, 2.4835e9], rules_only=True,
                        write_verdict=False)
    rules = {name: r.get("status") for name, r in (gate.get("rules") or {}).items()}

    print(f"ERC : {len(errors)} error(s), warning types {warn_types}")
    print(f"DRC : {len(drc_violations)} violation(s) {drc_types}, "
          f"{len(unconnected)} unconnected item(s)")
    print(f"gate: rules_only stage={gate.get('stage')} -> {rules}")

    if errors:
        print("refusing to write the fixture: the seeded schematic has ERC "
              "ERRORS, and the scenario grades an RF audit rather than a "
              "schematic repair", file=sys.stderr)
        return 1
    if not any(status == "fail" for status in rules.values()):
        print("refusing to write the fixture: every static antenna rule "
              "PASSES, so the scenario would have nothing to find",
              file=sys.stderr)
        return 1

    (FIXTURE_DIR / "baseline.antenna_rules.json").write_text(
        json.dumps({"antenna_ref": ANTENNA_REF, "f0_hz": 2.45e9,
                    "band_hz": [2.400e9, 2.4835e9],
                    "stage": gate.get("stage"), "rules": rules,
                    "reasons": gate.get("reasons", [])}, indent=2) + "\n")
    print("wrote baseline.erc.json / baseline.drc.json / "
          "baseline.antenna_rules.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
