"""Markdown tables from experiment.py's JSON (SR-3394)."""
from __future__ import annotations

import json
import sys

MODELS = ("ideal", "cc_hp", "cc_cs", "bracket", "s2p_lqw", "s2p_lqg")


def pct(x):
    return "—" if x is None else f"{100 * x:.1f}"


def db(x):
    return "—" if x is None else f"{x:+.2f}"


def verdict(g):
    return "—" if g is None else ("PASS" if g["passed"] else "REFUSED")


def main(path):
    d = json.load(open(path))
    print("### Emitted matches, graded by the gate\n")
    print("Cell: verdict, covered % / worst in-band dB. Sidecar rows use the full "
          "gate verdict; proxy rows the in-band bar only (the proxy sweep is not "
          "the gate's, so its passivity / resonance checks are not meaningful). "
          "**bold** = verdict differs from `ideal` on the same sweep.\n")
    print("| board | network (source→antenna) | gate Z | recorded gate | "
          + " | ".join(MODELS) + " |")
    print("|---|---|---|---|" + "---|" * len(MODELS))
    for e in d["matched"]:
        rg = e["recorded_gate"]
        side = (e["gate_source"] or "").startswith("sidecar")
        def ok(g):
            return g["passed"] if side else g["inband_pass"]
        base = ok(e["models"]["ideal"]["gate"])
        cells = []
        for m in MODELS:
            r = e["models"].get(m) or {}
            g = r.get("gate")
            if not g:
                cells.append("n/a")
                continue
            v = "PASS" if ok(g) else "REFUSED"
            if ok(g) != base:
                v = f"**{v}**"
            cells.append(f"{v} {pct(g['covered_frac'])} / {db(g['worst_db'])}")
        print(f"| {e['case']} | {', '.join(e['elements'])} | {'sidecar' if side else 'proxy'} | "
              f"{verdict(rg)} {pct(rg['covered_frac'])} / {db(rg['worst_db'])} | "
              + " | ".join(cells) + " |")
    print("\n### Network dissipation (dB at f0 / worst in band)\n")
    print("| board | " + " | ".join(MODELS[1:]) + " |")
    print("|---|" + "---|" * (len(MODELS) - 1))
    for e in d["matched"]:
        print(f"| {e['case']} | " + " | ".join(
            "n/a" if "loss_db_f0" not in (e["models"].get(m) or {}) else
            f"{e['models'][m]['loss_db_f0']:.2f} / {e['models'][m]['loss_db_max_inband']:.2f}"
            for m in MODELS[1:]) + " |")
    print("\n### Same networks, tuner view (covered % / worst dB) and robustness flags\n")
    print("| board | recorded tuner | " + " | ".join(MODELS) + " |")
    print("|---|---|" + "---|" * len(MODELS))
    for e in d["matched"]:
        rt = e["recorded_tuner"]
        cells = []
        for m in MODELS:
            r = e["models"].get(m) or {}
            if "tuner" not in r:
                cells.append("n/a")
                continue
            t, rb = r["tuner"], r["robust"]
            flags = ("F" if rb["fragile"] else "") + ("U" if not rb["gain_holds"] else "")
            cells.append(f"{pct(t['covered_frac'])} / {db(t['worst_db'])}"
                         f" (±3 % min {pct(rb['shift_min'])}, gain_min {100 * rb['gain_min']:+.1f}"
                         f"{', ' + flags if flags else ''})")
        print(f"| {e['case']} | {pct(rt['covered_frac'])} / {db(rt['worst_db'])} | "
              + " | ".join(cells) + " |")
    print("\n### Equivalent antenna-plane |ΔZ| at f0 (Ω) — compare ROBUST_Z_OHM = 2.5\n")
    print("| board | " + " | ".join(MODELS[1:]) + " |")
    print("|---|" + "---|" * (len(MODELS) - 1))
    for e in d["matched"]:
        print(f"| {e['case']} | " + " | ".join(
            str((e["models"].get(m) or {}).get("z_err_ohm", "n/a")) for m in MODELS[1:]) + " |")
    print("\n### Pad / via sensitivity on the gate sweep\n")
    print("| board | parts | pad pF | via nH | gate | |ΔZ| Ω |")
    print("|---|---|---|---|---|---|")
    src = {e["case"]: (e["gate_source"] or "").startswith("sidecar") for e in d["matched"]}
    for p in d["pads"]:
        g = p["gate"]
        v = "PASS" if (g["passed"] if src[p["case"]] else g["inband_pass"]) else "REFUSED"
        print(f"| {p['case']} | {p['model']} | {p['pad_pf']} | {p['via_nh']} | "
              f"{v} {pct(g['covered_frac'])} / {db(g['worst_db'])} | {p['z_err_ohm']} |")
    print("\n### Unmatched boards: synthesizer's pick, graded on the gate sweep\n")
    print("| board | pick | gate Z | bare | " + " | ".join(MODELS) + " |")
    print("|---|---|---|---|" + "---|" * len(MODELS))
    for u in d["unmatched"]:
        b = u["bare_gate"]
        src = "sidecar" if u["gate_source"].startswith("sidecar") else "proxy"
        print(f"| {u['case']} | {', '.join(u['network'])} | {src} | {verdict(b)} {pct(b['covered_frac'])} % / {db(b['worst_db'])} | "
              + " | ".join(f"{verdict(g)} {pct(g['covered_frac'])} % / {db(g['worst_db'])}"
                           for g in (u["models"].get(m) for m in MODELS) if g) + " |")
    print("\n### Synthesizer search through real-part models (tuner sweep)\n")
    print("| board | ideal pick | model | ideal pick through model | best pick through model | best |")
    print("|---|---|---|---|---|---|")
    for s in d["search"]:
        for m in MODELS:
            r = s["models"].get(m)
            if not r:
                continue
            a, b = r["ideal_pick_through_model"], r["best"]
            same = "same" if r["best_pick"] == s["ideal_pick"] else ", ".join(r["best_pick"])
            print(f"| {s['case']}{' (emitted)' if s['emitted'] else ''} | {', '.join(s['ideal_pick'])} | {m} | "
                  f"{pct(a['covered_frac'])} / {db(a['worst_db'])} | {same} | {pct(b['covered_frac'])} / {db(b['worst_db'])} |")
    print("\n### Duplicates skipped\n")
    for x in d["dupes"]:
        print(f"- {x['case']} = {x['same_as']}")


if __name__ == "__main__":
    main(sys.argv[1])
