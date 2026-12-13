"""SR-1360 — a checked-in corpus schematic must describe the circuit its spec does.

Nothing compared the two. `test_corpus_pipeline`'s `--schematic-parity` ledger
opens a `good_placement.kicad_sch` only for a name in its `_DRC_GOLDS`;
`test_corpus_erc` and `test_draw_corpus` both re-emit from the spec and check
the FRESH artifact. So a checked-in reference could short, split or rewire
every net it has and the suite stayed green — while corpus-wide sweeps
(`CORPUS.rglob("*.kicad_sch")`) went on reading those same files as scoring
inputs.

That is the shape this repo calls the real defect, in its worst form: not a
gate that passes without asserting its thing, but no gate at all.

## What this asserts

For every `(spec.json, *.kicad_sch)` pair in the corpus: export the netlist
with `kicad-cli` from the SHIPPED file and compare its pin-set partition to
the spec's. Name-independent, so a renamed net is not a failure; a differently
CONNECTED one is.

## The ledger

`_DECLARED` names every pair that fails today, seeded from a measured sweep
(2026-09-05, 97 pairs, 49 s). It is the `_ADJUDICATED` idiom from SR-1197:

* a pair NOT in the ledger must match — that is the gate for new references;
* a pair IN the ledger must still fail — fixing one turns THAT test red and
  tells you to delete the entry, so the list can only shrink.

⚠ The kinds are diagnostic, not decorative. They say where to look:

* `merge`  — fewer nets than the spec: two spec nets are one in the schematic.
  The SR-1279 finding, and 23 of the 36.
* `split`  — more nets than the spec. Usually a pin the schematic leaves
  FLOATING: `ams1117/good_placement` shows the regulator's own GND pin (U1.1)
  and the input cap's C1.1 in `unconnected-(...)` nets of their own.
* `rewire` — the same NUMBER of nets, differently connected. These are pin
  permutations, e.g. `tl431_shunt_ref/good_placement` puts U1 pins 1 and 3 on
  each other's nets. Which side is wrong — the spec's pin numbering or the
  schematic's — is per-fixture work.
* `export_fail` — `kicad-cli` cannot export a netlist from the file at all
  (rc 3). Two of them.

⚠ This gate reproduces the existing adjudication in
`test_net_merge_t_junctions.py` EXACTLY — all 7 of its `"real"` entries fail
here and all 5 of its `"false"` entries pass — which is what makes it an
instrument rather than an opinion. `test_this_gate_agrees_with_the_existing_adjudication`
pins that, so the two ledgers cannot drift apart silently.
"""
from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

import pytest

_FX = Path(__file__).parent / "datasets" / "hand_authored_references"

# MEASURED 2026-09-05 over all 97 (spec, schematic) pairs: 23 merge / 6 split /
# 7 rewire / 2 export_fail = 38. Delete an entry when you fix it — the test
# below fails until you do.
#
# SR-1279 deleted SIX `merge` entries by re-emitting those scaffolds from their
# own spec.json (adp5052, mcu_decoupling_congestion, regulator_.../initial,
# tps546c23, tps56a37, tps65263 — all `_wip` or `initial`, i.e. generated).
# 32 remain: 17 merge / 6 split / 7 rewire / 2 export_fail.
# SR-1625 fixed tps56a37/good_placement's stray bracket: export_fail -> merge.
# Now 18 merge / 6 split / 7 rewire / 1 export_fail.
# SR-1748 re-drew tps56a37/good_placement from its spec: 17 merge / 6 split / 7 rewire /
# 1 export_fail.
_DECLARED: dict[str, str] = {
    # --- merge: fewer nets than the spec (two spec nets are one here) -------
    "dual_ldo_power_tree/autoplaced": "merge",       # 4 -> 3
    "i2c_bidir_ports/initial": "merge",              # 5 -> 4
    "lt8640/good_placement": "merge",                # 9 -> 8
    "lt8640/good_placement_wip": "merge",            # 9 -> 8
    "lt8640s/good_placement": "merge",               # 9 -> 7
    "lt8640s/good_placement_wip": "merge",           # 9 -> 7
    "ltm4644/good_placement": "merge",               # 13 -> 4
    "mosfet_gate_drive/initial": "merge",            # 8 -> 7
    "opamp_inverter/initial": "merge",               # 7 -> 6
    "signal_bus_crossing/initial": "merge",          # 10 -> 8
    "tps546c25/good_placement": "merge",             # 19 -> 12
    "tps546c25/good_placement_wip": "merge",         # 19 -> 12
    "tps59124/good_placement": "merge",              # 25 -> 20
    "tps59124/good_placement_wip": "merge",          # 25 -> 20
    "tps65263/good_placement": "merge",              # 26 -> 18
    "tps7h4012/good_placement": "merge",             # 11 -> 9
    "tps7h4012/good_placement_wip": "merge",         # 11 -> 9

    # --- split: more nets than the spec (usually a FLOATING pin) -----------
    "ams1117/good_placement": "split",               # 3 -> 5
    "bq25622/good_placement": "split",               # 11 -> 12
    "crystal_rotated/initial": "split",              # 4 -> 6
    "lm2662/good_placement": "split",                # 5 -> 6
    "tps25810/good_placement": "split",              # 7 -> 8
    "tps61235/good_placement": "split",              # 7 -> 8

    # --- rewire: same net COUNT, different connectivity (pin permutations) -
    "crystal_load_caps/hand_wired": "rewire",        # 4 -> 4
    "crystal_rotated/hand_wired": "rewire",          # 4 -> 4
    "four_sided_chip/hand_wired": "rewire",          # 4 -> 4
    "indicator_not_anchored/initial": "rewire",      # 5 -> 5
    "mcu_quad_decoupling/hand_wired": "rewire",      # 4 -> 4
    "mosfet_gate_drive/hand_wired": "rewire",        # 8 -> 8
    "tl431_shunt_ref/good_placement": "rewire",      # 4 -> 4

    # --- export_fail: kicad-cli cannot export a netlist at all (rc 3) ------
    "ltm4644/good_placement_wip": "export_fail",
}


def _pairs() -> list[str]:
    """Every `<dir>/<stem>` with both a spec.json and that .kicad_sch."""
    out: list[str] = []
    for spec_p in sorted(_FX.rglob("spec.json")):
        out.extend(f"{sch.parent.relative_to(_FX)}/{sch.stem}"
                   for sch in sorted(spec_p.parent.glob("*.kicad_sch")))
    return out


_PAIRS = _pairs()


def _verdict(key: str) -> tuple[str, dict]:
    """('ok' | 'merge' | 'split' | 'rewire' | 'export_fail', sizes)."""
    from kicad_mcp.authoring.sch_gd.verification import netlist as NL

    folder, stem = key.rsplit("/", 1)
    sch = _FX / folder / f"{stem}.kicad_sch"
    spec_p = _FX / folder / "spec.json"
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        shutil.copy(sch, work / sch.name)
        # ⚠ SR-1199: stage the .kicad_pro alongside. Without the project file
        # kicad-cli can report 0 items at rc 0 — a file it never parsed reads
        # as a clean netlist, i.e. the gate passes on nothing.
        pro = sch.with_suffix(".kicad_pro")
        if pro.exists():
            shutil.copy(pro, work / pro.name)
        text, _log, rc = NL._run_cli_netlist(work / sch.name)
    if rc != 0 or not text.strip():
        return "export_fail", {}
    emitted = NL.parse_kicad_netlist(text)
    spec_nl = NL.spec_netlist(json.loads(spec_p.read_text()))
    ok, diff = NL.compare(emitted, spec_nl)
    sizes = {"spec": diff.get("spec_partition_size"),
             "emit": diff.get("emit_partition_size")}
    if ok:
        return "ok", sizes
    s, e = sizes["spec"], sizes["emit"]
    return ("merge" if e < s else "split" if e > s else "rewire"), sizes


@pytest.fixture(scope="module")
def verdicts() -> dict[str, tuple[str, dict]]:
    """One kicad-cli export per pair, computed once (~50 s for 97 pairs)."""
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not available")
    return {key: _verdict(key) for key in _PAIRS}


# --- the gate ----------------------------------------------------------------

@pytest.mark.parametrize("key", [k for k in _PAIRS if k not in _DECLARED])
def test_a_corpus_schematic_reproduces_its_spec_netlist(key, verdicts):
    """The gate for every reference that is currently honest.

    A new checked-in schematic that shorts, splits or rewires its spec's nets
    fails here immediately — which is what did not exist before SR-1360.
    """
    verdict, sizes = verdicts[key]
    assert verdict == "ok", (
        f"{key}: the SHIPPED schematic does not describe its own spec.json "
        f"({verdict}: {sizes.get('spec')} spec nets -> {sizes.get('emit')} in "
        f"the file). Either fix the schematic or, if this is deliberate, add "
        f"it to _DECLARED with the reason."
    )


@pytest.mark.parametrize("key", sorted(_DECLARED))
def test_a_declared_mismatch_has_not_been_fixed(key, verdicts):
    """The other half — the list can only shrink.

    Fixing one of these turns THIS test red, which is the signal to delete its
    entry. Without it a fix leaves a stale declaration behind and the pair
    silently stops being gated again.
    """
    if key not in verdicts:
        pytest.fail(f"_DECLARED names {key}, which is no longer a corpus pair "
                    f"— delete the entry")
    verdict, sizes = verdicts[key]
    assert verdict != "ok", (
        f"{key} now MATCHES its spec — delete it from _DECLARED. "
        f"({len(_DECLARED) - 1} would remain.)"
    )
    assert verdict == _DECLARED[key], (
        f"{key} is declared '{_DECLARED[key]}' but now measures '{verdict}' "
        f"({sizes.get('spec')} -> {sizes.get('emit')}). The connectivity moved; "
        f"re-adjudicate rather than editing the kind blindly."
    )


# --- the gate must not be able to pass by measuring nothing ------------------

def test_the_population_is_not_empty_and_is_mostly_gated():
    """Non-vacuity. If the glob broke, every parametrized test above would
    vanish and the file would report all-green having asserted nothing."""
    assert len(_PAIRS) >= 90, f"only {len(_PAIRS)} corpus pairs found"
    gated = [k for k in _PAIRS if k not in _DECLARED]
    assert len(gated) >= 50, (
        f"only {len(gated)} of {len(_PAIRS)} pairs are actually gated; the "
        f"ledger has grown to cover the corpus and the gate means nothing")


def test_every_declared_entry_names_a_real_pair():
    """A stale entry is a silent hole: it gates nothing and hides that the
    pair it named is gone. Same failure shape as ci_deselect's SR-1116."""
    missing = sorted(set(_DECLARED) - set(_PAIRS))
    assert not missing, f"_DECLARED names pairs that do not exist: {missing}"


def test_this_gate_agrees_with_the_existing_adjudication():
    """⚠ Cross-check against `test_net_merge_t_junctions._ADJUDICATED`.

    That ledger was built by a different route (the t-junction detector, then
    kicad-cli ground truth for its false positives). Two ledgers describing the
    same corpus must not drift apart quietly, and the agreement is what makes
    this file an instrument rather than a second opinion: every `"real"` entry
    there is declared here, and every `"false"` entry there is gated here and
    passes.
    """
    import importlib
    mod = importlib.import_module("tests.test_net_merge_t_junctions")
    adjudicated = mod._ADJUDICATED
    real = {k for k, v in adjudicated.items() if v == "real"}
    false = {k for k, v in adjudicated.items() if v == "false"}
    assert real and false, "the cross-check lost its source ledger"

    undeclared = sorted(k for k in real if k in _PAIRS and k not in _DECLARED)
    assert not undeclared, (
        f"{undeclared} are adjudicated REAL merges over there but are not "
        f"declared here — this gate would be reporting them as clean")

    contradicted = sorted(k for k in false if k in _DECLARED)
    assert not contradicted, (
        f"{contradicted} are adjudicated FALSE positives over there but are "
        f"declared broken here — the two ledgers disagree about the same file")
