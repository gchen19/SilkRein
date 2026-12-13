"""SR-3584 — how visible is the difference between the two sides of a judge pair, at whole-sheet scale?

usage: salience.py LEFT.png RIGHT.png            one pair, two side images
       salience.py --pair PAIR.png               a compose.pair_image composite (cut at its divider)

Both human anchors on the schematic judge say the judge prefers changes no reader sees: on SR-3432's 36
label-nudge pairs the human called every one a TIE ("they're all the same") while Opus picked a side on
26. This measures the change a reader could see, so a pair below a floor can be reported as a TIE
without buying a ballot (compose_pairs.py --salience-floor).

The measure, deterministic, numpy + PIL + scipy.ndimage only:
  1. each side is converted to grey, trimmed to its ink, and brought to VIEW px on its long edge (the
     scale the sheet is looked at whole: the judge stimulus is >= 1400 px, a ballot page shows ~1400);
  2. the right side is registered onto the left by a scale + translation search. render_sheets.py
     crops each sheet to its content and picks a dpi from it, so one label pushed past the old edge
     rescales and shifts the whole drawing; without registration that reads as "everything moved";
  3. ink (grey < INK) that has no ink of the other side within TOL px is "changed ink";
  4. changed ink is grouped into regions (pixels within MERGE px of each other are one region).

Reported: changed_ink (px), changed_frac (changed ink / all ink of both sides), regions (count of
regions with >= MIN_REGION px), largest (px of changed ink in the biggest region). `score` =
changed_frac: of the three, it is the one that separates the two human ballots with room on both sides
(SR-3432 max 0.035, SR-3281 min 0.127 at TOL 3; largest region and raw changed ink overlap or miss by < 10 %).
FLOOR is a calibration on those two ballots (RESULTS_SALIENCE_3584.md), not a validated threshold; it
was fixed before it was used on anything new, and moving it needs a new human anchor, not a judge run.
"""
from __future__ import annotations

import argparse
import json
import sys

import numpy as np

VIEW = 1400        # long edge of each side at viewing scale, px
INK = 160          # grey level below which a pixel is ink (KiCad's light colours included)
TOL = 3            # px at VIEW: ink within this distance of the other side's ink is unchanged
MERGE = 6          # px at VIEW: changed ink this close together is one region
MIN_REGION = 12    # px of changed ink for a region to count
FLOOR = 0.065      # pre-registered 2026-12-11 (SR-3584): changed_frac below this is a TIE


def _grey(img) -> np.ndarray:
    from PIL import Image
    if not isinstance(img, Image.Image):
        img = Image.open(img)
    return np.asarray(img.convert("L"), dtype=np.uint8)


def _trim(g: np.ndarray) -> np.ndarray:
    ys, xs = np.nonzero(g < INK)
    if not len(ys):
        return g[:1, :1]
    return g[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def _resize(g: np.ndarray, k: float) -> np.ndarray:
    from PIL import Image
    h, w = g.shape
    size = (max(1, round(w * k)), max(1, round(h * k)))
    if size == (w, h):
        return g
    return np.asarray(Image.fromarray(g).resize(size, Image.Resampling.LANCZOS), dtype=np.uint8)


def _ink(g: np.ndarray) -> np.ndarray:
    return g < INK


def _xcorr(a: np.ndarray, b: np.ndarray):
    """(score, dy, dx): b shifted by (dy, dx) best overlays a; score is the normalised overlap."""
    from scipy.signal import fftconvolve
    c = fftconvolve(a, b[::-1, ::-1], mode="full")
    i = np.unravel_index(int(np.argmax(c)), c.shape)
    norm = float(np.sqrt((a * a).sum() * (b * b).sum())) or 1.0
    return float(c[i]) / norm, i[0] - (b.shape[0] - 1), i[1] - (b.shape[1] - 1)


def _blur(m: np.ndarray, r: float) -> np.ndarray:
    from scipy.ndimage import gaussian_filter
    return gaussian_filter(m.astype(np.float32), r)


def register(a: np.ndarray, b: np.ndarray):
    """(scale, dy, dx) taking b (VIEW-scaled) onto a. Identity is tried first: when both trimmed sides
    are the same size (the usual per-PR pair) a shift of a few px is all there is."""
    if a.shape == b.shape:
        return 1.0, 0, 0
    # coarse: a at 1/4, every scale 0.6..1.67 in 1 % steps
    q = 0.25
    aq = _blur(_ink(_resize(a, q)), 1.0)
    best = (-1.0, 1.0, 0, 0)
    for s in np.exp(np.arange(np.log(0.6), np.log(1.67), 0.01)):
        bq = _blur(_ink(_resize(b, q * s)), 1.0)
        sc, dy, dx = _xcorr(aq, bq)
        if sc > best[0]:
            best = (sc, float(s), dy / q, dx / q)
    # fine: at 1/2, +-1.5 % in 0.25 % steps
    q, s0 = 0.5, best[1]
    ah = _blur(_ink(_resize(a, q)), 1.0)
    best = (-1.0, s0, 0, 0)
    for s in s0 * np.exp(np.arange(-0.015, 0.0151, 0.0025)):
        bh = _blur(_ink(_resize(b, q * s)), 1.0)
        sc, dy, dx = _xcorr(ah, bh)
        if sc > best[0]:
            best = (sc, float(s), dy / q, dx / q)
    return best[1], round(best[2]), round(best[3])


def _place(g: np.ndarray, shape, dy: int, dx: int) -> np.ndarray:
    """g on a white canvas of `shape`, its top-left at (dy, dx); what falls outside is cut."""
    out = np.full(shape, 255, np.uint8)
    y0, x0 = max(0, dy), max(0, dx)
    y1, x1 = min(shape[0], dy + g.shape[0]), min(shape[1], dx + g.shape[1])
    if y1 > y0 and x1 > x0:
        out[y0:y1, x0:x1] = g[y0 - dy:y1 - dy, x0 - dx:x1 - dx]
    return out


def _best_shift(ia: np.ndarray, ib: np.ndarray, r: int = 3):
    """The integer shift (dy, dx) within +-r that leaves the least unmatched ink (a sub-cell nudge of the
    registration; the coarse search works at 1/2 scale)."""
    best, arg = None, (0, 0)
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            sb = np.roll(np.roll(ib, dy, 0), dx, 1)
            n = int((ia ^ sb).sum())
            if best is None or n < best:
                best, arg = n, (dy, dx)
    return arg


def aligned_ink(left, right):
    """(ink_left, ink_right, registration): both sides' ink at VIEW scale on one registered canvas."""
    a, b = _trim(_grey(left)), _trim(_grey(right))
    ka = VIEW / max(a.shape)
    a = _resize(a, ka)
    b = _resize(b, VIEW / max(b.shape))
    s, dy, dx = register(a, b)
    b = _resize(b, s) if s != 1.0 else b
    # common canvas: a at the origin of a frame that holds both
    y0, x0 = min(0, dy), min(0, dx)
    shape = (max(a.shape[0], dy + b.shape[0]) - y0, max(a.shape[1], dx + b.shape[1]) - x0)
    A, B = _place(a, shape, -y0, -x0), _place(b, shape, dy - y0, dx - x0)
    ia, ib = _ink(A), _ink(B)
    sy, sx = _best_shift(ia, ib)
    ib = np.roll(np.roll(ib, sy, 0), sx, 1)
    return ia, ib, {"scale": round(s, 4), "dy": dy + sy, "dx": dx + sx}


def measure(left, right, tol: int = TOL, merge: int = MERGE) -> dict:
    """Salience of the difference between two side images (paths or PIL images)."""
    ia, ib, reg = aligned_ink(left, right)
    return measure_ink(ia, ib, reg, tol, merge)


def measure_ink(ia, ib, reg, tol: int = TOL, merge: int = MERGE) -> dict:
    from scipy.ndimage import binary_dilation, label
    disk = _disk(tol)
    changed = (ia & ~binary_dilation(ib, disk)) | (ib & ~binary_dilation(ia, disk))
    n_changed = int(changed.sum())
    regions, largest = 0, 0
    if n_changed:
        lab, n = label(binary_dilation(changed, _disk(merge // 2)))
        sizes = np.bincount(lab[changed], minlength=n + 1)[1:]
        regions = int((sizes >= MIN_REGION).sum())
        largest = int(sizes.max())
    ink = int((ia | ib).sum())
    frac = round(n_changed / ink, 5) if ink else 0.0
    return {"score": frac, "changed_ink": n_changed, "regions": regions, "largest": largest,
            "ink": ink, "changed_frac": frac,
            "registration": reg}


def _disk(r: int) -> np.ndarray:
    y, x = np.ogrid[-r:r + 1, -r:r + 1]
    return x * x + y * y <= r * r


def split_pair(img):
    """(left, right) cut out of a compose.pair_image composite at its full-height black divider."""
    from PIL import Image
    if not isinstance(img, Image.Image):
        img = Image.open(img)
    g = np.asarray(img.convert("L"))
    dark = (g < 64).mean(axis=0)
    cols = np.nonzero(dark > 0.98)[0]
    if not len(cols):
        raise ValueError("no divider: not a compose.pair_image composite")
    mid = int(cols.mean())             # the 3-px line is drawn at left.width + 30
    lw = mid - 30
    return img.crop((0, 60, lw, img.height)), img.crop((lw + 60, 60, img.width, img.height))


def below_floor(m: dict, floor: float | None = None) -> bool:
    f = FLOOR if floor is None else floor
    return f is not None and m["score"] < f


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("images", nargs="*")
    ap.add_argument("--pair", help="a composed pair image")
    a = ap.parse_args(argv)
    if a.pair:
        m = measure(*split_pair(a.pair))
    elif len(a.images) == 2:
        m = measure(*a.images)
    else:
        ap.error("give LEFT RIGHT or --pair")
    m["floor"] = FLOOR
    m["below_floor"] = below_floor(m)
    print(json.dumps(m))
    return 0


if __name__ == "__main__":
    sys.exit(main())
