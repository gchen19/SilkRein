"""The FastMCP instance and the cross-cutting tool plumbing (SR-604).

Split out of ``server.py`` so the tool bodies (139 at the split; 201 today, plus
the 18 openEMS tools ``silkrein.em.openems.server.register`` adds) can live in
per-domain modules under ``silkrein/server/tools/`` without any of them
importing ``server`` (which would be circular).

Import ordering is load-bearing: ``_install_structured_errors(mcp)`` runs at
the bottom of the moved block, so ``mcp.tool`` is ALREADY wrapped by the time
any tool module is imported. Everything here moved verbatim.
"""
from __future__ import annotations

import functools
import inspect
import json
import os
import threading
from pathlib import Path
from typing import Optional

import anyio
import anyio.lowlevel
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from silkrein.analysis import simulation
from silkrein.analysis.analysis import (
    NetGraph,
    analyze_ac_pdn,
    analyze_all_power_rails,
    analyze_impedance,
    analyze_length_match,
    analyze_pdn,
    annotate,
    apply_layout_rules_to_pro,
    build_enable_tree,
    build_power_tree,
    check_ampacity,
    check_floating_control_pins,
    check_power_cycles,
    check_strap_conflicts,
    check_support_pins,
    check_via_ampacity,
    check_voltage_mismatch,
    derive_boot_sequence,
    derive_layout_rules,
    render_enable_tree,
    render_power_tree,
    render_rules_report,
    render_sequence_mermaid,
    segment_currents,
    verify_boot_sequence,
)
from silkrein.analysis.analysis.pdn import (
    analyze_reference_plane_continuity,
    find_reference_plane_crossings,
)
from silkrein.analysis.analysis.pin_voltage import (
    build_pin_voltage_overlay,
    check_pin_voltage_tolerance,
)
from silkrein.analysis.analysis.rf_rules import ALL_RULES as RF_ALL_RULES
from silkrein.analysis.analysis.rf_rules import check_rf_structure_layout
from silkrein.analysis.authoring.matching_network import (
    synthesize_matching_network as _synthesize_matching_network,
)
from silkrein.authoring.authoring import (
    build_pcb as _build_pcb,
)
from silkrein.authoring.authoring import (
    build_project as _build_project,
)
from silkrein.authoring.authoring import (
    describe_circuit as _describe_circuit,
)
from silkrein.authoring.authoring.antenna_keepout import (
    generate_antenna_keepout as _generate_antenna_keepout,
)
from silkrein.authoring.authoring.design_architect import (
    decide_architecture as _decide_architecture,
)
from silkrein.authoring.authoring.design_orchestrator import (
    synthesize_design as _synthesize_design,
)
from silkrein.authoring.authoring.digital_path import (
    size_digital_filter_path as _size_digital_filter_path,
)
from silkrein.authoring.authoring.distributed_elements import (
    synthesize_distributed_element as _synthesize_distributed_element,
)
from silkrein.authoring.authoring.filter_synthesis import synthesize_filter as _synthesize_filter
from silkrein.authoring.authoring.power_synthesis import (
    synthesize_power_tree as _synthesize_power_tree,
)
from silkrein.authoring.authoring.rf_fence import generate_rf_fence as _generate_rf_fence
from silkrein.authoring.authoring.templates import (
    list_templates as _list_templates,
)
from silkrein.authoring.authoring.templates import (
    synthesize_from_template as _synthesize_from_template,
)
from silkrein.core import inflight as _inflight
from silkrein.core import ipc, queries, rendering
from silkrein.core.authoring.board_spec import (
    list_fab_profiles as _list_fab_profiles,
)
from silkrein.core.authoring.board_spec import (
    list_test_profiles as _list_test_profiles,
)
from silkrein.core.authoring.board_spec import (
    parse_board_spec as _parse_board_spec,
)
from silkrein.core.authoring.board_spec_stackup_check import (
    validate_pcb_against_fab as _validate_pcb_against_fab,
)
from silkrein.core.cli import KiCadCliNotFoundError, LazyKiCadCli
from silkrein.core.erc_severity import erc_completeness as _erc_completeness
from silkrein.core.schematic import describe_project
from silkrein.fab import gerber_inspect, manufacturing
from silkrein.fab.enclosure import check_enclosure_fit as _check_enclosure_fit
from silkrein.fab.enclosure import enclosure_to_board_outline as _enclosure_to_board_outline
from silkrein.fab.enclosure_3d import enclosure_to_solid_spec as _enclosure_to_solid_spec
from silkrein.layout.authoring.pcb.assembly_review import (
    validate_against_fab as _validate_against_fab,  # with the assembly reviews (SR-3087)
)
from silkrein.layout.authoring.pcb.dft import (
    dft_coverage as _dft_coverage,
)
from silkrein.layout.authoring.pcb.dft import (
    insert_test_points as _insert_test_points,
)
from silkrein.layout.authoring.pcb.dft import (
    plan_test_points as _plan_test_points,
)
from silkrein.parts import datasheets
from silkrein.parts.footprints import (
    bga as _bga,
)
from silkrein.parts.footprints import (
    check_mount_agreement as _check_mount_agreement,
)
from silkrein.parts.footprints import (
    dip as _dip,
)
from silkrein.parts.footprints import (
    fetch_footprint as _fetch_footprint,
)
from silkrein.parts.footprints import (
    qfn as _qfn,
)
from silkrein.parts.footprints import (
    registered_backends as _registered_backends,
)
from silkrein.parts.footprints import (
    save_to_pretty,
)
from silkrein.parts.footprints import (
    soic as _soic,
)
from silkrein.parts.footprints import (
    twopad as _twopad,
)
from silkrein.parts.footprints.supply import (
    annotate_lcsc_part_numbers as _annotate_lcsc_part_numbers,
)
from silkrein.parts.footprints.supply import (
    find_parts_all as _find_parts_all,
)
from silkrein.parts.footprints.supply import (
    resolve_supply as _resolve_supply,
)
from silkrein.parts.threed.heights import height_report as _height_report
from silkrein.route.autorouter import (
    FreeroutingJarBackend,
    KiCadRoutingToolsBackend,
)
from silkrein.route.autorouter import (
    add_teardrops as _add_teardrops,
)
from silkrein.route.autorouter import (
    autoroute as _autoroute,
)
from silkrein.route.autorouter import (
    cooperative_route as _cooperative_route,
)
from silkrein.route.autorouter import (
    delete_tracks as _delete_tracks,
)
from silkrein.route.autorouter import (
    diagnose_routability as _diagnose_routability,
)
from silkrein.route.autorouter import (
    list_backends as _list_router_backends,
)
from silkrein.route.autorouter import (
    list_unrouted_nets as _list_unrouted_nets,
)
from silkrein.route.autorouter import (
    repair_planes as _repair_planes,
)
from silkrein.route.autorouter import (
    route_diff_pairs as _route_diff_pairs,
)
from silkrein.route.autorouter import (
    route_length_matched as _route_length_matched,
)
from silkrein.route.autorouter import (
    route_planes as _route_planes,
)
from silkrein.route.autorouter import (
    stitch_planes as _stitch_planes,
)
from silkrein.route.autorouter import (
    strip_tracks_and_vias as _strip_tracks_and_vias,
)
from silkrein.schematic import schematic_inspect, schematic_refine
from silkrein.server import call_log as _call_log
from silkrein.server import server_provenance as _provenance
from silkrein.server import undeclared_args as _undeclared

mcp = FastMCP("silkrein")
# Resolved on first use, not here: importing the server must not need KiCad
# (SR-3332). A tool that does need it answers ``kicad_cli_not_found``.
_cli = LazyKiCadCli()


# --- structured, path-sanitized tool errors (issue SR-239) -------------------
#
# Most tools have no error handling of their own: an uncaught exception in a
# tool body propagates to FastMCP, which returns an unstructured ``ToolError``
# string carrying the raw exception text *and absolute host paths*. That breaks
# the "every result is a structured object the agent reasons about" contract
# the IPC layer already upholds ({"ok": false, "reason": ...}). The wrapper
# below normalizes the failure path for every tool at the MCP boundary.

_HOME = str(Path.home())
_INPUT_ERRORS = (
    ValueError, TypeError, LookupError,
    FileNotFoundError, NotADirectoryError, IsADirectoryError,
)


def _sanitize_message(text: str) -> str:
    """Strip the server's home-directory prefix from surfaced error text so a
    tool result never leaks the host user's filesystem layout."""
    if _HOME and _HOME in text:
        text = text.replace(_HOME, "~")
    return text


def _tool_error_result(exc: Exception) -> dict:
    """Turn an uncaught tool exception into a structured, sanitized result.

    A board with no project file (SR-2410) gets the ``detached_board`` refusal
    shape whichever tool's DRC raised it."""
    from silkrein.core.drc import DetachedBoardError, detached_board_result
    if isinstance(exc, DetachedBoardError):
        out = detached_board_result(None, exc)
        out["reason"] = _sanitize_message(out["reason"])
        return {**out, "error_type": "input"}
    if isinstance(exc, KiCadCliNotFoundError):
        # SR-3332 — not a bad argument: the machine has no kicad-cli. Say so by
        # name, so the caller stops retrying with other paths.
        return {
            "ok": False,
            "error_type": "environment",
            "error": "kicad_cli_not_found",
            "missing": exc.missing,
            "reason": _sanitize_message(str(exc)),
        }
    return {
        "ok": False,
        "error_type": "input" if isinstance(exc, _INPUT_ERRORS) else "internal",
        "error": type(exc).__name__,
        "reason": _sanitize_message(str(exc)),
    }



class StructuredToolError(ToolError):
    """A structured tool error delivered as an MCP tool error (SR-3342).

    ``str()`` is the JSON of the same dict every other tool returns on failure
    (``ok`` / ``error_type`` / ``error`` / ``reason`` ...); ``result`` is that
    dict, for a caller in this process."""

    def __init__(self, result: dict):
        super().__init__(json.dumps(result, default=str))
        self.result = result


def _deliver(mcp_obj: FastMCP, tool_name: str, result, raised: Exception | None):
    """The last step of every boundary wrapper: stamp the result (SR-1795) and
    hand it to FastMCP.

    SR-3342 — a tool whose declared return type is not a dict (``kicad_version``
    is ``str``, ``bom_variants_supported`` and ``router_backends`` are lists)
    has an output schema, and FastMCP validates the result against it. The
    structured error dict fails that validation, and the client got a
    ``ToolError`` about the *output schema* with the reason cut short inside a
    pydantic repr. For those tools the error dict is raised instead, as a tool
    error whose text is the whole dict as JSON: ``isError`` on the wire, the
    declared output schema untouched. Decided by asking the registered tool
    whether its output can carry the dict, so a future non-dict tool is
    covered without a list to maintain."""
    result = _provenance.stamp(result)
    if raised is None or not isinstance(result, dict):
        return result
    manager = getattr(mcp_obj, "_tool_manager", None)
    tool = manager.get_tool(tool_name) if manager is not None else None
    meta = getattr(tool, "fn_metadata", None)
    if meta is None or meta.output_schema is None:
        return result
    try:
        meta.convert_result(result)
    except Exception:  # the declared output cannot hold an error dict
        raise StructuredToolError(result) from raised
    return result


from silkrein.core.path_policy import (  # re-exports kicad_mcp.workspace's three names
    ENV_VAR as _WS_ENV,
    NAME_ARG_NAMES as _NAME_ARG_NAMES,
    PATH_ARG_NAMES as _PATH_ARG_NAMES,
    confine as _confine,
    guard_kwargs as _policy_guard,
    workspace_root as _workspace_root,
)

# --- optional filesystem confinement (issue SR-240, SR-2605) -------------------
#
# When ``KICAD_MCP_WORKSPACE_ROOT`` is set, every path-bearing tool argument is
# resolved against that root and escapes are rejected. Default (unset) is a
# no-op, so local single-user behavior is unchanged. Enforced centrally here
# because every tool argument arrives at the MCP boundary as a keyword arg.
# WHICH arguments are paths, and how each is confined (top-level, nested in a
# dict / list, name-or-path, fragment, URL, executable), is the table in
# :mod:`kicad_mcp.path_policy`; ``tests/test_path_policy_2605.py`` fails on a
# path-shaped parameter of any registered tool that the table does not cover.


def _guard_path_kwargs(kwargs: dict, tool: str | None = None) -> None:
    """Confine every path-bearing argument of ``tool`` to the workspace root,
    if one is configured. No-op (and no path resolution) when it is not."""
    _policy_guard(kwargs, tool)


# --- event-loop offload for blocking tool bodies (issue SR-244) --------------
#
# Every tool body is a synchronous ``def``, and FastMCP runs sync tools
# *directly on the asyncio event loop* (``func_metadata.call_fn_with_arg_validation``
# takes the ``return fn(**args)`` branch with no thread offload). So while one
# long tool runs (``autoroute`` up to 600s, ``spice_simulate``, a slow
# ``kicad-cli`` export), the single stdio server services nothing else — no
# concurrent tool call, no ``ping``, no cancellation.
#
# We register an *async* wrapper that offloads the sync body via
# ``anyio.to_thread.run_sync``. FastMCP then sees ``is_async=True`` and awaits
# it, freeing the loop for the duration. Concurrency is bounded by a capacity
# limiter so a burst of long ops can't exhaust threads. Default-on; set
# ``KICAD_MCP_OFFLOAD=0`` to fall back to the inline sync path. Shared mutable
# state that tool bodies touch has been audited (issue SR-244): the ``ipc.py``
# batch machinery is now lock-guarded, ``_cli`` is effectively immutable, and
# the unbatched IPC path opens a fresh kipy connection per call.
#
# SR-2202 — the offload must ABANDON the thread on cancel. ``run_sync``'s default
# (``abandon_on_cancel=False``) shields the await until the thread returns, so
# a client ``notifications/cancelled`` could not reach the handler task: the
# SDK's ``RequestResponder.cancel()`` cancelled the scope, marked the request
# completed and sent the client an error — and when the thread finally
# returned, the handler resumed as if nothing had happened and called
# ``respond()`` on a completed responder, whose ``assert`` tore down the
# lowlevel server's task group. Everything after that was silent: every later
# request on the connection went unanswered, the process stayed alive (the
# stdio reader is itself a shielded thread), and the eval lost an hour to it.
# With ``abandon_on_cancel=True`` the handler task is cancelled at once and the
# SDK's own cancelled-request path answers; the thread keeps running the body
# to completion (an orphan) and its result is dropped. The checkpoint after
# the await closes the remaining window: a cancel that arrives after the thread
# finished but before the handler resumed is pending on the task and must raise
# before ``respond()`` asserts.
#
# SR-2191 — the orphan is told, and the client is kept informed. Every call opens
# an :mod:`.inflight` token (a contextvar anyio copies into the worker thread).
# On cancel the wrapper fires the token's hooks, so a body that can stop its
# work — openEMS stops on an ``ABORT`` file in its sim dir — does; a body with
# no hook runs on exactly as before. And while the body runs, a heartbeat task
# forwards the token's progress as an MCP progress notification every
# ``KICAD_MCP_PROGRESS_INTERVAL_S`` (default 20 s; 0 disables): a 49-minute
# gate solve is silence to a client whose idle abort is 1800 s of "no response
# or progress", and silence is what the eval's two aborted briefs died of.
# The notification is sent only when the request carried a ``progressToken``
# (the SDK no-ops otherwise), so a client that never asked is never spammed.
# SR-2257 — it also has to LEAVE the process: the transport is served off a
# private duplicate of fd 1 (:mod:`.stdio_guard`), because the openEMS engine
# path redirects fd 1 into its log for the length of a solve and swallowed
# every heartbeat and reply sent meanwhile.

_OFFLOAD_ENABLED = os.getenv("KICAD_MCP_OFFLOAD", "1").strip().lower() not in (
    "0", "false", "no", "off",
)


def _progress_interval_s() -> float:
    raw = os.getenv("KICAD_MCP_PROGRESS_INTERVAL_S", "").strip()
    try:
        return float(raw) if raw else 20.0
    except ValueError:
        return 20.0


_PROGRESS_INTERVAL_S = _progress_interval_s()


async def _report_progress(mcp_obj: FastMCP, report: dict) -> None:
    """Forward one heartbeat sample to the client. Raises outside a request
    (direct ``call_tool`` in tests) — the heartbeat treats that as "stop"."""
    ctx = mcp_obj.get_context()
    await ctx.report_progress(report["progress"], report.get("total"),
                              report.get("message"))


async def _heartbeat(mcp_obj: FastMCP, token: _inflight.Token) -> None:
    """Every interval, send the in-flight token's progress. A short call sends
    nothing (the first tick comes after one interval); a send that fails —
    no request context, a closed session — ends the heartbeat, never the call."""
    interval = _PROGRESS_INTERVAL_S
    if interval <= 0:
        return
    while True:
        await anyio.sleep(interval)
        try:
            await _report_progress(mcp_obj, token.progress_report())
        except Exception:  # progress is best-effort
            return


async def _offload_with_heartbeat(mcp_obj: FastMCP, fn, args, kwargs,
                                  token: _inflight.Token):
    """Run the sync body in a worker thread with the heartbeat beside it.

    The body's exception is carried out by hand (``outcome``) rather than
    raised through the task group, so the caller's ``except`` clauses see the
    original exception, not an ``ExceptionGroup``. A cancellation propagates
    through the group as itself.
    """
    outcome: dict = {}
    async with anyio.create_task_group() as tg:
        tg.start_soon(_heartbeat, mcp_obj, token)
        try:
            outcome["result"] = await anyio.to_thread.run_sync(
                functools.partial(fn, *args, **kwargs),
                abandon_on_cancel=True,
                limiter=_bounded_offload_limiter(),
            )
        except Exception as exc:  # re-raised below, unwrapped
            outcome["exc"] = exc
        finally:
            tg.cancel_scope.cancel()
    if "exc" in outcome:
        raise outcome["exc"]
    return outcome["result"]


def _offload_max_workers() -> int:
    """Bound the worker-thread pool. Override with ``KICAD_MCP_MAX_WORKERS``."""
    raw = os.getenv("KICAD_MCP_MAX_WORKERS", "").strip()
    if raw:
        try:
            n = int(raw)
            if n > 0:
                return n
        except ValueError:
            pass
    return 8


_MAX_WORKERS = _offload_max_workers()


def _bounded_offload_limiter() -> "anyio.CapacityLimiter":
    """anyio's default worker-thread limiter for the *current* event loop, with
    its capacity bounded to ``_MAX_WORKERS``. Loop-local, so it never leaks
    across the fresh loops that ``asyncio.run`` creates."""
    limiter = anyio.to_thread.current_default_thread_limiter()
    if limiter.total_tokens != _MAX_WORKERS:
        limiter.total_tokens = _MAX_WORKERS
    return limiter


# --- opt-in tool-call audit log (issue SR-527) -------------------------------
#
# ``KICAD_MCP_CALL_LOG=<path>`` makes every tool call that crosses the MCP
# boundary append one JSONL record (tool name, argument SHAPE, timing, ok /
# error class — never argument values). Configured once here at import;
# ``call_log.ACTIVE`` is ``None`` unless the env var is set, so the disabled
# path through the wrapper below is one attribute read and one branch: nothing
# is timed and no file is touched. See :mod:`kicad_mcp.call_log`.
_call_log.configure()


def _offloaded_wrapper(mcp_obj: FastMCP, fn, name: str,
                       tool_name: str | None = None):
    """The registered callable for a sync tool body on the offload path:
    structured errors (SR-239), path confinement (SR-240), the worker-thread
    offload (SR-244), the in-flight token with its cancel hook and progress
    heartbeat (SR-2191), and the audit log (SR-527). ``tool_name`` is the name it
    is registered under, when that is not the body's ``__name__``."""
    tool_name = tool_name or name
    @functools.wraps(fn)
    async def wrapped(*args, **kwargs):
        log = _call_log.ACTIVE
        t0 = _call_log.now() if log is not None else 0.0
        raised = None
        with _inflight.begin(name) as token:
            try:
                _guard_path_kwargs(kwargs, name)
                result = await _offload_with_heartbeat(
                    mcp_obj, fn, args, kwargs, token)
                # SR-2202: a cancel that landed between the thread finishing
                # and this task resuming is pending on the task; yield once
                # so it raises HERE, not inside the SDK's ``respond()``.
                await anyio.lowlevel.checkpoint()
            except anyio.get_cancelled_exc_class():
                # SR-2191: the client gave up — tell the body, which may be
                # able to stop (openEMS: the ABORT file).
                token.cancel()
                raise
            except Exception as exc:  # structured surface
                raised = exc
                result = _tool_error_result(exc)
        if log is not None:
            log.record(name, args, kwargs, (_call_log.now() - t0) * 1000.0,
                       result, raised)
        return _deliver(mcp_obj, tool_name, result, raised)

    return wrapped


def _refuse_undeclared(mcp_obj: FastMCP, tool_name: str) -> None:
    """#656: the tool just registered refuses an argument it does not declare,
    through the same log and delivery as every other result."""
    def answer(refusal: dict, arguments: dict):
        raised = _undeclared.UndeclaredArgumentError(refusal["reason"])
        log = _call_log.ACTIVE
        if log is not None:
            log.record(tool_name, (), arguments, 0.0, refusal, raised)
        return _deliver(mcp_obj, tool_name, refusal, raised)

    manager = getattr(mcp_obj, "_tool_manager", None)
    tool = manager.get_tool(tool_name) if manager is not None else None
    if tool is not None:
        _undeclared.refuse_undeclared(tool, answer)


def _install_structured_errors(mcp_obj: FastMCP) -> None:
    """Override ``mcp_obj.tool`` so each registration wraps the tool body in a
    structured-error handler (issue SR-239) + path confinement (issue SR-240),
    offloads the (synchronous) body off the event loop (issue SR-244), and
    records the call to the opt-in audit log (issue SR-527).

    The REGISTERED callable is wrapped; the decorator still returns the ORIGINAL
    function as the module global, so direct Python callers (and the test suite,
    which imports ``server.build_project`` etc. directly) keep the original
    raise-on-error behavior — only the agent-facing MCP boundary is wrapped.
    FastMCP introspects the wrapper via ``inspect.signature`` (which follows
    ``functools.wraps``' ``__wrapped__``), so the JSON schema is unchanged even
    though the registered wrapper is now ``async``. Tools that already return
    their own ``{"ok": false, ...}`` never raise, so they pass through untouched.

    Path confinement runs on the event loop *before* the offload (it is cheap
    and mutates ``kwargs`` in place); the potentially-blocking body then runs in
    a worker thread.

    Audit logging is off unless ``KICAD_MCP_CALL_LOG`` is set. The check is
    ``_call_log.ACTIVE is None`` — read once per call, before anything else —
    so the default path adds no clock reads, no allocations, and no I/O, and
    the tool's return value is identical either way (the log is written *after*
    the result is in hand and can only be dropped, never surfaced).

    SR-1795: every result passes through ``server_provenance.stamp`` — a
    ``server_staleness`` warning when this server's code is far behind
    ``origin/main`` or its checkout moved since start; a no-op otherwise.

    #656: a call with an argument the tool does not declare is refused by name
    before any of this runs (:mod:`.undeclared_args`).
    """
    _orig_tool = mcp_obj.tool

    def tool(*d_args, **d_kwargs):
        register = _orig_tool(*d_args, **d_kwargs)

        def decorator(fn):
            name = getattr(fn, "__name__", "?")
            tool_name = d_kwargs.get("name") or name

            if inspect.iscoroutinefunction(fn):
                @functools.wraps(fn)
                async def wrapped(*args, **kwargs):
                    log = _call_log.ACTIVE
                    t0 = _call_log.now() if log is not None else 0.0
                    raised = None
                    try:
                        _guard_path_kwargs(kwargs, name)
                        result = await fn(*args, **kwargs)
                    except Exception as exc:  # noqa: BLE001 — structured surface
                        raised = exc
                        result = _tool_error_result(exc)
                    if log is not None:
                        log.record(name, args, kwargs,
                                   (_call_log.now() - t0) * 1000.0,
                                   result, raised)
                    return _deliver(mcp_obj, tool_name, result, raised)
            elif _OFFLOAD_ENABLED:
                wrapped = _offloaded_wrapper(mcp_obj, fn, name, tool_name)
            else:
                @functools.wraps(fn)
                def wrapped(*args, **kwargs):
                    log = _call_log.ACTIVE
                    t0 = _call_log.now() if log is not None else 0.0
                    raised = None
                    try:
                        _guard_path_kwargs(kwargs, name)
                        result = fn(*args, **kwargs)
                    except Exception as exc:  # noqa: BLE001 — structured surface
                        raised = exc
                        result = _tool_error_result(exc)
                    if log is not None:
                        log.record(name, args, kwargs,
                                   (_call_log.now() - t0) * 1000.0,
                                   result, raised)
                    return _deliver(mcp_obj, tool_name, result, raised)
            register(wrapped)
            _refuse_undeclared(mcp_obj, tool_name)
            return fn

        return decorator

    mcp_obj.tool = tool


_install_structured_errors(mcp)

# SR-2584: a named tool profile (KICAD_MCP_TOOL_PROFILE) registers only its
# groups' tools. Outermost, so a withheld tool never gets a wrapper; a no-op
# under the default `all`.
from silkrein.server import tool_profiles as _tool_profiles  # noqa: E402

_tool_profiles.install(mcp, _tool_profiles.ACTIVE)



def _resolve_sch_pcb(project_path: str) -> tuple[Optional[Path], Optional[Path]]:
    """``(schematic, board)`` for a project path; ``None`` for one not there. The
    schematic is the one ``origin_schematic`` finds, so a routed board reads the
    sheet it was routed from (#194)."""
    from silkrein.core.schematic import origin_schematic
    p = Path(project_path)
    if p.suffix == ".kicad_pro":
        pcb = p.with_suffix(".kicad_pcb")
        return (origin_schematic(p), pcb if pcb.exists() else None)
    if p.suffix == ".kicad_sch":
        pcb = p.with_suffix(".kicad_pcb")
        return (p, pcb if pcb.exists() else None)
    if p.suffix == ".kicad_pcb":
        return (origin_schematic(p), p)
    raise ValueError(f"Unrecognized KiCad file type: {p}")



# --- helpers that were defined BETWEEN tool bodies in server.py; hoisted
# --- here in SR-604 because more than one domain calls them.
def _placer_config(placement: str = "cascade", *, refine: bool = False):
    """Map a JSON-facing placement strategy name to a ``BoardPlacerConfig``.

    Thin server-side wrapper over ``board_placer.placer_config`` (Phase 15
    slice 5) so the MCP tools take a simple ``placement`` string across the
    JSON boundary. Returns ``None`` for the byte-identical default cascade.
    """
    from silkrein.layout.authoring.pcb.board_placer import placer_config
    return placer_config(placement, refine=refine)



def _resolve_recipe(recipe):
    """Recipe arg → LayoutRecipe: bundled-library name, JSON path, or dict.

    The body moved to layout (:mod:`.authoring.recipes.considerations_report`)
    in SR-3091, so the placement grade's callers there need no server import.
    """
    from silkrein.layout.authoring.recipes.considerations_report import resolve_recipe
    return resolve_recipe(recipe)


def _considerations_score_dict(s) -> dict:
    """A :class:`ConsiderationScore` → agent-facing dict (moved to layout, SR-3091)."""
    from silkrein.layout.authoring.recipes.considerations_report import considerations_score_dict
    return considerations_score_dict(s)


def _datasheet_grade_dict(g) -> dict:
    """A grade summary + the full per-companion deviation list (agent-friendly)."""
    out = g.summary()
    out["deviations"] = [
        {"net_role": d.net_role, "role": d.role, "ref_angle_deg": d.ref_angle,
         "actual_angle_deg": round(d.actual_angle, 1),
         "angle_err_deg": round(d.angle_err_deg, 1),
         "radius_err": round(d.radius_err, 2)}
        for d in sorted(g.deviations, key=lambda d: -d.angle_err_deg)]
    return out


