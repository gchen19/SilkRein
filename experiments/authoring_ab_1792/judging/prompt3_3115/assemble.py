"""SR-3115 — one batch of the second engineer ballot's pairs, made of the SAME pair images the
current-prompt ballots were bought on.

usage: assemble.py <work dir>

<work dir> holds the regenerated pair sets (see README.md, "Reproduce"):
  natural/pairs/<set>/      judging/stimulus_2541/judge_pipeline.sh render compose
  planted/pairs/<board>/    judge_planted_defects_2542/planted.py build render compose --subset subset_stack.json
  p10/pairs/                compose_pairs.py on the two daq_node stacks of ballot pair p10

Refuses unless every regenerated key.json equals the committed one (the sides are seeded) and every
image it copies has the pixel size the committed current-prompt run recorded as `px_disk` for that
pair. Then copies <pid>.png and <pid>_m.png byte for byte (the PNG metadata carries each side's
panel list) into <work dir>/proposed/batch1 under neutral ids q01.., in a seeded order, and writes
the sealed key and the manifest to pairs/proposed/ here.

The batch is the 20 non-control pairs of experiments/human_anchor_2547/pairs.json plus 4
pixel-identical controls, fixed by rule before any ballot: the ballot's own two (the planted base
boards against themselves: the first clean-vs-clean control of each planted key) and the first
identical control of the xcaller_pcb key on an afe4ch fixture and of the r6_daq_fable key — two
2-layer and two 4-layer, each already judged under the current prompt.
"""
import hashlib
import json
import random
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
ANCHOR = REPO / "experiments/human_anchor_2547"
sys.path.insert(0, str(ANCHOR))
import anchor_lib as L  # noqa: E402

SEED = 3115
P10 = "daq_node__E5_fable~E7_opus"


def committed(kind, name):
    """(key.json path, [std api_run.json, mir api_run.json]) of a committed current-prompt set."""
    if kind == "planted":
        d = L.PLANTED_BALLOTS / name
        return d / "key.json", [d / r / "batch1" / "api_run.json" for r in ("std", "mir")]
    d = L.NATURAL_BALLOTS
    return d / "pairs" / name / "key.json", [d / "ballots" / name / r / "batch1" / "api_run.json" for r in ("std", "mir")]


def px_disk(runs, pid):
    """{image name: [w, h]} the committed runs recorded for one pair."""
    out = {}
    for f in runs:
        for b in json.loads(f.read_text())["ballots"]:
            if b.get("pair") == pid:
                out.setdefault(b["image"], b["px_disk"])
    return out


def source(work, kind, name):
    d = work / kind / "pairs" / name
    key_f, runs = committed(kind, name)
    key = json.loads((d / "key.json").read_text())
    if key != json.loads(key_f.read_text()):
        raise SystemExit(f"REFUSED: {d / 'key.json'} is not the committed {key_f}")
    return d / "batch1", key, runs


def main(argv=None):
    from PIL import Image
    work = Path((argv or sys.argv[1:])[0])
    ballot = json.loads((ANCHOR / "pairs.json").read_text())["pairs"]
    items = []      # (fixture, left, right, control, class, source label, source batch dir, source pid, runs)
    for p in ballot:
        if p["class"] == "control":
            continue
        if p["id"] == P10:
            d = work / "p10" / "pairs"
            key = json.loads((d / "key.json").read_text())
            if key != json.loads((HERE / "pairs" / "p10_current" / "key.json").read_text()):
                raise SystemExit("REFUSED: the p10 key is not the committed pairs/p10_current/key.json")
            (pid, k), = key.items()
            items.append((p["id"], k["left"], k["right"], False, p["class"], "p10_current", d / "batch1", pid, None))
            continue
        kind, _, name = p["judge"]["set"].partition("/")
        bdir, key, runs = source(work, kind, name)
        pid = L.find_pid(key, p["judge"]["fixture"], p["sides"])
        if pid is None:
            raise SystemExit(f"REFUSED: {p['id']} not found in {p['judge']['set']}")
        items.append((p["id"], key[pid]["left"], key[pid]["right"], False, p["class"], p["judge"]["set"], bdir, pid, runs))
    for kind, name, want in (("planted", "rp2040_min", lambda k: k["left"] == "clean"),
                             ("planted", "daq_node", lambda k: k["left"] == "clean"),
                             ("natural", "xcaller_pcb", lambda k: k["fixture"].startswith("afe4ch__")),
                             ("natural", "r6_daq_fable", lambda k: True)):
        bdir, key, runs = source(work, kind, name)
        pid = next(p for p, k in sorted(key.items()) if k["control"] and want(k))
        k = key[pid]
        circuit = name if kind == "planted" else k["fixture"].split("__")[0]
        items.append((f"{circuit}__identical__{kind}_{name}", k["left"], k["right"], True, "control",
                      f"{kind}/{name}", bdir, pid, runs))

    random.Random(SEED).shuffle(items)
    out = work / "proposed" / "batch1"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    key, manifest, sources = {}, {}, {}
    for i, (fixture, left, right, control, cls, label, bdir, pid, runs) in enumerate(items, 1):
        qid = f"q{i:02d}"
        want = px_disk(runs, pid) if runs else {}
        sha = {}
        for suffix in ("", "_m"):
            src = bdir / f"{pid}{suffix}.png"
            size = list(Image.open(src).size)
            if runs and want.get(src.name) != size:
                raise SystemExit(f"REFUSED: {src} is {size}, the committed run judged {want.get(src.name)}")
            shutil.copyfile(src, out / f"{qid}{suffix}.png")
            sha[f"{qid}{suffix}.png"] = hashlib.sha256(src.read_bytes()).hexdigest()
        manifest[qid] = "pcb"
        key[qid] = {"batch": 1, "fixture": fixture, "modality": "pcb", "left": left, "right": right,
                    "control": control, "class": cls, "source": {"set": label, "pid": pid}}
        sources[qid] = {"px": size, "sha256": sha}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1))
    dst = HERE / "pairs" / "proposed"
    (dst / "batch1").mkdir(parents=True, exist_ok=True)
    (dst / "key.json").write_text(json.dumps(key, indent=1))
    (dst / "batch1" / "manifest.json").write_text(json.dumps(manifest, indent=1))
    (dst / "images.json").write_text(json.dumps(sources, indent=1, sort_keys=True))
    # The order Fable ballots are bought in while the budget lasts (PREREGISTRATION.md): the four
    # planted pairs the current panel sees, the controls, then the rest in ballot order.
    ballot_pid = {k["pair"]: p for p, k in json.loads((ANCHOR / "sealed/key.json").read_text()).items()}
    seen = ["p11", "p14", "p05", "p16"]

    def rank(q):
        k = key[q]
        pid = ballot_pid.get(k["fixture"])
        if pid in seen:
            return (0, seen.index(pid), "")
        return (1, 0, k["fixture"]) if k["control"] else (2, 0, pid)
    (dst / "fable_order.json").write_text(json.dumps(sorted(key, key=rank)))
    n_ctrl = sum(k["control"] for k in key.values())
    print(f"{len(key) - n_ctrl} pairs + {n_ctrl} identical controls -> {out}; key -> {dst / 'key.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
