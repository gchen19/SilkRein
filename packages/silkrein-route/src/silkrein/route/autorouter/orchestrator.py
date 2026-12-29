"""End-to-end autoroute orchestration.

Takes a .kicad_pcb, hands off to a backend, applies the result, and returns a
DRC delta so an agent can reason about whether the routing was actually good.
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any, Iterable, Optional

from silkrein.core.cli import KiCadCli
from silkrein.core.drc import board_design_rules, stage_design_rules
from silkrein.core.run_report import read_report

from .. import intent_dsn as _intent_dsn  # module ref: it imports us
from . import deadline as _dl
from . import dsn as _dsn
from . import pad_clearance_dsn as _pad_clearance_dsn
from . import pour_confirm_stage as _pcs
from .base import AutorouterResult, DsnRouterBackend
from .board_constraints import reads_board_constraints
from .budget_spent import stamp_budget_spent
from .fr_budget import retry_budget, stamp_budget
from .hole_room_dsn import via_hole_clearance_um
from .route_verdict import is_routing_error, pad_only_mask_bridges

_RULES_EXTS = (".kicad_pro", ".kicad_dru")


def _snapshot_rules(board: Path) -> dict[str, bytes | None]:
    """``{ext: bytes | None}`` of ``board``'s sibling rules files."""
    out: dict[str, bytes | None] = {}
    for ext in _RULES_EXTS:
        p = board.with_suffix(ext)
        out[ext] = p.read_bytes() if p.exists() else None
    return out


def _restore_rules(board: Path, before: dict[str, bytes | None], *,
                   staged_from: Path | None = None) -> list[str]:
    """Put back every rules file that EXISTED in ``before`` and no longer has
    its bytes (SR-1864). Returns the extensions the FINISH rewrote — ``[]`` when
    it left them alone. A file that was absent before is left as the finish
    staged it: that is ``krt_finish_residual`` copying the INPUT board's own
    sidecar in, which is the original, not a writeback.

    ``staged_from`` (SR-1903) is the input board. The routed copy's ``.kicad_pro``
    is re-saved by pcbnew on the SES import (measured: 3,952 -> 11,823 bytes on
    rp2040_min), and ``krt_finish_residual`` then copies the input's file back
    over it so KRT reads the board's real rules — so whenever a finish is
    attempted the bytes differ from the snapshot and ``rules_files_restored``
    named ``.kicad_pro`` though KRT wrote nothing. A file that now equals
    ``staged_from``'s sidecar is that staging: still put back, not reported as
    a writeback."""
    restored: list[str] = []
    for ext, data in before.items():
        p = board.with_suffix(ext)
        if data is not None and (not p.exists() or p.read_bytes() != data):
            src = staged_from.with_suffix(ext) if staged_from is not None else None
            ours = bool(src and p.exists() and src.exists()
                        and p.read_bytes() == src.read_bytes())
            p.write_bytes(data)
            if not ours:
                restored.append(ext)
    return restored


class _AutoroutePass:
    """SR-1840 — the state ``autoroute`` threads through its stages.

    One instance per call: every parameter, plus each name the body shared between its
    sections (``None`` until the stage that assigns it runs). A stage binds the attributes
    it touches to the local names its body always used, runs the original statements,
    and writes back what it assigned. A stage that can fail returns the failure dict the
    body used to return, else ``None``.
    """

    def __init__(self, pcb, backend, options, out_pcb, timeout_s, verify, si_crosstalk_rules,
                 si_keepout_areas, board_edge_clearance_mm, si_impedance_widths,
                 isolation_rules, isolation_certified_barriers, board_keepouts, fixed_wires,
                 fixed_vias, stamp_fixed, clearance_margin_um, hole_clearance_um,
                 hole_to_hole_um, margin_fallback, fanout_prepass, fanout_options, cooperative,
                 route_nets, allow_plane_layer_routing=False, deadline=None):
        self.pcb, self.backend, self.options, self.out_pcb = pcb, backend, options, out_pcb
        self.timeout_s, self.verify = timeout_s, verify
        self.deadline = _dl.start(timeout_s, deadline)     # SR-2700: one budget, every stage
        self.si_crosstalk_rules, self.si_keepout_areas = si_crosstalk_rules, si_keepout_areas
        self.board_edge_clearance_mm = board_edge_clearance_mm
        self.si_impedance_widths, self.isolation_rules = si_impedance_widths, isolation_rules
        self.isolation_certified_barriers = isolation_certified_barriers
        self.board_keepouts, self.fixed_wires = board_keepouts, fixed_wires
        self.fixed_vias, self.stamp_fixed = fixed_vias, stamp_fixed
        self.clearance_margin_um = clearance_margin_um
        self.hole_clearance_um, self.hole_to_hole_um = hole_clearance_um, hole_to_hole_um
        self.margin_fallback, self.fanout_prepass = margin_fallback, fanout_prepass
        self.fanout_options, self.cooperative = fanout_options, cooperative
        self.route_nets = route_nets
        self.allow_plane_layer_routing = allow_plane_layer_routing
        self.plane_info = self.plane_limit = None
        self.fixed_wiring_skipped = []
        self.duplicate_copper_removed = 0
        self.via_sizes_restored = None
        self.neck_repair_info = None
        self.netclass_check = None
        self.fanout_copper = None
        self.fanout_summary = None
        self.cli = None
        self.hole_guards = None
        self.edge_keepout_info = self.pad_clearance = None
        self.workdir = None
        self.dsn_path = None
        self.si_aug = None
        self.br = None
        self.margin_used = None
        self.margin_fallback_used = None
        self.pcb_out_final = None
        self.pcb_out_tmp = None
        self.cooperative_summary = None
        self.result = None

    def prepare(self):
        """Resolve the inputs; the backend check; the (opt-in) K1 fanout pre-pass."""
        pcb, backend, options = self.pcb, self.backend, self.options
        fixed_wires, fixed_vias = self.fixed_wires, self.fixed_vias
        fanout_prepass, fanout_options = self.fanout_prepass, self.fanout_options
        fanout_copper, fanout_summary, cli = self.fanout_copper, self.fanout_summary, self.cli
        hole_guards, edge_keepout_info = self.hole_guards, self.edge_keepout_info
        pcb = Path(pcb).resolve()
        options = options or {}
        if "neck_width_um" not in options:          # SR-2117: 2.5+ necked retry
            from .freerouting import board_min_track_um
            if (neck := board_min_track_um(pcb)):
                options = {**options, "neck_width_um": neck}

        # available() up front so we don't bother exporting DSN when the backend is unusable.
        ok, reason = backend.available()
        if not ok:
            return {"ok": False, "backend": backend.name, "reason": reason}

        # K1 pre-pass: escape fine-pitch pads with KRT, then route the coarse board.
        # Merges its (type fix) escape copper into fixed_wires/fixed_vias so the
        # existing DSN-injection path carries it; the exact geometry is stamped after
        # import_ses (the generic stamp_fixed uses wrong via size/layers for a dogbone).
        fanout_copper = None
        fanout_summary = None
        if fanout_prepass:
            from .cooperative import _fanout_within
            from .fanout_prepass import FanoutResult, generate_fanout
            fo_opts = _fanout_within(fanout_options, self.deadline)       # SR-2700
            fo = (generate_fanout(pcb, **fo_opts) if fo_opts is not None else
                  FanoutResult(ok=False, reason=self.deadline.spent_reason("the fanout")))
            fanout_summary = fo.to_dict()
            if fo.ok and fo.copper:
                fixed_wires = list(fixed_wires or []) + list(fo.fixed_wires)
                fixed_vias = list(fixed_vias or []) + list(fo.fixed_vias)
                fanout_copper = fo.copper

        # SR-1824: the board's plane layers, read once off the INPUT board. Signal
        # routing stays off them (a per-class DSN ``use_layer`` for Freerouting, a
        # FORBIDDEN layer cost for the KRT finish) unless the caller opts in.
        from .plane_layers import detect_plane_layers
        self.plane_info = detect_plane_layers(pcb)
        # SR-1903: a net class below the project's own minimums routes sub-fab
        # (SR-1895) — read once, before routing; detection only.
        from .route_verdict import netclass_floor_check
        self.netclass_check = netclass_floor_check(pcb)

        cli = KiCadCli()
        hole_guards: list[dict] = []       # SR-614 guard result per DSN export
        edge_keepout_info: dict = {}       # SR-1051 edge keep-out ring, when requested
        self.pcb, self.options, self.fixed_wires = pcb, options, fixed_wires
        self.fixed_vias, self.fanout_copper = fixed_vias, fanout_copper
        self.fanout_summary, self.cli, self.hole_guards = fanout_summary, cli, hole_guards
        self.edge_keepout_info = edge_keepout_info
        return None

    def _export_pad_augment(self, margin: float, dsn_name: str):
        """Export → pad clearances by ``margin`` → (opt-in) augment. Returns
        ``(dsn_path, si_aug)`` or ``(None, err_dict)`` if the export failed."""
        pcb, backend, si_crosstalk_rules = self.pcb, self.backend, self.si_crosstalk_rules
        si_keepout_areas = self.si_keepout_areas
        board_edge_clearance_mm = self.board_edge_clearance_mm
        si_impedance_widths, isolation_rules = self.si_impedance_widths, self.isolation_rules
        board_keepouts, fixed_wires = self.board_keepouts, self.fixed_wires
        fixed_vias, hole_clearance_um = self.fixed_vias, self.hole_clearance_um
        hole_to_hole_um, hole_guards = self.hole_to_hole_um, self.hole_guards
        edge_keepout_info, workdir = self.edge_keepout_info, self.workdir
        dsn_path = workdir / dsn_name
        dsn_res = _dsn.export_dsn(pcb, dsn_path)
        if not dsn_res.get("ok"):
            return None, {"ok": False, "backend": backend.name,
                          "stage": "export_dsn", "detail": dsn_res}
        # 1a. SR-2684: fold pcbnew's ``<image>::N`` copies of one footprint (a
        # courtyard outline exports rotation-dependent) back into one image.
        _dsn.fold_split_dsn_images(dsn_path)
        from .plane_layers import board_layer_names, restrict_dsn_plane_layers
        names = board_layer_names(pcb)  # #616: the DSN calls a renamed layer by its user name
        _intent_dsn.apply_active_intent_dsn(dsn_path, names)  # #142; no-op outside
        self.pad_clearance = _pad_clearance_dsn.apply(dsn_path, pcb)  # #489: pad overrides
        # 1a'. Safety margin on the routing-side clearances: Freerouting's
        # internal rounding can land copper a couple of µm inside KiCad's
        # netclass clearance (TPS25810: 0.1476 mm vs 0.15 mm rule → 4
        # post-route DRC errors, 2026-06-09). ``clearance_margin_um=0``
        # restores the byte-identical historical DSN.
        _dsn.pad_dsn_clearances(dsn_path, epsilon_um=margin)
        # 1a''. SR-614 hole-clearance guard: FR's clearance model is
        # copper-only, so thin-annulus via padstacks (microvias) must be
        # inflated or FR itself creates ``hole_clearance`` DRC errors next
        # to them. After the pad, so the two compose exactly.
        hole_guards.append(_dsn.guard_dsn_via_hole_clearances(
            dsn_path, hole_clearance_um=via_hole_clearance_um(pcb, hole_clearance_um)))
        # 1a'''. SR-1386 hole-to-hole guard, the sibling rule. FR has no
        # concept of a drill at all, so two vias it places sit only
        # ``od + C - drill`` apart at the HOLE — 450 um for a stock
        # 600:300 padstack at 150 um clearance, under JLCPCB's 0.5 mm
        # floor. Resolved from the BOARD's own declared floor (SR-1255 puts
        # it in the .kicad_pro) rather than a constant, so a board that
        # declares nothing is byte-identical.
        h2h = (hole_to_hole_um if hole_to_hole_um is not None
               else _dsn.hole_to_hole_floor_um(pcb))
        hole_guards.append(_dsn.guard_dsn_hole_to_hole(
            dsn_path, hole_to_hole_um=h2h or 0.0))
        # 1a-iv. SR-2117: only THROUGH padstacks on the router's via menu --
        # 2.4+ places the board's stamped blind microvias as routing vias.
        _dsn.restrict_dsn_routing_vias(dsn_path)
        # 1b. (opt-in) Inject Phase-16 SI constraints into the DSN so the
        # autorouter sees them. Default-off byte-identical: with no rules and
        # no areas, augment_dsn_file leaves the file untouched.
        # 1c. (SR-1051, default since SR-1981) board-edge clearance as a keep-out
        # ring, synthesized from the DSN's own boundary so it is unit- and
        # outline-exact. ``None`` = the rule the board is graded by, read off
        # its .kicad_pro; ``0`` = off. Rides the switcher keep-out injection.
        keepout_areas_all = list(si_keepout_areas or [])
        from .edge_keepout import resolve_edge_keepout
        edge_areas, edge_info = resolve_edge_keepout(
            pcb, dsn_path.read_text(), board_edge_clearance_mm)
        edge_keepout_info.clear()
        edge_keepout_info.update(edge_info)
        keepout_areas_all.extend(edge_areas)
        si_aug = None
        if (si_crosstalk_rules or keepout_areas_all or fixed_wires
                or fixed_vias or si_impedance_widths or board_keepouts
                or isolation_rules):
            si_aug = _dsn.augment_dsn_file(
                dsn_path,
                crosstalk_rules=si_crosstalk_rules,
                keepout_areas=keepout_areas_all or None,
                fixed_wires=fixed_wires,
                fixed_vias=fixed_vias,
                impedance_widths=si_impedance_widths,
                board_keepouts=board_keepouts,
                isolation_rules=isolation_rules,
                layer_names=names,
            )
        # 1d. SR-1824 / SR-1906 — plane layers are exported ``(type signal)`` (the
        # board's layer table says so even under a full-board pour), and
        # Freerouting then routes signals across them and cuts the pour to
        # pieces. Every net class gets a ``use_layer`` without them; a plane's
        # own net keeps its own layer so its pads can still tap it. LAST, so
        # the classes the augment above added are restricted too. No plane
        # layer (or the opt-in) leaves the DSN byte-identical.
        if not self.allow_plane_layer_routing:
            self.plane_limit = restrict_dsn_plane_layers(
                dsn_path, (self.plane_info or {}).get("layers") or [], names=names)
        return dsn_path, si_aug

    def route(self):
        """Steps 1-2a: export/pad/augment, route, and the zero-margin retry."""
        pcb, backend, options, timeout_s = self.pcb, self.backend, self.options, self.timeout_s
        clearance_margin_um, margin_fallback = self.clearance_margin_um, self.margin_fallback
        workdir, dsn_path, si_aug, br = self.workdir, self.dsn_path, self.si_aug, self.br
        margin_used, margin_fallback_used = self.margin_used, self.margin_fallback_used
        _export_pad_augment = self._export_pad_augment
        # 1. DSN export + pad + augment, at the requested clearance margin.
        dsn_path, si_aug = _export_pad_augment(clearance_margin_um, f"{pcb.stem}.dsn")
        if dsn_path is None:
            return si_aug                                   # export-failure dict

        # 2. Backend
        # SR-2569/SR-2700: one budget for the call; a cooperative KRT finish keeps its share.
        br: AutorouterResult = backend.route(dsn_path=dsn_path, out_dir=workdir, options=options,
            timeout_s=self.deadline.grant("route", min_s=1.0, reserve_s=self.cooperative
                                          and self.deadline.finish_reserve()) or 1.0)

        # 2a. Adaptive clearance margin (default-on, byte-identical on success):
        # the clearance pad is load-bearing for routed⇒DRC-clean, but a non-zero
        # pad can also tip Freerouting 2.2.4 into a non-terminating
        # PolylineTrace.normalize loop / shape-tree failure on some geometry
        # (bq25622 6-layer: routes at margin 0, hangs at margin 5 — deterministic,
        # design/fr_routing_remediation_result_2026-06-21.md). When the padded
        # route fails to produce an SES and the pad was non-zero, retry ONCE at
        # margin 0 (the FR-safe geometry) rather than hard-failing. The fallback
        # only fires on failure, so a successful padded route is unchanged.
        margin_used = clearance_margin_um
        margin_fallback_used = False
        fallback_reason = fallback_log_tail = None
        retry_s = None
        if (not br.ok or br.ses_path is None) and margin_fallback and clearance_margin_um > 0:
            retry_s, fallback_reason = retry_budget(timeout_s, self.deadline.elapsed(),
                                                    br.stats)
        if retry_s is not None:
            fallback_reason = None
            fb_dsn, fb_si = _export_pad_augment(0.0, f"{pcb.stem}.m0.dsn")
            if fb_dsn is not None:
                fb_br = backend.route(dsn_path=fb_dsn, out_dir=workdir,
                                      options=options, timeout_s=retry_s)
                if fb_br.ok and fb_br.ses_path is not None:
                    dsn_path, si_aug, br = fb_dsn, fb_si, fb_br
                    margin_used, margin_fallback_used = 0.0, True
                else:
                    fallback_reason = fb_br.reason or "no SES"
                    fallback_log_tail = (fb_br.log or "")[-1500:]

        if not br.ok or br.ses_path is None:
            # SR-2203: no board is coming, so nothing is kept beside one — and a
            # ses_path into ``workdir`` (deleted on return) is not reported.
            out = {
                "ok": False, "backend": backend.name,
                "stage": "route",
                "backend_result": {**br.to_dict(), "ses_path": None},
                "clearance_margin_um_used": margin_used,
                "margin_fallback_used": margin_fallback_used,
            }
            stamp_budget(out, br.stats, timeout_s)            # SR-2569
            if fallback_reason is not None:
                # SR-2089: the margin-0 retry ran and failed too; say how, so a
                # doubled wall time is visible in the result.
                out["margin_fallback_reason"] = fallback_reason
                out["margin_fallback_log_tail"] = fallback_log_tail
            return out
        self.dsn_path, self.si_aug, self.br = dsn_path, si_aug, br
        self.margin_used, self.margin_fallback_used = margin_used, margin_fallback_used
        return None

    def import_routed(self):
        """Step 3: import the SES onto a copy; stamp fixed and fanout copper."""
        pcb, backend, out_pcb = self.pcb, self.backend, self.out_pcb
        fixed_wires, fixed_vias = self.fixed_wires, self.fixed_vias
        stamp_fixed, fanout_copper = self.stamp_fixed, self.fanout_copper
        workdir, br, pcb_out_final = self.workdir, self.br, self.pcb_out_final
        pcb_out_tmp = self.pcb_out_tmp
        # 3. SES import onto a copy of the original PCB.
        # SR-2168: with no out_pcb the board lands BESIDE its input — never in
        # ``workdir``, the per-call temp dir deleted before the caller reads the
        # result (it used to: ok + a pcb_out that no longer existed).
        pcb_out_final = (Path(out_pcb).resolve() if out_pcb
                         else default_routed_path(pcb))
        pcb_out_tmp = workdir / f"{pcb.stem}.routed.kicad_pcb"
        shutil.copy(pcb, pcb_out_tmp)
        # Copy project file alongside so DRC (step 4) can read rules. SR-1202: the
        # copy is now the shared staging primitive, not a local shutil.copy —
        # same files, one implementation. Durable (not the context manager)
        # because the routed copy has to keep looking like a project for the SES
        # import, the stamps and the cooperative finish, not just for DRC.
        # NB .kicad_pro only: the .kicad_dru is staged per-call further down, so
        # a durable copy here would newly expose the custom rules to the
        # after-DRC and change the routing verdict.
        stage_design_rules(pcb_out_tmp, rules_from=pcb, exts=(".kicad_pro",))
        imp = _dsn.import_ses(pcb_out_tmp, br.ses_path, pcb_out_tmp)
        if not imp.get("ok"):
            # SR-2203: the SES that would not import is the evidence; keep it (and
            # its DSN) beside where the routed board would have landed.
            return keep_route_artifacts({
                "ok": False, "backend": backend.name,
                "stage": "import_ses", "detail": imp,
                "backend_result": br.to_dict(),
                "dsn_path": str(self.dsn_path),
            }, pcb_out_final)

        # SR-2320: a via the guards inflated in the DSN comes back from the SES at
        # the inflated size even when FR only echoed it -- put the pre-route size
        # back on every via that was already on the board.
        if any(g.get("inflated") for g in self.hole_guards):
            from .via_echo import restore_echoed_via_sizes
            self.via_sizes_restored = restore_echoed_via_sizes(pcb, pcb_out_tmp)

        # Phase 17 D4: the SES carries only the wires Freerouting *added*, not the
        # fixed input wiring — so stamp the fixed hot-loop geometry onto the routed
        # board ourselves (locked tracks/vias). Opt-in: the V1 straight-line
        # geometry is NOT guaranteed DRC-clean (it can short on dense parts);
        # obstacle-aware hot-loop routing is the documented follow-up.
        if stamp_fixed and (fixed_wires or fixed_vias):
            from .fixed_wiring import stamp_fixed_wiring_file
            # SR-2066: a net the routed board does not carry is skipped — say so.
            stamp_fixed_wiring_file(pcb_out_tmp, fixed_wires or [], fixed_vias or [],
                                    skipped=self.fixed_wiring_skipped)

        # K1: stamp the fanout escape copper with its EXACT geometry (size/drill/
        # layers) — the generic stamp_fixed_wiring hardcodes 0.6/0.3 F.Cu/B.Cu
        # vias, which would mislocate a 0.4/0.2 F.Cu→In1.Cu dogbone. FR's SES
        # never echoes fixed copper, so without this the escape would be missing
        # from the final board. Runs before DRC so the delta sees it.
        if fanout_copper:
            from .fanout_prepass import stamp_fanout_file
            stamp_fanout_file(pcb_out_tmp, fanout_copper)
        # SR-2105: on a board that already carried copper, FR hands the wiring
        # back as overlapping polylines and the import lays the shared
        # segments twice (rp2040: 346 repeats). One copy of each, the locked.
        from .copper_dedupe import dedupe_copper_file
        self.duplicate_copper_removed = dedupe_copper_file(pcb_out_tmp)
        self.pcb_out_final, self.pcb_out_tmp = pcb_out_final, pcb_out_tmp
        return None

    def neck_repair(self):
        """SR-2332: widen the tracks Freerouting 2.3+'s fanout stage necked below the
        board's ``min_track_width`` or a ``.kicad_dru`` class width (SR-2721) — kept only
        where a refilled DRC adds no error (:mod:`neck_repair`). Jars without the
        fanout stage, and ``options={"neck_repair": False}``, skip it."""
        from .freerouting import _jar_version_tuple, board_min_track_um
        if self.options.get("neck_repair") is False:
            return
        version = getattr(self.backend, "version", None)
        if self.backend.name != "freerouting-jar" or _jar_version_tuple(version or "") < (2, 3):
            return
        from .neck_repair import dru_floors_track_width, repair_sub_min_tracks
        min_um, rule_widths = board_min_track_um(self.pcb), dru_floors_track_width(self.pcb)
        if not min_um and not rule_widths:
            return
        cli, pcb, workdir = self.cli, self.pcb, self.workdir

        def grade(board: Path) -> dict | None:
            if _has_copper_pour(board):
                cli.refill_zones(board, rules_from=pcb)
            return read_report(cli.drc(board, schematic_parity=False, rules_from=pcb))

        self.neck_repair_info = repair_sub_min_tracks(
            pcb, self.pcb_out_tmp, (min_um or 0.0) / 1000.0, grade, workdir,
            rule_widths=rule_widths)

    def cooperative_finish(self):
        """The opt-in KRT finish over FR's residual, adopted on the fab-legal
        verdict (SR-1864): fewer unconnected AND no DRC error FR's board lacks."""
        pcb, cooperative = self.pcb, self.cooperative
        route_nets, cli, workdir = self.route_nets, self.cli, self.workdir
        pcb_out_tmp, cooperative_summary = self.pcb_out_tmp, self.cooperative_summary
        # Cooperative KRT finish (opt-in): KRT routes FR's congestion residual with
        # FR's copper locked, then the finish is adopted only if it routes more
        # (refilled unconnected_items) WITHOUT adding a DRC error (SR-1864).
        # Operates on the EXISTING FR board (no re-route, so
        # the margin-padded copper survives). Degrades to FR-only without KRT.
        cooperative_summary = None
        if cooperative:
            def _grade(board: Path) -> dict | None:
                """Refilled DRC report of a COPY of ``board`` (originals untouched),
                against the ORIGINAL board's rules files. SR-1864: ``rules_from`` is
                the input board alone — never the candidate's own sidecars, which
                are whatever the finish left beside it (KRT's project writeback
                sets ``min_hole_clearance`` to its copper clearance, and a board
                graded against that reads falsely clean). Refilled first because
                DRC is zone-blind on an unfilled plane board."""
                probe = workdir / (board.stem + ".coopcount.kicad_pcb")
                shutil.copy(board, probe)
                if _has_copper_pour(probe):
                    cli.refill_zones(probe, rules_from=pcb)
                return read_report(cli.drc(probe, schematic_parity=False, rules_from=pcb))

            from . import finish_adoption as _fa
            from .cooperative import krt_finish_residual, poured_plane_nets
            fr_report = _grade(pcb_out_tmp)
            fr_unrouted = _fa.unconnected(fr_report)
            if fr_report is None:
                cooperative_summary = {"stage": "not_graded", "adopted": False,
                                       "reason": "the DRC of the Freerouting board gave no "
                                                 "report, so its open nets are unknown"}
            if fr_unrouted > 0:
                rn = route_nets
                if rn is None:
                    planes = poured_plane_nets(pcb_out_tmp)
                    rn = (["*"] + [f"!{n}" for n in planes]) if planes else None
                finished = workdir / f"{pcb.stem}.finished.kicad_pcb"
                # SR-1864: the routed copy's rules files as they stand BEFORE the
                # finish — put back afterwards, whatever KRT wrote next to it.
                rules_before = _snapshot_rules(pcb_out_tmp)
                fin = krt_finish_residual(
                    pcb_out_tmp, out_pcb=finished, route_nets=rn,
                    sidecar_src=pcb, cli=cli,
                    timeout_s=self.deadline.grant("krt_finish_residual", min_s=0.0),
                    # SR-1824: the finish stays off plane layers too (the KRT
                    # backend's default) unless the caller opted in.
                    **({"krt_options": {"allow_plane_layer_routing": True}}
                       if self.allow_plane_layer_routing else {}))
                rules_restored = _restore_rules(pcb_out_tmp, rules_before,
                                                staged_from=pcb)
                cooperative_summary = {
                    "stage": fin.get("stage"), "backend": fin.get("backend"),
                    "fr_unrouted": fr_unrouted, "closed": fin.get("closed"),
                    "needs_placement": fin.get("needs_placement"),
                    # SR-2478: whether the finish's net split rests on a probe
                    # that finished (a timed-out one changes the net list).
                    "diagnosis": (fin.get("classification") or {}).get("diagnosis"),
                    # SR-1108: nets the KRT finish closed only below the run's
                    # geometry, and whether KRT tried to rewrite the board's
                    # .kicad_pro to grade them clean. The drc_delta above is
                    # measured against the board's OWN rules, so that copper
                    # shows up there as violations — this names it.
                    "sub_rule_rescued": fin.get("sub_rule_rescued"),
                    "design_rules_rewritten": fin.get("design_rules_rewritten"),
                    # SR-1824: the finish's own plane-layer block (KRT side).
                    "plane_layers": fin.get("plane_layers"),
                    "rules_files_restored": rules_restored, "adopted": False,
                    "timed_out": fin.get("timed_out"), "budget_stage": fin.get("budget_stage")}
                if fin.get("finished") and Path(fin["pcb_out"]).exists():
                    # SR-1864: adoption is the fab-legal verdict, not the
                    # unconnected count alone — fewer open AND no DRC error the
                    # FR board does not have (finish_adoption states the rule).
                    # Before a finish that routes more but adds errors is
                    # refused, the offending nets go back to their Freerouting
                    # copper and the board is graded again (bounded).
                    # SR-2478: and no signal track on a plane layer ships — the
                    # nets KRT laid there go back to FR copper before judging.
                    adopt, judged = _fa.judge_finish_off_planes(
                        pcb_out_tmp, Path(fin["pcb_out"]), fr_report=fr_report,
                        grade=_grade, workdir=workdir,
                        plane_info=None if self.allow_plane_layer_routing else self.plane_info)
                    cooperative_summary.update(judged)
                    if adopt is not None:
                        # The BOARD only. The rules files beside the routed copy
                        # are the original's and stay the original's (SR-1864).
                        shutil.copy(adopt, pcb_out_tmp)
                        cooperative_summary["adopted"] = True
                        # SR-2105: KRT can lay a track twice too (rp2040: 4).
                        from .copper_dedupe import dedupe_copper_file
                        self.duplicate_copper_removed += dedupe_copper_file(pcb_out_tmp)
                    else:
                        self._per_net_fallback(fin, fr_report, _grade, cooperative_summary)
        self.cooperative_summary = cooperative_summary

    def _per_net_fallback(self, fin, fr_report, grade, summary):
        """SR-2472: the batch finish was refused — finish the residual one net at
        a time instead (:mod:`per_net_finish`); ``options["per_net_finish"]``
        False switches it off. Adopted copper lands on the routed copy."""
        from .per_net_finish import after_refusal
        krt_opts = {"allow_plane_layer_routing": True} if self.allow_plane_layer_routing else None
        board, pn = after_refusal(self.pcb, self.pcb_out_tmp, fin, base_report=fr_report,
                                  grade=grade, workdir=self.workdir, krt_options=krt_opts,
                                  option=_dl.cap_per_net((self.options or {}).get(
                                      "per_net_finish"), self.deadline))     # SR-2700
        if pn is None:
            return
        summary["per_net_finish"] = pn
        if board is not None:
            shutil.copy(board, self.pcb_out_tmp)     # the board only; rules stay the input's
            from .copper_dedupe import dedupe_copper_file
            self.duplicate_copper_removed += dedupe_copper_file(self.pcb_out_tmp)

    def assemble(self):
        """The result dict."""
        pcb, fanout_summary, hole_guards = self.pcb, self.fanout_summary, self.hole_guards
        edge_keepout_info, dsn_path = self.edge_keepout_info, self.dsn_path
        si_aug, br, margin_used = self.si_aug, self.br, self.margin_used
        margin_fallback_used, pcb_out_final = self.margin_fallback_used, self.pcb_out_final
        cooperative_summary, result = self.cooperative_summary, self.result
        result: dict[str, Any] = {
            "ok": True,
            "backend_result": br.to_dict(),
            "pcb_in": str(pcb),
            "pcb_out": str(pcb_out_final),
            "dsn_path": str(dsn_path),
            "clearance_margin_um_used": margin_used,
            "margin_fallback_used": margin_fallback_used,
        }
        stamp_budget(result, br.stats, self.timeout_s)        # SR-2569: partial?
        result["budget"] = self.deadline.to_dict()            # SR-2700: the ledger
        if any(g.get("changed") for g in hole_guards):
            result["hole_clearance_guard"] = hole_guards[-1]
        if self.via_sizes_restored and self.via_sizes_restored["restored"]:
            result["via_sizes_restored"] = self.via_sizes_restored   # SR-2320
        if self.neck_repair_info and self.neck_repair_info["found"]:
            result["neck_repair"] = self.neck_repair_info            # SR-2332
        if edge_keepout_info:
            result["edge_keepout"] = dict(edge_keepout_info)
        _pad_clearance_dsn.stamp_untold_holes(result, self.pad_clearance)       # #491
        if si_aug is not None:
            result["dsn_si"] = si_aug
        if fanout_summary is not None:
            result["fanout"] = fanout_summary
        if cooperative_summary is not None:
            result["cooperative"] = cooperative_summary
        stamp_budget_spent(result, self.deadline)     # SR-2970: cut in ANY stage?
        # SR-2105: tracks/vias the SES import laid twice, taken out before DRC.
        result["duplicate_copper_removed"] = self.duplicate_copper_removed
        # SR-1824: which layers were planes, whether routing was kept off them,
        # and the tracks this route added there — on the board that ships
        # (after the cooperative finish, if one was adopted).
        from .plane_layers import dsn_limit_verdict, plane_layer_report, plane_layer_warning
        result["plane_layers"] = plane_layer_report(
            self.plane_info or {}, pcb, self.pcb_out_tmp,
            allow_routing=bool(self.allow_plane_layer_routing),
            **dsn_limit_verdict(self.plane_limit, self.br.stats))
        warn = plane_layer_warning(result["plane_layers"])
        if warn:
            result.setdefault("warnings", []).append(warn)
        if self.fixed_wiring_skipped:
            # SR-2066: fixed copper the caller asked to stamp and the board has no
            # net for. Absent when nothing was skipped, so the result shape holds.
            from .fixed_wiring import skipped_warning
            result["fixed_wiring_skipped"] = list(self.fixed_wiring_skipped)
            result.setdefault("warnings", []).append(
                skipped_warning(self.fixed_wiring_skipped))
        from .route_verdict import stamp_netclass_floor_check
        stamp_netclass_floor_check(result, self.netclass_check or {})
        self.result = result

    def verify_drc(self):
        """Step 4: DRC before/after, the refill, and the SR-1229 verdict."""
        pcb, verify, cli, workdir = self.pcb, self.verify, self.cli, self.workdir
        pcb_out_tmp, cooperative_summary = self.pcb_out_tmp, self.cooperative_summary
        result = self.result
        # 4. DRC delta (before/after)
        if verify:
            # rules_from=pcb: grade the input board where it lives, under
            # whatever sits beside it. A user board with no .kicad_pro at all is
            # the user's own state, not staging we dropped — SR-1202 warns loudly
            # rather than refusing, so routing behaviour is unchanged.
            drc_before = cli.drc(pcb, report_path=workdir / "before.drc.json",
                                 schematic_parity=False, rules_from=pcb)
            # Refill the routed board's copper pours BEFORE the after-DRC.
            # kicad-cli DRC is zone-BLIND on an unfilled board: a poured plane
            # connects nothing until KiCad computes its (filled_polygon), so an
            # unrefilled count phantom-reports every plane-tied pad/via as an
            # unconnected_item (measured on max38641 4-layer: 7 unrouted unfilled
            # → 1 once refilled, the 6 phantoms being GND/VOUT pads the inner
            # planes already join). Refill also lands the fill on the SHIPPED
            # board (fab-ready). Guarded to a board that actually carries a
            # copper pour so a plane-less route stays byte-identical.
            # The refill must read the board's REAL design rules (rules_from=pcb):
            # the .kicad_dru (netclass-tuned / keep-out rules) is not beside
            # pcb_out_tmp, and filling at the default 0.2 mm rule voids sub-default
            # copper into fragments (RWL0009A 0.16 mm pad gaps). SR-1202 stages it.
            # The after-DRC reads rules_from=pcb too, so the .kicad_dru is staged
            # in as for the before-DRC (SR-2721: without it, FR's impedance-class
            # necks read drc_delta 0).
            # SR-2718: pours the route did not touch keep the input's fill.
            from silkrein.core.zone_fill_transplant import refill_and_drc
            drc_after, extra = refill_and_drc(
                cli, pcb_out_tmp, baseline=pcb, rules_from=pcb,
                drc_rules_from=pcb, report_path=workdir / "after.drc.json",
                before_report=drc_before.report, refill=_has_copper_pour(pcb_out_tmp))
            result.update(extra)
            # SR-1229: an honest verdict beside the delta. ``ok`` used to mean only
            # "the router ran"; a KRT sub-rule rescue that laid 0.127 mm tracks
            # under a 0.2 mm board minimum came back ``ok: true`` with
            # ``unconnected 0`` and 18 ``track_width`` errors an agent had to dig
            # out of ``drc_after`` (TPS62130 bare arm). Now: errors by type, the
            # errors this route ADDED, ``drc_clean``, and — when a cooperative
            # finish was adopted and added errors — ``ok: False`` with the reason.
            # SR-1903: ``drc_clean`` is the verdict; ``not_clean_reasons`` why it is
            # False. #683: a DRC that gave no report leaves it None, never clean.
            from .route_verdict import graded_result
            keys, verdict = graded_result(drc_before, drc_after, cooperative_summary)
            result.update(keys)
            if cooperative_summary is not None and verdict["adopted_with_violations"]:
                cooperative_summary["adopted_with_violations"] = verdict["adopted_with_violations"]
                result["ok"] = False
                result["reason"] = verdict["reason"]
            if verdict["warning"]:
                result.setdefault("warnings", []).append(verdict["warning"])

    def isolation_gate(self):
        """Step 4b: the SR-751 isolation gate, routed and pre-route."""
        pcb, isolation_rules = self.pcb, self.isolation_rules
        isolation_certified_barriers, cli = self.isolation_certified_barriers, self.cli
        workdir, si_aug, pcb_out_tmp = self.workdir, self.si_aug, self.pcb_out_tmp
        result = self.result
        # 4b. SR-751 — the isolation gate on the ROUTED board. Runs AFTER the
        # refill (a poured plane changes what copper is actually adjacent to
        # what) and against the board's own .kicad_dru, so it measures the
        # geometry that will ship rather than the geometry we asked for.
        # REFUSES: a routed board carrying an isolation-spacing violation must
        # not come back ok=True. This is the check SR-544 didn't get.
        if isolation_rules:
            from .isolation_dsn import check_routed_isolation
            # The rule text lives beside the INPUT board; stage it so DRC reads
            # the same rules the router was constrained by. SR-1202: the shared
            # context manager copies in whichever sidecars are missing and
            # removes exactly those again — the hand-rolled .kicad_dru dance.
            with board_design_rules(pcb_out_tmp, rules_from=pcb):
                iso_gate = check_routed_isolation(
                    pcb_out_tmp, cli=cli,
                    report_path=workdir / "isolation.drc.json",
                    certified_barriers=isolation_certified_barriers)
            # The SAME gate on the UNROUTED input, which is free (the geometry
            # is already there) and answers a question the post-route gate
            # cannot: was the board already in violation before the router
            # touched it? Measured on a real SR-751 route — an SOIC-8 opto whose
            # pad rows sit 1.94 mm apart under a 2.5 mm class-to-class rule had
            # all four of its connections left UNROUTED, because Freerouting
            # cannot legally attach to a pad that is already inside the other
            # domain's clearance. Without this the symptom is an unexplained
            # unconnected count; with it, the cause is named.
            iso_pre = check_routed_isolation(
                pcb, cli=cli, report_path=workdir / "isolation.pre.drc.json",
                certified_barriers=isolation_certified_barriers)
            result["isolation"] = {
                "dsn": (si_aug or {}).get("isolation"),
                "pre_route": iso_pre,
                "routed_gate": iso_gate,
            }
            pre_hits = iso_pre.get("violations") or []
            if pre_hits:
                result["isolation"]["pre_route_warning"] = (
                    f"{len(pre_hits)} isolation violation(s) existed on the "
                    f"board BEFORE routing — placement, not routing. "
                    f"Freerouting will not attach to a pad already inside the "
                    f"other domain's class-to-class clearance, so expect those "
                    f"nets to come back unrouted. If the offenders are a "
                    f"certified barrier's own terminals, pass "
                    f"certified_barriers= to record the component-certification "
                    f"exemption; otherwise fix the floorplan "
                    f"(authoring.isolation_layout.plan_isolation_regions) or "
                    f"cut a creepage slot.")
            if not iso_gate.get("ok", True):
                result["ok"] = False
                result["stage"] = ("isolation_gate" if iso_gate.get("checked", True)
                                   else "isolation_unchecked")
                result["reason"] = iso_gate.get("reason") or (
                    f"{iso_gate['counts']['violations']} isolation spacing "
                    f"violation(s) on the routed board — refusing to report a "
                    f"successful route. The autorouter honours the DSN "
                    f"class_class clearance but not the creepage path, and a "
                    f"poured plane or an SES-imported via can land inside the "
                    f"barrier after the fact. Fix the floorplan (see "
                    f"authoring.isolation_layout.plan_isolation_regions) or "
                    f"add a creepage slot; do not widen the rule.")

    def ship(self):
        """Copy the routed board and its .kicad_pro out of the temp dir."""
        pcb_out_final, pcb_out_tmp, result = self.pcb_out_final, self.pcb_out_tmp, self.result
        # Move output to its final location before the temp dir is wiped.
        if pcb_out_tmp.exists() and pcb_out_tmp != pcb_out_final:
            pcb_out_final.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(pcb_out_tmp, pcb_out_final)
            result["pcb_out"] = str(pcb_out_final)
            # Ship the project file alongside the routed board so a DRC the CALLER
            # runs on it reads the board's REAL design rules — not KiCad's defaults.
            # Without it, a board whose footprints need a sub-default clearance
            # (e.g. the RWL0009A VQFN-HR with 0.16 mm pad gaps under a 0.15 mm rule)
            # reports phantom clearance violations when DRC'd at the 0.2 mm default
            # — the "stochastic sub-µm routing tail" was this missing file, not the
            # router (the routed copper is reproducibly clean against its own rules).
            # SR-1864: what ships is the INPUT board's project file, byte for
            # byte, whenever it has one — not the working copy beside the routed
            # board, which pcbnew / kicad-cli re-save (and which a KRT finish
            # may have written to). A route written back beside its own input
            # (same stem) does not write the user's project file at all.
            pro_in = self.pcb.with_suffix(".kicad_pro")
            pro_tmp = pro_in if pro_in.exists() else pcb_out_tmp.with_suffix(".kicad_pro")
            if pro_tmp.exists():
                pro_final = pcb_out_final.with_suffix(".kicad_pro")
                if pro_final.resolve() != pro_in.resolve():
                    shutil.copy(pro_tmp, pro_final)
                result["pro_out"] = str(pro_final)
            from ._verify import ship_dru
            ship_dru(self.pcb, pcb_out_final, result)           # SR-2721
        # SR-2203: the DSN and SES live in the same temp dir — keep them too.
        keep_route_artifacts(result, pcb_out_final)



def default_routed_path(pcb: Path | str) -> Path:
    """Where a route with no ``out_pcb`` lands: ``<stem>.routed.kicad_pcb``
    beside the input board (SR-2168) — the default every routing tool shares."""
    pcb = Path(pcb).resolve()
    return pcb.with_name(f"{pcb.stem}.routed.kicad_pcb")


def keep_route_artifacts(result: dict, routed_pcb: Path | str) -> dict:
    """SR-2203 — copy a route's DSN and SES beside ``routed_pcb`` as
    ``<routed-stem>.dsn`` / ``<routed-stem>.ses`` and point ``result["dsn_path"]``
    / ``result["backend_result"]["ses_path"]`` at the copies.

    The router works in a per-call temp dir that is deleted before
    :func:`autoroute` returns, so the paths it hands back must be copied out
    first — the same move :func:`default_routed_path` made for the board
    (SR-2168). A path whose file does not exist (no SES on a timeout, or a source
    already gone) becomes ``None``: never a string naming a file that is not
    there. Keys the result does not carry are left absent. Mutates and returns
    ``result``."""
    routed = Path(routed_pcb)
    br = result.get("backend_result") if isinstance(result.get("backend_result"), dict) else None
    slots = [(result, "dsn_path", ".dsn")]
    if br is not None:
        slots.append((br, "ses_path", ".ses"))
    for holder, key, ext in slots:
        if key not in holder:
            continue
        src = Path(holder[key]) if holder[key] else None
        if src is None or not src.is_file():
            holder[key] = None
            continue
        dst = routed.with_suffix(ext)
        if src.resolve() != dst.resolve():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(src, dst)
        holder[key] = str(dst)
    return result


@reads_board_constraints   # #338: impedance / keep-out / isolation sets left None
def autoroute(
    pcb: Path | str,
    backend: DsnRouterBackend,
    options: Optional[dict] = None,
    out_pcb: Optional[Path | str] = None,
    timeout_s: float = 600.0,
    verify: bool = True,
    si_crosstalk_rules: Optional[Iterable] = None,
    si_keepout_areas: Optional[Iterable] = None,
    board_edge_clearance_mm: float | None = None,
    si_impedance_widths: Optional[Iterable] = None,
    isolation_rules: Iterable | None = None,
    isolation_certified_barriers: dict | None = None,
    board_keepouts: Iterable | None = None,
    fixed_wires: Optional[Iterable] = None,
    fixed_vias: Optional[Iterable] = None,
    stamp_fixed: bool = False,
    clearance_margin_um: float = 5.0,
    hole_clearance_um: float = 250.0,
    hole_to_hole_um: float | None = None,
    margin_fallback: bool = True,
    fanout_prepass: bool = False,
    fanout_options: Optional[dict] = None,
    cooperative: bool = False,
    route_nets: Optional[list[str]] = None,
    allow_plane_layer_routing: bool = False,
    confirm_pour_traces: bool | float = False,
) -> dict:
    """Run an autorouter end-to-end against ``pcb``.

    ``confirm_pour_traces`` (SR-2888, off; ``True`` | width mm): SR-2802's thin trace
    through each pour net of the shipped board, re-graded (:mod:`.pour_confirm_stage`).

    Plane layers (SR-1824, default: signals stay off them)
    ----------------------------------------------------
    An inner layer the board uses as a plane — its layer table says ``power``,
    or net-carrying zones outline at least half the Edge.Cuts bounding box
    (:mod:`plane_layers` states the rule) — is left out of every net class's
    Specctra ``use_layer`` in the DSN, so Freerouting routes on the remaining
    layers and the pour stays whole, while the plane's own net keeps its own
    layer so its pads can still tap it (SR-1906: ``(type power)`` made the plane
    unreachable); the cooperative KRT finish gets the same layers as
    FORBIDDEN. ``allow_plane_layer_routing=True`` restores the old behaviour
    (byte-identical DSN). ``result["plane_layers"]`` reports ``layers``,
    ``detail`` (reason / nets / coverage per layer), ``restricted`` and
    ``segments_added`` per plane layer. A board with no plane layer is
    byte-identical either way.

    - Exports DSN from ``pcb``
    - **(opt-in)** injects Phase-16 SI routing constraints into the DSN so the
      autorouter honours them up front (not just post-route DRC)
    - Calls ``backend.route(...)``
    - Imports the SES into a copy of ``pcb`` at ``out_pcb`` — by default
      ``<stem>.routed.kicad_pcb`` beside ``pcb`` (:func:`default_routed_path`,
      SR-2168), with the input's ``.kicad_pro`` copied beside it. Never a path
      inside the per-call temp dir: ``pcb_out`` exists when this returns.
    - Optionally runs DRC before + after and returns a delta

    Phase-16 SI steering (default-off byte-identical)
    -------------------------------------------------
    ``si_crosstalk_rules`` (:class:`analysis.layout_rules.CrosstalkRule` list)
    and ``si_keepout_areas`` (:class:`analysis.layout_rules.SwitcherKeepoutArea`
    list) are injected into the exported DSN — crosstalk pairs become Specctra
    ``class_class`` clearance rules, switcher keep-outs become ``(keepout …)``
    polygons — *before* the backend runs, so Freerouting routes inside the
    constraints the ``.kicad_dru`` would otherwise only catch afterwards. When
    **both** are ``None``/empty the DSN handed to the backend is byte-identical
    to today's. See :func:`dsn.augment_dsn_file`.

    ``si_impedance_widths`` (SR-544, :class:`analysis.layout_rules.ImpedanceWidthRule`
    list) becomes a single-net Specctra ``(class …)`` with ``(rule (width …))``
    per impedance-controlled net, so a declared 50 Ω net is routed at its
    declared width instead of ``default_track_width_mm``. Before this the
    impedance intent was consumed by the stackup solver and dropped, and the
    board still reported 0 DRC errors because no rule checked width against
    the intent.

    ``board_keepouts`` (SR-547) — the ``board_keepout_areas`` dicts ``build_pcb``
    returns for a spec's declared ``board.keepouts``. A keep-out whose
    ``allow_nets`` has a pad inside the region carries corridors
    (``allow_windows_mm``), and the blanket ``(keepout …)`` KiCad's exporter
    wrote is rewritten as the region minus those corridors. Without this the
    invited net is walled out of the region it must enter and Freerouting
    reports it unroutable (``RF_ANT`` → ``needs_placement``) even though a
    hand-drawn track there is DRC-clean — a DSN keep-out is net-blind in
    Freerouting 2.2.4 (``insert_obstacle`` takes no net array), so the exception
    has to be geometric. The ``.kicad_dru`` rule still bars every other net from
    the whole region, so enforcement is unchanged. Empty/omitted ⇒
    byte-identical DSN.

    Isolation spacing (SR-751; left ``None``, read off the board, #338)
    -------------------------------------------------------------------
    ``isolation_rules`` (:class:`dsn_si.IsolationClassRule`, typically from
    :func:`isolation_dsn.isolation_rules_from_project`) makes each isolation
    DOMAIN a Specctra class and each declared domain PAIR its own
    ``class_class`` clearance, so Freerouting keeps the derived 60601-1 spacing
    *while* it routes. SR-750's ``.kicad_dru`` alone only catches the breach
    afterwards, and Freerouting never reads a ``.kicad_dru``.

    Two refusals ride with it, because a safety distance that is silently
    dropped is the SR-544 defect in its most consequential form:

    * the augmented DSN is **read back off disk** and verified before the
      backend runs — a missing per-pair rule, or per-pair rules that collapsed
      into one global widest clearance (SR-702), raises instead of routing;
    * the ROUTED board is gated against its own ``iso_*`` ``.kicad_dru`` rules
      by stock ``kicad-cli pcb drc``. Any isolation violation flips
      ``result["ok"]`` to False with ``stage: "isolation_gate"`` and the
      violations attached; a board KiCad gave no answer on is
      ``isolation_unchecked``. A route that reports success while sitting on a
      creepage breach is worse than a failed route, because somebody ships it.

    ``isolation_certified_barriers`` (``{ref: certified_creepage_mm}``, from
    ``isolation_dsn.certified_barriers_from_spec``) is the one exemption: a
    netclass-conditioned rule necessarily also fires between a certified
    barrier component's OWN two terminals, a distance the component's
    certification governs rather than board copper. Omitted ⇒ strict, which is
    the safe default for a caller holding only a ``.kicad_pcb``. Exempted
    violations are reported under ``barrier_internal``, never dropped.

    ``result["isolation"]`` carries both verdicts either way, plus
    ``pre_route`` — the same gate run on the UNROUTED input. Freerouting will
    not attach to a pad already inside the other domain's class-to-class
    clearance, so a pre-existing violation predicts an unrouted net; naming it
    turns an unexplained unconnected count into a cause.

    Phase-17 D4 force path (default-off)
    ------------------------------------
    ``fixed_wires`` / ``fixed_vias`` (:class:`dsn_si.FixedWire` /
    :class:`dsn_si.FixedVia`, e.g. from
    ``recipes.generate_hot_loop_wiring``) are injected into the DSN ``(wiring …)``
    scope as ``(type fix)`` copper, so Freerouting keeps the recommended hot loop
    and routes the rest around it (verified: the router honours the fixed copper).
    Freerouting's SES echoes only the wires it *added*, so ``stamp_fixed=True``
    also stamps the fixed geometry onto the routed board as locked tracks/vias —
    otherwise the loop constrains the route but isn't on the final board. ⚠ The
    V1 straight-line hot-loop geometry is **not** guaranteed DRC-clean (it can
    short on dense parts); obstacle-aware hot-loop routing is the follow-up.

    Adaptive clearance margin (``margin_fallback``, default on)
    -----------------------------------------------------------
    The ``clearance_margin_um`` pad is load-bearing for routed⇒DRC-clean, but a
    non-zero pad can also tip Freerouting 2.2.4 into a non-terminating
    ``PolylineTrace.normalize`` loop / shape-tree failure on some geometry
    (bq25622 6-layer: routes at margin 0, hangs at margin 5 — deterministic).
    When the padded route fails to produce an SES and the pad was non-zero,
    ``margin_fallback`` retries ONCE at margin 0 (the FR-safe geometry) instead
    of hard-failing. The fallback fires only on failure, so a *successful* padded
    route is byte-identical to before. ``result["clearance_margin_um_used"]`` and
    ``result["margin_fallback_used"]`` record what happened. SR-2569: the retry
    gets only what is left of ``timeout_s``, and none after a run that timed
    out while completing passes; a run Freerouting stopped at its own
    ``job_timeout`` returns the board it had — ``timed_out`` / ``partial`` /
    ``budget_s`` on the result (see :mod:`.fr_budget`). SR-2700: every later stage —
    the fanout pre-pass, the cooperative KRT finish and its per-net fallback, the
    walled re-route, the short repair — gets only what is left of the same
    ``timeout_s`` (:mod:`.deadline`; the ledger is ``result["budget"]``), and a
    Freerouting job that cycled on a repeated score is re-run capped at its best
    pass (:mod:`.fr_pass_cap`, ``result["pass_cap"]``).

    Via hole-clearance guard (``hole_clearance_um``, default 250 = KiCad's board
    default) — SR-614: Freerouting's clearance model is copper-only, so a via
    padstack whose annular ring is thinner than ``hole_clearance − clearance``
    (the 0.30/0.15 wide-vip microvia: 75 µm ring vs a 100 µm shortfall) lets FR
    park its own vias/tracks legally-for-FR but inside KiCad's ``hole_clearance``
    (tps65263: 4 post-route errors, FR GND vias at exact class clearance from
    the locked VIN microvias). :func:`dsn.guard_dsn_via_hole_clearances`
    inflates such padstacks' DSN copper shapes so FR's standoff covers the hole
    rule. Boards with only standard-annulus vias (0.6/0.3) are byte-identical;
    ``board_edge_clearance_mm`` (SR-1051; conditional by default since SR-1981). The
    exported DSN carries no ``copper_edge_clearance`` — its ``(boundary …)`` is
    an obstacle at the ordinary net clearance, so Freerouting lays tracks and
    vias 0.15 mm from the edge and the board fails the 0.5 mm rule it is graded
    by (SR-1981: 3 of 6 agent-placed rp2040 boards). Three modes:

    * ``None`` (default) — route UNWALLED first, with the DSN this function has
      always sent. When that route ADDS ``copper_edge_clearance`` errors, the
      copper DRC names is first NUDGED off the edge (SR-2071,
      :mod:`edge_nudge`: a via centre or track end moved perpendicular to the
      edge until it clears the rule, connected ends with it; kept only when a
      fresh DRC shows fewer edge errors and nothing else worse). A board the
      nudge leaves clean is done after one route. Otherwise
      the board is routed a second time with its own rule walled off
      (:func:`edge_keepout.board_edge_rule_mm`: the project's
      ``min_copper_edge_clearance``, else KiCad's 0.5; none when the project
      sets the check to ``ignore``), and the walled result is kept only when it
      is strictly better on unconnected + DRC errors and has no
      ``shorting_items`` / ``tracks_crossing``
      (:func:`edge_keepout.walled_route_is_better`) than the first board,
      nudged or not. A board with no edge
      errors pays nothing and routes exactly as before. Needs ``verify=True``.
      Always-on was measured and rejected: the wall changes Freerouting's
      search, so boards that never needed it routed differently (one rp2040
      board 0 → 1 open, a toy gained a via).
    * a number — one route, walled at that value.
    * ``0`` — one route, never walled.

    The wall is ``(keepout …)`` rectangles on every copper layer of a
    rectangular outline, ``rule − router clearance`` wide because Freerouting
    adds its own clearance to a keep-out, with a window left at any pad already
    inside it. ``result["edge_keepout"]`` records ``path`` (``unwalled`` |
    ``unwalled+nudged`` | ``walled`` | either unwalled form + `` (walled
    re-route not better)`` | ``forced`` | ``off``), ``clearance_mm``,
    ``source``, ``applied``, ``reason``, ``unwalled_score`` / ``nudged_score``
    / ``walled_score`` (``{unconnected, drc_errors, total, by_type}``, default
    mode), ``nudge`` (``{tried, adopted, reason, moved, skipped}``),
    ``band_mm``, ``router_clearance_mm``, ``spared_pads``, ``n_areas``,
    ``outline_mm``. Any outline shape gets both (#491).

    **A short the router wrote (SR-2071).** Freerouting 2.2.4 can lay two nets
    across each other in its own ``.ses`` (seen behind a 0.5 mm edge band). On
    any path, a route that ADDS ``shorting_items`` / ``tracks_crossing`` has,
    with ``cooperative=True``, the nets DRC names ripped up and re-routed by
    the KRT finish, kept only when the short is gone and the board is strictly
    better (``result["short_repair"]``). A short that still ships is reported
    as ``result["router_self_short"]`` (``{added, nets, pairs}``) and as the
    FIRST entry of ``warnings``; ``drc_clean`` is False.

    ``hole_clearance_um=0`` disables. ``result["hole_clearance_guard"]`` records
    the inflation.

    K1 fanout-first pre-pass (default-off)
    --------------------------------------
    ``fanout_prepass=True`` runs KRT's dogbone fanout (``fanout_options`` →
    :func:`fanout_prepass.generate_fanout`) on the fine-pitch parts *before* the
    DSN export, escaping each pad to an inner-layer via on a short surface stub.
    The escape copper is injected into the DSN as ``(type fix)`` wiring (so FR
    keeps it and routes the *coarsened* board) and stamped onto the final routed
    board with its exact geometry. This attacks FR's measured weakness —
    fine-pitch escape — with KRT's measured strength (kit 121→184). With no
    fine-pitch parts (or KRT unavailable) the pre-pass is a no-op and the route is
    byte-identical to FR-only. The ``fanout`` key in the result carries the
    pre-pass summary. See ``design/krt_autorouter_strategy_2026-06-20.md`` (K1).

    Cooperative KRT finish (``cooperative``, default-off)
    ----------------------------------------------------
    ``cooperative=True`` augments the Freerouting route with a **KRT finish pass**:
    after FR routes (with all of the above — the margin pad, refill), KiCadRoutingTools
    routes FR's congestion-class residual while every existing track is locked
    immovable, then the better board is kept (tps59124 11→2, tps546c23 12→4 in the
    gallery). **Adoption is the fab-legal verdict (SR-1864), not the unconnected count
    alone**: both boards are refilled and graded against the INPUT board's rules
    files, and the finish is adopted iff it leaves fewer unconnected items AND has no
    DRC error the FR board lacks (per type). A finish that routes more but adds
    errors first has the offending closures, then the offending nets, put back to
    their FR copper and is graded again (:mod:`finish_adoption`, SR-1933); if it
    still adds errors the FR board ships. The
    finish never changes the rules files: what ships beside the routed board is the
    input's ``.kicad_pro``, byte for byte. Poured
    planes are auto-excluded from the KRT diagnosis (``route_nets=["*", "!<plane>"]``,
    overridable via ``route_nets``). Degrades to FR-only when the KRT submodule isn't
    built. Default-off so direct callers stay byte-identical; the MCP ``autoroute``
    tool + the fab path default it on. The ``cooperative`` key carries the summary.

    ``ok`` vs ``drc_clean`` (SR-1903)
    -------------------------------
    ``ok`` means the router ran and produced a board — nothing more. It is
    False only when a stage failed (no backend, DSN export, route, SES import)
    or the SR-751 isolation gate refused the board. The manufacturability
    verdict is ``drc_clean`` (with ``verify``): zero unconnected items AND zero
    DRC errors on the refilled routed board; ``not_clean_reasons`` lists why it
    is False. ``netclass_floor_check`` / ``warnings`` name any net class in the
    board's own ``.kicad_pro`` that sits below that project's design-rule
    minimums (:func:`route_verdict.netclass_floor_check`) — such a board routes
    sub-fab; the project file is never rewritten here. ``uncoupled_pairs`` + a
    warning name each pair of a differential net class this route laid as two
    ordinary nets (:mod:`.pair_notice`, #687).

    Returns a dict with ``ok``, ``backend_result``, ``pcb_out``,
    ``dsn_path`` (the DSN the backend routed, kept beside the routed board as
    ``<routed-stem>.dsn``; ``backend_result["ses_path"]`` is its SES, kept as
    ``<routed-stem>.ses`` — both exist when this returns, or are ``None``,
    SR-2203), ``dsn_si`` (the augmentation result when
    SI steering is active), ``clearance_margin_um_used`` /
    ``margin_fallback_used``, ``fanout`` (when the pre-pass ran), ``cooperative``
    (when the KRT finish ran), ``duplicate_copper_removed`` (tracks/vias the
    SES import or an adopted KRT board laid twice, kept once — SR-2105), and
    ``drc_delta`` if ``verify``.
    """
    deadline = _dl.Deadline(timeout_s)                       # SR-2700: one budget
    done = (pcb, _pcs.confirm_option(confirm_pour_traces), verify)    # SR-2888

    def _pass(edge_mm):
        return _AutoroutePass(pcb, backend, options, out_pcb, timeout_s, verify,
                              si_crosstalk_rules, si_keepout_areas, edge_mm,
                              si_impedance_widths, isolation_rules,
                              isolation_certified_barriers, board_keepouts, fixed_wires,
                              fixed_vias, stamp_fixed, clearance_margin_um, hole_clearance_um,
                              hole_to_hole_um, margin_fallback, fanout_prepass,
                              fanout_options, cooperative, route_nets,
                              allow_plane_layer_routing=allow_plane_layer_routing,
                              deadline=deadline)

    # An explicit value (or 0) is one route, as before SR-1981.
    if board_edge_clearance_mm is not None:
        p = _pass(board_edge_clearance_mm)
        with tempfile.TemporaryDirectory(prefix="kicad_mcp_autoroute_") as td:
            fail = _run_unshipped(p, Path(td))
            if fail is not None:
                return fail
            p.result["edge_keepout"]["path"] = (
                "forced" if p.result["edge_keepout"].get("clearance_mm") else "off")
            p.ship()
        return _flag_self_short(p.result, *done)

    # Default (SR-1981): route unwalled — the DSN main always sent — and only
    # when THAT route leaves copper_edge_clearance errors, route again with the
    # board's own rule walled off and keep the better of the two.
    from .edge_keepout import (
        board_edge_rule_mm,
        edge_route_score,
        resolve_edge_keepout,
    )
    rule_mm, rule_source = board_edge_rule_mm(pcb)
    first = _pass(0)
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_autoroute_") as td:
        fail = _run_unshipped(first, Path(td))
        if fail is not None:
            return fail
        info = {"clearance_mm": rule_mm, "source": rule_source, "applied": False,
                "path": "unwalled", "reason": None, "outline_mm": None, "n_areas": 0,
                "band_mm": None, "router_clearance_mm": None, "spared_pads": [],
                "unwalled_score": edge_route_score(first.result), "walled_score": None}
        first.result["edge_keepout"] = info
        edge_errors = (first.result.get("drc_errors_added_by_type") or {}).get(
            "copper_edge_clearance", 0)
        if not verify:
            info["reason"] = ("verify=False: the route was not graded, so the wall "
                              "was not tried; pass board_edge_clearance_mm to force it")
        elif not rule_mm:
            info["reason"] = f"no wall: {rule_source}"
        elif first.result.get("drc_errors_added_by_type") is None:
            info["reason"] = "the unwalled route could not be graded, so the wall was not tried"
        elif not edge_errors:
            info["reason"] = ("the unwalled route added no copper_edge_clearance "
                              "errors; no second route")
        elif first.result.get("timed_out"):                  # SR-2569: budget spent
            info["reason"] = (f"the unwalled route added {edge_errors} copper_edge_clearance "
                              "error(s), but it used the whole time budget; no second route")
        elif not (probe := resolve_edge_keepout(
                pcb, Path(first.dsn_path).read_text(), rule_mm)[1])["applied"]:
            info["reason"] = (
                f"the unwalled route added {edge_errors} copper_edge_clearance error(s), "
                f"but no wall can be built: {probe['reason']}")
        else:
            # SR-2071: before a second full route, move the offending copper off
            # the edge — DRC names it — and keep that if a fresh DRC says it is
            # strictly better. A board the nudge leaves clean routes once.
            nudge = _try_edge_nudge(first, rule_mm)
            info["nudge"] = nudge
            if nudge["adopted"]:
                first.result["edge_keepout"] = info
                info["path"] = "unwalled+nudged"
                info["nudged_score"] = edge_route_score(first.result)
            said = (f"the unwalled route added {edge_errors} copper_edge_clearance "
                    f"error(s); nudge: {nudge['reason']}")
            now = edge_route_score(first.result)
            if nudge["adopted"] and now and now["total"] == 0:
                info["reason"] = f"{said}; the board is clean, no second route"
            elif deadline.remaining() < _dl.STAGE_MIN_S:                # SR-2700
                info["reason"] = f"{said}; {deadline.spent_reason('the walled re-route')}"
            else:
                second = _walled_reroute(first, _pass(rule_mm), info, said, rule_mm,
                                         rule_source)
                if second is not None:
                    return _flag_self_short(second.result, *done)
        first.ship()
    return _flag_self_short(first.result, *done)


def _flag_self_short(result: dict, pcb=None, confirm=None, verify=True) -> dict:
    """SR-2071 — say it first when the board that ships carries a short the
    route added: ``result["router_self_short"]`` and the first warning. With
    ``confirm`` (SR-2888), SR-2802's confirming trace is laid and graded first."""
    _pcs.confirm_routed(result, pcb, confirm, regrade=verify)
    from .route_verdict import stamp_routed_track_widths  # #246: laid < its class
    stamp_routed_track_widths(result, pcb)
    from .pair_notice import stamp_uncoupled_pairs
    stamp_uncoupled_pairs(result, pcb)                       # #687: pairs, not coupled
    from .edge_nudge import self_short_report
    rep = self_short_report(result)
    if rep is not None:
        result["router_self_short"] = {k: rep[k] for k in ("added", "nets", "pairs")}
        result["warnings"] = [rep["warning"], *(result.get("warnings") or [])]
    return result


def _walled_reroute(first: _AutoroutePass, second: _AutoroutePass, info: dict, said: str,
                    rule_mm: float, rule_source: str) -> _AutoroutePass | None:
    """SR-1981's second route behind the edge band, judged against ``first`` (the
    unwalled route, nudged or not). Fills ``info``. Returns the walled pass,
    already shipped, when its board wins — else ``None`` and ``first`` stands."""
    from .edge_keepout import edge_route_score, walled_route_is_better
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_autoroute_") as td2:
        fail2 = _run_unshipped(second, Path(td2))
        if fail2 is not None:
            info["reason"] = (f"{said}; the walled re-route failed "
                              f"({fail2.get('stage') or fail2.get('reason')}) — unwalled kept")
            return None
        wall = second.result["edge_keepout"]
        info["walled_score"] = edge_route_score(second.result)
        info["walled"] = {k: wall.get(k) for k in (
            "applied", "reason", "band_mm", "router_clearance_mm",
            "spared_pads", "n_areas", "outline_mm", "unwalled_loops")}
        better, why = walled_route_is_better(first.result, second.result)
        info["reason"] = f"{said}; re-routed with the {rule_mm:g} mm rule walled off: {why}"
        if not better:
            info["path"] += " (walled re-route not better)"
            return None
        second.result["edge_keepout"] = {
            **wall, "source": rule_source, "path": "walled", "reason": info["reason"],
            "unwalled_score": info["unwalled_score"], "walled_score": info["walled_score"],
            **({"nudge": info["nudge"]} if "nudge" in info else {}),
            **({"nudged_score": info["nudged_score"]} if "nudged_score" in info else {})}
        second.ship()
        return second


def _try_short_repair(p: _AutoroutePass) -> dict | None:
    """SR-2071 — when the route ADDED ``shorting_items`` / ``tracks_crossing``
    (Freerouting 2.2.4 can write two nets across each other in its own
    ``.ses``), rip up the nets DRC names and let the KRT finish route them
    again over the rest of the board, locked. Kept only when a fresh DRC shows
    no added short and strictly fewer unconnected + errors; otherwise the
    routed board and ``p.result`` go back byte for byte.

    KRT, not Freerouting, because a Freerouting re-route of a mostly-routed
    board is not safe to ask for: on rp2040 ``tools_3`` with CC1 and
    USB_CONN_DM ripped up it threw ``NullPointerException`` in
    ``BasicBoard.normalize_traces`` three seconds in and then sat until the
    timeout (measured, twice 1200 s). The KRT finish closed both nets in 39 s:
    0 unconnected, 0 DRC errors, from 8 errors.

    Runs only with ``cooperative=True`` — that is the caller's consent to KRT
    copper. Returns ``result["short_repair"]`` (``{tried, adopted, nets,
    reason, …}``) or ``None`` when the route added no short."""
    from .edge_nudge import self_short_report
    result = p.result
    rep = self_short_report(result or {})
    if rep is None:
        return None
    out = {"tried": False, "adopted": False, "nets": rep["nets"], "added": rep["added"],
           "reason": None}
    result["short_repair"] = out
    board = getattr(p, "pcb_out_tmp", None)
    if not getattr(p, "cooperative", False):
        out["reason"] = "not tried — cooperative=False, so no KRT copper was asked for"
        return out
    if not rep["nets"] or board is None or not Path(board).exists():
        out["reason"] = "not tried — DRC names no net for the short"
        return out
    board = Path(board)
    ripped = _rip_up_shorted(p, board, rep["nets"], out)
    if ripped is None:
        return out
    repaired = _krt_reroute_ripped(p, board, ripped, out)
    if repaired is not None:
        _adopt_short_repair(p, board, repaired, rep, out)
    return out


def _rip_up_shorted(p: _AutoroutePass, board: Path, nets: list[str], out: dict) -> Path | None:
    """A copy of ``board`` without the copper of ``nets`` — or ``None``, with
    ``out["reason"]``, when there is nothing to rip up or the board the caller
    handed in already had copper on one of ``nets``. Asked by net, not by
    uuid: the SES import gives every unlocked track and via a fresh uuid, so
    the input board's copper on a routed board is not found by its uuid
    (SR-2092), and ripping a net up removes all of it wherever it now sits."""
    from .tools import copper_by_net, delete_tracks
    ripped = Path(p.workdir) / f"{board.stem}.ripped.kicad_pcb"
    rip = delete_tracks(board, ripped, nets=nets, verify=False)
    if not rip.get("ok") or not rip.get("total_removed"):
        out["reason"] = f"not tried — nothing to rip up ({rip.get('error') or 'no copper matched'})"
        return None
    try:
        given = Path(p.pcb).read_text()
    except OSError:
        given = ""
    kept = [u for u in rip.get("removed_uuids") or [] if u and u in given]
    had = {n: c for n, c in copper_by_net(given).items() if n in nets}
    if kept or had:
        n = len(kept) or sum(had.values())
        out["reason"] = (f"not tried — {n} track(s) of {sorted(had) or nets} were on the "
                         "board before routing; ripping the nets up would remove them")
        return None
    # The KRT finish lists the residual by DRC before it stages rules itself;
    # without the project file beside the copy that DRC runs at KiCad's
    # built-in defaults (SR-1202).
    from .cooperative import _copy_sidecars
    _copy_sidecars(Path(p.pcb), ripped)
    out["tried"] = True
    out["ripped_up"] = rip.get("removed_by_net")
    return ripped


def _krt_reroute_ripped(p: _AutoroutePass, board: Path, ripped: Path, out: dict) -> Path | None:
    """The KRT finish over ``ripped`` (everything else locked). The re-routed
    board, or ``None`` with ``out["reason"]``."""
    from .cooperative import krt_finish_residual, poured_plane_nets
    workdir = Path(p.workdir)
    rn = p.route_nets
    if rn is None:
        planes = poured_plane_nets(ripped)
        rn = (["*"] + [f"!{n}" for n in planes]) if planes else None
    fin = krt_finish_residual(
        ripped, out_pcb=workdir / f"{board.stem}.repaired.kicad_pcb", route_nets=rn,
        sidecar_src=p.pcb, cli=p.cli,
        timeout_s=_dl.start(p.timeout_s, getattr(p, "deadline", None)).grant(
            "short_repair", min_s=0.0),                                     # SR-2700
        **({"krt_options": {"allow_plane_layer_routing": True}}
           if p.allow_plane_layer_routing else {}))
    out["krt"] = {k: fin.get(k) for k in ("stage", "backend", "closed", "final_residual",
                                          "needs_placement", "reason")}
    if not (fin.get("finished") and Path(fin["pcb_out"]).exists()):
        out["reason"] = f"KRT did not re-route the nets ({fin.get('stage')}) — shorted board kept"
        return None
    return Path(fin["pcb_out"])


def _adopt_short_repair(p: _AutoroutePass, board: Path, repaired: Path, rep: dict,
                        out: dict) -> None:
    """Grade ``repaired`` in ``board``'s place; keep it only when no added short
    is left and unconnected + errors is strictly lower, else put ``board`` and
    ``p.result`` back."""
    from .edge_nudge import added_shorts
    result = p.result
    saved = board.read_bytes()
    shutil.copy(repaired, board)                  # the board only; rules files stay
    from .copper_dedupe import dedupe_copper_file
    had = getattr(p, "duplicate_copper_removed", 0)
    p.duplicate_copper_removed = had + dedupe_copper_file(board)   # SR-2105
    p.assemble()
    p.verify_drc()
    p.isolation_gate()
    was = int(result["unconnected_after"]) + sum(result["drc_errors_by_type"].values())
    now = (was if p.result.get("drc_unrun")         # not graded: never an improvement
           else int(p.result["unconnected_after"]) + sum(p.result["drc_errors_by_type"].values()))
    left = added_shorts(p.result)
    tail = p.result.get("drc_unrun") or (
        f"{result['unconnected_after']} unconnected + {result['drc_errors_by_type']} -> "
        f"{p.result['unconnected_after']} + {p.result['drc_errors_by_type']}")
    if left or now >= was or (result.get("ok") and not p.result.get("ok")):
        board.write_bytes(saved)
        p.result = result
        p.duplicate_copper_removed = had
        out["reason"] = f"re-routed by KRT, not kept ({tail})"
        return
    out["adopted"] = True
    out["reason"] = (f"the route shorted {' / '.join(' x '.join(pr) for pr in rep['pairs'])}; "
                     f"those nets were ripped up and re-routed by KRT ({tail})")
    p.result["short_repair"] = out
    p.result.setdefault("warnings", []).append(f"short repair: {out['reason']}")


def _try_edge_nudge(p: _AutoroutePass, rule_mm: float) -> dict:
    """SR-2071 — nudge the copper this route laid inside the edge clearance back
    out (:mod:`edge_nudge`), re-grade, and keep the nudged board only when it is
    strictly better. On refusal the routed board and ``p.result`` are put back
    byte for byte. Returns ``{tried, adopted, reason, moved, skipped}``."""
    from .edge_keepout import _is_axis_aligned_rect, board_rings, boundary_points_mm
    from .edge_nudge import (
        edge_offender_uuids,
        input_copper_uuids,
        nudge_is_better,
        nudge_off_edge,
    )
    out = {"tried": False, "adopted": False, "reason": None, "moved": [], "skipped": []}
    named = edge_offender_uuids(p.result.get("drc_after"))
    board = getattr(p, "pcb_out_tmp", None)
    if not named or board is None or not Path(board).exists():
        out["reason"] = "not tried — the DRC report names no copper to move"
        return out
    try:
        dsn = Path(p.dsn_path).read_text()
    except OSError:
        dsn = ""
    pts, rings = boundary_points_mm(dsn), board_rings(dsn)
    if len(rings) == 1 and _is_axis_aligned_rect(pts):
        rings = []                                  # one rectangle: clamped into it
    if not rings and not _is_axis_aligned_rect(pts):
        out["reason"] = "not tried — no usable outline in the DSN"
        return out
    board = Path(board)
    saved = board.read_bytes()
    try:
        given = Path(p.pcb).read_text()
    except OSError:
        given = ""
    # Only copper this route added: copper the input board already carried is
    # the user's, wherever it sits — found by geometry as well as uuid, since
    # the SES import hands unlocked copper fresh uuids (SR-2092).
    routed = saved.decode("utf-8")
    xs, ys = [q[0] for q in pts], [q[1] for q in pts]
    text, moved = nudge_off_edge(routed, named, (min(xs), min(ys), max(xs), max(ys)),
                                 rule_mm, protected=input_copper_uuids(routed, given), rings=rings)
    out["moved"], out["skipped"] = moved["moved"], moved["skipped"]
    if not moved["moved"]:
        out["reason"] = "not tried — no routed track or via named by the errors could be moved"
        return out
    out["tried"] = True
    before = p.result
    board.write_text(text, encoding="utf-8")
    p.assemble()
    p.verify_drc()
    p.isolation_gate()
    if "short_repair" in before:
        p.result["short_repair"] = before["short_repair"]
    keep, why = nudge_is_better(before, p.result)
    if keep and before.get("ok") and not p.result.get("ok"):
        keep, why = False, f"the nudged board was refused ({p.result.get('reason')})"
    if keep:
        out["adopted"] = True
        out["reason"] = f"moved {len(moved['moved'])} point(s) off the edge, kept ({why})"
        return out
    board.write_bytes(saved)
    p.result = before
    out["reason"] = f"moved {len(moved['moved'])} point(s), not kept: {why}"
    return out


def _run_unshipped(p: _AutoroutePass, workdir: Path) -> dict | None:
    """Every stage of one route except :meth:`_AutoroutePass.ship`. Returns the
    failure dict of the stage that failed, else ``None`` with ``p.result`` set
    and the routed board still inside ``workdir`` — so a caller comparing two
    routes writes ``out_pcb`` (which may be the input board) exactly once."""
    early = p.prepare()
    if early is not None:
        return early
    p.workdir = workdir
    fail = p.route()
    if fail is not None:
        return fail
    fail = p.import_routed()
    if fail is not None:
        return fail
    p.neck_repair()
    p.cooperative_finish()
    p.assemble()
    p.verify_drc()
    p.isolation_gate()
    _try_short_repair(p)
    return None


def _has_copper_pour(pcb_path: Path | str) -> bool:
    """``True`` iff the board carries a *copper* pour ``(zone …)`` on a real net.

    Two zone dialects must both be recognised:

    * our emitter / native pcbnew save → ``(net N)`` + ``(net_name "GND")``;
    * an SES-imported routed board → name-form ``(net "GND")`` and **no**
      ``(net_name …)`` at all (pcbnew drops the numeric net table on import).

    A keep-out rule area carries neither a non-empty quoted net nor a non-empty
    ``net_name`` (it's ``(net 0)`` / ``(name "…")``), so it's correctly excluded
    — refilling a keep-out-only / plane-less board is a no-op, keeping it
    byte-identical through the verify step. Cheap text scan; missing/unreadable
    file ⇒ ``False``."""
    import re
    try:
        text = Path(pcb_path).read_text()
    except Exception:
        return False
    for m in re.finditer(r"\(zone\b", text):
        window = text[m.start():m.start() + 400]
        nm = re.search(r'\(net_name\s+"([^"]+)"\)', window)
        if nm and nm.group(1).strip():
            return True
        # SES-imported name-form: (net "GND") with a non-empty quoted name.
        nf = re.search(r'\(net\s+"([^"]+)"\)', window)
        if nf and nf.group(1).strip():
            return True
    return False


def _errors_by_type(report: dict) -> dict[str, int]:
    """DRC ERROR counts by type; warnings and pad-only mask bridges (#186) excluded."""
    out: dict[str, int] = {}
    for v in (report.get("violations", []) if isinstance(report, dict) else []):
        if is_routing_error(v):
            t = str(v.get("type", "?"))
            out[t] = out.get(t, 0) + 1
    return dict(sorted(out.items()))


def drc_verdict(before: dict | None, after: dict | None, cooperative: dict | None) -> dict:
    """SR-1229 — the manufacturability verdict of a route, from its before/after DRC.

    Returns ``{"result": {...}, "adopted_with_violations": {...}|None, "reason", "warning"}``
    where ``result`` carries ``drc_errors_by_type`` (after), ``drc_errors_added_by_type``
    (after − before, positive only), ``unconnected_after`` and ``drc_clean``
    (0 errors AND 0 unconnected). ``adopted_with_violations`` is the added-errors
    dict when a cooperative (KRT) finish was adopted and the route added errors —
    the sub-rule rescue class — and is ``None`` otherwise. Pure; unit-tested.

    ``None`` for a report is a DRC that did not run (#683): with no ``after`` every
    result key is ``None``, with no ``before`` only ``drc_errors_added_by_type``."""
    if after is None:
        return {"result": dict.fromkeys(("drc_errors_by_type", "drc_errors_added_by_type",
                                         "unconnected_after", "drc_clean",
                                         "mask_bridge_pad_only")),
                "adopted_with_violations": None, "reason": None,
                "warning": "the routed board was not graded: its DRC gave no report"}
    b = _errors_by_type(before)
    a = _errors_by_type(after)
    added = (None if before is None
             else {t: a[t] - b.get(t, 0) for t in a if a[t] > b.get(t, 0)})
    unconnected = len(after.get("unconnected_items", [])) if isinstance(after, dict) else 0
    clean = (not a) and unconnected == 0
    adopted = bool(cooperative and cooperative.get("adopted"))
    # SR-1864: a summary that carries the finish's OWN added errors (graded against
    # the Freerouting board) is believed — errors Freerouting itself added are
    # not blamed on an adopted finish that added none. A summary without the key
    # keeps the SR-1229 reading (any added error is the adopted finish's).
    by_finish = (cooperative or {}).get("errors_added_by_type", added)
    adopted_bad = added if (adopted and added and by_finish) else None
    reason = warning = None
    if adopted_bad:
        rescued = (cooperative or {}).get("sub_rule_rescued") or []
        reason = ("cooperative finish adopted but it ADDED DRC errors "
                  f"{adopted_bad}" + (f" (sub-rule rescued nets: {rescued})" if rescued else "")
                  + " — the board is not fab-clean")
        warning = reason
    elif added:
        warning = f"route added DRC errors {added} — see drc_errors_added_by_type"
    elif before is None:
        warning = ("the input board's DRC gave no report, so which errors this route "
                   "added is unknown")
    return {"result": {"drc_errors_by_type": a, "drc_errors_added_by_type": added,
                       "unconnected_after": unconnected, "drc_clean": clean,
                       "mask_bridge_pad_only": pad_only_mask_bridges(after)},
            "adopted_with_violations": adopted_bad, "reason": reason, "warning": warning}
