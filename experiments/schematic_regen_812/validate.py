"""Does the scorer see the seeded errors, and stay silent on the controls? (PROTOCOL.md, section 4)

    python seeds.py fetch HOSTS                                  # once, with the dataset Python
    python -I validate.py --hosts HOSTS --random-seed 1 --out results.json [--scorer scorer.py]
    python -I validate.py --hosts HOSTS --random-seed 1 --out results.json --only-self-test

The scorer is known here only by its command line:

    scorer.py compare ORIGINAL.kicad_sch CANDIDATE.kicad_sch     # section 3
    scorer.py boxes SHEET.kicad_sch    # [{"kind": "text"|"body", "owner": "R1"|null,
                                       #   "text": string|null, "box": [x1, y1, x2, y2],
                                       #   "outer": the same with a label's outline}, ...]

Every case is confirmed with KiCad before the scorer is asked (``seeds.confirm``). The same cases
are then put to three stand-ins: one that repeats KiCad's facts, which must pass, one that always
answers zero and one that counts everything twice, which must not. The exit code is 0 only when
the stand-ins fare as they should and the scorer passes.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import random
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))                # Python's -I leaves the script's own folder out

import kicad_facts as kf
import seeds

LEAST = 3                                    # sites per class the protocol asks for
MEDIAN, P95 = 0.05, 0.15                     # G1
#: Tries per class and host: sites looked at, and those of them taken to KiCad.
LOOKS, ASKS = 600, 25
STAND_INS = {"KiCad's own facts": 1, "always zero": 0, "everything twice": 2}


# --- hosts and cases --------------------------------------------------------------------------

def load_hosts(folder: Path, work: Path) -> dict[str, tuple[Path, kf.Facts]]:
    """Each host copied as it is, with the facts about it. A benchmark project is refused."""
    paths = {n: seeds.REPO / p for n, p in seeds.REPO_HOSTS.items()}
    projects = {}
    for row in seeds.dev_rows():
        paths[row["id"]] = folder / row["id"] / f"{row['id']}.kicad_sch"
        projects[row["id"]] = row["project"].lower()
        if hashlib.sha256(paths[row["id"]].read_bytes()).hexdigest() != row["sha256"]:
            sys.exit(f"{row['id']} is not the file that was selected")
    manifest = HERE / "manifest.json"
    listed = manifest.read_text().lower() if manifest.is_file() else ""
    if clash := [n for n, p in projects.items() if f'"{p}"' in listed]:
        sys.exit(f"hosts that are named in the benchmark's manifest: {clash}")

    def one(item):
        name, path = item
        project = kf.Project.load(path)
        (work / name).mkdir(parents=True)
        for part in [*project.files, *([Path(project.root).stem + ".kicad_pro"] if project.pro
                                       else [])]:
            shutil.copy(path.parent / part, work / name / part)
        facts = kf.Facts(project)
        for loose in (True, False):          # asked now, so that the threads share the answers
            facts.counts(loose=loose)
        if not facts.erc_steady:
            print(f"{name}: KiCad's ERC differs from run to run; no ERC site is taken here")
        lost = [p for p in facts.pins if not p.ref.startswith("#")
                and (p.ref, p.number) not in facts.netlist.net_of]
        if lost:
            msg = f"{name}: KiCad's netlist leaves out {len(lost)} pins; not a fit host"
            raise ValueError(msg)
        return name, (work / name / project.root, facts)
    with ThreadPoolExecutor(4) as pool:
        return dict(pool.map(one, paths.items()))


@dataclass
class Case:
    kind: str
    host: str
    seed: seeds.Seed
    original: Path
    candidate: Path
    truth: dict


@dataclass
class Class:
    cases: list[Case] = field(default_factory=list)
    dropped: collections.Counter = field(default_factory=collections.Counter)
    used_up: bool = True                     # no host had another site


def _next_case(maker, base: kf.Facts, dropped: collections.Counter):
    """The next site of a host that KiCad confirms, or ``None``."""
    asked = 0
    for _ in range(LOOKS):
        seed = next(maker, None)
        if seed is None or asked == ASKS:
            return None
        why, new = seed, None
        if isinstance(seed, seeds.Seed):
            asked += 1
            new = kf.Facts(seed.project)
            try:
                why = seeds.confirm(seed, base, new)
            except kf.KicadError as e:
                why = f"KiCad refuses the file: {str(e)[:80]}"
        if why is None:
            return seed, seeds.answer(base, new)
        dropped[why] += 1
    return None


def build(kind: str, hosts: dict, number: int, random_seed: int, work: Path) -> Class:
    """``number`` confirmed cases of a class, one host after the other in random order."""
    out, order = Class(), sorted(hosts)
    random.Random(f"{random_seed}:{kind}").shuffle(order)
    makers = {h: seeds.MAKERS[kind](hosts[h][1], random.Random(f"{random_seed}:{kind}:{h}"))
              for h in order}
    want = len(hosts) if kind in seeds.WHOLE else number
    while makers and len(out.cases) < want:
        for host in [h for h in order if h in makers]:
            if len(out.cases) == want:
                break
            found = _next_case(makers[host], hosts[host][1], out.dropped)
            if found is None:
                del makers[host]
                continue
            seed, truth = found
            folder = work / f"{kind.replace(' ', '_')}_{len(out.cases)}_{host}"
            original = hosts[host][0]
            candidate = original if kind == "C1" else seed.project.save(folder)
            out.cases.append(Case(kind, host, seed, original, candidate, truth))
    out.used_up = not makers
    return out


# --- asking a scorer --------------------------------------------------------------------------

def ask(command: list[str], *args: str | Path) -> tuple[object, str]:
    """The scorer's answer, or ``None`` and what went wrong."""
    try:
        done = subprocess.run([*command, *map(str, args)], capture_output=True, text=True,
                              timeout=600, check=False)
    except subprocess.TimeoutExpired:
        return None, "no answer in 600 s"
    try:
        return json.loads(done.stdout), ""
    except json.JSONDecodeError:
        last = (done.stderr.strip() or "no output").splitlines()[-1]
        said = re.sub(r"/\S+/", "", last)[:200]  # no backslash inside an f-string before 3.12
        return None, f"no JSON (exit code {done.returncode}): {said}"


def differences(case: Case, got: dict) -> list[str]:
    """Where the scorer's numbers are not those of the protocol's formulas worked out here,
    beyond what the table demands."""
    paths = [f"netlist.{k}" for k in ("equivalent", "shorts", "opens", *seeds.LISTS)]
    if case.seed.only is not None:
        paths += [f"drawing.delta.{k}" for k in kf.KINDS]
    if case.kind[0] in "EP":
        paths += ["erc.new_errors", "erc.new_warnings"]

    def value(answer, path):
        v = seeds.look_up(answer, path)
        # Pins may be written in more than one way, so only their number is compared.
        return len(v) if path.startswith("netlist.pins") and isinstance(v, list) else v
    return [f"{p}: {value(got, p)!r}, here {value(case.truth, p)!r}" for p in paths
            if value(got, p) != value(case.truth, p)]


def judge(command: list[str], classes: dict[str, Class], jobs: int) -> dict[str, list[dict]]:
    def one(case):
        got, error = ask(command, "compare", case.original, case.candidate)
        wrong, differs = [error], []
        if not error:
            try:
                wrong, differs = seeds.broken(case.seed.must, got), differences(case, got)
            except (AttributeError, KeyError, TypeError, ValueError) as e:
                wrong = [f"the answer has not the form of section 3: {e!r}"]
        return {"host": case.host, "what": case.seed.what, "ok": not wrong, "wrong": wrong,
                "differs": differs}
    with ThreadPoolExecutor(jobs) as pool:
        return {k: list(pool.map(one, c.cases)) for k, c in classes.items()}


# --- G1: boxes against the plot ---------------------------------------------------------------

def _plain(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\\n", " ")).strip()


def box_error(got: kf.Rect, want: kf.Rect) -> float:
    """How far the edges are off, both of one direction together, as a share of the plotted
    extent; the worse direction counts. A box of the right size in the wrong place is wrong."""
    return max((abs(got[k] - want[k]) + abs(got[k + 2] - want[k + 2]))
               / max(want[k + 2] - want[k], 0.01) for k in (0, 1))


def compare_boxes(truth: list[kf.Box], got: list[dict]) -> dict[str, dict]:
    """Errors per kind. A box one side lacks counts as an error of 1. Texts of which the protocol
    does not say whether they count (``kf.UNSETTLED``) may be there or not. A label's outline is
    counted with, so it is held against the plot as well; the worse of the two errors is taken."""
    def error(j, i, pen):
        t, g = truth[i], got[j]
        return max(box_error(g["box"], getattr(t, pen)), box_error(g["outer"], t.outer)
                   if t.outer != t.ink else 0.0)
    pairs = []
    for i, t in enumerate(truth):
        for j, g in enumerate(got):
            if t.kind != g["kind"] or (g.get("owner") and t.owner and g["owner"] != t.owner):
                continue
            if t.kind == "text" and _plain(g.get("text")) not in (_plain(t.text), _plain(t.shown)):
                continue
            pairs.append((sum(abs(a - b) for a, b in zip(g["box"], t.ink, strict=True)), i, j))
    mate: dict[int, int] = {}
    for _distance, i, j in sorted(pairs):
        if i not in mate and j not in mate.values():
            mate[i] = j
    out = {}
    for kind in ("text", "body"):
        sure = [i for i, t in enumerate(truth) if t.kind == kind and t.tag not in kf.UNSETTLED]
        both = [i for i in sure if i in mate]
        extra = [g for j, g in enumerate(got) if g["kind"] == kind and j not in mate.values()]
        lone = [1.0] * (len(sure) - len(both) + len(extra))
        out[kind] = {
            "boxes": len(sure), "missing": len(sure) - len(both), "extra": len(extra),
            "ink": sorted([error(mate[i], i, "ink") for i in both] + lone),
            "line": sorted([error(mate[i], i, "line") for i in both] + lone),
            "worst": [f"{truth[i].tag} {truth[i].owner or ''} {_plain(truth[i].text)[:30]}"
                      for i in sorted(both, key=lambda i: -error(mate[i], i, "ink"))[:3]]}
    return out


def _at(errors: list[float], share: float) -> float:
    return errors[max(0, math.ceil(share * len(errors)) - 1)] if errors else 0.0


def geometry(command: list[str], hosts: dict, jobs: int) -> dict:
    """G1 on every host. Judged on the ink; the middle of the pen is shown beside it."""
    def one(item):
        name, (root, facts) = item
        kinds = {k: collections.defaultdict(list) for k in ("text", "body")}
        for file in facts.project.files:
            truth = [b for b in facts.boxes if b.file == file]
            if all(b.tag in kf.UNSETTLED for b in truth):
                continue                     # a root that only holds sub-sheets
            got, error = ask(command, "boxes", root.parent / file)
            if error:
                return name, {"ok": False, "error": error}
            try:
                results = compare_boxes(truth, got)
            except (AttributeError, KeyError, TypeError, ValueError) as e:
                return name, {"ok": False, "error": f"not a list of boxes: {e!r}"}
            for kind, result in results.items():
                for key, value in result.items():
                    kinds[kind][key] += value if isinstance(value, list) else [value]
        out = {"ok": True}
        for kind, r in kinds.items():
            row = {k: sum(r[k]) for k in ("boxes", "missing", "extra")}
            for pen in ("ink", "line"):
                errors = sorted(r[pen])
                row[pen] = {word: round(_at(errors, share), 4)
                            for word, share in (("median", 0.5), ("p95", 0.95))}
            row["worst"] = r["worst"][:3]
            row["ok"] = row["ink"]["median"] <= MEDIAN and row["ink"]["p95"] <= P95
            out[kind], out["ok"] = row, out["ok"] and row["ok"]
        return name, out
    with ThreadPoolExecutor(jobs) as pool:
        return dict(pool.map(one, hosts.items()))


# --- stand-ins, to see that this file can say no -----------------------------------------------

def _times(value: object, factor: int) -> object:
    """An answer with every count and list multiplied; 0 also makes everything equivalent."""
    if isinstance(value, dict):
        return {k: v if k == "checked" else _times(v, factor) for k, v in value.items()}
    if isinstance(value, bool):
        return value or factor == 0
    return value * factor if isinstance(value, (int, list)) else value


def stand_in(argv: list[str]) -> None:
    factor, answers, command, *paths = argv
    known = json.loads(Path(answers).read_text())[command][paths[-1]]
    print(json.dumps(_times(known, int(factor))))


def write_answers(path: Path, classes: dict[str, Class], hosts: dict) -> None:
    path.write_text(json.dumps({
        "compare": {str(c.candidate): c.truth for k in classes.values() for c in k.cases},
        "boxes": {str(root.parent / f): [
            {"kind": b.kind, "owner": b.owner, "text": b.text, "box": b.ink,
             "outer": b.outer}
            for b in facts.boxes if b.file == f]
            for root, facts in hosts.values() for f in facts.project.files}}))


# --- the report -------------------------------------------------------------------------------

def passes(judged: dict[str, list[dict]], boxes: dict) -> bool:
    """The protocol's pass mark, without the classes that have no site."""
    return (all(r["ok"] for k, some in judged.items() if k not in seeds.EXTRA for r in some)
            and all(g["ok"] for g in boxes.values()))


def print_classes(classes: dict[str, Class], judged: dict[str, list[dict]]) -> None:
    print(f"\n{'class':18}{'cases':>6}{'hosts':>6}{'right':>6}{'exact':>6}  sites dropped")
    for kind, c in classes.items():
        rows = judged[kind]
        note = "" if len(c.cases) >= LEAST else (
            " UNPROVED: no site" if not c.cases else f" only {len(c.cases)} site(s) on all hosts")
        drops = "; ".join(f"{n} {why}" for why, n in c.dropped.most_common(4))
        print(f"{kind:18}{len(rows):6}{len({r['host'] for r in rows}):6}"
              f"{sum(r['ok'] for r in rows):6}{sum(not r['differs'] for r in rows):6} {note} "
              f"{drops}")
    for kind, rows in judged.items():
        for r in rows:
            for word, some in (("WRONG", r["wrong"]), ("differs", r["differs"])):
                if some:
                    print(f"  {word} {kind} {r['host']}: {r['what']}: {'; '.join(some)[:300]}")


def print_boxes(boxes: dict) -> None:
    print("\nG1, error against the plotted ink (in brackets: against the middle of the pen)")
    for host, g in boxes.items():
        if "error" in g:
            print(f"  {host:20} FAILED: {g['error']}")
            continue
        for kind in ("text", "body"):
            r = g[kind]
            print(f"  {host:20} {kind} n={r['boxes']:<4} median {r['ink']['median']:.1%} "
                  f"({r['line']['median']:.1%})  p95 {r['ink']['p95']:.1%} ({r['line']['p95']:.1%})"
                  f"  missing {r['missing']} extra {r['extra']}  {'ok' if r['ok'] else 'FAILED'}")


def self_test(classes: dict[str, Class], hosts: dict, work: Path, jobs: int) -> tuple[bool, dict]:
    """The stand-ins on the same cases: is each passed or refused as it should be?"""
    answers, out, right = work / "answers.json", {}, True
    write_answers(answers, classes, hosts)
    print("\nstand-ins put in the scorer's place")
    for name, factor in STAND_INS.items():
        command = [sys.executable, "-I", str(HERE / "validate.py"), "stand-in", str(factor),
                   str(answers)]
        judged, boxes = judge(command, classes, jobs), geometry(command, hosts, jobs)
        passed = passes(judged, boxes)
        refused = [k for k, rows in judged.items() if not all(r["ok"] for r in rows)]
        g1 = all(g["ok"] for g in boxes.values())
        out[name] = {"passed": passed, "refused_in": refused, "g1": g1}
        right &= passed == (factor == 1)
        print(f"  {name:18} {'passed' if passed else 'refused'}"
              f"{'' if passed == (factor == 1) else '  <- NOT AS IT SHOULD BE'}"
              f"  G1 {'met' if g1 else 'failed'}  wrong in: {', '.join(refused) or '-'}")
    return right, out


def main(argv: list[str]) -> int:
    if argv[:1] == ["stand-in"]:
        stand_in(argv[1:])
        return 0
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--hosts", type=Path, required=True, help="folder seeds.py fetch wrote")
    parser.add_argument("--random-seed", type=int, required=True, help="picks the sites")
    parser.add_argument("--out", type=Path, required=True, help="results as JSON")
    parser.add_argument("--scorer", type=Path, default=HERE / "scorer.py")
    parser.add_argument("--sites", type=int, default=6, help="cases per class")
    parser.add_argument("--classes", nargs="*", help="only these, e.g. N1 'X1 k=3'")
    parser.add_argument("--only-self-test", action="store_true", help="do not call the scorer")
    parser.add_argument("--keep", type=Path, help="leave the edited sheets in this new folder")
    parser.add_argument("--jobs", type=int, default=4)
    a = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="validate_") as tmp:
        work = a.keep or Path(tmp)
        hosts = load_hosts(a.hosts, work / "hosts")
        print(f"{len(hosts)} hosts; random seed {a.random_seed}")
        kinds = a.classes or list(seeds.MAKERS)
        with ThreadPoolExecutor(a.jobs) as pool:
            built = pool.map(lambda k: build(k, hosts, a.sites, a.random_seed, work / "cases"),
                             kinds)
            classes = dict(zip(kinds, built, strict=True))
        ok, stand_ins = self_test(classes, hosts, work, a.jobs)
        result = {"random_seed": a.random_seed, "hosts": sorted(hosts), "stand_ins": stand_ins}
        command = [sys.executable, "-I", str(a.scorer)]
        if a.only_self_test:
            command, judged = [], {k: [{"host": c.host, "what": c.seed.what, "ok": True,
                                        "wrong": [], "differs": []} for c in v.cases]
                                   for k, v in classes.items()}
        else:
            result["scorer_sha256"] = hashlib.sha256(a.scorer.read_bytes()).hexdigest()
            judged = judge(command, classes, a.jobs)
            result["boxes"] = geometry(command, hosts, a.jobs)
            ok &= passes(judged, result["boxes"])
            print_boxes(result["boxes"])
    print_classes(classes, judged)
    unproved = [k for k, c in classes.items() if not c.cases]
    result |= {"unproved": unproved, "passed": None if a.only_self_test else ok, "classes": {
        k: {"cases": judged[k], "dropped": dict(c.dropped), "used_up": c.used_up}
        for k, c in classes.items()}}
    a.out.write_text(json.dumps(result, indent=1) + "\n")
    print(f"\n{'stand-ins only: ' if a.only_self_test else ''}{'PASSED' if ok else 'FAILED'}"
          f"{'; unproved: ' + ', '.join(unproved) if unproved else ''}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
