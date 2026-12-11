#!/usr/bin/env python3
"""detcrops: a box is labelled by where its click lands; the crop keeps context."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from detcheck import kept  # noqa: E402
from detcrops import labels, window  # noqa: E402

link = (100, 100, 80, 20)
# On the link: 1. A box whose centre is off every target (a heading): 0,
# even when it overlaps one. Under min_conf: not a crop at all.
on, off, faint = (102, 101, 76, 18, 0.9), (60, 60, 200, 40, 0.8), (100, 100, 80, 20, 0.1)
got = labels([link], [on, off, faint], 0.25)
assert got == [(on, 1), (off, 0)], got

# One box height of context on every side, so a wide line keeps its rows
# above and below but not a screen's width of margin.
assert window((100, 100, 300, 20, 0.9), 1920, 1080) == (80, 80, 420, 140)
# Clipped at the screen's edges, never empty.
assert window((0, 0, 10, 10, 0.9), 15, 15) == (0, 0, 15, 15)
assert window((10, 10, 0, 0, 0.9), 12, 12) == (6, 6, 12, 12)

# detcheck drops the boxes the checker scores under `keep`, order kept.
a, b, c = (1, 1, 5, 5, 0.9), (9, 9, 5, 5, 0.8), (20, 1, 5, 5, 0.7)
assert kept([a, b, c], [0.9, 0.2, 0.5], 0.5) == [a, c]

print("detcrops: ok")
