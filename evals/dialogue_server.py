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
Each ``match`` and ``ignore`` entry is a regex anchored at a word start (a plain
phrase is one); ``ignore`` lists those whose text is removed before that topic is matched, for
a term that also has another meaning ("what size" of a mounting hole).

One question may raise several topics ("which edge, and 2 or 4 layers?"). Every
one is answered and logged (``matched_topics``), and the explicit ``topic``
argument adds to them, never hides them.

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
    """Read and normalize the answer map at ``path``."""
    return normalize_dialogue(json.loads(Path(path).read_text()))


def normalize_dialogue(raw: dict) -> dict:
    """Both accepted entry shapes as one.

    Returns ``{topic: {"answer": str, "match": [regex, ...], "ignore": [regex,
    ...]}}``. The topic key itself is always a match term, and a trailing ``s``
    is stripped from a plain term so "layers" is found by a question that says
    "layer".
    """
    out: dict[str, dict] = {}
    for topic, entry in raw.items():
        if topic == "fallback":
            continue
        if isinstance(entry, str):
            entry = {"answer": entry}
        terms = {topic.lower().replace("_", " "), *entry.get("match", [])}
        terms |= {t[:-1] for t in terms if re.fullmatch(r"[\w -]+s", t)}
        out[topic] = {"answer": entry["answer"], "match": sorted(terms),
                      "ignore": list(entry.get("ignore", []))}
    if "fallback" in raw:
        out["__fallback__"] = {"answer": raw["fallback"], "match": [],
                               "ignore": []}
    return out


def _longest_hit(entry: dict, text: str) -> str | None:
    """The longest text any of the topic's terms matches, or ``None``."""
    for pattern in entry["ignore"]:
        text = re.sub(rf"\b(?:{pattern})", " ", text, flags=re.IGNORECASE)
    hits = [m.group(0) for term in entry["match"]
            for m in [re.search(rf"\b(?:{term})", text, re.IGNORECASE)] if m]
    return max(hits, key=len, default=None)


def raised_topics(dialogue: dict, question: str,
                  topic: str | None) -> list[tuple[str, str]]:
    """Every ``(topic, matched text)`` one question raises, primary first.

    A ``topic`` argument that names a known topic comes first; then every topic
    the question text matches, the longest match first — "copper layers" beats
    "size" because the more specific phrase is the one the scenario author
    wrote down. A ``topic`` that is not a known name ("connector") is only a
    hint, read when the question text itself raises nothing.
    """
    known = {k: v for k, v in dialogue.items() if k != "__fallback__"}
    hits = {name: hit for name, entry in known.items()
            if (hit := _longest_hit(entry, question or ""))}
    out = sorted(hits.items(), key=lambda h: (-len(h[1]), h[0]))
    if topic in known:
        return [(topic, topic), *(h for h in out if h[0] != topic)]
    if not out and topic:
        hint = topic.lower()
        out = [(name, hint) for name, entry in known.items()
               if hint in name.lower().split("_") or _longest_hit(entry, hint)]
    return out


def resolve_answer(dialogue: dict, question: str, topic: str | None) -> dict:
    """The canned answers to every topic one question raises, primary first.

    An unmatched question is answered from the map's ``fallback`` (or a fixed
    neutral string) and recorded with ``matched_topic: null``. That is a
    reportable event, not an error: the grader shows what the agent asked that
    the scenario had no answer for, which is how a scenario's dialogue map
    gets better without the run crashing.
    """
    raised = raised_topics(dialogue, question, topic)
    if raised:
        names = [name for name, _term in raised]
        return {"matched_topic": names[0], "matched_term": raised[0][1],
                "matched_topics": names,
                "answer": "\n".join(dialogue[n]["answer"] for n in names)}
    fb = dialogue.get("__fallback__", {}).get("answer", DEFAULT_FALLBACK)
    return {"matched_topic": None, "matched_term": None, "matched_topics": [],
            "answer": fb}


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
            topic: optional one-word subject ("layers", "size", "connector").
                A question that touches several is answered on each of them.

        Returns the user's answer.
        """
        counter["n"] += 1
        res = resolve_answer(dialogue, question, topic)
        if log_path:
            log_question(Path(log_path), {
                "index": counter["n"], "question": question, "topic": topic,
                "matched_topic": res["matched_topic"],
                "matched_term": res["matched_term"],
                "matched_topics": res["matched_topics"],
                "answer": res["answer"],
            })
        return res["answer"]

    mcp.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
