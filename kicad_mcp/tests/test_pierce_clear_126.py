"""SR-126 item 2 — the pierce-CLEAR actor, decoupled from the SR-192 S0 justify lever.

``serialize._relocate_pierced_glyphs`` (SR-247) re-stubs a power glyph — or hands
off its coincident PWR_FLAG — when the FINAL post-translate frame drops it onto a
through-wire (``wire_through_own_power_body``). It is the "serialized-gated wire
reroute" SR-126 item 2 asks for, and it already carries the strict bar: HARD-clear,
no own-pierce, no foreign-pin rake, glyph left put when nothing is clear.

Until this change its ONLY switch was ``geometry.own_stub_pierce_guard``, which
``glue`` welds to ``label_outward_justify`` — so reaching the pierce-clear pass
meant also taking an unrelated layout flip. ``pierce_clear`` splits them.

Measured on 2026-07-25 (controlled interleaved same-process A/B, diagnose lex):

    i2c_bidir_ports        (1, 2, 0, 7) -> (1, 1, 0, 7)   pierce 1 -> 0
    indicator_not_anchored (0, 1, 0, 5) -> (0, 0, 0, 5)   pierce 1 -> 0
    crystal_load_caps      byte-identical (no clear candidate -> declines)
    dual_ic_star_ground    byte-identical (no clear candidate -> declines)

A decline is the safety contract in action: the actor never ships a move it
cannot prove is a strict improvement.

SR-126 residual (2026-08-14) — WHY those last two declined, and what fixed one
--------------------------------------------------------------------------
The issue recorded the two as "no glyph re-pose can clear them; the piercing
wire's APPROACH must move". Re-measured on main, that is half right and the
stated reason was incomplete:

  * ``crystal_load_caps`` NO LONGER REPRODUCES. Its recorded combo is now
    ``{power_avoid_wires}``, which routes the wire off the glyph UPSTREAM — ship
    frame ``(0, 0, 0, 1)``, zero ``wire_through_own_power_body``. Same way SR-742
    took ``i2c_bidir_ports`` off the list. It stays in the decline row below as a
    no-op control, not as a residual.
  * ``dual_ic_star_ground`` DID reproduce, and the blocker was not "the glyph has
    nowhere to go" — it was that the pierced obstacle is a **DE-STACKED
    PWR_FLAG** (``flag_at`` set, riding its own ``flag_stub``). Those are outside
    ``carries_flag``, so ``_pierced_at`` never tests their box: the per-symbol
    trigger reports False for EVERY symbol while ``_score`` still counts the
    pierce, and the actor returns 0 having examined nothing. The pierced obstacle
    was never a candidate for any move at all.

``serialize._slide_pierced_wire_corner`` is the wire-approach move the issue
asks for: on a still-pierced frame it slides the private corner of a Z-bend
whose middle leg pierces a power obstacle, moving the wire off the body while
both bonded ends stay put (connectivity-identical by construction).

    dual_ic_star_ground    (0, 1, 0, 0) -> (0, 0, 0, 0)   pierce 1 -> 0

The GND riser between Cu1.2 and U1's GND pin sits at x=120.65 and the GND flag
box spans x∈[120.41, 123.44]: it clips the corner by 0.24 mm for 0.50 mm of run.
The slide moves it one grid step left, to x=119.38. Nothing else on the sheet
moves, and the sheet is left with ZERO diagnose violations at any tier.
"""
from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd.serialize import serialize
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose

KIND = "wire_through_own_power_body"


def _combo(fixture: str) -> dict:
    try:
        return json.loads(golden._combo_path(fixture).read_text()).get("combo", {})
    except Exception:
        return {}


def _emit(fixture: str, *, pierce_clear: bool, combo: dict | None = None, **rungs) -> str:
    """Emit at the RECORDED production combo, with the actor explicitly on/off.

    Mirrors ``golden.emit_fixed`` (same ``SERIALIZE_KW``) so arm B is exactly the
    shipped artifact — the only delta between arms is the flag under test.

    ``combo`` overrides the recorded one. Needed because a row that reads
    ``_combo(fixture)`` is hostage to an unrelated combo-golden regen: SR-742
    re-recorded ``i2c_bidir_ports`` (its old golden shipped a LETHAL) and the new
    pick's ``power_avoid_wires`` prevents the pierce UPSTREAM, so the clear-path
    row silently lost the defect it exists to exercise. Pinning the combo keeps
    the actor's contract measured on the frame it was measured on.

    ``SERIALIZE_KW`` itself now carries ``pierce_clear=True`` (the enrollment), so
    the key is stripped and re-set per arm; splatting both would be a duplicate
    keyword.

    ⚠ ``serialize`` ORs the flag onto ``geometry`` and never clears it, so a
    caller can only ever ADD the pass, never disable one the pipeline set. That
    used to compound with a SHARED ``cached_run_once`` result: one ON emit
    permanently marked that fixture's cached geometry and every later OFF arm
    silently ran the actor anyway — an order-dependent false pass that made this
    module's own OFF arm read 0 pierces once ``SERIALIZE_KW`` turned the flag on.
    SR-896 removed the sharing half (each ``cached_run_once`` is now a private deep
    copy), but the sticky-OR half is unchanged, so the explicit per-arm set stays:
    it is what makes each arm mean what it says rather than inheriting whatever
    the pipeline happened to leave on.
    """
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    res = cached_run_once(golden.load_spec(fixture),
                          _combo(fixture) if combo is None else combo)
    res.geometry.pierce_clear = pierce_clear
    kw = {k: v for k, v in golden.SERIALIZE_KW.items() if k != "pierce_clear"}
    return serialize(res.geometry, res.parts, res.catalog,
                     pierce_clear=pierce_clear, **kw, **rungs)


def _sheet(fixture: str, text: str) -> Path:
    """Write ``text`` to a throwaway ``<fixture>.kicad_sch`` and return its path."""
    d = Path(tempfile.mkdtemp(prefix="pc126-"))
    p = d / f"{fixture}.kicad_sch"
    p.write_text(text)
    return p


def _score_along(fixture: str, text: str) -> tuple[tuple, int, int]:
    """``_score`` (eyeball lens) plus the ``wire_along_own_pin`` count (SR-2755)."""
    p = _sheet(fixture, text)
    diag = diagnose(p, parse_spec(golden.load_spec(fixture), strict=False))
    kinds = [v["kind"] for v in diag["violations"]]
    return tuple(diag["lex"]), kinds.count(KIND), kinds.count("wire_along_own_pin")


#: SR-2755 — remove when SR-2761 lands. diff_pair_mirror's U1 (Conn_01x04) pin 1
#: is drawn with a wire from the pin tip back 2.54 mm along the pin, where the
#: VCC riser drops into it — the net meets the pin mid-line, not at the tip (rendered
#: 2026-11-16). The ink-lens reporter ``wire_along_own_pin`` names it in BOTH
#: arms: the pierce actor never touches that wire, and both arms are
#: byte-identical to the PR's base (no emission or selection change — the row
#: reads the recorded combo, which SR-2755 did not re-record). Owned by the
#: emitter fix SR-2761; at most this many are taken off the HARD count.
_WIRE_ALONG_OWN_PIN_2761 = {"diff_pair_mirror": 1}


def _score(fixture: str, text: str, *, ink: bool = True) -> tuple[tuple, int]:
    """``(diagnose lex, wire_through_own_power_body count)``.

    ``ink=True`` (default) is the eyeball lens, which since SR-1954 prices a pierce
    against the glyph's DRAWN ink. ``ink=False`` is the emit pipeline's frame
    (``diagnose(..., ink_overlaps=False)``) — the KEEP-OUT box that the pierce-clear
    actors themselves read (``count_glyph_pierces``, ink OFF; SR-2454 kept them there so
    emission stayed byte-identical). See SR-2484 for why the restub rows use it."""
    p = _sheet(fixture, text)
    diag = diagnose(p, parse_spec(golden.load_spec(fixture), strict=False),
                    ink_overlaps=ink)
    pierce = sum(1 for v in diag["violations"] if v["kind"] == KIND)
    return tuple(diag["lex"]), pierce


def _struck(fixture: str, text: str) -> int:
    """SR-2177: ``label_struck_by_own_wire`` count on the sheet (eyeball lens)."""
    diag = diagnose(_sheet(fixture, text), parse_spec(golden.load_spec(fixture), strict=False))
    return sum(1 for v in diag["violations"] if v["kind"] == "label_struck_by_own_wire")


def test_enrolled_at_the_ship_frame():
    """The actor is ON in the shipped emit (``golden.SERIALIZE_KW``, which
    ``build_sch`` mirrors) — so the golden IS the artifact the user receives.

    This assertion is the inverse of the one it replaced. Until the 2026-08-01
    enrollment the flag was opt-in and this test pinned ``emit_fixed`` to the OFF
    arm; a golden recorded that way is a sheet nobody ships (the same trap
    ``combo_golden_is_post_rescue`` records for the rescue combo).
    """
    fx = "indicator_not_anchored"
    assert golden.SERIALIZE_KW.get("pierce_clear") is True
    assert golden.emit_fixed(fx, _combo(fx)) == _emit(
        fx, pierce_clear=True, turn_stacked_flags=True)     # #915 moves this sheet's flag


def test_internal_scoring_frame_keeps_the_flag_off():
    """The enrollment is FINAL-EMIT-ONLY: ``Geometry.pierce_clear`` still defaults
    False, so ``_serialized_lex`` — which the selector runs per candidate — keeps
    the cheap legacy frame of the SR-628 split and no combo/registry lock moves.

    If someone flips the dataclass default to widen the enrollment, they have to
    measure selection drift first; this test is the tripwire that says so.
    """
    from kicad_mcp.authoring.sch_gd.ir import Geometry
    assert Geometry().pierce_clear is False


@pytest.mark.parametrize("fixture,combo,hard_before,hard_after", [
    # ⚠ The combo is PINNED, not read from the golden (SR-742). i2c_bidir_ports'
    # combo golden used to be {port_labels, pullup_column} — the frame the actor
    # was measured on 2026-07-25 — but that sheet ships a LETHAL power_glyph_on_body
    # and SR-742 re-recorded the golden to production's {pin_anchor, port_labels,
    # power_avoid_wires}. There, power_avoid_wires prevents the
    # wire_through_own_power_body UPSTREAM, so the serialize-time actor has nothing
    # to clear and declines byte-identically (measured: both arms (0,0,2,11),
    # pierce 0 — see the decline test below, which now also carries the fixture at
    # its production combo). Reading _combo(fixture) here would have let an
    # unrelated golden regen silently empty this row of the defect it exists to
    # exercise, while still reporting green.
    #
    # HARD counts RE-RECORDED 2026-08-15 (SR-656), 2→1 and 1→0. NOT a change to
    # this actor: both arms of the pinned frame lost the SAME extra HARD, the
    # '+3V3'-over-R2's-Reference ``label_over_annotation`` that
    # ``serialize._repair_ship_annotation_overlaps`` now repairs. What this row
    # exists to measure is unmoved — the OFF arm still carries the residual
    # pierce (n_a == 1) and the actor still clears it (n_b == 0). Measured on
    # the merged tree: (1,1,0,7) -> (1,0,0,7), so the single remaining HARD in
    # the OFF arm IS the pierce, and the actor's win is now the whole of it.
    # The standing LETHAL is the power_glyph_on_body the note above records as
    # the reason this combo is no longer production's.
    #
    # SR-2484 (2026-11-07): the i2c_bidir_ports row ("i2c_bidir_ports",
    # {"port_labels": True, "pullup_column": True}, 1, 0) is RETIRED. Its residual
    # pierce was a wire at x=127.00 running 1.27 mm beside a PWR_FLAG stem, 0.52 mm
    # clear of the drawn diamond — inside the 3.0 mm keep-out box but touching no
    # ink. SR-1954 (PR SR-2454) made the eyeball lens price the drawn ink, so that
    # sheet now reads pierce 0 in BOTH arms and the row stopped measuring anything.
    # The actor still clears that box intrusion at emit time (its own frame is the
    # keep-out); the row that proves it on a REAL pierce is usb_front_end_micro below.
    #
    # usb_front_end_micro — at its own recorded combo, a REAL pierce (the eyeball
    # lens, which prices drawn ink since SR-1954, counts it): (0,1,1,3) ->
    # (0,0,1,3), pierce 1 -> 0, identical in the keep-out frame. Found by the SR-2484
    # scan of all 101 routine fixtures; the actor moves 8 of them, and all 8 except
    # dual_ic_star_ground (below) carry an ink-real pierce.
    ("usb_front_end_micro", None, 1, 0),
    # diff_pair_mirror is the row that keeps this gate honest WITHOUT a pinned
    # combo: at its own recorded {coupled_mirror} — the sheet production ships
    # today — the OFF arm still carries a residual pierce and the actor clears it
    # (measured 2026-08-05, SR-742 corpus scan: (0,1,2,4) -> (0,0,2,6), pierce
    # 1 -> 0). Found by scanning all 100 routine fixtures for the property rather
    # than assuming the SR-126 residual set of 2026-07-25 was still current; it was
    # not — two of its four members have since lost their pierce upstream.
    ("diff_pair_mirror", None, 1, 0),
    # indicator_not_anchored moved to the decline test below (SR-823): the
    # polarity-fixed spec (D1 forward-biased, the hand sheet's rot-90 pose)
    # no longer emits the residual pierce this row anchored on — the actor
    # has nothing to clear there, and declines byte-identically.
])
def test_pierce_cleared_with_no_gated_regression(fixture, combo, hard_before, hard_after):
    """The actor clears the residual pierce and costs nothing anywhere else.

    Asserted on the FULL diagnose lex (the eyeball-truth superset), not just the
    pierce count — a win that traded the HARD for a new lethal/soft would fail here.
    """
    lex_a, n_a, al_a = _score_along(fixture, _emit(fixture, pierce_clear=False, combo=combo))
    lex_b, n_b, al_b = _score_along(fixture, _emit(fixture, pierce_clear=True, combo=combo))

    assert n_a == 1, f"{fixture} lost its residual pierce upstream (was 1, now {n_a})"
    assert n_b == 0, f"{fixture} pierce not cleared: {n_a} -> {n_b}"
    allow = _WIRE_ALONG_OWN_PIN_2761.get(fixture, 0)
    assert al_b == al_a <= allow, (
        f"{fixture}: wire_along_own_pin {al_a} -> {al_b}, SR-2761 exempts {allow}")
    assert lex_a[1] - al_a == hard_before and lex_b[1] - al_b == hard_after
    # every tier at or below baseline — no trade
    assert lex_b <= lex_a, f"{fixture} regressed: {lex_a} -> {lex_b}"


@pytest.mark.parametrize("fixture", ["crystal_load_caps",
                                     "indicator_not_anchored", "i2c_bidir_ports"])
def test_declines_byte_identically_when_no_clear_candidate(fixture):
    """A fixture with nothing to clear is mutated not at all — byte-identical
    output, never a regression. This is the "leaves a glyph put when no clear
    candidate exists" contract, pinned.

    All three are here because their pierce is gone UPSTREAM at their production
    combo, not because a move was rejected: ``power_avoid_wires`` (crystal_load_caps
    since its own regen, i2c_bidir_ports since SR-742) routes the wire off the glyph
    before serialize sees it, and SR-823's polarity fix did the same for
    indicator_not_anchored. The clear-path rows above still prove the actor moves
    on the frames that DO carry a pierce. The two sets together say the actor is
    neither dead nor over-eager.

    ``dual_ic_star_ground`` left this list on 2026-08-14: it now clears via the
    wire-approach re-stub (see the module docstring and the tests below)."""
    assert _emit(fixture, pierce_clear=True) == _emit(fixture, pierce_clear=False)


@pytest.mark.parametrize("fixture", ["opamp_inverter", "crystal_rotated"])
def test_pierce_free_fixture_is_byte_identical(fixture):
    """A frame carrying no ``wire_through_own_power_body`` hits the actor's
    early-return and is mutated not at all — the property that bounds the blast
    radius of ever defaulting this ON to exactly the pierce-carrying fixtures."""
    base = _emit(fixture, pierce_clear=False)
    _lex, n = _score(fixture, base)
    assert n == 0, f"{fixture} unexpectedly carries a pierce ({n}) — pick another"
    assert _emit(fixture, pierce_clear=True) == base


def _emitted_wire_segments(text: str) -> list[tuple]:
    """Every ``(wire (pts (xy ..) (xy ..)))`` in an emitted sheet, rounded."""
    pat = (r"\(wire\s*\n?\s*\(pts\s*\(xy ([-\d.]+) ([-\d.]+)\)\s*"
           r"\(xy ([-\d.]+) ([-\d.]+)\)")
    return [tuple(round(float(g), 2) for g in m.groups())
            for m in re.finditer(pat, text)]


def _wire_partition(text: str) -> frozenset:
    """Connectivity of the emitted wire graph, restricted to the vertices that a
    corner slide CANNOT move — i.e. every coordinate the two arms share.

    A Z-bend slide moves exactly the two interior corners; every bonded end (pin
    tip, power anchor, label anchor) stays put. So comparing the connected
    components *restricted to the common vertex set* is a coordinate-stable
    netlist-equivalence proxy: if the slide had disconnected or merged anything,
    the restricted partition would move. (``test_wire_restub_preserves_netlist``
    is the authoritative kicad-cli oracle; this one is the cheap structural pin
    that says exactly WHICH invariant holds.)"""
    segs = _emitted_wire_segments(text)
    parent: dict = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for x0, y0, x1, y1 in segs:
        union((x0, y0), (x1, y1))
    groups: dict = {}
    for v in list(parent):
        groups.setdefault(find(v), set()).add(v)
    return frozenset(frozenset(g) for g in groups.values())


def _restricted_partition(text_a: str, text_b: str):
    """Both partitions restricted to the vertices present in BOTH arms."""
    pa, pb = _wire_partition(text_a), _wire_partition(text_b)
    common = {v for g in pa for v in g} & {v for g in pb for v in g}

    def rest(part):
        return frozenset(frozenset(g & common) for g in part if g & common)

    return rest(pa), rest(pb)


DUAL = "dual_ic_star_ground"


def test_wire_restub_clears_the_destacked_flag_pierce():
    """SR-126's last residual clears — and it clears by moving the WIRE.

    The pierced obstacle is a DE-STACKED ``power:PWR_FLAG``, which no glyph move
    can reach (it is outside ``carries_flag``, so ``_pierced_at`` never tests its
    box and the actor's per-symbol trigger fires for nothing). The Z-bend slide
    moves the piercing riser off it instead.

    SR-2484 — WHICH FRAME this is measured in. The riser (x=120.65) enters the
    flag's KEEP-OUT box (x in [120.41, 123.44]) but stays 0.52 mm clear of the
    diamond KiCad draws: a box intrusion, not a drawn-ink pierce. Since SR-1954
    (PR SR-2454) the eyeball lens prices drawn ink, so it no longer counts this one;
    the pierce-clear actors, ``count_glyph_pierces`` and the emit pipeline still
    read the keep-out (SR-2454 kept them there so emission stayed byte-identical).
    The pass is therefore asserted in ITS OWN frame — ``diagnose(...,
    ink_overlaps=False)`` — where the sheet goes (0,1,0,0) -> (0,0,0,0). The SR-2484
    scan of all 101 routine fixtures found no other sheet where the slide fires,
    so there is no ink-real carrier to re-point at. The eyeball lens is pinned
    too: the slide must be neutral there (no trade), and if that lens ever starts
    counting this riser again the assertion below says so.
    """
    off = _emit(DUAL, pierce_clear=False)
    on = _emit(DUAL, pierce_clear=True)
    lex_a, n_a = _score(DUAL, off, ink=False)
    lex_b, n_b = _score(DUAL, on, ink=False)

    assert n_a == 1, f"{DUAL} lost its residual pierce upstream (was 1, now {n_a})"
    assert n_b == 0, f"{DUAL} pierce not cleared: {n_a} -> {n_b}"
    # The whole sheet in the actor's frame: a FULL clean.
    assert lex_a == (0, 1, 0, 0), f"baseline moved: {lex_a}"
    assert lex_b == (0, 0, 0, 0), f"not a full clean: {lex_b}"

    # The eyeball lens: the riser is clear of drawn ink in both arms, and the
    # restub costs nothing there. The two HARDs are the SR-2177 SIG labels drawn
    # along the U1 / U2 pin lines (``label_struck_by_own_wire``, SR-2209 clears
    # them) — in both arms, untouched by the restub.
    eye_a, eye_na = _score(DUAL, off)
    eye_b, eye_nb = _score(DUAL, on)
    assert (eye_na, eye_nb) == (0, 0), (
        f"the eyeball lens counts the riser again ({eye_na}, {eye_nb}) — re-read "
        "SR-2484: this row may be measurable in the default lens once more")
    struck = _struck(DUAL, off), _struck(DUAL, on)
    assert struck == (2, 2), f"struck labels moved: {struck}"
    assert eye_a == eye_b == (0, 2, 0, 0), f"eyeball lex moved: {eye_a} -> {eye_b}"

    # The obstacle really is a PWR_FLAG, not the GND glyph — the property that
    # makes this unreachable from the glyph loop. If a future change makes the
    # GND glyph the pierced obstacle, this fixture stops exercising the residual.
    diag_items = [v["items"] for v in
                  diagnose(_sheet(DUAL, off), parse_spec(golden.load_spec(DUAL),
                                                         strict=False),
                           ink_overlaps=False)["violations"]
                  if v["kind"] == KIND]
    assert diag_items, "no pierce violation to attribute"
    uuid = diag_items[0][0]
    idx = off.index(uuid)
    assert 'power:PWR_FLAG' in off[max(0, idx - 500):idx], (
        "the pierced obstacle is no longer the de-stacked PWR_FLAG — this fixture "
        "no longer covers the SR-126 residual class")


def test_wire_restub_moves_only_the_private_corner():
    """The slide is a Z-BEND CORNER move: exactly the two interior corners shift,
    both bonded ends hold, and the segment count is unchanged. This is the
    structural reason connectivity cannot change."""
    off = _emit(DUAL, pierce_clear=False)
    on = _emit(DUAL, pierce_clear=True)
    sa, sb = _emitted_wire_segments(off), _emitted_wire_segments(on)
    assert len(sa) == len(sb), "the slide added or dropped a wire segment"

    moved = [(a, b) for a, b in zip(sa, sb, strict=True) if a != b]
    assert moved, "nothing moved — the re-stub did not fire"
    # Exactly the three legs of one Z-bend.
    assert len(moved) == 3, f"expected one Z-bend (3 legs) to move, got {len(moved)}"

    # The riser slid one grid step left, 120.65 -> 119.38, holding both ends.
    before = {a for a, _b in moved}
    after = {b for _a, b in moved}
    assert (116.84, 111.76, 120.65, 111.76) in before
    assert (116.84, 111.76, 119.38, 111.76) in after
    assert (120.65, 111.76, 120.65, 106.68) in before
    assert (119.38, 111.76, 119.38, 106.68) in after
    assert (120.65, 106.68, 124.46, 106.68) in before
    assert (119.38, 106.68, 124.46, 106.68) in after

    # The bonded ends — Cu1's GND pin and U1's GND pin — are untouched.
    ends_a = {(s[0], s[1]) for s in sa} | {(s[2], s[3]) for s in sa}
    ends_b = {(s[0], s[1]) for s in sb} | {(s[2], s[3]) for s in sb}
    for pin in ((116.84, 111.76), (124.46, 106.68)):
        assert pin in ends_a and pin in ends_b, f"bonded end {pin} moved"


def test_wire_restub_preserves_connectivity_structurally():
    """Cheap structural floor: the wire graph's connected components, restricted
    to the vertices both arms share, are IDENTICAL. Nothing was split or merged."""
    off = _emit(DUAL, pierce_clear=False)
    on = _emit(DUAL, pierce_clear=True)
    ra, rb = _restricted_partition(off, on)
    assert ra == rb, "the re-stub changed the wire graph's connectivity"


def test_wire_restub_is_load_bearing():
    """SABOTAGE CONTROL. With ``_slide_pierced_wire_corner`` stubbed out, the
    fixture must fall back to declining byte-identically and KEEP its pierce.

    Without this, every assertion above would still pass if the clear were coming
    from somewhere else entirely (a glyph move, an upstream combo change), and the
    new pass could rot into dead code while the suite stayed green.
    """
    # the OWNING module: SR-1825 split serialize.py, and _relocate_pierced_glyphs calls this
    # through serialize_glyphs' globals — assigning on the façade would not reach it
    from kicad_mcp.authoring.sch_gd import serialize_glyphs as SZ

    real = SZ._slide_pierced_wire_corner
    try:
        SZ._slide_pierced_wire_corner = lambda *a, **k: 0
        off = _emit(DUAL, pierce_clear=False)
        on = _emit(DUAL, pierce_clear=True)
    finally:
        SZ._slide_pierced_wire_corner = real

    assert on == off, ("with the slide disabled the actor should have nothing to "
                       "move — the clear is coming from somewhere else")
    # Keep-out frame — the actor's own (SR-2484; see the test above for why).
    _lex, n = _score(DUAL, on, ink=False)
    assert n == 1, ("with the slide disabled the pierce should SURVIVE; it did "
                    f"not ({n}) — this test is not measuring the new pass")

    # ...and it is genuinely restored afterwards (guards a leaked monkeypatch).
    _lex2, n2 = _score(DUAL, _emit(DUAL, pierce_clear=True), ink=False)
    assert n2 == 0


@pytest.mark.slow
def test_wire_restub_preserves_netlist():
    """AUTHORITATIVE connectivity oracle: kicad-cli's netlist for the re-stubbed
    sheet equals the SPEC's net partition, and equals the un-re-stubbed sheet's.

    The structural test above proves the graph didn't change shape; this proves
    KiCad agrees, which is the floor a wire mover has to clear
    (``erc_is_the_completeness_gate``)."""
    from kicad_mcp.authoring.project_writer import build_pro
    from kicad_mcp.authoring.sch_gd.verification import netlist as N

    spec = golden.load_spec(DUAL)
    snl = N.spec_netlist(spec)
    got = {}
    for arm in (False, True):
        text = _emit(DUAL, pierce_clear=arm)
        d = Path(tempfile.mkdtemp(prefix=f"pc126-nl-{int(arm)}-"))
        p = d / f"{DUAL}.kicad_sch"
        p.write_text(text)
        build_pro(d / f"{DUAL}.kicad_pro",
                  sheet_uuid=N._sheet_uuid_from_sch(text)
                  or "00000000-0000-0000-0000-000000000000",
                  project_name=DUAL)
        net_text, _log, _rc = N._run_cli_netlist(p)
        nl = N.parse_kicad_netlist(net_text)
        ok, diff = N.compare(nl, snl)
        assert ok, f"pierce_clear={arm}: emitted netlist != spec partition: {diff}"
        got[arm] = nl
    assert got[False] == got[True], "the re-stub changed the emitted netlist"


def test_frozen_box_gate_clears_diff_pair_mirror_without_hard_trade():
    """SR-126 item 3 — the relocate gate is subsystem-box-faithful.

    The gate's pool used to RECOMPUTE subsystem boxes from the (trial-)mutated
    geometry while serialize had already emitted the box/title lines: a trial
    glyph that grew the modelled box saw the title reflow out of its way in the
    model only, so diff_pair_mirror's rot-180 GND re-face read clear yet landed
    on the emitted 'receiver' title — trading the pierce HARD for a
    ``label_over_annotation`` HARD the gate never saw ((0,1,1,5) → (0,1,1,7),
    the SR-126 2026-07-26 repro). With the gate scoring the FROZEN boxes
    (``subsys_boxes_override``), the title-blind candidate is rejected and a
    genuinely clean relocation wins: (0,1,1,5) → (0,0,1,7) — pierce cleared, NO
    traded HARD; the +2 cosmetics are the relocation's stub cost, which the
    actor's contract permits.
    """
    fx = "diff_pair_mirror"
    lex_a, n_a = _score(fx, _emit(fx, pierce_clear=False))
    lex_b, n_b = _score(fx, _emit(fx, pierce_clear=True))
    assert n_a == 1, f"{fx} lost its residual pierce upstream (was 1, now {n_a})"
    assert n_b == 0, f"{fx} pierce not cleared: {n_a} -> {n_b}"
    # No HARD-for-HARD trade: lethal held, HARD strictly down, SOFT held.
    assert lex_b[0] <= lex_a[0]
    assert lex_b[1] < lex_a[1], f"{fx} HARD did not drop: {lex_a} -> {lex_b}"
    assert lex_b[2] <= lex_a[2]
