"""``route_with_intent`` (#142): validate a routing intent, compile it for the
engine's arms, route, and say what landed and what did not.

The input board is never modified. It is staged with the compiled
``.kicad_pro`` (its other sidecars copied as they are) in
``<routed-stem>.intent_input/`` beside the routed board, and routed from
there by the ordinary ``autoroute`` path, so the result is ``autoroute``'s —
DRC delta, ``drc_clean`` and all — graded against the intent's net classes.
Freerouting arms also get the DSN compile at export
(:func:`.intent_dsn.intent_dsn_active`).

On top of ``autoroute``'s result:

* ``intent_applied`` — per target, what landed (``kicad_pro``: classes and
  patterns written; ``freerouting_dsn``: one entry per DSN export, read back
  from the file).
* ``intent_ignored`` — every field an arm of the engine could not express or
  does not read, ``{field, target, reason, arm}``. A field one target of an
  arm applies is not listed for that arm.
* ``intent_compiled`` — the KRT soft-cost fields. Every KRT ``route.py`` run
  of a krt arm gets them (#220, :func:`.intent_krt.intent_krt_active`):
  corridors and soft keep-outs as ``--soft-costs``, the net order as
  ``--ordering original`` with the nets listed first, the objective as
  ``--via-cost`` and ``--turn-cost``. ``intent_applied["krt"]`` has one entry per run, with the
  flags it was given.

An invalid intent returns ``ok: false``, ``error: "invalid_intent"`` and the
structured ``errors``; nothing is routed or written.
"""
from __future__ import annotations

import contextlib
import json
import re
import shutil
from collections.abc import Callable
from pathlib import Path

from .intent import ignored, validate_intent
from .intent_dsn import TARGET as DSN_TARGET
from .intent_dsn import dsn_ignored_static, intent_dsn_active
from .intent_kicad_pro import TARGET as PRO_TARGET
from .intent_kicad_pro import compile_intent_kicad_pro
from .intent_krt import TARGET as KRT_TARGET
from .intent_krt import compile_intent_krt, intent_krt_active

#: Which compiled targets an engine arm reads.
ARM_TARGETS: dict[str, tuple[str, ...]] = {
    "freerouting": (PRO_TARGET, DSN_TARGET),
    "krt": (PRO_TARGET, KRT_TARGET),
    "krt_guarded": (PRO_TARGET, KRT_TARGET),
    "trouting": (PRO_TARGET,),
}
_FR_ALIASES = {"fr": "freerouting"}
_SIDECARS = (".kicad_pro", ".kicad_dru", ".kicad_prl")


def engine_arms(engine: str, best_arms: list[str] | tuple[str, ...] | None = None) -> list[str]:
    """The single-engine arms ``engine`` runs, in order, deduplicated."""
    from .autorouter.engines import DEFAULT_BEST_ARMS
    from .autorouter.hybrid import HYBRIDS
    parts = list(best_arms or DEFAULT_BEST_ARMS) if engine == "best" else [engine]
    arms: list[str] = []
    for p in parts:
        sub = (["krt", "freerouting"] if p == "krt_then_fr"
               else list(HYBRIDS.get(p, (p,))))
        arms += [a for a in (_FR_ALIASES.get(x, x) for x in sub) if a not in arms]
    return arms


def _related(a: str, b: str) -> bool:
    if "*" in (a, b):
        return True
    return a == b or any(x.startswith(y + s) for x, y in ((a, b), (b, a)) for s in ".[")


def _arm_ignored(arm: str, per_target: dict[str, list[dict]]) -> list[dict]:
    """``arm``'s ignored entries: a field is ignored by the arm only when every
    target the arm reads leaves it out."""
    targets = ARM_TARGETS.get(arm)
    if targets is None:
        return [{**ignored("*", arm, "no intent mapping for this engine: only the "
                           ".kicad_pro net classes are staged, and whether it reads "
                           "them is unverified"), "arm": arm}]
    lists = [per_target[t] for t in targets]
    return [{**e, "arm": arm} for entries in lists for e in entries
            if all(any(_related(e["field"], o["field"]) for o in other) for other in lists)]


def board_net_names(pcb_text: str) -> list[str]:
    """Net names declared by a ``.kicad_pcb`` (the empty net left out)."""
    names = re.findall(r'^\s*\(net\s+\d+\s+"((?:[^"\\]|\\.)*)"\)', pcb_text, re.MULTILINE)
    if not names:
        names = re.findall(r'^\s*\(net\s+"((?:[^"\\]|\\.)*)"\)', pcb_text, re.MULTILINE)
    return [n for n in dict.fromkeys(names) if n]


def _stage(pcb: Path, stage_dir: Path) -> Path:
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True)
    staged = stage_dir / pcb.name
    shutil.copy2(pcb, staged)
    for suffix in _SIDECARS:
        side = pcb.with_suffix(suffix)
        if side.exists():
            shutil.copy2(side, staged.with_suffix(suffix))
    return staged


def _refusal(stage: str, error: str, pcb: str, **kw) -> dict:
    return {"ok": False, "stage": stage, "error": error, "pcb_in": pcb,
            "intent_applied": {}, "intent_ignored": [], **kw}


def route_with_intent(pcb_path: str, intent, *, route_fn: Callable[..., dict],
                      engine: str = "freerouting", out_pcb: str | None = None,
                      best_arms: list[str] | None = None,
                      default_out: Callable[[str], Path] | None = None,
                      **route_kw) -> dict:
    """Validate ``intent``, compile it for ``engine``'s arms, and route with
    ``route_fn`` (the ``autoroute`` tool: ``route_fn(staged_pcb,
    out_pcb=…, engine=…, best_arms=…, **route_kw)``). Never raises on a bad
    intent; see the module docstring for the result."""
    parsed, errors = validate_intent(intent)
    if parsed is None:
        return _refusal("validate_intent", "invalid_intent", str(pcb_path), errors=errors)
    pcb = Path(pcb_path)
    if not pcb.is_file():
        return _refusal("read_board", "no_such_board", str(pcb_path),
                        reason=f"{pcb} is not a file")
    target = Path(out_pcb) if out_pcb else (
        default_out(str(pcb)) if default_out else pcb.with_suffix(".routed.kicad_pcb"))
    staged = _stage(pcb, target.parent / (target.stem + ".intent_input"))
    names = board_net_names(staged.read_text(errors="replace"))
    arms = engine_arms(engine, best_arms)
    per_target = {DSN_TARGET: dsn_ignored_static(parsed)}
    pro_ign: dict[str, list[dict]] = {}
    applied: dict = {}
    pro_path = staged.with_suffix(".kicad_pro")
    if pro_path.is_file():
        pro = json.loads(pro_path.read_text())
        compiled = None
        for arm in arms:
            reader = "krt" if arm == "krt_guarded" else (arm if arm in ARM_TARGETS else "kicad")
            compiled, pro_ign[arm] = compile_intent_kicad_pro(parsed, pro, board_nets=names,
                                                              reader=reader)
        if compiled is not None:
            pro_path.write_text(json.dumps(compiled.pro, indent=2) + "\n")
            applied[PRO_TARGET] = compiled.applied
    else:
        pro_ign = {arm: [ignored("*", PRO_TARGET, "no .kicad_pro beside the board to "
                                 "write net classes into")] for arm in arms}
    krt, krt_ign = compile_intent_krt(parsed, board_nets=names)
    per_target[KRT_TARGET] = krt_ign
    uses_dsn = any(DSN_TARGET in ARM_TARGETS.get(a, ()) for a in arms)
    uses_krt = any(KRT_TARGET in ARM_TARGETS.get(a, ()) for a in arms)
    ctx = intent_dsn_active(parsed) if uses_dsn else contextlib.nullcontext([])
    kctx = intent_krt_active(krt) if uses_krt else contextlib.nullcontext([])
    with ctx as dsn_log, kctx as krt_log:
        result = route_fn(str(staged), out_pcb=str(target), engine=engine,
                          best_arms=best_arms, **route_kw)
    if not isinstance(result, dict):
        result = {"ok": False, "stage": "route", "result": result}
    if dsn_log:
        applied[DSN_TARGET] = [{"dsn": e["dsn"], "applied": e["applied"],
                                "read_back": e["read_back"]} for e in dsn_log]
        per_target[DSN_TARGET] = [e for log in dsn_log for e in log["ignored"]
                                  if e not in per_target[DSN_TARGET]] + per_target[DSN_TARGET]
    elif uses_dsn:
        applied[DSN_TARGET] = []
    if uses_krt:
        applied[KRT_TARGET] = [{"flags": e["flags"], "nets": e["nets"], "env": e["env"],
                                "applied": e["applied"]} for e in krt_log]
        per_target[KRT_TARGET] = [e for log in krt_log for e in log["ignored"]
                                  if e not in per_target[KRT_TARGET]] + per_target[KRT_TARGET]
    out_ign: list[dict] = []
    for arm in arms:
        for e in _arm_ignored(arm, {**per_target, PRO_TARGET: pro_ign.get(arm, [])}):
            if e not in out_ign:
                out_ign.append(e)
    result.update(intent_applied=applied, intent_ignored=out_ign,
                  intent_compiled={KRT_TARGET: krt.to_dict()}, intent_arms=arms,
                  intent_staged_pcb=str(staged), intent_pcb_in=str(pcb))
    return result
