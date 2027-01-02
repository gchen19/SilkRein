"""The paid step, apart from everything else: judge_paid.py PAIRS_DIR --max-usd N [--key-file F --user-approved "who, when"]

Without --user-approved it only prints judge_api.py's own dry run (no call, no key). With it, it runs the round protocol of
.claude/skills/judge-schematic: Opus 5.5, Sonnet 5.5 and Fable 5.1, each in both image orders, then judge_report.py.
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

AB = Path(__file__).resolve().parents[2] / "authoring_ab_1792/harness"
ORDERS = {"std": "j1=claude-opus-5-5,j2=claude-sonnet-5-5,j3=claude-fable-5-1",
          "mir": "j1_mirrored=claude-opus-5-5,j2_mirrored=claude-sonnet-5-5,j3_mirrored=claude-fable-5-1"}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("pairs", type=Path)
    ap.add_argument("--max-usd", type=float, required=True, help="the cap for all calls of this run together")
    ap.add_argument("--key-file")
    ap.add_argument("--user-approved", metavar="WHO_WHEN", help="the user's own approval of this spend")
    a = ap.parse_args()
    batches = sorted((a.pairs / "judge").glob("batch*"))
    if not batches:
        raise SystemExit("no pairs to judge here")
    paid = bool(a.user_approved)
    if paid:
        if not a.key_file:
            raise SystemExit("--user-approved needs --key-file")
        with (a.pairs / "approval.txt").open("a") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M')} max ${a.max_usd}: {a.user_approved}\n")
    share, bad = a.max_usd / (len(batches) * len(ORDERS)), 0
    for b in batches:
        for order, judges in ORDERS.items():
            cmd = [sys.executable, str(AB / "judge_api.py"), str(b), "--judges", judges, "--out", str(b / f"judges_{order}"), "--max-usd", f"{share:.2f}"]
            bad |= subprocess.run([*cmd, *(["--key-file", a.key_file] if paid else ["--dry-run"])], check=False).returncode
    if not paid:
        print("\nDry run only: nothing was sent and nothing was spent.")
    sys.exit(bad)


if __name__ == "__main__":
    main()
