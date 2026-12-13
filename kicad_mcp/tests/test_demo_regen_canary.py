"""SR-986 — kicad_demos regeneration canaries (the held-out real-design floor).

Everything the 2026-08 aesthetics arc found (SR-968 multi-unit net bonding, SR-972
root-page-only renders, SR-984 label-stack blindness) was caught by ONE method:
regenerate a REAL design from its netlist through ``build_project`` and grade
it with (a) netlist PARTITION equivalence — pin-set partitions, never
name-string compares — and (b) the diagnose lex. Synthetic fixtures missed all
three because they don't carry real-world shapes: multi-unit valves/buffers,
interior-pin symbols, padless mounting holes, 40-pin sockets.

This file canonizes that instrument. The inputs are COMMITTED snapshots
(``tests/fixtures/demo_regen/<demo>/``): the spec extracted from the demo's
kicad-cli netlist, a per-unit (SR-229) variant of it, and the demo's small
project symbol/footprint libs — so the lane runs on every runner without the
340 MB local-only ``kicad_demos/`` tree. The 2026-08-20 baseline
(``tests/goldens/demo_regen/baseline.json``) records the honest matrix:

* **naive spec (one entry per multi-unit part)**: refused via the SR-975
  ``MultiUnitEmissionError`` gate until SR-1862, which rewrites it to the
  per-unit form before the gate. The lock is now that the rewrite lands on
  EXACTLY the committed per-unit spec, so the naive cell is the per-unit cell
  below and inherits its exact-partition / zero-ERC gate. That is the
  re-adjudication against the silent-wrong-netlist class the gate exists to
  stop (SR-968: legacy shipped ecc83 2/9 with 2 net merges, ``ok: True``).
* **per-unit spec (SR-229 entries)**: BOTH engines build it (sch_gd since
  SR-1038). sch_gd is gated EXACT — partitions equal, ERC errors zero. Legacy
  is ratcheted, not gated at zero: partitions_matched must not drop,
  partitions_extra and the ERC error count must not rise, the diagnose
  (lethal, hard, soft) must not rise.

**SR-1042 — why the legacy ERC cell exists.** A unit-0 COMMON pin (a quad
buffer's VCC/GND, declared outside any gate unit) is DRAWN by KiCad on every
placed unit, but the SR-229 expansion bound it to the lowest alias only. The
sibling renderings came out unlabelled and each became its own
``unconnected-(U2D-VCC-Pad14)`` net: 6 ``different_unit_net`` ERC errors on
pic_programmer, on BOTH engines. Partition equivalence was BLIND to it — those
auto-nets have one node each, so they never form a >=2-node partition and the
netlist read 34/34 while the sheet was wrong. Hence the ERC cell added here.
sch_gd (the default) went 6 ERC errors → 0 with its lex unchanged.

**SR-1101 — the legacy lex, and why it is back under its pre-SR-1042 lethal.**
Bonding every rendering costs six more power glyphs on an already-crowded
auto-placed sheet, and SR-1042 re-recorded this cell UP to absorb where they
landed: (24, 118, 111, 89) → (25, 122, 111, 94), +1 ``power_glyph_on_body``
(the scorer's LETHAL "reads as the rail bonded to the part" visual short, on
U2#u3's GND glyph over R21) and +4 ``wire_through_own_power_body``. A LETHAL
absorbed into a ratchet is not a resting state, so SR-1101 fixed it where it
actually came from: the legacy power-glyph placement searched outward from the
pin for a cell clear of PINS and LABEL STUBS and never looked at BODIES. It now
repairs such a glyph onto the nearest already-cleared cell no foreign body sits
under — see ``test_power_glyph_body_repair`` for the predicate, its exemptions
and the measured alternatives.

So this cell now reads (24, 123, 111, 95): the lethal is back to its pre-SR-1042
count, and the +1 hard is the pierce the relocated glyph picks up in exchange
(the repair declines any relocation whose longer wire would cross a body or a
foreign net, which is what stops it trading a lethal for two). ``pic_programmer``
is still one lethal ``power_glyph_on_body`` — U2#u4's GND glyph over R9,
PRE-SR-1042 and not this arc's — because R9 sits squarely in that pin's outward
column: every cell clear of R9's BODY is on the far side of it, so the repair
would have to run the glyph's wire straight through R9. It declines, and the
pre-existing lethal stands rather than being traded for a worse one.

**SR-1547 — POWER_SYMBOL×LABEL priced (2026-09-12).** A rail glyph drawn on a
foreign net's label text is now LETHAL ``power_glyph_on_label`` in the diagnose
lens (it reads as the rail on that net; 29 of 205 such pairs were judged lethal
in the SR-1553 calibration). Three cells re-priced, not rebuilt — the identical
emit diagnosed with the pre-SR-1547 scorer is recorded in each cell's
``note_1547``: pic_programmer sch_gd +3 LETHAL (two GND apexes on Net-(U4-Vc), a
GND glyph over Net-(D11-A)), pic_programmer legacy +5 LETHAL (+5 SOFT), ecc83
legacy +1 LETHAL; every one eyeballed on a crop. The legacy cells' HARD counts
(123 -> 108, 18 -> 12) had already fallen on ``main`` — the ``<=`` ratchet never
surfaced it — and are recorded at the measured value.

Re-record: rebuild ``baseline.json`` from a fresh measurement (the
``build_986_fixtures``/``probe_986_perunit`` scripts' logic lives in this
file's helpers) with a reviewed diff — improvements are re-recorded manually,
the floor-baseline convention. A RISE needs an adjudication like the SR-1042
paragraph above, naming what got better in exchange.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

FIX = Path(__file__).resolve().parent / "fixtures/demo_regen"
BASELINE = json.loads(
    (Path(__file__).resolve().parent / "goldens/demo_regen/baseline.json")
    .read_text())

DEMOS = sorted(BASELINE)
ENGINES = ("sch_gd",)   # the legacy engine was removed in SR-1732

_KICAD_CLI = shutil.which("kicad-cli") or (
    str(Path("~/.local/bin/kicad-cli").expanduser())
    if Path("~/.local/bin/kicad-cli").expanduser().exists() else None)


def _spec(demo: str, form: str) -> dict:
    fname = "spec.json" if form == "naive" else "spec_units.json"
    return json.loads((FIX / demo / fname).read_text())


def _stage(demo: str, monkeypatch) -> None:
    lib = FIX / demo / "lib"
    monkeypatch.setenv("KICAD_SYMBOL_DIR", str(lib))
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(lib))


def _levers(demo: str, engine: str) -> dict | None:
    """SR-1155: the sch_gd levers this demo's cell was RECORDED with.

    Declared in ``baseline.json`` beside the numbers they produced, so the
    golden says what made it rather than leaving the reader to infer it from
    a call site. ``None``/absent ⇒ the literally bare call.

    ⚠ Pinning a lever sets ``overriding`` in ``run_on_spec`` and BYPASSES
    auto-selection, so this is per demo and never blanket. Measured: ecc83 is
    **17 parts**, under ``_AUTO_LEVER_MAX_PARTS = 30``, and its build reports
    ``lever_selection {ran: true, reason: "selected", combo:
    {decap_anchor: true}}`` — it really does sweep and really does pick
    something, so pinning a lever on it would silently throw that pick away.
    pic_programmer is 60 parts and reports ``size_gate``: nothing is being
    selected there, so there is no pick to lose.
    """
    if engine != "sch_gd":
        return None
    return (BASELINE[demo]["per_unit"]["sch_gd"].get("levers")) or None


def _build(demo: str, spec: dict, engine: str, out_dir: str):
    from kicad_mcp.authoring.project_builder import build_project
    kw = {}
    lev = _levers(demo, engine)
    if lev:
        kw["sch_gd_levers"] = lev
    return build_project(spec=spec, out_dir=out_dir, project_name=demo,
                         engine=engine, place_board=True, **kw)


def _partitions(spec: dict, sch: Path, td: Path) -> tuple[int, int, int]:
    """(total, matched, extra) — spec pin-set partitions vs the EMITTED
    sheet's kicad-cli netlist partitions, restricted to spec refs. Partition
    sets only; net names are never compared (wireseg_net ≠ spec net)."""
    xml2 = td / "regen.xml"
    subprocess.run([_KICAD_CLI, "sch", "export", "netlist", "--format",
                    "kicadxml", "-o", str(xml2), str(sch)],
                   check=True, capture_output=True, timeout=120)
    refs = {p["ref"] for p in spec["parts"]}
    emitted = set()
    for net in ET.parse(xml2).findall(".//net"):
        nodes = frozenset((n.get("ref"), str(n.get("pin")))
                          for n in net.findall("node") if n.get("ref") in refs)
        if len(nodes) >= 2:
            emitted.add(nodes)
    wanted = {frozenset((nd[0], str(nd[1])) for nd in net["nodes"])
              for net in spec["nets"]}
    return len(wanted), len(wanted & emitted), len(emitted - wanted)


def _erc(sch: Path, td: Path) -> tuple[int, dict[str, int]]:
    """(error count, {type: n}) from ``kicad-cli sch erc --severity-error``.

    SR-1042 made this a graded cell. ERC is the schematic's completeness signal:
    the partition compare above is blind to a pin that KiCad renders but
    nothing labels (the sibling renderings of a unit-0 COMMON pin each became
    their own single-node ``unconnected-(U2D-VCC-Pad14)`` net, which never
    forms a >=2-node partition), so the netlist read 34/34 while the sheet
    carried 6 ``different_unit_net`` errors on BOTH engines.
    """
    rpt = td / "erc.json"
    # check=False: --exit-code-violations makes a NONZERO exit the normal
    # result whenever the sheet has any violation, which is the measurement.
    subprocess.run([_KICAD_CLI, "sch", "erc", "--format", "json",
                    "--severity-error", "--exit-code-violations",
                    "-o", str(rpt), str(sch)], check=False,
                   capture_output=True, timeout=180)
    kinds: dict[str, int] = {}
    for sheet in json.loads(rpt.read_text()).get("sheets", []):
        for v in sheet.get("violations", []):
            kinds[v.get("type")] = kinds.get(v.get("type"), 0) + 1
    return sum(kinds.values()), kinds


# --- the naive-spec gate lock ------------------------------------------------

@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("demo", DEMOS)
def test_naive_spec_verdict_is_locked(demo, engine, monkeypatch):
    """The naive extraction (one entry per multi-unit part) is EXPANDED to the
    per-unit form before the gate (SR-1862) — and to exactly the committed
    per-unit spec, so what a naive build ships is the artifact
    ``test_per_unit_sch_gd_exact`` holds to exact partitions and zero ERC
    errors. That equality is the re-adjudication the SR-975 lock asked for: the
    naive form never reaches the coincident-unit emit that bonded nets (SR-968).

    A ``CircuitSpec`` (nothing to rewrite) still gets the structured refusal.
    """
    from kicad_mcp.authoring.multi_unit_gate import (
        MultiUnitEmissionError,
        check_multi_unit_emission,
        expand_single_entry_multi_unit,
    )
    from kicad_mcp.authoring.pcb_writer import parse_spec

    expect = BASELINE[demo]["naive"][engine]
    assert expect["verdict"] == "expanded_to_per_unit", (
        "baseline drift: update this test's contract alongside the gate")
    _stage(demo, monkeypatch)
    spec = _spec(demo, "naive")
    expanded, warnings = expand_single_entry_multi_unit(spec)
    assert expanded == _spec(demo, "per_unit")
    assert [w.split(":", 2)[1].split()[0] for w in warnings] == expect["refs"]
    check_multi_unit_emission(parse_spec(expanded, strict=False), None, engine)

    with pytest.raises(MultiUnitEmissionError) as exc:
        check_multi_unit_emission(parse_spec(spec, strict=False), None, engine)
    assert exc.value.refs == expect["refs"]


# --- the per-unit (SR-229) matrix ----------------------------------------------

#: SR-2755 — remove when SR-2761 lands. ecc83's P2 pin-1 net is drawn as a wire from
#: the pin tip back 3.81 mm along the 6.35 mm pin, where the vertical net joins
#: it at a junction — mid-pin, not at the tip; pic_programmer's C7 pin 2 carries
#: a wire from the tip up the pin to the plate, where the net turns off to the
#: socket (both rendered 2026-11-16). The ink-lens reporter
#: ``wire_along_own_pin`` names them; both sheets are byte-identical to the PR's
#: base, so these are existing defects newly exposed, owned by the emitter fix
#: SR-2761. At most this many such HARDs are taken off the tier tuple before the
#: ratchet; every other HARD is still ratcheted, and a further one fails.
#:
#: SR-3634: ecc83 2. SR-3535's honest crossing count (``same_ink.COUNT_ON_DRAWN_LINE``)
#: picks another placement: P2 and P3 (both CONN_2) move, P2's pin-1 run now
#: covers its whole 6.35 mm pin, and P3's pin-1 net is drawn 3.81 mm back along
#: its own. Same defect class, same owner (SR-2822). With the flag off at
#: SR-3535's merge (ef4064d2) the count is 1 again. SOFT improves 10 -> 8.
_WIRE_ALONG_OWN_PIN_2761 = {"ecc83": 2, "pic_programmer": 1}

@pytest.mark.skipif(_KICAD_CLI is None, reason="kicad-cli not installed")
@pytest.mark.parametrize("demo", DEMOS)
def test_per_unit_sch_gd_exact(demo, monkeypatch):
    """sch_gd builds the SR-229 form (SR-1038: per-unit placement aliases at glue
    entry, real shared Reference + ``(unit N)`` restored at serialize) and its
    netlist is EXACT — partitions are gated at equality, not ratcheted: this
    engine never shipped a bonded multi-unit netlist and must not start. The
    diagnose (lethal, hard, soft) tier tuple is RATCHETED; improvements
    re-record."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose

    expect = BASELINE[demo]["per_unit"]["sch_gd"]
    assert expect["verdict"] == "built"
    _stage(demo, monkeypatch)
    spec = _spec(demo, "per_unit")
    with tempfile.TemporaryDirectory() as td:
        r = _build(demo, spec, engine="sch_gd", out_dir=td)
        assert r.get("ok"), f"{demo}: sch_gd per-unit build stopped: {r.get('reason')}"
        sch = Path(r["files"]["sch"])
        total, matched, extra = _partitions(spec, sch, Path(td))
        diag = diagnose(sch, parse_spec(spec, strict=False))
        lex = list(diag["lex"])
        n_along = sum(1 for v in diag["violations"] if v["kind"] == "wire_along_own_pin")
        n_erc, erc_kinds = _erc(sch, Path(td))

    assert total == expect["partitions_total"], (
        f"{demo}: partition universe moved ({total} vs recorded "
        f"{expect['partitions_total']}) — the committed spec changed?")
    assert n_erc == expect["erc_error_count"] == 0, (
        f"{demo}: sch_gd per-unit ERC errors {expect['erc_error_count']}"
        f"→{n_erc} {erc_kinds} — this engine emits the multi-unit demos "
        "ERC-clean since SR-1042 and must stay there")
    assert (matched, extra) == (total, 0), (
        f"{demo}: sch_gd multi-unit netlist not exact — matched {matched}/{total}, "
        f"extra {extra}. A net-bonding regression on the real design.")
    allow = _WIRE_ALONG_OWN_PIN_2761.get(demo, 0)
    assert n_along <= allow, (
        f"{demo}: {n_along} wire_along_own_pin, SR-2761 exempts {allow}")
    lex[1] -= n_along
    assert tuple(lex[:3]) <= tuple(expect["lex"][:3]), (
        f"{demo}: diagnose tier tuple rose {tuple(expect['lex'][:3])}"
        f"→{tuple(lex[:3])}")


