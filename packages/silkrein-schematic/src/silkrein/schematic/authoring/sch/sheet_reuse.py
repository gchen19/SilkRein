"""Keep a drawn sheet, or its selected lever combo, when its inputs are unchanged (SR-3275).

Measured for SR-3260 on the paid panel: 82 % of ``build_project`` CPU time is lever
selection, 20 of 92 builds redrew a sheet that came out byte-identical, and a build's
own ``lever_selection.combo`` run with no selection reproduces its sheet byte for byte
in 1-6 pipeline passes instead of 17-93. So each sheet the bridge writes gets a record
beside it, ``<sheet>.kicad_mcp.reuse.json``, and the next build of that sheet is one of:

``kept``      the record's file key matches and the sheet on disk has the recorded
              hash: nothing is run, the recorded result is returned.
``pinned``    a run key matches: the pipeline runs under the recorded combo, with no
              selection, rescue or ship guard, and the sheet is serialized as always.
``one_pass``  every part carries ``sch_at_mm``: drawn once, with no search (:mod:`.one_pass`).
``searched``  anything else — the full build, exactly as before SR-3275.

**The keys are what the stage reads, taken whole.** The run key hashes the spec dict
the bridge hands the pipeline, the budget, the pinned levers and context, the lever
defaults and selection limits as they are at run time, the source of every
``silkrein`` package with its version, the stock symbol libraries' identity, the
environment switches, and this process's string-hash seed. Three things are left out,
each because nothing in this package reads it — ``tests/test_sheet_reuse_3275.py``
scans the package for a read and holds the bytes against a forced search: the
top-level ``board`` block and a part's ``pcb_at_mm`` / ``pcb_rotation_deg`` (the board
pose). A part's ``at_mm`` and ``rotation_deg`` are IN: the placer seeds from both, and
moving one part 5 mm changes the sheet and can change the selected combo. So are
``sch_at_mm`` / ``sch_rotation_deg`` (#404): the bridge hands the pipeline the
schematic view, where they stand in for the first two. A field
nobody has classified is in the key, because a missed search is a wrong drawing and an
extra search is only slow. The file key adds
the rest of the bridge call — sheet uuid, hierarchy and label promotion arguments, the
lock pins a hand edit moves, ``preserve_edits``, the output path.

**The hash seed is in the key** because sch_gd's soft geometry is not proven the same
under every ``PYTHONHASHSEED`` (``selection.py`` says so), and the bar is the bytes a
full search would write *in this process*. A server started with a fixed seed reuses
across restarts; one with a random seed reuses for as long as it lives.

**Why a sidecar and not the lock.** The lock is the edit-preservation contract: it is
not created under ``preserve_edits=False`` (one already there is refreshed, SR-3357), it
is rewritten by every build, and deleting it changes what the next build does. This
record is a cache: it must survive ``preserve_edits=False``, and deleting it must cost
a search and nothing else.

**Placed captions.** ``build_project`` moves the captions of the finished sheet
(:mod:`.caption_place`), so the file that ships is not the one :meth:`Session.finish`
recorded. :func:`record_captions` then moves the recorded hash onto the shipped file and
stores the pass's report beside it, provided the pass read the very file recorded (a sheet
another pass rewrote in between, e.g. ``package_pin_numbers``, stays unrecorded and is
rebuilt as ``pinned``, as before). A build that wants no captions placed does not take
such a sheet for ``kept``; neither does one with another kicad-cli, whose plot the places
were measured on. :func:`placed_captions` gives the stored report back, so a kept sheet is
not measured again.

The policy is a context variable so the hierarchy and the single sheet take the same
path without a new keyword on every layer: ``off`` (the default for a direct
``build_sch`` call — no record read or written, nothing changes), ``auto``
(``build_project``'s default) and ``search`` (run the full build, still record it).
"""
from __future__ import annotations

import contextlib
import hashlib
import inspect
import json
import os
import re
import sys
from contextvars import ContextVar
from pathlib import Path

from silkrein.core.authoring.sch.pose import SCH_POSE_KEYS

from . import one_pass

SCHEMA = 1
SUFFIX = ".kicad_mcp.reuse.json"
#: the spec keys the sheet does not depend on (module docstring).
SPEC_KEYS_NOT_READ = ("board",)
PART_KEYS_NOT_READ = ("pcb_at_mm", "pcb_rotation_deg")
#: how many run records a sheet keeps (an agent flipping between two specs).
MAX_RUNS = 8
_ENV_PREFIXES = ("KICAD", "SCH_GD", "MCR_", "SILKREIN_")
_ENV_IGNORED = ("SILKREIN_NO_NICE", "KICAD_MCP_REFINE_STATS_FILE",
                "KICAD_MCP_CALL_LOG")

_POLICY: ContextVar[str] = ContextVar("sheet_reuse_policy", default="off")
#: whether the caller places the captions of the sheet it gets
_CAPTIONS: ContextVar[bool] = ContextVar("sheet_reuse_captions", default=False)


@contextlib.contextmanager
def policy(value: str, *, captions: bool = False):
    """Run the block under ``off`` / ``auto`` / ``search`` (module docstring).
    ``captions``: the caller places the captions of the sheet afterwards."""
    if value not in ("off", "auto", "search"):
        msg = f"sheet reuse policy must be 'off', 'auto' or 'search'; got {value!r}"
        raise ValueError(msg)
    token, wanted = _POLICY.set(value), _CAPTIONS.set(captions)
    try:
        yield
    finally:
        _CAPTIONS.reset(wanted)
        _POLICY.reset(token)


def policy_for(reuse_schematic) -> str:
    """``build_project``'s ``reuse_schematic`` as a policy: ``"search"`` redraws every
    sheet from a full search; ``False`` (the default) and ``True`` (SR-1231's keep-on-
    netlist-match, decided before the sheet is built) take the automatic path."""
    if reuse_schematic not in (True, False, "search"):
        msg = f"reuse_schematic must be True, False or 'search'; got {reuse_schematic!r}"
        raise ValueError(msg)
    return "search" if reuse_schematic == "search" else "auto"


def policy_of(opts):
    """:func:`policy` as ``build_project``'s options ask for it."""
    return policy(policy_for(opts.reuse_schematic), captions=opts.place_captions)


def record_path(sch_path: Path | str) -> Path:
    p = Path(sch_path)
    return p.with_name(p.stem + SUFFIX)


# -- what the key is made of --------------------------------------------------------

def _digest(obj) -> str:
    blob = json.dumps(obj, sort_keys=True, default=_plain, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()


def _plain(obj):
    """JSON form of the few non-JSON values a key holds; anything else is a bug."""
    if isinstance(obj, (set, frozenset)):
        return sorted(obj, key=repr)
    if isinstance(obj, (tuple, Path)):
        return list(obj) if isinstance(obj, tuple) else str(obj)
    msg = f"sheet_reuse: cannot key on {type(obj).__name__}"
    raise TypeError(msg)


def spec_for_key(spec: dict) -> dict:
    """``spec`` without the keys the sheet does not depend on."""
    out = {k: v for k, v in spec.items() if k not in SPEC_KEYS_NOT_READ}
    out["parts"] = [{k: v for k, v in p.items() if k not in PART_KEYS_NOT_READ}
                    if isinstance(p, dict) else p for p in spec.get("parts") or ()]
    return out


def _versions() -> dict[str, str]:
    """Each ``silkrein`` package's version: its ``pyproject.toml`` in a checkout, the
    installed metadata otherwise."""
    import importlib.metadata

    import silkrein
    found: dict[str, str] = {}
    for root in silkrein.__path__:
        pyproject = Path(root).parent.parent / "pyproject.toml"
        if pyproject.is_file():
            text = pyproject.read_text()
            name = re.search(r'^name\s*=\s*"([^"]+)"', text, re.MULTILINE)
            ver = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
            if name and ver:
                found[name.group(1)] = ver.group(1)
    if not found:
        for dist in importlib.metadata.distributions():
            name = dist.metadata["Name"] or ""
            if name.startswith("silkrein"):
                found[name] = dist.version
    return found


def _source_digest() -> str:
    """One hash over every ``.py`` of every ``silkrein`` package (about 16 MB, 0.1 s).

    A version number does not move between releases; in a checkout the source does."""
    import silkrein
    h = hashlib.sha256()
    for root in sorted(silkrein.__path__):
        for path in sorted(Path(root).rglob("*.py")):
            h.update(str(path.relative_to(root)).encode())
            h.update(path.read_bytes())
    return h.hexdigest()


def _symbol_libraries() -> list:
    """Identity of the stock symbol libraries the catalog can load from."""
    from silkrein.core.kicad_install import fixed_stock_symbol_roots
    out = []
    for root in fixed_stock_symbol_roots():
        try:
            stats = [p.stat() for p in sorted(root.glob("*.kicad_sym"))]
        except OSError:
            continue
        if stats:
            out.append([str(root), len(stats), sum(s.st_size for s in stats),
                        max(s.st_mtime_ns for s in stats)])
    return out


_CODE: dict = {}


def code_fingerprint() -> dict:
    """What the installed code is: versions, source, symbol libraries. Once per process."""
    if not _CODE:
        _CODE.update(schema=SCHEMA, versions=_versions(), source=_source_digest(),
                     symbols=_symbol_libraries(), python=list(sys.version_info[:3]))
    return _CODE


def _simple(value) -> bool:
    if value is None or isinstance(value, (bool, int, float, str)):
        return True
    if isinstance(value, (tuple, list, set, frozenset)):
        return all(_simple(v) for v in value)
    if isinstance(value, dict):
        return all(isinstance(k, str) and _simple(v) for k, v in value.items())
    return False


def _constants(module) -> dict:
    """A module's upper-case constants that are plain data (limits, candidate tables).
    The memos share the naming and fill as builds run, so they are not inputs."""
    return {name: value for name, value in vars(module).items()
            if name.lstrip("_").isupper() and "CACHE" not in name and "MEMO" not in name
            and _simple(value)}


def lever_defaults() -> dict:
    """The lever defaults and selection limits as they are NOW (a monkeypatched or
    reconfigured value is a different pipeline, whatever the source says)."""
    from ..sch_gd import glue, registry, selection, work_bound
    from ..sch_gd.layer1_geometry import legibility_refine
    sig = inspect.signature(glue._run_once)
    return {
        "run_once": {n: repr(p.default) for n, p in sig.parameters.items()
                     if p.default is not inspect.Parameter.empty},
        "selection": _constants(selection), "registry": _constants(registry),
        "work_bound": _constants(work_bound),
        "legibility_refine": _constants(legibility_refine),
    }


def _environment() -> dict:
    return {k: v for k, v in os.environ.items()
            if k.startswith(_ENV_PREFIXES) and not k.startswith(_ENV_IGNORED)}


def _hash_seed() -> int:
    """This process's string-hash seed, as the hash of a fixed string."""
    return hash("silkrein sheet reuse")


def run_key(spec: dict, budget_kw: dict, lever_kw: dict) -> str:
    """Key of one pipeline run: everything ``run_on_spec`` is a function of."""
    return _digest({
        "spec": spec_for_key(spec), "budget": budget_kw, "levers": lever_kw,
        "defaults": lever_defaults(), "code": code_fingerprint(),
        "env": _environment(), "hash_seed": _hash_seed(),
    })


def unposed_key(spec: dict, lever_kw: dict) -> str:
    """Key of a sheet whatever its poses: :func:`run_key` without the parts' schematic
    poses, and without the hash seed, since no byte is promised from it."""
    bare = spec_for_key(spec)
    posed = (*SCH_POSE_KEYS, "at_mm", "rotation_deg")
    bare["parts"] = [{k: v for k, v in p.items() if k not in posed}
                     if isinstance(p, dict) else p for p in bare["parts"]]
    return _digest({"spec": bare, "levers": lever_kw, "defaults": lever_defaults(),
                    "code": code_fingerprint(), "env": _environment()})


def file_key(spec: dict, budget_kw: dict, lever_kw: dict, bridge: dict) -> str:
    """Key of one emitted sheet: the run plus the rest of the bridge call."""
    return _digest({"run": run_key(spec, budget_kw, lever_kw), "bridge": bridge})


def sheet_sha(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def follow_edit(sch_path: Path, before: str | None) -> None:
    """A build step rewrote the sheet it had just recorded: record the new file, so the
    next build still knows it. ``before`` is the file's hash ahead of that step; a sheet
    the record did not name stays unknown."""
    path = record_path(sch_path)
    record = _load(path)
    entry = record.get("file") or {}
    if before and entry.get("sha256") == before:
        entry["sha256"] = sheet_sha(sch_path)
        with contextlib.suppress(OSError):
            path.write_text(json.dumps(record, indent=1) + "\n")


# -- the record ---------------------------------------------------------------------

def _load(path: Path) -> dict:
    try:
        rec = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return rec if isinstance(rec, dict) and rec.get("schema") == SCHEMA else {}


def _listed(value):
    """``value`` with tuples as lists — what a JSON round trip makes of it."""
    if isinstance(value, (list, tuple)):
        return [_listed(v) for v in value]
    if isinstance(value, dict):
        return {k: _listed(v) for k, v in value.items()}
    return value


def _storable(result: dict) -> dict | None:
    """``result`` as JSON gives it back, or ``None`` when JSON would change it (a
    non-string key, an object): then the sheet is never ``kept``, only ``pinned``."""
    try:
        back = json.loads(json.dumps(result))
    except (TypeError, ValueError):
        return None
    return back if back == _listed(result) else None


def carry_runs(src: Path | str, dst: Path | str, sheets=None) -> list[str]:
    """Copy the recorded RUNS (combo per run key) of every sheet recorded in directory
    ``src`` — or of ``sheets`` only — into ``dst``'s records; the sheets carried.

    #456: a sheet laid out in a scratch directory (``authored_split_gate``'s probe) is
    the same pipeline run as the shipped one, so its recorded combo rebuilds it without
    a search. The file entry stays behind: it describes a file in ``src``, so a carried
    sheet is ``pinned`` at most, never ``kept``, and no hand edit travels with it."""
    src, dst = Path(src), Path(dst)
    carried = []
    for rec in sorted(src.glob(f"*{SUFFIX}")):
        name = rec.name[:-len(SUFFIX)]
        runs = (_load(rec).get("runs") or {}) if sheets is None or name in sheets else {}
        if not runs:
            continue
        have = _load(dst / rec.name)
        merged = {**(have.get("runs") or {}), **runs}
        for stale in list(merged)[:max(0, len(merged) - MAX_RUNS)]:
            del merged[stale]
        with contextlib.suppress(OSError):    # a cache that cannot be written is no cache
            dst.mkdir(parents=True, exist_ok=True)
            (dst / rec.name).write_text(
                json.dumps({**have, "schema": SCHEMA, "runs": merged}, indent=1) + "\n")
            carried.append(name)
    return carried


#: ``lever_selection.reason`` of a pick that depends on when its search was cut (#498, #619).
CUT_SHORT = ("deadline", "stop_requested")


class Session:
    """One bridge call's view of the sheet's record."""

    def __init__(self, sch_path: Path, spec: dict, budget_kw: dict, lever_kw: dict, *,
                 bridge: dict, lock_expected: Path | None):
        self.mode = _POLICY.get()
        self.path = record_path(sch_path)
        self.record = _load(self.path) if self.mode != "off" else {}
        self.runs: dict[str, dict] = {}      # run key -> record entry, this call's
        self.how: list[str] = []             # per pipeline run: pinned / one_pass / searched
        self.plan = one_pass.Plan()          # #802: how a sheet of pinned parts is drawn
        self.pins: dict | None = self.record.get("pins")     # its last full search's combo
        self.why = ""
        self.key = "" if self.mode == "off" else file_key(spec, budget_kw, lever_kw, bridge)
        #: the recorded result, when the sheet on disk is the one recorded for the key
        self.kept_result = self._kept(sch_path, lock_expected)

    def _kept(self, sch_path: Path, lock_expected: Path | None) -> dict | None:
        if self.mode != "auto":
            self.why = ("a full search was asked for" if self.mode == "search" else "")
            return None
        entry = self.record.get("file") or {}
        if not entry:
            self.why = "no record for this sheet yet"
        elif entry.get("key") != self.key:
            self.why = "the sheet's inputs changed since it was recorded"
        elif entry.get("result") is None:
            self.why = "the recorded result could not be stored"
        elif sheet_sha(sch_path) != entry.get("sha256"):
            self.why = "the sheet on disk is not the recorded one"
        elif entry.get("captions") and not _CAPTIONS.get():
            self.why = "the recorded sheet has its captions placed; this build places none"
        elif entry.get("captions") and entry["captions"].get("cli") != cli_identity():
            self.why = "the recorded captions were placed with another kicad-cli"
        elif lock_expected is not None and not lock_expected.is_file():
            self.why = "the lock a preserve_edits build writes is missing"
        else:
            return {**entry["result"], "schematic_reuse": {
                "how": "kept",
                "reason": "inputs unchanged and the sheet on disk is the recorded one"}}
        return None

    # -- pinned / searched -----------------------------------------------------
    def draw(self, make, out: Path, circuit, spec: dict, budget_kw: dict, lever_kw: dict,
             *, standalone: bool):
        """``make()``, which builds and writes the sheet through :meth:`run`. A sheet drawn
        in one pass that may not ship (``one_pass.refusal``) is made again by the full
        search."""
        from ..sch_gd import build_deadline
        if self.mode == "auto":
            have = self.pins or {}
            known = bool(have) and have.get("key") == unposed_key(spec, lever_kw)
            self.plan = one_pass.plan(spec, budget_kw, lever_kw, standalone=standalone,
                                      recorded=have["combo"] if known else None)
        had, made = self.pins, make()
        if self.plan.draw and "one_pass" in self.how:
            if not (why := one_pass.refusal(out, circuit)):
                build_deadline.picked()
                return made
            self.how, self.plan = [], one_pass.Plan(
                note=f"one pass was drawn first, every part having sch_at_mm, and not "
                     f"used: {why}")
            made = make()
        if self.pins is not had and one_pass.refusal(out, circuit):
            self.pins = None                 # searched just now, and no sheet to follow
        return made

    def run(self, spec: dict, budget_kw: dict, lever_kw: dict):
        """``run_on_spec`` for this sheet, or the recorded combo's build."""
        from ..sch_gd import build_deadline
        res = self._run(spec, budget_kw, lever_kw)
        if self.how[-1:] != ["one_pass"]:    # #802: that one is a sheet once it is checked
            build_deadline.picked()          # #619: a stop from here on writes a sheet
        return res

    def _run(self, spec: dict, budget_kw: dict, lever_kw: dict):
        from ..sch_gd.glue import CONTEXT_KWARGS, run_on_spec
        if self.mode == "off":
            return run_on_spec(spec, **budget_kw, **lever_kw)
        key = run_key(spec, budget_kw, lever_kw)
        entry = (self.record.get("runs") or {}).get(key)
        if self.mode == "auto" and entry is not None:
            res = pinned_build(spec, entry["combo"], entry["lever_selection"], lever_kw)
            self.runs[key] = entry
            self.how.append("pinned")
            return res
        if self.plan.draw and lever_kw.keys() <= set(CONTEXT_KWARGS):
            self.how.append("one_pass")
            return one_pass.build(spec, self.plan.combo, lever_kw)
        res = run_on_spec(spec, **budget_kw, **lever_kw)
        self.how.append("one_pass" if self.plan.gated or self.plan.draw else "searched")
        selection = dict(getattr(res, "lever_selection", None) or {})
        # #498: nor is a selection a deadline or a stop request cut short.
        if selection.get("ran") and selection.get("reason") not in CUT_SHORT:
            self.runs[key] = {"combo": dict(selection.get("combo") or {}),
                              "lever_selection": selection}
            if not one_pass.unpinned(spec)[0]:
                self.pins = {"key": unposed_key(spec, lever_kw),
                             "combo": self.runs[key]["combo"]}
        return res

    def finish(self, sch_path: Path, result: dict) -> dict:
        """Write the record for the sheet just emitted; ``result`` with the verdict."""
        if self.mode == "off":
            return result
        from ..sch_gd import build_deadline
        if build_deadline.cut_short():        # #498: a sheet cut short is not kept
            by = "a stop request" if build_deadline.requested() else "the build deadline"
            return {**result, "schematic_reuse": {
                "how": "searched", "reason": f"{by} cut the search short; "
                                             "nothing was recorded"}}
        how = next((h for h in ("searched", "one_pass") if h in self.how or not self.how),
                   "pinned")
        reason = ("the recorded lever combo was rebuilt without selection; "
                  + (self.why or "the sheet was rewritten") if how == "pinned"
                  else self.why or "no record matched this sheet's inputs")
        if self.plan.note and how != "pinned":
            reason = self.plan.note if how == "one_pass" else f"{reason}; {self.plan.note}"
        runs = {**(self.record.get("runs") or {}), **self.runs}
        for stale in list(runs)[:max(0, len(runs) - MAX_RUNS)]:
            del runs[stale]
        record = {"schema": SCHEMA, "runs": runs,
                  "file": {"key": self.key, "sha256": sheet_sha(sch_path),
                           "result": _storable(result)},
                  **({"pins": self.pins} if self.pins else {})}
        with contextlib.suppress(OSError):    # a cache that cannot be written is no cache
            self.path.write_text(json.dumps(record, indent=1) + "\n")
        return {**result, "schematic_reuse": {"how": how, "reason": reason}}


# -- placed captions ----------------------------------------------------------------

def cli_identity() -> list | None:
    """Which kicad-cli would plot the sheet: path, size and time of the binary."""
    from silkrein.core.cli import find_kicad_cli
    try:
        path = Path(find_kicad_cli()).resolve()
        stat = path.stat()
    except (OSError, RuntimeError):
        return None
    return [str(path), stat.st_size, stat.st_mtime_ns]


def record_captions(sch_path: Path | str, before: str | None, report: dict) -> None:
    """The caption pass turned the file with hash ``before`` into the one now on disk:
    make that the recorded sheet. No-op unless ``before`` is the recorded file."""
    path = record_path(sch_path)
    record = _load(path)
    entry = record.get("file") or {}
    if before is None or entry.get("sha256") != before:
        return
    entry.update(sha256=sheet_sha(Path(sch_path)),
                 captions={"cli": cli_identity(), "report": report})
    with contextlib.suppress(OSError):
        path.write_text(json.dumps(record, indent=1) + "\n")


def placed_captions(sch_path: Path | str) -> dict | None:
    """The report of the caption pass the sheet on disk already went through, if any."""
    entry = _load(record_path(sch_path)).get("file") or {}
    if not entry.get("captions") or entry.get("sha256") != sheet_sha(Path(sch_path)):
        return None
    return dict(entry["captions"]["report"])


def pinned_build(spec: dict, combo: dict, selection: dict, lever_kw: dict):
    """The build ``_auto_select_levers`` ships for ``combo``, with nothing selected.

    Its last three steps and no others: one pass under the combo, ``ship_build`` (the
    own-member-body repair and the struck-label flip), and the recorded selection
    report. The search, the rescue ladder and the ship guard decided ``combo``; they do
    not touch the build they return (``_run_once`` is a pure function of its
    arguments), so skipping them changes no byte — which the SR-3275 tests hold on the
    panel builds and the goldens."""
    from silkrein.parts.authoring.symbol_text import symbol_snapshot

    from ..sch_gd.declared_motif_steer import declares_motif, satisfy_by_holders
    from ..sch_gd.glue import CONTEXT_KWARGS, _run_once
    from ..sch_gd.selection import ship_build
    ctx = {k: v for k, v in lever_kw.items()
           if k in CONTEXT_KWARGS and k != "lever_budget_seconds" and v}
    if "hex_label_nets" in ctx:
        ctx["hex_label_nets"] = frozenset(ctx["hex_label_nets"])
    diag = ctx.pop("diag", None)
    with symbol_snapshot():
        res = _run_once(spec, diag=diag, **combo, **ctx)
        res = ship_build(spec, res, diag=diag, **combo, **ctx)
    res.lever_selection = dict(selection)
    if declares_motif(spec):            # #406: the same reading run_on_spec gives
        satisfy_by_holders(spec, res)
    return res


def summary(sub_sheets: list[dict]) -> dict:
    """A hierarchy's verdict: every sheet's, and ``how`` as the costliest of them."""
    sheets = {s["name"]: s["schematic_reuse"] for s in sub_sheets
              if s.get("schematic_reuse")}
    hows = {v["how"] for v in sheets.values()}
    how = next((h for h in ("searched", "one_pass", "pinned", "kept") if h in hows), None)
    if how is None:
        return {}
    return {"how": how, "reason": "per sheet — see sheets",
            "sheets": {n: v["how"] for n, v in sheets.items()}}


def stamp(result: dict, *, single: dict | None = None,
          sub_sheets: list[dict] | None = None) -> None:
    """Put ``schematic_reuse`` on a build result: a hierarchy's summary, or the
    single sheet's verdict. Nothing is written when there is neither."""
    if sub_sheets:
        result["schematic_reuse"] = summary(sub_sheets)
    elif single:
        result["schematic_reuse"] = single
