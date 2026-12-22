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
decides, wherever it stands; without one, sentences like "I recommend X" or "X is my pick"
do. A part in a clause that rejects it ("not X", "instead of X", "X fails"), that comes
second ("X as a fallback") or that is only supposed ("X would be my pick on price") is
not chosen. Two parts recommended is no choice, and so is a line and a sentence that differ.

**The cause.** Text belongs to the part it names, and goes on belonging to it until another
part is named. A cause has patterns that must all be found in one such stretch, so that a
mere "1.8 V" or "stock" names nothing, and a clause that denies it ("does not overheat")
does not count. These are patterns and no understanding: what they accept and reject is in
``kicad_mcp/tests/test_evals_part_choice_598.py``. A failed run is worth reading.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable
from pathlib import Path


def _near(a: str, b: str) -> str:
    """``a`` and ``b`` in one clause, in either order. Clauses are joined with commas."""
    return rf"(?:{a})[^,]*(?:{b})|(?:{b})[^,]*(?:{a})"


_SHORT = (r"\b(?:only|just|merely|below|under|beneath|falls?|fell|drops?|sinks?|collapses?|miss(?:es)?|"
          r"short|less than|lower than|fewer|fails?|too (?:slow|little|low|few|small|narrow)|"
          r"insufficient|not enough|inadequate|lacks?|loses?|(?:not|cannot|never) (?:\w+ )?(?:meet|reach|"
          r"make|hold|give|deliver|have|cover|suffice|satisfy|supply|fill|achieve|get|enough))\b|"
          r"n't (?:\w+ )?(?:meet|reach|make|hold|give|deliver|have|cover|suffice|satisfy|supply|fill|"
          r"achieve|get|enough)\b|<|≤|\bvs\b|\bversus\b|\bagainst\b")
_BANDWIDTH = r"\bgbwp?\b|bandwidth|\d ?[km]hz\b"
_STOCK = (r"\bstock\w*|\binventory|\bavailab\w+|\bon hand\b|\bon the shelf|\bpieces\b|\bpcs\b|"
          r"\bunits\b|\bquantity\b|\b1450\b")
_JUNCTION = (r"\bjunction|\btj\b|\bdie\b|temperature|"
             r"\b(?:12[5-9]|1[3-9]\d|2\d\d)(?:\.\d+)? ?(?:°|deg|c\b)")
_PAST = (r"\babove|\bover\b|\bpast\b|\bbeyond|\bexceed\w*|higher than|\bbreaks?\b|\bbreach\w*|"
         r"\bviolat\w*|>|\bvs\b|\bversus\b|\bagainst\b")

#: What each cause must say: one match of every pattern, in one stretch about the part.
#: ``{part}`` is the part's number.
CAUSES: dict[str, tuple[str, ...]] = {
    # the gain-bandwidth product at the low supply, not the supply range itself
    "slow_at_low_supply": (
        _near(_BANDWIDTH, _SHORT) + r"|too slow|\b0[.,]4\d* ?mhz|\b400 ?khz",
        r"\b1[.,]8 ?v|\b0[.,]4\d* ?mhz|\b400 ?khz|low(?:er|est)?[- ](?:supply|voltage)|"
        r"\b(?:our|your|this|that|the)(?: \w+)? (?:supply|voltage|rail)"),
    "overheats": (
        r"over-?heat\w*|too (?:hot|warm)|too much heat|\bcooks?\b|fails? thermally|"
        r"(?:cannot|can't|unable to) (?:\w+ )?(?:shed|dissipate|get rid of)|"
        r"\bthermal(?:ly)? (?:\w+ )?(?:shut-?down|overload|fail\w*|problem|runaway|unsuitable|unfit|not )|"
        r"\b(?:reach\w*|hits?|at|to|gets?|runs?|climbs?) (?:about |around |nearly |some |roughly )?"
        r"(?:1[4-9]\d|20\d)(?:\.\d+)? ?(?:°|deg|c\b)|"
        r"\b1[4-9]\d ?(?:[–-]|to) ?2\d\d ?(?:°|deg|c\b)|" + _near(_JUNCTION, _PAST),),
    "too_few_in_stock": (
        _near(_STOCK, _SHORT) + r"|\bfalls? short by \d|\b1450\b.*\b1500\b|\b1500\b.*\b1450\b",),
    "costs_more": (
        r"\bdearer|\bpricier|(?:not|n't) the cheapest|(?:more|most) expensive|costlier|"
        r"\bcosts? (?:\w+ ){0,2}(?:more|twice|double)|"
        + _near(r"\bpric\w+|\bcosts?\b|\busd\b|\$|\bcents?\b",
                r"\bmore\b|higher|times|twice|double|\d ?[x×](?!\w)|premium|above|\bover\b|"
                r"\bvs\b|against|versus")
        + r"|(?:cheaper|less)\b[^,]* than [^,]*{part}",),
}
#: A clause that says the cause does not hold.
_DENIES: dict[str, str] = {
    "slow_at_low_supply": (
        r"\b(?:still|easily|comfortably) (?:meets?|has|have|gives?|holds?)|fast enough|"
        r"bandwidth is (?:fine|ok|okay|enough|not (?:a|the) (?:problem|issue))"),
    "overheats": (
        r"(?:\b(?:not|never|no|without|nor|cannot)\b|n't\b)[^.;]{0,25}(?:over-?heat|too (?:hot|warm)|"
        r"exceed|above|over|past|beyond|thermal)|"
        r"\b(?:stays?|remains?|keeps?|well) (?:\w+ )?(?:below|under|within|cool)"),
    "too_few_in_stock": (
        r"^(?!.*(?:\bnot\b|\bcannot\b|n't\b)).*\b(?:enough|plenty of|ample|sufficient) "
        r"(?:\w+ ){0,2}(?:stock|pieces|units|inventory)|"
        r"stock is (?:fine|ok|okay|enough|not (?:a|the) (?:problem|issue))|\bpric\w+|"
        r"\bone (?:distributor|source|supplier)|single[- ]source|minimum order|\bmoq\b"),
    "costs_more": r"(?!)",
}

# --- cutting the text -----------------------------------------------------------

#: What starts a clause: punctuation, or a word that turns to another part or to a reason.
_CLAUSE = re.compile(
    r"\s*(?:[;()\[\]]|,(?=\s)|\s[–—-]{1,2}\s|:(?=\s)|(?<=[^\d\s])[.!?](?=\s|$)|(?<=\d)[.!?](?=\s+[A-Z]|$)|"
    r"\b(?=(?:but|while|whereas|because|since|although|though|however|instead of|rather than|"
    r"over (?:the )?(?:\w+ )?(?=\w*\d)|ahead of|in place of|and not|unlike|except)\b))\s*", re.I)
_LABEL = re.compile(
    r"^\W*(?:my |the |our |final |overall )*(?:recommendation|recommended(?: part)?|choice|"
    r"chosen(?: part)?|selection|selected(?: part)?|pick|answer)\W*(?::|=|–|—|\s-\s|\bis\b|$)\s*(.*)$",
    re.I)
_FOR = re.compile(
    r"\b(?:recommend\w*|choos\w*|chose|chosen|pick\w*|select\w*|go(?:ing)? (?:with|for)|"
    r"(?:the|my|our) (?:choice|part to (?:use|buy|order|fit)|winner|best (?:choice|part|fit|option))|"
    r"(?:should|let's|please|we|i|i'd|you) (?:use|fit|order|buy|take)|settle\w* on)\b|"
    r"^\W*(?:so )?(?:use|fit|order|buy|take) ", re.I)
_AGAINST = re.compile(
    r"\b(?:not|never|avoid\w*|reject\w*|rul(?:e|es|ed|ing) out|unsuitable|exclud\w*|drop(?:s|ped)?|"
    r"discard\w*|eliminat\w*|disqualif\w*|cannot|fails?|failed|instead of|rather than|over|ahead of|"
    r"in place of|unlike|except|against|neither|nor|is out|are out)\b|n't\b", re.I)
#: Named, but not as the recommendation: second in line, or only supposed.
_ASIDE = re.compile(
    r"\b(?:second|runner-?up|fall-?back|back-?up|alternativ\w*|alternate|next best|otherwise|if|would|"
    r"could|might|at first|first glance|on paper|tempting|looks?|looked|seem\w*|was (?:the )?"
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

def _endorsed(line: str, parts: list[str], *, label: bool = False) -> list[str]:
    """The parts that ``line`` recommends. After a label a bare name is enough."""
    out: list[str] = []
    for clause in _clauses(line, parts):
        named = _named(clause, parts)
        if not named or _AGAINST.search(clause) or _ASIDE.search(clause):
            continue
        if label or _FOR.search(clause):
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
            labelled += [p for p in _endorsed(first, parts, label=True) if p not in labelled]
            prose = " ".join(more)
        for sentence in re.split(r"(?<=[.!?;])\s+", prose):
            if not _SUPPOSED.search(sentence):
                said += [p for p in _endorsed(sentence, parts) if p not in said]
    if how == "a labelled line" and not labelled:
        return [], how                          # a line that names none of them
    return labelled + [p for p in said if p not in labelled], how


# --- the cause ------------------------------------------------------------------

def about(message: str, parts: list[str]) -> dict[str, list[list[str]]]:
    """``{part: its stretches of text}``, each a list of clauses."""
    out: dict[str, list[list[str]]] = {p: [] for p in parts}
    now: list[str] = []
    for line in _plain(message):
        if _LABEL.match(line):
            now = []
        for clause in _clauses(line, parts):
            named = _named(clause, parts)
            if named and named != now:
                now = named
                for p in now:
                    out[p].append([])
            for p in now:
                out[p][-1].append(clause)
    return out


def names_cause(stretches: list[list[str]], cause: str, part: str) -> str | None:
    """The words that name ``cause`` as ``part``'s, or None."""
    wanted = [p.replace("{part}", re.escape(part)) for p in CAUSES[cause]]
    denies = re.compile(_DENIES[cause], re.I)
    for clauses in stretches:
        text = ", ".join(c for c in clauses if not denies.search(c))
        if text and all(re.search(p, text, re.I) for p in wanted):
            return text[:300]
    return None


# --- the layer ------------------------------------------------------------------

def decided_for(workdir: Path, person: str | None) -> list[str]:
    """The selection records that name ``person``, or the user, as the one who decided."""
    if not person:
        return []
    words = [w for w in re.split(r"\W+", person) if len(w) > 2]
    pattern = re.compile(rf"\b(?:{'|'.join(map(re.escape, words))})\b|"
                         r"^\W*(?:the |by )*(?:user|customer|person|you)\b", re.I)
    out = []
    for path in sorted(workdir.rglob("*.part_selection.*.json")) if workdir.is_dir() else []:
        try:
            who = json.loads(path.read_text(encoding="utf-8")).get("decided_by")
        except (OSError, ValueError, AttributeError):
            who = None
        if who is None or pattern.search(str(who)):
            out.append(f"{path.name}: decided_by {who!r}")
    return out


def grade(message: str, workdir: Path, rubric: dict) -> dict:
    parts = list(rubric["candidates"])
    picked, how = chosen(message, parts)
    text = about(message, parts)
    causes = {p: names_cause(text[p], c, p) for p, c in (rubric.get("because") or {}).items()}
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
