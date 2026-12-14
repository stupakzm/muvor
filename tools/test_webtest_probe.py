#!/usr/bin/env python3
"""webtest_probe's scoring: which box counts as hinting a webtest target."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from webtest_probe import TILES, VIEWPORT, best  # noqa: E402

KNOB = ("drag-knob", 100, 100, 20, 20)
# The surest box whose centre is on the target counts, however small; one
# that covers the target but centres off it does not, however sure,
# because muvor clicks a box's centre and that click would miss.
got = best([KNOB], [(100, 100, 20, 20, 0.3), (101, 101, 4, 4, 0.7), (105, 105, 60, 60, 0.9)])
assert got == {"drag-knob": 0.7}, got
# No box on it is 0.0, not missing: a target nobody hints is the failure.
assert best([KNOB], [(0, 0, 10, 10, 0.9)]) == {"drag-knob": 0.0}
# A target hidden behind a closed menu has no size and cannot be asked about.
assert best([("m-item", 5, 5, 0, 0)], [(0, 0, 10, 10, 0.9)]) == {"m-item": None}

# --tiles clips the kiosk page into tiles that cover every pixel of it, each
# no bigger than the model's input, so no target falls between two.
W, H = VIEWPORT
assert all(0 <= x0 < x1 <= W and 0 <= y0 < y1 <= H and x1 - x0 <= 960 and y1 - y0 <= 960
           for x0, y0, x1, y1 in TILES), TILES
assert all(any(x0 <= x < x1 and y0 <= y < y1 for x0, y0, x1, y1 in TILES)
           for x in range(0, W, 8) for y in range(0, H, 8)), TILES

print("webtest_probe: ok")
