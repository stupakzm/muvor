#!/usr/bin/env python3
"""detpredict's dedupe: one label per click, the surest box kept."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from detpredict import SEAM, SMALL, dedupe, from_tile, input_size, tiles, to_boxes  # noqa: E402

BUTTON = (100, 100, 40, 20, 0.9)

# A near-copy of a surer box goes, whichever order they arrive in.
assert dedupe([(102, 101, 40, 20, 0.6), BUTTON]) == [BUTTON]
# Low IoU, but each would click the other: still one label.
assert dedupe([BUTTON, (95, 95, 70, 30, 0.5)]) == [BUTTON]
# A big box holding the button's centre, whose own centre is off it, is
# another target (a card around a button), not a copy.
card = (60, 60, 400, 300, 0.5)
assert dedupe([BUTTON, card]) == [BUTTON, card]
# Two neighbours in a row both stay.
right = (150, 100, 40, 20, 0.8)
assert dedupe([BUTTON, right]) == [BUTTON, right]

# The model's corners become muvor's x y w h, rounded to pixels as muvor's owndet.rs
# sends them; under FLOOR goes, and copies go.
got = to_boxes([[100.4, 100.6, 140.4, 120.6], [101, 101, 141, 121], [0, 0, 5, 5]],
               [0.9, 0.6, 0.005], [0, 0, 0])
assert got == [(100, 101, 40, 20, 0.9)], got

# A two-class model (§13.7 A4): a box is a target only where its target
# score beats the text score the same query gave it. A heading the model
# calls text first goes; a link it calls target first stays, at its target
# score; a box only ever named text is never a target.
heading, link, para = [10, 10, 200, 40], [10, 60, 80, 76], [10, 90, 300, 106]
got = to_boxes([heading, heading, link, link, para], [0.8, 0.5, 0.7, 0.2, 0.9], [1, 0, 0, 1, 1])
assert got == [(10, 60, 70, 16, 0.7)], got

# The input size is the config's, so a 960 checkpoint is never fed 640.
assert input_size({"eval_spatial_size": [960, 960]}) == (960, 960)
assert input_size({"eval_spatial_size": [640, 800]}) == (640, 800)

# Tiles cover a 1920x1048 screen at its own resolution, each the model's input
# size, neighbours overlapping by at least SEAM so a small target is whole in one.
ts = tiles(1920, 1048, (960, 960))
assert ts == [(0, 0, 960, 960), (480, 0, 1440, 960), (960, 0, 1920, 960),
              (0, 88, 960, 1048), (480, 88, 1440, 1048), (960, 88, 1920, 1048)], ts
assert 960 - 480 >= SEAM and 960 - 88 >= SEAM
# A screen no bigger than a tile is one tile, cut to the screen.
assert tiles(800, 600, (960, 960)) == [(0, 0, 800, 600)]

# A tile's boxes come back in screen px; a big one belongs to the whole-screen
# pass, and one at an edge shared with a neighbour is a cut target.
mid = (480, 88, 1440, 1048)
radio = (100, 100, 14, 14, 0.4)
got = from_tile([radio, (10, 10, SMALL + 1, 20, 0.9), (0, 300, 14, 14, 0.5),
                 (950, 300, 10, 14, 0.5)], mid, 1920, 1048)
assert got == [(580, 188, 14, 14, 0.4)], got
# SMALL itself is still the tile pass's.
assert from_tile([(100, 100, SMALL, 10, 0.5)], mid, 1920, 1048) == [(580, 188, SMALL, 10, 0.5)]
# At the screen's own border nothing is cut, so the box stays.
assert from_tile([(0, 0, 14, 14, 0.5)], (0, 0, 960, 960), 1920, 1048) == [(0, 0, 14, 14, 0.5)]

print("detpredict: ok")
