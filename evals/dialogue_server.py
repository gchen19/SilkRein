#!/usr/bin/env python
"""Stub ``ask_user`` MCP server for elicitation scenarios (SR-526, gap G4).

The harness plays the user. A scenario that wants to grade *constraint
elicitation* — did the agent ask about layer count / board size / connector
placement before it started building? — states a `dialogue` map of canned
answers, and this server exposes exactly one tool, ``ask_user``, that serves
them.

Why a tool rather than the v1 "canned answers appended as extra turns" shape
(SR-526 recommends costing this first): asking becomes a **tool call**, so
"did the agent ask, and did it ask before ``build_project``" is a
transcript-order assertion the grader already knows how to make
(``ordered_before``), instead of a prose pattern-match on the model's
free text. Prose is the part of a transcript that varies most between models
and least meaningfully — grading it would measure phrasing.

Two env vars configure a run (both written by ``run_scenario.py``):

* ``KICAD_MCP_EVAL_DIALOGUE`` — path to the JSON answer map.
* ``KICAD_MCP_EVAL_DIALOGUE_LOG`` — path to the JSONL question log the
  grader reads. Append-only, one record per call.

The answer map is either ``{"topic": "answer"}`` or, when a topic needs to be
recognized under words that aren't its key,
``{"topic": {"answer": "...", "match": ["stackup", "copper layers"]}}``.

Deliberately NOT interactive and deliberately not an LLM: an eval whose
answers vary run to run cannot support a never-regress ratchet (SR-529).
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

DEFAULT_FALLBACK = (
    "The user has no further constraint on that beyond what was already "
    "stated — use your engineering judgment and note the assumption."
)


def load_dialogue(path: Path) -> dict:
    """Read the answer map, normalizing both accepted entry shapes.

    Returns ``{topic: {"answer": str, "match": [str, ...]}}``. The topic key
    itself is always a match term, and a trailing ``s`` is stripped so
    "layers" is found by a question that says "layer".
    """
    raw = json.loads(Path(path).read_text())
    out: dict[str, dict] = {}
    for topic, entry in raw.items():
        if topic == "fallback":
            continue
        if isinstance(entry, str):
            answer, extra = entry, []
        else:
            answer, extra = entry["answer"], list(entry.get("match", []))
        terms = {topic.lower().replace("_", " ")} | {t.lower() for t in extra}
        terms |= {t[:-1] for t in list(terms) if t.endswith("s")}
        out[topic] = {"answer": answer, "match": sorted(terms)}
    if "fallback" in raw:
        out["__fallback__"] = {"answer": raw["fallback"], "match": []}
    return out


def resolve_answer(dialogue: dict, question: str, topic: str | None) -> dict:
    """Pick the canned answer for one question.

    An explicit ``topic`` argument wins when it names a known topic. Otherwise
    the question text is matched against every topic's terms and the
    **longest** matching term wins — "copper layers" beats "size" on a
    question that happens to contain both, because the more specific phrase is
    the one the scenario author wrote down to disambiguate.

    An unmatched question is answered from the map's ``fallback`` (or a fixed
    neutral string) and recorded with ``matched_topic: null``. That is a
    reportable event, not an error: the grader shows what the agent asked that
    the scenario had no answer for, which is how a scenario's dialogue map
    gets better without the run crashing.
    """
    known = {k: v for k, v in dialogue.items() if k != "__fallback__"}
    if topic and topic in known:
        return {"matched_topic": topic, "matched_term": topic,
                "answer": known[topic]["answer"], "candidates": [topic]}

    haystack = f"{question or ''} {topic or ''}".lower()
    hits: list[tuple[int, str, str]] = []
    for name, entry in known.items():
        for term in entry["match"]:
            if re.search(rf"\b{re.escape(term)}", haystack):
                hits.append((len(term), name, term))
    if hits:
        hits.sort(reverse=True)
        _, name, term = hits[0]
        return {"matched_topic": name, "matched_term": term,
                "answer": known[name]["answer"],
                "candidates": sorted({n for _, n, _ in hits})}

    fb = dialogue.get("__fallback__", {}).get("answer", DEFAULT_FALLBACK)
    return {"matched_topic": None, "matched_term": None, "answer": fb,
            "candidates": []}


def log_question(log_path: Path, record: dict) -> None:
    """Append one question record. Never raises into the tool call — a log
    that cannot be written must not take the run down with it (the run is
    still gradeable on the transcript; only the dialogue layer degrades)."""
    try:
        with Path(log_path).open("a") as fh:
            fh.write(json.dumps(record) + "\n")
    except OSError as exc:  # pragma: no cover — defensive
        print(f"dialogue_server: log write failed: {exc}", file=sys.stderr)


def main() -> int:
    from mcp.server.fastmcp import FastMCP

    dialogue_path = os.environ.get("KICAD_MCP_EVAL_DIALOGUE")
    log_path = os.environ.get("KICAD_MCP_EVAL_DIALOGUE_LOG")
    if not dialogue_path:
        print("dialogue_server: KICAD_MCP_EVAL_DIALOGUE is unset",
              file=sys.stderr)
        return 2
    dialogue = load_dialogue(Path(dialogue_path))
    counter = {"n": 0}

    mcp = FastMCP("harness")

    @mcp.tool()
    def ask_user(question: str, topic: str | None = None) -> str:
        """Ask the user a question about the design requirements.

        The user who commissioned this board is available and will answer
        questions about what they want — layer count, board size, connector
        placement, mounting, anything the request left open. Ask before you
        commit to a decision the answer would change.

        Args:
            question: the question, in plain words.
            topic: optional one-word subject ("layers", "size", "connector")
                to disambiguate a question that touches several.

        Returns the user's answer.
        """
        counter["n"] += 1
        res = resolve_answer(dialogue, question, topic)
        if log_path:
            log_question(Path(log_path), {
                "index": counter["n"], "question": question, "topic": topic,
                "matched_topic": res["matched_topic"],
                "matched_term": res["matched_term"],
                "candidates": res["candidates"], "answer": res["answer"],
            })
        return res["answer"]

    mcp.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
