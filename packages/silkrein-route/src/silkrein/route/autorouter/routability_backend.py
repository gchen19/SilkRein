"""KiCadRoutingToolsBackend: the KRT routing / planes / stitching front-ends.

Split out of :mod:`routability` (SR-1686); re-exported there.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from silkrein.core import drc_canon_shim as _drc_canon_shim

from .. import intent_krt as _intent_krt
from . import krt_bus as _krt_bus
from . import krt_deps as _krt_deps
from . import krt_hole_rule as _krt_hole_rule
from . import krt_impedance as _krt_impedance
from . import krt_net_args as _net_args
from . import krt_pth_layers
from . import krt_run as _krt_run
from . import krt_tools as _krt_tools
from .base import AutorouterResult, BackendCapabilities
from .routability_board_rules import (
    _DIFF_PAIR_GAP_MARGIN_MM,
    _KICAD_DEFAULT_DIFF_PAIR_GAP,
    _board_diff_pair_rules,
    _board_netclass_rules,
    _has_zones,
    _refill_zones_checked,
    _restore_project_rules,
    _snapshot_project_rules,
    _stage_project_file,
    hole_clearance_guard,
    hole_clearance_risk,
)
from .routability_krt_install import (
    _DEFAULT_KRT_DIR,
    _RUST_CORE_NAME,
    _find_krt_dir,
    _find_krt_python,
    _has_rust_core,
    _inrepo_krt,
    _krt_version,
    _resolve_script,
)
from .routability_regrade import shipped_stats
from .routability_summary import (
    _decode,
    _prune_int,
    _reconciled_summary,
    _sub_rule_rescued,
)

#: The layers a guide may be drawn on (#632). KRT moves a line drawn on copper to
#: the silkscreen, and one on Edge.Cuts would be board outline to it.
_GUIDE_LAYER = re.compile(r"User\.\d+|(?:Dwgs|Cmts|Eco[12])\.User")


def _checkpoint_stop_report(run: _krt_run.KrtRun, stop_at: float | None,
                            mode=None) -> dict | None:
    """SR-2566: when the stop file was due, when it was touched, whether KRT took
    it and wrote (``stopped``), the phase it stopped before, and how long the
    main pass took; SR-2731: the later deadline the main pass earned, if any
    (``extended_to_s``, the stop then due at ``stop_after_s``). None when no
    stop was asked for and the deadline never moved."""
    extended = getattr(run, "extended_to_s", None)
    if stop_at is None and run.stop_requested_s is None and extended is None:
        return None
    due = getattr(run, "stop_due_s", None)
    return {"mode": "main_pass" if mode == "main_pass" else "deadline",
            "stop_after_s": due if due is not None else stop_at,
            "requested_s": run.stop_requested_s,
            "stopped": run.stopped,
            "before": (run.progress.get("checkpoint_stop") or {}).get("before"),
            "main_pass_s": run.main_pass_s, "extended_to_s": extended}


class KiCadRoutingToolsBackend:
    """A first-class router plugin (``AutorouterBackend``): KRT routes
    ``.kicad_pcb`` natively — no DSN/SES round-trip. ``route_pcb`` exposes
    per-net routing, locked-copper respect, and guide corridors.

    **Which engine to prefer is a bench result, not a standing rule (SR-1456).**
    The June 2026 verdict — "KRT routes worse, never swap it in", BQ capstone
    FR 1/0 vs KRT 4/11 — was measured on KRT **0.15.11** and no longer holds.
    Re-measured 2026-09-05 on the same pre-route boards, KRT **0.22.0** under
    ``--escalation board`` is at parity on 6 of 7 golds and BEATS FR 2.2.4 on
    the hardest (bq25622: 1u/0e vs 3u/0e, 9.8 s vs 21 s). See
    ``design/routing_placement_strategy_2026-09-06.md``; the June numbers are
    history in ``design/autorouter_bench_krt_2026-06-12.md``.

    So: the production engine is whichever wins the bench on this board class,
    and KRT ≥ 0.22 under ``--escalation board`` is a first-class arm rather than
    a diagnostic-only one. ⚠ The escalation policy is load-bearing — under KRT's
    DEFAULT (``fab``) the same checkout descends below the project's own fab
    floors (SR-1455), so a run that is not held to ``board`` is not comparable.
    ``capabilities()`` still describes what each backend is good AT.
    """

    name = "kicad-routing-tools"

    def __init__(self, krt_dir: Optional[Path] = None,
                 python: Optional[str] = None):
        self.dir = Path(krt_dir) if krt_dir else _find_krt_dir()
        self.python = python or _find_krt_python(self.dir)
        self.version = _krt_version(self.dir)
        self._speaks_cache: dict[tuple[str, str], bool] = {}

    def script(self, name: str) -> Path | None:
        """Path of KRT script ``name`` in this checkout — flat or ``py_router``
        layout, upstream rename included (SR-1450) — or ``None``. SilkRein's own
        tools (:mod:`.krt_tools`) are the same files whatever the checkout has."""
        return _resolve_script(self.dir, name)

    def _tool_env(self) -> dict[str, str]:
        """This process's environment, plus the name of the checkout for SilkRein's
        own tools (#908), which live outside it."""
        return {**os.environ, **_krt_tools.tool_env(self.dir)}

    def _run_krt(self, cmd: list, timeout_s: float, pcb_out: Path,
                 rules_from: Path | None = None, options: dict | None = None):
        """Run a KRT script that routes ``pcb_out`` IN PLACE (a copy of the
        caller's board), with every ``F&B.Cu`` through-hole pad shown to KRT as
        the all-layer copper KiCad flashes it as, and put back afterwards (SR-1756,
        :mod:`.krt_pth_layers`). The count lands in ``self.pth_layers_normalized``
        for the caller's stats. Never used on a script that reads ``pcb_in``.
        A keep-out only some nets may enter is shut for KRT meanwhile, by the rules
        beside ``rules_from``, the caller's board (:mod:`~silkrein.core.keepout_zone_flags`).
        It has the hole clearance rule too; ``self.hole_rule`` says so (#1285)."""
        with self._hole_rule(pcb_out, rules_from or pcb_out, options) as self.hole_rule, \
                krt_pth_layers.as_krt_reads_it(pcb_out, rules_from) as self.pth_layers_normalized:
            # SR-2692: KRT's oracle reads kicad-cli's DRC through a wrapper that
            # gives every open canonical anchors, so its copper is repeatable.
            env = {**self._tool_env(), **_drc_canon_shim.shim_env()}
            return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                  timeout=timeout_s, cwd=str(self.dir), env=env)

    def _hole_rule(self, pcb_out: Path, rules_from: Path, options: dict | None,
                   guard: dict | None = None):
        """The board's hole clearance as a rule, the form KRT holds between a via and a track
        (:mod:`.krt_hole_rule`), for the length of one run. The hole guard does it by a wider
        clearance; the two together add nothing."""
        return _krt_hole_rule.held(
            pcb_out, rules_from, off=_krt_hole_rule.off_because(options, guard),
            reads_rules=_krt_hole_rule.reads_hole_rules(self.script("route.py")))

    def _run_krt_streamed(self, cmd: list, timeout_s: float, pcb_out: Path,
                          rules_from: Path | None = None,
                          env_extra: dict | None = None,
                          **stop_kw) -> _krt_run.KrtRun:
        """:meth:`_run_krt` for ``route.py`` (SR-2186): stdout streamed and read
        live, the board checkpointed at every write KRT reports, and on the
        deadline the last checkpoint put back at ``pcb_out`` instead of
        nothing. ``env_extra`` sets KRT's own env knobs for this run only;
        ``stop_kw`` (``stop_after_s`` / ``stop_on_main_pass``) asks KRT to stop
        and write (SR-2566).
        Same PTH normalize/restore and shut keep-outs as :meth:`_run_krt`."""
        with krt_pth_layers.as_krt_reads_it(pcb_out, rules_from) as self.pth_layers_normalized:
            env_extra = {**_drc_canon_shim.shim_env(), **(env_extra or {})}   # SR-2692
            return _krt_run.run_streamed(cmd, timeout_s=timeout_s, pcb_out=pcb_out,
                                         cwd=str(self.dir), env_extra=env_extra,
                                         **stop_kw)

    def _post_route_stitch(self, pcb_out: Path, timeout_s: float,
                           options: dict | None = None) -> dict:
        """SR-1609: ``route_pcb(options={"stitch_planes": True})``. Runs
        :meth:`stitch_planes` on the routed board in place; a failed stitch keeps
        the routed board and says why. What the route's ``options`` say of the hole
        clearance rule holds here too."""
        tmp = pcb_out.with_name(pcb_out.stem + ".stitched.kicad_pcb")
        said = {k: v for k, v in (options or {}).items() if k == _krt_hole_rule.KEY}
        res = self.stitch_planes(pcb_out, tmp, options=said, timeout_s=timeout_s)
        if res.ok and tmp.exists():
            shutil.move(str(tmp), str(pcb_out))
        return {"ok": bool(res.ok), "reason": res.reason,
                **{k: v for k, v in (res.stats or {}).items() if k != "summary"}}

    def _script_speaks(self, script: str, token: str) -> bool:
        """Whether the resolved checkout's ``script`` source mentions
        ``token`` — the shared capability sniffer for KRT CLI drift across
        versions (a retired/unknown flag is an argparse hard error, so
        version-sensitive emission checks here first). Scans the script once
        per (script, token), cached; a missing script reads as ``False``
        (old checkout), as does an unresolved checkout (``self.dir is None``
        — ``available()`` is what reports that, this must not raise).

        On a ``py_router`` checkout a flag may be declared in a sibling
        CLI-args module (upstream ≥ 0.22 keeps ``--escalation`` /
        ``--fab-tier`` in one shared parser), so a ``--flag`` token missing
        from the script itself is looked for in that directory's modules."""
        key = (script, token)
        cache = getattr(self, "_speaks_cache", None)
        if cache is None:                      # a backend built without __init__
            cache = self._speaks_cache = {}
        if key not in cache:
            path = self.script(script)
            try:
                txt = "" if path is None else path.read_text(errors="replace")
            except OSError:
                txt = ""
            found = token in txt
            if (not found and path is not None and token.startswith("--")
                    and path.parent != self.dir):
                for sib in path.parent.glob("*.py"):
                    try:
                        if token in sib.read_text(errors="replace"):
                            found = True
                            break
                    except OSError:
                        continue
            cache[key] = found
        return cache[key]

    def speaks_escalation(self) -> bool:
        """KRT ≥ 0.22 reads the board's net classes from the sibling
        ``.kicad_pro`` and takes ``--escalation {off,board,fab}``; ``board``
        holds every descent to ``rules.min_*`` — what KiCad's DRC accepts.
        Under its DEFAULT (``fab``) the same checkout laid 0.089 mm necks and
        0.15 mm drills on bq25622 and reported ``failed: 0`` against 23 DRC
        errors (SR-1450)."""
        return self._script_speaks("route.py", "--escalation")

    def _escalation_flags(self, options: dict) -> list[str]:
        if not self.speaks_escalation():
            return []
        return ["--escalation", str(options.get("escalation", "board"))]

    def _project_writeback_flags(self, script: str, options: dict) -> list[str]:
        """Stop ``script`` rewriting the output's ``.kicad_pro`` (SR-1108).

        ``options["relax_drc_settings"]`` (default ``False``) opts back IN to
        KRT's behaviour, for the caller who genuinely wants KiCad's Board Setup
        lowered to the routed floors. It is deliberately not reachable from the
        MCP tool surface: a rewritten grading floor must be something a caller
        asks for in code, never something a route does on the way past. When it
        is on, the result's ``design_rules_preserved`` comes back False.

        The flag string itself lives in KRT's shared ``add_drc_fix_args``, so
        what tells us THIS script consumes it is the attribute it reads —
        ``args.no_fix_drc_settings``. Sniffed rather than assumed because
        v0.15.11 ships no ``fix_kicad_drc_settings.py`` at all and an unknown
        flag is an argparse hard error; :func:`_restore_project_rules` is what
        covers that checkout.
        """
        if options.get("relax_drc_settings"):
            return []
        return (["--no-fix-drc-settings"]
                if self._script_speaks(script, "no_fix_drc_settings") else [])

    def _plane_layer_flags(self, pcb: Path, options: dict) -> tuple[dict, list[str], str | None]:
        """SR-1824 — ``(info, flags, why_not)`` keeping KRT's track copper off the
        board's plane layers (:mod:`.plane_layers` states the rule).

        ``flags`` is ``--layers <all copper> --layer-costs …`` with ``-1``
        (KRT's FORBIDDEN: obstacle-only, through-vias may span it) on each
        plane layer; empty when the board has no plane layer, when the caller
        passed ``allow_plane_layer_routing``, or when this checkout has no
        ``--layer-costs`` (``why_not`` then says so, and the result reports
        ``restricted: False``)."""
        from . import plane_layers as _pl
        info = _pl.detect_plane_layers(pcb)
        if not info["layers"] or options.get("allow_plane_layer_routing"):
            return info, [], None
        if not self._script_speaks("route.py", "--layer-costs"):
            return info, [], (f"KRT {self.version} has no --layer-costs, so plane layers "
                              "cannot be forbidden (needs the pinned submodule)")
        return info, _pl.krt_layer_flags(info), None

    def _guide_refusal(self, options: dict) -> str | None:
        """Why ``options["guide_corridor"]`` cannot be served, or ``None`` (#632)."""
        guide = options.get("guide_corridor")
        if not guide:
            return None
        if len(guide) < 2:
            return "guide_corridor needs at least 2 (x, y) points"
        layer = options.get("guide_corridor_layer", "User.1")
        if not _GUIDE_LAYER.fullmatch(layer):
            return (f"guide_corridor_layer {layer!r} is not a drawing layer: it names the "
                    "layer the guide is DRAWN on (User.1 and up), not one to route on")
        if self._script_speaks("route.py", "--guide-corridor"):
            return None
        return (f"{self.dir}/route.py has no --guide-corridor flag — this KRT "
                f"checkout ({self.version}) predates guide corridors; update the "
                "submodule or drop options['guide_corridor'].")

    @staticmethod
    def _draw_guide(pcb_out: Path, options: dict) -> list[str]:
        """Draw ``options["guide_corridor"]`` on the board KRT is about to route and
        return the flags that make KRT follow it (#632: the line was drawn and
        the flags never sent, so KRT ignored it)."""
        if not options.get("guide_corridor"):
            return []
        from .residual_route import add_guide_corridor
        layer = options.get("guide_corridor_layer", "User.1")
        add_guide_corridor(pcb_out, options["guide_corridor"], layer=layer)
        flags = ["--guide-corridor", "--guide-corridor-layer", layer]
        if options.get("guide_corridor_spacing") is not None:
            flags += ["--guide-corridor-spacing", str(options["guide_corridor_spacing"])]
        return flags

    @staticmethod
    def _erase_guide(pcb_out: Path, options: dict) -> dict:
        """Take the drawn guide back off the board, routed or not: it steered the
        run, it is not part of the design. ``{}`` when there was none."""
        if not options.get("guide_corridor") or not pcb_out.exists():
            return {}
        from .residual_route import erase_guide_corridor
        layer = options.get("guide_corridor_layer", "User.1")
        gone = erase_guide_corridor(pcb_out, options["guide_corridor"], layer)
        return {"guide_corridor": {"layer": layer, "lines_erased": gone,
                                   "points": len(options["guide_corridor"])}}

    def _supports_polarity_swap_nets(self) -> bool:
        """Whether this KRT speaks the 0.18.x polarity CLI.

        The diff-pair polarity control drifted: 0.15.x had ``--no-fix-polarity``
        (P/N swaps default ON, flag disables); 0.18.x replaced it with opt-in
        ``--polarity-swap-nets PATTERN`` (swaps default OFF). Passing the old
        flag to a new KRT is an ``unrecognized arguments`` hard error, so we
        detect which the resolved checkout accepts and map ``fix_polarity``
        accordingly."""
        return self._script_speaks("route_diff.py", "--polarity-swap-nets")

    def available(self) -> tuple[bool, str]:
        if self.dir is None or not self.dir.exists():
            return (False, (
                "KiCadRoutingTools checkout not found. Clone "
                "github.com/drandyhaas/KiCadRoutingTools and set "
                "KICAD_ROUTING_TOOLS_DIR (default: ~/.local/opt/KiCadRoutingTools)."
            ))
        why = self._unavailable_reason()
        if why is None:
            return (True, "")
        sub = _inrepo_krt()
        try:
            is_pin = sub is not None and self.dir.resolve() == sub.resolve()
        except OSError:
            is_pin = False
        if is_pin and not os.environ.get("KICAD_ROUTING_TOOLS_DIR"):
            # SR-1567 item 1: the pinned submodule is not provisioned, and we
            # deliberately do NOT fall back to ~/.local/opt — say how to get
            # the pin, and how to opt in to another checkout on purpose.
            why = (
                f"the pinned KRT submodule is not provisioned: {why} Provision "
                "it with one command from the checkout root (~10 s with "
                "a warm cache): `kicad_mcp/.venv/bin/python "
                ".github/provision_krt.py`. There is no silent fallback to "
                f"{_DEFAULT_KRT_DIR} — to use another checkout on "
                "purpose, set KICAD_ROUTING_TOOLS_DIR (and "
                "KICAD_ROUTING_TOOLS_PYTHON).")
        return (False, why)

    def _unavailable_reason(self) -> str | None:
        if self.script("route.py") is None:
            return (f"{self.dir}: no route.py (flat) or py_router/route.py "
                    "(newer upstream) — not a KRT checkout.")
        if not _has_rust_core(self.dir):
            return (
                f"KRT rust core not built ({self.dir}/rust_router/{_RUST_CORE_NAME} "
                "missing). Run `python build_router.py` in the checkout (downloads "
                "a prebuilt binary; no Rust toolchain needed)."
            )
        if self.python is None:
            return (
                "No Python interpreter with KRT's deps found. Create a venv with "
                "numpy/scipy/shapely in the checkout's .venv, or set "
                "KICAD_ROUTING_TOOLS_PYTHON."
            )
        # SR-1615: an interpreter that exists is not one KRT can start under.
        # Called through the module so a patch of ``krt_deps._krt_deps_problem``
        # is the one binding every caller sees.
        return _krt_deps._krt_deps_problem(self.python, cwd=self.dir) or None

    def capabilities(self) -> BackendCapabilities:
        # route_pcb wraps KRT's single-ended/multipoint route.py: per-net,
        # locked-copper aware, guide corridors, and the diagnose surface.
        # route_diff_pairs wraps KRT's route_diff.py (SR-310 lane 1).
        # teardrops: KRT 0.18.2's --add-teardrops pass-through (SR-411 lane 1).
        # plane_stitch: route_planes / repair_planes / stitch_planes wrap
        # KRT's plane entry points (SR-411 lane 2).
        # bus_routing / ac_couple_match / orphan_stub_prune: SR-411 lanes 3-5.
        # The first two are sniffed, not assumed — unlike the lanes above they
        # can be absent from an older env-pointed KICAD_ROUTING_TOOLS_DIR, and
        # a capability the checkout cannot serve must not advertise True. The
        # prune is SilkRein's own tool (#908).
        return BackendCapabilities(
            native_format="kicad_pcb", full_board=True, per_net=True,
            guide_corridor=self._script_speaks("route.py", "--guide-corridor"),
            diff_pair=True, plane_stitch=True,
            diagnose=True, respects_locked=True, teardrops=True,
            bus_routing=_krt_bus.serves_bus(self, "route.py"),
            ac_couple_match=self._script_speaks(
                "route_diff.py", "--ac-couple-match"),
            orphan_stub_prune=True)

    def route_pcb(
        self,
        pcb_in: Path,
        pcb_out: Path,
        *,
        nets: Optional[list] = None,
        locked_nets: Optional[list] = None,
        options: Optional[dict] = None,
        timeout_s: float = 600.0,
    ) -> AutorouterResult:
        """Route ``pcb_in`` → ``pcb_out`` natively with KRT.

        ``nets`` — KRT net patterns to route (fnmatch; ``!`` excludes); None ⇒
        all. ``locked_nets`` — when truthy, pins **all** existing copper except
        the nets in ``nets`` as immovable obstacles before routing (the
        cooperative finish-pass: lock Freerouting's whole output, then let KRT
        route only the residual around it). ``options``: ``grid_step`` (0.05),
        ``max_ripup`` (8),
        ``clearance``/``track_width`` (else auto-read from the board's Default
        netclass), ``guide_corridor`` (list of (x,y) mm points: a line the routed
        nets follow between their pads) + ``guide_corridor_layer`` ("User.1")
        + ``guide_corridor_spacing`` (mm between waypoints; default: the points
        given). A guide steers EVERY net of the run, so give ``nets`` too; it is
        best effort (KRT skips a waypoint it cannot reach), a line already on
        that layer steers as well, and the drawn guide is taken off the
        routed board again (#632).

        SI / power options (SR-310 lane 2, all optional):
        ``impedance`` (target single-ended Z0 in Ω → per-layer width from the
        board stackup, overrides ``track_width``); ``length_match_groups``
        (list of pattern lists — each group is meander-matched after routing;
        ``[["auto"]]`` = KRT's DDR4 auto-grouping) with
        ``length_match_tolerance`` (mm, 0.1) + ``meander_amplitude`` (mm, 1.0);
        ``time_matching`` (match propagation time using per-layer εeff, with
        ``time_match_tolerance`` in ps, 1.0); ``power_nets`` (glob patterns) +
        ``power_net_widths`` (mm, one per pattern) for wide power routing with
        automatic pad-entry neck-down — ``neckdown_length`` (mm, 2.5),
        ``neckdown_taper_length`` (mm, 0.5), ``power_tap_neckdown`` (True;
        False disables the neck-down retry of failed wide taps).

        Finish options (SR-411, KRT 0.18.2+): ``add_teardrops`` (False;
        add teardrop settings to all pads in the output board),
        ``board_edge_clearance`` (mm; minimum copper-to-board-edge clearance —
        when omitted KRT reads the board's own ``min_copper_edge_clearance``
        constraint, so pass this only to override the board's rule), and
        ``stitch_planes`` (False; after routing, via-stitch each net's pads to
        its EXISTING copper pours — the same pass as :meth:`stitch_planes`,
        run inline with route.py's resolved geometry).

        ``hole_clearance_rule`` (True unless ``krt_hole_rule.off_because``; #1018): while
        KRT runs, the rules file beside its copy holds the board's ``min_hole_clearance``
        as a rule, the form KRT holds (:mod:`.krt_hole_rule`). ``stats`` say if it did.

        Returns the routed board in ``pcb_out`` with routed/failed-net stats;
        routing-only (no DRC).

        **The board's design rules are never rewritten (SR-1108).** KRT ends a
        run by lowering the OUTPUT board's sibling ``.kicad_pro`` — constraint
        floors, Default and non-Default net classes, and eight DRC categories
        demoted to ``ignore`` — to whatever the run actually laid, so the
        result grades clean against a floor the run itself moved. This method
        suppresses that and puts the file back if a checkout does it anyway;
        ``options["relax_drc_settings"]=True`` opts back in, deliberately and
        visibly. Rules-integrity stats ride with every result:

        * ``design_rules_preserved`` — False only when the caller relaxed;
        * ``design_rules_rewritten`` — True when KRT wrote the file anyway
          and we restored it (an old checkout, or one ignoring the flag);
        * ``sub_rule_rescued`` — nets KRT's per-net rescue connected only by
          dropping below the run's geometry. That copper is real and stays on
          the board; with the writeback gone, the board's own DRC will flag it,
          which is the point. Accept or re-place, but decide knowingly;
        * ``min_clearance_used`` — the tightest clearance any step laid.
        """
        avail, reason = self.available()
        if not avail:
            return AutorouterResult(ok=False, backend=self.name, reason=reason)
        options = options or {}
        pcb_in, pcb_out = Path(pcb_in), Path(pcb_out)
        # Validate BEFORE the copy lands at pcb_out: an early ok=False must not
        # leave an unrouted board at the caller's output path (downstream steps
        # gate on the file's existence). Both mismatch directions are errors —
        # widths without nets would otherwise be silently dropped.
        power_nets = list(options.get("power_nets") or [])
        power_widths = list(options.get("power_net_widths") or [])
        if bool(power_nets) != bool(power_widths) \
                or len(power_nets) != len(power_widths):
            return AutorouterResult(
                ok=False, backend=self.name,
                reason=f"power_nets ({len(power_nets)}) and power_net_widths "
                       f"({len(power_widths)}) must pair one-to-one")
        # SR-411 lane 3: refuse bus routing on a checkout that cannot do it, with a
        # named reason. Without this the opt-in flag reaches argparse as an
        # `unrecognized arguments` hard error surfaced in ``reason`` — the
        # version-guard gap the lane-1 review flagged.
        # #632: and a guide corridor, likewise.
        if (why := _krt_bus.bus_refusal(self, options, "route.py")
                or self._guide_refusal(options)) is not None:
            return AutorouterResult(ok=False, backend=self.name, reason=why)
        pcb_out.parent.mkdir(parents=True, exist_ok=True)
        # Edits (locks, corridor) + the route all happen on a copy at pcb_out,
        # routed in place; pcb_in is never touched.
        shutil.copy(pcb_in, pcb_out)
        _stage_project_file(pcb_in, pcb_out)

        router_locks: set[str] = set()
        if locked_nets is not None:
            from .residual_route import lock_for_router
            router_locks = lock_for_router(pcb_out, exclude_nets=nets)  # route nets stay free
        guide_flags = self._draw_guide(pcb_out, options)

        clearance = options.get("clearance")
        track_width = options.get("track_width")
        # A checkout that speaks --escalation (≥ 0.22) reads EVERY net class
        # from the sibling .kicad_pro itself; hand-feeding it the Default
        # class would cap the others (SR-1450). Older checkouts need the values.
        if (clearance is None or track_width is None) and not self.speaks_escalation():
            auto_c, auto_t = _board_netclass_rules(pcb_in)
            clearance = clearance if clearance is not None else auto_c
            track_width = track_width if track_width is not None else auto_t

        cmd = [self.python, str(self.script("route.py")), str(pcb_out),
               "--overwrite", "--verbose",
               "--grid-step", str(options.get("grid_step", 0.05)),
               "--max-ripup", str(options.get("max_ripup", 8))]
        if clearance is not None:
            cmd += ["--clearance", str(clearance)]
        if track_width is not None:
            cmd += ["--track-width", str(track_width)]
        if options.get("impedance") is not None:
            cmd += ["--impedance", str(options["impedance"])]
        if power_nets:
            cmd += ["--power-nets", *_net_args.patterns(power_nets),
                    "--power-nets-widths", *(str(w) for w in power_widths)]
            if options.get("power_tap_neckdown", True) is False:
                cmd += ["--no-power-tap-neckdown"]
            if options.get("neckdown_length") is not None:
                cmd += ["--neckdown-length", str(options["neckdown_length"])]
            if options.get("neckdown_taper_length") is not None:
                cmd += ["--neckdown-taper-length",
                        str(options["neckdown_taper_length"])]
        for grp in options.get("length_match_groups") or []:
            cmd += ["--length-match-group", *_net_args.patterns(grp)]
        if options.get("length_match_groups"):
            if options.get("length_match_tolerance") is not None:
                cmd += ["--length-match-tolerance",
                        str(options["length_match_tolerance"])]
            if options.get("meander_amplitude") is not None:
                cmd += ["--meander-amplitude", str(options["meander_amplitude"])]
            if options.get("time_matching"):
                cmd += ["--time-matching"]
                if options.get("time_match_tolerance") is not None:
                    cmd += ["--time-match-tolerance",
                            str(options["time_match_tolerance"])]
        # SR-411 lane 1 (KRT 0.18.2+): both omitted by default — KRT then falls
        # back to the board's own min_copper_edge_clearance (edge) / no
        # teardrops, keeping the baseline invocation byte-identical.
        if options.get("board_edge_clearance") is not None:
            cmd += ["--board-edge-clearance",
                    str(options["board_edge_clearance"])]
        if options.get("add_teardrops"):
            cmd += ["--add-teardrops"]
        cmd += _krt_bus.bus_flags(options) + guide_flags
        cmd += self._project_writeback_flags("route.py", options)
        cmd += self._escalation_flags(options)
        # SR-1824: signal tracks stay off the board's plane layers unless the
        # caller opts in — KRT's FORBIDDEN layer cost (-1).
        plane_info, plane_flags, plane_why = self._plane_layer_flags(pcb_in, options)
        cmd += plane_flags
        # SR-1455: KiCad's copper-to-hole rule by a per-net clearance at (hole_clearance −
        # ring floor + grid). Opt-in; without it a run has the rule below (#1018).
        guard: dict | None = None
        if (options.get("hole_clearance_guard", False)
                and self._script_speaks("route.py", "--net-clearances")):
            guard = hole_clearance_guard(
                pcb_in, pcb_out.parent, grid_step=float(options.get("grid_step", 0.05)),
                class_clearance=clearance)
            if guard["applied"]:
                cmd += ["--net-clearances", guard["clearance_file"],
                        "--clearance", str(guard["needed"])]
        # #220: a route_with_intent call's KRT fields (soft costs, order, via cost).
        ik = _intent_krt.krt_route_args(pcb_out, nets, lambda f: self._script_speaks("route.py", f))
        cmd += ik["flags"] if ik else []
        run_nets = ik["nets"] if ik and ik["nets"] is not None else nets
        if run_nets:
            cmd += ["--nets", *_net_args.names(run_nets)]

        # SR-1108: the rules the caller wrote are the rules the result is
        # graded against. Snapshot before, restore after — unless the caller
        # explicitly asked for KRT's writeback, in which case the guard stands
        # down and the result says so. See _restore_project_rules.
        guard_rules = not options.get("relax_drc_settings")
        pro_before = _snapshot_project_rules(pcb_out) if guard_rules else None
        # SR-2186: KRT's own env knobs for this run (``options["krt_env"]``) —
        # how ``engines.route_krt``'s timeout fallback turns the rescue off.
        krt_env = {**(ik["env"] if ik else {}),
                   **{str(k): str(v) for k, v in (options.get("krt_env") or {}).items()}}
        # SR-2566: ``options["checkpoint_stop"]`` — touch KRT's stop file a grace
        # before the deadline, so a run past its main pass writes the board it
        # has instead of being killed with it in memory; ``"main_pass"`` also
        # touches it the moment the main pass is over.
        stop_mode = options.get("checkpoint_stop")
        stop_at = _krt_run.stop_after_s(timeout_s) if stop_mode else None
        stop_kw: dict = {"stop_after_s": stop_at} if stop_at is not None else {}
        if stop_mode == "main_pass":
            stop_kw["stop_on_main_pass"] = True
        if options.get("extend_budget"):     # SR-2731: more time for a quick main pass
            stop_kw["extend_budget"] = dict(options["extend_budget"])
        with self._hole_rule(pcb_out, pcb_in, options, guard) as hole_rule:        # #1018
            run = self._run_krt_streamed(cmd, timeout_s, pcb_out, rules_from=pcb_in,
                                         env_extra=krt_env, **stop_kw)
        guide_stats = self._erase_guide(pcb_out, options)     # #632: whatever came of the run
        if run.timed_out and not run.restored_checkpoint:
            if guard_rules:
                _restore_project_rules(pcb_in, pcb_out, pro_before)
            return AutorouterResult(
                ok=False, backend=self.name, pcb_out=pcb_out,
                reason=(f"KRT timed out after {run.budget_s or timeout_s}s with no board written "
                        f"({_krt_run.describe_progress(run.progress)})"),
                log=run.stdout[-2000:],
                stats={"timed_out": True, "partial": False, "hole_clearance_rule": hole_rule,
                       "krt_progress": run.progress, "krt_env": krt_env or None,
                       "route_secs": run.seconds,
                       "checkpoint_stop": _checkpoint_stop_report(run, stop_at,
                                                                  stop_mode)})
        proc = run
        # SR-1108: whatever KRT wrote to the output's .kicad_pro, the
        # caller gets its own rules back. True ⇒ this checkout ran the
        # writeback anyway (too old for --no-fix-drc-settings, or it
        # ignored the flag) — reported, never swallowed.
        rules_rewritten = guard_rules and _restore_project_rules(
            pcb_in, pcb_out, pro_before)
        stdout = proc.stdout or ""
        _intent_krt.krt_read_back(ik, stdout)
        # SR-1109: the reconciliation-aware reader — KRT >= 0.17 ends a run
        # with open nets in a retry pass that prints a SECOND JSON_SUMMARY
        # scoped to just those nets, so a last-line read reports the subset
        # as the run total.
        summary = _krt_hole_rule.without_ours(_reconciled_summary(stdout))
        stats = {
            "routed_single": list((summary or {}).get("routed_single", []) or []),
            "failed_single": list((summary or {}).get("failed_single", []) or []),
            "summary": summary, **shipped_stats(summary),
            "probe_geometry": {"clearance": clearance, "track_width": track_width},
        }
        if options.get("impedance") is not None:
            stats["impedance_plan"] = _krt_impedance.krt_plan(stdout)     # #704
        # SR-1108 — the rules-integrity block. ``design_rules_preserved`` False
        # means the caller ASKED for KRT's writeback (relax_drc_settings);
        # ``design_rules_rewritten`` True means this checkout did it anyway and
        # we undid it. ``sub_rule_rescued`` names the nets KRT's per-net rescue
        # connected only by dropping below the run's geometry, and
        # ``min_clearance_used`` is the tightest clearance any step actually
        # laid — together, what the caller needs to accept or reject copper
        # that the board's own DRC will now (correctly) flag.
        relaxed = bool(options.get("relax_drc_settings"))
        stats.update({
            "design_rules_preserved": not relaxed,
            "design_rules_rewritten": bool(rules_rewritten),
            "sub_rule_rescued": _sub_rule_rescued(summary or {}),
            "rescue": (summary or {}).get("rescue"),
            "min_clearance_used": (summary or {}).get("min_clearance_used"),
            # SR-1450: ≥ 0.22 counts every descent below a requested size here
            # (``escalation_policy``, ``count``, ``fab_tier_escalations``).
            "design_rules": (summary or {}).get("design_rules"),
            "escalation": (options.get("escalation", "board")
                           if self.speaks_escalation() else None),
        })
        # SR-2186: a run killed at the deadline after it had written the board
        # is a PARTIAL board — real KRT output, graded like any other, with
        # ``timed_out`` / ``partial`` saying it is not the run's last word.
        # SR-2566: a run that took the checkpoint stop and wrote is cut too —
        # by its budget, a grace early — and its board is just as PARTIAL.
        ok = (proc.returncode == 0 or run.restored_checkpoint) and pcb_out.exists()
        cut = run.timed_out or run.stopped
        stats.update({"timed_out": cut, "partial": run.restored_checkpoint or run.stopped,
                      "board_checkpoints": run.checkpoints, "route_secs": run.seconds,
                      "krt_env": krt_env or None,
                      "checkpoint_stop": _checkpoint_stop_report(run, stop_at,
                                                                 stop_mode)})
        if cut:
            stats["krt_progress"] = run.progress
        stats["hole_clearance_rule"] = hole_rule
        if guard is not None:
            stats["hole_clearance_guard"] = {k: v for k, v in guard.items()
                                             if k != "clearance_file"}
        if ok:
            # SR-1455: the vias whose ring alone does not keep KiCad's copper-to-hole rule.
            stats["hole_clearance_risk"] = {**(hole_clearance_risk(pcb_out, pcb_in) or {}),
                                            "held_by_rule": hole_rule["applied"]}
        stats["pth_layers_normalized"] = self.pth_layers_normalized   # SR-1756
        # SR-1824: which layers were planes, whether KRT was kept off them, and
        # the tracks this run added there (0 is the gate).
        from . import plane_layers as _pl
        stats["plane_layers"] = _pl.plane_layer_report(
            plane_info, pcb_in, pcb_out if ok else None,
            allow_routing=bool(options.get("allow_plane_layer_routing")),
            restricted=bool(plane_flags), unrestricted_reason=plane_why)
        # SR-1450: KRT writes no zone fill. Unrefilled, every pre-existing GND
        # via reads as unconnected to kicad-cli (measured: 13 on lm2662) —
        # so the routed board is refilled before anyone grades it, unless
        # the caller opts out (``options["refill"] = False``).
        stats.update(guide_stats)
        if ok and router_locks:          # SR-2106: the input's lock state ships
            from .residual_route import unlock_copper
            stats["router_locks_released"] = unlock_copper(pcb_out, router_locks)
        if ok and options.get("stitch_planes"):  # SR-1609: stitch after the route
            stats["stitch_planes"] = self._post_route_stitch(pcb_out, timeout_s, options)
        if ok and options.get("refill", True) and _has_zones(pcb_out):
            stats["refilled"], renet = _refill_zones_checked(  # SR-2718: keep pcb_in's
                pcb_out, baseline=pcb_in, into=stats)        # untouched fills
            if renet:                        # SR-1753: the refill changed via nets
                stats["refill_renetted_vias"] = renet
        return AutorouterResult(
            ok=ok, backend=self.name, pcb_out=pcb_out, log=stdout[-2000:],
            stats=stats,
            reason=None if ok else ((proc.stderr or stdout)[-300:] or "KRT failed"))

    def route_diff_pairs(
        self,
        pcb_in: Path,
        pcb_out: Path,
        *,
        nets: Optional[list] = None,
        options: Optional[dict] = None,
        timeout_s: float = 600.0,
    ) -> AutorouterResult:
        """Route differential pairs on ``pcb_in`` → ``pcb_out`` via KRT's
        ``route_diff.py`` (SR-310 lane 1).

        ``nets`` — net names / fnmatch patterns; every matching net is grouped
        into P/N pairs by suffix convention (``_P``/``_N``, ``P``/``N``,
        ``+``/``-`` — pairing stays within one convention). None ⇒ all
        pairable nets. ``options``:

        * ``gap`` — intra-pair edge-to-edge gap in mm (KRT default 0.101);
        * ``clearance``/``track_width`` — else auto-read from the board's
          Default netclass (same as :meth:`route_pcb`);
        * ``via_size``/``via_drill``, ``grid_step`` (0.1),
          ``impedance`` (Ω — derive per-layer widths from the stackup);
        * ``intra_pair_match`` (False) — meander the shorter of P/N to match;
        * ``fix_polarity`` (True) — KRT may **swap P/N pad nets** to uncross a
          pair; swaps are reported in ``stats['polarity_swapped_pairs']`` and,
          with ``schematic_dir`` set, applied to the ``.kicad_sch`` sources too.
          Mapped to the resolved KRT's polarity CLI across versions (see
          :meth:`_supports_polarity_swap_nets`); ``polarity_swap_nets`` (list
          of net patterns, 0.18.x only) narrows which pairs may swap;
        * ``gnd_vias`` (True) — drop GND return vias at pair layer changes;
        * ``add_teardrops`` (False) / ``board_edge_clearance`` (mm) — same
          finish options as :meth:`route_pcb` (SR-411 lane 1, KRT 0.18.2+):
          teardrop settings on all pads / copper-to-board-edge clearance
          (omitted ⇒ the board's own ``min_copper_edge_clearance``).

        Electrically-short or far-apart terminals get peeled off the coupled
        chain and reported in ``stats['single_ended_followup_nets']`` — route
        those with :meth:`route_pcb` afterwards (the wrapper in
        ``autorouter.diff_pair`` sequences this automatically). Routing-only
        (no DRC), mirroring :meth:`route_pcb`.
        """
        avail, reason = self.available()
        if not avail:
            return AutorouterResult(ok=False, backend=self.name, reason=reason)
        if self.script("route_diff.py") is None:
            return AutorouterResult(
                ok=False, backend=self.name,
                reason=f"{self.dir}/route_diff.py missing — KRT checkout too "
                       "old for diff-pair routing (update the submodule).")
        options = options or {}
        pcb_in, pcb_out = Path(pcb_in), Path(pcb_out)
        # Validate schematic_dir BEFORE the copy lands at pcb_out (an early
        # ok=False must not leave a board at the output path) and resolve it
        # to an absolute path NOW: the subprocess runs with cwd=self.dir (the
        # KRT checkout), so a relative path would resolve against KRT — and a
        # miss there is only a print-and-continue inside KRT, leaving the
        # board swapped but the real schematic stale.
        sch_dir: Optional[Path] = None
        if options.get("schematic_dir"):
            sch_dir = Path(options["schematic_dir"]).resolve()
            if not sch_dir.is_dir():
                return AutorouterResult(
                    ok=False, backend=self.name,
                    reason=f"schematic_dir {sch_dir} does not exist — refusing "
                           "to route with polarity swaps that could not be "
                           "applied to the schematic")
        # SR-411 lanes 3/4 — same named-refusal guard as route_pcb's --bus.
        refusal = _krt_bus.bus_refusal(self, options, "route_diff.py")
        if options.get("ac_couple_match") and not self._script_speaks(
                "route_diff.py", "--ac-couple-match"):
            refusal = (f"{self.dir}/route_diff.py has no --ac-couple-match flag — this "
                       f"KRT checkout ({self.version}) predates it; update the "
                       "submodule or drop options['ac_couple_match'].")
        if refusal:
            return AutorouterResult(ok=False, backend=self.name, reason=refusal)
        pcb_out.parent.mkdir(parents=True, exist_ok=True)
        # Same contract as route_pcb: route a copy at pcb_out in place
        # (--overwrite); pcb_in is never touched.
        shutil.copy(pcb_in, pcb_out)
        _stage_project_file(pcb_in, pcb_out)

        clearance = options.get("clearance")
        track_width = options.get("track_width")
        auto_g, auto_w = _board_diff_pair_rules(pcb_in)
        if clearance is None or track_width is None:
            auto_c, auto_t = _board_netclass_rules(pcb_in)
            clearance = clearance if clearance is not None else auto_c
            # Pair tracks follow the netclass diff_pair_width when it exists,
            # else the single-ended track_width.
            track_width = track_width if track_width is not None else (auto_w or auto_t)
        # The intra-pair gap must agree with what DRC will check (all measured
        # on the emitter fixture, 2026-07-18):
        # * KiCad grades routed pairs against the netclass ``diff_pair_gap``
        #   (built-in default 0.25 mm even with NO project file); KRT's own
        #   0.101 mm default trips diff_pair_gap_out_of_range + clearance
        #   (30 violations on an otherwise clean board).
        # * KiCad ALSO applies the board-minimum clearance BETWEEN the P and N
        #   nets, so the gap must never sit below the clearance — padding the
        #   clearance above the gap flags every coupled run (2 → 29).
        # * KRT's chamfer geometry quantizes the coupled run up to ~10 µm
        #   under the requested gap (actual 0.2402 vs 0.25 → 2 violations), so
        #   the auto gap rides 10 µm above the DRC bound (2 → 0).
        # An EXPLICIT options["gap"] is passed through exactly.
        gap = options.get("gap")
        if gap is None:
            gap = auto_g if auto_g is not None else _KICAD_DEFAULT_DIFF_PAIR_GAP
            if clearance is not None:
                gap = max(gap, clearance)
            gap = round(gap + _DIFF_PAIR_GAP_MARGIN_MM, 4)

        cmd = [self.python, str(self.script("route_diff.py")), str(pcb_out),
               "--overwrite",
               "--grid-step", str(options.get("grid_step", 0.1))]
        cmd += self._escalation_flags(options)
        if clearance is not None:
            cmd += ["--clearance", str(clearance)]
        if track_width is not None:
            cmd += ["--track-width", str(track_width)]
        if gap is not None:
            cmd += ["--diff-pair-gap", str(gap)]
        if options.get("via_size") is not None:
            cmd += ["--via-size", str(options["via_size"])]
        if options.get("via_drill") is not None:
            cmd += ["--via-drill", str(options["via_drill"])]
        if options.get("impedance") is not None:
            cmd += ["--impedance", str(options["impedance"])]
        if options.get("intra_pair_match"):
            cmd += ["--diff-pair-intra-match"]
        # Polarity: map the fix_polarity bool to whichever CLI this KRT speaks
        # (see _supports_polarity_swap_nets). fix_polarity=True is the tool's
        # documented default — "KRT may swap P/N to uncross" — so on 0.18.x it
        # must OPT IN via --polarity-swap-nets (swaps default off there);
        # optional ``polarity_swap_nets`` narrows the eligible pairs.
        fix_polarity = options.get("fix_polarity", True)
        if self._supports_polarity_swap_nets():
            if fix_polarity:
                pats = options.get("polarity_swap_nets") or ["*"]
                cmd += ["--polarity-swap-nets", *_net_args.patterns(pats)]
            # else: omit → 0.18.x default (no swaps)
        elif not fix_polarity:
            cmd += ["--no-fix-polarity"]     # 0.15.x default is swaps-on
        if not options.get("gnd_vias", True):
            cmd += ["--no-gnd-vias"]
        # SR-411 lane 1 (KRT 0.18.2+) — omitted by default, see route_pcb.
        if options.get("board_edge_clearance") is not None:
            cmd += ["--board-edge-clearance",
                    str(options["board_edge_clearance"])]
        if options.get("add_teardrops"):
            cmd += ["--add-teardrops"]
        # SR-411 lane 4: AC-coupled XNet end-to-end matching. KRT gathers the XNet
        # side-structure only when the flag is on, so the routed result is
        # byte-identical with it off (route_diff.py's own note at the gather).
        if options.get("ac_couple_match"):
            cmd += ["--ac-couple-match"]
        cmd += _krt_bus.bus_flags(options)
        cmd += self._project_writeback_flags("route_diff.py", options)
        if sch_dir is not None:
            cmd += ["--schematic-dir", str(sch_dir)]
        if nets:
            cmd += ["--nets", *_net_args.names(nets)]

        # SR-1108: the rules the caller wrote are the rules the result is
        # graded against. Snapshot before, restore after — unless the caller
        # explicitly asked for KRT's writeback, in which case the guard stands
        # down and the result says so. See _restore_project_rules.
        guard_rules = not options.get("relax_drc_settings")
        pro_before = _snapshot_project_rules(pcb_out) if guard_rules else None
        try:
            proc = self._run_krt(cmd, timeout_s, pcb_out, rules_from=pcb_in, options=options)
        except subprocess.TimeoutExpired as e:
            if guard_rules:
                _restore_project_rules(pcb_in, pcb_out, pro_before)
            return AutorouterResult(
                ok=False, backend=self.name, pcb_out=pcb_out,
                reason=f"KRT diff-pair route timed out after {timeout_s}s",
                log=_decode(e.stdout)[-1000:])
        # SR-1108: whatever KRT wrote to the output's .kicad_pro, the
        # caller gets its own rules back. True ⇒ this checkout ran the
        # writeback anyway (too old for --no-fix-drc-settings, or it
        # ignored the flag) — reported, never swallowed.
        rules_rewritten = guard_rules and _restore_project_rules(
            pcb_in, pcb_out, pro_before)
        stdout = proc.stdout or ""
        # SR-1109: route_diff.py prints one summary today, so this reads the
        # same line _parse_json_summary would — but it stays right if the
        # diff-pair front ever grows KRT's reconciliation pass.
        summary = _krt_hole_rule.without_ours(_reconciled_summary(stdout))
        stats = {
            "routed_diff_pairs": list((summary or {}).get("routed_diff_pairs", []) or []),
            "failed_diff_pairs": list((summary or {}).get("failed_diff_pairs", []) or []),
            "single_ended_diff_pairs": list(
                (summary or {}).get("single_ended_diff_pairs", []) or []),
            "polarity_swapped_pairs": list(
                (summary or {}).get("polarity_swapped_pairs", []) or []),
            "target_swaps": list((summary or {}).get("target_swaps", []) or []),
            "single_ended_followup_nets": list(
                (summary or {}).get("single_ended_followup_nets", []) or []),
            "total_vias": (summary or {}).get("total_vias"),
            "summary": summary,
            "probe_geometry": {"clearance": clearance, "track_width": track_width,
                               "gap": gap},
            "hole_clearance_rule": self.hole_rule,
        }
        if options.get("impedance") is not None:
            stats["impedance_plan"] = _krt_impedance.krt_plan(stdout)     # #704
        # SR-1108 — the rules-integrity block. ``design_rules_preserved`` False
        # means the caller ASKED for KRT's writeback (relax_drc_settings);
        # ``design_rules_rewritten`` True means this checkout did it anyway and
        # we undid it. ``sub_rule_rescued`` names the nets KRT's per-net rescue
        # connected only by dropping below the run's geometry, and
        # ``min_clearance_used`` is the tightest clearance any step actually
        # laid — together, what the caller needs to accept or reject copper
        # that the board's own DRC will now (correctly) flag.
        relaxed = bool(options.get("relax_drc_settings"))
        stats.update({
            "design_rules_preserved": not relaxed,
            "design_rules_rewritten": bool(rules_rewritten),
            "sub_rule_rescued": _sub_rule_rescued(summary or {}),
            "rescue": (summary or {}).get("rescue"),
            "min_clearance_used": (summary or {}).get("min_clearance_used"),
        })
        ok = proc.returncode == 0 and pcb_out.exists()
        return AutorouterResult(
            ok=ok, backend=self.name, pcb_out=pcb_out, log=stdout[-2000:],
            stats=stats,
            reason=None if ok else ((proc.stderr or stdout)[-300:] or "KRT diff-pair route failed"))

    @staticmethod
    def _rip_blocker_refusal(options: dict) -> str | None:
        """Why ``options["rip_blocker_nets"]`` cannot be served, or ``None`` (#1042).

        Not a version question, so ``_script_speaks`` is not asked. KRT's
        ``--rip-blocker-nets`` never took names: up to 0.18 ``route_planes.py`` had it as
        an on/off switch, and a name after it was read as the OUTPUT FILE; later versions
        dropped it (their pour connects no pads, so nothing blocks it). The sniffer would
        also answer True on 0.25.2, from the sibling ``repair_planes.py``."""
        nets = options.get("rip_blocker_nets")
        if not nets:
            return None
        return (f"rip_blocker_nets={list(nets)} cannot be served: KRT's route_planes.py "
                "takes no names of nets to rip. Call again without rip_blocker_nets; "
                "repair_planes then connects the pads the pour leaves open.")

    def _pour_options_not_used(self, options: dict) -> list[str]:
        """The options somebody set that change nothing in this checkout's pour (#1095).

        The rip limits only qualify ``rip_blocker_nets`` and never reach KRT. The power
        widths do, and up to 0.19 ``route_planes.py`` handed them on to the router that
        reconnects the nets its own vias cut; since 0.20 it routes no tracks. The words of
        that hand-over tell the two apart: the flag itself is in both, and
        ``_script_speaks`` also finds a flag in the sibling scripts."""
        idle = {"max_rip_nets": options.get("max_rip_nets") is not None,
                "reroute_ripped_nets": bool(options.get("reroute_ripped_nets"))}
        if not self._script_speaks("route_planes.py", "power_nets=power_nets,"):
            idle |= {k: bool(options.get(k)) for k in ("power_nets", "power_net_widths")}
        return [name for name, was_set in idle.items() if was_set]

    def route_planes(
        self,
        pcb_in: Path,
        pcb_out: Path,
        *,
        nets: list,
        plane_layers: list,
        options: Optional[dict] = None,
        timeout_s: float = 600.0,
    ) -> AutorouterResult:
        """Create copper pour zones for ``nets`` on ``plane_layers``, via KRT's
        ``route_planes.py`` (SR-411 lane 2). The pinned KRT lays no tap to an SMD pad
        on another layer here; :meth:`repair_planes` does.

        ``nets`` and ``plane_layers`` pair positionally, one net (or
        ``|``-joined group, e.g. ``"VA19|VA11"`` — multi-net Voronoi planes)
        per layer: ``nets=["GND"], plane_layers=["In1.Cu"]``. Both required,
        counts must match. ``options``:

        * ``clearance``/``track_width`` — else auto-read from the board's
          Default netclass (same as :meth:`route_pcb`; KRT additionally treats
          an explicit clearance as a *ceiling* over every netclass);
        * ``via_size``/``via_drill`` (KRT defaults 0.5/0.3), ``zone_clearance``
          (0.2), ``grid_step`` (0.1), ``board_edge_clearance`` (mm; the zone's
          board-edge inset — omitted ⇒ the board's own
          ``min_copper_edge_clearance``, else KRT's 0.5);
        * ``skip_existing_zones`` (False) — keep an existing same-net zone and
          only place vias under thermal pads (prefer :meth:`stitch_planes` for
          a pure post-route finish);
        * ``rip_blocker_nets`` — refused (:meth:`_rip_blocker_refusal`);
          ``max_rip_nets`` / ``reroute_ripped_nets`` only qualify it and do
          nothing alone;
        * ``power_nets`` (glob patterns) + ``power_net_widths`` (mm, one per
          pattern) — same pairing contract as :meth:`route_pcb`; the pinned
          KRT accepts them and lays no track to widen;
        * ``add_gnd_vias`` (False) — drop a GND return via next to each signal
          via lacking one, with ``gnd_via_net`` ("GND") + ``gnd_via_distance``
          (mm, 2.0);
        * ``add_teardrops`` (False) — same finish option as :meth:`route_pcb`.

        Routing-only (no DRC) like the other backend methods — note kicad-cli
        DRC is zone-blind on unfilled pours, so refill before any caller-run
        DRC (the ``autorouter.planes`` wrapper's ``verify`` handles this).
        """
        avail, reason = self.available()
        if not avail:
            return AutorouterResult(ok=False, backend=self.name, reason=reason)
        if self.script("route_planes.py") is None:
            return AutorouterResult(
                ok=False, backend=self.name,
                reason=f"{self.dir}/route_planes.py missing — KRT checkout too "
                       "old for plane routing (update the submodule).")
        options = options or {}
        pcb_in, pcb_out = Path(pcb_in), Path(pcb_out)
        # Validate BEFORE the copy lands at pcb_out (an early ok=False must not
        # leave a board at the output path). The nets/plane-layers pairing MUST
        # be checked here: KRT's own mismatch handler is a print + return with
        # exit code 0, which would read as a successful no-op route.
        nets = list(nets or [])
        plane_layers = list(plane_layers or [])
        if not nets or len(nets) != len(plane_layers):
            return AutorouterResult(
                ok=False, backend=self.name,
                reason=f"nets ({len(nets)}) and plane_layers "
                       f"({len(plane_layers)}) must pair one-to-one, one net "
                       "(or 'A|B' group) per plane layer")
        power_nets = list(options.get("power_nets") or [])
        power_widths = list(options.get("power_net_widths") or [])
        why = self._rip_blocker_refusal(options)
        if len(power_nets) != len(power_widths):
            why = (f"power_nets ({len(power_nets)}) and power_net_widths "
                   f"({len(power_widths)}) must pair one-to-one")
        if why is not None:
            return AutorouterResult(ok=False, backend=self.name, reason=why)
        # before the run, so that a timeout names them too (#1113)
        unused = self._pour_options_not_used(options)
        not_used = {"options_not_used": unused} if unused else {}
        pcb_out.parent.mkdir(parents=True, exist_ok=True)
        # Same contract as route_pcb: work on a copy at pcb_out in place
        # (--overwrite); pcb_in is never touched.
        shutil.copy(pcb_in, pcb_out)
        _stage_project_file(pcb_in, pcb_out)

        clearance = options.get("clearance")
        track_width = options.get("track_width")
        if clearance is None or track_width is None:
            auto_c, auto_t = _board_netclass_rules(pcb_in)
            clearance = clearance if clearance is not None else auto_c
            track_width = track_width if track_width is not None else auto_t

        cmd = [self.python, str(self.script("route_planes.py")), str(pcb_out),
               "--overwrite", "--verbose",
               "--nets", *_net_args.names(nets), "--plane-layers", *plane_layers]
        cmd += self._escalation_flags(options)
        if clearance is not None:
            cmd += ["--clearance", str(clearance)]
        if track_width is not None:
            cmd += ["--track-width", str(track_width)]
        for key, flag in (("via_size", "--via-size"),
                          ("via_drill", "--via-drill"),
                          ("zone_clearance", "--zone-clearance"),
                          ("grid_step", "--grid-step"),
                          ("board_edge_clearance", "--board-edge-clearance")):
            if options.get(key) is not None:
                cmd += [flag, str(options[key])]
        if options.get("skip_existing_zones"):
            cmd += ["--skip-existing-zones"]
        if power_nets:
            cmd += ["--power-nets", *_net_args.patterns(power_nets),
                    "--power-nets-widths", *(str(w) for w in power_widths)]
        if options.get("add_gnd_vias"):
            cmd += ["--add-gnd-vias"]
            if options.get("gnd_via_net") is not None:
                cmd += _net_args.exact_flag("--gnd-via-net", [str(options["gnd_via_net"])])
            if options.get("gnd_via_distance") is not None:
                cmd += ["--gnd-via-distance", str(options["gnd_via_distance"])]
        if options.get("add_teardrops"):
            cmd += ["--add-teardrops"]
        cmd += self._project_writeback_flags("route_planes.py", options)

        # SR-1108: the rules the caller wrote are the rules the result is
        # graded against. Snapshot before, restore after — unless the caller
        # explicitly asked for KRT's writeback, in which case the guard stands
        # down and the result says so. See _restore_project_rules.
        guard_rules = not options.get("relax_drc_settings")
        pro_before = _snapshot_project_rules(pcb_out) if guard_rules else None
        try:
            proc = self._run_krt(cmd, timeout_s, pcb_out, rules_from=pcb_in, options=options)
        except subprocess.TimeoutExpired as e:
            if guard_rules:
                _restore_project_rules(pcb_in, pcb_out, pro_before)
            return AutorouterResult(
                ok=False, backend=self.name, pcb_out=pcb_out,
                reason=f"KRT plane route timed out after {timeout_s}s", stats=not_used,
                log=_decode(e.stdout)[-1000:])
        # SR-1108: whatever KRT wrote to the output's .kicad_pro, the
        # caller gets its own rules back. True ⇒ this checkout ran the
        # writeback anyway (too old for --no-fix-drc-settings, or it
        # ignored the flag) — reported, never swallowed.
        rules_rewritten = guard_rules and _restore_project_rules(
            pcb_in, pcb_out, pro_before)
        stdout = proc.stdout or ""
        # SR-1109: route_planes.py calls batch_route IN-PROCESS, so the route
        # summaries (reconciliation and all) land in this stdout before the
        # plane summary. The reader folds forward, so the plane script's own
        # summary — printed last — is the one that wins here.
        summary = _krt_hole_rule.without_ours(_reconciled_summary(stdout))
        stats = {
            "nets": nets,
            "plane_layers": plane_layers,
            "min_clearance_used": (summary or {}).get("min_clearance_used"),
            "intentional_edge_band_nets": list(
                (summary or {}).get("intentional_edge_band_nets", []) or []),
            "summary": summary,
            "probe_geometry": {"clearance": clearance,
                               "track_width": track_width},
            "hole_clearance_rule": self.hole_rule,
        }
        stats |= not_used
        # SR-1108 — the rules-integrity block. ``design_rules_preserved`` False
        # means the caller ASKED for KRT's writeback (relax_drc_settings);
        # ``design_rules_rewritten`` True means this checkout did it anyway and
        # we undid it. ``sub_rule_rescued`` names the nets KRT's per-net rescue
        # connected only by dropping below the run's geometry, and
        # ``min_clearance_used`` is the tightest clearance any step actually
        # laid — together, what the caller needs to accept or reject copper
        # that the board's own DRC will now (correctly) flag.
        relaxed = bool(options.get("relax_drc_settings"))
        stats.update({
            "design_rules_preserved": not relaxed,
            "design_rules_rewritten": bool(rules_rewritten),
            "sub_rule_rescued": _sub_rule_rescued(summary or {}),
            "rescue": (summary or {}).get("rescue"),
            "min_clearance_used": (summary or {}).get("min_clearance_used"),
        })
        # route_planes.py exits 0 even on some of its own error paths, so on
        # checkouts that emit the final JSON_SUMMARY report (0.18.x+) a
        # missing summary line means the run died before it. 0.15.x has no
        # summary at all — don't fail its honest successes.
        summary_required = self._script_speaks("route_planes.py",
                                               "JSON_SUMMARY")
        ok = proc.returncode == 0 and pcb_out.exists() \
            and (summary is not None or not summary_required)
        return AutorouterResult(
            ok=ok, backend=self.name, pcb_out=pcb_out, log=stdout[-2000:],
            stats=stats,
            reason=None if ok else ((proc.stderr or stdout)[-300:]
                                    or "KRT plane route failed"))

    def repair_planes(
        self,
        pcb_in: Path,
        pcb_out: Path,
        *,
        nets: Optional[list] = None,
        plane_layers: Optional[list] = None,
        options: Optional[dict] = None,
        timeout_s: float = 600.0,
    ) -> AutorouterResult:
        """Repair the board's EXISTING plane zones via KRT's
        ``route_disconnected_planes.py`` (SR-411 lane 2): detect pour regions
        that vias/foreign traces have electrically split and bridge them with
        short wide tracks, plus (default on) tap plane-net pads that have no
        connection to their pour.

        ``nets``/``plane_layers`` restrict which pour nets / layers are
        analyzed; omit both to auto-detect every net and layer with zones (the
        usual call). ``options``:

        * ``clearance``/``track_width`` — else auto-read from the board's
          Default netclass (same as :meth:`route_pcb`);
        * ``max_track_width`` (KRT default 2.0) / ``min_track_width`` (0.2) —
          the bridge-track width ladder;
        * ``via_size``/``via_drill``, ``zone_clearance`` (0.2), ``grid_step``
          (0.1), ``board_edge_clearance``;
        * ``repair_pads`` (True) — the pad-level repair pass; False disables.

        Routing-only (no DRC); refill zones before any caller-run DRC.
        """
        avail, reason = self.available()
        if not avail:
            return AutorouterResult(ok=False, backend=self.name, reason=reason)
        if self.script("route_disconnected_planes.py") is None:
            return AutorouterResult(
                ok=False, backend=self.name,
                reason=f"{self.dir}/route_disconnected_planes.py missing — "
                       "KRT checkout too old for plane repair (update the "
                       "submodule).")
        try:
            net_flags = _net_args.exact_flag("--nets", list(nets)) if nets else []
        except ValueError as exc:
            return AutorouterResult(ok=False, backend=self.name, reason=str(exc))
        options = options or {}
        pcb_in, pcb_out = Path(pcb_in), Path(pcb_out)
        pcb_out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(pcb_in, pcb_out)
        _stage_project_file(pcb_in, pcb_out)

        clearance = options.get("clearance")
        track_width = options.get("track_width")
        if clearance is None or track_width is None:
            auto_c, auto_t = _board_netclass_rules(pcb_in)
            clearance = clearance if clearance is not None else auto_c
            track_width = track_width if track_width is not None else auto_t

        cmd = [self.python,
               str(self.script("route_disconnected_planes.py")), str(pcb_out),
               "--overwrite", "--verbose"]
        cmd += self._escalation_flags(options)
        cmd += net_flags
        if plane_layers:
            cmd += ["--plane-layers", *plane_layers]
        if clearance is not None:
            cmd += ["--clearance", str(clearance)]
        if track_width is not None:
            cmd += ["--track-width", str(track_width)]
        for key, flag in (("max_track_width", "--max-track-width"),
                          ("min_track_width", "--min-track-width"),
                          ("via_size", "--via-size"),
                          ("via_drill", "--via-drill"),
                          ("zone_clearance", "--zone-clearance"),
                          ("grid_step", "--grid-step"),
                          ("board_edge_clearance", "--board-edge-clearance")):
            if options.get(key) is not None:
                cmd += [flag, str(options[key])]
        if options.get("repair_pads", True) is False:
            cmd += ["--no-repair-pads"]
        cmd += self._project_writeback_flags("route_disconnected_planes.py", options)

        # SR-1108: the rules the caller wrote are the rules the result is
        # graded against. Snapshot before, restore after — unless the caller
        # explicitly asked for KRT's writeback, in which case the guard stands
        # down and the result says so. See _restore_project_rules.
        guard_rules = not options.get("relax_drc_settings")
        pro_before = _snapshot_project_rules(pcb_out) if guard_rules else None
        try:
            proc = self._run_krt(cmd, timeout_s, pcb_out, rules_from=pcb_in, options=options)
        except subprocess.TimeoutExpired as e:
            if guard_rules:
                _restore_project_rules(pcb_in, pcb_out, pro_before)
            return AutorouterResult(
                ok=False, backend=self.name, pcb_out=pcb_out,
                reason=f"KRT plane repair timed out after {timeout_s}s",
                log=_decode(e.stdout)[-1000:])
        # SR-1108: whatever KRT wrote to the output's .kicad_pro, the
        # caller gets its own rules back. True ⇒ this checkout ran the
        # writeback anyway (too old for --no-fix-drc-settings, or it
        # ignored the flag) — reported, never swallowed.
        rules_rewritten = guard_rules and _restore_project_rules(
            pcb_in, pcb_out, pro_before)
        stdout = proc.stdout or ""
        # SR-1109: same nested-batch_route shape as route_planes — the repair
        # script's own summary is the last line and wins.
        summary = _krt_hole_rule.without_ours(_reconciled_summary(stdout))
        stats = {
            "total_routes": (summary or {}).get("total_routes"),
            "total_regions": (summary or {}).get("total_regions"),
            "min_clearance_used": (summary or {}).get("min_clearance_used"),
            "summary": summary,
            "probe_geometry": {"clearance": clearance,
                               "track_width": track_width},
            "hole_clearance_rule": self.hole_rule,
        }
        # SR-1108 — the rules-integrity block. ``design_rules_preserved`` False
        # means the caller ASKED for KRT's writeback (relax_drc_settings);
        # ``design_rules_rewritten`` True means this checkout did it anyway and
        # we undid it. ``sub_rule_rescued`` names the nets KRT's per-net rescue
        # connected only by dropping below the run's geometry, and
        # ``min_clearance_used`` is the tightest clearance any step actually
        # laid — together, what the caller needs to accept or reject copper
        # that the board's own DRC will now (correctly) flag.
        relaxed = bool(options.get("relax_drc_settings"))
        stats.update({
            "design_rules_preserved": not relaxed,
            "design_rules_rewritten": bool(rules_rewritten),
            "sub_rule_rescued": _sub_rule_rescued(summary or {}),
            "rescue": (summary or {}).get("rescue"),
            "min_clearance_used": (summary or {}).get("min_clearance_used"),
        })
        ok = proc.returncode == 0 and pcb_out.exists()
        return AutorouterResult(
            ok=ok, backend=self.name, pcb_out=pcb_out, log=stdout[-2000:],
            stats=stats,
            reason=None if ok else ((proc.stderr or stdout)[-300:]
                                    or "KRT plane repair failed"))

    def stitch_planes(
        self,
        pcb_in: Path,
        pcb_out: Path,
        *,
        options: Optional[dict] = None,
        timeout_s: float = 600.0,
    ) -> AutorouterResult:
        """Via-stitch each pour net's stranded pads to its EXISTING copper
        pours via SilkRein's own ``krt_tools/stitch_planes.py``, which runs on
        KRT's engine (SR-411 lane 2, #908) — the plane-aware
        post-route finish Freerouting does natively. Reads the pours already
        on the board, drops stitching vias + short taps from unconnected
        plane-net pads down to the fill, and escalates to a fine-pitch escape
        pass for pads that can't take a full-size via. Creates NO new pours;
        a board without pours is a clean no-op.

        ``options``: ``clearance``/``track_width`` — else auto-read from the
        board's Default netclass (the tool's own defaults, 0.15/0.15, are NOT
        board-derived — the auto-read keeps this consistent with the other
        backend methods); ``via_size``/``via_drill`` (default 0.45/0.25,
        raised to the board's ``rules.min_*`` via floors), ``plane_via_size``/
        ``plane_via_drill`` (the fine-pitch escape via; default: the fab
        fine-via floor raised to the board's min via diameter, min drill and
        min annular ring, SR-1913),
        ``hole_to_hole_clearance`` (0.25, or the board's own), ``grid_step`` (0.1).

        Routing-only (no DRC); refill zones before any caller-run DRC.
        """
        avail, reason = self.available()
        if not avail:
            return AutorouterResult(ok=False, backend=self.name, reason=reason)
        options = options or {}
        pcb_in, pcb_out = Path(pcb_in), Path(pcb_out)
        pcb_out.parent.mkdir(parents=True, exist_ok=True)
        # stitch_planes.py has no --overwrite; it takes input/output
        # positionals and special-cases input == output. Same contract as the
        # other methods: copy to pcb_out, stitch that copy in place.
        shutil.copy(pcb_in, pcb_out)
        _stage_project_file(pcb_in, pcb_out)

        clearance = options.get("clearance")
        track_width = options.get("track_width")
        if clearance is None or track_width is None:
            auto_c, auto_t = _board_netclass_rules(pcb_in)
            clearance = clearance if clearance is not None else auto_c
            track_width = track_width if track_width is not None else auto_t

        cmd = [self.python, str(self.script("stitch_planes.py")),
               str(pcb_out), str(pcb_out), "--verbose"]
        if clearance is not None:
            cmd += ["--clearance", str(clearance)]
        if track_width is not None:
            cmd += ["--track-width", str(track_width)]
        for key, flag in (("via_size", "--via-size"),
                          ("via_drill", "--via-drill"),
                          ("hole_to_hole_clearance",
                           "--hole-to-hole-clearance"),
                          ("grid_step", "--grid-step"),
                          # omitted, the tool derives these from the board (SR-1913)
                          ("plane_via_size", "--plane-via-size"),
                          ("plane_via_drill", "--plane-via-drill")):
            if options.get(key) is not None:
                cmd += [flag, str(options[key])]

        try:
            proc = self._run_krt(cmd, timeout_s, pcb_out, rules_from=pcb_in, options=options)
        except subprocess.TimeoutExpired as e:
            return AutorouterResult(
                ok=False, backend=self.name, pcb_out=pcb_out,
                reason=f"KRT plane stitch timed out after {timeout_s}s",
                log=_decode(e.stdout)[-1000:])
        stdout = proc.stdout or ""
        # SR-1109: STITCH_SUMMARY is printed once and never reconciled; the
        # prefixed read ignores any JSON_SUMMARY a nested route pass logged.
        summary = _reconciled_summary(stdout, prefix="STITCH_SUMMARY:")
        stats = {
            "pours": (summary or {}).get("pours"),
            "plane_nets": list((summary or {}).get("plane_nets", []) or []),
            "vias": (summary or {}).get("vias"),
            "traces": (summary or {}).get("traces"),
            "pads_needing_vias": (summary or {}).get("pads_needing_vias"),
            "escaped_pads": (summary or {}).get("escaped_pads"),
            "escape_vias": (summary or {}).get("escape_vias"),
            "pads_off_pour": (summary or {}).get("pads_off_pour"),
            "fill_not_known": (summary or {}).get("fill_not_known"),
            "summary": summary,
            "probe_geometry": {"clearance": clearance,
                               "track_width": track_width},
            "hole_clearance_rule": self.hole_rule,
            # SR-1913: the vias actually laid — the stitch via (0.45/0.25
            # raised to the board's min via) and the fine-pitch escape
            # via (fab floor raised to the board's min via / drill / ring).
            "via_geometry": (summary or {}).get("via_geometry"),
        }
        ok = proc.returncode == 0 and pcb_out.exists()
        return AutorouterResult(
            ok=ok, backend=self.name, pcb_out=pcb_out, log=stdout[-2000:],
            stats=stats,
            reason=None if ok else ((proc.stderr or stdout)[-300:]
                                    or "KRT plane stitch failed"))

    def prune_orphan_stubs(
        self,
        pcb_in: Path,
        pcb_out: Path,
        *,
        net: str | None = None,
        dry_run: bool = False,
        timeout_s: float = 300.0,
    ) -> AutorouterResult:
        """Remove dangling stub segments from ``pcb_in`` → ``pcb_out`` via
        SilkRein's own ``krt_tools/prune_orphan_stubs.py`` (SR-411 lane 5, #908).

        A stub is a routed segment left connected at one end only — the residue
        a rip-up/reroute leaves behind. The prune is **reachability-gated**:
        it computes what each net can still reach after the removal and rejects
        the whole net if the prune would change connectivity, so a rejected net
        is a refusal to break the board, not a failure.

        ``net`` — restrict to a single net name (None ⇒ every net).
        ``dry_run`` — report only; nothing is written, and ``pcb_out`` is left
        absent. Stats carry ``segments_total``, ``removable_stubs``,
        ``nets_pruned``, ``nets_rejected``, ``locked_kept`` (dead ends left because
        they are locked, #1057) and ``removed`` (segments actually taken out; None on
        a dry run).

        Unlike the other KRT entry points this script emits **no**
        ``JSON_SUMMARY`` line — only human-readable counts — so the numbers here
        are parsed from its stdout and are None when a line is absent rather
        than silently zero.
        """
        avail, reason = self.available()
        if not avail:
            return AutorouterResult(ok=False, backend=self.name, reason=reason)
        pcb_in, pcb_out = Path(pcb_in), Path(pcb_out)

        # The script writes in place with --overwrite, or to an explicit output
        # path. We always pass an explicit output and never --overwrite, so
        # pcb_in is untouched — same contract as every other method here.
        cmd = [self.python, str(self.script("prune_orphan_stubs.py")), str(pcb_in)]
        if not dry_run:
            pcb_out.parent.mkdir(parents=True, exist_ok=True)
            cmd += [str(pcb_out)]
        if net:
            cmd += _net_args.exact_flag("--net", [net])
        if dry_run:
            cmd += ["--dry-run"]

        try:
            proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                  timeout=timeout_s, cwd=str(self.dir),
                                  env=self._tool_env(), check=False)
        except subprocess.TimeoutExpired as e:
            return AutorouterResult(
                ok=False, backend=self.name,
                reason=f"KRT orphan-stub prune timed out after {timeout_s}s",
                log=_decode(e.stdout)[-1000:])
        stdout = proc.stdout or ""
        stats = {
            "segments_total": _prune_int(stdout, r"segments on board:\s*(\d+)"),
            "removable_stubs": _prune_int(stdout, r"removable stubs:\s*(\d+)"),
            "nets_pruned": _prune_int(stdout, r"across (\d+) net\(s\)"),
            "nets_rejected": _prune_int(
                stdout, r"nets rejected by gate:\s*(\d+)") or 0,
            "locked_kept": _prune_int(stdout, r"kept, locked:\s*(\d+)"),
            "removed": None if dry_run else _prune_int(
                stdout, r"Removed (\d+) segment"),
            "dry_run": bool(dry_run),
        }
        # A dry run writes nothing, so "no output board" is success there.
        ok = proc.returncode == 0 and (dry_run or pcb_out.exists())
        return AutorouterResult(
            ok=ok, backend=self.name,
            pcb_out=None if dry_run else pcb_out,
            log=stdout[-2000:], stats=stats,
            reason=None if ok else ((proc.stderr or stdout)[-300:]
                                    or "KRT orphan-stub prune failed"))
