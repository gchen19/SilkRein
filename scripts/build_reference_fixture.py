"""Emit ``initial.kicad_sch`` for a hand-authored reference fixture.

Reads ``tests/datasets/hand_authored_references/<name>/spec.json``,
runs the spec through the standard ``build_sch`` pipeline, and writes
the result alongside as ``initial.kicad_sch``. The user then opens
that file in KiCad's GUI, drags parts to clean positions, draws wires
where labels were emitted, and saves as ``reference.kicad_sch``.

Usage:

    python scripts/build_reference_fixture.py <fixture_name>

    # or to rebuild every fixture in the directory:
    python scripts/build_reference_fixture.py --all

The emit flags match what the autoplacer's emit_callback uses
(``use_cluster_architecture=True``, ``allow_wires_in_honor_mode=True``,
``use_wire_keepout=True``, ``honor_spec_positions=True``) so the
initial layout reflects the same wire/label decisions the autoplacer
makes — only the part positions differ between initial and reference.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.sch_writer import build_sch
from kicad_mcp.rendering import render_schematic


_REPO_ROOT = Path(__file__).resolve().parent.parent
_FIXTURES = (
    _REPO_ROOT / "kicad_mcp" / "tests" / "datasets" / "hand_authored_references"
)


def _emit_project_stub(fixture_dir: Path, sch_stem: str) -> Path:
    """Write a minimal ``<stem>.kicad_pro`` alongside the schematic.

    KiCad 10 needs a ``.kicad_pro`` to open a ``.kicad_sch`` without
    the "Project file does not exist. Create it?" prompt. An empty
    ``{}`` works — KiCad fills in defaults on first save. Idempotent:
    if the user has already polished and saved a real project file
    we don't overwrite it.
    """
    pro = fixture_dir / f"{sch_stem}.kicad_pro"
    if not pro.exists():
        pro.write_text("{}\n")
    return pro


def build_one(name: str) -> Path:
    fixture_dir = _FIXTURES / name
    spec_path = fixture_dir / "spec.json"
    if not spec_path.exists():
        raise SystemExit(f"spec not found: {spec_path}")
    spec = json.loads(spec_path.read_text())
    out = fixture_dir / "initial.kicad_sch"

    circuit = pcb_writer.parse_spec(spec, strict=False)
    build_sch(
        circuit, out,
        preserve_edits=False,
        strict_footprints=False,
        extra_lib_symbols=spec.get("_lib_symbols", {}),
        # Match the autoplacer's emit_callback flags. The fixture
        # ships ``honor_spec_positions=True`` because the spec
        # already supplies starter at_mm values; the user moves
        # parts in the GUI, not via the placer.
        honor_spec_positions=True,
        use_cluster_architecture=True,
        allow_wires_in_honor_mode=True,
        use_wire_keepout=True,
    )

    # Emit a stub .kicad_pro so KiCad opens initial.kicad_sch without
    # the "create project?" prompt.
    _emit_project_stub(fixture_dir, "initial")

    # Seed hand_wired.kicad_sch as a copy of initial.kicad_sch if it
    # doesn't already exist. The user polishes hand_wired.kicad_sch
    # in KiCad's GUI; idempotent so we never overwrite a polished
    # file. The matching hand_wired.kicad_pro stub lets KiCad open
    # the polished schematic without prompts.
    import shutil
    hand_wired = fixture_dir / "hand_wired.kicad_sch"
    if not hand_wired.exists():
        shutil.copy2(out, hand_wired)
    _emit_project_stub(fixture_dir, "hand_wired")

    # Render a PNG alongside so the user can preview before opening
    # in KiCad. Same date-stamped-folder rule as elsewhere — drop in
    # the fixture directory so it's grouped with its spec.
    png = fixture_dir / "initial.png"
    try:
        render_schematic(str(out), str(png))
    except Exception as exc:
        print(f"  (warning: render failed: {exc})", file=sys.stderr)

    print(f"{name}: wrote {out}")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "name", nargs="?",
        help="Fixture directory under tests/datasets/hand_authored_references/.",
    )
    parser.add_argument(
        "--all", action="store_true",
        help="Rebuild every fixture in the directory.",
    )
    args = parser.parse_args()

    if not args.name and not args.all:
        parser.error("specify a fixture name or pass --all")

    if args.all:
        names = sorted(
            d.name for d in _FIXTURES.iterdir() if d.is_dir()
        )
        if not names:
            print(f"no fixtures found under {_FIXTURES}", file=sys.stderr)
            return 1
        for n in names:
            build_one(n)
    else:
        build_one(args.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
