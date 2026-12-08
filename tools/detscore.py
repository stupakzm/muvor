#!/usr/bin/env python3
"""detscore: score a UI-element detector against hand-labelled screens (plan.md §13).

A labelled set is a directory of screens, each `<name>.png` with a
`<name>.truth` beside it: one `x y w h` line per element a user could want to
click, in image pixels. A detector's answer for that screen is
`<name>.boxes` in a predictions directory, in omnid's reply format:
`x y w h conf` per line.

    detscore.py score  TRUTH_DIR PRED_DIR [--min-conf C]
    detscore.py omnid  TRUTH_DIR PRED_DIR     # ask the running omnid, write .boxes

**A target is found when a click on the predicted box lands on it**: the box
holds the target's centre, and the target holds the box's centre (muvor clicks
a box's centre). IoU is printed but decides nothing — a box twice the size of
a button still clicks it. Matching is one-to-one, surest box first, so one
giant box cannot count as finding everything under it.
"""

import os
import socket
import struct
import sys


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


def score(truth, preds, min_conf):
    """Match one screen. Returns (targets, kept boxes, IoU of each match)."""
    kept = sorted((p for p in preds if p[4] >= min_conf), key=lambda p: -p[4])
    free = list(truth)
    ious = []
    for p in kept:
        hits = [t for t in free if clicks(p, t)]
        if hits:
            best = max(hits, key=lambda t: iou(p, t))
            free.remove(best)
            ious.append(iou(p, best))
    return len(truth), len(kept), ious


def screens(truth_dir):
    names = sorted(f[: -len(".truth")] for f in os.listdir(truth_dir) if f.endswith(".truth"))
    if not names:
        raise SystemExit(f"detscore: no .truth files in {truth_dir}")
    return names


def ratio(a, b):
    return f"{a / b:.3f}" if b else "  -  "


def cmd_score(truth_dir, pred_dir, min_conf):
    rows, T, K, M, I = [], 0, 0, 0, 0.0
    for name in screens(truth_dir):
        truth = read_boxes(os.path.join(truth_dir, name + ".truth"), 4)
        # A missing answer is an error, not a zero: a detector that crashed
        # on one screen must not read as one that found nothing there.
        preds = read_boxes(os.path.join(pred_dir, name + ".boxes"), 5)
        t, k, ious = score(truth, preds, min_conf)
        m = len(ious)
        rows.append(f"{name:<32} {t:5} {k:5} {m:5}  {ratio(m, t)}  {ratio(m, k)}  {ratio(sum(ious), m)}")
        T, K, M, I = T + t, K + k, M + m, I + sum(ious)
    print(f"min conf {min_conf}")
    print(f"{'screen':<32} {'tgt':>5} {'box':>5} {'hit':>5}  recall precis  IoU")
    print("\n".join(rows))
    print(f"{'ALL':<32} {T:5} {K:5} {M:5}  {ratio(M, T)}  {ratio(M, K)}  {ratio(I, M)}")


def ask_omnid(path, png):
    c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    c.connect(path)
    c.sendall(struct.pack(">I", len(png)) + png)
    head = c.recv(4, socket.MSG_WAITALL)
    (n,) = struct.unpack(">I", head)
    reply = c.recv(n, socket.MSG_WAITALL).decode() if n else ""
    c.close()
    if reply.startswith("error "):
        raise RuntimeError(f"omnid: {reply.strip()}")
    return reply


def cmd_omnid(truth_dir, pred_dir):
    path = os.path.join(os.environ["XDG_RUNTIME_DIR"], "muvor-omni.sock")
    os.makedirs(pred_dir, exist_ok=True)
    for name in screens(truth_dir):
        with open(os.path.join(truth_dir, name + ".png"), "rb") as f:
            reply = ask_omnid(path, f.read())
        with open(os.path.join(pred_dir, name + ".boxes"), "w") as f:
            f.write(reply)
        print(f"{name}: {reply.count(chr(10))} boxes")


def main(argv):
    args = argv[1:]
    min_conf = 0.0
    if "--min-conf" in args:
        i = args.index("--min-conf")
        min_conf = float(args[i + 1])
        del args[i : i + 2]
    if len(args) == 3 and args[0] == "score":
        cmd_score(args[1], args[2], min_conf)
    elif len(args) == 3 and args[0] == "omnid":
        cmd_omnid(args[1], args[2])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
