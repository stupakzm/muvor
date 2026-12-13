#!/usr/bin/env python3
"""detscore: score a UI-element detector against hand-labelled screens (plan.md §13).

A labelled set is a directory of screens, each `<name>.png` with a
`<name>.truth` beside it: one `x y w h` line per element a user could want to
click, in image pixels. A detector's answer for that screen is
`<name>.boxes` in a predictions directory (detpredict.py, detexport.py
--check or `muvor owndet` write them): `x y w h conf` per line.

    detscore.py score  TRUTH_DIR PRED_DIR [--min-conf C]

**A target is found when a click on the predicted box lands on it**: the box
holds the target's centre, and the target holds the box's centre (muvor clicks
a box's centre). IoU is printed but decides nothing — a box twice the size of
a button still clicks it. Matching is one-to-one, surest box first, so one
giant box cannot count as finding everything under it.

**on-tgt** is the share of boxes whose click lands on some target, found or
not: precision counts a second label on a card, or one on a line inside it,
as wrong, though its click does what the user wanted. 1 - on-tgt is the
share of clicks that land on nothing a user could want, the precision goal
since 2026-12-10 (plan.md).

**size** lines give recall per target size, by the target's longer side in
px: a detector can lose the checkboxes and radios while its totals hold
(plan.md PHASE 5, s960g).
"""

import os
import re
import sys

WEB_NAME = re.compile(r"^(?P<host>.+)-[0-9a-f]{8}-\d+d?s?$")


def site(name):
    """The site a screen belongs to: a web shot's host without `www.`
    (webrender names them `<host>-<8 hex>-<size>[d][s]`); any other name is
    an app, its own site."""
    m = WEB_NAME.match(name)
    host = m.group("host") if m else name
    return host[4:] if host.startswith("www.") else host


def site_mean(per_screen):
    """Mean over sites of each site's on-tgt, from (name, on-target, kept)
    per screen: one site with many screens or many boxes (im-apps.net's XML
    page was 11% of val's wrong boxes) weighs as one site."""
    by = {}
    for name, o, k in per_screen:
        so, sk = by.get(site(name), (0, 0))
        by[site(name)] = (so + o, sk + k)
    ratios = [o / k for o, k in by.values() if k]
    return (sum(ratios) / len(ratios) if ratios else 0.0), len(ratios)


def read_boxes(path, fields):
    """Boxes from a text file, `fields` numbers a line; blank lines and `#` skipped."""
    out = []
    with open(path) as f:
        for n, line in enumerate(f, 1):
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            v = [float(x) for x in line.split()]
            if len(v) != fields:
                raise ValueError(f"{path}:{n}: want {fields} numbers, got {len(v)}")
            out.append(tuple(v))
    return out


def centre(b):
    return (b[0] + b[2] / 2, b[1] + b[3] / 2)


def holds(b, p):
    return b[0] <= p[0] < b[0] + b[2] and b[1] <= p[1] < b[1] + b[3]


def clicks(pred, target):
    return holds(pred, centre(target)) and holds(target, centre(pred))


def iou(a, b):
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    return inter / (a[2] * a[3] + b[2] * b[3] - inter)


BUCKETS = (("<=16", 16), ("17-32", 32), ("33-100", 100), (">100", float("inf")))


def bucket(w, h):
    """A target's size bucket, by its longer side: a 60x12 line of text is
    not a tiny target, a 14x14 radio is."""
    return next(name for name, top in BUCKETS if max(w, h) <= top)


def score(truth, preds, min_conf):
    """Match one screen. Returns (targets, kept boxes, IoU of each match,
    the targets matched)."""
    kept = sorted((p for p in preds if p[4] >= min_conf), key=lambda p: -p[4])
    free = list(truth)
    ious, matched = [], []
    for p in kept:
        hits = [t for t in free if clicks(p, t)]
        if hits:
            best = max(hits, key=lambda t: iou(p, t))
            free.remove(best)
            ious.append(iou(p, best))
            matched.append(best)
    return len(truth), len(kept), ious, matched


def on_target(truth, preds, min_conf):
    """How many boxes at or above `min_conf` click on some target."""
    return sum(1 for p in preds if p[4] >= min_conf and any(holds(t, centre(p)) for t in truth))


def screens(truth_dir):
    names = sorted(f[: -len(".truth")] for f in os.listdir(truth_dir) if f.endswith(".truth"))
    if not names:
        raise SystemExit(f"detscore: no .truth files in {truth_dir}")
    return names


def ratio(a, b):
    return f"{a / b:.3f}" if b else "  -  "


def cmd_score(truth_dir, pred_dir, min_conf):
    rows, T, K, M, I, O = [], 0, 0, 0, 0.0, 0
    per_screen = []
    sizes = {name: [0, 0] for name, _ in BUCKETS}
    for name in screens(truth_dir):
        truth = read_boxes(os.path.join(truth_dir, name + ".truth"), 4)
        # A missing answer is an error, not a zero: a detector that crashed
        # on one screen must not read as one that found nothing there.
        preds = read_boxes(os.path.join(pred_dir, name + ".boxes"), 5)
        t, k, ious, matched = score(truth, preds, min_conf)
        for tg in truth:
            sizes[bucket(tg[2], tg[3])][0] += 1
        for tg in matched:
            sizes[bucket(tg[2], tg[3])][1] += 1
        m, o = len(ious), on_target(truth, preds, min_conf)
        rows.append(f"{name:<32} {t:5} {k:5} {m:5}  {ratio(m, t)}  {ratio(m, k)}  {ratio(sum(ious), m)}  {ratio(o, k)}")
        T, K, M, I, O = T + t, K + k, M + m, I + sum(ious), O + o
        per_screen.append((name, o, k))
    print(f"min conf {min_conf}")
    print(f"{'screen':<32} {'tgt':>5} {'box':>5} {'hit':>5}  recall precis  IoU    on-tgt")
    print("\n".join(rows))
    for name, (n, f) in sizes.items():
        print(f"  size {name:<7} {n:5}  {ratio(f, n)}")
    mean, n = site_mean(per_screen)
    print(f"{'SITE MEAN on-tgt':<32} {mean:.3f} over {n} sites")
    print(f"{'ALL':<32} {T:5} {K:5} {M:5}  {ratio(M, T)}  {ratio(M, K)}  {ratio(I, M)}  {ratio(O, K)}")


def main(argv):
    args = argv[1:]
    min_conf = 0.0
    if "--min-conf" in args:
        i = args.index("--min-conf")
        min_conf = float(args[i + 1])
        del args[i : i + 2]
    if len(args) == 3 and args[0] == "score":
        cmd_score(args[1], args[2], min_conf)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
