"""SR-1102 / SR-1411 — R25 net intent rides as HIDDEN symbol properties, on both engines.

The legacy writer emitted ``NetSpec.driver`` / ``.consumers`` / ``.purpose`` as
free ``(text "Driver: <net>: …" … (hide yes))`` items and believed them hidden.
KiCad ignores ``hide`` on a standalone text item (it honours it on a symbol
PROPERTY), so every legacy schematic with R25 intent drew the metadata — 15
real violations, 7 HARD, on 9 corpus fixtures (SR-1411) — and sch_gd, which
emitted nothing (SR-1102 defect 1), could not port the emission without
importing them.

Decision (2026-09-06): the carrier is a hidden custom property on a symbol
INSTANCE, one per net per kind — ``MCP_NetDriver:<net>`` /
``MCP_NetConsumers:<net>`` / ``MCP_NetPurpose:<net>`` — hung on the net's
driver part (else its first participating part). ``LengthClass`` stays a
visible free text by design; ``show_purpose=True`` keeps its visible legend.
The extractor reads the properties and still accepts the old text as a
fallback for the checked-in legacy references.

What is pinned here:

* both engines emit the properties, hidden, on the right carrier, and emit
  NO ``Driver:`` / ``Consumers:`` / hidden ``Purpose:`` text;
* ``kicad-cli sch export svg`` does not draw them (unique payloads, symbol-
  instance properties — the two false starts in SR-1411 were a ``lib_symbols``
  injection and a substring match), while the old text form IS drawn;
* the extractor round-trips them from both engines, reads the old text as a
  fallback, and lets a property win over a text;
* the properties are not ink to the scorer either: stripping them from an
  emitted sheet leaves the lex tuple byte-for-byte identical, on both engines;
* the legacy engine's 15 violations are gone — no scored item is an R25 text.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.project_builder import build_project
from kicad_mcp.authoring.sch.emit import (
    net_intent_properties,
    net_intent_property_name,
    parse_net_intent_property_name,
)
from kicad_mcp.authoring.sch_extractor import extract_spec

_SPEC = {
    "parts": [
        {"ref": "U1", "value": "MCU", "footprint": "SOIC-8", "at_mm": [100, 50]},
        {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [120, 50]},
        {"ref": "R2", "value": "10k", "footprint": "0603", "at_mm": [130, 50]},
    ],
    "nets": [
        {"name": "CLK", "nodes": [["R1", "1"], ["U1", "3"]],
         "driver": "U1/3", "consumers": ["R1/1"],
         "length_class": "short", "purpose": "10MHz system clock"},
        # No driver: the carrier is the first participating part (R1).
        {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"]],
         "consumers": ["R2/1"]},
        {"name": "GND", "nodes": [["R2", "2"], ["U1", "8"]]},
    ],
}

_R25_TEXT_RE = re.compile(r'\(text "((?:Driver|Consumers|Purpose):[^"]*)"')
_PROP_RE = re.compile(
    r'\(property "(MCP_Net[^"]+)" "([^"]*)"\n\s*\(at [^)]*\)\n\s*\(effects ([^\n]*)\)')


_FROZEN = Path(__file__).resolve().parent / "fixtures" / "frozen_legacy" / "r25"


def _build(engine: str, tmp_path: Path, spec: dict = _SPEC) -> tuple[Path, str]:
    """``engine="legacy"`` reads a FROZEN legacy build (SR-1732 deleted the writer; the
    extractor still has to read the files it wrote, and users still have them). The three
    variants these tests use were generated from ``main`` just before the deletion; the
    spec each came from is committed beside it, and a spec that matches none raises."""
    if engine == "legacy":
        for f in sorted(_FROZEN.glob("*.spec.json")):
            if json.loads(f.read_text()) == json.loads(json.dumps(spec)):
                stem = f.name.replace(".spec.json", "")
                sch = tmp_path / "rt_legacy.kicad_sch"
                sch.write_text((_FROZEN / f"{stem}.kicad_sch").read_text())
                # kicad-cli names nets from the project, as it did beside the real build
                (tmp_path / "rt_legacy.kicad_pro").write_text(
                    (_FROZEN / f"{stem}.kicad_pro").read_text())
                return sch, sch.read_text()
        msg = f"no frozen legacy build for this spec under {_FROZEN} (SR-1732)"
        raise FileNotFoundError(msg)
    res = build_project(spec, tmp_path, project_name=f"rt_{engine}", engine=engine)
    sch = Path(res["files"]["sch"])
    return sch, sch.read_text()


def _carriers(sch_text: str) -> dict[str, list[str]]:
    """``{Reference: [net-intent property names]}`` per emitted symbol block."""
    out: dict[str, list[str]] = {}
    for m in re.finditer(r'\(symbol\n\t\t\(lib_id "[^"]+"\)(.*?)\n\t\)', sch_text, re.DOTALL):
        body = m.group(1)
        ref = re.search(r'\(property "Reference" "([^"]+)"', body).group(1)
        names = re.findall(r'\(property "(MCP_Net[^"]+)"', body)
        if names:
            out.setdefault(ref, []).extend(names)
    return out


# --- the carrier helper ------------------------------------------------------

def test_property_name_round_trips_and_keeps_a_colon_in_the_net_name():
    assert net_intent_property_name("driver", "CLK") == "MCP_NetDriver:CLK"
    assert parse_net_intent_property_name("MCP_NetDriver:CLK") == ("driver", "CLK")
    assert parse_net_intent_property_name("MCP_NetConsumers:A:B") == ("consumers", "A:B")
    assert parse_net_intent_property_name("MCP_NetPurpose:X") == ("purpose", "X")
    for other in ("Reference", "MCP_Criticality", "MCP_NetDriver", "MCP_NetDriver:",
                  "Driver:CLK", "MCP_NetLength:CLK"):
        assert parse_net_intent_property_name(other) is None, other


def test_carrier_is_the_driver_part_else_the_first_on_sheet_participant():
    got = net_intent_properties(_SPEC["nets"], {"U1", "R1", "R2"})
    assert got == {
        "U1": {"MCP_NetDriver:CLK": "U1/3", "MCP_NetConsumers:CLK": "R1/1",
               "MCP_NetPurpose:CLK": "10MHz system clock"},
        "R1": {"MCP_NetConsumers:MID": "R2/1"},
    }
    # The driver lives on another sheet: fall back to the first on-sheet node
    # (R1, node order), so the sub-sheet says only what is true there.
    got = net_intent_properties(_SPEC["nets"], {"R1", "R2"})
    assert got["R1"]["MCP_NetDriver:CLK"] == "U1/3"
    # No participant on this sheet at all: nothing carried.
    assert net_intent_properties(_SPEC["nets"], {"C9"}) == {}


def test_carrier_helper_accepts_dict_nodes_and_netspec_objects():
    circuit = parse_spec(_SPEC, strict=False)
    from_specs = net_intent_properties(circuit.nets, {"U1", "R1", "R2"})
    dict_nodes = [{**n, "nodes": [{"ref": r, "pin": p} for r, p in n["nodes"]]}
                  for n in _SPEC["nets"]]
    assert net_intent_properties(dict_nodes, {"U1", "R1", "R2"}) == from_specs
    assert from_specs["U1"]["MCP_NetDriver:CLK"] == "U1/3"


# --- emission, both engines --------------------------------------------------

@pytest.mark.parametrize("engine", ["legacy", "sch_gd"])
def test_both_engines_emit_the_properties_hidden_on_the_carrier_symbol(engine, tmp_path):
    _sch, txt = _build(engine, tmp_path)
    props = {name: (val, eff) for name, val, eff in _PROP_RE.findall(txt)}
    assert set(props) == {"MCP_NetDriver:CLK", "MCP_NetConsumers:CLK",
                          "MCP_NetPurpose:CLK", "MCP_NetConsumers:MID"}, props
    assert props["MCP_NetDriver:CLK"][0] == "U1/3"
    assert props["MCP_NetConsumers:CLK"][0] == "R1/1"
    assert props["MCP_NetPurpose:CLK"][0] == "10MHz system clock"
    assert props["MCP_NetConsumers:MID"][0] == "R2/1"
    for name, (_val, eff) in props.items():
        assert "(hide yes)" in eff, (name, eff)
    carriers = _carriers(txt)
    assert sorted(carriers["U1"]) == ["MCP_NetConsumers:CLK", "MCP_NetDriver:CLK",
                                      "MCP_NetPurpose:CLK"]
    assert carriers["R1"] == ["MCP_NetConsumers:MID"]
    assert "R2" not in carriers


@pytest.mark.parametrize("engine", ["legacy", "sch_gd"])  # legacy: the frozen build
def test_no_engine_emits_the_r25_free_text_any_more(engine, tmp_path):
    """THE SR-1411 fix on legacy, and the SR-1102 defect-1 closure on sch_gd
    WITHOUT importing the ink: no ``Driver:`` / ``Consumers:`` / ``Purpose:``
    text at all (the purpose is not opted in as a legend here)."""
    _sch, txt = _build(engine, tmp_path)
    assert _R25_TEXT_RE.findall(txt) == []


def test_a_net_with_no_intent_carries_nothing():
    _spec = {"parts": _SPEC["parts"],
             "nets": [{"name": "GND", "nodes": [["R2", "2"], ["U1", "8"]]}]}
    assert net_intent_properties(_spec["nets"], {"U1", "R2"}) == {}


# --- the ink oracle -----------------------------------------------------------

def _kicad_cli() -> str | None:
    try:
        from kicad_mcp.cli import find_kicad_cli
        return find_kicad_cli()
    except Exception:
        return shutil.which("kicad-cli")


def _svg_of(sch: Path) -> str:
    out = sch.parent / f"{sch.stem}_svg"
    out.mkdir(exist_ok=True)
    r = subprocess.run([_kicad_cli(), "sch", "export", "svg", "-o", str(out),
                        "--no-background-color", str(sch)],
                       capture_output=True, text=True, timeout=300, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    return "\n".join(p.read_text() for p in out.glob("*.svg"))


@pytest.mark.skipif(_kicad_cli() is None, reason="kicad-cli not on PATH")
def test_kicad_does_not_draw_the_properties_but_did_draw_the_old_text(tmp_path):
    """Unique payloads, on SYMBOL-INSTANCE properties, checked for ABSENCE in
    the SVG against a visible control in the same export — and the pre-SR-1411
    text form of the same payloads, ``(hide yes)`` and all, checked for
    PRESENCE. Both halves in one file so the oracle is the same export."""
    pay = {"driver": "ZQXDRV7719", "consumers": "ZQXCNS7719", "purpose": "ZQXPRP7719"}
    spec = json.loads(json.dumps(_SPEC))
    spec["nets"][0]["purpose"] = pay["purpose"]
    sch, txt = _build("legacy", tmp_path, spec)
    txt = (txt.replace('"MCP_NetDriver:CLK" "U1/3"',
                       f'"MCP_NetDriver:CLK" "{pay["driver"]}"')
              .replace('"MCP_NetConsumers:CLK" "R1/1"',
                       f'"MCP_NetConsumers:CLK" "{pay["consumers"]}"'))
    assert all(v in txt for v in pay.values())
    sch.write_text(txt)
    svg = _svg_of(sch)
    assert "LengthClass" in svg, "control: the visible legend must be drawn"
    for kind, v in pay.items():
        assert v not in svg, f"{kind} property payload was DRAWN"

    # The old carrier: legacy's exact pre-SR-1411 text blocks, hide clause included.
    body = txt.rstrip()
    assert body.endswith(")")
    inject = "".join(
        f'\n\t(text "{t}"\n\t\t(at 20 {20 + 5 * i} 0)\n'
        f'\t\t(effects (font (size 1.0 1.0) (italic yes)) (justify left) (hide yes))\n'
        f'\t\t(uuid "0e5e5a5e-1411-4000-8000-{i:012d}")\n\t)'
        for i, t in enumerate([f"Driver: CLK: {pay['driver']}",
                               f"Consumers: CLK: {pay['consumers']}",
                               f"Purpose: CLK: {pay['purpose']}"]))
    old = sch.parent / "old_carrier.kicad_sch"
    old.write_text(body[:-1] + inject + "\n)\n")
    svg_old = _svg_of(old)
    for kind, v in pay.items():
        assert v in svg_old, f"{kind}: the old 'hidden' text is NOT drawn — SR-1411's premise moved"


# --- the extractor ------------------------------------------------------------

@pytest.mark.parametrize("engine", ["legacy", "sch_gd"])
def test_extract_spec_round_trips_driver_consumers_purpose_from_both_engines(engine, tmp_path):
    """Exact recovery on both engines.

    ``MID`` is asserted only where the extractor sees its label: sch_gd draws
    a 2-node net as a bare wire with no label, so it re-extracts as
    ``Net-(R1-Pad2)`` and no net-level metadata — property OR the old text —
    can bind to it. That is the pre-existing unlabelled-net limitation of
    ``extract_spec``, not the carrier (the property is in the file; the
    emission test above pins it)."""
    sch, _txt = _build(engine, tmp_path)
    by = {n["name"]: n for n in extract_spec(sch)["nets"]}
    assert by["CLK"]["driver"] == "U1/3"
    assert by["CLK"]["consumers"] == ["R1/1"]
    assert by["CLK"]["purpose"] == "10MHz system clock"
    assert "show_purpose" not in by["CLK"], "hidden carrier ⇒ not a legend"
    if "MID" in by:
        assert by["MID"]["consumers"] == ["R2/1"]
        assert "driver" not in by["MID"]
    else:
        assert engine == "sch_gd", "legacy labels MID"
    for k in ("driver", "consumers", "purpose"):
        assert k not in by["GND"], k
    if engine == "legacy":
        assert by["MID"]["consumers"] == ["R2/1"]
        assert by["CLK"]["length_class"] == "short"


def test_extractor_still_reads_the_old_text_carrier_as_a_fallback(tmp_path):
    """The 12 checked-in legacy references (`*/{initial,hand_wired}`) carry the
    pre-SR-1411 text; they must keep round-tripping without a regen."""
    sch, txt = _build("legacy", tmp_path)
    stripped = re.sub(r'\t\t\(property "MCP_Net[^"]+" "[^"]*"\n\t\t\t\(at [^\n]*\n'
                      r'\t\t\t\(effects [^\n]*\n\t\t\)\n', "", txt)
    assert "MCP_Net" not in stripped
    body = stripped.rstrip()
    assert body.endswith(")")
    inject = "".join(
        f'\n\t(text "{t}"\n\t\t(at 20 {20 + 5 * i} 0)\n'
        f'\t\t(effects (font (size 1.0 1.0) (italic yes)) (justify left) (hide yes))\n'
        f'\t\t(uuid "0e5e5a5e-1411-4000-8000-{i:012d}")\n\t)'
        for i, t in enumerate(["Driver: CLK: U1/3", "Consumers: CLK: R1/1,R2/1",
                               "Purpose: CLK: old prose"]))
    sch.write_text(body[:-1] + inject + "\n)\n")
    by = {n["name"]: n for n in extract_spec(sch)["nets"]}
    assert by["CLK"]["driver"] == "U1/3"
    assert by["CLK"]["consumers"] == ["R1/1", "R2/1"]
    assert by["CLK"]["purpose"] == "old prose"
    assert "show_purpose" not in by["CLK"]
    # …and the fallback texts are NOT re-surfaced as free annotations.
    assert not any(a["text"].startswith(("Driver:", "Consumers:", "Purpose:"))
                   for a in extract_spec(sch).get("annotations", []))


def test_a_property_wins_over_a_stale_text_for_the_same_net(tmp_path):
    sch, txt = _build("legacy", tmp_path)
    body = txt.rstrip()
    inject = ('\n\t(text "Driver: CLK: R9/9"\n\t\t(at 20 20 0)\n'
              '\t\t(effects (font (size 1.0 1.0)) (justify left) (hide yes))\n'
              '\t\t(uuid "0e5e5a5e-1411-4000-8000-000000000099")\n\t)')
    sch.write_text(body[:-1] + inject + "\n)\n")
    by = {n["name"]: n for n in extract_spec(sch)["nets"]}
    assert by["CLK"]["driver"] == "U1/3"


def test_a_visible_purpose_legend_reads_back_as_show_purpose(tmp_path):
    spec = json.loads(json.dumps(_SPEC))
    spec["nets"][0]["show_purpose"] = True
    sch, _txt = _build("legacy", tmp_path, spec)
    by = {n["name"]: n for n in extract_spec(sch)["nets"]}
    assert by["CLK"]["purpose"] == "10MHz system clock"
    assert by["CLK"].get("show_purpose") is True


# --- not ink to the scorer either ----------------------------------------------

def _lex_of(sch: Path, spec: dict) -> tuple:
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    return tuple(diagnose(sch, parse_spec(spec, strict=False))["lex"])


def _strip_props(txt: str) -> str:
    out = re.sub(r'\t\t\(property "MCP_Net[^"]+" "[^"]*"\n\t\t\t\(at [^\n]*\n'
                 r'\t\t\t\(effects [^\n]*\n\t\t\)\n', "", txt)
    assert out != txt
    return out


@pytest.mark.parametrize("engine", ["legacy", "sch_gd"])
def test_the_properties_change_no_scored_ink(engine, tmp_path):
    """Strip every net-intent property from the emitted sheet and re-score
    with every eyeball detector ON: identical lex on both engines."""
    sch, txt = _build(engine, tmp_path)
    with_props = _lex_of(sch, _SPEC)
    bare = sch.parent / "bare.kicad_sch"
    bare.write_text(_strip_props(txt))
    assert _lex_of(bare, _SPEC) == with_props


