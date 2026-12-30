"""Phase-0 (0b) two-tier golden harness for the sch_gd corpus emit.

Two goldens, because the timing reality (measured 2026-06-09) is that one
auto-select ``run_on_spec`` is 40-120 s/fixture and a full-corpus auto-select
golden is ~20 min:

  * FAST fixed-combo EMIT-golden (the Phase-2 inner loop, ~1-9 s/fixture).
    Phase 2 (decompose glue.py) changes NO output and does not touch selection,
    so emitting each fixture under a FIXED combo — the combo :func:`select_combo`
    records, passed as explicit ``_run_once`` kwargs — is a complete, fast
    byte-net. That combo is the one ``_auto_select_levers`` ACTUALLY ships:
    the registry pick with the ``rescue_levers`` fallback already folded in.
    Because ``_run_once`` is a pure function of ``(spec, combo)`` (Phase 0a),
    the fixed emit then reproduces the auto-select emit BYTE-IDENTICALLY.

    That claim is no longer a comment: ``test_golden_selection_invariant.py``
    asserts ``emit_fixed(fx, select_combo(fx)) == emit_auto(fx)`` on the
    fixtures where the rescue actually fires, so a future change that
    re-introduces the asymmetry fails loudly instead of silently.

    SR-630 is what that guard exists for. ``select_combo`` used to return the
    registry's PRE-rescue combo while ``run_on_spec`` shipped the POST-rescue
    one, so the two paths diverged on 4 of 5 measured fixtures and the "fast"
    tier gated a sheet nothing ships.

  * SLOW auto-select SELECTION-golden (gates Phase 1/3, ~20 min full corpus).
    The bare ``run_on_spec(spec)`` emit, which re-runs the O(N²) lever sweep.
    Behavior-CHANGING phases (1/3) re-baseline this with a reviewed diff.

The selection-golden ALSO records the chosen lever combo (the localized
"combo-golden" — a diagnostic, not a behavior-change gate on 1/3) so the fast
path can reproduce the auto emit without paying the sweep.

Golden files (committed under ``tests/goldens/sch_gd_emit/``):
  <fixture>.combo.json   -> {"combo": {...}}              (selection-golden, cheap)
  <fixture>.canon.sch    -> canonicalize(fixed emit)      (emit-golden, fast)
  <fixture>.score.json   -> {"lex": [l,h,s,c]}            (localized score-vector, optional)
  hier/<fixture>__<sheet>.canon.sch                       (SR-2436: a hierarchical build's
  hier/<fixture>__root.canon.sch                           pages + root, one file each;
                                                           see "hierarchical goldens" below)

Update path: set env ``SCH_GD_UPDATE_GOLDENS=1`` (the ``--update-goldens``
equivalent) to (re)write goldens instead of asserting. A re-baseline must show
the diff AND the lex/netlist gates (B/0c) — this harness prints the unified diff
on mismatch so every delta is reviewed.
"""

from __future__ import annotations

import difflib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .canonical import canonicalize

# --- corpus + emit plumbing -------------------------------------------------


def _legacy_root() -> Path:
    """The repo's ``kicad_mcp/`` dir (the one that holds ``tests/`` and ``renders/``).

    This file lives in ``packages/silkrein-schematic`` since SR-3090, so a fixed
    ``parents[N]`` no longer lands there: walk up to the checkout that has it.
    """
    here = Path(__file__).resolve()
    for base in here.parents:
        cand = base / "kicad_mcp"
        if (cand / "tests").is_dir() and (cand / "kicad_mcp").is_dir():
            return cand
    # outside a checkout (an installed wheel) there is no corpus: name where it
    # would be, so a reader fails on the missing file rather than at import
    return here.parents[-1] / "kicad_mcp"


PKG_ROOT = _legacy_root()  # .../<repo>/kicad_mcp
CORPUS = PKG_ROOT / "tests" / "datasets" / "hand_authored_references"
# Committed canonical goldens live in the test tree (one golden per fixture).
GOLDEN_DIR = PKG_ROOT / "tests" / "goldens" / "sch_gd_emit"

# Final-emit serialize args — must match what build_project/build_sch ships so
# the golden is the artifact users actually get (center + crossing-stub relocate +
# horizontal Reference/Value text — all final-emit-only cosmetics).
# ``pierce_clear`` (SR-126) is NOT a cosmetic: it is the final-emit pierce-CLEAR
# actor, enrolled default-ON at the ship frame. It belongs here for the same
# reason the others do — a golden emitted without it is a sheet no user receives.
# Keep this list in lockstep with sch_writer.build_sch's serialize_to_file call.
SERIALIZE_KW = dict(paper="A4", center_on_page=True, relocate_crossing_stubs=True,
                    horizontal_fields=True, hide_placeholder_pin_numbers=True,
                    pierce_clear=True)


def load_spec(fixture: str) -> dict:
    return json.loads((CORPUS / fixture / "spec.json").read_text())


# SR-801: fixtures carrying ``"_tier": "large"`` in their spec sit ABOVE the SR-708
# size gate (47/68/115 parts). A single UNSELECTED emit of one is 103 s / 384 s /
# ~22 min, and a SELECTED 115-part pass is ~5 h, so they cannot ride in any
# routine tier — every whole-corpus enumerator must go through here and get the
# routine set by default. Opting in is explicit: ``tier="large"`` (just those) or
# ``tier="all"``. The flag is declared per-fixture rather than inferred from part
# count on purpose: cost tracks pins and density, not parts
# (``mcu_quad_decoupling`` is 8 parts / 4.3 s, ``led_bank4`` 9 parts / 0.3 s), so
# a count threshold would classify the wrong things silently.
LARGE_TIER = "large"


def fixture_tier(fixture: str) -> str:
    """``"large"`` or ``"routine"`` — the tier a fixture declares in its spec."""
    try:
        return json.loads((CORPUS / fixture / "spec.json").read_text()).get(
            "_tier", "routine")
    except (OSError, ValueError):
        return "routine"


def list_fixtures(tier: str = "routine") -> list[str]:
    """Corpus fixture names.

    ``tier="routine"`` (default) EXCLUDES the large SR-801 fixtures; ``"large"``
    returns only those; ``"all"`` returns everything.
    """
    if tier not in ("routine", "large", "all"):
        msg = f"unknown tier {tier!r}; expected 'routine', 'large' or 'all'"
        raise ValueError(msg)
    names = sorted(p.parent.name for p in CORPUS.glob("*/spec.json"))
    if tier == "all":
        return names
    want_large = tier == LARGE_TIER
    return [n for n in names if (fixture_tier(n) == LARGE_TIER) is want_large]


#: The ship-frame-only serializer rungs every shipped sheet takes (SR-2077, SR-2167,
#: SR-2314) — kept out of ``SERIALIZE_KW`` so no in-pipeline scoring frame sees them.
SHIP_RUNGS = {"collapse_point_wires": True, "turn_stacked_flags": True,
              "turn_flags_off_own_pin": True,
              # #443: a caption in an IC's pin-name strip moved off it.
              "strip_caption_repair": True}


def _serialize(res, *, omit_invented_titles: bool = True,
               flags_own_place: bool = True) -> str:
    """The golden's emit — :func:`serialize_shipped` as the public writer writes it:
    every ship-frame rung, and without the title of an invented-name cluster box
    (SR-2003). ``omit_invented_titles=False`` is the SR-126 guard's frame (SR-2580);
    ``flags_own_place=False`` the comb planner's (#1145)."""
    return serialize_shipped(res, omit_invented_titles=omit_invented_titles,
                             flags_own_place=flags_own_place, **SHIP_RUNGS)


def serialize_shipped(res, *, omit_invented_titles: bool = False,
                      collapse_point_wires: bool = False,
                      turn_stacked_flags: bool = False,
                      turn_flags_off_own_pin: bool = False,
                      strip_caption_repair: bool = False,
                      flags_own_place: bool = True) -> str:
    """THE ship-frame serialization of a build: the sheet the goldens record.

    One function, two consumers, so they cannot drift: the golden harness (via
    ``_serialize``) and the SR-126 legibility guard
    (``sch_gd.ship_guard.shipped_diag_lex``), which judges the pick on this
    exact text. The guard's previous lens serialized with ``paper="A4"`` alone —
    no ``SERIALIZE_KW``, ``net_intent`` or ``destack_escape_rings`` — and charged
    HARDs the shipped sheet does not carry (tps59124 ``{}``: 27 vs 0). Mutates
    ``res.geometry`` (``relocate_crossing_stubs``); pass a private copy.

    ``omit_invented_titles`` (SR-2003) is the ONE element the two consumers differ
    by, and deliberately: the golden (and ``sch.gd_bridge``, the public writer)
    pass True and get the file a user receives; the guard keeps it off and
    judges the pick WITH the invented cluster title, as every other selection
    frame does — see ``serialize()``'s note for why it has to. Both reach this
    through :func:`shipped_text` (SR-2580), which takes the ship step and every
    ``SHIP_RUNGS`` rung first; the rung defaults here stay OFF for the tests
    that serialize a raw build."""
    from silkrein.schematic.authoring.sch_gd.serialize import serialize
    # SR-1025: ship-frame-only rung, passed HERE rather than via SERIALIZE_KW —
    # ``glue._ship_frame_lex_cost`` (inside _run_once's refine guard) and
    # ``registry._final_frame_shorts`` consume SERIALIZE_KW as a SCORING frame,
    # and the rung must stay invisible to every placement/selection decision.
    # SR-1102/SR-1411: the R25 hidden-property carrier ships on the public artifact,
    # so the golden carries it too (property lines only — no ink, lex-invariant).
    return serialize(res.geometry, res.parts, res.catalog,
                     net_intent=getattr(res, "net_intent", None), **SERIALIZE_KW,
                     destack_escape_rings=True,
                     omit_invented_titles=omit_invented_titles,
                     # SR-2077: ship-frame-only for the same reason (``SHIP_RUNGS``).
                     collapse_point_wires=collapse_point_wires,
                     # SR-2167: ship-frame-only, the same way.
                     turn_stacked_flags=turn_stacked_flags,
                     # SR-2314: ship-frame-only, the same way.
                     turn_flags_off_own_pin=turn_flags_off_own_pin,
                     # #443: ship-frame-only, the same way.
                     strip_caption_repair=strip_caption_repair,
                     flags_own_place=flags_own_place,
                     # SR-1651: the ship path passes the driven set (gd_bridge);
                     # without it every golden carried a redundant PWR_FLAG on
                     # each driven rail — ERC pin_to_pin the user never saw.
                     driven_power_nets=getattr(res, "driven_power_nets", frozenset()))


def emit_shipped(spec: dict, combo: dict | None) -> str:
    """The sheet a user receives for ``spec`` under ``combo``: the SHIPPED build
    (``selection.ship_build``) serialized exactly as the golden records it.

    One function for every consumer that means "the shipped sheet" — the golden
    harness (:func:`emit_fixed`) and the corpus floors
    (``invariants.shipped_lex``, SR-2368), so the floor can never again gate a
    build the goldens (and ``build_project``) do not ship."""
    from .emit_cache import cached_run_once
    return shipped_text(spec, cached_run_once(spec, combo), combo)


def shipped_text(spec: dict, res, combo: dict | None, *,
                 omit_invented_titles: bool = True) -> str:
    """The shipped sheet's TEXT for ``res`` (a PRIVATE build of ``combo``):
    :func:`shipped_build`, then :func:`_serialize`. The goldens take the default;
    the SR-126 guard (``ship_guard.shipped_diag_lex``) passes
    ``omit_invented_titles=False`` — its one documented difference — so the two
    can no longer part on the ship step or a ship-frame rung (SR-2580)."""
    return _serialize(shipped_build(spec, res, combo),
                      omit_invented_titles=omit_invented_titles)


def shipped_build(spec: dict, res, combo: dict | None):
    """SR-2124 / SR-2580: ``res`` (a PRIVATE build of ``combo``) as it SHIPS — the
    post-selection step ``_auto_select_levers`` takes: the member-body repair
    rebuild when the build left a run cut through its own member's body (built
    through ``cached_run_once``), then SR-2209's struck-label flip, in place.

    The one ship step for every consumer that means "the shipped sheet" — the
    goldens (:func:`emit_shipped`), the SR-2209 frame-split guard
    (:func:`ship_guarded_combo`) and the SR-126 guard's lenses (through
    :func:`shipped_text`), which once judged ``res`` WITHOUT it and
    charged the struck labels the flip clears (SR-2580: tps546c23 ink lens
    (0,23,8,20) vs the shipped (0,8,7,23))."""
    from ..selection import ship_build
    from .emit_cache import cached_run_once
    return ship_build(spec, res, build=lambda sp, **kw: cached_run_once(sp, kw),
                      **(combo or {}))


def emit_fixed(fixture: str, combo: dict) -> str:
    """Fast path: emit ``fixture`` under an EXPLICIT lever combo (single
    ``_run_once``, ~1-9 s). Reproduces the auto-select emit when ``combo`` is the
    combo ``select_lever_combo_registry`` picks."""
    return emit_shipped(load_spec(fixture), combo)


def emit_auto(fixture: str) -> str:
    """Slow path: bare ``run_on_spec`` auto-select emit (~40-120 s)."""
    from silkrein.schematic.authoring.sch_gd.glue import run_on_spec
    res = run_on_spec(load_spec(fixture))
    return _serialize(res)


def select_combo(fixture: str) -> dict:
    """The combo the PRODUCTION selector picks today (the slow O(N²) sweep,
    ~40-120 s). Routes through the SAME two steps ``_auto_select_levers`` uses —
    the registry selector (with the absolute-floor rescue; slice 6 deleted the
    cascade and its env-var escape), and THEN the SR-102 legibility fallback
    ``rescue_levers`` — so the recorded combo goldens always reflect what a bare
    ``run_on_spec`` ships. (A historical direct-cascade call here once
    regenerated three fixtures' goldens WITHOUT the floor — mosfet_gate_drive
    recorded ``{}`` whose emit carried the wire-through-body family the floor
    exists to clear.)

    SR-630: the rescue step used to be MISSING here, and that broke this module's
    central invariant. ``rescue_levers`` runs POST-selection on the shipped build
    and can COMPOSE a kind-matched legibility lever onto the pick, so the
    registry's combo is the PRE-rescue one — re-emitting under it produces a
    different sheet from the one the selector shipped. Measured on the recorded
    goldens: ``tps25810`` picks ``{decap_anchor, port_labels}`` while the rescue
    ships ``+label_outward_justify``, and ``emit_fixed`` under the pre-rescue
    combo differed from ``emit_auto`` in exactly label justify/angle. Recording
    the POST-rescue combo restores byte-identity, because ``_run_once`` is a pure
    function of ``(spec, combo)`` (Phase 0a) — the same property ``rescue_levers``
    itself relies on when it rebuilds under the caller's diag.

    SR-826: the size gate is mirrored here too, and for the same reason. A bare
    ``run_on_spec`` only reaches ``_auto_select_levers`` when ``_design_is_small``
    holds; ABOVE the SR-708 ceiling it ships a single unselected ``_run_once`` —
    no registry pick and NO rescue — so the shipped combo is ``{}``. Calling the
    registry selector unconditionally recorded a combo production never obeys:
    measured on ``tps65263`` (31 parts, ceiling 30), the golden recorded
    ``{connection_aware_orient}`` while every user receives the ``{}`` emit, and
    the fast tier consequently gated a sheet nobody ships. That is the same
    failure as SR-630 (pre- vs post-rescue frame) and SR-742 (registry vs recorder
    frame), one level up: a lock that measures a frame no user receives can only
    lock in the wrong answer. See ``feedback_sch_gd_two_emit_frames``.

    Modelling the gate — rather than special-casing the fixture — also fixes the
    RECORDER for every future over-ceiling fixture, of which the corpus already
    has five (``adp5052`` plus the three SR-801 large ones, which have no committed
    goldens at all yet).
    """
    from silkrein.schematic.authoring.sch_gd.glue import _run_once
    from silkrein.schematic.authoring.sch_gd.registry import (
        rescue_levers,
        select_lever_combo_registry,
    )
    from silkrein.schematic.authoring.sch_gd.selection import (
        _design_is_small,
        above_gate_levers,
    )
    spec = load_spec(fixture)
    if not _design_is_small(spec):
        # SR-2264: and above it the shipped pass carries ``ABOVE_GATE_LEVERS``.
        return above_gate_levers(spec)
    combo = dict(select_lever_combo_registry(spec))
    # Mirror ``_auto_select_levers`` step for step: build under the pick, then
    # let the rescue have its say. Its exception swallow is deliberate there
    # (a rescue failure must not take down an otherwise good emit) and is
    # mirrored here so the recorded combo tracks production even when it trips —
    # including SR-1875's narrowing: signature drift / a missing import re-raises
    # there, so it re-raises here (a recorder must not bake a skipped rescue in).
    from silkrein.schematic.authoring.sch_gd.registry_rescue import RESCUE_BUG_EXCEPTIONS
    res = _run_once(spec, **combo)
    pre_rescue = dict(combo)
    try:
        combo, _ = rescue_levers(spec, combo, res)
    except RESCUE_BUG_EXCEPTIONS:
        raise
    except Exception:
        pass
    # SR-3166: and the lane opening that follows the ladder (``open_lanes.after_rescue``).
    from silkrein.schematic.authoring.sch_gd import open_lanes
    combo, _ = open_lanes.after_rescue(spec, combo, None)
    # SR-2209 item 1: and the ship step's frame-split guard, which can hand the
    # sheet back to the pre-rescue pick or to ``{}`` (see ``ship_lethal_guard``).
    return dict(ship_guarded_combo(spec, dict(combo), incumbents=(pre_rescue, {})))


def ship_guarded_combo(spec: dict, combo: dict, *, incumbents) -> dict:
    """The combo ``_auto_select_levers`` SHIPS for the post-rescue ``combo``:
    ``ship_lethal_guard.guard_ship`` on the shipped builds ``emit_fixed`` emits,
    so a recorded combo re-emits the shipped sheet byte for byte."""
    from ..ship_lethal_guard import guard_ship
    from .emit_cache import cached_run_once

    def _ship(c):
        return shipped_build(spec, cached_run_once(spec, c), c)
    out, _ = guard_ship(spec, combo, _ship(combo), incumbents=incumbents, ship=_ship)
    return out


def lex_vector(fixture: str, combo: dict) -> list[int]:
    """The canonical (lethal, hard, soft, cosmetic) lex tuple of the fixed emit,
    via the production serialized scorer (``_serialized_lex``). For the localized
    score-vector golden."""
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec
    from silkrein.schematic.authoring.sch_gd.glue import _serialized_lex

    from .emit_cache import cached_run_once
    spec = load_spec(fixture)
    res = cached_run_once(spec, combo)
    circuit = parse_spec(spec, strict=False)
    lt = _serialized_lex(res, circuit)
    return list(lt) if lt is not None else None


# --- golden file paths ------------------------------------------------------

def _combo_path(fixture: str) -> Path:
    return GOLDEN_DIR / f"{fixture}.combo.json"


def _canon_path(fixture: str) -> Path:
    return GOLDEN_DIR / f"{fixture}.canon.sch"


def _score_path(fixture: str) -> Path:
    return GOLDEN_DIR / f"{fixture}.score.json"


def updating() -> bool:
    return os.environ.get("SCH_GD_UPDATE_GOLDENS") == "1"


# --- stock-library variants (#100) --------------------------------------------
#
# An emitted sheet embeds the stock symbols it uses in ``lib_symbols``, copied
# from the KiCad libraries installed beside kicad-cli. When a KiCad release
# redraws one (10.0.9's TL431DBZ: shorter pins plus a line), the sheet changes
# with no change of ours: the embedded copy, and the fields the placer sets
# around that symbol's body. A variant golden under
# ``stock_variants/<fixture>.<tag>.canon.sch`` records that release's sheet. It
# is accepted only if, against the main golden, it differs in ``lib_symbols``
# and in the placed instances OF THE SYMBOLS WHOSE LIBRARY ENTRY CHANGED, and
# nowhere else: every other part, wire, label and glyph must be identical. So a
# variant absorbs a library redraw, never a change of ours. Record one with
# ``SCH_GD_RECORD_STOCK_VARIANT=<tag>``.

STOCK_VARIANT_DIR = GOLDEN_DIR / "stock_variants"


def differs_only_by_stock(golden: str, canon: str) -> bool:
    """``canon`` is ``golden`` but for redrawn stock symbols (see above)."""
    from silkrein.core import sexpr

    g, c = sexpr.loads(golden), sexpr.loads(canon)
    if len(g) != len(c):
        return False

    def libs(tree) -> dict:
        node = next((n for n in tree if isinstance(n, list)
                     and sexpr.tag_of(n) == "lib_symbols"), [])
        return {n[1]: n for n in node[1:] if isinstance(n, list) and len(n) > 1}

    lg, lc = libs(g), libs(c)
    changed = {k for k in lg.keys() | lc.keys() if lg.get(k) != lc.get(k)}
    for a, b in zip(g, c, strict=True):
        if a == b:
            continue
        tag = sexpr.tag_of(a) if isinstance(a, list) else None
        if tag != (sexpr.tag_of(b) if isinstance(b, list) else None):
            return False
        if tag == "lib_symbols":
            continue
        if tag == "symbol" and sexpr.value_of(a, "lib_id") in changed \
                and sexpr.value_of(a, "lib_id") == sexpr.value_of(b, "lib_id"):
            continue
        return False
    return True


def _stock_variant_match(fixture: str, canon: str, golden: str) -> str | None:
    """The name of the stock-library variant ``canon`` matches, if one does and it
    differs from ``golden`` only by redrawn stock symbols."""
    for vp in sorted(STOCK_VARIANT_DIR.glob(f"{fixture}.*.canon.sch")):
        if canon == vp.read_text() and differs_only_by_stock(golden, canon):
            return vp.name
    return None


def _record_stock_variant(fixture: str, canon: str, golden: str) -> GoldenResult | None:
    """Under ``SCH_GD_RECORD_STOCK_VARIANT=<tag>``, write ``canon`` as a variant,
    refused unless it differs from ``golden`` only by redrawn stock symbols."""
    tag = os.environ.get("SCH_GD_RECORD_STOCK_VARIANT")
    if not tag or canon == golden:
        return None
    if not differs_only_by_stock(golden, canon):
        return GoldenResult(fixture, False, "STOCK VARIANT REFUSED: the emit differs "
                            "beyond the redrawn stock symbols",
                            _diff(golden, canon, f"{fixture}.golden", f"{fixture}.emitted"))
    STOCK_VARIANT_DIR.mkdir(parents=True, exist_ok=True)
    (STOCK_VARIANT_DIR / f"{fixture}.{tag}.canon.sch").write_text(canon)
    return GoldenResult(fixture, True, f"WROTE stock variant {tag}")


# --- result types -----------------------------------------------------------

@dataclass
class GoldenResult:
    fixture: str
    ok: bool
    detail: str
    diff: str = ""


def _diff(a: str, b: str, fa: str, fb: str) -> str:
    return "".join(
        difflib.unified_diff(
            a.splitlines(keepends=True), b.splitlines(keepends=True),
            fromfile=fa, tofile=fb, n=2,
        )
    )


# --- the gates --------------------------------------------------------------

def check_emit_golden(fixture: str, combo: Optional[dict] = None) -> GoldenResult:
    """FAST emit-golden: canonicalize(fixed emit under recorded combo) ==
    committed canonical golden. The Phase-2 inner loop.

    If ``combo`` is None it is read from the recorded combo-golden (so the fast
    path never pays the sweep)."""
    GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
    if combo is None:
        cp = _combo_path(fixture)
        combo = json.loads(cp.read_text())["combo"] if cp.exists() else {}
    canon = canonicalize(emit_fixed(fixture, combo))
    gp = _canon_path(fixture)
    if updating() or not gp.exists():
        gp.write_text(canon)
        return GoldenResult(fixture, True, "WROTE golden")
    golden = gp.read_text()
    if canon == golden:
        return GoldenResult(fixture, True, "byte-identical (canonical)")
    recorded = _record_stock_variant(fixture, canon, golden)
    if recorded is not None:
        return recorded
    variant = _stock_variant_match(fixture, canon, golden)
    if variant is not None:
        return GoldenResult(fixture, True, f"byte-identical to stock variant {variant}")
    return GoldenResult(
        fixture, False, "EMIT-GOLDEN MISMATCH",
        _diff(golden, canon, f"{fixture}.golden", f"{fixture}.emitted"),
    )


def check_selection_golden(fixture: str) -> GoldenResult:
    """SLOW selection-golden: bare ``run_on_spec`` auto emit, canonicalized,
    == committed golden. Plus records/checks the chosen combo (diagnostic).
    Gates Phase 1/3 (re-baselined with reviewed diff there)."""
    GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
    combo = select_combo(fixture)              # slow sweep (cached after)
    canon = canonicalize(emit_auto(fixture))   # cache hit -> cheap
    cp, gp = _combo_path(fixture), _canon_path(fixture)
    if updating() or not gp.exists():
        cp.write_text(json.dumps({"combo": combo}, indent=2, sort_keys=True))
        gp.write_text(canon)
        return GoldenResult(fixture, True, f"WROTE selection-golden combo={combo}")
    golden = gp.read_text()
    rec_combo = json.loads(cp.read_text())["combo"] if cp.exists() else {}
    notes = []
    if rec_combo != combo:
        notes.append(f"COMBO CHANGED {rec_combo} -> {combo} (diagnostic)")
    if canon == golden:
        return GoldenResult(fixture, True, "auto byte-identical; " + ("; ".join(notes) or "combo stable"))
    recorded = _record_stock_variant(fixture, canon, golden)
    if recorded is not None:
        return recorded
    variant = _stock_variant_match(fixture, canon, golden)
    if variant is not None:
        return GoldenResult(fixture, True, f"auto byte-identical to stock variant {variant}; "
                            + ("; ".join(notes) or "combo stable"))
    return GoldenResult(
        fixture, False, "SELECTION-GOLDEN MISMATCH; " + ("; ".join(notes) or "combo stable"),
        _diff(golden, canon, f"{fixture}.golden", f"{fixture}.auto"),
    )


def check_combo_golden(fixture: str) -> GoldenResult:
    """Localized combo-golden (diagnostic): the chosen combo is stable. On
    behavior-CHANGING phases this is a diff-review aid, not a pass/fail gate."""
    combo = select_combo(fixture)
    cp = _combo_path(fixture)
    if updating() or not cp.exists():
        GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
        cp.write_text(json.dumps({"combo": combo}, indent=2, sort_keys=True))
        return GoldenResult(fixture, True, f"WROTE combo={combo}")
    rec = json.loads(cp.read_text())["combo"]
    ok = rec == combo
    return GoldenResult(fixture, ok, f"combo {'stable' if ok else 'CHANGED'} rec={rec} now={combo}")


def check_score_golden(fixture: str, combo: Optional[dict] = None) -> GoldenResult:
    """Localized score-vector golden (diagnostic): the canonical lex vector of
    the fixed emit is stable. Pinpoints scoring-stage divergence (Phase 4)."""
    if combo is None:
        cp = _combo_path(fixture)
        combo = json.loads(cp.read_text())["combo"] if cp.exists() else {}
    lex = lex_vector(fixture, combo)
    sp = _score_path(fixture)
    if updating() or not sp.exists():
        GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
        sp.write_text(json.dumps({"lex": lex}, indent=2))
        return GoldenResult(fixture, True, f"WROTE lex={lex}")
    rec = json.loads(sp.read_text())["lex"]
    ok = rec == lex
    return GoldenResult(fixture, ok, f"lex {'stable' if ok else 'CHANGED'} rec={rec} now={lex}")


# --- hierarchical goldens (SR-2436) -------------------------------------------
#
# Every golden above is ONE sheet: ``_run_once`` on a flat spec. The multi-sheet
# path (``sch.hierarchy.build_multi_sheet_project`` — a root sheet of sheet boxes
# plus one sch_gd run per sub-sheet, with the real-estate planner deciding the
# pages) was gated on netlist parity alone, and SR-2389 measured the cost: a
# sub-sheet regressed for a month (``flash_debug_p1``, a wire through the
# QSPI label stack) and no golden, gate or PR guard carried a sub-sheet to see
# it. These goldens record the SHIPPED hierarchical build — ``build_project``
# with its defaults and ``engine="sch_gd"`` — one canon per emitted page plus the
# root, so a planner, partition or hierarchy change is a reviewed diff.
#
# Files, under ``GOLDEN_DIR / "hier"``:
#   <fixture>__<sheet>.canon.sch   one per emitted sub-sheet (planner pages
#                                  included: ``flash_debug_p1`` …)
#   <fixture>__root.canon.sch      the root sheet (sheet boxes + pins)
#
# The ``<fixture>__<sheet>`` stem is the pairing key of the per-PR judge guard
# (``experiments/authoring_ab_1792/harness/render_sheets.py`` renders one PNG
# per sub-sheet under that stem, ``compose_pairs.py`` pairs by stem; the root is
# never paired — sheet boxes, no circuit). A sub-directory rather than the flat
# golden dir on purpose: a dozen invariant gates consume ``GOLDEN_DIR`` wholesale
# via ``glob("*.canon.sch")`` and were calibrated on single-sheet corpus emits;
# a root sheet with no symbols and sub-sheets with defects owned by their own
# issues (SR-2434, SR-2435, SR-2407) are not silently entered into those gates here.
# No ``.combo.json``: the lever pick is per sub-sheet and made inside the build
# (``lever_selection`` on each sub-sheet), not an input the fast tier replays.

HIER_CORPUS = PKG_ROOT / "tests" / "datasets" / "cross_sheet"
HIER_GOLDEN_DIR = GOLDEN_DIR / "hier"
HIER_ROOT = "root"          # the root sheet's slot in the per-sheet dict / file stem
_HIER_SEP = "__"


def list_hier_fixtures() -> list[str]:
    """The hierarchical fixtures: every ``tests/datasets/cross_sheet/<fx>.spec.json``."""
    return sorted(p.name[: -len(".spec.json")] for p in HIER_CORPUS.glob("*.spec.json"))


def load_hier_spec(fixture: str) -> dict:
    return json.loads((HIER_CORPUS / f"{fixture}.spec.json").read_text())


def hier_golden_name(fixture: str, sheet: str) -> str:
    """``<fixture>__<sheet>.canon.sch`` — the stem is what the judge harness pairs on."""
    return f"{fixture}{_HIER_SEP}{sheet}.canon.sch"


def split_hier_golden_name(name: str) -> tuple[str, str] | None:
    """``(fixture, sheet)`` of a hierarchical golden file name, else ``None``."""
    for suffix in (".canon.sch", ".kicad_sch"):
        if name.endswith(suffix):
            stem = name[: -len(suffix)]
            break
    else:
        return None
    if _HIER_SEP not in stem:
        return None
    fixture, sheet = stem.split(_HIER_SEP, 1)
    return (fixture, sheet) if fixture and sheet else None


def hier_golden_paths(fixture: str) -> dict[str, Path]:
    """``{sheet: path}`` of the COMMITTED goldens of ``fixture`` (``HIER_ROOT`` for the root)."""
    out: dict[str, Path] = {}
    for p in sorted(HIER_GOLDEN_DIR.glob(f"{fixture}{_HIER_SEP}*.canon.sch")):
        parsed = split_hier_golden_name(p.name)
        if parsed and parsed[0] == fixture:
            out[parsed[1]] = p
    return out


# ``emit_hier`` and ``check_hier_golden`` build a whole project (``build_project``),
# so they live in ``kicad_mcp.authoring.hier_golden`` since SR-3090: the schematic
# engine may not import authoring. The names and paths they use stay here.

if __name__ == "__main__":
    import sys
    fixtures = sys.argv[1:] or list_fixtures()
    for fx in fixtures:
        r = check_emit_golden(fx)
        print(f"[{'OK ' if r.ok else 'FAIL'}] {fx}: {r.detail}")
        if r.diff:
            print(r.diff[:2000])
