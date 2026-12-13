"""SR-1639 — score the hand-authored references with the ruler that grades against them.

``hand_reference_metrics`` calls ``good_placement.kicad_sch`` "the authoritative
what-good-looks-like" and ``beats_reference`` is built on them, but nobody had
ever scored the TARGET. Under the production lens the 42 loadable references
carry **152 LETHAL / 109 HARD**.

The issue asks for a gate: "a hand reference may not carry a LETHAL". That gate
cannot pass today and a gate that cannot pass is not a gate — so this is a
**ratchet**: every reference's (lethal, hard) is recorded below and may only go
DOWN. A rise fails; a fall fails too, and asks for the row to be re-recorded, so
the ledger cannot drift away from the tree the way the deselect ledger has twice.

What the numbers are NOT: a verdict on the references alone. 69 of the 152
LETHALs — 45 % — are ``inter_net_wire_crossing``, and **none of them sits on a
junction**: they are the ordinary "two nets cross, no dot" drawing, which KiCad
itself reports as no connection (``kicad-cli sch erc --severity-error`` is clean
on tps59124 / tps65263 / lt8640, the three heaviest crossing carriers). That
class is the ruler over-pricing standard practice, not a defect in the drawing;
it is tracked separately. The remaining families (``wire_through_body``,
``wire_over_power_glyph``, ``label_over_label``) are real drawing defects and
belong to whoever redraws those references.

Cost: no emit, no render — 43 checked-in sheets scored twice, ~45 s.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp import schematic_inspect
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.boundary_score import score_schematic

HAND = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"
LEDGER = Path(__file__).resolve().parent / "goldens" / "hand_reference_scores.json"

def _spec_for(d: Path):
    p = d / "spec.json"
    if not p.exists():
        return None
    try:
        return parse_spec(json.loads(p.read_text()), strict=False)
    except Exception:
        return None


def score_reference(d: Path, lens: str = "production"):
    """(lex, {tier:kind -> count}) for one reference under ``lens``."""
    kw = schematic_inspect._lens_kwargs(lens, detect_net_merge=True,
                                        detect_annotation_stack=False)
    sc = score_schematic(d / "good_placement.kicad_sch", spec=_spec_for(d),
                         crossing_needs_junction=True, **kw)  # SR-1699, as the script
    kinds: dict[str, int] = {}
    for v in list(sc.lethal) + list(sc.hard):
        k = f"{v.tier.name.lower()}:{v.kind.value}"
        kinds[k] = kinds.get(k, 0) + 1
    return tuple(sc.lex_tuple()), kinds


def references() -> list[Path]:
    return sorted(d for d in HAND.iterdir()
                  if d.is_dir() and (d / "good_placement.kicad_sch").exists())


@pytest.fixture(scope="module")
def ledger() -> dict:
    assert LEDGER.exists(), f"missing reference ledger: {LEDGER}"
    return json.loads(LEDGER.read_text())


@pytest.fixture(scope="module")
def observed() -> dict:
    out = {}
    for d in references():
        lex, kinds = score_reference(d)
        out[d.name] = {"production": list(lex), "kinds": kinds}
    return out


def test_the_ledger_covers_every_reference(ledger):
    on_disk = {d.name for d in references()}
    recorded = set(ledger["references"])
    assert on_disk <= recorded, (
        f"references with no ledger row (score them and record): "
        f"{sorted(on_disk - recorded)}")
    assert recorded <= on_disk, (
        f"ledger rows for references that are gone: "
        f"{sorted(recorded - on_disk)}")
    # SR-1625: an unparseable sheet used to be a ledger row of its own. Every
    # reference loads now (test_hand_references_parse_1625), so none may be.
    assert not ledger.get("unloadable"), ledger["unloadable"]


def test_no_reference_gets_worse(ledger, observed):
    """The ratchet. A reference's (lethal, hard) may only fall."""
    worse, better = [], []
    for fx, row in sorted(observed.items()):
        rec = ledger["references"].get(fx)
        if rec is None:
            continue                      # covered by the coverage test above
        got, want = tuple(row["production"][:2]), tuple(rec["production"][:2])
        if got > want:
            worse.append(f"{fx}: lethal/HARD {want} -> {got}")
        elif got < want:
            better.append(f"{fx}: lethal/HARD {want} -> {got}")
    assert not worse, (
        "a hand reference got WORSE under the production ruler — either the "
        "reference was edited or a rule changed:\n  " + "\n  ".join(worse))
    assert not better, (
        "a hand reference IMPROVED — lock it in by re-recording its row "
        "(scripts/score_hand_references.py --update):\n  " + "\n  ".join(better))


def test_the_crossing_class_is_junction_free(ledger):
    """The measurement that says 45 % of the LETHALs are the ruler, not the
    drawing: every ``inter_net_wire_crossing`` the references carry is a
    crossing with NO junction — no connection, in KiCad and in convention."""
    assert ledger["inter_net_wire_crossing"]["on_a_junction"] == 0
    total = sum(r["kinds"].get("lethal:inter_net_wire_crossing", 0)
                for r in ledger["references"].values())
    assert total == ledger["inter_net_wire_crossing"]["total"]


def _script_collect() -> dict:
    import importlib.util
    path = Path(__file__).resolve().parent.parent / "scripts" / "score_hand_references.py"
    spec = importlib.util.spec_from_file_location("_score_hand_references_2451", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.collect()


def test_every_recorded_column_matches_the_scorer(ledger):
    """SR-2451 — the ratchet above reads only ``production[:2]``; the ledger also
    records production SOFT/COSMETIC, the whole ``eyeball`` lex, the kinds and the
    junction count, and with nothing reading them 17 of 43 rows drifted several
    rulers behind (eyeball LETHAL off by up to 3). Every recorded column is now
    held EXACTLY to what ``scripts/score_hand_references.py`` writes, so a scorer
    change that moves any of them must re-record the ledger in the same PR."""
    fresh = _script_collect()
    got_refs = fresh["references"]
    stale = [  # a row missing from either side is the coverage test's job
        f"{fx}.{col}: recorded {rec.get(col)} -> scorer {got_refs[fx].get(col)}"
        for fx, rec in sorted(ledger["references"].items()) if fx in got_refs
        for col in sorted(set(rec) | set(got_refs[fx]))
        if rec.get(col) != got_refs[fx].get(col)]
    stale += [f"{key}: recorded {ledger.get(key)} -> scorer {fresh.get(key)}"
              for key in ("inter_net_wire_crossing", "unloadable")
              if ledger.get(key) != fresh.get(key)]
    assert not stale, (
        "hand_reference_scores.json is stale against the scorer — re-record it "
        "(scripts/score_hand_references.py --update) and say in the PR why the "
        "rows moved:\n  " + "\n  ".join(stale))
