"""SR-3598 — the pair list for the defect-kind salience ballot: one clean sheet vs the same sheet with one
injected defect, one kind per pair.

usage (repo root; PYTHONPATH=kicad_mcp kicad_mcp/.venv/bin/python):
  search.py                      the candidate injections per (base sheet, kind) -> STORE/work/candidates.json
  select_pairs.py pick           draw 3 instances per kind on 3 different sheets (seeded), apply them, verify,
                                 render, measure; write pairs.json and copy the sides to STORE/sources/
  select_pairs.py --check        the data store still holds the pixels pairs.json names

Every pair it keeps has passed, and pairs.json records:
  * `netlist`: kicad-cli's netlist of the injected sheet equals the clean one's (net name -> pin set), or
    the kind is a declared connectivity exception (none in this ballot);
  * `scorer`: what corpus_render.diagnose (the eyeball lens the legibility floor scores through) reports
    NEW on the injected sheet — the intended kind and its tier, and every cosmetic change alongside it;
    nothing else new at soft or above (search.py's oracle);
  * `salience`: SR-3584's changed_frac (salience.measure on the two rendered sides) and whether it is below
    salience.FLOOR. Below-floor pairs are KEPT: whether a human sees them is the question.
Images are rendered by the judge harness (render_sheets.py, the judge's dpi / crop conventions).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
PAIRS = HERE / "pairs.json"
STORE = Path.home() / "silkroute-eval-data/sch_ballot3_3598"
SEED = "3598:defect-kind-salience"
HARNESS = REPO / "experiments/authoring_ab_1792/harness"
PER_KIND = 3
N_CONTROLS = 4

# The kinds on the ballot, in the order they are drawn, with the reader-facing description used in the
# pre-registration. `floor_tier` is legibility_floor.KIND_TIER's tier (None = not in the tier map);
# `scorer_kind` is the diagnose kind that must be new (search.py's oracle). wire_through_body is the
# scorer's name for what KIND_TIER calls wire_on_body.
KINDS = {
    "inter_net_wire_crossing": ("inter_net_wire_crossing", "two different nets' wires cross (no dot)"),
    "wire_on_body": ("wire_through_body", "a wire drawn through a foreign part's body"),
    "power_glyph_on_body": ("power_glyph_on_body", "a power glyph drawn on a foreign part's body"),
    "inter_net_power_symbol_overlap": ("inter_net_power_symbol_overlap", "a rail glyph drawn on another rail's glyph"),
    "wire_through_own_power_body": ("wire_through_own_power_body", "a power glyph turned so its wire runs through it (upside-down rail)"),
    "label_over_label": ("label_over_label", "two different nets' labels drawn over each other"),
    "label_inside_body": ("label_inside_body", "a net label drawn inside its own part's body"),
    "label_over_annotation": ("label_over_annotation", "a net label drawn over a ref/value caption"),
    "annotation_over_foreign_body": ("annotation_over_foreign_body", "a ref/value caption drawn on another part's body"),
    "label_over_pin_text": ("label_over_pin_text", "a net label over a pin's name/number"),
    "annotation_over_annotation": ("annotation_over_annotation", "two captions drawn over each other"),
    "unconnected_wire_endpoint": ("unconnected_wire_endpoint", "a dangling wire stub that ends in nothing"),
    "wire_detour": ("wire_detour", "a wire drawn as a long detour instead of the direct run"),
}

# Not on the ballot: wire_over_pin_stub (KIND_TIER lethal). On all eight sheets every reroute that crosses
# a foreign pin stub is also scored wire_through_body (the stubs here are 1.27-2.54 mm, so a wire across
# one passes the body edge too), so no candidate carries it alone; see PREREGISTRATION.md.

# Picks the eyeball rejected, with the reason; the draw skips them (seeded, so the rest is reproducible).
# A rejected draw is replaced by the next candidate of the same (sheet, kind), cyclically, so the seeded
# stream — and every other pick — is unchanged by a rejection.
REJECTED: dict[tuple[str, str, int], str] = {}


def same_text_cover(sheet, op) -> bool:
    """An added label whose text box overlaps an existing label with the SAME text. diagnose scores some of
    these label_over_label, but they read as one doubled word (the eyeball rejected nRESET over nRESET and
    BOOT0 over BOOT0 on mcu_quad_decoupling, USB_DM_CONN over itself on usb_front_end_c), not as two nets'
    labels, so the draw skips them like an eyeball rejection."""
    if op["op"] != "add_label":
        return False
    from silkroute.schematic.authoring.sch.label_geometry import (
        LABEL_CONNECTION_PAD_MM,
        bboxes_for_label_rotations,
    )

    import inject
    box = bboxes_for_label_rotations(op["text"], tuple(op["at"]), 1.27, connection_pad_mm=LABEL_CONNECTION_PAD_MM,
                                     justify=inject.label_justify(op["angle"]))[op["angle"]]
    for o in sheet.labels:
        b = o.bbox
        if o.name == op["text"] and b[0] < box[2] and box[0] < b[2] and b[1] < box[3] and box[1] < b[3]:
            return True
    return False


def floor_tiers() -> dict:
    from silkroute.schematic.authoring.sch_gd.verification.legibility_floor import (
        KIND_TIER,
        LEGIBILITY_KINDS,
    )
    return {k: {"floor_tier": KIND_TIER.get(k), "in_legibility_floor": k in LEGIBILITY_KINDS} for k in KINDS}


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def salience_module():
    """SR-3584's measure: harness/salience.py once PR SR-3597 is on main; until then its worktree (SALIENCE_DIR)."""
    for d in (HARNESS, Path(os.environ.get("SALIENCE_DIR", Path.home() / "SilkRoute-worktrees/3584-salience-floor/"
                                            "experiments/authoring_ab_1792/harness"))):
        if (d / "salience.py").exists():
            sys.path.insert(0, str(d))
            import salience
            return salience, d / "salience.py"
    raise SystemExit("salience.py (SR-3584 / PR SR-3597) not found; set SALIENCE_DIR")


def netlist(sch_text: str) -> dict:
    """{net name: sorted [ref.pin]} from kicad-cli's netlist of the sheet."""
    with tempfile.TemporaryDirectory() as td:
        s, n = Path(td, "x.kicad_sch"), Path(td, "x.net")
        s.write_text(sch_text)
        subprocess.run(["kicad-cli", "sch", "export", "netlist", "-o", str(n), str(s)], check=True,
                       capture_output=True)
        txt = n.read_text()
    nets = {}
    for blk in re.split(r"\n\t\t\(net\n", txt.split("\t(nets", 1)[1])[1:]:
        name = re.search(r'\(name "([^"]*)"\)', blk).group(1)
        nodes = re.findall(r'\(ref "([^"]*)"\)\s*\(pin "([^"]*)"\)', blk)
        nets[name] = sorted(f"{r}.{p}" for r, p in nodes)
    return nets


def render(sch: Path, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, str(HARNESS / "render_sheets.py"), str(out_dir), str(sch)], check=True,
                   capture_output=True)
    return out_dir / f"{sch.name.split('.')[0]}.png"


def draw(cands: dict, rng: random.Random, skip) -> list:
    """3 sheets per kind, least-used sheets first (ties seeded), one seeded candidate on each. skip(fx, kind,
    i) -> True drops a candidate (an eyeball rejection, or same_text_cover); a dropped draw takes the next
    candidate of the same (sheet, kind), cyclically, so the seeded stream and the other picks do not move."""
    used = {fx: 0 for fx in cands}
    picks = []
    for kind, (scorer_kind, _) in KINDS.items():
        have = [fx for fx in sorted(cands) if not all(skip(fx, kind, i)
                                                        for i in range(len(cands[fx].get(scorer_kind, []))))]
        rng.shuffle(have)
        have.sort(key=lambda fx: used[fx])
        for fx in have[:PER_KIND]:
            n = len(cands[fx][scorer_kind])
            i = rng.randrange(n)
            while skip(fx, kind, i):
                i = (i + 1) % n
            used[fx] += 1
            picks.append((kind, fx, i))
        if len(have) < PER_KIND:
            print(f"WARNING: {kind}: only {len(have)} sheets carry it")
    return picks


def cmd_pick(a):
    import kicad_mcp
    assert str(REPO) in kicad_mcp.__path__[0], kicad_mcp.__path__
    import inject
    import search
    sal, sal_path = salience_module()
    cands = json.loads((STORE / "work/candidates.json").read_text())
    rng = random.Random(SEED)
    sheets, skipped = {}, {}

    def skip(fx, kind, i):
        if (fx, kind, i) in REJECTED:
            return True
        if fx not in sheets:
            sheets[fx] = inject.Sheet(search.clean_text(fx))
        hit = same_text_cover(sheets[fx], cands[fx][KINDS[kind][0]][i]["ops"][0])
        if hit:
            skipped[(fx, kind, i)] = "same_text_cover"
        return hit
    picks = draw(cands, rng, skip)
    tiers = floor_tiers()
    work = STORE / "work/build"
    shutil.rmtree(work, ignore_errors=True)
    clean_png, clean_net = {}, {}
    for fx in sorted({fx for _, fx, _ in picks}):
        sch = work / "sch/clean" / f"{fx}.kicad_sch"
        sch.parent.mkdir(parents=True, exist_ok=True)
        sch.write_text(search.clean_text(fx))
        clean_png[fx] = render(sch, work / "png/clean")
        clean_net[fx] = netlist(sch.read_text())
    pairs = []
    for n, (kind, fx, i) in enumerate(picks, 1):
        scorer_kind = KINDS[kind][0]
        c = cands[fx][scorer_kind][i]
        pid = f"d{n:02d}_{fx}"
        clean = (work / "sch/clean" / f"{fx}.kicad_sch").read_text()
        txt = inject.apply_ops(clean, c["ops"], tag=fx)
        new = inject.new_violations(inject.violations(clean, search.spec_of(fx)),
                                    inject.violations(txt, search.spec_of(fx)))
        ok, tier = inject.verdict(new, scorer_kind)
        if not ok:
            raise SystemExit(f"{pid} {kind}: the oracle no longer accepts it: {new}")
        net_same = netlist(txt) == clean_net[fx]
        if not net_same:
            raise SystemExit(f"{pid} {kind}: injection changed the netlist")
        sch = work / "sch/defect" / f"{pid}.kicad_sch"
        sch.parent.mkdir(parents=True, exist_ok=True)
        sch.write_text(txt)
        png = render(sch, work / "png/defect")
        m = sal.measure(clean_png[fx], png)
        sides = {}
        for side, src in (("clean", clean_png[fx]), ("defect", png)):
            rel = Path("sources") / side / (f"{fx}.png" if side == "clean" else f"{pid}.png")
            (STORE / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, STORE / rel)
            sides[side] = {"png": str(rel), "sha256": sha(src)}
        pairs.append({"id": pid, "class": "defect", "kind": kind, "circuit": fx, "candidate": i,
                      "ops": c["ops"], **tiers[kind], "scorer_kind": scorer_kind, "scorer_tier": tier,
                      "scorer_new": sorted(f"{v['tier']}:{v['kind']}" for v in new),
                      "netlist_same": net_same,
                      "salience": {"changed_frac": m["changed_frac"], "changed_ink": m["changed_ink"],
                                   "regions": m["regions"], "largest": m["largest"],
                                   "below_floor": m["changed_frac"] < sal.FLOOR},
                      "sides": sides})
        print(f"{pid:34s} {kind:32s} {tier:7s} changed_frac {m['changed_frac']:.4f}"
              f"{'  (below floor)' if m['changed_frac'] < sal.FLOOR else ''}", flush=True)
    by_fx = {p["circuit"]: p["sides"]["clean"] for p in pairs}
    for fx in rng.sample(sorted(by_fx), N_CONTROLS):
        pairs.append({"id": f"ctl_{fx}", "class": "control", "kind": "control", "circuit": fx,
                      "sides": {"clean": by_fx[fx]}})
    doc = {"ballot_id": "sch_ballot3", "seed": SEED,
           "salience": {"module": "experiments/authoring_ab_1792/harness/salience.py (SR-3584, PR SR-3597)",
                        "sha256": sha(sal_path), "floor": sal.FLOOR},
           "rejected": [{"kind": k, "circuit": f, "candidate": i, "why": w} for (f, k, i), w in
                        {**REJECTED, **skipped}.items()],
           "pairs": pairs}
    PAIRS.write_text(json.dumps(doc, indent=1) + "\n")
    print(f"{sum(p['class'] == 'defect' for p in pairs)} defect + {N_CONTROLS} controls -> {PAIRS}")


def cmd_check(a):
    doc, bad = json.loads(PAIRS.read_text()), []
    for p in doc["pairs"]:
        for s in p["sides"].values():
            f = STORE / s["png"]
            if not f.exists() or sha(f) != s["sha256"]:
                bad.append(str(f))
    if bad:
        raise SystemExit("missing or changed:\n  " + "\n  ".join(bad))
    print(f"OK: {len(doc['pairs'])} pairs, every image present and unchanged")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", choices=["pick"])
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    if a.check or not a.cmd:
        cmd_check(a)
    else:
        cmd_pick(a)
