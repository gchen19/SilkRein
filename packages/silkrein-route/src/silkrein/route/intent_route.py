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
  flags it was given and the arm it belongs to; Freerouting's KRT finish is one of them.
* ``dials_used`` (#143) — one row per price or run setting and router run: ``{router, arm,
  set, native, sent, confirmed}``. ``confirmed`` is what the router itself reported;
  ``None`` means it was sent and nothing reported it back.

An invalid intent returns ``ok: false``, ``error: "invalid_intent"`` and the
structured ``errors``; nothing is routed or written.
"""
from __future__ import annotations

import contextlib
import difflib
import json
import re
import shutil
from collections.abc import Callable
from pathlib import Path

from . import run_record
from .dials import RunDials, ignored_dials
from .intent import RoutingIntent, ignored, validate_intent
from .intent_dsn import TARGET as DSN_TARGET
from .intent_dsn import dsn_ignored_static, intent_dsn_active
from .intent_kicad_pro import TARGET as PRO_TARGET
from .intent_kicad_pro import compile_intent_kicad_pro
from .intent_krt import TARGET as KRT_TARGET
from .intent_krt import compile_intent_krt, intent_krt_active, price_rows
from .router_settings import TARGET as SETTINGS_TARGET
from .router_settings import compile_settings, running, settings_active

#: Which compiled targets an engine arm reads.
ARM_TARGETS: dict[str, tuple[str, ...]] = {
    "freerouting": (PRO_TARGET, DSN_TARGET, SETTINGS_TARGET),
    "krt": (PRO_TARGET, KRT_TARGET),
    "krt_guarded": (PRO_TARGET, KRT_TARGET),
    "trouting": (PRO_TARGET, SETTINGS_TARGET),
    "gridless": (PRO_TARGET, SETTINGS_TARGET),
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


def _covers(whole: str, part: str) -> bool:
    """``whole`` names ``part`` or something that contains it."""
    return whole in ("*", part) or any(part.startswith(whole + s) for s in ".[")


def _arm_ignored(arm: str, per_target: dict[str, list[dict]]) -> list[dict]:
    """``arm``'s ignored entries: a field is ignored by the arm only when every
    target the arm reads leaves it out."""
    targets = ARM_TARGETS.get(arm)
    if targets is None:
        return [{**ignored("*", arm, "no intent mapping for this engine: only the "
                           ".kicad_pro net classes are staged, and whether it reads "
                           "them is unverified"), "arm": arm}]
    def left_out(target: str, field: str) -> bool:
        if target == SETTINGS_TARGET and not _covers("objective", field):
            return True                          # this target only ever takes prices
        return any(_covers(o["field"], field) for o in per_target[target])

    out = [{**e, "arm": arm} for t in targets for e in per_target[t]
           if all(left_out(other, e["field"]) for other in targets)]
    return [e for e in out if not any(o["field"] != e["field"] and _covers(o["field"], e["field"])
                                      for o in out)]


def board_net_names(pcb_text: str) -> list[str]:
    """Net names declared by a ``.kicad_pcb`` (the empty net left out)."""
    names = re.findall(r'^\s*\(net\s+\d+\s+"((?:[^"\\]|\\.)*)"\)', pcb_text, re.MULTILINE)
    if not names:
        names = re.findall(r'^\s*\(net\s+"((?:[^"\\]|\\.)*)"\)', pcb_text, re.MULTILINE)
    return [n for n in dict.fromkeys(names) if n]


def _unknown_nets(intent: RoutingIntent, names: list[str]) -> list[dict]:
    """One row per net the intent names that the board does not have. Said once for every
    engine: a router that never sees the name cannot report it."""
    said = [(f"{group}[{i}].nets[{j}]", net)
            for group in ("net_classes", "length_match", "corridors", "keepouts")
            for i, item in enumerate(getattr(intent, group)) for j, net in enumerate(item.nets)]
    said += [(f"diff_pairs[{i}].{side}", getattr(dp, side))
             for i, dp in enumerate(intent.diff_pairs) for side in ("p", "n")]
    said += [(f"{group}[{i}]", net) for group in ("net_order", "protected_nets")
             for i, net in enumerate(getattr(intent, group))]
    out = []
    for path, net in said:
        if net not in names:
            near = difflib.get_close_matches(net, names, n=1)
            hint = f"; did you mean {near[0]!r}?" if near else ""
            out.append({**ignored(path, "board", f"no net {net!r} on the board{hint}"),
                        "arm": "all"})
    return out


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


def _stage_rules(parsed: RoutingIntent, staged: Path, names: list[str],
                 arms: list[str]) -> tuple[dict | None, dict[str, list[dict]]]:
    """Write the intent's net classes into the staged ``.kicad_pro``:
    ``(applied, ignored per arm)``."""
    pro_path = staged.with_suffix(".kicad_pro")
    if not pro_path.is_file():
        return None, {arm: [ignored("*", PRO_TARGET, "no .kicad_pro beside the board to "
                                    "write net classes into")] for arm in arms}
    pro = json.loads(pro_path.read_text())
    per_arm: dict[str, list[dict]] = {}
    compiled = None
    for arm in arms:
        reader = "krt" if arm == "krt_guarded" else (arm if arm in ARM_TARGETS else "kicad")
        compiled, per_arm[arm] = compile_intent_kicad_pro(parsed, pro, board_nets=names,
                                                          reader=reader)
    if compiled is None:
        return None, per_arm
    pro_path.write_text(json.dumps(compiled.pro, indent=2) + "\n")
    return compiled.applied, per_arm


def _new_first(logs: list[dict], static: list[dict]) -> list[dict]:
    return [e for log in logs for e in log["ignored"] if e not in static] + static


def _run_rows(dials: RunDials | None, engine: str, result: dict) -> list[dict]:
    """The run settings of the intent, each with what the result says was used."""
    planes = result.get("plane_layers") or {}
    fan = result.get("fanout") or {}
    ran = "freerouting" if str(result.get("backend", "")).startswith("freerouting") else None
    seen = {"engine": result.get("engine_chosen") or result.get("engine") or ran,
            "timeout_s": result.get("budget_s"),
            "allow_plane_layer_routing": planes.get("allow_plane_layer_routing"),
            "confirm_pour": (result.get("pour_confirm") or {}).get("width_mm"),
            "fanout": fan.get("mode") or (fan.get("ok") if fan else None),
            "via_in_pad": (fan.get("via_in_pad") or {}).get("consented")}
    return [{"router": "run", "arm": engine, "set": f"dials.{k}", "native": k, "sent": v,
             "confirmed": seen.get(k)}
            for k, v in (dials.given() if dials else {}).items() if k != "tries"]


def _routed(route_fn: Callable[..., dict], engine: str, parsed: RoutingIntent, krt,
            settings, *args, dsn: bool, **kw) -> tuple[dict, list[dict], list[dict], list[dict]]:
    """Run ``route_fn`` with every router told of the intent. The KRT fields are on offer
    whatever the engine: Freerouting's default run ends with a KRT finish."""
    ctx = intent_dsn_active(parsed) if dsn else contextlib.nullcontext([])
    with (ctx as dsn_log, intent_krt_active(krt) as krt_log,
          settings_active(settings) as set_log, running(engine)):
        result = route_fn(*args, engine=engine, **kw)
    if not isinstance(result, dict):
        result = {"ok": False, "stage": "route", "result": result}
    return result, dsn_log, krt_log, set_log


def route_with_intent(pcb_path: str, intent, *, route_fn: Callable[..., dict],
                      engine: str = "freerouting", out_pcb: str | None = None,
                      best_arms: list[str] | None = None,
                      default_out: Callable[[str], Path] | None = None,
                      loop: str | None = None,
                      **route_kw) -> dict:
    """Validate ``intent``, compile it for ``engine``'s arms, and route with
    ``route_fn`` (the ``autoroute`` tool: ``route_fn(staged_pcb,
    out_pcb=…, engine=…, best_arms=…, **route_kw)``). What the intent's ``dials``
    set wins over the argument of the same name. ``loop`` names the rounds file of the
    patch loop this route belongs to, for its record. Never raises on a bad
    intent; see the module docstring for the result."""
    parsed, errors = validate_intent(intent)
    if parsed is None:
        return _refusal("validate_intent", "invalid_intent", str(pcb_path), errors=errors)
    pcb = Path(pcb_path)
    if not pcb.is_file():
        return _refusal("read_board", "no_such_board", str(pcb_path),
                        reason=f"{pcb} is not a file")
    if parsed.dials:
        engine = parsed.dials.engine or engine
        best_arms = list(parsed.dials.best_arms or best_arms or []) or None
        route_kw = {**route_kw, **parsed.dials.route_kwargs()}
    target = Path(out_pcb) if out_pcb else (
        default_out(str(pcb)) if default_out else pcb.with_suffix(".routed.kicad_pcb"))
    staged = _stage(pcb, target.parent / (target.stem + ".intent_input"))
    names = board_net_names(staged.read_text(errors="replace"))
    arms = engine_arms(engine, best_arms)
    pro_applied, pro_ign = _stage_rules(parsed, staged, names, arms)
    krt, krt_ign = compile_intent_krt(parsed, board_nets=names)
    settings, set_ign = compile_settings(parsed)
    was = run_record.sha256(target) if target.is_file() else None
    uses_dsn = any(DSN_TARGET in ARM_TARGETS.get(a, ()) for a in arms)
    result, dsn_log, krt_log, set_log = _routed(
        route_fn, engine, parsed, krt, settings, str(staged), out_pcb=str(target),
        best_arms=best_arms, dsn=uses_dsn, **route_kw)
    applied: dict = {PRO_TARGET: pro_applied} if pro_applied is not None else {}
    if uses_dsn:
        applied[DSN_TARGET] = [{"dsn": e["dsn"], "applied": e["applied"],
                                "read_back": e["read_back"]} for e in dsn_log]
    if krt_log or any(KRT_TARGET in ARM_TARGETS.get(a, ()) for a in arms):
        applied[KRT_TARGET] = [{k: e[k] for k in ("arm", "flags", "nets", "env", "applied")}
                               for e in krt_log]
    per_target = {DSN_TARGET: _new_first(dsn_log, dsn_ignored_static(parsed)),
                  KRT_TARGET: _new_first(krt_log, krt_ign), SETTINGS_TARGET: set_ign}
    out_ign = _unknown_nets(parsed, names)
    unknown = {e["field"] for e in out_ign}
    for e in [*(e for arm in arms for e in _arm_ignored(
                  arm, {**per_target, PRO_TARGET: pro_ign.get(arm, [])})),
              *({"field": r["set"], "target": r["router"], "reason": r["ignored"],
                 "arm": r["arm"]} for r in set_log if r.get("ignored")),
              *ignored_dials(parsed.dials, arms, engine)]:
        if e not in out_ign and e["field"] not in unknown:
            out_ign.append(e)
    result.update(intent_applied=applied, intent_ignored=out_ign,
                  dials_used=[*_run_rows(parsed.dials, engine, result), *set_log,
                              *price_rows(krt_log)],
                  intent_compiled={KRT_TARGET: krt.to_dict()}, intent_arms=arms,
                  intent_staged_pcb=str(staged), intent_pcb_in=str(pcb))
    record = run_record.write(target, source=pcb, engine=engine, best_arms=best_arms,
                              intent=parsed.to_dict(), result=result, route_kw=route_kw, loop=loop,
                              made=bool(result.get("ok")) or not target.is_file()
                              or run_record.sha256(target) != was)
    result["route_record"] = str(record)
    return result
