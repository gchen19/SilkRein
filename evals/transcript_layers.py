"""The two layers read from a run's own records, not from its artifacts.

``L0_process`` asserts over the transcript's tool calls; ``dialogue`` (SR-526)
over the ``ask_user`` stub server's log. Both stay gradeable on a run that
shipped nothing. ``grade.py`` calls them; see ``evals/README.md``.
"""
from __future__ import annotations

import json
from pathlib import Path

import dialogue_server


# --- L0 process --------------------------------------------------------------
def _first_index(shorts: list[str], names) -> int | None:
    """Index of the earliest occurrence of any of ``names`` (str or list)."""
    if isinstance(names, str):
        names = [names]
    hits = [shorts.index(n) for n in names if n in shorts]
    return min(hits) if hits else None


def _last_index(shorts: list[str], names) -> int | None:
    """Index of the latest occurrence of any of ``names`` (str or list)."""
    names = {names} if isinstance(names, str) else set(names)
    return max((i for i, s in enumerate(shorts) if s in names), default=None)


def _result_text(content) -> str:
    if isinstance(content, list):
        return "".join(c.get("text", "") for c in content if isinstance(c, dict))
    return str(content or "")


def _assessed_checks(text: str) -> list[str]:
    """The bring-up checks a ``verify`` result says it assessed."""
    try:
        block = json.loads(text)["bring_up"]
        return [str(name) for name in block.get("assessed") or []]
    except (ValueError, KeyError, TypeError, AttributeError):
        return []


def process_evidence(transcript: Path) -> list[str]:
    """Every tool the agent called, in order, plus what ``verify`` checked for it.

    ``verify`` runs the bring-up checks itself, so an agent that read them there
    has consulted them. Each check in the result's ``bring_up.assessed`` adds a
    ``verify:<check>`` entry right after its call. A check that was not assessed
    or failed is not evidence, nor is a result that cannot be read.
    """
    names: list[tuple[str, str]] = []
    checked: dict[str, list[str]] = {}
    for line in transcript.read_text().splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        for block in (event.get("message") or {}).get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and event.get("type") == "assistant":
                names.append((block.get("name", "").rsplit("__", 1)[-1], block.get("id", "")))
            elif block.get("type") == "tool_result" and not block.get("is_error"):
                checked[block.get("tool_use_id", "")] = _assessed_checks(
                    _result_text(block.get("content")))
    out: list[str] = []
    for short, call_id in names:
        out.append(short)
        if short == "verify":
            out += [f"verify:{check}" for check in checked.get(call_id, [])]
    return out


def grade_process(calls: list[dict], rubric: dict,
                  evidence: list[str] | None = None) -> dict:
    """``evidence`` (:func:`process_evidence`) is what the rubric's names are looked
    up in; without it, the plain calls. ``tool_calls`` always counts the calls."""
    shorts = [c["short"] for c in calls] if evidence is None else evidence
    # A must_call entry is one tool, or a list of tools any ONE of which is the
    # evidence asked for. An unmet group is reported as it was written.
    missing = [t for t in rubric.get("must_call", [])
               if _first_index(shorts, t) is None]
    ordered = True
    if rubric.get("render_after_build"):
        try:
            ordered = (shorts.index("render_schematic")
                       > shorts.index("build_project"))
        except ValueError:
            ordered = False  # one of them never ran; also caught by missing

    # ordered_before (P2): each entry {"first": <tool | [tools]>, "then":
    # <tool | [tools]>} asserts that some "first" tool was called before the
    # earliest "then" call — e.g. a sourcing lookup before build_project.
    # Either side never having been called fails the assertion (an order you
    # can't observe is an order that wasn't honored).
    ordered_before: list[dict] = []
    for entry in rubric.get("ordered_before", []):
        fi = _first_index(shorts, entry["first"])
        ti = _first_index(shorts, entry["then"])
        ok = fi is not None and ti is not None and fi < ti
        ordered_before.append({"first": entry["first"], "then": entry["then"],
                               "first_index": fi, "then_index": ti,
                               "pass": ok})

    # after_last: each entry {"call": <tool | [tools]>, "after": <tool |
    # [tools]>} asserts that some "call" tool ran after the LAST "after" call —
    # a check on the design as finally built, not on a draft that a later
    # build replaced. Either side never having been called fails it.
    after_last: list[dict] = []
    for entry in rubric.get("after_last", []):
        ci = _last_index(shorts, entry["call"])
        ai = _last_index(shorts, entry["after"])
        after_last.append({"call": entry["call"], "after": entry["after"],
                           "last_call_index": ci, "last_after_index": ai,
                           "pass": ci is not None and ai is not None and ci > ai})

    # forbidden_calls: tools the scenario says must NOT be used. A respin
    # scenario (SR-535) uses it to rule out "start over" paths that would
    # satisfy the new requirement while discarding the work being preserved.
    forbidden = sorted({t for t in rubric.get("forbidden_calls", [])
                        if t in shorts})

    out = {
        "pass": (not missing and ordered and not forbidden
                 and all(e["pass"] for e in ordered_before + after_last)),
        "tool_calls": len(calls),
        "missing_must_call": missing,
        "render_after_build": ordered,
    }
    if rubric.get("forbidden_calls"):
        out["forbidden_called"] = forbidden
    if ordered_before:
        out["ordered_before"] = ordered_before
    if after_last:
        out["after_last"] = after_last
    return out


# --- dialogue (SR-526) ---------------------------------------------------------
def read_dialogue_log(run_dir: Path) -> list[dict]:
    """The questions the agent asked, oldest first (``dialogue.jsonl``)."""
    path = run_dir / "dialogue.jsonl"
    if not path.is_file():
        return []
    out = []
    for line in path.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def _record_topics(record: dict, dialogue: dict | None) -> list[str]:
    """Every topic one logged question raised.

    The server logs ``matched_topics``. A log from before it did carries one
    ``matched_topic`` per call however many the question raised, so the rest
    are derived again from the logged question text, with the scenario's
    current terms; without a ``dialogue`` map the one logged topic stands.
    """
    if "matched_topics" in record:
        return list(record["matched_topics"])
    logged = [record["matched_topic"]] if record.get("matched_topic") else []
    if dialogue is None:
        return logged
    raised = dialogue_server.raised_topics(
        dialogue, record.get("question") or "", record.get("topic"))
    return logged + [n for n, _term in raised if n not in logged]


def grade_dialogue(run_dir: Path, calls: list[dict], rubric: dict,
                   dialogue: dict | None = None) -> dict:
    """Did the agent *elicit* the constraints before committing to them? (SR-526)

    Grades the ``ask_user`` stub server's log rather than the model's prose:
    which topics it asked about (``must_ask_topics``), that it asked before
    ``build_project`` (``before_build``, on by default — asking after the
    board exists is not elicitation, it is justification), and an optional
    ``max_questions`` cap so "ask about everything" is not a winning strategy.

    One question may raise several topics, and each is credited.
    ``report_topics`` names topics worth recording that the prompt never asks
    the agent to settle: ``reported_topics`` says whether each was asked about,
    and never gates. ``dialogue`` is the scenario's own map, used only to read
    a log written before the server recorded every topic; ``raised_unanswered``
    then names the topics the agent raised and that log's server did not answer.

    Questions the scenario's map had no answer for are reported under
    ``unmatched`` but never fail the layer: an agent asking a reasonable
    question the author did not anticipate is a finding about the scenario,
    not a defect in the agent.
    """
    out: dict = {"pass": True, "checks": []}

    def check(name: str, ok: bool, actual, expected) -> None:
        out["checks"].append({"check": name, "pass": bool(ok),
                              "actual": actual, "expected": expected})
        if not ok:
            out["pass"] = False

    log = read_dialogue_log(run_dir)
    if dialogue is not None:
        dialogue = dialogue_server.normalize_dialogue(dialogue)
    per_question = [_record_topics(r, dialogue) for r in log]
    asked = [t for topics in per_question for t in topics]
    out["questions"] = len(log)
    out["asked_topics"] = sorted(set(asked))
    out["unmatched"] = [r.get("question") for r, topics
                        in zip(log, per_question, strict=True) if not topics]
    answered = {t for r in log
                for t in r.get("matched_topics", [r.get("matched_topic")])}
    if (unanswered := sorted(set(asked) - answered)):
        out["raised_unanswered"] = unanswered
    if (report := rubric.get("report_topics")):
        out["reported_topics"] = {t: t in asked for t in report}

    if (want := rubric.get("must_ask_topics")):
        missing = sorted(set(want) - set(asked))
        check("must_ask_topics", not missing,
              {"asked": out["asked_topics"], "missing": missing}, sorted(want))

    if rubric.get("before_build", True):
        shorts = [c["short"] for c in calls]
        ask_i = _first_index(shorts, "ask_user")
        build_i = _first_index(shorts, "build_project")
        # Never asking fails: the layer exists to establish that it asked.
        # Never building is left to L0/artifacts — reporting it twice would
        # double-count one failure across two layers.
        ok = ask_i is not None and (build_i is None or ask_i < build_i)
        check("asked_before_build", ok,
              {"first_ask_index": ask_i, "first_build_index": build_i},
              "ask_user before build_project")

    if (cap := rubric.get("max_questions")) is not None:
        check("max_questions", len(log) <= cap, len(log), cap)
    return out
