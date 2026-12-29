"""MCP tools — fab.

Split out of ``server.py`` in SR-604; the bodies moved verbatim. Importing this
module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from silkrein.core.analysis.pdn_parse import NetsNotReadable
from silkrein.core.kicad_files import nothing_placed
from silkrein.server import design_record_writers as records
from silkrein.server.mcp_app import (
    _dft_coverage,
    _insert_test_points,
    _list_fab_profiles,
    _list_test_profiles,
    _parse_board_spec,
    _plan_test_points,
    _validate_against_fab,
    _validate_pcb_against_fab,
    gerber_inspect,
    manufacturing,
    mcp,
    queries,
)
from silkrein.server.result_detail import summarize_stackup


def _nets_not_readable(exc: Exception, pcb: str) -> dict:
    """The structured refusal for a board whose nets could not be read (SR-1931).

    The readers raise :class:`pdn_parse.NetsNotReadable` rather than answer
    "nothing" for a board that has pads and no named net; at the tool boundary
    that has to come back as a result the caller can read, not as an exception.
    """
    return {"ok": False, "error": "board_nets_not_readable", "pcb": str(pcb),
            "reason": str(exc)}


#: what a board has that ``nothing_placed`` finds bare
_BARE = "no footprint, track, via or zone"


def _nothing_checked(got: dict, pcb: str, what: str) -> dict:
    """``got``, a clean result over zero judged items, as the refusal it is (#844)."""
    return {**got, "ok": False, "checked": False, "error": "nothing_checked",
            "reason": f"{Path(pcb).name} has {what}: nothing was checked"}


def _validate_board_file(pcb: str | None, fab_profile: str | None, reviews: dict) -> dict:
    """``validate_against_fab`` with no spec (SR-2553): the board file alone, with the
    opt-in ``reviews`` (its flags and ``test_method``), which read only that file (#850)."""
    if not pcb or not fab_profile:
        return {"ok": False, "error": "missing_argument",
                "reason": ("validate_against_fab needs either spec, or "
                           "routed_pcb + fab_profile to validate a board "
                           "file on its own")}
    if not Path(pcb).is_file():
        return {"ok": False, "error": "pcb_not_found", "pcb": str(pcb)}
    try:
        res = _validate_pcb_against_fab(Path(pcb), fab_profile, **reviews)
    except ValueError as exc:      # unknown fab_profile
        return {"ok": False, "error": "bad_fab_profile", "reason": str(exc)}
    res = {**res, "profile_source": "argument"}
    if res["ok"] and nothing_placed(pcb):
        return _nothing_checked(res, pcb, _BARE)
    return res


def _spec_board_profile(board_raw: dict, fab_profile: str | None
                        ) -> tuple[dict, str, dict | None]:
    """The ``board`` block to grade, where its profile came from, and a
    conflict warning (#254).

    A ``fab_profile`` argument wins over the spec's ``board.fab_profile``: the
    caller asked about that fab. When the two differ the result says so with a
    ``fab_profile_conflict`` warning rather than grading the spec's fab under
    the caller's name.
    """
    spec_profile = board_raw.get("fab_profile")
    if fab_profile is None:
        return board_raw, ("spec" if spec_profile else "default"), None
    conflict = None
    if spec_profile and not _same_profile(spec_profile, fab_profile, board_raw):
        conflict = {
            "rule": "fab_profile_conflict", "severity": "warning",
            "spec": spec_profile, "argument": fab_profile,
            "message": (f"graded against fab_profile={fab_profile!r} (the "
                        f"argument), not the spec's board.fab_profile="
                        f"{spec_profile!r}"),
        }
    return {**board_raw, "fab_profile": fab_profile}, "argument", conflict


def _same_profile(a: str, b: str, board_raw: dict) -> bool:
    """Do two ``fab_profile`` names name one profile for this board? A fab's
    name and its key for the board's layers do; a name that does not resolve
    is compared as written (the parse then says why)."""
    from silkrein.core.authoring.fab_profile_name import resolved_key
    try:
        layers = int(board_raw.get("layers") or 2)
        return resolved_key(a, layers=layers) == resolved_key(b, layers=layers)
    except (TypeError, ValueError):
        return a == b


def _bad_test_method(test_method: str | None) -> dict | None:
    """The refusal of an unknown ``test_method``, the same on every path (#850)."""
    from silkrein.core.authoring.board_spec_profiles import get_test_profile
    try:
        get_test_profile(test_method)
    except ValueError as exc:
        return {"ok": False, "error": "bad_test_method", "reason": str(exc)}
    return None


def _no_board_block(routed_pcb: str | None, fab_profile: str | None, reviews: dict) -> dict:
    """A spec with no ``board`` block (#254): grade the board file alone when
    one was given, else say nothing was checked — never a bare pass."""
    if routed_pcb:
        res = _validate_board_file(routed_pcb, fab_profile, reviews)
        return {**res, "note": "spec has no 'board' config; validated "
                               "routed_pcb on its own"}
    return {"ok": False, "checked": False, "error": "nothing_checked",
            "profile": None, "violations": [], "warnings": [],
            "reason": ("spec has no 'board' config and no routed_pcb was "
                       "given: there is nothing to validate")}


@mcp.tool()
def list_fab_profiles(profile: str | None = None,
                      stackup_rows: bool = True) -> dict:
    """List the PCB fab capability profiles: JLCPCB, OSH Park, PCBWay, generic,
    and those of the files in the directory ``$SILKREIN_FAB_PROFILES`` names.

    Use a ``key`` as ``board.fab_profile``. The top-level sizes are what a build
    emits; ``published`` is what the fab says it can make, which
    ``validate_against_fab`` checks. ``data_ages``: when the figures were read,
    with a ``warning`` when old. ``refused_files``: user files left out, and why.

    SR-2553: each profile also lists the stackups the fab PUBLISHES.
    ``offered_stackups`` (by copper count) gives every entry's name, finished
    and laminated thickness, copper weights, source URL and retrieval date,
    and ``layer_rows`` top to bottom (material code, height, dielectric
    constant and the frequency it is stated at, loss tangent). A value the fab
    does not publish is listed under ``assumed`` with its basis.
    ``default_stackups`` says, per layer count, whether a build gets a
    published entry (``fab_catalog`` + its name) or the repo's generic table
    (``generic``) — the HDI and 8+ layer profiles have no published entry yet.
    Pick another offered entry with ``board.fab_stackup: "<name>"``; an entry
    with ``fab_default: false`` must be selected when ordering.

    ``profile`` narrows the listing to one key and adds ``figures`` (each with its
    page, date, wording, conditions); ``stackup_rows=False`` drops the per-layer
    rows (the full listing is ~38 KB with them).
    """
    from silkrein.core.authoring.board_spec_fabs import fab_data_ages
    from silkrein.core.authoring.fab_user_profiles import LOAD_ERRORS
    return {"profiles": _list_fab_profiles(profile, stackup_rows=stackup_rows),
            "data_ages": fab_data_ages(profile),
            "refused_files": [dict(e) for e in LOAD_ERRORS]}


@mcp.tool()
def recommend_stackup(
    spec: dict,
    fab_profile: str | None = None,
    quantity: int = 10,
    board_size_mm: list[float] | None = None,
    allowed_temp_rise_c: float = 10.0,
    checks: bool = True,
    max_rows: int = 0,
) -> dict:
    """Which of the fab's published stackups suit this spec, ranked, with reasons (SR-3112).

    Read-only. Holds every stackup the fab of ``fab_profile`` (default: the
    ``spec``'s) publishes against what the ``spec`` asks. Returns ranked
    ``candidates``; ``ranking_rule`` states the order. Per candidate: ``name``,
    ``fab_profile``, ``layers``, ``fab_default`` (false = select it when
    ordering), ``layer_roles``, ``satisfies`` / ``does_not_satisfy``,
    ``cost_delta`` and ``spec_patch`` (``board`` keys selecting it).

    ``checks`` (per candidate, each ``status`` + ``detail``):

    * ``escape`` - signal layers each area array needs against those left.
    * ``impedance`` - ``board.impedance_targets`` solved on the candidate as
      published: ``targets[]`` carry ``width_mm``, or the refusal ``status``
      and ``reason``. Differential (``zdiff``): ``differential_targets[]``
      carry ``solved`` (``width`` | ``gap``), ``width_mm``, ``gap_mm``,
      ``achieved_ohm``, ``basis``. Rule: the gap is ``gap_mm``, else the
      fab's minimum clearance rounded up to 0.025 mm, and the width is
      solved; under the track floor, a gap the caller did not give is
      widened, else refused (``below_width_floor`` + ``closest``).
      ``width_mm`` without ``gap_mm`` solves the gap (``below_gap_floor``).
    * ``impedance_control`` - whether that fab profile tests impedance.
    * ``planes``, ``copper`` - reported, not ranked: plane assignment; the
      width the highest ``nets[].current_a`` needs.
    * ``antenna_substrate`` - a footprint's reference substrate against
      the candidate's.

    ``derived``: read from the spec; ``not_derived``: each input it lacks. The
    cost delta needs ``board.size_mm`` or ``board_size_mm=[w, h]``; ``quantity``
    is the volume. ``checks=False`` drops the per-check blocks; ``max_rows=N``
    keeps N candidates, the rest as ``also_ranked`` rows. ``ok: False`` +
    ``reason``: unknown profile, or a fab that publishes none.
    """
    from silkrein.authoring.authoring.stackup_recommend import recommend_stackup as _recommend
    res = _recommend(spec, fab_profile, quantity=quantity, board_size_mm=board_size_mm,
                     allowed_temp_rise_c=allowed_temp_rise_c)
    if not checks:
        for cand in res.get("candidates", ()):
            cand.pop("checks", None)
    return summarize_stackup(res, max_rows)


@mcp.tool()
def list_test_profiles() -> dict:
    """List the electrical-test (DFT) profiles a board can be evaluated against.

    ``flying_probe`` (fixtureless, dual-sided, lands on vias) and
    ``bed_of_nails`` (drilled ICT fixture, single side, needs dedicated
    >=0.9 mm pads at >=1.27 mm pitch). Every field is a probe-access capability
    — probe diameter, minimum landing pad, pitch floor, keep-out, tallest
    neighbour a probe can stand beside — and every ``dft_coverage`` verdict is
    derived from these numbers, so the same board gets different (correct)
    answers per process. ``list_fab_profiles`` says which methods each fab
    offers (``test_methods``).
    """
    return {"profiles": _list_test_profiles()}


@mcp.tool()
def dft_coverage(
    pcb: str,
    test_method: str | None = None,
    fab_profile: str | None = None,
    must_cover_nets: list[str] | None = None,
    ignore_nets: list[str] | None = None,
    accessible_sides: list[str] | None = None,
) -> dict:
    """Test-point / DFT coverage: which nets a test process can actually reach.

    Reads a ``.kicad_pcb`` and reports, PER NET, whether a probe can land on it
    and **why** — a dedicated test pad, a connector pin, an exposed via, an
    incidental component pad, or nothing. Power rails, ground, and
    reset/boot-mode/enable control nets are weighted as **must-cover**: a dark
    one is an ``error``, because a board you cannot power up or hold in reset on
    the fixture is a board that ships untested.

    Also runs the probe-access geometry checks: test points closer together
    than the process can build probes for, a landing pad below the process
    minimum, and a probe point in the shadow of a component too tall for the
    probe to stand beside.

    ``test_method`` is ``"flying_probe"`` (default) or ``"bed_of_nails"`` — see
    ``list_test_profiles``. The verdicts genuinely differ: a flying prober
    reaches both sides and lands on vias, an ICT fixture probes one side and
    needs dedicated pads. ``fab_profile`` additionally enforces which methods
    that fab offers.

    Returns ``{ok, counts, covered[], uncovered[], must_cover_uncovered[],
    violations[], warnings[], nets[]}`` — counts AND full lists.
    """
    try:
        got = _dft_coverage(
            pcb, test_method=test_method, fab_profile=fab_profile,
            must_cover_nets=must_cover_nets, ignore_nets=ignore_nets,
            accessible_sides=accessible_sides)
    except NetsNotReadable as exc:
        return _nets_not_readable(exc, pcb)
    if got["ok"] and not got["counts"]["nets"]:
        return _nothing_checked(got, pcb, "0 nets to give a test point")
    return got


@mcp.tool()
def plan_test_points(
    pcb: str,
    out_pcb: str | None = None,
    test_method: str | None = None,
    fab_profile: str | None = None,
    nets: list[str] | None = None,
    side: str | None = None,
    diameter_mm: float | None = None,
) -> dict:
    """Propose (and optionally insert) test pads for the uncovered must-cover nets.

    Without ``out_pcb`` this is a dry run: it returns the proposed ``TP*`` pads
    — ref, net, position, side, diameter, and how far each landed from its own
    net — plus a ``skipped`` list with the reason any target could not be
    placed. With ``out_pcb`` it writes a NEW board with the pads added; the
    input is never modified.

    Placement is a deterministic grid search inside the Edge.Cuts extent. Every
    candidate must clear the test profile's probe keep-out from every courtyard
    on the chosen side, clear every mounting hole, and honour the profile's
    test-point pitch floor against both existing probe points and the pads
    proposed earlier in the same run. Among the survivors the position closest
    to a pad of the target net wins.

    The inserted pads carry their net but no copper to it — that is what a
    pre-route test point is; re-run the autorouter so the ratsnest stubs close.
    With ``out_pcb``, ``board_load`` is KiCad's load of the written board; a
    refused one is ``ok: False`` (#107).
    """
    try:
        if out_pcb is None:
            return _plan_test_points(
                pcb, test_method=test_method, fab_profile=fab_profile,
                nets=nets, side=side, diameter_mm=diameter_mm)
        return _insert_test_points(
            pcb, out_pcb, test_method=test_method, fab_profile=fab_profile,
            nets=nets, side=side, diameter_mm=diameter_mm)
    except NetsNotReadable as exc:
        return _nets_not_readable(exc, pcb)


@mcp.tool()
def validate_against_fab(spec: dict | None = None,
                         routed_pcb: str | None = None,
                         check_fiducials: bool = False,
                         stencil_review: bool = False,
                         check_test_coverage: bool = False,
                         test_method: str | None = None,
                         fab_profile: str | None = None) -> dict:
    """Check a spec's ``board`` config against its fab profile's capabilities.

    #254: a ``fab_profile`` argument overrides ``board.fab_profile`` (warning
    ``fab_profile_conflict`` if they differ; ``profile_source`` says which). No
    ``board`` block: ``routed_pcb`` is graded alone, else ``nothing_checked``.

    Returns ``{ok, profile, violations[], warnings[], stackup_check, fab_data}``.
    ``violations`` (under what the fab publishes) refuse a build. ``fab_data``:
    age of the fab's figures. ``routed_pcb`` also scans a ``.kicad_pcb`` for
    tracks/vias/pad holes/silk text strokes under the floor (clearances: ``not_checked`` names
    the tool). ``pad hole``: a part whose holes the fab cannot drill (its
    floor, not the spec's ``min_hole_mm``).

    SR-2553 ``stackup_check``: the stackup against the ones the fab PUBLISHES
    (``list_fab_profiles``) — ``exact``, ``nearest`` with per-layer ``deltas``
    (board minus catalog), ``no_match``, or ``no_catalog``. Not exact on a
    profile with a catalog is a ``stackup`` warning; an explicit ``stackup``
    whose copper count differs from ``layers`` is a violation. With
    ``routed_pcb`` the stackup WRITTEN in the file is compared too
    (``board_file``). **A board file validates on its own:** omit ``spec``,
    pass ``routed_pcb`` + ``fab_profile`` (spec-level checks are not run).

    SR-352: chip-passive footprints (0402/0201/01005) and the board's
    ``density`` are checked against the profile's assembly floor and the
    inter-pad gap vs the clearance floor; a 01005 under a standard profile
    fails with a pointer to the HDI profiles (SR-371).

    Opt-in reviews, all needing ``routed_pcb`` (without it: ``not_checked`` and
    ``ok`` false), run with or without a spec, off by default (older boards
    fail them wholesale): ``check_fiducials`` (SR-760) — global and local
    fiducials, mask, contrast annulus; ``stencil_review`` (SR-763) — paste
    layers, IPC-7525B apertures, window panes, tombstoning (``stencil``);
    ``check_test_coverage`` (SR-761) — ``dft_coverage`` (``test_coverage``).
    """
    if (refused := _bad_test_method(test_method)) is not None:
        return refused
    reviews = {"check_fiducials": check_fiducials, "stencil_review": stencil_review,
               "check_test_coverage": check_test_coverage, "test_method": test_method}
    if spec is None:
        return _validate_board_file(routed_pcb, fab_profile, reviews)
    board_raw = spec.get("board")
    if board_raw is None:
        return _no_board_block(routed_pcb, fab_profile, reviews)
    board_raw, source, conflict = _spec_board_profile(board_raw, fab_profile)
    # validate_fab=False so structural parsing succeeds and we *report* the
    # fab violations rather than raising on them.
    try:
        board = _parse_board_spec(board_raw, validate_fab=False)
    except ValueError as exc:
        if source != "argument":
            raise
        return {"ok": False, "error": "bad_fab_profile", "reason": str(exc)}
    # Collect the chip-passive families the parts actually use (SR-352).
    from silkrein.layout.authoring.pcb_writer import supported_passive_packages
    families = {p["key"] for p in supported_passive_packages()}
    passives = sorted({
        str(p.get("footprint")) for p in spec.get("parts", [])
        if isinstance(p, dict) and str(p.get("footprint")) in families
    })
    res = _validate_against_fab(
        board, routed_pcb=Path(routed_pcb) if routed_pcb else None,
        passive_packages=passives, **reviews)
    res["profile_source"] = source
    if conflict:
        res["warnings"].append(conflict)
    if routed_pcb and nothing_placed(routed_pcb):
        res["warnings"].append({
            "rule": "board_file_bare", "severity": "warning",
            "message": f"{Path(routed_pcb).name} has {_BARE}: only the spec was checked"})
    if not routed_pcb:      # a written board's own pads are scanned instead
        from silkrein.parts.authoring.spec_pad_holes import spec_pad_hole_warnings
        res["warnings"] += spec_pad_hole_warnings(spec.get("parts"), board)
    return res


@mcp.tool()
def diff_boards(pcb_a: str, pcb_b: str) -> dict:
    """Structural diff of two ``.kicad_pcb`` files (offline, no KiCad required).

    Compares footprints (added / removed / moved / renamed / changed: library id,
    value, DNP, properties, pad shapes), pad nets, tracks, arcs, vias, zones
    (settings, outline, fill; filler noise is ``jitter``), the board outline and
    other drawings. ``changed_sections`` is the summary; ``other_changed`` names
    board items outside the sections that differ, ``not_compared`` what is not
    looked at. Run it before/after ``autoroute``, ``repair_planes`` or
    ``sync_board_to_schematic`` to see what they really changed.
    """
    return queries.diff_boards(pcb_a, pcb_b)


@mcp.tool()
@records.keeps_fab_package
def export_fab_package(
    project: str,
    out_dir: str,
    name: Optional[str] = None,
    include_3d: bool = True,
    three_d_format: str = "step",
    bom_variants: Optional[list[str]] = None,
    bom_columns: dict | None = None,
    pos_variants: list[str] | None = None,
    zip_bundle: bool = False,
    jlc_catalog: bool = False,
    panel: dict | None = None,
    isolation: dict | None = None,
    antennas: list | None = None,
    strict_drc: bool = False,
    refill_zones: bool = True,
    extra_gerber_layers: list[str] | None = None,
    interchange: list[str] | None = None,
    drawings: list[str] | None = None,
    fab_profile: str | None = None,
    on_escaping_models: str = "refuse",
) -> dict:
    """Fab bundle: gerbers, drill, P&P, BOM(s), PDFs, STEP, manifest.

    Writes ``gerbers/`` (fab layers), ``drill/`` (PTH, NPTH, maps, report),
    ``pick_and_place.csv``, ``bom*.csv``, PDFs, ``board.step``, ``README.md``,
    ``manifest.json`` (SHA-256s). A failed stage is in ``errors``
    (``ok`` False); the rest ships. Old files in ``out_dir``: kept, not
    zipped (``unlisted_files``).

    ``stackup`` names the fab stackup the board equals (or undetermined);
    ``STACKUP_ORDER_NOTE.txt``: which to SELECT.

    **KiCad's DRC runs first** (``drc.json``); ``drc`` has counts and a
    ``verdict``: ``pass``; ``unchecked``, ``pass_with_waivers``: WARN; ``fail``,
    ``incomplete`` (a check turned down): WARN, ``strict_drc``: errors.

    P&P drops what the BOM drops; ``dnp_reconcile``: refs that differ.

    - ``bom_variants``: raw (default), jlcpcb, lcsc, digikey, mouser, pcbway,
      generic (``bom_columns``={header: field}); gaps → bom_reports.
    - ``pos_variants=["jlcpcb"]``: JLC P&P; unverified rotations → pos_reports.
    - ``jlc_catalog=True`` (with ``"jlcpcb"``): type, stock, MOQ; warns
      offline or on a wrong C-code.
    - ``interchange``: ``"ipcd356"`` (bare-board test netlist),
      ``"ipc2581"``, ``"odb"``; malformed: error.
    - ``drawings``: ``"assembly"`` (PDF per side: refs, DNP crossed out),
      ``"fab"`` (dimensions, drill table, stackup, ``fab_profile``'s floors).
    - ``panel`` (``{"rows": 2, "cols": 2, "rail_mm": 5}``): adds the
      PANEL's gerbers / drill / P&P in ``panel/``.
    - ``antennas`` (``[{"ref", "f0_hz", "band_hz", "also_bands"}]``):
      ``openems_antenna_gate`` verdicts; stale WARN, REFUSED errors.
    - ``isolation``: domains get ``safety_spacing.json`` / ``.md``
      (required vs DRC-measured).
    - ``refill_zones=False``: the stored fill.
    - ``extra_gerber_layers``: ``["F.Fab"]`` or ``["all"]``; a used layer
      with none WARNs → ``gerber_layers``.
    - ``on_escaping_models``: as in ``export_pcb_3d``.
    """
    from silkrein.em.openems.antenna_gate import check_antenna_verdicts

    pkg = manufacturing.export_fab_package(
        project, out_dir,
        name=name,
        include_3d=include_3d,
        three_d_format=three_d_format,
        bom_variants=bom_variants or ["raw"],
        bom_columns=bom_columns,
        pos_variants=pos_variants or (),
        zip_bundle=zip_bundle,
        jlc_catalog=jlc_catalog,
        panel=panel,
        isolation=isolation,
        antennas=antennas,
        antenna_checker=check_antenna_verdicts,
        strict_drc=strict_drc,
        refill_zones=refill_zones,
        extra_gerber_layers=extra_gerber_layers or (),
        interchange=interchange or (),
        drawings=drawings or (),
        fab_profile=fab_profile,
        on_escaping_models=on_escaping_models,
    )
    return pkg.to_dict()


@mcp.tool()
def safety_spacing_report(pcb: str, out_dir: str | None = None,
                          isolation: dict | None = None,
                          probe_factor: float = 3.0) -> dict:
    """Required vs MEASURED creepage/clearance per isolation domain pair (SR-752).

    The standalone form of the evidence table ``export_fab_package`` ships in
    the bundle — the same report without a 60-second full fab export, so
    spacing can be iterated on. Point it at an emitted ``.kicad_pcb``; it reads
    the project's own ``.kicad_dru`` and ``.kicad_pro`` off disk.

    **The measured column is KiCad's, not ours.** Stock ``kicad-cli pcb drc``
    runs against the project's own isolation rules with the constraint minimum
    scaled up by ``probe_factor`` — report mode instead of pass/fail. The rule
    *conditions* are the gate's emitted bytes, so the evidence and the DRC gate
    cannot disagree about which items belong to which domain, and the measured
    distance is a property of the geometry (verified invariant across probe
    factors 1x/3x/10x). Nothing is measured beyond the probe window: such a
    pair reports ``status="unmeasured"`` with the probe distance rather than an
    invented number.

    Each row carries the table-engine inputs behind its requirement plus the
    ``row_source`` provenance. ⚠ Those required numbers are **secondary-sourced
    from vendor application notes, NOT hand-read from the paywalled IEC
    document** — the report says so in full, and so should anyone quoting it.
    A declared pair the board does not gate is listed with the reason (refused
    requirement, ``functional`` insulation, domain owns no net), never dropped.

    ``isolation`` — the spec's ``isolation`` block — supplies the inputs the
    ``.kicad_dru`` cannot preserve (pollution degree, material group, altitude,
    working-voltage basis) and cross-checks that they still derive the enforced
    distances. ``out_dir`` additionally writes ``safety_spacing.json`` +
    ``safety_spacing.md`` there.

    Returns the report dict, or ``{"declared": false}`` for a board with no
    isolation domains — every ordinary board, which gets no report by design.
    """
    from silkrein.fab.authoring.spacing_evidence import (
        build_spacing_evidence,
        render_spacing_evidence_markdown,
        write_spacing_evidence,
    )

    evidence = build_spacing_evidence(pcb, isolation=isolation,
                                      probe_factor=probe_factor)
    if evidence is None:
        return {"declared": False, "pcb": str(pcb),
                "detail": ("this board declares no isolation domains — no "
                           "safety-spacing evidence applies")}
    out = {"declared": True, **evidence.as_dict(),
           "markdown": render_spacing_evidence_markdown(evidence)}
    if out_dir:
        out["files"] = [str(p) for p in write_spacing_evidence(evidence, out_dir)]
    return out


@mcp.tool()
def panelize_board(pcb: str, out_pcb: str, panel: dict,
                   fab_profile: str | None = None) -> dict:
    """Turn one board into the PANEL the assembly line runs (issue SR-759).

    Emits a real ``.kicad_pcb``: ``rows`` x ``cols`` copies of ``pcb`` with
    rails, routed streets, break tabs, mouse-bite perforations (or V-score
    lines), rail tooling holes and panel fiducials — so the ordinary DRC /
    gerber / render loop applies to the panel unchanged. Each copy gets its own
    UUIDs, its own ``_<n>`` refdes suffix and its own net identities.

    ``panel`` keys (all optional except rows/cols):
    ``rows``, ``cols``, ``rail_mm``, ``rail_sides``
    (``top_bottom`` | ``left_right`` | ``all`` | ``none``), ``gap_mm``,
    ``break_method`` (``mouse_bites`` | ``v_score`` | ``tab_route``),
    ``tabs_per_edge``, ``tab_width_mm``, ``mouse_bite_hole_mm``,
    ``mouse_bite_pitch_mm``, ``tooling_hole_mm``, ``tooling_hole_inset_mm``,
    ``fiducials``, ``fiducial_copper_mm``, ``fiducial_mask_mm``,
    ``tab_keepout_mm``, ``fab_profile``, ``coupons``. Defaults come from the
    fab profile.

    ``coupons`` (SR-2640): ``true`` or ``{"rail": "bottom"|"top"|"left"|"right",
    "fit": "shorten"|"refuse", ...}`` puts the impedance coupon on a widened rail,
    clear of holes, fiducials, scores and tabs (rotated 90° on a side rail, lanes
    along y, SR-2711); ``coupons`` in the result
    reports placement and per-lane impedance.

    Every per-fab minimum — rail width, routed-street width, break-tab length,
    tooling-hole drill and rail fit, and (from the board's own thickness) the
    V-score window — is checked HERE and raises, so an unbuildable panel is
    refused before it is written rather than found at fab. See
    ``list_fab_profiles`` for each profile's panel numbers.

    Break tabs are slid along the board edge to avoid overhanging SMD pads;
    anything that cannot be cleared comes back in ``tab_pad_conflicts`` (and in
    ``warnings``) with the pad, its rectangle and the tab position — never
    silently placed on top of a solder joint.

    ``board_load`` is KiCad's answer to loading the panel that was written; a
    panel KiCad refuses is ``ok: False`` with a ``reason`` (SR-3518).
    """
    from silkrein.core.board_load_check import with_board_load
    from silkrein.fab.authoring.panelize import panelize as _panelize
    try:
        return with_board_load(_panelize(pcb, out_pcb, panel, fab_profile=fab_profile), out_pcb)
    except NetsNotReadable as exc:
        return _nets_not_readable(exc, pcb)


@mcp.tool()
def generate_impedance_coupons(pcb: str, out_pcb: str, classes: list[dict] | None = None,
                               length_mm: float = 150.0, probe_pitch_mm: float = 2.54,
                               tolerance_pct: float = 10.0) -> dict:
    """Emit a TDR impedance test coupon for a board's controlled-impedance
    classes (SR-2631) — a standalone ``.kicad_pcb`` on the board's own stackup.

    One lane per class: a straight line of the class's width on its layer
    (an edge-coupled pair at its gap for a differential class), ``length_mm``
    long (150 mm is the usual TDR coupon length), with plated probe pads and
    ground pads at ``probe_pitch_mm`` — S-G for single-ended, G-S-S-G for
    differential — and a silk label giving class, target, layer, width, gap
    and length. The copper layers ADJACENT to the signal layer are poured as
    GND reference planes (the planes ``analyze_impedance_tool`` models); the
    signal layer itself is kept clear so a microstrip is not made coplanar.

    ``pcb`` is only read. ``out_pcb`` is written with its own ``.kicad_pro``
    (the board's rules, plus a net class per lane) and the board's
    ``.kicad_dru`` when it has one. The planes are filled and the coupon is
    DRC-checked: ``drc`` carries the counts and the first violations.

    ``classes`` — omit to use what the project beside ``pcb`` declares: the
    ``Z<ohm>_<net>`` net classes ``build_project`` writes for
    ``board.impedance_targets``, and the ``DiffPair*`` classes that have nets.
    A differential class records width and gap but no target, so its lane is
    labelled with the calculated impedance and ``target_declared`` is false.
    Or pass ``[{"z0_ohm", "kind": "single" | "differential", "layer",
    "width_mm"?, "gap_mm"?, "name"?}]``; without ``width_mm`` the width is
    solved from the stackup for the target.

    Every lane is re-read from the WRITTEN coupon with the impedance analysis
    (``analyzed_ohm``, ``deviation_pct``, ``within_tolerance`` against
    ``tolerance_pct``); a declared width that misses its target is drawn as
    declared and named in ``warnings``. Quasi-static 2-D models;
    ``impedance_basis``: ``masked`` | ``bare_copper``.

    Refuses a board with no ``(stackup)`` block. To put the coupon on a panel
    rail instead, use ``panelize_board`` with ``panel["coupons"]``.
    """
    from silkrein.fab.authoring.impedance_coupon import emit_impedance_coupons
    return emit_impedance_coupons(pcb, out_pcb, classes=classes, length_mm=length_mm,
                                  probe_pitch_mm=probe_pitch_mm,
                                  tolerance_pct=tolerance_pct)


@mcp.tool()
def copper_balance_report(pcb: str, zone_fill: str = "refill", cell_mm: float = 5.0,
                          thresholds: dict | None = None, cross_check: bool = True,
                          resolution_mm: float | None = None) -> dict:
    """Per-layer copper density and stackup symmetry — the bow/twist check (SR-2594).

    Read-only; ``pcb`` is never written. Copper is tracks, arcs, vias, pads, zone
    fills and copper graphics, taken as a UNION and clipped to the Edge.Cuts
    outline (drill holes are not subtracted).

    Returns, per copper layer, ``copper_pct`` / ``copper_mm2`` / ``by_kind_mm2``
    and a ``grid`` of ``cell_mm`` cells (``pct`` rows top to bottom, plus the
    ``sparsest`` cells with their mm rectangle). ``symmetric_pairs`` compares the
    layers that mirror each other across the stackup (L1/Ln, L2/Ln-1): the
    difference in percentage points of board area, which one is heavier, and the
    grid cell where they differ most — that pair difference is what warps a
    board in reflow.

    ``zone_fill``: ``"refill"`` (default) measures a temporary copy refilled
    under the board's own rules, as the routing verdict does, and ``fills`` says
    whether the stored fill was ``current`` and by how much it moved per layer.
    ``"stored"`` measures the file as it is; a zone with no stored fill is then
    counted as NO copper and named in ``warnings``. A board with no project
    beside it falls back to the stored fill, with a warning.

    ``cross_check.gerber`` recomputes every layer from kicad-cli's own gerber
    plot of the same board (needs ``gerbonara``) and reports the difference;
    ``agrees`` is false above 0.5 percentage points, and then neither number
    should be trusted. ``cross_check.kicad_stats`` is KiCad's outer-layer
    figure, which adds item areas without a union and is only an upper bound.

    ``flags`` are raised against ``thresholds`` (``pair_delta_pct_points``,
    default 15; ``sparse_cell_pct``, default 10). Those defaults are not a fab
    rule — fabs publish different limits — so pass your fab's; a flag is a
    question for the fab, not a failure. ``not_counted`` lists what the reader
    could not draw exactly (copper text, unused-layer pad removal);
    ``not_plotted`` the items left out as KiCad's gerber plot draws no
    copper for them (a zero-length track).
    """
    from silkrein.fab.copper_balance import copper_balance_report as _report
    return _report(pcb, zone_fill=zone_fill, cell_mm=cell_mm, thresholds=thresholds,
                   cross_check=cross_check, resolution_mm=resolution_mm)


@mcp.tool()
def add_copper_thieving(pcb: str, out_pcb: str, target_pct: float = 10.0,
                        fill_pct: float = 50.0, fill_mode: str = "hatch",
                        net: str | None = None, cell_mm: float = 5.0,
                        clearance_mm: float = 0.5, edge_clearance_mm: float = 1.0,
                        rf_clearance_mm: float | None = None,
                        keepout_margin_mm: float = 1.0, layers: list[str] | None = None,
                        avoid_nets: list[str] | None = None,
                        avoid_net_classes: list[str] | None = None) -> dict:
    """Copper thieving: hatched zones in the sparse cells copper_balance_report names (SR-2630).

    A MUTATION. ``pcb`` is never written; ``out_pcb`` gets the input text plus the
    zones (named ``kicad_mcp_thieving``, filled) and the input's .kicad_pro/.kicad_dru.

    Cells under ``target_pct`` (whether a board needs thieving is the fab's call) get a
    hatch of ``fill_pct`` copper, or solid. Kept clear: the edge (``edge_clearance_mm``),
    every copperpour-barring rule area on ANY layer + ``keepout_margin_mm`` (antenna
    keep-outs, a footprint's own included), existing zone outlines, and all copper of
    controlled-impedance/RF nets and antenna footprints on any layer by
    ``rf_clearance_mm`` (default 5x the outer dielectric, 1-8 mm). KiCad's filler keeps
    ``clearance_mm`` from other copper.
    Layers: the outer two, minus the heavier side of a flagged pair; an inner layer only
    as the lighter side of a flagged pair and not a plane. ``layers`` overrides.

    ``net``: None = floating (the plating-balance pattern); "GND" = tied, which
    EMC/SI reviewers prefer, but KiCad then drops islands not touching GND copper.

    Before/after are refilled and DRC'd under the input's rules. A new violation, more
    unconnected items, or fill in a keep-out REFUSES the write (``written: false``).
    Floating zones' ``isolated_copper`` warning is under ``drc.expected_new``.
    ``balance`` is the report re-run on the output: per-layer copper %, cells below
    target, targeted cells and pair deltas before/after.
    """
    from silkrein.fab.copper_thieving import add_copper_thieving as _thieve
    return _thieve(pcb, out_pcb, target_pct=target_pct, fill_pct=fill_pct,
                   fill_mode=fill_mode, net=net, cell_mm=cell_mm, clearance_mm=clearance_mm,
                   edge_clearance_mm=edge_clearance_mm, rf_clearance_mm=rf_clearance_mm,
                   keepout_margin_mm=keepout_margin_mm, layers=layers,
                   avoid_nets=avoid_nets, avoid_net_classes=avoid_net_classes)


@mcp.tool()
def inspect_gerbers(directory: str) -> dict:
    """Inspect an exported gerber/drill folder — the read side of the fab bundle.

    Parses the RS-274X gerber layers + Excellon drill files in ``directory``
    (auto-classified by filename) into a structured summary for agent reasoning:
    copper-layer count, board-outline bbox, and per-layer aperture list +
    object counts (flash/line/arc/region) + approximate copper area, plus a
    merged drill hit/size histogram (plated vs non-plated). No board file or
    matplotlib needed. Best with the optional ``gerber`` extra (gerbonara);
    without it the tool still runs in a **degraded header-only mode** — layer
    set, outline extent, and drill histogram via stdlib text parsing — and the
    result carries ``degraded: true`` plus a warning listing what was skipped.
    """
    return gerber_inspect.inspect_gerbers(directory).to_dict()


@mcp.tool()
def render_gerbers(directory: str, label: Optional[str] = None, dpi: int = 150) -> dict:
    """Rasterize per-layer + composite PNGs of an exported gerber folder.

    Renders straight from the gerbers (no ``.kicad_pcb`` needed) into
    ``renders/gerber/<YYYY-MM-DD>/<label>/`` beside the package ``directory`` is
    in (``out_dir`` in the result), with an ``INDEX.md`` embedding every image.
    ``label`` defaults to the folder name. Needs the ``gerber`` extra (gerbonara)
    and matplotlib (the ``dev`` extra) — rendering has no degraded fallback
    (use ``inspect_gerbers`` / ``diff_gerbers_vs_pcb`` in a default install).
    """
    return gerber_inspect.render_gerbers(directory, label, dpi=dpi).to_dict()


@mcp.tool()
def diff_gerbers_vs_pcb(
    directory: str, pcb: str, manifest: Optional[str] = None
) -> dict:
    """Sanity-diff an exported gerber folder against its routed ``.kicad_pcb``.

    Verifies a fab bundle before it ships: does the gerber **copper-layer set**
    match the board's enabled copper layers, does the gerber **board outline**
    match the board's Edge.Cuts extent (within tolerance), do the **drill hits**
    equal the board's holes per plating kind and size (a board with holes and
    no drill file fails), does every hole have its own drill hit at its position
    (``drill_positions``: unmatched holes and hits are listed, and a wrong drill
    origin or a mirrored file is named), does each copper, mask, paste and
    silkscreen layer DRAW what the board does (``layer_content``: the board is
    plotted again with kicad-cli and compared; ``differs`` names each layer that is
    empty, cut short, swapped or out of date) — plus, if ``manifest`` (a
    ``manifest.json`` path) is given, a SHA-256 cross-check that every recorded
    gerber/drill file still hashes to its manifest entry. Returns
    ``{ok, checks:[{name, ok, detail}], not_compared, ...}``; ``not_compared`` lists
    what was not looked at.

    Works without the ``gerber`` extra: all these checks run from a degraded
    header-only parse (``degraded: true`` in the result, with a warning that
    the aperture/copper-area deep-parse was skipped).
    """
    return gerber_inspect.diff_gerbers_vs_pcb(directory, pcb, manifest=manifest).to_dict()


@mcp.tool()
def bom_variants_supported() -> list[str]:
    """List the BOM vendor variants ``export_fab_package`` can emit."""
    return manufacturing.bom_variants_supported()


@mcp.tool()
def audit_assembly_marks(pcb: str, spec: dict | None = None) -> dict:
    """Audit orientation silkscreen — can a human or AOI spot a backwards part?

    SR-762: every polarized or keyed part (diode/LED cathode, electrolytic ``+``,
    IC pin 1, connector keying) should carry a visible orientation mark after
    placement. A board can be DRC-clean, routed and fabbed and still come back
    with every diode reversed — nothing in DRC knows what "backwards" means.

    Returns ``{ok, checked_count, checked[], finding_count, by_status,
    findings[], skipped_unpolarized[]}`` — counts AND full lists. Each finding
    is one of four classes, kept apart because they have different owners:

    * ``no_mark_in_footprint`` — the footprint carries no orientation feature.
      **Fix the footprint**, not the placement.
    * ``mark_at_wrong_end`` — the mark is at the end away from pin 1 or the
      cathode, so the part is fitted backwards. Fix the footprint. Parts whose
      mark's place could not be judged are in ``mark_position_unclear`` and
      ``mark_position_not_judged``, with why: not a pass.
      ``capacitor_marks`` says which pad a polarised capacitor's mark is at.
    * ``obscured`` — a neighbour's courtyard covers the mark, so it can't be
      read once the board is populated. Fix the placement.
    * ``silk_over_pad`` — the mark crosses a mask opening, so the fab clips it
      and it silently vanishes from the finished board.

    A mark is detected geometrically, never by footprint name: an orientation
    mark is what makes a footprint's silk asymmetric, so silk that is unchanged
    by a 180° rotation means "no mark". Pass ``spec`` to supply symbol/pin
    semantics (part ``type`` and the pin names used in ``nets``) — with it,
    polarity comes from ``A``/``K``/``+``/``-`` pin names and declared types
    rather than the reference-designator prefix alone.

    Unpolarized parts are never asked for a mark, so a board of plain passives
    returns an empty finding list rather than noise.
    """
    from silkrein.layout.authoring.pcb.orientation_audit import audit_orientation_marks

    part_types: dict[str, str] = {}
    pin_names: dict[str, set[str]] = {}
    for p in (spec or {}).get("parts", []) or []:
        if not isinstance(p, dict):
            continue
        ref = str(p.get("ref") or "")
        if ref and p.get("type"):
            part_types[ref] = str(p["type"])
    for n in (spec or {}).get("nets", []) or []:
        for node in (n or {}).get("nodes", []) or []:
            if isinstance(node, (list, tuple)) and len(node) >= 2:
                pin_names.setdefault(str(node[0]), set()).add(str(node[1]))
    return audit_orientation_marks(
        pcb, part_types=part_types, pin_names=pin_names).to_dict()


# --- autorouter (Phase 6) ---------------------------------------------------


