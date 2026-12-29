"""External routers as plugins (SR-3283): any command-line router, by declaration.

SilkRein's router protocol (:mod:`.base`) is pcb in / pcb out. Before this
module only Freerouting and KiCadRoutingTools implemented it, and adding a
third router meant editing the engine switch, the MCP tool and the bench.
Here a router is a :class:`RouterSpec` — where its binary is, the argv that
runs it, what format it speaks — and one of two generic adapters turns the
spec into an :class:`~.base.AutorouterBackend`:

* :class:`ExternalDsnBackend` — a Specctra router (DSN in, SES out). It is a
  :class:`~.base.DsnRouterBackend`, so ``route_pcb`` drives the same
  :func:`~.orchestrator.autoroute` round-trip Freerouting uses: the plane-layer
  restriction (SR-1824), clearance padding, the hole guards, SES import and the
  KiCad-DRC grade all come for free.
* :class:`ExternalPcbBackend` — a router that reads and writes ``.kicad_pcb``
  itself. It runs in a scratch copy of the board with its ``.kicad_pro`` /
  ``.kicad_dru`` beside it (both tools measured here read net classes from
  there) and the result is copied to ``pcb_out``.

Built-in specs (:data:`BUILTIN_SPECS`) cover the three open-source routers
measured on 2026-12-06 — Topola, GridLess and Trouting. **Nothing is
downloaded**: an absent tool lists as ``available: False`` with the env var
that would point at it. More routers come from a JSON file named by
``$SILKREIN_ROUTERS`` (:func:`load_user_specs`), with no code change.

Every backend registered here is a valid ``engine=`` for ``autoroute`` and a
valid ``best`` arm (:func:`~.engines.route_with_engine`). Whatever the router
says about its own result, the verdict is KiCad's DRC in place after a refill.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import signal
import string
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

from silkrein.core.keepout_zone_flags import reopen_areas, shut_areas

from .. import router_settings as _settings
from .base import AutorouterResult, BackendCapabilities, register_backend
from .trouting_holes import stage_holes, unstage_holes

#: env var naming a JSON file of extra :class:`RouterSpec` dicts.
USER_SPECS_ENV = "SILKREIN_ROUTERS"
#: Trouting commit ``.github/provision_trouting.py`` installs: the one benched in
#: ``design/router_bench/2026-12-06-3283-external-routers.md``. Bump it with a
#: re-bench, not on its own.
PINNED_TROUTING_COMMIT = "f9c630f2bf95f21476fbf63c7ea54aecf137564a"  # 0.5.1 (SR-147)
PINNED_TROUTING_URL = "https://github.com/TommyHolt/trouting.git"
#: where the provisioner installs (``$TROUTING_HOME`` overrides it there)
TROUTING_HOME_DEFAULT = "~/.local/opt/trouting"

KINDS = ("dsn", "kicad_pcb")
#: how long a version / import probe may take before the tool is called absent.
PROBE_TIMEOUT_S = 20.0
LOG_TAIL = 4000


@dataclass(frozen=True)
class RouterSpec:
    """How to find and run one external router.

    ``argv`` is a template. Placeholders: ``{exe}`` (the resolved binary or
    script), ``{input}`` / ``{output}`` (DSN → SES, or ``.kicad_pcb`` →
    ``.kicad_pcb``), ``{project}`` (the ``.kicad_pro`` beside the input),
    ``{workdir}``, ``{python}`` (``python_env`` or this interpreter),
    ``{jobs}``, ``{tries}`` (options' ``tries``, else ``jobs``: one wave of
    parallel attempts, see :func:`_tries`) and ``{minutes}`` (from options /
    the time budget, less ``deadline_headroom_s``: see :func:`_minutes`), plus any key
    a ``prepare`` hook returns. ``exe`` is resolved from ``exe_env`` first,
    then ``exe_names`` on ``PATH``, then ``search_paths`` (``~`` expanded).

    ``prepare(input, workdir, options) -> {placeholder: value}`` and
    ``finish(output, stats) -> None`` are hooks for the built-ins only; a JSON
    spec is declarative.
    """

    name: str
    kind: str
    argv: tuple[str, ...]
    exe_env: str
    exe_names: tuple[str, ...] = ()
    search_paths: tuple[str, ...] = ()
    version_argv: tuple[str, ...] = ()
    python_env: str | None = None
    #: where to look for the ``{python}`` interpreter when ``python_env`` is unset
    #: (``~`` expanded); the first that exists wins, else this interpreter
    python_paths: tuple[str, ...] = ()
    #: module(s) the ``{python}`` interpreter must import, comma-separated
    python_requires: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    capabilities: dict[str, Any] = field(default_factory=dict)
    homepage: str = ""
    license: str = ""
    notes: str = ""
    default_jobs: int = 4
    #: seconds of the budget that ``{minutes}`` always leaves unused, for a
    #: router that reads its clock coarsely and writes only at the very end
    #: (Trouting, SR-3324). 0: the plain 80 % rule.
    deadline_headroom_s: float = 0.0
    prepare: Callable[[Path, Path, dict], dict] | None = None
    finish: Callable[[Path, dict], None] | None = None

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            msg = f"router {self.name!r}: kind must be one of {KINDS}, got {self.kind!r}"
            raise ValueError(msg)
        if "{input}" not in self.argv or "{output}" not in self.argv:
            msg = f"router {self.name!r}: argv must contain {{input}} and {{output}}"
            raise ValueError(msg)


# --------------------------------------------------------------------------
# discovery
# --------------------------------------------------------------------------

def resolve_exe(spec: RouterSpec) -> tuple[Path | None, str]:
    """``(path, how)`` of the router's binary, or ``(None, why not)``."""
    if spec.exe_env and (raw := os.environ.get(spec.exe_env)):
        p = Path(raw).expanduser()
        if p.exists():
            return p, f"${spec.exe_env}"
        return None, f"${spec.exe_env}={raw} does not exist"
    for name in spec.exe_names:
        if hit := shutil.which(name):
            return Path(hit), "PATH"
    for pat in spec.search_paths:
        p = Path(pat).expanduser()
        if p.exists():
            return p, "default location"
    where = ", ".join([f"${spec.exe_env}", *(f"`{n}` on PATH" for n in spec.exe_names),
                       *spec.search_paths])
    return None, f"{spec.name} not found (looked at {where})"


def resolve_python(spec: RouterSpec) -> str:
    if spec.python_env and (raw := os.environ.get(spec.python_env)):
        return str(Path(raw).expanduser())
    hits = [p for p in (Path(c).expanduser() for c in spec.python_paths) if p.exists()]
    return str(hits[0]) if hits else sys.executable


def _run_capture(argv: list[str], timeout: float, env: dict | None = None) -> tuple[int, str]:
    try:
        p = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, timeout=timeout, env=env, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return -1, f"{type(exc).__name__}: {exc}"
    return p.returncode, (p.stdout or "") + (p.stderr or "")


@cache
def _probe_import(python: str, module: str) -> tuple[bool, str]:
    """Can ``python`` import ``module``? Cached per process: a pcbnew import
    costs about a second and ``router_backends`` asks every time."""
    rc, out = _run_capture([python, "-c", f"import {module}"], PROBE_TIMEOUT_S)
    if rc == 0:
        return True, ""
    tail = out.strip().splitlines()[-1:] or [f"exit {rc}"]
    return False, f"{python} cannot import {module}: {tail[0][:160]}"


@cache
def _probe_version(argv: tuple[str, ...]) -> str:
    if not argv:
        return "unknown"
    rc, out = _run_capture(list(argv), PROBE_TIMEOUT_S)
    line = next((ln.strip() for ln in out.splitlines() if ln.strip()), "")
    return line[:80] if rc == 0 and line else "unknown"


# --------------------------------------------------------------------------
# running
# --------------------------------------------------------------------------

def _fill(argv: tuple[str, ...], values: dict[str, Any]) -> list[str]:
    fields = {f for tok in argv for _, f, _, _ in string.Formatter().parse(tok) if f}
    if missing := sorted(fields - set(values)):
        msg = f"argv placeholders {missing} have no value (known: {sorted(values)})"
        raise ValueError(msg)
    return [tok.format(**values) for tok in argv]


def run_router(argv: list[str], *, cwd: Path, timeout_s: float,
               env: dict[str, str] | None = None) -> dict:
    """Run ``argv`` in its own process group; on timeout the whole group is
    killed (a router's children — a worker pool, a sub-router — included).
    Returns ``{rc, timed_out, secs, log}``; ``log`` is the tail."""
    full_env = {**os.environ, **(env or {})}
    t0 = time.time()
    proc = subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, text=True, env=full_env,
                            start_new_session=True)
    timed_out = False
    try:
        log, _ = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        log, _ = proc.communicate()
    if isinstance(log, bytes):                      # see CLAUDE.md: TimeoutExpired
        log = log.decode(errors="replace")
    return {"rc": proc.returncode, "timed_out": timed_out,
            "secs": round(time.time() - t0, 1), "log": (log or "")[-LOG_TAIL:]}


def _tries(options: dict, jobs: int) -> int:
    """How many setups a portfolio router (Trouting) may try: one wave of
    ``jobs`` unless ``options["tries"]`` says otherwise (SR-3297).

    Trouting's ``--max-minutes`` is one deadline for all its setups, and it runs
    them ``--jobs`` at a time. Every setup that starts after the deadline still
    gets a 60 s floor plus a whole negotiation round (its clock is read only
    between rounds), and the board is written only when the last setup is done.
    On solar_charger a round takes 2-4 min, so its default 10 setups at
    ``--jobs 4`` ran 1140 s against a 12-minute ``--max-minutes`` and the 900 s
    kill found no board. With one wave every setup that runs gets the whole
    deadline and the run ends near it."""
    return max(1, int(options.get("tries") or jobs))


def _minutes(timeout_s: float, headroom_s: float = 0.0) -> int:
    """A router's own time limit, in whole minutes, inside our budget: 80 %,
    and at least ``headroom_s`` short of it, so it stops and writes before we
    kill it.

    The headroom is for a router that overruns its own limit and saves nothing
    when killed (SR-3324). Trouting gives each setup 90 % of ``--max-minutes``,
    checks the clock only between negotiation rounds (one takes 1-3 min on
    solar_charger) and then still runs an endgame, an apply and a DRC: at
    ``--max-minutes 12`` it wrote at 810 s, 90 s past its own limit. A kill
    that lands before the write leaves no board at all, so ``best`` loses the
    arm on exactly the boards only it routes fully. The plain 80 % rule leaves
    120 s at ``timeout_s=600``, about the overrun (measured: written at 547 s of
    600 under load 20-27, 53 s to spare); the headroom keeps the 180 s that left
    90 s to spare at 900 s on every budget below it."""
    return max(1, int(min(0.8 * timeout_s, timeout_s - headroom_s) // 60))


def _deadline(timeout_s: float, minutes: int, headroom_s: float) -> dict[str, Any]:
    """What the router was told against what it has, for the stats. ``tight``
    when its own limit leaves it less than ``headroom_s`` before the kill:
    an explicit ``options["minutes"]`` that large, or a budget too small for
    the headroom (the router still gets a minute)."""
    spare = round(timeout_s - 60.0 * minutes, 1)
    return {"timeout_s": timeout_s, "router_minutes": minutes,
            "headroom_s": headroom_s, "spare_s": spare,
            "tight": bool(headroom_s) and spare < headroom_s}


class _ExternalBase:
    """What both adapters share: discovery, availability, capabilities."""

    def __init__(self, spec: RouterSpec):
        self.spec = spec
        self.name = spec.name
        exe, _ = resolve_exe(spec)
        self.exe = exe
        self.version = _probe_version(self._version_argv()) if exe else "absent"

    def _version_argv(self) -> tuple[str, ...]:
        if not self.spec.version_argv or self.exe is None:
            return ()
        values = {"exe": str(self.exe), "python": resolve_python(self.spec)}
        return tuple(_fill(self.spec.version_argv, values))

    def available(self) -> tuple[bool, str]:
        exe, how = resolve_exe(self.spec)
        if exe is None:
            return False, how
        if self.spec.python_requires:
            ok, why = _probe_import(resolve_python(self.spec), self.spec.python_requires)
            if not ok:
                hint = f" (set ${self.spec.python_env})" if self.spec.python_env else ""
                return False, why + hint
        return True, f"{exe} (via {how})"

    def capabilities(self) -> BackendCapabilities:
        caps = {"full_board": True, **self.spec.capabilities}
        return BackendCapabilities(native_format=self.spec.kind, **caps)

    def describe(self) -> dict:
        """The spec as ``router_backends`` reports it (no callables)."""
        s = self.spec
        return {"kind": s.kind, "exe_env": s.exe_env, "homepage": s.homepage,
                "license": s.license, "notes": s.notes, "external": True}

    def _values(self, inp: Path, out: Path, workdir: Path, options: dict,
                timeout_s: float) -> dict[str, Any]:
        project = inp.with_suffix(".kicad_pro")
        return {"exe": str(self.exe), "input": str(inp), "output": str(out),
                "project": str(project), "workdir": str(workdir),
                "python": resolve_python(self.spec),
                "jobs": (jobs := int(options.get("jobs") or self.spec.default_jobs)),
                "tries": _tries(options, jobs),
                "minutes": int(options.get("minutes")
                               or _minutes(timeout_s, self.spec.deadline_headroom_s))}

    def _run(self, inp: Path, out: Path, workdir: Path, options: dict,
             timeout_s: float) -> tuple[dict, dict]:
        options = _settings.external_options(self.name, options, self.spec.argv)
        values = self._values(inp, out, workdir, options, timeout_s)
        stats: dict[str, Any] = {}
        if self.spec.prepare:
            values.update(self.spec.prepare(inp, workdir, options))
            stats["prepared"] = {k: v for k, v in values.items()
                                 if k not in ("exe", "python", "workdir")}
        argv = _settings.external_argv(self.name, self.exe, _fill(self.spec.argv, values), workdir)
        argv += [str(a) for a in options.get("extra_args") or []]
        run = run_router(argv, cwd=workdir, timeout_s=timeout_s, env=self.spec.env)
        _settings.external_read_back(self.name, run["log"])
        stats.update(argv=argv, rc=run["rc"], timed_out=run["timed_out"],
                     router_secs=run["secs"])
        if any("{minutes}" in tok for tok in self.spec.argv):
            stats["deadline"] = _deadline(timeout_s, values["minutes"],
                                          self.spec.deadline_headroom_s)
        return run, stats


class ExternalDsnBackend(_ExternalBase):
    """A Specctra router behind :func:`~.orchestrator.autoroute` (DSN → SES)."""

    def route(self, dsn_path: Path, out_dir: Path, options: dict | None = None,
              timeout_s: float = 600.0) -> AutorouterResult:
        ok, reason = self.available()
        if not ok:
            return AutorouterResult(ok=False, backend=self.name, reason=reason)
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        ses = out_dir / (Path(dsn_path).stem + ".ses")
        ses.unlink(missing_ok=True)
        run, stats = self._run(Path(dsn_path), ses, out_dir, options or {}, timeout_s)
        if self.spec.finish and ses.exists():
            self.spec.finish(ses, stats)
        if not ses.exists():
            why = ("timed out" if run["timed_out"] else f"exit {run['rc']}") + \
                  " before writing a session file"
            return AutorouterResult(ok=False, backend=self.name, log=run["log"],
                                    stats=stats, reason=f"{self.name} {why}")
        return AutorouterResult(ok=True, backend=self.name, ses_path=ses,
                                log=run["log"], stats=stats)

    def route_pcb(self, pcb_in: Path, pcb_out: Path, *, nets: list | None = None,
                  locked_nets: list | None = None, options: dict | None = None,
                  timeout_s: float = 600.0) -> AutorouterResult:
        from .orchestrator import autoroute  # lazy, as FreeroutingJarBackend does
        options = options or {}
        res = autoroute(pcb_in, self, options=options, out_pcb=pcb_out,
                        timeout_s=timeout_s, verify=False,
                        allow_plane_layer_routing=bool(options.get("allow_plane_layer_routing")))
        br = res.get("backend_result") or {}
        stats = dict(br.get("stats") or {})
        if res.get("plane_layers") is not None:
            stats["plane_layers"] = res["plane_layers"]
        if nets:
            stats["nets_arg_ignored"] = list(nets)
        if locked_nets:
            stats["locked_nets_arg_ignored"] = list(locked_nets)
        return AutorouterResult(
            ok=bool(res.get("ok")), backend=self.name,
            pcb_out=Path(res["pcb_out"]) if res.get("pcb_out") else None,
            ses_path=Path(br["ses_path"]) if br.get("ses_path") else None,
            log=br.get("log", ""), stats=stats, reason=res.get("reason"))


class ExternalPcbBackend(_ExternalBase):
    """A router that reads and writes ``.kicad_pcb`` itself."""

    def route_pcb(self, pcb_in: Path, pcb_out: Path, *, nets: list | None = None,
                  locked_nets: list | None = None, options: dict | None = None,
                  timeout_s: float = 600.0) -> AutorouterResult:
        ok, reason = self.available()
        if not ok:
            return AutorouterResult(ok=False, backend=self.name, reason=reason)
        options = options or {}
        pcb_in, pcb_out = Path(pcb_in).resolve(), Path(pcb_out)
        with tempfile.TemporaryDirectory(prefix=f"silkrein_{self.name}_") as td:
            work = Path(td)
            inp = work / pcb_in.name
            shutil.copy(pcb_in, inp)
            for ext in (".kicad_pro", ".kicad_dru"):
                side = pcb_in.with_suffix(ext)
                if side.exists():
                    shutil.copy(side, inp.with_suffix(ext))
            out = work / f"{pcb_in.stem}.{self.name}.kicad_pcb"
            shut = shut_areas(inp)           # this router reads the zone, not the rule
            run, stats = self._run(inp, out, work, options, timeout_s)
            reopen_areas(out, shut)
            if self.spec.finish:
                self.spec.finish(out, stats)
            if nets:
                stats["nets_arg_ignored"] = list(nets)
            if locked_nets:
                stats["locked_nets_arg_ignored"] = list(locked_nets)
            prep = stats.get("prepared") or {}
            stats["plane_layers"] = _plane_report(
                pcb_in, out, options, priced=bool(prep.get("plane_layers")),
                unpriced=prep.get("plane_layers_not_named"))
            if not out.exists():
                why = ("timed out" if run["timed_out"] else f"exit {run['rc']}") + \
                      " before writing a board"
                return AutorouterResult(ok=False, backend=self.name, log=run["log"],
                                        stats=stats, reason=f"{self.name} {why}")
            pcb_out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(out, pcb_out)
        for ext in (".kicad_pro", ".kicad_dru"):
            side = pcb_in.with_suffix(ext)
            if side.exists():
                shutil.copy(side, pcb_out.with_suffix(ext))
        return AutorouterResult(ok=True, backend=self.name, pcb_out=pcb_out,
                                log=run["log"], stats=stats)


def _plane_report(pcb_in: Path, out: Path, options: dict, *,
                  priced: bool = False, unpriced: list[str] | None = None) -> dict | None:
    """SR-1824 for a router SilkRein cannot hold off the planes: what it laid on
    the plane layers, reported (never prevented). ``priced``: the router was
    told the plane layers and charged for them (Trouting, SR-3323), which steers
    it but does not forbid them; ``best`` vetoes what is left (SR-3323).
    ``unpriced``: the plane layers it could not be told (#611)."""
    why = ("the plane layers are priced (--plane-cost), not forbidden: the router "
           "may still use one where it has no other way" if priced else
           "an external .kicad_pcb router is not steered off plane layers; what it "
           "laid there is counted, not prevented")
    if unpriced:
        why += ("; not priced, because the router cannot be given their names: "
                + ", ".join(unpriced))
    try:
        from .plane_layers import detect_plane_layers, plane_layer_report
        info = detect_plane_layers(pcb_in)
        return plane_layer_report(
            info, pcb_in, out if out.exists() else None,
            allow_routing=bool(options.get("allow_plane_layer_routing")), restricted=False,
            unrestricted_reason=why)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:  # never fail a route
        return {"error": f"{type(exc).__name__}: {exc}"}


def make_backend(spec: RouterSpec) -> ExternalDsnBackend | ExternalPcbBackend:
    return ExternalDsnBackend(spec) if spec.kind == "dsn" else ExternalPcbBackend(spec)


# --------------------------------------------------------------------------
# Topola's hooks: its DSN reader is stricter than KiCad's writer, its CLI
# default is a one-layer planar route, and its SES echoes fixed geometry.
# --------------------------------------------------------------------------

_VIA_TYPE = re.compile(r"(\(via\b[^\n]*?)\s*\(type\s+(?:fix|protect|route)\)")
_USE_LAYER_SCOPE = r'\(use_layer\b(?:"[^"]*"|[^()"])*\)'
#: A ``use_layer`` on a line of its own, else one that shares its line (a class
#: the DSN augment or a routing intent wrote keeps its circuit on one line).
_USE_LAYER = re.compile(rf"^\s*{_USE_LAYER_SCOPE}\s*\n|\s*{_USE_LAYER_SCOPE}", re.MULTILINE)
_ZERO_WIRE = re.compile(r'\(wire\s*\(path\s+(?:"[^"]*"|\S+)\s+0(?:\.0*)?\s[^()]*\)\s*\)')


def topola_dsn_text(text: str) -> str:
    """KiCad's DSN, in the dialect Topola's parser accepts (measured on
    2026-12-06, Topola 2d92f8d): no ``(type …)`` on a via (it requires one on a
    wire, so those stay) and no per-class ``(use_layer …)``."""
    return _USE_LAYER.sub("", _VIA_TYPE.sub(r"\1", text))


def _dsn_rule(text: str, key: str, default: float) -> float:
    """The structure's default ``(rule …)`` value of ``key`` — the first
    ``(key N)`` with no ``(type …)`` qualifier (a typed clearance such as
    ``(clearance 50 (type smd_smd))`` is a pair rule, not the default)."""
    s = text.find("(structure")
    r = text.find("(rule", s) if s >= 0 else -1
    if r < 0:
        return default
    depth, end = 0, len(text)
    for i in range(r, len(text)):
        depth += {"(": 1, ")": -1}.get(text[i], 0)
        if depth == 0:
            end = i
            break
    m = re.search(rf"\({key}\s+([\d.]+)\s*\)", text[r:end])
    return float(m.group(1)) if m else default


def topola_command(text: str, *, width: float | None = None,
                   clearance: float | None = None) -> dict:
    """Topola's command file for a multilayer autoroute of every netted pin.

    The selection is every pin of the DSN's network crossed with every signal
    layer; Topola skips the pairs a pad does not have. ``width`` /
    ``clearance`` default to the DSN's own structure rule (DSN units)."""
    layers = [t.strip('"') for t in re.findall(
        r'\(layer\s+("[^"]*"|[^\s")]+)\s*\(type\s+signal\)', text)]
    i = text.find("(network")
    pins = sorted({p.strip('"') for blk in re.findall(r"\(pins\s+([^)]*)\)", text[i:])
                   for p in blk.split()}) if i >= 0 else []
    width = width or _dsn_rule(text, "width", 200.0)
    clearance = clearance or _dsn_rule(text, "clearance", 200.0)
    planar = {"principal_layer": 0, "presort_by": "RatlineIntersectionCountAndLength",
              "permutate": True,
              "router": {"routed_band_width": width, "wrap_around_bands": True,
                         "squeeze_through_under_bends": True},
              "timeout": {"initial": 1.0, "progress_bonus": 0.005}}
    opts = {"anterouter": {"fanout_clearance": clearance}, "planar": planar,
            "timeout": {"initial": 10.0, "progress_bonus": 0.15}}
    sel = [{"pin": p, "layer": layer} for p in pins for layer in layers]
    return {"done": [{"MultilayerAutoroute": [sel, opts]}], "undone": []}


def _topola_prepare(dsn: Path, workdir: Path, options: dict) -> dict:
    original = dsn.read_text(errors="replace")
    text = topola_dsn_text(original)
    fixed = workdir / f"{dsn.stem}.topola.dsn"
    fixed.write_text(text)
    cmd = workdir / f"{dsn.stem}.topola.cmd"
    cmd.write_text(json.dumps(topola_command(
        text, width=options.get("width"), clearance=options.get("clearance"))))
    return {"input": str(fixed), "cmd": str(cmd),
            "use_layer_dropped": len(_USE_LAYER.findall(original))}


def _topola_finish(ses: Path, stats: dict) -> None:
    """Drop zero-width wires: Topola writes every netted primitive it holds,
    the pads' and the fixed copper's outlines included, at width 0. They are
    not copper and would import as 0 mm tracks."""
    text = ses.read_text(errors="replace")
    clean, n = _ZERO_WIRE.subn("", text)
    if n:
        ses.write_text(clean)
    stats["zero_width_wires_dropped"] = n


# --------------------------------------------------------------------------
# Trouting's hook: name the board's plane layers (SR-3323, SR-147)
# --------------------------------------------------------------------------

def _trouting_prepare(pcb: Path, workdir: Path, options: dict) -> dict:
    """``{plane_layers}`` for Trouting's ``--plane-layers`` (SR-3323).

    Left to itself, ``--plane-cost 1000`` prices Trouting's OWN guess of the
    plane layers — one per poured net, the lowest within 10 % of its biggest
    pour — and on solar_charger that is ``B.Cu`` (GND pours every layer), so its
    inner planes took 374-413 signal segments. ``--plane-layers`` (Trouting
    0.5.1, upstream TommyHolt/trouting#5) names the layers
    :func:`.plane_layers.detect_plane_layers` finds instead: the SR-1824 rule
    Freerouting and KRT are held to. With ``allow_plane_layer_routing`` it names
    none, so no layer is priced.

    Trouting knows a layer by the name pcbnew gives it, which is the user name
    of a renamed layer; a name it does not know makes it exit before routing
    (#611). A name the option cannot carry (it is a comma list, and the items
    are stripped) is left out and listed in ``plane_layers_not_named``: that
    layer goes unpriced, which ``best``'s plane veto still judges.

    ``hole_rule_told``: the board's hole rule, where Trouting has to be told it
    (:func:`.trouting_holes.stage_holes`, #491). Only on our own copy."""
    told = stage_holes(pcb) if pcb.resolve().parent == workdir.resolve() else None
    holes = {"hole_rule_told": told} if told else {}
    if options.get("allow_plane_layer_routing"):
        return {"plane_layers": "", **holes}
    from .plane_layers import detect_plane_layers, layer_user_names
    layers = detect_plane_layers(pcb)["layers"]
    user = layer_user_names(pcb.read_text(errors="replace")) if layers else {}
    names = {layer: user.get(layer, layer) for layer in layers}
    skipped = [layer for layer, n in names.items() if "," in n or n != n.strip()]
    out: dict[str, Any] = {
        "plane_layers": ",".join(n for layer, n in names.items() if layer not in skipped)}
    if skipped:
        out["plane_layers_not_named"] = skipped
    return {**out, **holes}


def _trouting_finish(out: Path, stats: dict) -> None:
    """Take back what ``_trouting_prepare`` wrote on the pads; with no board written, only
    drop the notes for it from the report."""
    told = (stats.get("prepared") or {}).get("hole_rule_told") or {}
    undo = told.pop("undo", None)
    if undo and out.exists():
        text, told["pads_restored"] = unstage_holes(out.read_text(errors="replace"), undo)
        out.write_text(text)


# --------------------------------------------------------------------------
# the built-ins and user specs
# --------------------------------------------------------------------------

BUILTIN_SPECS: tuple[RouterSpec, ...] = (
    RouterSpec(
        name="topola", kind="dsn",
        argv=("{exe}", "{input}", "-c", "{cmd}", "-o", "{output}"),
        exe_env="TOPOLA_BIN", exe_names=("topola",),
        search_paths=("~/.cargo/bin/topola", "~/.local/opt/topola/topola"),
        version_argv=("{exe}", "--version"),
        prepare=_topola_prepare, finish=_topola_finish,
        homepage="https://codeberg.org/topola/topola", license="MIT",
        notes="topological (rubber-band) router, work in progress; "
              "cargo install --locked --path crates/topola-cli"),
    RouterSpec(
        name="gridless", kind="kicad_pcb",
        argv=("{exe}", "route", "{input}", "-o", "{output}", "--keep-existing",
              "--project", "{project}"),
        exe_env="GRIDLESS_BIN", exe_names=("gridless",),
        search_paths=("~/.cargo/bin/gridless", "~/.local/opt/gridless/gridless"),
        version_argv=("{exe}", "--version"),
        capabilities={"diff_pair": True},
        homepage="https://github.com/bat654321/GridLess", license="MIT",
        notes="gridless topological router, reads .kicad_pro net classes; cargo build --release"),
    RouterSpec(
        name="trouting", kind="kicad_pcb",
        argv=("{python}", "{exe}", "{input}", "-o", "{output}", "--keep-tracks",
              "--no-suggest", "--plane-cost", "1000", "--plane-layers={plane_layers}",
              "--jobs", "{jobs}",
              "--tries", "{tries}", "--max-minutes", "{minutes}"),
        prepare=_trouting_prepare, finish=_trouting_finish,
        # SR-3324: writes only at the very end, ~90 s past --max-minutes on
        # solar_charger, and nothing when killed
        deadline_headroom_s=180.0,
        exe_env="TROUTING", exe_names=("trouting.py",),
        search_paths=(f"{TROUTING_HOME_DEFAULT}/src/trouting.py",),
        python_env="TROUTING_PYTHON",
        python_paths=(f"{TROUTING_HOME_DEFAULT}/bin/trouting-python",),
        python_requires="pcbnew, numpy, scipy, shapely, PIL",
        homepage="https://github.com/TommyHolt/trouting", license="MIT",
        notes="PathFinder router; needs a Python with KiCad's pcbnew plus numpy, scipy, "
              "shapely, Pillow. `.github/provision_trouting.py` installs the pinned "
              "commit and that Python's launcher under ~/.local/opt/trouting"),
)

_SPEC_FIELDS = {"name", "kind", "argv", "exe_env", "exe_names", "search_paths",
                "version_argv", "python_env", "python_paths", "python_requires", "env",
                "capabilities", "homepage", "license", "notes", "default_jobs",
                "deadline_headroom_s"}


def spec_from_dict(d: dict) -> RouterSpec:
    """A declarative spec (no hooks) from a JSON object."""
    unknown = set(d) - _SPEC_FIELDS
    if unknown:
        msg = f"router spec {d.get('name')!r}: unknown keys {sorted(unknown)}"
        raise ValueError(msg)
    kw = dict(d)
    for k in ("argv", "exe_names", "search_paths", "version_argv", "python_paths"):
        if k in kw:
            kw[k] = tuple(kw[k])
    caps = kw.get("capabilities") or {}
    bad = set(caps) - set(BackendCapabilities.__dataclass_fields__) - {"native_format"}
    if bad:
        msg = f"router spec {d.get('name')!r}: unknown capabilities {sorted(bad)}"
        raise ValueError(msg)
    kw.setdefault("exe_env", f"{str(kw.get('name', 'ROUTER')).upper()}_BIN")
    return RouterSpec(**kw)


def load_user_specs(path: str | os.PathLike | None = None) -> tuple[list[RouterSpec], list[str]]:
    """``(specs, errors)`` from ``path`` or ``$SILKREIN_ROUTERS`` — a JSON list
    of spec objects, or ``{"routers": [...]}``. A bad entry is reported in
    ``errors`` and skipped; it never stops the others from registering."""
    path = path or os.environ.get(USER_SPECS_ENV)
    if not path:
        return [], []
    try:
        data = json.loads(Path(path).expanduser().read_text())
    except (OSError, ValueError) as exc:
        return [], [f"{path}: {type(exc).__name__}: {exc}"]
    items = data.get("routers", []) if isinstance(data, dict) else data
    errors: list[str] = []
    parsed = [_spec_or_error(item, errors) for item in (items if isinstance(items, list) else [])]
    return [s for s in parsed if s is not None], errors


def _spec_or_error(item: Any, errors: list[str]) -> RouterSpec | None:
    try:
        return spec_from_dict(item)
    except (TypeError, ValueError, AttributeError) as exc:
        errors.append(str(exc))
        return None


#: names the engine switch owns; an external spec may not take one.
RESERVED = frozenset({"freerouting", "kicad-routing-tools", "krt", "krt_guarded",
                      "krt_then_fr", "best",
                      # SR-3389: the two-stage pipelines (:data:`.hybrid.HYBRIDS`)
                      "trouting_then_fr", "trouting_then_krt", "fr_then_trouting",
                      "krt_then_trouting", "gridless_then_fr", "gridless_then_trouting"})
_LOADED: dict[str, RouterSpec] = {}
LOAD_ERRORS: list[str] = []


def register_external_routers(user_path: str | os.PathLike | None = None) -> list[str]:
    """Register the built-ins and ``$SILKREIN_ROUTERS``; returns the names.
    A user spec may replace a built-in of the same name (to change its argv)."""
    user, errors = load_user_specs(user_path)
    LOAD_ERRORS[:] = errors
    for spec in (*BUILTIN_SPECS, *user):
        if spec.name in RESERVED:
            LOAD_ERRORS.append(f"router spec {spec.name!r}: name is reserved")
            continue
        _LOADED[spec.name] = spec
        register_backend(spec.name, lambda s=spec: make_backend(s))
    return sorted(_LOADED)


def external_spec(name: str) -> RouterSpec | None:
    return _LOADED.get(name)


def external_names() -> tuple[str, ...]:
    return tuple(sorted(_LOADED))
