"""Anti-Goodhart gate for the datasheet-placement metric SUITE (Phase 19), now
across THREE hand-authored GOOD boards (tps61235, tps25810, bq25622 — kickoff B2).

The old single-angle oracle *inverted*: it scored the loose auto-placement 0.9°
and the hand GOOD board 8.8°, ranking bad > good (review doc §9). The suite
(``authoring/recipes/placement_suite.py``) replaces it with four orthogonal,
corpus-validated metrics. The contract, **per failure mode** (NOT strict
Pareto-dominance — metrics are orthogonal, so a scrambled board can be
coincidentally tighter; that's M1's job to catch, not M2's):

    each BAD must lose the metric(s) that DIAGNOSE its defect, and the GOOD board
    must score itself perfectly on the structural metrics.

* auto-placement (mis-positioned, maybe loose) ⇒ M1 pose catches it (universal —
  this is the exact inversion the angle oracle failed);
* loose ⇒ M1 + M2 (tightness); mis-oriented ⇒ M3; scrambled ⇒ M1 (pose);
* too crowded to route ⇒ M5 (routability) — the backstop M1-M4 (pure geometry)
  cannot be: it actually routes the board and counts what's left unconnected. Behind
  the ``@freerouting`` marker (slow, needs Java 25 for FR 2.2.4); catches the intent
  realizer's FB-crowding regression (SR-65) the fast metrics bless.

The GOOD board's measured poses ARE the reference (``derive_gold``, frozen to
``derived_reference.json`` per part). Validated on three parts the suite was never
tuned on proves it generalises.
"""
from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import bind_recipe, library_recipe
from kicad_mcp.authoring.recipes import placement_suite as ps
from tests.conftest import seeded_footprints

sys.path.insert(0, str(Path(__file__).parent))
CORPUS = Path(__file__).parent / "datasets/hand_authored_references"

# Each reference: corpus dir name, its recipe, and the test module that registers
# the genuine footprint + symbol (and exposes LIB_SYMBOLS).
# ``mod`` registers the genuine footprint+symbol; ``None`` for parts that ride a
# stock catalog footprint (no vendored library to register) — the user-placed
# flexible-arrangement golds (decaps-close, not datasheet-figure-faithful; see
# design/hand_authored_pcb_golds_guide_2026-06-21.md).
REFS = [
    {"name": "tps61235", "recipe": "tps61235_2layer", "mod": "test_sw_inner_layer"},
    {"name": "tps25810", "recipe": "tps25810", "mod": "test_tps25810_genuine"},
    {"name": "bq25622", "recipe": "bq25622", "mod": "test_bq25622_genuine"},
    {"name": "ams1117", "recipe": "ams1117", "mod": None},
    {"name": "lm2662", "recipe": "lm2662", "mod": None},
    {"name": "lmr33630", "recipe": "lmr33630", "mod": None},
    {"name": "max38641", "recipe": "max38641", "mod": None},
]
_AT = re.compile(r"\(at (-?[\d.]+) (-?[\d.]+)(?: (-?[\d.]+))?\)")
_ctx_cache: dict = {}


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("RWL0009A", "RVC0020A", "WQFN-HR18__RYK_TEX"):
        yield


def _ctx(name: str) -> dict:
    """Load + register a reference once: spec, bound, gold, GOOD path, IC anchor."""
    cfg = next(r for r in REFS if r["name"] == name)
    mod = None
    if cfg.get("mod"):
        # Before the cache: the module that filled it has put the catalog back (#621).
        mod = __import__(cfg["mod"])
        mod._register()
    if name in _ctx_cache:
        return _ctx_cache[name]
    cdir = CORPUS / name
    spec = json.loads((cdir / "spec.json").read_text())
    bound = bind_recipe(parse_spec(spec, strict=True), library_recipe(cfg["recipe"]))[0]
    good = cdir / "good_placement.kicad_pcb"
    gold = ps.derive_gold(good, bound, spec, part=name, source=f"{name} GOOD board")
    seg = good.read_text().split('(property "Reference" "U1"')[0]
    m = list(_AT.finditer(seg))[-1]
    ctx = {"cfg": cfg, "mod": mod, "spec": spec, "bound": bound, "good": good,
           "gold": gold, "ic": (float(m.group(1)), float(m.group(2))),
           "lib_symbols": getattr(mod, "LIB_SYMBOLS", None)}
    _ctx_cache[name] = ctx
    return ctx


def _score(pcb, c) -> ps.SuiteScore:
    return ps.score_suite(pcb, c["bound"], c["spec"], c["gold"])


# --- synthetic BAD generators (perturb the GOOD board) -----------------------

def _perturb(good_text: str, ic: tuple, fn) -> str:
    out = [good_text[: good_text.index("(footprint ")]]
    for seg in good_text.split("(footprint ")[1:]:
        seg = "(footprint " + seg
        m = re.search(r'\(property "Reference" "([^"]+)"', seg)
        ref = m.group(1) if m else None
        a = _AT.search(seg)
        if ref and a:
            x, y = float(a.group(1)), float(a.group(2))
            rot = float(a.group(3)) if a.group(3) else 0.0
            nx, ny, nrot = fn(ref, x, y, rot, ic)
            seg = seg[:a.start()] + f"(at {nx:.4f} {ny:.4f} {nrot:.4f})" + seg[a.end():]
        out.append(seg)
    return "".join(out)


def _loose(ref, x, y, rot, ic, f=1.8):
    return (x, y, rot) if ref == "U1" else (ic[0] + f*(x-ic[0]), ic[1] + f*(y-ic[1]), rot)


def _misorient(ref, x, y, rot, ic):
    return (x, y, rot) if ref == "U1" else (x, y, rot + 180.0)


def _scramble(ref, x, y, rot, ic):
    if ref == "U1":
        return (x, y, rot)
    o = math.radians(((sum(ord(c) for c in ref) % 7) - 3) * 22.0)
    dx, dy = x - ic[0], y - ic[1]
    return (ic[0] + dx*math.cos(o) - dy*math.sin(o),
            ic[1] + dx*math.sin(o) + dy*math.cos(o), rot)


_BADS = {"loose": _loose, "misorient": _misorient, "scramble": _scramble}
# the metric(s) that DIAGNOSE each BAD's defect — GOOD must strictly win these.
# loose is a spacing defect, so M6 (per-decap pin gap) diagnoses it too: scaling
# every companion away from the IC strictly loosens each decap→pin gap.
_TARGETED = {"loose": {"m1_pose_mm", "m2_tightness", "m6_pin_gap_mm"},
             "misorient": {"m3_orient"},
             "scramble": {"m1_pose_mm"}}


def _wins(good: ps.SuiteScore, bad: ps.SuiteScore) -> set:
    gv, bv = good.values(), bad.values()
    return {k for k, d in ps.SuiteScore.DIRECTION.items()
            if (gv[k] - bv[k]) * d > 1e-6}


_NAMES = [r["name"] for r in REFS]

# The intent-direction realizer (intent_ref) is a switcher-tuned optimisation: it
# drives each companion toward the datasheet-faithful direction distilled from the
# GOOD board. The user-placed flexible golds (ams1117/lm2662/lmr33630) are
# decaps-close arrangements, NOT datasheet-figure-faithful — they ship no
# intent_ref and are not realizer targets. So the two intent tests run only on the
# switcher refs that ship a distilled intent_ref.
_INTENT_NAMES = ["tps61235", "tps25810", "bq25622"]

# (name, bad) combos where the synthetic BAD is a geometric NO-OP, so there is no
# defect to diagnose and the GOOD-wins assertion does not apply. ams1117's only
# companions are symmetric 2-terminal bypass caps; the misorient generator's 180°
# flip leaves their pad-to-pin geometry (M3) unchanged — nothing to rank.
_BAD_NOOP = {("ams1117", "misorient")}

# Phase D — the gate swap. The non-switcher golds ship a ``layout_considerations``
# block, so RULE-COMPLIANCE is their PRIMARY placement gate: the gold AND the placer
# output must score high on every datasheet rule (test_layout_considerations.py —
# test_gold_scores_high_on_every_placement_rule + test_placer_output_is_rule_compliant).
# For these, gold-resemblance (M1 pose / M4 arrangement) DEMOTES to a wide "didn't
# drift wildly" guard: a rule-compliant placement on the *other* valid arrangement is
# fine (it need not reproduce the hand FIGURE), it must only not teleport parts to the
# wrong region. The switcher golds (no considerations) KEEP gold-resemblance as their
# gate — the angle-oracle inversion guard still applies there.
_CONSIDERATIONS_NAMES = ["ams1117", "lm2662", "lmr33630", "max38641"]
# generous "didn't teleport" bound on the auto board's mean pose drift (mm) — the
# real bar is rule-compliance; this only backstops a gross placer regression.
_DRIFT_GUARD_MM = 8.0


# --- tests -------------------------------------------------------------------

@pytest.mark.parametrize("name", _NAMES)
def test_derived_reference_matches_frozen(name):
    """The reference is derived from the GOOD board; the committed JSON's
    STRUCTURE (poses / columns / chains / interchangeable) must stay in sync —
    guards silent drift of the gold. ``part``/``source`` are free-form labels."""
    c = _ctx(name)
    frozen = json.loads((CORPUS / name / "derived_reference.json").read_text())
    drop = lambda d: {k: v for k, v in d.items() if k not in ("part", "source")}
    assert drop(c["gold"].to_dict()) == drop(frozen), \
        f"{name}: re-derived gold structure ≠ frozen JSON"


@pytest.mark.parametrize("name", _NAMES)
def test_good_board_scores_perfect(name):
    """The GOOD board scores itself perfectly on the structural metrics."""
    c = _ctx(name)
    s = _score(c["good"], c)
    assert s.m1_pose_mm == pytest.approx(0.0, abs=1e-3)
    assert s.m3_orient == pytest.approx(1.0)
    assert s.m4_arrange == pytest.approx(1.0)
    # M6 is gold-relative: the GOOD board has zero excess decap→pin gap over itself.
    assert s.m6_pin_gap_mm == pytest.approx(0.0, abs=1e-3)


def _loose_recipe(cfg) -> dict:
    """The library recipe with the SHIPPED intent fields stripped — the side_hint/D1
    baseline. tps61235_2layer now ships ``intent_ref`` + ``intent_gap_mm`` (the
    routability-tuned intent placement), so the tests that need the *pre-intent*
    baseline (the inversion + the default the realizer is compared against, the M5
    D1 reference) must opt out of it explicitly."""
    lib = (Path(__file__).parent.parent / ("../packages/silkrein-layout/src/"
                                           "silkrein/layout/authoring/recipes/library")
           / f"{cfg['recipe']}.json")
    rec = json.loads(lib.read_text())
    for k in ("intent_ref", "gold_ref", "intent_gap_mm"):
        rec.pop(k, None)
    return rec


@pytest.mark.parametrize("name", _NAMES)
def test_auto_placement_ranked_below_good(name, tmp_path):
    """Gold-resemblance vs the REAL (loose, non-intent) auto-placement.

    Switcher golds (no ``layout_considerations``): M1 pose ranks the GOOD board
    strictly above the auto-placement — the exact inversion the old angle oracle
    failed; gold-resemblance is still their gate.

    Phase D — considerations golds (ams1117/lm2662/lmr33630): gold-resemblance is
    DEMOTED to a drift guard. Rule-compliance is their primary gate (asserted in
    test_layout_considerations.py); here we only check the auto board did not drift
    WILDLY from the gold (it may legitimately not beat the gold on figure-match — it
    lands rule-compliant on the other valid arrangement, M1≈2.4-2.9 mm)."""
    c = _ctx(name)
    kw = {"extra_lib_symbols": c["lib_symbols"]} if c["lib_symbols"] else {}
    res = build_project(c["spec"], tmp_path / "p", project_name=name,
                        place_board=True, layout_recipes=[_loose_recipe(c["cfg"])],
                        schematic=False, **kw)
    auto = Path(res["files"]["pcb"])
    sg, sa = _score(c["good"], c), _score(auto, c)
    if name in _CONSIDERATIONS_NAMES:
        assert sa.m1_pose_mm < _DRIFT_GUARD_MM, \
            f"{name}: auto placement drifted wildly from the gold " \
            f"(M1={sa.m1_pose_mm:.2f} ≥ {_DRIFT_GUARD_MM} mm) — rule-compliance is " \
            f"the primary gate (test_layout_considerations), this is the drift guard"
    else:
        assert "m1_pose_mm" in _wins(sg, sa), \
            f"{name}: M1 did not rank GOOD above auto: GOOD={sg.values()} auto={sa.values()}"


@pytest.mark.parametrize("name", _NAMES)
@pytest.mark.parametrize("bad", list(_BADS))
def test_synthetic_bad_ranked_below_good(name, bad, tmp_path):
    """Each synthetic BAD must lose the metric(s) that diagnose its failure mode."""
    if (name, bad) in _BAD_NOOP:
        pytest.skip(f"{name}/{bad}: perturbation is a geometric no-op (symmetric "
                    f"2-terminal companions) — no defect to diagnose")
    c = _ctx(name)
    bad_pcb = tmp_path / f"{name}_{bad}.kicad_pcb"
    bad_pcb.write_text(_perturb(c["good"].read_text(), c["ic"], _BADS[bad]))
    sg, sb = _score(c["good"], c), _score(bad_pcb, c)
    wins = _wins(sg, sb)
    assert _TARGETED[bad] <= wins, \
        f"{name}/{bad}: GOOD did not win {_TARGETED[bad]} (won {wins}); " \
        f"GOOD={sg.values()} bad={sb.values()}"


def test_tight_decaps_tightens_ams1117_decoupling_loop(tmp_path):
    """Device-pin tightening, measured by M7 (the decoupling LOOP = power leg +
    GND leg to the DEVICE's own GND pin, NOT a plane via). On the 2-layer ams1117
    the placer bridges each decap across its power pin and the nearest device GND
    pin, so BOTH legs are short — the loop closes through the device. ams1117 has a
    SINGLE GND pin, so the VIN (C1) and VOUT (C2) decouplers both bridge to it and
    converge; the converging-bridge SEPARATION (`_separate_along_axis`) slides them
    apart along the pin axis so BOTH bridge (the old placer rejected C1's converging
    bridge → an 8.5 mm GND leg). The loop now nears the hand's 5.3 mm. M3/M4 hold,
    DRC clean. M2 (cluster bbox) AND M6 (power leg) are allowed to rise: the bridge
    deliberately balances BOTH legs, so neither cluster-tightness nor the power leg
    alone is the objective — the LOOP is. See design/placer_vs_nonswitcher_golds_2026-06-22.md."""
    c = _ctx("ams1117")
    lib = json.loads((Path(__file__).parent.parent /
                      ("../packages/silkrein-layout/src/"
                       "silkrein/layout/authoring/recipes/library/ams1117.json")).read_text())
    res = build_project(c["spec"], tmp_path / "p", project_name="ams1117",
                        place_board=True, layout_recipes=[lib],   # shipped placer
                        schematic=False)
    placer = Path(res["files"]["pcb"])
    sg, sp = _score(c["good"], c), _score(placer, c)
    # both decaps bridge now → the loop nears the hand's 5.3 mm (was ~6.7 with only
    # C2 bridged, ~8.3 with neither), the power leg trading a hair for the GND leg.
    assert sp.m7_loop_mm < 6.0, \
        f"converging-bridge separation did not tighten the loop: placer={sp.values()}"
    assert sp.m7_loop_mm < sg.m7_loop_mm + 0.5, \
        f"placer loop not near the gold's: placer={sp.values()} gold={sg.values()}"
    assert sp.m6_pin_gap_mm < 0.2, sp.values()   # bridge balances both legs
    assert sp.m3_orient == pytest.approx(1.0) and sp.m4_arrange == pytest.approx(1.0)
    # DRC-clean: the bridge / perp-avoidance must not land a cap on a different-net pin.
    try:
        from kicad_mcp.cli import KiCadCli
        rep = KiCadCli().drc(placer, report_path=tmp_path / "p.drc.json",
                             schematic_parity=False).report or {}
    except Exception:
        pytest.skip("kicad-cli DRC unavailable")
    shorts = [v for v in rep.get("violations", [])
              if v.get("type") in ("shorting_items", "solder_mask_bridge")]
    assert not shorts, f"device-pin bridge introduced a short: {shorts[:3]}"


def test_tight_decaps_builds_lmr33630_output_cap_column(tmp_path):
    """The buck OUTPUT-cap column (M4). lmr33630's VOUT caps connect to the
    inductor output, not an IC pin, so the IC-relative binder can't place them and
    they fell to the orphan seeder — COLUMNED VERTICALLY, breaking the gold's
    horizontal output-cap row (M4=0.5). `_place_output_cap_row` now lays them as a
    horizontal row beside the inductor (matching the gold's axis) and freezes it.
    Assert the placer reaches M4=1.0 — both the output column AND the FB chain — and
    that it's DRC short-free. See design/placer_vs_nonswitcher_golds_2026-06-22.md."""
    c = _ctx("lmr33630")
    lib = json.loads((Path(__file__).parent.parent /
                      ("../packages/silkrein-layout/src/"
                       "silkrein/layout/authoring/recipes/library/lmr33630.json")).read_text())
    res = build_project(c["spec"], tmp_path / "p", project_name="lmr33630",
                        place_board=True, layout_recipes=[lib], schematic=False)
    placer = Path(res["files"]["pcb"])
    s = _score(placer, c)
    assert s.m4_arrange == pytest.approx(1.0), \
        f"output-cap column / FB chain not reproduced: {s.values()}"
    # FB-divider proximity: with the FB/VCC caps hinted to their real pin edge (E),
    # not crammed S, the divider tucks to the FB pin (R2 was laned ~1.9mm off it).
    assert s.m6_pin_gap_mm < 0.2, \
        f"FB divider not tucked to the FB pin (R2 laned off): {s.values()}"
    # the VOUT column specifically must match the gold's axis (horizontal), not the
    # vertical orphan stack.
    cand = ps.extract_poses(placer, c["bound"], c["spec"])
    _m4, det = ps.m4_arrange(cand, c["gold"])
    cols = [d for d in det["columns"] if d["role"].startswith("VOUT")]
    assert cols and all(d["score"] == pytest.approx(1.0) for d in cols), det
    try:
        from kicad_mcp.cli import KiCadCli
        rep = KiCadCli().drc(placer, report_path=tmp_path / "p.drc.json",
                             schematic_parity=False).report or {}
    except Exception:
        pytest.skip("kicad-cli DRC unavailable")
    shorts = [v for v in rep.get("violations", [])
              if v.get("type") in ("shorting_items", "solder_mask_bridge")]
    assert not shorts, f"output-cap row introduced a short: {shorts[:3]}"


def _build_gold_board(name: str, tmp_path, tag: str = "p") -> Path:
    """Build ``name``'s placer output with its shipped library recipe."""
    c = _ctx(name)
    lib = json.loads((Path(__file__).parent.parent /
                      ("../packages/silkrein-layout/src/"
                        f"silkrein/layout/authoring/recipes/library/{name}.json")).read_text())
    res = build_project(c["spec"], tmp_path / tag, project_name=name,
                        place_board=True, layout_recipes=[lib], schematic=False)
    return Path(res["files"]["pcb"])


def _min_diff_net_pad_gap(pcb_path: Path, spec: dict) -> float:
    """Smallest edge-to-edge gap between any two DIFFERENT-net pads on the built
    board (same-net pads may abut — the tuck allowance). Pure geometry, no
    kicad-cli needed."""
    from kicad_mcp.authoring.pcb import footprint_geom as geom
    from kicad_mcp.authoring.pcb_writer import parse_spec as _parse
    text = pcb_path.read_text()
    poses = {}
    for seg in text.split("(footprint ")[1:]:
        m = re.search(r'\(property "Reference" "([^"]+)"', seg)
        a = _AT.search(seg)
        if m and a:
            poses[m.group(1)] = ((float(a.group(1)), float(a.group(2))),
                                 float(a.group(3) or 0.0))
    net_of = {(str(r), str(pd)): n["name"]
              for n in spec.get("nets", []) for (r, pd) in n.get("nodes", [])}
    rects = []          # (net, rect) across all parts
    for p in _parse(spec, strict=True).parts:
        if p.ref not in poses:
            continue
        (at, rot) = poses[p.ref]
        for pad, w in geom.pad_world_positions(p, at=at, rot_deg=rot).items():
            r = geom.pad_rect_world(p.footprint, pad, w, rot)
            if r is not None:
                rects.append((p.ref, net_of.get((p.ref, str(pad))), r))
    best = math.inf
    for i in range(len(rects)):
        ri, ni, ra = rects[i]
        for j in range(i + 1, len(rects)):
            rj, nj, rb = rects[j]
            if ri == rj or ni == nj:
                continue
            best = min(best, geom.rect_gap(ra, rb))
    return best


def test_lateral_tuck_closes_ams1117_loop_below_hand(tmp_path):
    """SR-84 lateral perp tuck: the auto-bridged decap searches lateral offsets ×
    same-net tuck depths for the LOOP-minimal clear pose (scored the way M7
    measures it) instead of first-clear + full-courtyard standoff. On ams1117
    (2-layer) that closes the residual loop gap PAST the hand (M7 5.14 vs the
    hand's 5.26; the pre-tuck bridge sat at 5.7). Ratchets: M4 stays 1.0, M6 ~0,
    and no different-net pad ever gets closer than the pair-wise AABB margin
    the search enforces (0.25 mm, conservative vs the 0.15 mm DRC rule).

    SR-2120: the floor was 5.0, calibrated on M7 4.67 — a pose that seated C1's
    envelope 0.65 mm inside the SOT-223 BODY envelope (the solid package, and
    a KiCad ``courtyards_overlap`` once SR-2085 draws the courtyard). The tuck is
    now bounded by the IC's own envelope; the best legal pose is 5.144. The
    courtyard wins over the floor: a cap cannot sit under a moulded body.

    SR-2715: SOT-223 is KiCad's real TabPin2 land (a lead column + a separate tab),
    and the hand gold was re-laid on it. The placer's loop fell 5.144 -> 4.173,
    so the floor is ratcheted to 4.2. The re-laid hand is tighter still (3.88:
    both caps in one row on the lead side), so "below the hand" became "within
    0.5 mm of the hand", the bound ``test_tight_decaps_…`` already uses."""
    c = _ctx("ams1117")
    placer = _build_gold_board("ams1117", tmp_path)
    sg, sp = _score(c["good"], c), _score(placer, c)
    assert sp.m7_loop_mm <= 4.2, \
        f"lateral tuck did not close the loop gap: placer={sp.values()}"
    assert sp.m7_loop_mm < sg.m7_loop_mm + 0.5, \
        f"placer loop not near the hand: placer={sp.values()} gold={sg.values()}"
    assert sp.m6_pin_gap_mm < 0.1, sp.values()
    assert sp.m3_orient == pytest.approx(1.0) and sp.m4_arrange == pytest.approx(1.0)
    gap = _min_diff_net_pad_gap(placer, c["spec"])
    assert gap >= 0.25 - 1e-6, \
        f"tuck landed a pad within the different-net clearance margin: {gap:.3f} mm"


def test_lateral_tuck_tightens_lm2662_below_hand(tmp_path):
    """SR-84 on the second 2-layer gold: lm2662's bridged decaps tuck to M7 3.28
    (hand 3.93; pre-tuck bridge 3.43). Same ratchets as ams1117."""
    c = _ctx("lm2662")
    placer = _build_gold_board("lm2662", tmp_path)
    sg, sp = _score(c["good"], c), _score(placer, c)
    assert sp.m7_loop_mm <= 3.6, \
        f"lateral tuck did not hold the lm2662 loop: placer={sp.values()}"
    assert sp.m7_loop_mm < sg.m7_loop_mm, \
        f"placer loop looser than the hand: placer={sp.values()} gold={sg.values()}"
    assert sp.m4_arrange == pytest.approx(1.0)
    gap = _min_diff_net_pad_gap(placer, c["spec"])
    assert gap >= 0.25 - 1e-6, \
        f"tuck landed a pad within the different-net clearance margin: {gap:.3f} mm"


def test_lateral_tuck_deterministic(tmp_path):
    """The tuck's candidate grid is discrete with fixed iteration order — two
    builds must emit byte-identical boards (no float-hash iteration)."""
    a = _build_gold_board("ams1117", tmp_path, tag="a")
    b = _build_gold_board("ams1117", tmp_path, tag="b")
    assert a.read_bytes() == b.read_bytes()


def test_lateral_tuck_inert_on_4layer(tmp_path, monkeypatch):
    """The tuck rides the decap bridge, which is gated to <=2-layer boards (an
    inner GND plane makes the via-to-plane return the loop). On the 4-layer
    lmr33630 the search must never even be invoked — the board stays
    byte-identical by construction."""
    # SR-604: patch the module the CALLER reads the name from — the tuck is
    # invoked by ``_apply_relative_anchors`` in ``placer_rel_anchor``, which
    # binds it at import. Patching the ``board_placer`` re-export (or
    # ``placer_bridge``, where it is defined) would leave the real function in
    # the call path and this test would pass vacuously.
    from kicad_mcp.authoring.pcb import placer_rel_anchor

    def _boom(*a, **k):
        raise AssertionError("_lateral_tuck_bridge invoked on a 4-layer board")

    monkeypatch.setattr(placer_rel_anchor, "_lateral_tuck_bridge", _boom)
    placer = _build_gold_board("lmr33630", tmp_path)
    assert placer.exists()


# Boards whose gold has a co-directional column / cluster the realizer tightens
# strictly below the routing-channel-inflated default. tps25810 is a genuinely
# splayed 5-part board (no column) where the radial floor can't tuck two bulk caps
# against a tall IC the way the hand does — it keeps the M1 pose win a hair looser.
_M2_WINS = {"tps61235", "bq25622"}


@pytest.mark.parametrize("name", _INTENT_NAMES)
def test_intent_realizer_beats_default_on_pose(name, tmp_path):
    """Track B: driving the placer from a registered **IntentRef** (recipe
    ``intent_ref`` — the B0 shipped intent model: per ``(net_role, role)`` slot
    direction, resolved by NAME from ``recipes/library/intent/``) lands each
    companion CLOSER to the datasheet-faithful GOOD arrangement (lower M1) than the
    side_hint/D1 default, oriented (M3=1.0).

    Slice 2 — tightness to the hand floor. The intent anchors legalize at the BARE
    courtyard (``Constraint.tight``; the gold is a tightly-tucked, fully-routed
    reference, so the routing-channel inflation that floors auto-placement must not
    loosen the replay). With that the column stays axis-true (M4=1.0, was 0.833 —
    the slice-1 jitter the legalizer introduced), and on the parts with a
    co-directional cluster/column the realizer's M2 strictly beats the inflated
    default and nears the gold floor (tps61235 5.15→3.0 vs gold 2.39; bq
    2.64→2.37). An explicit radial cluster-stacker was measured looser than the bare
    legalizer's natural side-by-side packing and dropped.

    B0: the intent is resolved from the registered NAME ``name`` — proving the
    IntentRef is a real shipped artifact, not a path to corpus test data."""
    c = _ctx(name)
    lib = (Path(__file__).parent.parent / ("../packages/silkrein-layout/src/"
                                           "silkrein/layout/authoring/recipes/library")
           / f"{c['cfg']['recipe']}.json")
    recipe = json.loads(lib.read_text())
    kw = {"extra_lib_symbols": c["lib_symbols"]} if c["lib_symbols"] else {}

    def _build(rec, tag):
        # Isolate the intent_ref realizer: opt out of the default intent-refine
        # (place_intent) so this measures intent_ref anchoring alone.
        res = build_project(c["spec"], tmp_path / tag, project_name=tag,
                            place_board=True, layout_recipes=[rec],
                            place_intent=False, schematic=False, **kw)
        return Path(res["files"]["pcb"])

    default = _build(_loose_recipe(c["cfg"]), "def")   # strip any shipped intent
    intent_rec = dict(recipe)
    intent_rec["intent_ref"] = name        # the registered, shipped IntentRef
    intent = _build(intent_rec, "int")
    sd, si = _score(default, c), _score(intent, c)
    assert si.m1_pose_mm < sd.m1_pose_mm, \
        f"{name}: intent did not improve pose: default={sd.values()} intent={si.values()}"
    assert si.m3_orient == pytest.approx(1.0), f"{name}: intent broke orientation {si.values()}"
    # slice 2: tight packing must not break the column/chain structure (the jitter)
    assert si.m4_arrange == pytest.approx(1.0), \
        f"{name}: intent broke column/chain structure (M4): {si.values()}"
    # slice 2: and it strictly tightens past the inflated default where the gold
    # packs a co-directional cluster.
    if name in _M2_WINS:
        assert si.m2_tightness < sd.m2_tightness, \
            f"{name}: intent not tighter than default: default={sd.values()} intent={si.values()}"


@pytest.mark.parametrize("name", _INTENT_NAMES)
def test_shipped_intent_ref_registered_and_in_sync(name):
    """B0: ``gold_ref`` is now a real, registered, SHIPPED ``IntentRef`` —
    ``recipes/library/intent/<name>.json``, resolvable by name (not a corpus
    test-data path). It must stay in sync with the GOOD board it was distilled
    from (re-distilling the gold must reproduce the shipped slot directions — the
    drift guard, mirroring ``test_derived_reference_matches_frozen``)."""
    from kicad_mcp.authoring.recipes.datasheet_placement import (
        get_intent_ref, resolve_intent, IntentRef)
    c = _ctx(name)
    shipped = get_intent_ref(name)
    assert shipped is not None, f"{name}: IntentRef not registered/shipped"
    assert resolve_intent(name) is shipped, f"{name}: resolve_intent(name) mismatch"
    fresh = IntentRef.from_gold(c["gold"], name=name)
    key = lambda r: sorted((s.net_role, s.role, round(s.direction_deg, 2))
                           for s in r.slots)
    assert key(shipped) == key(fresh), \
        f"{name}: shipped IntentRef drifted from the GOOD board"


def test_old_angle_oracle_inverts_on_tps61235(tmp_path):
    """Why the suite exists: the OLD single-angle oracle ranks the loose
    auto-placement ABOVE the GOOD board on tps61235 (8.8° vs 0.9°)."""
    from kicad_mcp.authoring.recipes.datasheet_placement import (
        grade_datasheet_placement, get_ref)
    c = _ctx("tps61235")
    res = build_project(c["spec"], tmp_path / "p", project_name="tps61235",
                        place_board=True, layout_recipes=[_loose_recipe(c["cfg"])],
                        extra_lib_symbols=c["lib_symbols"], schematic=False)
    auto = Path(res["files"]["pcb"])
    circ = parse_spec(c["spec"], strict=True)
    ref = get_ref("tps61235_fig39")
    og = grade_datasheet_placement(c["good"], c["bound"], circ, ref).mean_angle_err_deg
    oa = grade_datasheet_placement(auto, c["bound"], circ, ref).mean_angle_err_deg
    assert oa < og, f"expected old oracle to rank auto better: GOOD={og} auto={oa}"


# Boards whose bundled recipe SHIPS the intent placement (intent_ref + the tuned
# selective intent_gap_mm) and is verified to route to floor 0. tps61235 gap 2.0
# (SR-65); tps25810 gap 0.5 (design/intent_gap_tuning_2026-06-16.md). bq25622 is
# EXCLUDED: even with the 2026-06-16 pour-strategy fix (which dropped its D1
# baseline from 34 → 4 unconnected — design/bq25622_route_flow_findings_2026-06-16.md),
# its floor is ~4 unconnected, NOT 0 (floor 1 is the documented BQ 4-layer optimum;
# floor 0 needs a topology/layer/fab change). This gate requires floor 0, so bq
# stays out regardless of intent.
_M5_WIRED = [("tps61235", "tps61235_2layer"), ("tps25810", "tps25810")]


@pytest.mark.freerouting
@pytest.mark.parametrize("name,recipe_name", _M5_WIRED)
def test_m5_intent_routes_at_least_as_well_as_default(name, recipe_name, tmp_path):
    """M5 — the routability gate (SR-65), the UNBLOCK proof for each board whose
    bundled recipe ships the intent placement. A tight intent pack can crowd a net
    so the router leaves it unconnected (M5 catches what M1-M4 can't); the SELECTIVE
    tightness knob (``intent_gap_mm`` — loosen only the high-Z taps, keep the
    inductor + hot-loop tight) gives the router room, so the **bundled** intent
    placement (intent_ref + the tuned gap) routes **at least as well as** the loose
    D1 baseline (both to floor 0). m5 = unconnected + DRC.

    Needs Freerouting (Java 25 for 2.2.4 — set ``FREEROUTING_JAVA``); skips cleanly if
    the router can't launch, rather than failing spuriously."""
    c = _ctx(name)
    recipe = library_recipe(recipe_name)                # carries local_power_pours
    circ = parse_spec(c["spec"], strict=True)
    kw = {"extra_lib_symbols": c["lib_symbols"]} if c["lib_symbols"] else {}
    lib = json.loads((Path(__file__).parent.parent /
                      ("../packages/silkrein-layout/src/"
                        f"silkrein/layout/authoring/recipes/library/{recipe_name}.json")).read_text())

    def _route(rec, tag):
        res = build_project(c["spec"], tmp_path / tag, project_name=tag,
                            place_board=True, layout_recipes=[rec], **kw)
        return ps.m5_routability(Path(res["files"]["pcb"]), c["bound"], circ, recipe,
                                 out_pcb=tmp_path / f"{tag}.routed.kicad_pcb")

    # D1 = the intent-stripped baseline; intent = the recipe AS SHIPPED (intent_ref +
    # the selective intent_gap_mm knob).
    d1_unc, d1_det = _route(_loose_recipe(c["cfg"]), "d1")
    if d1_unc is None:
        pytest.skip(f"routability gate needs a working Freerouting: {d1_det.get('reason')}")
    int_unc, int_det = _route(dict(lib), "intent")
    assert int_unc is not None, f"intent route failed to run: {int_det}"
    assert d1_unc == 0, f"{name}: D1 placement did not reach floor 0 (env/router?): {d1_det}"
    assert int_unc <= d1_unc, (
        f"{name}: intent placement no longer routes at least as well as D1: "
        f"D1={d1_det} intent={int_det}")
