#!/usr/bin/env python
"""Generate the ``repair_drc`` seed fixture (SR-531) — deterministic, reviewable.

Takes the promoted opus ne555 baseline (fully routed, DRC-clean, 1818 mm²),
injects violations spanning distinct DRC classes, and records the resulting DRC
report as the fixture's contract.

Run from the repo root with the kicad_mcp venv python:

    kicad_mcp/.venv/bin/python evals/fixtures/repair_drc_seed/make_seed.py

Writes:

    project/            the seeded broken project — the ONLY thing the scenario
                        copies into the agent's workdir
    baseline.drc.json   measured DRC of the seeded board

Why a script and not a committed blob: a reviewer has to be able to see what
was broken, and the seed has to be regenerable after a KiCad format bump. Why
this lives OUTSIDE ``project/``: it is the answer key. ``_seed_workdir`` copies
only what the scenario's ``from`` points at, so the agent never sees this file.

**The violation manifest is measured, not asserted.** The script perturbs, runs
``kicad-cli pcb drc``, and records whatever DRC actually reports — hand-writing
the expected classes and hoping DRC agrees is how a fixture ends up asserting
violations that do not exist. Per ``evals/README.md``, the drc exit code is 0
even with violations, so the JSON is the only trustworthy source.
"""
from __future__ import annotations

import json
import math
import re
import shutil
import sys
from pathlib import Path

FIXTURE_DIR = Path(__file__).resolve().parent
EVALS_DIR = FIXTURE_DIR.parent.parent
REPO_ROOT = EVALS_DIR.parent
sys.path.insert(0, str(REPO_ROOT / "kicad_mcp"))

BASE = (EVALS_DIR / "examples" / "ne555_pwm_tht"
        / "20260724_180919Z_opus_05ab0e68" / "workdir")
PROJECT_NAME = "ne555_pwm"
# The project files only. The baseline run's own erc/drc JSON and PNGs are
# deliberately excluded: shipping a report that says "clean" alongside a board
# that is not would be a confusing artifact to hand an agent.
COPY_SUFFIXES = (".kicad_pcb", ".kicad_sch", ".kicad_pro",
                 ".kicad_mcp.lock.json")

# Nets whose routing is deleted outright (violation class: unconnected items).
RIP_NETS = ("CV", "TIMING")
# Centerline offset for the injected parallel track, in mm. It must leave a
# real GAP that is merely too small — NOT an overlap. Measured 2026-07-25: an
# overlapping injection is absorbed into the neighbouring net by KiCad's
# connectivity engine (the injected VCC track was reported as "Track [GND]") and
# then there is nothing left to violate. With 0.2 mm-wide tracks, a 0.3 mm
# centerline offset leaves a 0.1 mm edge gap — under the 0.2 mm rule below.
CLEARANCE_OFFSET_MM = 0.3
# The effective clearance rule on an emitted board is the **Default netclass**
# clearance (0.2 mm), not `design_settings.rules.min_clearance` (which the
# emitter leaves at 0.0 and which is a separate floor constraint). Verified
# 2026-07-25 by running DRC at both min_clearance values: the clearance
# violations are reported either way. Nothing to work around here — the gap
# above is sized against the netclass value.


def _segment_blocks(text: str) -> list[tuple[int, int, str]]:
    """``(start, end, body)`` spans of every top-level ``(segment …)`` block.

    Depth-counted rather than regex-matched to the closing paren: segment
    bodies are flat today, but a format bump that nests anything inside them
    would silently truncate a regex-based match.
    """
    out = []
    for m in re.finditer(r"\n\t\(segment\n", text):
        i = m.start() + 1
        depth, j = 0, i
        while j < len(text):
            if text[j] == "(":
                depth += 1
            elif text[j] == ")":
                depth -= 1
                if depth == 0:
                    j += 1
                    break
            j += 1
        out.append((i, j, text[i:j]))
    return out


def _net_of(body: str) -> str | None:
    m = re.search(r'\(net\s+"([^"]+)"\)', body)
    return m.group(1) if m else None


def _coords(body: str) -> tuple[float, float, float, float] | None:
    s = re.search(r"\(start\s+([-\d.]+)\s+([-\d.]+)\)", body)
    e = re.search(r"\(end\s+([-\d.]+)\s+([-\d.]+)\)", body)
    if not (s and e):
        return None
    return (float(s.group(1)), float(s.group(2)),
            float(e.group(1)), float(e.group(2)))


def _layer_of(body: str) -> str:
    m = re.search(r'\(layer\s+"([^"]+)"\)', body)
    return m.group(1) if m else "F.Cu"


def _segment_sexpr(x1: float, y1: float, x2: float, y2: float,
                   layer: str, net: str, width: float, uuid: str) -> str:
    return (f"\t(segment\n"
            f"\t\t(start {x1:.4f} {y1:.4f})\n"
            f"\t\t(end {x2:.4f} {y2:.4f})\n"
            f"\t\t(width {width})\n"
            f'\t\t(layer "{layer}")\n'
            f'\t\t(net "{net}")\n'
            f'\t\t(uuid "{uuid}")\n'
            f"\t)\n")


def inject(pcb: Path) -> list[dict]:
    """Apply the perturbations. Returns the injection log (for the README)."""
    from kicad_mcp.enclosure import board_outline_bbox

    text = pcb.read_text()
    log: list[dict] = []

    # --- 1. rip the routing of RIP_NETS -> unconnected items ----------------
    blocks = _segment_blocks(text)
    doomed = [(i, j) for i, j, body in blocks if _net_of(body) in RIP_NETS]
    for i, j in sorted(doomed, reverse=True):   # back-to-front: spans stay valid
        text = text[:i] + text[j + 1:] if text[j:j + 1] == "\n" else \
            text[:i] + text[j:]
    log.append({"kind": "rip_nets", "nets": list(RIP_NETS),
                "segments_deleted": len(doomed)})

    # --- 2. sub-clearance parallel track -> clearance violation -------------
    # Deterministic pick: the longest remaining GND segment. A NEW track is
    # added alongside it on another net rather than moving an existing one, so
    # the rest of the routing (and therefore the nets_ripped baseline) stays
    # untouched and this perturbation is attributable on its own.
    blocks = _segment_blocks(text)
    gnd = []
    for _, _, body in blocks:
        if _net_of(body) != "GND":
            continue
        c = _coords(body)
        if c:
            gnd.append((math.dist(c[:2], c[2:]), c, _layer_of(body)))
    if not gnd:
        raise SystemExit("no GND segments to place a clearance violation against")
    _, (x1, y1, x2, y2), layer = max(gnd, key=lambda t: t[0])
    ln = math.dist((x1, y1), (x2, y2))
    ux, uy = (x2 - x1) / ln, (y2 - y1) / ln
    px, py = -uy, ux                      # unit perpendicular
    trim = ln * 0.2                       # keep the stub away from end pads
    ox, oy = px * CLEARANCE_OFFSET_MM, py * CLEARANCE_OFFSET_MM
    added = _segment_sexpr(
        x1 + ux * trim + ox, y1 + uy * trim + oy,
        x2 - ux * trim + ox, y2 - uy * trim + oy,
        layer, "VCC", 0.2, "5eed0000-0000-4000-8000-000000000001")
    log.append({"kind": "clearance", "net": "VCC", "against": "GND",
                "layer": layer, "offset_mm": CLEARANCE_OFFSET_MM})

    # --- 3. copper across the board outline -> edge-clearance violation -----
    bbox = board_outline_bbox(pcb)
    if bbox is None:
        raise SystemExit("base board has no Edge.Cuts outline")
    minx, miny, maxx, maxy = bbox
    ymid = (miny + maxy) / 2
    edge = _segment_sexpr(maxx - 0.3, ymid, maxx + 0.3, ymid,
                          "F.Cu", "GND", 0.2,
                          "5eed0000-0000-4000-8000-000000000002")
    log.append({"kind": "edge_clearance", "net": "GND",
                "crosses_x_mm": round(maxx, 3)})

    # Both additions are top-level nodes: insert before the file's final paren.
    tail = text.rstrip()
    assert tail.endswith(")"), "unexpected .kicad_pcb tail"
    text = tail[:-1] + added + edge + ")\n"
    pcb.write_text(text)
    return log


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

    pcb = project / f"{PROJECT_NAME}.kicad_pcb"
    log = inject(pcb)

    report = FIXTURE_DIR / "baseline.drc.json"
    drc = KiCadCli().drc(pcb, report_path=report)
    violations = drc.report.get("violations", [])
    unconnected = drc.report.get("unconnected_items", [])
    classes = sorted({v.get("type", "?") for v in violations})

    # kicad-cli drops a `.kicad_prl` (local settings) beside the board it runs
    # on. Harmless, but it would make the fixture's tree hash depend on an
    # incidental tool write rather than on the seeded design, so the fixture is
    # trimmed back to exactly the files copied above.
    stray = [p for p in project.iterdir()
             if not p.name.endswith(COPY_SUFFIXES)]
    for p in stray:
        p.unlink()

    print(json.dumps({"injected": log,
                      "removed_stray": [p.name for p in stray],
                      "measured_violations": len(violations),
                      "measured_violation_classes": classes,
                      "measured_unconnected_items": len(unconnected)},
                     indent=2))
    if not violations and not unconnected:
        print("\nWARNING: perturbations produced a CLEAN board — the fixture "
              "would grade vacuously. Adjust the injections.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
