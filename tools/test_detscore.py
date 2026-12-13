#!/usr/bin/env python3
"""detscore's matching rule, on hand-made boxes: what counts as a found target."""

import io
import os
import sys
import tempfile
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import detscore  # noqa: E402

BUTTON = (100, 100, 40, 20)


def found(preds, truth=(BUTTON,), min_conf=0.0):
    t, k, ious, _ = detscore.score(list(truth), preds, min_conf)
    return len(ious)


# A box on the button, and a looser one whose centre still lands on it.
assert found([(100, 100, 40, 20, 0.9)]) == 1
assert found([(90, 95, 60, 30, 0.9)]) == 1
# Holds the button's centre, but its own centre is off it: a click misses.
assert found([(110, 105, 200, 100, 0.9)]) == 0
# Its centre is on the button, but it does not hold the button's centre.
assert found([(100, 100, 10, 10, 0.9)]) == 0
# One giant box over two buttons finds at most one of them.
two = (BUTTON, (100, 130, 40, 20))
assert found([(0, 0, 400, 400, 0.9)], two) <= 1
# One box per target, never two hits on one target.
assert found([(100, 100, 40, 20, 0.9), (101, 101, 40, 20, 0.8)]) == 1
# The surest box claims a target first.
t, k, ious, _ = detscore.score([BUTTON], [(98, 98, 44, 24, 0.5), (100, 100, 40, 20, 0.9)], 0.0)
assert ious == [1.0], ious
# Below min conf the box is not offered at all, and not counted as a box.
t, k, ious, _ = detscore.score([BUTTON], [(100, 100, 40, 20, 0.1)], 0.25)
assert (k, ious) == (0, []), (k, ious)

# on-tgt: a line inside a card misses as a match but still clicks the card;
# a box on nothing does not. Below min conf a box is not counted.
CARD = (100, 100, 200, 100)
assert detscore.on_target([CARD], [(110, 110, 50, 10, 0.9), (400, 400, 10, 10, 0.9)], 0.25) == 1
assert detscore.on_target([CARD], [(110, 110, 50, 10, 0.1)], 0.25) == 0

# The file side: totals, and a missing answer is an error, not a zero.
d = tempfile.mkdtemp()
truth, pred = os.path.join(d, "t"), os.path.join(d, "p")
os.makedirs(truth)
os.makedirs(pred)
with open(os.path.join(truth, "a.truth"), "w") as f:
    f.write("# two buttons\n100 100 40 20\n100 130 40 20\n")
with open(os.path.join(pred, "a.boxes"), "w") as f:
    f.write("100 100 40 20 0.900\n500 500 10 10 0.800\n")
out = io.StringIO()
with redirect_stdout(out):
    detscore.cmd_score(truth, pred, 0.25)
all_line = out.getvalue().splitlines()[-1].split()
assert all_line[:6] == ["ALL", "2", "2", "1", "0.500", "0.500"], all_line
assert all_line[-1] == "0.500", all_line

# Found by target size, the longer side in px: a 16 px checkbox found, a
# 14x14 radio and a 30x16 link missed, a 200x20 field found. A 60x12 line
# of text is not tiny: its longer side decides (plan.md PHASE 5's n=129).
assert [detscore.bucket(w, h) for w, h in [(16, 16), (17, 4), (32, 32), (33, 1), (100, 9), (101, 9)]] == [
    "<=16", "17-32", "17-32", "33-100", "33-100", ">100"]
assert detscore.bucket(60, 12) == "33-100"
sized, spred = os.path.join(d, "st"), os.path.join(d, "sp")
os.makedirs(sized)
os.makedirs(spred)
with open(os.path.join(sized, "s.truth"), "w") as f:
    f.write("0 0 16 16\n100 0 14 14\n200 0 30 16\n300 0 200 20\n")
with open(os.path.join(spred, "s.boxes"), "w") as f:
    f.write("0 0 16 16 0.9\n300 0 200 20 0.9\n100 0 14 14 0.1\n")
out = io.StringIO()
with redirect_stdout(out):
    detscore.cmd_score(sized, spred, 0.25)
lines = out.getvalue().splitlines()
assert lines[-1].startswith("ALL"), "ALL stays the last line"
size = [l.split() for l in lines if l.startswith("  size ")]
assert size == [["size", "<=16", "2", "0.500"], ["size", "17-32", "1", "0.000"],
                ["size", "33-100", "0", "-"], ["size", ">100", "1", "1.000"]], size

with open(os.path.join(truth, "b.truth"), "w") as f:
    f.write("1 1 5 5\n")
try:
    with redirect_stdout(io.StringIO()):
        detscore.cmd_score(truth, pred, 0.25)
    raise AssertionError("a screen with no .boxes was scored")
except FileNotFoundError:
    pass

# The site mean weighs a site once, however many screens or boxes it has:
# a big all-wrong site no longer swamps two clean ones.
from detscore import site_mean  # noqa: E402

rows = [("a.test-00000000-1920", 9, 10), ("b.test-00000000-1920", 9, 10),
        ("c.test-00000000-1920", 0, 30), ("c.test-00000000-1366d", 0, 30)]
mean, n = site_mean(rows)
assert n == 3 and abs(mean - 0.6) < 1e-9, (mean, n)
assert site_mean([("x", 0, 0)]) == (0.0, 0)

print("detscore: ok")
