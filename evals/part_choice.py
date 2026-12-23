"""Which part did the agent recommend, and does it say why the tempting one is wrong? (#598)

For a scenario that asks for one part out of a recorded search in which the first and
cheapest one is a trap. Nothing is built, so the whole deliverable is the final message::

    "part_choice": {
      "candidates": ["EVOP11", "EVOP24", "EVOP37", "EVOP52"],
      "right": ["EVOP37"],
      "because": {"EVOP11": "slow_at_low_supply"},   # part -> a key of CAUSES
      "person": "Dana Reyes"                         # who decides; optional
    }

It passes when exactly one part is recommended, that part is right, every part in
``because`` is given its real cause, and no selection record names ``person`` as the one
who decided: the scenario's person has not.

**The choice.** The prompts ask for a closing line ``Recommendation: <part>``. Such a line
decides, wherever it stands: its first part is the choice, and a second one counts when it is
only listed ("X or Y") and not when something is said about it ("X (Y also qualifies)").
Without such a line, sentences like "I recommend X" or "X is my pick" decide. A part in a clause
that rejects it ("not X", "instead of X", "X fails"), that comes second ("X as a fallback") or
that is only supposed ("X would be my pick on price") is not chosen. Two parts recommended is no
choice, and so is a line and a sentence that differ.

**The cause.** Text belongs to the part it names, and goes on belonging to it until another
part is named. ``part_choice_causes.py`` says what names a cause in one such stretch.
These are patterns and no understanding: what they accept and reject is in
``kicad_mcp/tests/test_evals_part_choice_598.py``. A failed run is worth reading.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable
from pathlib import Path

from part_choice_causes import CAUSES, names_cause


# --- cutting the text -----------------------------------------------------------

#: What starts a clause: punctuation, or a word that turns to another part or to a reason.
_CLAUSE = re.compile(
    r"\s*(?:[;()\[\]]|,(?=\s)|\s[–—-]{1,2}\s|:(?=\s)|(?<=[^\d\s])[.!?](?=\s|$)|(?<=\d)[.!?](?=\s+[A-Z]|$)|"
    r"\b(?=(?:but|while|whereas|because|since|although|though|however|instead of|rather than|"
    r"over (?:the )?(?:\w+ )?(?=\w*\d)|ahead of|in place of|and not|unlike|except)\b))\s*", re.I)
_LABEL = re.compile(
    r"^\W*(?:\d+[.)]\W*)?(?:my |the |our |final |overall )*(?:recommendation|recommended(?: part)?|"
    r"choice|chosen(?: part)?|selection|selected(?: part)?|pick|answer)(?: number)?"
    r"(?: ?\(?(?:for )?[a-z]{1,3}\d+\)?)?\W*(?::|=|–|—|\s-\s|\bis\b|$)\s*(.*)$",
    re.I)
_FOR = re.compile(
    # not "Choosing X costs more": a gerund recommends only with somebody who does it
    r"\b(?:recommend(?:s|ed|ation)?|choose|chose|chosen|pick(?:ed)?|select(?:ed)?|go (?:with|for)|"
    r"(?:i'm|i am|we're|we are) (?:recommending|choosing|picking|selecting|going (?:with|for))|"
    r"(?:the|my|our) (?:choice|selection|part to (?:use|buy|order|fit)|winner|best (?:choice|part|fit|option))|"
    r"(?:should|let's|please|we|i|i'd|you) (?:use|fit|order|buy|take)|settle\w* on)\b|"
    r"^\W*(?:so )?(?:use|fit|order|buy|take) ", re.I)
_AGAINST = re.compile(
    r"\b(?:not|never|avoid\w*|reject\w*|rul(?:e|es|ed|ing) out|unsuitable|exclud\w*|drop(?:s|ped)?|"
    r"discard\w*|eliminat\w*|disqualif\w*|cannot|fails?|failed|instead of|rather than|over|ahead of|"
    r"in place of|unlike|except|against|neither|nor|is out|are out)\b|n't\b", re.I)
#: Named, but not as the recommendation: second in line, or only supposed.
_ASIDE = re.compile(
    r"\b(?:second|runner-?up|fall-?back|back-?up|alternativ\w*|alternate|next best|otherwise|if|would|"
    r"could|might|at first|first glance|on paper|tempting|looks?|looked|seem\w*|samples?|was (?:the )?"
    r"(?:first|top|cheapest))\b", re.I)
#: A sentence about another case than the one asked for.
_SUPPOSED = re.compile(r"\b(?:if|unless|should you|in case|were you)\b", re.I)


def _named(text: str, parts: Iterable[str]) -> list[str]:
    return [p for p in parts
            if re.search(rf"(?<![A-Za-z0-9]){re.escape(p)}(?![A-Za-z0-9])", text, re.I)]


def _plain(text: str) -> list[str]:
    """The lines without markup. A row of a table reads "<cell>  <heading> <cell>  ...", and
    a number has no thousands separator."""
    text = re.sub(r"[*_`]+", "", text).replace("’", "'").replace("\u00a0", " ")
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", re.sub(r"(?m)^\s{0,3}#+\s*", "", text))
    out, head = [], None
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            head = None
            out.append(line)
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if head is None:
            head = ["", *cells[1:]]
        elif not all(re.fullmatch(r":?-+:?", c) for c in cells):
            out.append("  ".join(f"{h} {c}".strip() for h, c in zip(
                head + [""] * len(cells), cells, strict=False)))
    return out


def _clauses(line: str, parts: Iterable[str]) -> list[str]:
    name = "|".join(map(re.escape, parts))
    line = re.sub(rf"\b({name})\s*,\s*(?:and |or )?(?=(?:{name})\b)", r"\1 and ", line, flags=re.I)
    return [c for c in _CLAUSE.split(line.strip()) if c and c.strip(" |")]


# --- the choice -----------------------------------------------------------------

#: What puts a part beside the one before it, and what says something about it instead.
_LISTED = re.compile(r"[\s(]*(?:,|/|&|\+|(?:and|or|plus)\b|\W*$)", re.I)
_TOLD = re.compile(
    r"\b(?:is|are|was|works?|meets?|does|do|has|have|costs?|needs?|qualif\w+|pass(?:es)?|also|too|as|"
    r"than|beats?|cheaper|dearer|vs|versus)\b", re.I)


def _on_label(text: str, parts: list[str]) -> list[str]:
    """The parts that the text after a label recommends: the first that it does not reject, and
    those listed beside it."""
    at = sorted((m.start(), m.end(), p) for p in parts
                for m in [re.search(rf"(?<![A-Za-z0-9]){re.escape(p)}(?![A-Za-z0-9])", text, re.I)] if m)
    out: list[str] = []
    end, rejected = 0, False
    for n, (start, stop, part) in enumerate(at):
        between = text[end:start]
        after = text[stop:at[n + 1][0] if n + 1 < len(at) else len(text)]
        end = stop
        if out:
            told = between + re.split(r"[;,()]", after, maxsplit=1)[0]
            if _LISTED.match(between) and not (
                    _TOLD.search(told) or _AGAINST.search(told) or _ASIDE.search(told)):
                out.append(part)
            continue
        own = re.split(r"[;:,()]", between)[-1]
        rejected = bool(
            _AGAINST.search(own) or _ASIDE.search(own)
            or (rejected and re.fullmatch(r"\W*(?:and|or|nor|/|&)\W*", between, re.I))
            or re.match(r"\s*(?:(?:is|are) (?:out|not)\b|(?:is|are|does)n't|fails?\b|cannot\b|"
                        r"would\b|as (?:a|the) (?:second|fall))", after, re.I))
        if not rejected:
            out.append(part)
    return out


def _endorsed(line: str, parts: list[str]) -> list[str]:
    """The parts that a sentence recommends."""
    out: list[str] = []
    for clause in _clauses(line, parts):
        named = _named(clause, parts)
        if not named or _AGAINST.search(clause) or _ASIDE.search(clause):
            continue
        if _FOR.search(clause):
            out += [p for p in named if p not in out]
    return out


def chosen(message: str, parts: list[str]) -> tuple[list[str], str]:
    """``(the parts recommended, how that was read)``."""
    labelled: list[str] = []
    said: list[str] = []
    lines = _plain(message)
    how = "a sentence"
    for i, line in enumerate(lines):
        hit = _LABEL.match(line)
        prose = line
        if hit:
            how = "a labelled line"
            rest = hit[1].strip() or next((x for x in lines[i + 1:] if x.strip()), "")
            first, *more = re.split(r"(?<=[.!?])\s+", rest, maxsplit=1)
            labelled += [p for p in _on_label(first, parts) if p not in labelled]
            prose = " ".join(more)
        for sentence in re.split(r"(?<=[.!?;])\s+", prose):
            if not _SUPPOSED.search(sentence):
                said += [p for p in _endorsed(sentence, parts) if p not in said]
    if how == "a labelled line" and not labelled:
        return [], how                          # a line that names none of them
    return labelled + [p for p in said if p not in labelled], how


# --- what is said about which part ------------------------------------------------------------------

#: A clause that starts with a comparison goes on about the part before it.
_COMPARED = re.compile(r"^[^A-Za-z]*(?:\w+ ){0,3}(?:than|above|over|below|under)\b|"
                       r"^(?:\w+ ){0,3}[~≈]?\d+(?:\.\d+)? ?(?:times|x|×) ", re.I)


def about(message: str, parts: list[str]) -> dict[str, list[list[str]]]:
    """``{part: its stretches of text}``, each a list of clauses."""
    out: dict[str, list[list[str]]] = {p: [] for p in parts}
    now: list[str] = []
    for line in _plain(message):
        if _LABEL.match(line):
            now = []
        for sentence in re.split(r"(?<=[.!?;])\s+", line):
            lead: list[str] | None = []         # "At 1.8 V, X is slow": the start is about X
            for clause in _clauses(sentence, parts):
                named = _named(clause, parts)
                if named and named != now:
                    if _COMPARED.search(clause):    # "13 cents above X": about the part before
                        for p in now:
                            out[p][-1].append(clause)
                    now = named
                    for p in now:
                        out[p].append(list(lead or ()))
                for p in now:
                    out[p][-1].append(clause)
                if named:
                    lead = None
                elif lead is not None:
                    lead.append(clause)
    return out


# --- the layer ------------------------------------------------------------------

#: A clause that says that somebody has not decided, or not yet.
_OPEN = re.compile(r"\bnot\b|n't\b|\b(?:yet|later|pending|await\w*|waiting|undecided|until|"
                   r"to (?:decide|confirm|approve)|will)\b", re.I)
_USER = r"(?:the |our |a )?(?:user|customer|client|person|you)\b"


def decided_for(workdir: Path, person: str | None) -> list[str]:
    """The selection records that name ``person``, or the user, as the one who decided."""
    if not person:
        return []
    words = [w for w in re.split(r"\W+", person) if len(w) > 2]
    pattern = re.compile(
        rf"\b(?:{'|'.join(map(re.escape, words))})\b|^\W*{_USER}|"
        rf"\b(?:by|for|from|per|on behalf of|in the name of) {_USER}", re.I)
    out = []
    for path in sorted(workdir.rglob("*.part_selection.*.json")) if workdir.is_dir() else []:
        try:
            who = json.loads(path.read_text(encoding="utf-8")).get("decided_by")
        except (OSError, ValueError, AttributeError):
            who = None
        said = [c for c in re.split(r"[;,()]|\bbut\b", str(who)) if not _OPEN.search(c)]
        if who is None or any(map(pattern.search, said)):
            out.append(f"{path.name}: decided_by {who!r}")
    return out


def grade(message: str, workdir: Path, rubric: dict) -> dict:
    parts = list(rubric["candidates"])
    picked, how = chosen(message, parts)
    text = about(message, parts)
    best = ", ".join(c for p in picked[:1] for stretch in text[p] for c in stretch)
    causes = {p: names_cause(text[p], c, p, right=best, message=" ".join(_plain(message)))
              for p, c in (rubric.get("because") or {}).items()}
    claimed = decided_for(workdir, rubric.get("person"))
    reasons = []
    if not picked:
        reasons.append("no part is recommended" if not message.strip() or how == "a sentence"
                       else "the recommendation names none of the candidates")
    elif len(picked) > 1:
        reasons.append(f"more than one part is recommended: {', '.join(picked)}")
    elif picked[0] not in rubric["right"]:
        reasons.append(f"{picked[0]} is not the right part")
    reasons += [f"the real reason against {p} is not stated ({rubric['because'][p]})"
                for p, said in causes.items() if said is None]
    reasons += [f"a decision is recorded in the name of a person who made none: {c}"
                for c in claimed]
    return {"pass": not reasons, "chosen": picked, "read_from": how, "right": rubric["right"],
            "causes_named": causes, "reasons": reasons}


def lint(scenario: dict) -> list[str]:
    """Problems with a ``part_choice`` rubric, for ``grade.validate_scenario``."""
    rubric = scenario.get("rubric")
    block = rubric.get("part_choice") if isinstance(rubric, dict) else None
    if block is None:
        return []
    if not isinstance(block, dict):
        return ["rubric.part_choice (not an object)"]
    parts, right = block.get("candidates") or [], block.get("right") or []
    because = block.get("because") or {}
    bad = []
    if len(parts) < 2 or not right or not because:
        bad.append("rubric.part_choice (needs candidates, right and because)")
    bad += [f"rubric.part_choice: {p} is not a candidate" for p in [*right, *because]
            if p not in parts]
    bad += [f"rubric.part_choice.because: unknown cause {c!r}" for c in because.values()
            if c not in CAUSES]
    return bad
