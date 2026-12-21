"""PCB placement/routing toy corpus — the tier-A gate + the ledger ratchet (SR-1045).

Four contracts, mirroring ``test_filter_placement_baseline.py``:

1. **Fixture round-trip** — every ``tests/datasets/pcb_toys/<name>.json`` is
   exactly what ``toys.render_fixture`` produces today; a generator change
   moves a fixture deliberately (``scripts/pcb_bench.py --regen-fixtures``).
2. **Known answer + sabotage** — each toy's known-answer check holds on the
   placer's board wherever the ledger says it holds, and every *bad arm*
   (a perturbation of that board) is REJECTED. A metric that accepts its
   own sabotage is vacuous; that is the SR-816 lesson applied to placement.
3. **Ledger ratchet** — the route-free half of each ledger row (hard tiers,
   HPWL, rule compliance, known answer) must not regress. Improvements are
   not failures: the bench prints them as raise candidates, and the commit
   that re-runs ``pcb_bench.py --write`` is the bless (the ``evals/floors.json``
   discipline).
4. **Determinism** — a placed toy rebuilds byte-identical.

Tier B (``@pytest.mark.freerouting``): each toy routes to no worse than its
ledgered FR floor and via count. Tier-A tests never touch a router.
"""
from __future__ import annotations

import json

import pytest

from kicad_mcp import sexpr
from kicad_mcp.authoring.pcb import toys
from tests.conftest import require_krt

NAMES = sorted(toys.TOYS)
PLACED = [n for n in NAMES if toys.TOYS[n].placed]
ARMS = [(n, a) for n in NAMES for a in toys.TOYS[n].bad_arms]
RECIPE_TOYS = [n for n in NAMES if toys.TOYS[n].recipe is not None]

LEDGER = toys.load_ledger()
ROWS = LEDGER.get("boards", {})
KRT_ROWS = [n for n in NAMES if "krt" in ROWS.get(n, {})]


def _row(name: str) -> dict:
    row = ROWS.get(name)
    if row is None:
        pytest.fail(f"{name}: no ledger row — run scripts/pcb_bench.py --write")
    return row


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> dict:
    """Every toy built once per module (0.1–1 s each): {name: (ToyBuild, metrics)}."""
    work = tmp_path_factory.mktemp("pcb_toys")
    out = {}
    for n in NAMES:
        b = toys.build_toy(n, work)
        out[n] = (b, toys.route_free_metrics(b))
    return out


# --- 1. fixtures round-trip ---------------------------------------------------

def test_fixture_dir_has_every_toy():
    d = toys.default_fixture_dir()
    missing = [n for n in NAMES if not (d / f"{n}.json").exists()]
    assert not missing, f"missing toy fixtures: {missing} (run --regen-fixtures)"


@pytest.mark.parametrize("name", NAMES)
def test_fixture_roundtrips_from_generator(name):
    on_disk = json.loads((toys.default_fixture_dir() / f"{name}.json").read_text())
    now = json.loads(json.dumps(toys.render_fixture(name), sort_keys=True))
    assert on_disk == now, (
        f"{name}: toys.TOYS no longer reproduces the checked-in fixture — "
        "regenerate deliberately (scripts/pcb_bench.py --regen-fixtures)")


# --- 2. known answer + sabotage -----------------------------------------------

@pytest.mark.parametrize("name", NAMES)
def test_known_answer_holds_where_ledgered(built, name):
    """Where the ledger says the placer meets the toy's known answer, it still
    does. A toy the placer does NOT yet meet (chain_pack: the cascade packs
    a chain as a column) is recorded False; gaining it is a bless, losing
    it is a regression."""
    _, m = built[name]
    row = _row(name)
    if row["route_free"]["known_ok"]:
        assert m["known_ok"], f"{name}: known answer LOST — {m['known']}"


@pytest.mark.parametrize("name,arm", ARMS)
def test_bad_arm_is_rejected(tmp_path, name, arm):
    """Sabotage: the perturbed board must fail the known answer."""
    b = toys.build_toy(name, tmp_path, arm=arm)
    ka = toys.known_answer(b)
    assert not ka["ok"], f"{name}/{arm}: bad arm ACCEPTED — gate is vacuous: {ka['detail']}"


@pytest.mark.parametrize("name", RECIPE_TOYS)
def test_recipe_toys_grade_a_nonempty_rule_set(built, name):
    """The SR-1010 review note: a rule score over nothing must not read as
    compliance. Every recipe toy grades ≥ 1 applicable rule."""
    _, m = built[name]
    c = m["considerations"]
    assert c["n_applicable"] >= 1 and c["verdict"] != "no_rules", c


# --- 3. ledger ratchet --------------------------------------------------------

def test_ledger_exists_and_covers_every_toy():
    assert toys.ledger_path().exists(), "tests/goldens/pcb/pcb_ledger.json missing"
    # 1 = toy rows only; 2 = what pcb_bench.py --write stamps (rows may carry `routers`)
    assert LEDGER.get("schema") in (1, 2)
    missing = [n for n in NAMES if n not in ROWS]
    assert not missing, f"toys without a ledger row: {missing}"


def test_every_toy_has_a_krt_ledger_block():
    """Coverage guard for ``test_krt_ledger_block_still_holds`` (SR-1074).

    That test is parametrised over ``KRT_ROWS``; a ledger row that lost its
    ``krt`` block would drop out of the parametrisation and take its assertion
    with it, silently. Empty parametrisation is how a gate disappears without
    a red — so pin the row set here, where no router is needed to check it."""
    missing = [n for n in NAMES if "krt" not in ROWS.get(n, {})]
    assert not missing, (
        f"toys with no ledger 'krt' block: {missing} — re-record with "
        "scripts/pcb_bench.py --write on a KRT-capable box")


def _front_poured_nets(pcb) -> list[str]:
    """Nets with a copper pour on F.Cu, the layer every toy part sits on."""
    out = set()
    for zone in sexpr.find_all(sexpr.load(pcb), "zone"):
        layers = sexpr.first(zone, "layers") or sexpr.first(zone, "layer") or []
        if sexpr.first(zone, "keepout") is None and "F.Cu" in layers:
            out.add(str(sexpr.value_of(zone, "net_name") or sexpr.value_of(zone, "net")))
    return sorted(out)


@pytest.mark.parametrize("name", KRT_ROWS)
def test_krt_ledger_matches_the_pours_the_toy_is_built_with(built, name):
    """#356: the ``krt`` block was recorded on boards whose ground had no front
    pour. ``build_project`` then began to pour it, KRT had nothing left to route
    on that net, and six blocks went stale where no CI lane could see it: the
    test that reads them needs KRT. This half of the block needs no router."""
    b, _ = built[name]
    poured, recorded = _front_poured_nets(b.pcb), ROWS[name]["krt"].get("already_connected")
    assert poured == recorded, (
        f"{name}: F.Cu pours {poured} but the ledger's KRT block was recorded with "
        f"{recorded} already connected: the pours moved, so re-record it with "
        "scripts/pcb_bench.py --krt --write on a KRT-capable box")


@pytest.mark.parametrize("name", NAMES)
def test_route_free_does_not_regress(built, name):
    _, m = built[name]
    entry = {"route_free": m}
    regs = toys.compare_entry(entry, _row(name))
    assert not regs, f"{name}: REGRESSION vs ledger — {'; '.join(regs)}"


@pytest.mark.parametrize("name", NAMES)
def test_hard_tiers_match_ledger_exactly(built, name):
    """The four hard tiers are integers on a deterministic placer: equal, not
    merely no-worse (a silent improvement here usually means a default-path
    change that the gold corpus byte-identity check should have caught)."""
    _, m = built[name]
    assert m["lex"] == _row(name)["route_free"]["lex"], (
        f"{name}: hard tiers {m['lex']} != ledger {_row(name)['route_free']['lex']} — "
        "re-bless with scripts/pcb_bench.py --write if intended")


# --- 4. determinism -------------------------------------------------------------

@pytest.mark.parametrize("name", PLACED)
def test_placed_toy_rebuilds_byte_identical(tmp_path, name):
    a = toys.build_toy(name, tmp_path / "a")
    b = toys.build_toy(name, tmp_path / "b")
    assert a.pcb.read_bytes() == b.pcb.read_bytes(), f"{name}: placement is not deterministic"


# --- tier B: routers ------------------------------------------------------------

# The KRT gate — its state probe, its ``KICAD_MCP_KRT_REQUIRED`` escape
# hatch and its wording — now lives in ``tests/conftest.py`` so the other
# five KRT-backed modules honour it too (SR-1112). It used to live here, and
# here only, which is exactly why four fifths of the KRT gates could still
# read green by skipping on a lane that was supposed to have KRT.


@pytest.mark.krt
def test_boxed_pad_is_classified_placement_bound(built):
    """T8: KRT must name the hemmed pin's net as placement_bound and nothing
    else — the actionable signal a placement loop keys on.

    SR-1074: KRT >= 0.16 ends a run with a per-net fine-parameter rescue that
    re-routes the failed net BELOW the board's rules (0.127 mm track + 0.25/
    0.15 vias on a 0.25 mm-track board — 17 DRC errors when graded against
    this board's own ``.kicad_pro``) and reports it routed, which erased this
    verdict. ``diagnose_routability`` now runs the probe rules-bound, so the
    answer no longer depends on which of the box's two KRT checkouts replies.
    """
    require_krt()
    b, _ = built["boxed_pad"]
    d = toys.diagnose(b)
    assert d["available"]
    assert d["placement_bound"] == ["BOXED"], d


@pytest.mark.krt
@pytest.mark.parametrize("name", KRT_ROWS)
def test_krt_ledger_block_still_holds(built, name):
    """The ledger's ``krt`` block is a RECORDED verdict, so assert it.

    It carried the right answer all along (``boxed_pad``: 3 routed, BOXED
    placement_bound) while the probe drifted underneath it for two KRT
    releases, because nothing read the block — ``toys.compare_entry`` has had a
    KRT ratchet since SR-1045 but no test ever handed it an entry with a ``krt``
    key. An unasserted golden is the "gate that asserts nothing" the guide
    calls a bug; this is the assertion. ~1 s per toy.
    """
    require_krt()
    b, m = built[name]
    row = _row(name)
    k0 = row["krt"]
    d = toys.diagnose(b)
    assert d["available"], d
    assert sorted(d["failed"]) == sorted(k0["failed"]), (
        f"{name}: KRT failed-net set {d['failed']} != ledger {k0['failed']} — "
        "re-bless with scripts/pcb_bench.py --write if intended")
    assert sorted(d["placement_bound"]) == sorted(k0["placement_bound"]), (
        f"{name}: KRT placement_bound {d['placement_bound']} != ledger "
        f"{k0['placement_bound']} — the classification canary moved")
    assert d["already_connected"] == k0["already_connected"], (
        f"{name}: KRT already_connected {d['already_connected']} != ledger "
        f"{k0['already_connected']} — the toy's pours moved")
    assert d["summary"] == k0["summary"], (
        f"{name}: KRT summary {d['summary']} != ledger {k0['summary']}")
    # ...and drive the ratchet's own KRT branch, which was dead code until now.
    regs = toys.compare_entry({"route_free": m, "krt": d}, row)
    assert not regs, f"{name}: REGRESSION vs ledger — {'; '.join(regs)}"


@pytest.mark.krt
def test_krt_route_does_not_degrade_the_boards_project(built, tmp_path):
    """SR-1108, end to end on a real KRT: routing must not rewrite the board's
    own ``.kicad_pro``.

    Every KRT routing front-end ends its run by lowering the OUTPUT board's
    sibling project — constraint floors, net classes, and eight DRC categories
    demoted to ``ignore`` — to the floors the run actually laid. That file is
    the one ``kicad-cli pcb drc`` grades against, so a board carrying sub-rule
    copper comes back clean because the criteria moved underneath it. On this
    toy, before the fix: Default net class clearance 0.2 -> 0.1818 mm and via
    0.6/0.3 -> 0.25/0.15, turning 4 DRC violations into 1.

    Staging the project AT the output path is the ``fanout_then_krt`` shape —
    the one place nothing downstream re-copies the sidecars, so the caller
    ships exactly what KRT left. Byte equality, because a value-by-value check
    would miss a key KRT added. ~2 s.
    """
    require_krt()
    import shutil

    from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend

    b, _ = built["boxed_pad"]
    pro = b.pcb.with_suffix(".kicad_pro")
    assert pro.exists(), f"{b.pcb} has no sibling project to protect"
    out = tmp_path / "routed.kicad_pcb"
    shutil.copy(pro, out.with_suffix(".kicad_pro"))
    original = out.with_suffix(".kicad_pro").read_bytes()

    krt = KiCadRoutingToolsBackend()
    res = krt.route_pcb(b.pcb, out, timeout_s=180)
    assert res.ok, res.reason
    assert out.with_suffix(".kicad_pro").read_bytes() == original, (
        f"KRT v{krt.version} degraded the board's project file — "
        "the rules a route is graded against are not the route's to move")
    assert res.stats["design_rules_preserved"] is True
    # The disclosure block ships with every route, so a caller can act on it.
    for key in ("design_rules_rewritten", "sub_rule_rescued",
                "min_clearance_used"):
        assert key in res.stats, key


@pytest.mark.freerouting
@pytest.mark.parametrize("name", [n for n in NAMES if "fr" in ROWS.get(n, {})])
def test_fr_floor_does_not_regress(built, name):
    """Route once; the floor (unconnected + DRC errors) and via count must be
    no worse than the ledger's worst-of-N. ~15–25 s per toy on this box."""
    b, _ = built[name]
    r = toys.route_toy(b)
    assert r.get("ok"), r
    fl = _row(name)["fr"]
    assert r["floor"] <= fl["floor"], f"{name}: FR floor {r['floor']} > ledger {fl['floor']}: {r}"
    if fl.get("vias") is not None:
        assert r["vias"] <= fl["vias"], f"{name}: vias {r['vias']} > ledger {fl['vias']}"
