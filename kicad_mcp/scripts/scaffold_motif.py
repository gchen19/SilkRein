#!/usr/bin/env python
"""Scaffold a new sch_gd motif — generate the file-touch list, ready to fill in.

A new "recognize-then-draw" motif touches ~5 places (product module + registry
import + test + fixture + golden). This script lays down compiling stubs for all
of them so an arc starts from a green import, not a blank page. The generated
Primitive is a SAFE NO-OP (``detect`` returns ``[]``) until you implement it — so
the corpus stays byte-identical and you can land the scaffold first, then iterate
the recognizer/emitter behind the dev gate.

Usage (from the worktree's ``kicad_mcp/`` dir):

    .venv/bin/python scripts/scaffold_motif.py <motif_name> [--family rc|opamp|bjt|cmp] [--force]

    <motif_name>   snake_case, e.g. rc_lowpass, opamp_noninverting, nmos_low_side_switch

Generates / patches:
    kicad_mcp/authoring/sch_gd/layer2_templates/<motif>.py        Primitive stub
    kicad_mcp/authoring/sch_gd/layer2_templates/__init__.py       + registration import
    tests/test_sch_gd_<motif>.py                                  detect/emit/byte-id test stub
    tests/datasets/hand_authored_references/<motif>/spec.json     fixture stub (EDIT THIS)
    tests/datasets/hand_authored_references/<motif>/README.md     fixture doc stub

Then (printed at the end): author the fixture spec, implement detect/emit, run
``scripts/motif_dev_gate.py <motif>`` to eyeball, generate the golden with
``SCH_GD_UPDATE_GOLDENS=1 .venv/bin/python -m pytest tests/test_golden_harness.py -k <motif>``,
and finally the full ``scripts/sch_gd_gate_train.sh`` before the PR.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

PKG = Path(__file__).resolve().parents[1] / "kicad_mcp"   # import-package root
TESTS = Path(__file__).resolve().parents[1] / "tests"
L2 = PKG / "authoring" / "sch_gd" / "layer2_templates"
CORPUS = TESTS / "datasets" / "hand_authored_references"


def _camel(name: str) -> str:
    return "".join(p.capitalize() for p in name.split("_"))


PRIMITIVE_TMPL = '''\
"""{name} motif — recognize-then-draw (motif-library sprint).

TODO(arc): one-paragraph description — what sub-circuit this recognizes, the
idiomatic KiCad drawing it emits, and which research note specced it
(design/greenfield/motif_library/research/{family}*.md).

Recognition is connectivity + role/value heuristics, NOT subgraph isomorphism
(layer2_templates/__init__.py:9). Emission returns a pin-relative ``LocalLayout``;
the parts it places and the nets it marks ``handled`` are skipped by the generic
placer/router (primitive.py:119 ``apply_templates``).
"""
from __future__ import annotations

from ..ir import LocalLayout, PinRef, WireSeg
from .primitive import Match, Primitive, TemplateContext, register


class {camel}Primitive:
    """TODO(arc): one-line motif summary."""

    name = "{name}"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        # TODO(arc): scan ctx.circuit.nets / ctx.part_at for this motif's shape.
        # Return one Match per instance:
        #   Match(primitive_name=self.name, anchor=PinRef(chip_ref, pin),
        #         member_refs=(r1, r2, ...), meta={{...}})
        # SAFE NO-OP until implemented -> corpus stays byte-identical.
        return []

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        # TODO(arc): lay out one instance. Use ctx.pin_world(ref, pad) for anchor
        # geometry; place members at canonical offsets; draw the short legs as
        # WireSeg(a=..., b=..., net=...); mark the nets you fully wired as handled
        # so the generic router skips them.
        return LocalLayout()


{var}: Primitive = register({camel}Primitive())
'''

TEST_TMPL = '''\
"""Detect/emit + default-off byte-identity for the {name} motif."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.verification import golden

FIXTURE = "{name}"


def _spec():
    return golden.load_spec(FIXTURE)


def test_fixture_present():
    assert (golden.CORPUS / FIXTURE / "spec.json").exists()


@pytest.mark.skip(reason="TODO(arc): implement once detect() recognizes the motif")
def test_detect_fires():
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.layer2_templates.{name} import {camel}Primitive
    # TODO(arc): build a TemplateContext (see glue.py where apply_templates is
    # called) and assert {camel}Primitive().detect(ctx) returns >=1 Match.
    parse_spec(_spec(), strict=False)


@pytest.mark.skip(reason="TODO(arc): assert the motif emits a clean (0,0,*,*) lex on its fixture")
def test_fixture_is_clean():
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    import tempfile
    res = cached_run_once(_spec(), None)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "c.kicad_sch"
        p.write_text(serialize(res.geometry, res.parts, res.catalog, **golden.SERIALIZE_KW))
        lex = tuple(diagnose(p, parse_spec(_spec(), strict=False))["lex"])
    assert lex[:2] == (0, 0), f"motif fixture carries lethal/HARD: {{lex}}"
'''

SPEC_TMPL = '''\
{{
  "_comment": "TODO(arc): {name} motif fixture. Describe the circuit + what the motif must recognize. Replace placeholder parts/nets with the minimal real topology (use REAL stock lib_ids, not Connector_Generic placeholders).",
  "_lib_symbols": {{}},
  "parts": [
    {{ "ref": "U1", "value": "TODO", "symbol": "Device:R", "footprint": "0402",
      "subsystem": "main", "sheet": "main", "at_mm": [100.0, 100.0],
      "purpose": "TODO(arc): replace with the motif's anchor part" }}
  ],
  "nets": [
    {{ "name": "TODO", "nodes": [["U1", "1"]] }}
  ]
}}
'''

README_TMPL = '''\
# {name}

TODO(arc): what circuit this fixture represents, what problem class it exercises,
and the visual convention the motif asserts. Specced in
`design/greenfield/motif_library/research/{family}*.md`.
'''


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name")
    ap.add_argument("--family", default="", help="rc|opamp|bjt|cmp (doc pointer only)")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)

    name = args.name
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
        sys.exit(f"motif name must be snake_case [a-z0-9_], got {name!r}")
    camel = _camel(name)
    var = f"_{name}"
    fam = args.family or "MOTIF_LIBRARY_SPRINT"

    targets = {
        L2 / f"{name}.py": PRIMITIVE_TMPL.format(name=name, camel=camel, var=var, family=fam),
        TESTS / f"test_sch_gd_{name}.py": TEST_TMPL.format(name=name, camel=camel),
        CORPUS / name / "spec.json": SPEC_TMPL.format(name=name),
        CORPUS / name / "README.md": README_TMPL.format(name=name, family=fam),
    }
    for path, body in targets.items():
        if path.exists() and not args.force:
            print(f"  SKIP (exists)  {path}")
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
        print(f"  WROTE          {path}")

    # Patch the registration import into layer2_templates/__init__.py (idempotent).
    init = L2 / "__init__.py"
    text = init.read_text()
    import_line = f"from . import {name} as {var}  # noqa: F401  (motif-library sprint)\n"
    if import_line not in text:
        marker = "from . import bypass_rail as _bypass_rail"
        idx = text.find(marker)
        if idx == -1:
            print(f"  WARN: could not find registration block in {init}; add manually:\n    {import_line.rstrip()}")
        else:
            eol = text.find("\n", idx) + 1
            text = text[:eol] + import_line + text[eol:]
            init.write_text(text)
            print(f"  PATCHED        {init} (+ registration import)")
    else:
        print(f"  SKIP (present) {init} registration import")

    print(f"""
next steps for motif '{name}':
  1. EDIT the fixture     tests/datasets/hand_authored_references/{name}/spec.json
                          (real lib_ids + the minimal topology the motif recognizes)
  2. IMPLEMENT            kicad_mcp/authoring/sch_gd/layer2_templates/{name}.py (detect + emit)
  3. EYEBALL              .venv/bin/python scripts/motif_dev_gate.py {name} --compare-default
  4. UNSKIP + write       tests/test_sch_gd_{name}.py
  5. GOLDEN               SCH_GD_UPDATE_GOLDENS=1 .venv/bin/python -m pytest tests/test_golden_harness.py -k {name}
  6. FULL GATE (PR time)  scripts/sch_gd_gate_train.sh
  7. LOG                  append a dated entry to design/greenfield/motif_library/MOTIF_SPRINT_LOG.md
""")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
