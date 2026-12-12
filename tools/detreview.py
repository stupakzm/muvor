#!/usr/bin/env python3
"""detreview: a seeded sample of a detector's wrong boxes, to judge by eye.

    detreview.py sample TRUTH_DIR PRED_DIR OUT [--min-conf C] [--n N] [--seed S]
    detreview.py tally  REVIEW

A wrong box is one detscore counts against on-tgt: at or above `min_conf`,
its centre in no target. `sample` writes one line per box,
`i name x y w h conf`; a reviewer appends a verdict word to each line
(missed-target, text, ambiguous, ...). `tally` counts the verdicts and
refuses a file with an unjudged line, so a half-done review cannot be
reported as a whole one. The seed makes the sample a committed command's
output rather than a draft: the same sets give the same boxes to judge again.
"""

import argparse
import os
import random
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from detscore import centre, holds, read_boxes, screens  # noqa: E402


def wrong(truth, preds, min_conf):
    """The boxes that count against on-tgt, in file order."""
    return [p for p in preds if p[4] >= min_conf and not any(holds(t, centre(p)) for t in truth)]


def sample(truth_dir, pred_dir, min_conf, n, seed):
    every = []
    for name in screens(truth_dir):
        truth = read_boxes(os.path.join(truth_dir, name + ".truth"), 4)
        preds = read_boxes(os.path.join(pred_dir, name + ".boxes"), 5)
        every += [(name, p) for p in wrong(truth, preds, min_conf)]
    picked = random.Random(seed).sample(every, min(n, len(every)))
    return picked, len(every)


def tally(lines):
    """Verdict counts from a judged review; an unjudged line is an error."""
    got = Counter()
    for n, line in enumerate(lines, 1):
        f = line.split("#", 1)[0].split()
        if not f:
            continue
        if len(f) != 8:
            raise ValueError(f"line {n}: no verdict (want `i name x y w h conf verdict`)")
        got[f[7]] += 1
    return got


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sample")
    s.add_argument("truth_dir")
    s.add_argument("pred_dir")
    s.add_argument("out")
    s.add_argument("--min-conf", type=float, default=0.5)
    s.add_argument("--n", type=int, default=120)
    s.add_argument("--seed", type=int, default=12)
    t = sub.add_parser("tally")
    t.add_argument("review")
    a = ap.parse_args(argv)
    if a.cmd == "sample":
        picked, total = sample(a.truth_dir, a.pred_dir, a.min_conf, a.n, a.seed)
        with open(a.out, "w") as f:
            f.write(f"# {len(picked)} of {total} wrong boxes @{a.min_conf}, {a.pred_dir}, seed {a.seed}\n")
            for i, (name, p) in enumerate(picked):
                f.write(f"{i} {name} {p[0]} {p[1]} {p[2]} {p[3]} {p[4]}\n")
        print(f"{len(picked)} of {total} wrong boxes -> {a.out}")
    else:
        with open(a.review) as f:
            got = tally(f)
        total = sum(got.values())
        for v, c in got.most_common():
            print(f"{v:<16} {c:4}  {c / total:.0%}")
        print(f"{'ALL':<16} {total:4}")


if __name__ == "__main__":
    main(sys.argv[1:])
