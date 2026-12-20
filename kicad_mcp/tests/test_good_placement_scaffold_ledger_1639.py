"""Score ledger for the generated ``good_placement`` scaffold sheets (SR-1639, #195).

``datasets/hand_authored_references/<part>/good_placement.kicad_sch`` is
**emitter output**, not a drawing anybody made: the hand work in a
``good_placement`` project is the BOARD placement, and the sheet beside it was
generated. The human reference drawings are the 18 ``hand_wired.kicad_sch``
sheets, which is what ``hand_reference_metrics`` and the scorecard read. This
file used to call these sheets "hand references"; nothing it records says how
the ruler prices a human drawing.

What it is for: 43 real, checked-in sheets that do not change, scored by the
production ruler, so a scorer change that moves any of them shows up as a named
row. It is a **ratchet**: each sheet's (lethal, hard) is recorded and may only
go DOWN. A rise fails; a fall fails too, and asks for the row to be re-recorded,
so the ledger cannot drift away from the tree.

There is NO ratchet of this kind over the 18 ``hand_wired`` sheets.

Cost: no emit, no render: 43 checked-in sheets scored twice, ~45 s.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp import schematic_inspect
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.boundary_score import score_schematic

HAND = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"
LEDGER = Path(__file__).resolve().parent / "goldens" / "good_placement_scaffold_scores.json"

def _spec_for(d: Path):
    p = d / "spec.json"
    if not p.exists():
        return None
    try:
        return parse_spec(json.loads(p.read_text()), strict=False)
    except Exception:
        return None


def score_scaffold(d: Path, lens: str = "production"):
    """(lex, {tier:kind -> count}) for one scaffold sheet under ``lens``."""
    kw = schematic_inspect._lens_kwargs(lens, detect_net_merge=True,
                                        detect_annotation_stack=False)
    sc = score_schematic(d / "good_placement.kicad_sch", spec=_spec_for(d),
                         crossing_needs_junction=True, **kw)  # SR-1699, as the script
    kinds: dict[str, int] = {}
    for v in list(sc.lethal) + list(sc.hard):
        k = f"{v.tier.name.lower()}:{v.kind.value}"
        kinds[k] = kinds.get(k, 0) + 1
    return tuple(sc.lex_tuple()), kinds


def scaffolds() -> list[Path]:
    return sorted(d for d in HAND.iterdir()
                  if d.is_dir() and (d / "good_placement.kicad_sch").exists())


@pytest.fixture(scope="module")
def ledger() -> dict:
    assert LEDGER.exists(), f"missing scaffold ledger: {LEDGER}"
    return json.loads(LEDGER.read_text())


@pytest.fixture(scope="module")
def observed() -> dict:
    out = {}
    for d in scaffolds():
        lex, kinds = score_scaffold(d)
        out[d.name] = {"production": list(lex), "kinds": kinds}
    return out


def test_the_ledger_covers_every_scaffold(ledger):
    on_disk = {d.name for d in scaffolds()}
    recorded = set(ledger["scaffolds"])
    assert on_disk <= recorded, (
        f"scaffold sheets with no ledger row (score them and record): "
        f"{sorted(on_disk - recorded)}")
    assert recorded <= on_disk, (
        f"ledger rows for scaffold sheets that are gone: "
        f"{sorted(recorded - on_disk)}")
    # SR-1625: an unparseable sheet used to be a ledger row of its own. Every
    # sheet loads now (test_hand_references_parse_1625), so none may be.
    assert not ledger.get("unloadable"), ledger["unloadable"]


def test_no_scaffold_gets_worse(ledger, observed):
    """The ratchet. A scaffold sheet's (lethal, hard) may only fall."""
    worse, better = [], []
    for fx, row in sorted(observed.items()):
        rec = ledger["scaffolds"].get(fx)
        if rec is None:
            continue                      # covered by the coverage test above
        got, want = tuple(row["production"][:2]), tuple(rec["production"][:2])
        if got > want:
            worse.append(f"{fx}: lethal/HARD {want} -> {got}")
        elif got < want:
            better.append(f"{fx}: lethal/HARD {want} -> {got}")
    assert not worse, (
        "a generated good_placement scaffold sheet got WORSE under the "
        "production ruler — either the sheet was edited or a rule changed:\n  "
        + "\n  ".join(worse))
    assert not better, (
        "a generated good_placement scaffold sheet IMPROVED — lock it in by re-recording its row "
        "(scripts/score_good_placement_scaffolds.py --update):\n  " + "\n  ".join(better))


def test_the_crossing_class_is_junction_free(ledger):
    """No ``inter_net_wire_crossing`` LETHAL on these sheets sits on a junction.

    Since SR-1699 a crossing with no dot is scored SOFT here
    (``crossing_needs_junction=True``), so the LETHAL count can only come from a
    crossing ON a junction, and the recorded total must match the rows."""
    assert ledger["inter_net_wire_crossing"]["on_a_junction"] == 0
    total = sum(r["kinds"].get("lethal:inter_net_wire_crossing", 0)
                for r in ledger["scaffolds"].values())
    assert total == ledger["inter_net_wire_crossing"]["total"]


def _script_collect() -> dict:
    import importlib.util
    path = Path(__file__).resolve().parent.parent / "scripts" / "score_good_placement_scaffolds.py"
    spec = importlib.util.spec_from_file_location("_score_good_placement_scaffolds_2451", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.collect()


def test_every_recorded_column_matches_the_scorer(ledger):
    """SR-2451 — the ratchet above reads only ``production[:2]``; the ledger also
    records production SOFT/COSMETIC, the whole ``eyeball`` lex, the kinds and the
    junction count, and with nothing reading them 17 of 43 rows drifted several
    rulers behind (eyeball LETHAL off by up to 3). Every recorded column is now
    held EXACTLY to what ``scripts/score_good_placement_scaffolds.py`` writes, so a scorer
    change that moves any of them must re-record the ledger in the same PR."""
    fresh = _script_collect()
    got = fresh["scaffolds"]
    stale = [  # a row missing from either side is the coverage test's job
        f"{fx}.{col}: recorded {rec.get(col)} -> scorer {got[fx].get(col)}"
        for fx, rec in sorted(ledger["scaffolds"].items()) if fx in got
        for col in sorted(set(rec) | set(got[fx]))
        if rec.get(col) != got[fx].get(col)]
    stale += [f"{key}: recorded {ledger.get(key)} -> scorer {fresh.get(key)}"
              for key in ("inter_net_wire_crossing", "unloadable")
              if ledger.get(key) != fresh.get(key)]
    assert not stale, (
        "good_placement_scaffold_scores.json is stale against the scorer — re-record it "
        "(scripts/score_good_placement_scaffolds.py --update) and say in the PR why the "
        "rows moved:\n  " + "\n  ".join(stale))
